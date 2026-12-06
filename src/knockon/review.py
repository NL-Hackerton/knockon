"""Review an edit: compare two versions of a workbook and trace what the changed cells reach."""

from __future__ import annotations

from dataclasses import dataclass, field

from .parse import GraphRows
from .queries import impact
from .risks import Finding, diff_findings, scan
from .store import Store


@dataclass
class CellChange:
    cell: str
    change: str  # formula_changed, value_changed, formula_to_value, value_to_formula, added, removed
    before: str | None
    after: str | None
    label: str = ""
    outputs: list[dict] = field(default_factory=list)
    downstream: int = 0


@dataclass
class Review:
    changes: list[CellChange]
    new_findings: list[Finding]
    resolved_findings: list[Finding]

    def outputs_reached(self) -> list[str]:
        seen: dict[str, None] = {}
        for c in self.changes:
            for o in c.outputs:
                seen.setdefault(o["cell"], None)
        return list(seen)


def _shown(node: dict | None) -> str | None:
    if node is None or node["kind"] == "empty":
        return None
    return node.get("formula") if node["kind"] == "formula" else repr(node.get("value"))


def diff(before: GraphRows, after: GraphRows) -> list[CellChange]:
    out: list[CellChange] = []
    keys = set(before.cells) | set(after.cells)
    for key in sorted(keys, key=lambda k: (k.rsplit("!", 1)[0], len(k), k)):
        a = before.cells.get(key)
        b = after.cells.get(key)
        a = None if a is None or a["kind"] == "empty" else a
        b = None if b is None or b["kind"] == "empty" else b
        if a is None and b is None:
            continue
        if a is None:
            kind = "added"
        elif b is None:
            kind = "removed"
        elif a["kind"] == "formula" and b["kind"] == "formula":
            if a["formula"] == b["formula"]:
                continue
            kind = "formula_changed"
        elif a["kind"] == "formula":
            kind = "formula_to_value"
        elif b["kind"] == "formula":
            kind = "value_to_formula"
        else:
            if a.get("value") == b.get("value"):
                continue
            kind = "value_changed"
        label = (b or a).get("label", "") if (b or a)["kind"] != "text" else ""
        out.append(CellChange(key, kind, _shown(a), _shown(b), label or ""))
    return out


def review(before: GraphRows, before_store: Store, after: GraphRows, after_store: Store) -> Review:
    changes = diff(before, after)
    for ch in changes:
        # Removed cells are traced in the old version: that is where their readers were.
        store = before_store if ch.change == "removed" else after_store
        rows = impact(store, ch.cell)
        ch.downstream = len(rows)
        ch.outputs = [r for r in rows if r["is_output"]]
    new, resolved = diff_findings(scan(before_store), scan(after_store))
    return Review(changes, new, resolved)
