"""Risk findings over a workbook graph. Graph-shaped checks run as Cypher on Relate."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .store import DEPENDS, Store

TRIVIAL = [0, 1, -1, 2, 100, 1000]

# Path-shaped facts (what a cell reaches) come from the frontier walk in queries.walk(), shared by every
# rule below, so the rules stay one-hop patterns and do not enumerate paths on large models.
RULES: dict[str, str] = {
    # A typed number inside a formula. Copies of one formula (same relative pattern) are reported once.
    "hardcoded_constant": """
MATCH (c:Cell)-[:USES_CONSTANT]->(k:Constant)
WHERE NOT k.value IN $trivial
WITH c, k ORDER BY c.row, c.col
WITH c.sheet AS sheet, c.sig AS sig, k.value AS constant, collect(c.key) AS cells, collect(c.formula)[0] AS formula,
     collect(c.label)[0] AS label
RETURN cells[0] AS cell, cells, label, formula, constant
""",
    # A typed fractional number equal to an input that formulas read (x or 1 + x). Found in scan() by
    # _shadows(): changing the input will not change these cells.
    # The same typed number in several formulas: an input that was never given a cell.
    "repeated_constant": """
MATCH (k:Constant)<-[:USES_CONSTANT]-(c:Cell)
WHERE NOT k.value IN $trivial
WITH k, collect(c.key) AS cells, count(DISTINCT c.sig) AS patterns
WHERE size(cells) > 1 AND patterns > 1
RETURN k.value AS constant, size(cells) AS uses, patterns, cells[0..8] AS cells
ORDER BY patterns DESC, uses DESC
""",
    # A formula that reads a blank cell (often a row or column that moved). Copies are reported once.
    "blank_reference": """
MATCH (c:Cell)-[r:READS]->(e:Cell {kind: 'empty'})
WITH c, e ORDER BY c.row, c.col
WITH c.sheet AS sheet, c.sig AS sig, collect(c.key) AS cells, collect(c.formula)[0] AS formula,
     collect(e.key)[0] AS blank, coalesce(collect(e.missing_sheet)[0], false) AS missing_sheet
RETURN cells[0] AS cell, cells, formula, blank, missing_sheet
""",
    "ref_error": """
MATCH (c:Cell {ref_error: true}) RETURN c.key AS cell, c.label AS label, c.formula AS formula ORDER BY c.key
""",
    # Labelled inputs nothing reads, on sheets where other inputs are read: candidates for dead assumptions.
    "unused_input": f"""
MATCH (used:Cell {{kind: 'input'}})<-[:{DEPENDS}]-()
WITH collect(DISTINCT used.sheet) AS input_sheets
MATCH (c:Cell {{kind: 'input'}})
WHERE c.sheet IN input_sheets AND NOT (c)<-[:{DEPENDS}]-() AND coalesce(c.rlabel, '') <> ''
RETURN c.key AS cell, c.label AS label, c.value AS value ORDER BY c.sheet, c.row, c.col
""",
    "dynamic_reference": """
MATCH (c:Cell {dynamic: true})
RETURN c.key AS cell, c.label AS label, c.formula AS formula ORDER BY c.key
""",
    "external_link": """
MATCH (c:Cell)-[:READS]->(x:ExternalBook)
RETURN x.target AS workbook, count(c) AS cells, collect(c.key)[0..8] AS sample ORDER BY cells DESC
""",
    "unresolved_reference": """
MATCH (c:Cell) WHERE c.unresolved IS NOT NULL
RETURN c.key AS cell, c.formula AS formula, c.unresolved AS unresolved ORDER BY c.key
""",
}

SEVERITY = {
    "circular_reference": "high",
    "ref_error": "high",
    "blank_reference": "high",
    "inconsistent_formula": "high",
    "constant_shadows_input": "high",
    "pasted_value": "high",
    "range_gap": "high",
    "hardcoded_constant": "medium",
    "repeated_constant": "medium",
    "dynamic_reference": "medium",
    "external_link": "medium",
    "unresolved_reference": "medium",
    "unused_input": "low",
}


@dataclass
class Finding:
    rule: str
    severity: str
    cell: str
    detail: str
    data: dict

    def to_dict(self) -> dict:
        return asdict(self)


def _inconsistent(store: Store) -> list[Finding]:
    """A formula whose relative pattern differs from neighbours that agree with each other.

    Inside a run both neighbours are compared; at the end of a run (the last year column, the
    bottom row) the two cells before it are compared. The first cell of a run is not flagged:
    opening balances legitimately differ from the roll-forward that follows.
    A cell that aggregates the run it ends (a total row or column: SUM over the cells before it) is not
    a break.
    """
    rows = store.run("MATCH (c:Cell {kind: 'formula'}) RETURN c.key AS key, c.sheet AS sheet, c.row AS row, "
                     "c.col AS col, c.sig AS sig, c.formula AS formula, c.label AS label")
    at = {(r["sheet"], r["row"], r["col"]): r for r in rows}
    out: list[Finding] = []
    for (sheet, row, col), r in at.items():
        for dr, dc, axis in ((0, 1, "row"), (1, 0, "column")):
            p1 = at.get((sheet, row - dr, col - dc))
            n1 = at.get((sheet, row + dr, col + dc))
            p2 = at.get((sheet, row - 2 * dr, col - 2 * dc))
            a, b = (p1, n1) if n1 is not None else (p2, p1)
            if a and b and a["sig"] == b["sig"] and r["sig"] != a["sig"] and not _aggregates(r, p1):
                missing = _missing_refs(b["formula"], b["sheet"], b["row"], b["col"], r["formula"], row, col)
                out.append(Finding("inconsistent_formula", SEVERITY["inconsistent_formula"], r["key"],
                                   f"{r['formula']} breaks the {axis} pattern of {a['key']} and {b['key']} "
                                   f"({b['formula']})",
                                   {"formula": r["formula"], "neighbour_formula": b["formula"],
                                    "neighbour": b["key"], "label": r["label"], "missing_refs": missing}))
                break
    return sorted(out, key=lambda f: f.cell)


def _aggregates(r: dict, prev: dict | None) -> bool:
    """True when r's formula reads a multi-cell range on its sheet that contains the cell before it."""
    if prev is None:
        return False
    from . import refs

    for o in _operands(r["formula"]):
        ref = refs.classify(o, r["sheet"])
        a = ref.area if ref.kind == "area" else None
        if a is not None and not a.is_cell and a.sheet == prev["sheet"] \
                and a.r1 <= prev["row"] <= a.r2 and a.c1 <= prev["col"] <= a.c2:
            return True
    return False


def _operands(formula: str) -> list[str]:
    from openpyxl.formula.tokenizer import Token, Tokenizer

    try:
        return [t.value for t in Tokenizer(formula).items if t.type == Token.OPERAND and t.subtype == Token.RANGE]
    except Exception:
        return []


def _missing_refs(n_formula: str, sheet: str, n_row: int, n_col: int, formula: str | None, row: int, col: int
                  ) -> list[str]:
    """References the neighbouring copy makes that this cell does not, moved to this cell's position.
    These name what the cell would read if it followed the pattern."""
    from . import refs

    mine = {refs.relative_signature("=" + o, row, col) for o in _operands(formula or "")}
    out = []
    for o in _operands(n_formula):
        if refs.relative_signature("=" + o, n_row, n_col) in mine:
            continue
        shifted = refs.shift(o, row - n_row, col - n_col)
        ref = refs.classify(shifted, sheet)
        if ref.kind == "area" and ref.area is not None:
            out.append(ref.area.key)
        elif ref.kind == "name" and ref.name:
            out.append(ref.name)
    return out


def _pasted_values(store: Store) -> list[Finding]:
    """A typed number inside a run of copies of one formula: a value pasted over a formula."""
    rows = store.run("MATCH (c:Cell) WHERE c.kind = 'formula' OR (c.kind = 'input' AND c.num IS NOT NULL) "
                     "RETURN c.key AS key, c.sheet AS sheet, c.row AS row, c.col AS col, c.kind AS kind, "
                     "c.sig AS sig, c.formula AS formula, c.value AS value, c.label AS label")
    at = {(r["sheet"], r["row"], r["col"]): r for r in rows}
    out: list[Finding] = []
    for (sheet, row, col), r in at.items():
        if r["kind"] != "input":
            continue
        for dr, dc, axis in ((1, 0, "column"), (0, 1, "row")):
            p1 = at.get((sheet, row - dr, col - dc))
            n1 = at.get((sheet, row + dr, col + dc))
            p2 = at.get((sheet, row - 2 * dr, col - 2 * dc))
            a, b = (p1, n1) if n1 is not None else (p2, p1)
            if a and b and a["kind"] == b["kind"] == "formula" and a["sig"] == b["sig"]:
                down = store.run(f"MATCH (c:Cell {{key: $k}})<-[:{DEPENDS}]-+(d:Cell) "
                                 "RETURN count(DISTINCT d) AS n", {"k": r["key"]})[0]["n"]
                out.append(Finding("pasted_value", SEVERITY["pasted_value"], r["key"],
                                   f"typed value {r['value']} sits in a {axis} of copies of {b['formula']} "
                                   f"({a['key']}, {b['key']}); inputs upstream of that formula stop here, "
                                   f"{down} cell(s) downstream",
                                   {"value": r["value"], "neighbour_formula": b["formula"], "label": r["label"],
                                    "neighbour": b["key"], "downstream": down,
                                    "missing_refs": _missing_refs(b["formula"], b["sheet"], b["row"], b["col"],
                                                                  None, row, col)}))
                break
    return sorted(out, key=lambda f: f.cell)


def _range_gaps(store: Store) -> list[Finding]:
    """A one-column or one-row range that stops just short of a cell continuing the same pattern,
    when nothing else reads that cell (a SUM that misses the last row)."""
    ranges = store.run("MATCH (c:Cell)-[:READS]->(g:Range) RETURN DISTINCT g.key AS key, g.sheet AS sheet, "
                       "collect(DISTINCT c.key) AS readers")
    from . import refs

    candidates = []
    for g in ranges:
        area = refs.parse_area(g["sheet"], g["key"].rsplit("!", 1)[1])
        if area is None or (area.r1 != area.r2 and area.c1 != area.c2) or area.size > 100000:
            continue
        vertical = area.c1 == area.c2
        ends = ([(area.r2, area.r2 + 1), (area.r1, area.r1 - 1)] if vertical
                else [(area.c2, area.c2 + 1), (area.c1, area.c1 - 1)])
        for inside, outside in ends:
            if outside < 1:
                continue
            ik = refs.cell_key(area.sheet, inside, area.c1) if vertical else refs.cell_key(area.sheet, area.r1, inside)
            ok = refs.cell_key(area.sheet, outside, area.c1) if vertical else refs.cell_key(area.sheet, area.r1, outside)
            candidates.append({"ik": ik, "ok": ok, "range": g["key"], "readers": g["readers"]})
    out: list[Finding] = []
    for i in range(0, len(candidates), 5000):
        hits = store.run(f"""
UNWIND $pairs AS p
MATCH (o:Cell {{key: p.ok}})
MATCH (i:Cell {{key: p.ik}})
WITH p, i, o WHERE i.kind = o.kind
  AND ((i.kind = 'formula' AND i.sig = o.sig) OR (i.kind = 'input' AND o.num IS NOT NULL))
  AND NOT EXISTS {{ (o)<-[:{DEPENDS}]-() }}
RETURN p.range AS range, p.readers AS readers, o.key AS cell, o.label AS label""",
                         {"pairs": candidates[i:i + 5000]})
        for p in hits:
            out.append(Finding("range_gap", SEVERITY["range_gap"], p["readers"][0],
                               f"{p['range']} (read by {', '.join(p['readers'][:3])}) stops before {p['cell']} "
                               f"'{p['label']}', which continues the same pattern and is read by nothing",
                               {"range": p["range"], "missed": p["cell"], "readers": p["readers"],
                                "label": p["label"]}))
    return sorted(out, key=lambda f: f.cell)


def _cycles(store: Store) -> list[Finding]:
    """Strongly connected components of the dependency graph (Tarjan, iterative), over cells, ranges and
    names as they are stored, so the edge list stays linear in the number of relationships."""
    graph: dict[str, list[str]] = {}
    for r in store.run(f"MATCH (a)-[:{DEPENDS}]->(b) WHERE a:Cell OR a:Range OR a:Name "
                       "RETURN labels(a)[0] + '|' + a.key AS a, labels(b)[0] + '|' + b.key AS b"):
        graph.setdefault(r["a"], []).append(r["b"])
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on: set[str] = set()
    stack: list[str] = []
    comps: list[list[str]] = []
    counter = 0
    for root in list(graph):
        if root in index:
            continue
        work = [(root, 0)]
        while work:
            v, i = work.pop()
            if i == 0:
                index[v] = low[v] = counter
                counter += 1
                stack.append(v)
                on.add(v)
            succ = graph.get(v, [])
            if i < len(succ):
                work.append((v, i + 1))
                w = succ[i]
                if w not in index:
                    work.append((w, 0))
                elif w in on:
                    low[v] = min(low[v], index[w])
                continue
            for w in succ:
                if w in on:
                    low[v] = min(low[v], low[w])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                cells = sorted(w.split("|", 1)[1] for w in comp if w.startswith("Cell|"))
                if cells and (len(comp) > 1 or v in graph.get(v, [])):
                    comps.append(cells)
    return [Finding("circular_reference", SEVERITY["circular_reference"], c[0],
                    f"{len(c)} cells depend on each other", {"cells": c[:20]}) for c in comps]


def _span(cells: list[str]) -> str:
    if len(cells) == 1:
        return cells[0]
    sheet = cells[0].rsplit("!", 1)[0]
    return f"{cells[0]}..{cells[-1].rsplit('!', 1)[1]} ({len(cells)} cells)" if all(
        c.rsplit("!", 1)[0] == sheet for c in cells) else f"{cells[0]} and {len(cells) - 1} more"


def _detail(rule: str, r: dict) -> tuple[str, str]:
    if rule == "hardcoded_constant":
        return r["cell"], (f"typed number {r['constant']:g} in {r['formula']} at {_span(r['cells'])}; "
                           f"{r['outputs']} output(s) below {r['cell']}")
    if rule == "constant_shadows_input":
        return r["cell"], (f"{_span(r['cells'])} types {r['constant']:g} ({r['formula']}) instead of reading "
                           f"{r['input']} '{r['input_label']}' = {r['input_value']}; changing that input will not "
                           f"reach these cells")
    if rule == "repeated_constant":
        return r["cells"][0], f"{r['constant']:g} is typed into {r['uses']} formulas ({r['patterns']} distinct patterns)"
    if rule == "blank_reference":
        where = "a sheet that does not exist" if r["missing_sheet"] else "a blank cell"
        return r["cell"], (f"{_span(r['cells'])}: {r['formula']} reads {r['blank']}, {where}; "
                           f"{r['outputs']} output(s) downstream")
    if rule == "ref_error":
        return r["cell"], f"{r['formula']} contains #REF!"
    if rule == "unused_input":
        return r["cell"], f"input '{r['label']}' = {r['value']} is read by no formula"
    if rule == "dynamic_reference":
        return r["cell"], (f"{r['formula']} builds its reference at run time; impact past this cell is not "
                           f"static ({r['outputs']} output(s) below it)")
    if rule == "external_link":
        return r["sample"][0], f"{r['cells']} cell(s) read the external workbook {r['workbook']}"
    if rule == "unresolved_reference":
        return r["cell"], f"{r['formula']}: could not resolve {', '.join(r['unresolved'])}"
    return r.get("cell", ""), ""


def _outputs_below(store: Store, key: str, memo: dict[str, int]) -> int:
    if key not in memo:
        from .queries import impact

        memo[key] = sum(1 for r in impact(store, key) if r["is_output"])
    return memo[key]


def _shadows(store: Store) -> list[Finding]:
    """Formulas that type a fractional number equal to an input formulas read (x or 1 + x), and do not
    read that input. Integers (12, 365, 1000) are left out: they are usually unit conversions."""
    from .queries import walk

    consts = store.run("MATCH (k:Constant) WHERE k.value <> round(k.value) RETURN k.key AS key, k.value AS value")
    if not consts:
        return []
    by_value: dict[float, list[str]] = {}
    for k in consts:
        by_value.setdefault(round(k["value"], 9), []).append(k["key"])
    inputs = store.run(f"""
MATCH (i:Cell {{kind: 'input'}}) WHERE i.num IS NOT NULL AND i.label <> '' AND i.num <> round(i.num)
  AND EXISTS {{ (i)<-[:{DEPENDS}]-() }}
RETURN i.key AS input, i.label AS label, i.value AS value, i.num AS num ORDER BY i.sheet, i.row, i.col""")
    out: list[Finding] = []
    for i in inputs:
        matches = [(v, kk) for v in (i["num"], 1 + i["num"]) for kk in by_value.get(round(v, 9), [])]
        if not matches:
            continue
        down = set(walk(store, i["input"], "down"))
        for value, kk in matches:
            rows = store.run("MATCH (c:Cell)-[:USES_CONSTANT]->(:Constant {key: $k}) "
                             "RETURN c.key AS cell, c.formula AS formula ORDER BY c.row, c.col", {"k": kk})
            rows = [r for r in rows if r["cell"] not in down]
            if not rows:
                continue
            r = {"cell": rows[0]["cell"], "cells": [x["cell"] for x in rows], "formula": rows[0]["formula"],
                 "constant": value, "input": i["input"], "input_label": i["label"], "input_value": i["value"]}
            out.append(Finding("constant_shadows_input", SEVERITY["constant_shadows_input"], r["cell"],
                               _detail("constant_shadows_input", r)[1], r))
    return out


def scan(store: Store) -> list[Finding]:
    findings: list[Finding] = []
    memo: dict[str, int] = {}
    for rule, cypher in RULES.items():
        for r in store.run(cypher, {"trivial": TRIVIAL}):
            if rule in ("hardcoded_constant", "blank_reference", "dynamic_reference"):
                r["outputs"] = _outputs_below(store, r["cell"], memo)
            cell, detail = _detail(rule, r)
            findings.append(Finding(rule, SEVERITY[rule], cell, detail, r))
    findings.extend(_shadows(store))
    shadowed = {(c, f.data["constant"]) for f in findings if f.rule == "constant_shadows_input"
                for c in f.data["cells"]}
    findings = [f for f in findings
                if not (f.rule == "hardcoded_constant" and (f.cell, f.data["constant"]) in shadowed)]
    findings.extend(_inconsistent(store))
    findings.extend(_cycles(store))
    findings.extend(_pasted_values(store))
    findings.extend(_range_gaps(store))
    order = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda f: (order[f.severity], f.rule, f.cell))
    return findings


def members(f: Finding) -> list[str]:
    """Cells a finding covers (grouped findings cover every copy of a formula)."""
    return list(f.data.get("cells") or [f.cell])


def diff_findings(before: list[Finding], after: list[Finding]) -> tuple[list[Finding], list[dict]]:
    """Findings that cover a cell they did not cover before, and (rule, cell) pairs that went away."""
    b = {(f.rule, c) for f in before for c in members(f)}
    a = {(f.rule, c) for f in after for c in members(f)}
    new = [f for f in after if any((f.rule, c) not in b for c in members(f))]
    gone = [{"rule": r, "cell": c} for (r, c) in sorted(b - a)]
    return new, gone
