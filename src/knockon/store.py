"""The only module that talks to Relate. One Store owns one .rl file."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from typing import Any, Iterable

import relate

from .parse import GraphRows

LABELS = ("Workbook", "Sheet", "Cell", "Range", "Name", "ExternalBook", "Constant", "Header")
_BATCH = 5000

# Every dependency relationship points from the consumer to what it consumes,
# so "everything downstream of X" is one incoming quantified path from X.
DEPENDS = "READS|CONTAINS|REFERS_TO"


def _chunks(rows: list[Any], n: int = _BATCH) -> Iterable[list[Any]]:
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


def _clean(row: dict) -> dict:
    return {k: v for k, v in row.items() if v is not None}


def _tempdir() -> str:
    d = tempfile.mkdtemp(prefix="knockon-")
    atexit.register(shutil.rmtree, d, True)
    return d


class Store:
    def __init__(self, path: str, read_only: bool = False, owned_dir: str | None = None):
        self.path = path
        self._owned_dir = owned_dir  # a temporary folder this Store deletes when it closes
        self.db = relate.connect(path, read_only=True) if read_only else relate.connect(path)

    @classmethod
    def create(cls, path: str) -> "Store":
        """A new, empty store at path. Replaces an existing store file; refuses directories and workbooks."""
        if os.path.isdir(path):
            raise ValueError(f"{path} is a directory; give a store file name such as model.rl")
        if os.path.splitext(path)[1].lower() in (".xlsx", ".xlsm", ".xls", ".csv"):
            raise ValueError(f"refusing to write a store over {path}")
        if os.path.exists(path):
            os.remove(path)
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        return cls(path)

    @classmethod
    def temporary(cls, name: str = "store.rl") -> "Store":
        """A new, empty store in a temporary folder that is removed when the store closes (or at exit)."""
        d = _tempdir()
        return cls(os.path.join(d, name), owned_dir=d)

    @classmethod
    def scratch(cls, path: str) -> "Store":
        """A private read-write copy of the store at path, for transactions that must not touch the original.
        The copy is removed when the store closes (or at exit)."""
        d = _tempdir()
        dst = os.path.join(d, os.path.basename(path.rstrip("/")))
        if os.path.isdir(path):
            shutil.copytree(path, dst)
        else:
            shutil.copy2(path, dst)
        return cls(dst, owned_dir=d)

    def close(self) -> None:
        db, self.db = self.db, None
        close = getattr(db, "close", None)
        if close:
            close()
        if self._owned_dir:
            shutil.rmtree(self._owned_dir, ignore_errors=True)
            self._owned_dir = None

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def run(self, cypher: str, params: dict | None = None) -> list[dict]:
        return [dict(r) for r in self.db.execute(cypher, params or {})]

    def load(self, g: GraphRows) -> None:
        for label in LABELS:
            self.db.execute(f"CREATE INDEX {label.lower()}_key IF NOT EXISTS FOR (n:{label}) ON (n.key)")
        self._create("Workbook", [g.workbook])
        self._create("Sheet", g.sheets)
        self._create("Cell", list(g.cells.values()))
        self._create("Range", list(g.ranges.values()))
        self._create("Name", list(g.names.values()))
        self._create("ExternalBook", list(g.externals.values()))
        self._create("Constant", list(g.constants.values()))
        self._create("Header", list(g.headers.values()))
        for (src, dst, rel), rows in g.edges.items():
            for chunk in _chunks(rows):
                self._edges(src, dst, rel, chunk)
        self.db.execute("CREATE FULLTEXT INDEX cell_label IF NOT EXISTS FOR (c:Cell) ON EACH [c.label, c.key]")
        from .embed import DIM, embed

        rows = [{"k": h["key"], "v": embed(h["text"])} for h in g.headers.values()]
        for chunk in _chunks(rows):
            self.db.execute(f"UNWIND $rows AS r MATCH (h:Header {{key: r.k}}) "
                            f"SET h.emb = vector(r.v, {DIM}, FLOAT32)", {"rows": chunk})
        self.db.execute(f"CREATE VECTOR INDEX header_emb IF NOT EXISTS FOR (h:Header) ON (h.emb) "
                        f"OPTIONS {{indexConfig: {{`vector.dimensions`: {DIM}, "
                        f"`vector.similarity_function`: 'cosine'}}}}")

    def _create(self, label: str, rows: list[dict]) -> None:
        for chunk in _chunks([_clean(r) for r in rows]):
            self.db.execute(f"UNWIND $rows AS r CREATE (n:{label}) SET n = r", {"rows": chunk})

    def _edges(self, src: str, dst: str, rel: str, rows: list[dict]) -> None:
        props = [{"a": r["a"], "b": r["b"], "p": {k: v for k, v in r.items() if k not in ("a", "b")}} for r in rows]
        self.db.execute(
            f"UNWIND $rows AS e MATCH (a:{src} {{key: e.a}}) MATCH (b:{dst} {{key: e.b}}) "
            f"CREATE (a)-[r:{rel}]->(b) SET r = e.p",
            {"rows": props},
        )


def build(g: GraphRows, path: str) -> None:
    """Write the graph to a store at path. The store is built under a temporary name next to it and moved into
    place at the end, so a reader holding the old store keeps a consistent file and a failed build leaves the
    old store as it was."""
    if os.path.isdir(path):
        raise ValueError(f"{path} is a directory; give a store file name such as model.rl")
    tmp = f"{os.path.splitext(path)[0]}.building-{os.getpid()}.rl"
    try:
        with Store.create(tmp) as s:
            s.load(g)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


class StoreLocked(RuntimeError):
    pass


def is_current(store_path: str, workbook_path: str) -> bool:
    """True when the store was built from this exact workbook (same SHA-256), whatever the file times say.
    A store that another process holds open raises StoreLocked instead of counting as stale."""
    if not os.path.exists(store_path):
        return False
    from .parse import FORMAT, _sha256

    try:
        with Store(store_path, read_only=True) as s:
            rows = s.run("MATCH (w:Workbook) RETURN w.sha256 AS sha, w.format AS format")
    except Exception as e:
        if "locked" in str(e).lower():
            raise StoreLocked(f"{store_path} is open in another process (for example `relate serve`); "
                              "close it and try again") from e
        return False
    return (bool(rows) and rows[0]["format"] == FORMAT
            and rows[0]["sha"] == _sha256(os.path.abspath(workbook_path)))
