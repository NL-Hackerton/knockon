"""Evaluate the pre-edit gate on scripted edit requests (no LLM).

Each request names an input cell, a new value, and the cell the user expects to move. Every workbook
has a repaired twin with the intended formulas (examples/repaired/). Ground truth comes from
recalculating both after the edit:

  silent      - the target does not move, although in the repaired model it does
  partial     - the target moves, but by a different amount than in the repaired model
  wrong_value - the target moves by the right amount, but its value differs from the repaired model
                (a defect elsewhere on its lineage)
  correct     - same movement and same value as the repaired model

An agent that edits the input and reports the target hands back the old number (silent) or a wrong
one (partial, wrong_value) without noticing. The gate is asked before the edit. A verdict is counted
correct when it is no_effect for silent, partial or caution for partial, caution for wrong_value, and
reaches for correct.

Every request runs twice: on the workbook as built, and on the repaired workbook (where every truth is
`correct`), so false alarms on clean models are measured too.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass

from . import refs
from .gate import check_edit
from .parse import read_workbook
from .store import Store

TRUTHS = ("silent", "partial", "wrong_value", "correct")
VERDICTS = ("no_effect", "partial", "caution", "reaches")
EXPECTED = {"silent": ("no_effect",), "partial": ("partial", "caution"), "wrong_value": ("caution",),
            "correct": ("reaches",)}


@dataclass
class TaskResult:
    variant: str
    workbook: str
    request: str
    input: str
    target: str
    delta: float | None
    delta_repaired: float | None
    truth: str
    verdict: str
    correct: bool
    reasons: list[str]


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _edit(path: str, sheet: str, row: int, col: int, value, target: refs.Area) -> tuple[float | None, float | None]:
    """(movement of the target, target value after the edit)."""
    import formualizer

    wb = formualizer.Workbook.load_path(path)
    wb.evaluate_all()
    before = _num(wb.get_value(target.sheet, target.r1, target.c1))
    wb.set_value(sheet, row, col, value)
    wb.evaluate_all()
    after = _num(wb.get_value(target.sheet, target.r1, target.c1))
    return (None if before is None or after is None else after - before), after


def _close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def _truth(d, after, rd, rafter) -> str:
    if None in (d, after, rd, rafter):
        return "unknown"
    if _close(d, 0.0) and not _close(rd, 0.0):
        return "silent"
    if not _close(d, rd):
        return "partial"
    return "correct" if _close(after, rafter) else "wrong_value"


def run(tasks_path: str, workbooks_dir: str, repaired_dir: str, out_json: str | None = None) -> dict:
    with open(tasks_path) as f:
        tasks = json.load(f)
    stores: dict[str, Store] = {}
    results: list[TaskResult] = []
    try:
        for variant, folder in (("as built", workbooks_dir), ("repaired", repaired_dir)):
            for t in tasks:
                path = os.path.join(folder, t["workbook"])
                fixed = os.path.join(repaired_dir, t["workbook"])
                sk = f"{variant}/{t['workbook']}"
                if sk not in stores:
                    s = Store.temporary(variant.replace(" ", "_") + "_" + t["workbook"] + ".rl")
                    stores[sk] = s
                    s.load(read_workbook(path))
                gate = check_edit(stores[sk], t["input"], t["expect"])
                sheet, addr = t["input"].rsplit("!", 1)
                a = refs.parse_area(sheet, addr)
                for i, tgt in enumerate(t["expect"]):
                    area = refs.parse_area(*tgt.rsplit("!", 1))
                    d, after = _edit(path, sheet, a.r1, a.c1, t["value"], area)
                    rd, rafter = _edit(fixed, sheet, a.r1, a.c1, t["value"], area)
                    truth = _truth(d, after, rd, rafter)
                    g = gate["targets"][i]
                    verdict = g.get("verdict", "error")
                    results.append(TaskResult(variant, t["workbook"], t["request"], t["input"], tgt, d, rd, truth,
                                              verdict, verdict in EXPECTED.get(truth, ()),
                                              g.get("reasons", []) + g.get("defects_on_lineage", [])))
    finally:
        for s in stores.values():
            s.close()

    def summarize(rows: list[TaskResult]) -> dict:
        matrix = {tr: {v: 0 for v in VERDICTS} for tr in TRUTHS}
        for r in rows:
            if r.truth in matrix and r.verdict in matrix[r.truth]:
                matrix[r.truth][r.verdict] += 1
        wrong = [r for r in rows if r.truth in ("silent", "partial", "wrong_value")]
        return {
            "requests": len(rows),
            **{tr: sum(1 for r in rows if r.truth == tr) for tr in TRUTHS},
            "gate_correct": sum(1 for r in rows if r.correct),
            "wrong_answers_without_gate": len(wrong),
            "wrong_answers_flagged": sum(1 for r in wrong if r.verdict != "reaches"),
            "false_alarms": sum(1 for r in rows if r.truth == "correct" and r.verdict != "reaches"),
            "confusion": matrix,
        }

    summary = {v: summarize([r for r in results if r.variant == v]) for v in ("as built", "repaired")}
    data = {"summary": summary, "results": [asdict(r) for r in results]}
    if out_json:
        os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
        with open(out_json, "w") as f:
            json.dump(data, f, indent=1, default=str)
    return data
