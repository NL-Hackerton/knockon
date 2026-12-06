"""What-if: apply a proposed cell edit inside a Relate transaction, measure it, roll it back.

The store file is never changed. This is how an agent can ask "what would this formula do
to the model?" before it writes anything to the workbook.
"""

from __future__ import annotations

from .parse import UNRESOLVABLE_FUNCTIONS

from . import refs
from .queries import impact
from .risks import diff_findings, scan
from .store import DEPENDS, Store

_INPUTS = f"""
MATCH (x:Cell {{key: $key}})-[:{DEPENDS}]->+(p:Cell {{kind: 'input'}})
RETURN DISTINCT p.key AS cell, p.label AS label
"""


def _inputs(store: Store, key: str) -> dict[str, str]:
    return {r["cell"]: r["label"] or "" for r in store.run(_INPUTS, {"key": key})}


def _link(store: Store, key: str, sheet: str, formula: str) -> dict:
    """Create READS / USES_CONSTANT relationships for a formula. Returns the formula properties the parser
    would have set: functions, dynamic, unresolved operands, ref_error."""
    unresolved: list[str] = []
    functions: set[str] = set()
    ref_error = False
    for kind, val in refs.operands(formula):
        if kind == "func":
            functions.add(val)
            continue
        if kind == "number":
            store.run("MERGE (k:Constant {key: $k}) ON CREATE SET k.value = $v "
                      "WITH k MATCH (c:Cell {key: $key}) MERGE (c)-[:USES_CONSTANT]->(k)",
                      {"k": refs.number_key(val), "v": float(val), "key": key})
            continue
        if kind == "error":
            ref_error = True
            continue
        ref = refs.classify(val, sheet)
        if ref.kind == "area" and ref.area is not None:
            a = ref.area
            if a.is_cell:
                store.run("MERGE (t:Cell {key: $t}) ON CREATE SET t.kind = 'empty', t.sheet = $s, t.row = $r, "
                          "t.col = $c, t.addr = $addr "
                          "WITH t MATCH (c:Cell {key: $key}) MERGE (c)-[:READS {ref: $ref}]->(t)",
                          {"t": a.key, "s": a.sheet, "r": a.r1, "c": a.c1, "addr": refs.addr(a.r1, a.c1),
                           "key": key, "ref": val})
            else:
                store.run("MERGE (g:Range {key: $t}) ON CREATE SET g.sheet = $s, g.ref = $rr, g.size = $size, g.new = true "
                          "WITH g MATCH (c:Cell {key: $key}) MERGE (c)-[:READS {ref: $ref}]->(g)",
                          {"t": a.key, "s": a.sheet, "rr": a.key.split("!", 1)[1], "size": a.size, "key": key,
                           "ref": val})
                store.run("MATCH (g:Range {key: $t}) WHERE g.new "
                          "MATCH (x:Cell {sheet: $s}) WHERE x.kind <> 'empty' AND x.row >= $r1 AND x.row <= $r2 "
                          "AND x.col >= $c1 AND x.col <= $c2 MERGE (g)-[:CONTAINS]->(x)",
                          {"t": a.key, "s": a.sheet, "r1": a.r1, "r2": a.r2, "c1": a.c1, "c2": a.c2})
        elif ref.kind == "name":
            hit = store.run("MATCH (n:Name) WHERE toLower(n.name) = toLower($n) "
                            "WITH n MATCH (c:Cell {key: $key}) MERGE (c)-[:READS {ref: $ref}]->(n) RETURN n.key AS k",
                            {"n": ref.name, "key": key, "ref": val})
            if not hit:
                unresolved.append(val)
        elif ref.kind == "error":
            ref_error = True
        else:
            unresolved.append(val)
    return {"functions": sorted(functions), "dynamic": bool(functions & UNRESOLVABLE_FUNCTIONS),
            "unresolved": unresolved or None, "ref_error": ref_error or None}


def whatif(store: Store, key: str, new: str) -> dict:
    """new is a formula ('=...') or a literal value typed over the cell."""
    sheet = key.rsplit("!", 1)[0]
    before_node = store.run("MATCH (c:Cell {key: $key}) RETURN c.kind AS kind, c.formula AS formula, c.value AS value, "
                            "c.label AS label", {"key": key})
    before_inputs = _inputs(store, key)
    before_findings = scan(store)
    outputs = [r for r in impact(store, key) if r["is_output"]]

    db = store.db
    db.autocommit = False
    try:
        if not before_node:
            row, col = refs.parse_area(sheet, key.rsplit("!", 1)[1]).r1, refs.parse_area(sheet, key.rsplit("!", 1)[1]).c1
            store.run("CREATE (c:Cell {key: $key, sheet: $s, row: $r, col: $c, addr: $a, kind: 'empty', label: ''})",
                      {"key": key, "s": sheet, "r": row, "c": col, "a": refs.addr(row, col)})
        store.run("MATCH (c:Cell {key: $key})-[r:READS|USES_CONSTANT]->() DELETE r", {"key": key})
        unresolved: list[str] = []
        if new.startswith("="):
            cell = store.run("MATCH (c:Cell {key: $key}) RETURN c.row AS row, c.col AS col", {"key": key})[0]
            props = _link(store, key, sheet, new)
            unresolved = props["unresolved"] or []
            store.run("MATCH (c:Cell {key: $key}) SET c.kind = 'formula', c.formula = $f, c.sig = $sig, "
                      "c.functions = $p.functions, c.dynamic = $p.dynamic, c.unresolved = $p.unresolved, "
                      "c.ref_error = $p.ref_error, c.value = null, c.num = null",
                      {"key": key, "f": new, "sig": refs.relative_signature(new, cell["row"], cell["col"]),
                       "p": props})
        else:
            try:
                num = float(new)
            except ValueError:
                num = None
            store.run("MATCH (c:Cell {key: $key}) SET c.kind = 'input', c.formula = null, c.sig = null, "
                      "c.value = $v, c.num = $n, c.functions = null, c.dynamic = null, c.unresolved = null, "
                      "c.ref_error = null", {"key": key, "v": new if num is None else num, "n": num})
        after_inputs = _inputs(store, key)
        after_findings = scan(store)
    finally:
        db.rollback()
        db.autocommit = True

    b = before_node[0] if before_node else {"kind": "empty", "formula": None, "value": None, "label": ""}
    added, resolved = diff_findings(before_findings, after_findings)
    new_findings = [f.to_dict() for f in added]
    lost = sorted(set(before_inputs) - set(after_inputs))
    gained = sorted(set(after_inputs) - set(before_inputs))
    warnings = []
    if b["kind"] == "formula" and not new.startswith("="):
        warnings.append(f"overwrites the formula {b['formula']} with a typed value; "
                        f"{len(before_inputs)} input(s) stop reaching this cell and {len(outputs)} output(s) below it")
    if lost:
        warnings.append(f"{len(lost)} input(s) no longer feed this cell: " + ", ".join(lost[:8]))
    for f in new_findings:
        warnings.append(f"new {f['severity']} finding {f['rule']}: {f['detail']}")
    return {
        "cell": key, "label": b.get("label") or "", "before": b.get("formula") or b.get("value"), "after": new,
        "outputs_below": [{"cell": o["cell"], "label": o["label"]} for o in outputs[:25]],
        "inputs_before": len(before_inputs), "inputs_after": len(after_inputs),
        "inputs_lost": [{"cell": k, "label": before_inputs[k]} for k in lost],
        "inputs_gained": [{"cell": k, "label": after_inputs[k]} for k in gained],
        "new_findings": new_findings, "resolved_findings": resolved,
        "unresolved": unresolved, "warnings": warnings, "store_changed": False,
    }
