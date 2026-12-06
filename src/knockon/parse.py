"""Read an .xlsx workbook into graph rows (nodes and relationships) for Relate."""

from __future__ import annotations

import datetime as _dt
import hashlib
import os
import re
from dataclasses import dataclass, field

import openpyxl
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

from . import refs
from .refs import Area

DYNAMIC_FUNCTIONS = {"INDIRECT", "OFFSET", "INDEX", "CHOOSE", "XLOOKUP", "LOOKUP", "VLOOKUP", "HLOOKUP", "MATCH"}
# INDIRECT and OFFSET build references at run time: their targets cannot be known statically.
UNRESOLVABLE_FUNCTIONS = {"INDIRECT", "OFFSET"}
# Version of the graph layout; a store built by an older Knock-On is rebuilt instead of being reused.
FORMAT = 2
# Ranges larger than this are linked only to the non-empty cells inside them.
_ENUMERATE_LIMIT = 4096


@dataclass
class GraphRows:
    workbook: dict
    sheets: list[dict] = field(default_factory=list)
    cells: dict[str, dict] = field(default_factory=dict)
    ranges: dict[str, dict] = field(default_factory=dict)
    names: dict[str, dict] = field(default_factory=dict)
    externals: dict[str, dict] = field(default_factory=dict)
    constants: dict[str, dict] = field(default_factory=dict)
    headers: dict[str, dict] = field(default_factory=dict)
    # (src_label, dst_label, type) -> list of {"a": key, "b": key, ...props}
    edges: dict[tuple[str, str, str], list[dict]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def edge(self, src: str, dst: str, rel: str, a: str, b: str, **props) -> None:
        self.edges.setdefault((src, dst, rel), []).append({"a": a, "b": b, **props})

    def counts(self) -> dict[str, int]:
        return {
            "sheets": len(self.sheets),
            "cells": len(self.cells),
            "formulas": sum(1 for c in self.cells.values() if c["kind"] == "formula"),
            "ranges": len(self.ranges),
            "names": len(self.names),
            "externals": len(self.externals),
            "constants": len(self.constants),
            "headers": len(self.headers),
            "relationships": sum(len(v) for v in self.edges.values()),
        }


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _scalar(v) -> str | float | int | bool | None:
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (_dt.datetime, _dt.date, _dt.time)):
        return v.isoformat()
    return str(v)


def _formula_text(value) -> str | None:
    if isinstance(value, ArrayFormula):
        return value.text if value.text else None
    if isinstance(value, DataTableFormula):
        return None
    if isinstance(value, str) and value.startswith("=") and len(value) > 1:
        return value
    return None


_NUMBER_TEXT = re.compile(r"^-?\d+(\.\d+)?([eE][-+]?\d+)?$")


def _is_row_text(v) -> bool:
    return isinstance(v, str) and bool(v.strip()) and not v.startswith("=") and not _NUMBER_TEXT.match(v.strip())


def _is_col_head(v) -> str | None:
    if isinstance(v, str) and v.strip() and not v.startswith("="):
        return v.strip()
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 1900 <= v <= 2100 and float(v).is_integer():
        return str(int(v))
    return None


def _labels(grid: dict[tuple[int, int], object]) -> dict[tuple[int, int], tuple[str, str]]:
    """For every cell: nearest text to its left in the row, and nearest text (or year) above it in the
    column. One pass over rows and one over columns."""
    row_label: dict[tuple[int, int], str] = {}
    for (r, c) in sorted(grid):
        prev = row_label.get((r, -1), "")
        row_label[(r, c)] = prev
        if _is_row_text(grid[(r, c)]):
            row_label[(r, -1)] = grid[(r, c)].strip()
    col_label: dict[tuple[int, int], str] = {}
    for (r, c) in sorted(grid, key=lambda rc: (rc[1], rc[0])):
        col_label[(r, c)] = col_label.get((-1, c), "")
        head = _is_col_head(grid[(r, c)])
        if head is not None:
            col_label[(-1, c)] = head
    return {rc: (row_label[rc], col_label[rc]) for rc in grid}


def read_workbook(path: str) -> GraphRows:
    path = os.path.abspath(path)
    wb = openpyxl.load_workbook(path, data_only=False)
    try:
        cached = openpyxl.load_workbook(path, data_only=True)
    except Exception:  # cached values are optional
        cached = None
    name = os.path.basename(path)
    g = GraphRows(workbook={"key": name, "name": name, "sha256": _sha256(path), "format": FORMAT})

    external_books = {}
    for i, link in enumerate(getattr(wb, "_external_links", []) or [], start=1):
        target = getattr(getattr(link, "file_link", None), "Target", None) or f"external #{i}"
        external_books[str(i)] = target

    # Pass 1: cells, grids for labels, sheet index for range expansion.
    grids: dict[str, dict[tuple[int, int], object]] = {}
    arrays: list[tuple[str, str, str]] = []
    for ws in wb.worksheets:
        g.sheets.append({"key": f"{name}::{ws.title}", "name": ws.title, "index": len(g.sheets)})
        g.edge("Sheet", "Workbook", "IN", f"{name}::{ws.title}", name)
        grid: dict[tuple[int, int], object] = {}
        cws = cached[ws.title] if cached is not None else None
        for row in ws.iter_rows():
            for c in row:
                v = c.value
                if v is None:
                    continue
                grid[(c.row, c.column)] = v if not isinstance(v, (ArrayFormula,)) else (v.text or "")
                key = refs.cell_key(ws.title, c.row, c.column)
                formula = _formula_text(v)
                if formula is not None:
                    cv = cws.cell(row=c.row, column=c.column).value if cws is not None else None
                    node = {
                        "key": key, "sheet": ws.title, "addr": c.coordinate, "row": c.row, "col": c.column,
                        "kind": "formula", "formula": formula, "value": _scalar(cv),
                        "sig": refs.relative_signature(formula, c.row, c.column),
                    }
                    if isinstance(v, ArrayFormula) and v.ref and ":" in v.ref:
                        arrays.append((ws.title, key, v.ref))
                elif isinstance(v, DataTableFormula):
                    node = {"key": key, "sheet": ws.title, "addr": c.coordinate, "row": c.row, "col": c.column,
                            "kind": "datatable", "value": None}
                elif isinstance(v, str):
                    node = {"key": key, "sheet": ws.title, "addr": c.coordinate, "row": c.row, "col": c.column,
                            "kind": "text", "value": v}
                else:
                    node = {"key": key, "sheet": ws.title, "addr": c.coordinate, "row": c.row, "col": c.column,
                            "kind": "input", "value": _scalar(v)}
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        node["num"] = float(v)
                g.cells[key] = node
        grids[ws.title] = grid
    # A multi-cell array formula is stored once, at its anchor; the other cells of its range hold only
    # cached values. They are formulas too: each reads the anchor, which reads the formula's precedents.
    for sheet, anchor, ref in arrays:
        area = refs.parse_area(sheet, ref)
        if area is None:
            continue
        a = g.cells[anchor]
        for r in range(area.r1, area.r2 + 1):
            for c in range(area.c1, area.c2 + 1):
                key = refs.cell_key(sheet, r, c)
                if key == anchor:
                    continue
                old = g.cells.get(key, {})
                g.cells[key] = {"key": key, "sheet": sheet, "addr": refs.addr(r, c), "row": r, "col": c,
                                "kind": "formula", "formula": a["formula"], "value": old.get("value"),
                                "sig": a["sig"], "array_anchor": anchor}
                grids[sheet].setdefault((r, c), old.get("value"))
    for ws in wb.worksheets:
        grid = grids[ws.title]
        labels = _labels(grid)
        for (r, c) in grid:
            node = g.cells[refs.cell_key(ws.title, r, c)]
            if node["kind"] != "text":
                rl, cl = labels[(r, c)]
                node["label"] = " | ".join(p for p in (rl, cl) if p)
                node["rlabel"] = rl
                # Header nodes: one per distinct header text, so a search over a few hundred headers
                # reaches every cell filed under them in one hop.
                for text, rel in ((rl, "ROW_HEADER"), (cl, "COL_HEADER")):
                    if text:
                        hk = text.lower()
                        g.headers.setdefault(hk, {"key": hk, "text": text})
                        g.edge("Cell", "Header", rel, node["key"], hk)

    sheet_titles = {ws.title for ws in wb.worksheets}
    by_sheet: dict[str, list[tuple[int, int, str]]] = {}
    for node in g.cells.values():
        by_sheet.setdefault(node["sheet"], []).append((node["row"], node["col"], node["key"]))

    def ensure_cell(area: Area) -> str:
        key = area.key
        if key not in g.cells:
            g.cells[key] = {"key": key, "sheet": area.sheet, "addr": refs.addr(area.r1, area.c1), "row": area.r1,
                            "col": area.c1, "kind": "empty", "value": None,
                            "missing_sheet": area.sheet not in sheet_titles}
        return key

    def ensure_range(area: Area) -> str:
        key = area.key
        if key in g.ranges:
            return key
        g.ranges[key] = {"key": key, "sheet": area.sheet, "ref": key.split("!", 1)[1], "size": area.size}
        if area.size <= _ENUMERATE_LIMIT:
            for r in range(area.r1, area.r2 + 1):
                for c in range(area.c1, area.c2 + 1):
                    ck = refs.cell_key(area.sheet, r, c)
                    if ck in g.cells and g.cells[ck]["kind"] != "empty":
                        g.edge("Range", "Cell", "CONTAINS", key, ck)
        else:
            for (r, c, ck) in by_sheet.get(area.sheet, []):
                if area.r1 <= r <= area.r2 and area.c1 <= c <= area.c2 and g.cells[ck]["kind"] != "empty":
                    g.edge("Range", "Cell", "CONTAINS", key, ck)
        return key

    def target_of(area: Area) -> tuple[str, str]:
        if area.is_cell:
            return "Cell", ensure_cell(area)
        return "Range", ensure_range(area)

    # Defined names (workbook scope and sheet scope).
    def add_name(nm: str, attr_text: str | None, scope: str) -> None:
        key = nm if scope == "workbook" else f"{scope}!{nm}"
        g.names[key] = {"key": key, "name": nm, "scope": scope, "refers": attr_text or ""}
        if not attr_text:
            return
        text = attr_text.lstrip("=")
        for part in text.split(","):
            ref = refs.classify(part, scope if scope != "workbook" else "")
            if ref.kind == "area" and ref.area is not None and ref.area.sheet:
                lbl, tk = target_of(ref.area)
                g.edge("Name", lbl, "REFERS_TO", key, tk)
                if lbl == "Cell":
                    cell = g.cells[tk]
                    cell["label"] = " | ".join(p for p in (cell.get("label") or "", nm) if p)

    for nm, dn in wb.defined_names.items():
        add_name(nm, dn.attr_text, "workbook")
    for ws in wb.worksheets:
        for nm, dn in getattr(ws, "defined_names", {}).items():
            add_name(nm, dn.attr_text, ws.title)

    def resolve_name(nm: str, sheet: str) -> str | None:
        if f"{sheet}!{nm}" in g.names:
            return f"{sheet}!{nm}"
        for k in g.names:
            if k.lower() == nm.lower():
                return k
        return None

    tables = {}
    for ws in wb.worksheets:
        for t in ws.tables.values():
            tables[t.displayName.lower()] = (ws.title, t)

    # Pass 2: formulas -> READS / USES_CONSTANT relationships.
    for node in list(g.cells.values()):
        if node["kind"] != "formula":
            continue
        key, sheet = node["key"], node["sheet"]
        if node.get("array_anchor"):
            g.edge("Cell", "Cell", "READS", key, node["array_anchor"], ref="{array}")
            node["functions"], node["dynamic"] = [], False
            continue
        try:
            ops = refs.operands(node["formula"])
        except Exception as exc:  # malformed formula text
            node["parse_error"] = str(exc)
            g.warnings.append(f"{key}: tokenizer failed: {exc}")
            continue
        functions: set[str] = set()
        seen: set[tuple[str, str]] = set()
        for kind, val in ops:
            if kind == "func":
                functions.add(val)
                continue
            if kind == "number":
                ck = refs.number_key(val)
                g.constants.setdefault(ck, {"key": ck, "value": float(val)})
                if ("Constant", ck) not in seen:
                    seen.add(("Constant", ck))
                    g.edge("Cell", "Constant", "USES_CONSTANT", key, ck)
                continue
            if kind == "error":
                node["ref_error"] = True
                continue
            tok_value = val
            ref = refs.classify(tok_value, sheet)
            if ref.kind == "area" and ref.area is not None:
                lbl, tk = target_of(ref.area)
            elif ref.kind == "name":
                nk = resolve_name(ref.name or "", sheet)
                if nk is None:
                    node["unresolved"] = node.get("unresolved", []) + [tok_value]
                    continue
                lbl, tk = "Name", nk
            elif ref.kind == "external":
                book = external_books.get(ref.book or "", ref.book or "")
                g.externals.setdefault(book, {"key": book, "target": book})
                lbl, tk = "ExternalBook", book
            elif ref.kind == "structured":
                hit = tables.get((ref.name or "").lower())
                if hit is None:
                    node["unresolved"] = node.get("unresolved", []) + [tok_value]
                    continue
                tsheet, t = hit
                a = refs.parse_area(tsheet, t.ref)
                if a is None:
                    continue
                # Header row excluded: structured references read the data body.
                a = Area(a.sheet, a.r1 + (1 if t.headerRowCount else 0), a.c1, a.r2, a.c2)
                lbl, tk = target_of(a)
            elif ref.kind == "error":
                node["ref_error"] = True
                continue
            else:
                node["unresolved"] = node.get("unresolved", []) + [tok_value]
                continue
            if (lbl, tk) in seen:
                continue
            seen.add((lbl, tk))
            g.edge("Cell", lbl, "READS", key, tk, ref=tok_value)
        node["functions"] = sorted(functions)
        node["dynamic"] = bool(functions & UNRESOLVABLE_FUNCTIONS)
    return g
