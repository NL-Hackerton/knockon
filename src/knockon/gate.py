"""The pre-edit gate: before an agent changes an input, check that the change reaches what it is meant to."""

from __future__ import annotations

import re

from . import refs
from .queries import Q, find, walk
from .risks import Finding, scan
from .store import Store

# Formula cells that type a given number (the input's value x, or 1 + x).
_TYPED = """
MATCH (k:Constant) WHERE abs(k.value - $x) < 1e-9 OR abs(k.value - (1 + $x)) < 1e-9
MATCH (p:Cell)-[:USES_CONSTANT]->(k)
RETURN p.key AS cell, p.formula AS formula, k.value AS constant
ORDER BY p.key
"""

# Findings that cut or bend a dependency chain without breaking the graph's reachability.
_CHAIN_RULES = ("pasted_value", "inconsistent_formula")


def resolve(store: Store, ref: str) -> str | None:
    """The cell a user or agent means. Anything that parses as a cell reference ('P&L!H15', "'P&L'!$h$15",
    'assumptions!c12') is matched exactly, sheet names case-insensitively, and never guessed. Other text is
    looked up by header (full-text and vector); a match that came only from the vectors must be close."""
    r = refs.classify(ref, "")
    if r.kind == "area" and r.area is not None and r.area.is_cell and r.area.sheet:
        sheets = store.run("MATCH (s:Sheet) WHERE toLower(s.name) = toLower($s) RETURN s.name AS name",
                           {"s": r.area.sheet})
        if not sheets:
            return None
        key = refs.cell_key(sheets[0]["name"], r.area.r1, r.area.c1)
        hit = store.run("MATCH (c:Cell {key: $k}) WHERE c.kind <> 'empty' OR EXISTS { (c)<-[]-() } "
                        "RETURN c.key AS k", {"k": key})
        return key if hit else None
    text, sheet = ref, None
    if "!" in ref:  # 'Summary!TotalInterest': header text on one sheet
        sheet, text = ref.rsplit("!", 1)
        sheet = sheet.strip("'")
        text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|_", " ", text)
    hits = find(store, text, 25)
    if sheet is not None:
        hits = [h for h in hits if h["cell"].rsplit("!", 1)[0].lower() == sheet.lower()]
    if not hits:
        return None
    h = hits[0]
    if "text" in h["matched_by"] or (h["header_similarity"] or 0) >= 0.8:
        return h["cell"]
    return None


def _is_cell_ref(ref: str) -> bool:
    r = refs.classify(ref, "")
    return r.kind == "area" and r.area is not None and r.area.is_cell and bool(r.area.sheet)


def check_edit(store: Store, input_ref: str, targets: list[str]) -> dict:
    """Verdict per target:
    reaches   - a dependency path exists and no known defect sits on the target's lineage;
    caution   - the input reaches the target, but a defect elsewhere on the target's lineage (a pattern
                break, pasted value, typed copy of another input, range gap, blank reference) distorts the
                target's value, so the number the agent reports after the edit may be wrong;
    partial   - the input's own path is bent: its value is typed elsewhere on the way, a pasted value or
                pattern break cuts it, or a range skips a cell it moves; the target follows it only in part;
    no_effect - no dependency path from the input to the target: editing the input will not move it.

    Reachability comes from frontier walks over the Relate graph (walk()), so a model where one driver
    feeds tens of thousands of cells costs one pass, not one path enumeration per question.
    """
    key = resolve(store, input_ref)
    if key is None:
        return {"input": input_ref, "error": "no cell matches this reference or label", "ok": False}
    node = store.run("MATCH (c:Cell {key: $k}) RETURN c.kind AS kind, c.label AS label, c.value AS value, "
                     "c.formula AS formula, c.num AS num", {"k": key})[0]
    reach: set[str] = set()  # every node (cells, ranges, names) the input reaches, the input included
    downstream = set(walk(store, key, "down", visited=reach))
    typed = store.run(_TYPED, {"x": node["num"]}) if node["num"] is not None else []
    findings = scan(store)
    # A pattern break or pasted value matters for this input when what the cell would read if it
    # followed its neighbours (missing_refs) is reached by the input.
    chain = {f.cell: f for f in findings
             if f.rule in _CHAIN_RULES and any(m in reach for m in f.data.get("missing_refs") or [])}
    gaps = {f.data["missed"]: f for f in findings if f.rule == "range_gap"}
    defects: dict[str, Finding] = {}
    for f in findings:
        # A typed copy of an input equals that input today, so it distorts nothing until the input changes;
        # that case is the input's own `partial` verdict, not a caution for other inputs.
        if f.severity != "high" or f.rule == "constant_shadows_input":
            continue
        cells = f.data.get("readers") if f.rule == "range_gap" else (f.data.get("cells") or [f.cell])
        for c in cells or []:
            defects.setdefault(c, f)

    results = []
    for t in targets:
        tk = resolve(store, t)
        if tk is None:
            results.append({"target": t, "verdict": "unknown_target"})
            continue
        label = store.run("MATCH (c:Cell {key: $k}) RETURN c.label AS l", {"k": tk})[0]["l"] or ""
        lineage = set(walk(store, tk, "up")) | {tk}
        res: dict = {"target": tk, "label": label}
        if not _is_cell_ref(t):
            res["asked"] = t
        reasons = []
        bypass = [b for b in typed if b["cell"] in lineage and b["cell"] not in downstream]
        if bypass:
            res["bypassed_by"] = bypass
            reasons.append(", ".join(b["cell"] for b in bypass[:6]) + " type the input's value instead of reading it")
        for c in sorted(set(chain) & lineage):
            reasons.append(f"{c}: {chain[c].detail}")
        # A range that stops short of a cell this input moves, while the target reads that range.
        for m in sorted(set(gaps) & (downstream | {key})):
            if set(gaps[m].data["readers"]) & lineage:
                reasons.append(gaps[m].detail)
        if tk in downstream:
            path = store.run(Q["why"], {"source": key, "target": tk})
            res["path"] = path[0]["path"] if path else []
            if reasons:
                res["verdict"] = "partial"
            else:
                seen: set[int] = set()
                for c in sorted(set(defects) & lineage):
                    f = defects[c]
                    if id(f) not in seen:
                        seen.add(id(f))
                        res.setdefault("defects_on_lineage", []).append(f"{f.rule} at {c}: {f.detail}")
                res["verdict"] = "caution" if res.get("defects_on_lineage") else "reaches"
        else:
            res["path"] = []
            res["verdict"] = "no_effect"
            if not downstream:
                reasons.append(f"no formula reads {key}")
        res["reasons"] = reasons
        results.append(res)

    # A target given as text was resolved by search; say which cell it became, so a wrong guess is visible.
    read_as = [f"'{r['asked']}' was read as {r['target']} ({r['label']}); pass a cell key if you meant another cell"
               for r in results if "asked" in r]
    warnings = list(read_as)
    if node["kind"] == "formula":
        warnings.append(f"{key} holds the formula {node['formula']}; typing a value over it hardcodes it")
    for r in results:
        if r.get("verdict") == "no_effect":
            warnings.append(f"changing {key} will not move {r['target']} ({r['label']})"
                            + (": " + "; ".join(r["reasons"]) if r["reasons"] else ""))
        elif r.get("verdict") == "partial":
            warnings.append(f"{r['target']} ({r['label']}) follows {key} only in part: " + "; ".join(r["reasons"]))
        elif r.get("verdict") == "caution":
            warnings.append(f"{r['target']} ({r['label']}) moves with {key}, but its value is distorted by: "
                            + "; ".join(r["defects_on_lineage"][:4]))
    return {"input": key, "label": node["label"] or "", "kind": node["kind"], "value": node["value"],
            "downstream": len(downstream), "targets": results, "warnings": warnings, "read_as": read_as,
            "ok": all(r.get("verdict") == "reaches" for r in results)}
