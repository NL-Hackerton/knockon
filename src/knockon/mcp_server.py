"""MCP server: the Knock-On tools for AI agents that edit spreadsheets (stdio transport).

Relate connections may only be used from the thread that opened them, and one process owns a
store at a time, so every store call runs on one dedicated worker thread.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .gate import check_edit as _check_edit
from .gate import resolve
from .queries import Q, find as _find, impact as _impact
from .risks import scan
from .store import Store, build as _build_store, is_current

INSTRUCTIONS = """\
Knock-On holds one spreadsheet workbook as a dependency graph (Relate, Cypher).
Before you change a cell in this workbook:
1. find_cell to locate cells by their row/column headers (e.g. "tax rate", "net income 2032").
2. check_edit with the input you plan to change and the outputs the user expects to move.
   If a target is NO_EFFECT or PARTIAL, tell the user before editing: the model types the value
   somewhere instead of reading the input.
3. whatif to try a formula or value; it runs in a transaction that is rolled back.
After you saved an edited copy, review_edit compares it with the indexed version.
"""

_WRITE = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|LOAD\s+CSV|FOREACH|INSERT)\b", re.I)
_STRING = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`")


class _Owner:
    """Owns the Store on a single thread."""

    def __init__(self, path: str):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="relate")
        self.workbook: str | None = None
        if path.endswith((".xlsx", ".xlsm")):
            self.workbook = os.path.abspath(path)
            path = os.path.splitext(path)[0] + ".rl"
        self.path = path
        self.store: Store | None = None
        self.tmp = tempfile.mkdtemp(prefix="knockon-mcp-")
        self.before: str | None = None  # a copy of the workbook as indexed, the default "before" for review_edit
        self.pool.submit(self._open).result()

    def _open(self) -> None:
        if self.workbook and not is_current(self.path, self.workbook):
            from .parse import read_workbook

            _build_store(read_workbook(self.workbook), self.path)
        if self.workbook:
            self.before = os.path.join(self.tmp, "before" + os.path.splitext(self.workbook)[1])
            shutil.copy2(self.workbook, self.before)
        # The server writes inside transactions (what-if, read_cypher) and rolls them back; it works on a
        # private copy so the store on disk stays byte-identical and other tools can open it.
        self.store = Store.scratch(self.path)

    def reload(self) -> None:
        """After the workbook was edited in place: rebuild the private graph from it (the store on disk is left
        alone) and make the edited version the new "before". Runs on the owner thread."""
        from .parse import read_workbook

        g = read_workbook(self.workbook)
        new = Store.temporary(os.path.basename(self.path))
        new.load(g)
        self.store.close()
        self.store = new
        shutil.copy2(self.workbook, self.before)

    def close(self) -> None:
        """Close the connection on its own thread before the interpreter shuts down."""
        if self.store is not None:
            self.pool.submit(self.store.close).result()
            self.store = None
        self.pool.shutdown(wait=True)
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def call(self, fn, *args) -> Any:
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(self.pool, lambda: fn(self.store, *args))
        except ToolError:
            raise
        except Exception as e:  # the agent should see why, not just "error executing tool"
            raise ToolError(f"{type(e).__name__}: {e}") from e

    def workbook_path(self, given: str) -> str:
        """A workbook path from the agent, resolved against the served workbook's folder and kept inside it."""
        if not self.workbook:
            raise ToolError("the server was started on a .rl store; review_edit needs a workbook")
        root = os.path.realpath(os.path.dirname(self.workbook))
        p = os.path.realpath(os.path.join(root, os.path.expanduser(given)))
        if os.path.splitext(p)[1].lower() not in (".xlsx", ".xlsm"):
            raise ToolError(f"{given}: only .xlsx or .xlsm workbooks can be reviewed")
        if os.path.commonpath([root, p]) != root:
            raise ToolError(f"{given}: outside the workbook's folder {root}")
        if not os.path.isfile(p):
            raise ToolError(f"{given}: no such file in {root}")
        return p


def build(path: str) -> tuple[MCPServer, _Owner]:
    owner = _Owner(path)
    app = MCPServer(name="knockon", instructions=INSTRUCTIONS)

    def _key(store: Store, ref: str) -> str:
        k = resolve(store, ref)
        if k is None:
            raise ToolError(f"no cell matches '{ref}'")
        return k

    @app.tool()
    async def find_cell(text: str, limit: int = 8) -> list[dict]:
        """Find cells by their row and column headers: full-text search on cell labels fused with vector search
        on header texts (tolerates typos and run-together words), then the cells filed under those headers."""
        return await owner.call(lambda s: _find(s, text, limit))

    @app.tool()
    async def impact(cell: str, limit: int = 50) -> dict:
        """Every cell whose value can change if `cell` changes (transitive, through ranges and named ranges).
        `cell` is a key like 'P&L!H15' or header text. Outputs are cells nothing else reads."""
        def run(s):
            k = _key(s, cell)
            rows = _impact(s, k)
            return {"cell": k, "downstream": len(rows), "outputs": [r for r in rows if r["is_output"]][:limit],
                    "cells": rows[:limit]}
        return await owner.call(run)

    @app.tool()
    async def lineage(cell: str, limit: int = 50) -> dict:
        """What `cell` is built from: the typed inputs upstream and the numbers typed inside formulas on the way."""
        def run(s):
            k = _key(s, cell)
            rows = s.run(Q["lineage"], {"key": k})
            return {"cell": k, "inputs": [r for r in rows if r["kind"] == "input"][:limit],
                    "formulas": sum(1 for r in rows if r["kind"] == "formula"),
                    "typed_constants": s.run(Q["lineage_constants"], {"key": k})[:limit]}
        return await owner.call(run)

    @app.tool()
    async def explain_path(source: str, target: str) -> dict:
        """Shortest dependency path showing why `target` depends on `source` (empty if it does not)."""
        def run(s):
            a, b = _key(s, source), _key(s, target)
            rows = s.run(Q["why"], {"source": a, "target": b})
            return {"source": a, "target": b, "path": rows[0]["path"] if rows else [],
                    "hops": rows[0]["hops"] if rows else []}
        return await owner.call(run)

    @app.tool()
    async def check_edit(input: str, expect: list[str]) -> dict:
        """Pre-edit gate. Before changing `input`, check that each cell in `expect` will actually move.
        Verdicts: reaches, partial (a copy of the input's value is typed elsewhere on the way), no_effect."""
        return await owner.call(lambda s: _check_edit(s, input, expect))

    @app.tool()
    async def whatif(cell: str, new: str) -> dict:
        """Simulate typing `new` (a formula starting with '=' or a value) into `cell`. Reports inputs gained
        or lost, outputs below, and risk findings added or resolved. Runs in a Relate transaction that is
        rolled back: nothing is written."""
        from .whatif import whatif as _whatif

        return await owner.call(lambda s: _whatif(s, _key(s, cell), new))

    @app.tool()
    async def risks(limit: int = 30) -> list[dict]:
        """Risk findings: circular references, blank references, broken row/column patterns, typed numbers that
        bypass an existing input, hardcoded constants, dynamic references, external links, unused inputs."""
        return await owner.call(lambda s: [f.to_dict() for f in scan(s)][:limit])

    @app.tool()
    async def review_edit(after_path: str, before_path: str = "") -> dict:
        """After an edit: compare an edited workbook (relative paths resolve against the served workbook's
        folder) with the version this server indexed, or with `before_path`. Lists changed cells, the outputs
        each one reaches, and findings the edit added or resolved. If `after_path` is the served workbook
        itself, the server then reloads it, so later checks see the edited model."""
        after = owner.workbook_path(after_path)
        before = owner.workbook_path(before_path) if before_path else owner.before

        def run(_s):
            from .parse import read_workbook
            from .review import review

            gb, ga = read_workbook(before), read_workbook(after)
            with Store.temporary("b.rl") as sb, Store.temporary("a.rl") as sa:
                sb.load(gb)
                sa.load(ga)
                rv = review(gb, sb, ga, sa)
            out = {"changes": [c.__dict__ for c in rv.changes][:100], "outputs_reached": rv.outputs_reached(),
                   "new_findings": [f.to_dict() for f in rv.new_findings],
                   "resolved_findings": rv.resolved_findings}
            if after == os.path.realpath(owner.workbook) and not before_path:
                owner.reload()
                out["reloaded"] = True
            return out
        return await owner.call(run)

    @app.tool()
    async def read_cypher(query: str, limit: int = 100) -> list[dict]:
        """Run a read-only Cypher query on the workbook graph. Labels: Cell, Range, Name, Constant, Header,
        Sheet, Workbook, ExternalBook. Relationships point from consumer to what it reads: READS, CONTAINS,
        REFERS_TO, USES_CONSTANT; cells link to their headers by ROW_HEADER and COL_HEADER. The query runs on a
        private copy in a transaction that is always rolled back."""
        if _WRITE.search(_STRING.sub("''", query)):
            raise ToolError("read_cypher accepts read-only queries")

        def run(s):
            s.db.autocommit = False
            try:
                return s.run(query)[:limit]
            finally:
                s.db.rollback()
                s.db.autocommit = True
        return await owner.call(run)

    return app, owner


def serve(path: str) -> None:
    app, owner = build(path)
    try:
        app.run(transport="stdio")
    finally:
        owner.close()
