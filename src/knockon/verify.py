"""Ground truth by recalculation: perturb one input, recalculate, list the cells whose value changed.

This module does not read the graph. bench.py compares its output with the graph's prediction.
Requires the optional dependency group `verify` (formualizer).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from . import refs


@dataclass
class Recalc:
    changed: set[str]
    seconds: float
    error: str | None = None


def perturbations(value: float) -> list[float]:
    """Several edits per input, so that one masked value (ROUNDUP, MAX, IF) does not hide a dependency."""
    if value == 0:
        return [1.0, -3.5, 1234.5]
    return [value * 1.37 + 0.11, -value * 2.9 - 7.0, value * 0.5]


class Recalculator:
    def __init__(self, path: str):
        import formualizer  # optional dependency

        self.wb = formualizer.Workbook.load_path(path)
        self.wb.evaluate_all()
        # Volatile cells (NOW, TODAY, RAND and their readers) change on every recalculation.
        time.sleep(1.05)
        self.volatile = self._cells(self.wb.evaluate_all_with_delta())

    def _cells(self, delta) -> set[tuple[str, int, int]]:
        out = set()
        for s, r0, c0, r1, c1 in delta.changed:
            for r in range(r0, r1 + 1):
                for c in range(c0, c1 + 1):
                    out.add((s, r, c))
        return out

    def changed_by(self, sheet: str, row: int, col: int, original: float) -> Recalc:
        """Cells whose value differs after editing (sheet, row, col), over several edits.

        The engine reports changed rectangles; each cell in them is compared value by value against
        the restored workbook, so a rectangle never counts a cell that did not change. Cells that change
        with no edit at all (volatile NOW(), TODAY(), RAND() and what reads them) are excluded."""
        changed: set[str] = set()
        start = time.perf_counter()
        try:
            self.wb.set_value(sheet, row, col, original)
            noise = self._cells(self.wb.evaluate_all_with_delta()) | self.volatile
            for v in perturbations(original):
                self.wb.set_value(sheet, row, col, v)
                cand = self._cells(self.wb.evaluate_all_with_delta()) - noise
                after = {x: self.wb.get_value(*x) for x in cand}
                self.wb.set_value(sheet, row, col, original)
                noise |= self._cells(self.wb.evaluate_all_with_delta()) - cand
                for x in cand:
                    if _differs(after[x], self.wb.get_value(*x)):
                        changed.add(refs.cell_key(*x))
        except Exception as exc:  # engine gaps are reported, not hidden
            self.wb.set_value(sheet, row, col, original)
            return Recalc(changed, time.perf_counter() - start, f"{type(exc).__name__}: {exc}")
        changed.discard(refs.cell_key(sheet, row, col))
        return Recalc(changed, time.perf_counter() - start)


def _differs(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) and math.isnan(b):
            return False
        return not math.isclose(a, b, rel_tol=1e-12, abs_tol=0.0)
    return a != b


def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
