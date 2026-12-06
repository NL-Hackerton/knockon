"""Compare the graph's predicted impact with recalculation ground truth (verify.py)."""

from __future__ import annotations

import json
import os
import random
import time
from dataclasses import asdict, dataclass, field

from .parse import read_workbook
from .queries import Q, downstream_frontier
from .store import Store
from .verify import Recalculator, is_number

ONE_HOP = """
MATCH (x:Cell {key: $key})<-[:READS]-(d:Cell) RETURN d.key AS cell
UNION
MATCH (x:Cell {key: $key})<-[:CONTAINS|REFERS_TO]-()<-[:READS]-(d:Cell) RETURN d.key AS cell
UNION
MATCH (x:Cell {key: $key})<-[:CONTAINS]-(:Range)<-[:REFERS_TO]-(:Name)<-[:READS]-(d:Cell) RETURN d.key AS cell
"""


@dataclass
class InputResult:
    cell: str
    changed: int
    predicted: int
    hit: int
    one_hop_hit: int
    graph_ms: float
    recalc_ms: float
    depth: int = 0
    cross_sheet: bool = False
    dynamic_on_path: bool = False
    missed: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class WorkbookResult:
    workbook: str
    cells: int
    formulas: int
    relationships: int
    index_seconds: float
    dynamic_formulas: int
    inputs: list[InputResult]

    def totals(self) -> dict:
        ok = [i for i in self.inputs if i.error is None and i.changed > 0]
        changed = sum(i.changed for i in ok)
        predicted = sum(i.predicted for i in ok)
        hit = sum(i.hit for i in ok)
        one = sum(i.one_hop_hit for i in ok)
        return {
            "workbook": self.workbook,
            "cells": self.cells,
            "formulas": self.formulas,
            "dynamic_formulas": self.dynamic_formulas,
            "inputs_tested": len(ok),
            "inputs_skipped": len(self.inputs) - len(ok),
            "changed_cells": changed,
            "recall": hit / changed if changed else None,
            "precision": hit / predicted if predicted else None,
            "one_hop_recall": one / changed if changed else None,
            "inputs_fully_covered": sum(1 for i in ok if i.hit == i.changed),
            "median_graph_ms": _median([i.graph_ms for i in ok]),
            "median_recalc_ms": _median([i.recalc_ms for i in ok]),
            "index_seconds": round(self.index_seconds, 3),
        }


def _median(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    m = len(s) // 2
    return round(s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2, 3)


def bench_workbook(path: str, max_inputs: int = 40, seed: int = 7, store_path: str | None = None) -> WorkbookResult:
    t0 = time.perf_counter()
    g = read_workbook(path)
    if store_path is None:
        store = Store.temporary("bench.rl")
    else:
        store = Store.create(store_path)
    try:
        store.load(g)
        index_seconds = time.perf_counter() - t0

        inputs = [r for r in store.run(Q["inputs"]) if is_number(r["value"])]
        random.Random(seed).shuffle(inputs)
        inputs = sorted(inputs[:max_inputs], key=lambda r: r["cell"])

        recalc = Recalculator(path)
        results: list[InputResult] = []
        for r in inputs:
            key = r["cell"]
            node = g.cells[key]
            truth = recalc.changed_by(node["sheet"], node["row"], node["col"], float(r["value"]))
            levels: list[int] = []
            t = time.perf_counter()
            predicted = set(downstream_frontier(store, key, levels))
            graph_ms = (time.perf_counter() - t) * 1000
            one_hop = {x["cell"] for x in store.run(ONE_HOP, {"key": key})}
            # Only formula cells can change on recalculation; the engine may also report spill ranges.
            changed = {c for c in truth.changed if g.cells.get(c, {}).get("kind") == "formula"}
            results.append(InputResult(
                cell=key, changed=len(changed), predicted=len(predicted), hit=len(changed & predicted),
                one_hop_hit=len(changed & one_hop), graph_ms=round(graph_ms, 3),
                # changed_by makes 3 edits, each recalculated and then restored: 6 recalculations.
                recalc_ms=round(truth.seconds * 1000 / 6, 3),
                depth=sum(1 for n in levels if n),
                cross_sheet=any(c.rsplit("!", 1)[0] != node["sheet"] for c in changed),
                dynamic_on_path=any(g.cells[c].get("dynamic") for c in predicted if c in g.cells),
                missed=sorted(changed - predicted)[:20], error=truth.error))
    finally:
        store.close()
    c = g.counts()
    return WorkbookResult(
        workbook=os.path.basename(path), cells=c["cells"], formulas=c["formulas"],
        relationships=c["relationships"], index_seconds=index_seconds,
        dynamic_formulas=sum(1 for n in g.cells.values() if n.get("dynamic")), inputs=results)


def strata(detail: list[dict]) -> list[dict]:
    """Pool every tested input across workbooks and split by dependency depth and sheet crossing.
    Inputs whose downstream reaches a dynamic reference (INDIRECT/OFFSET) are reported on their own."""
    pooled = [dict(i, workbook=d["workbook"]) for d in detail for i in d["inputs"]
              if i["error"] is None and i["changed"] > 0]

    def agg(name: str, xs: list[dict]) -> dict:
        ch = sum(i["changed"] for i in xs)
        pr = sum(i["predicted"] for i in xs)
        return {"stratum": name, "inputs": len(xs), "changed_cells": ch,
                "recall": round(sum(i["hit"] for i in xs) / ch, 4) if ch else None,
                "precision": round(sum(i["hit"] for i in xs) / pr, 4) if pr else None,
                "one_hop_recall": round(sum(i["one_hop_hit"] for i in xs) / ch, 4) if ch else None}

    static = [i for i in pooled if not i["dynamic_on_path"]]
    return [
        agg("all static", static),
        agg("depth 1", [i for i in static if i["depth"] <= 1]),
        agg("depth 2", [i for i in static if i["depth"] == 2]),
        agg("depth 3+", [i for i in static if i["depth"] >= 3]),
        agg("crosses sheets", [i for i in static if i["cross_sheet"]]),
        agg("dynamic reference on path", [i for i in pooled if i["dynamic_on_path"]]),
    ]


def run(paths: list[str], out_json: str | None = None, max_inputs: int = 40) -> list[dict]:
    rows = []
    detail = []
    for p in paths:
        try:
            res = bench_workbook(p, max_inputs=max_inputs)
        except Exception as exc:
            rows.append({"workbook": os.path.basename(p), "error": f"{type(exc).__name__}: {exc}"})
            continue
        rows.append(res.totals())
        detail.append({"workbook": res.workbook, "inputs": [asdict(i) for i in res.inputs]})
    if out_json:
        os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
        with open(out_json, "w") as f:
            json.dump({"summary": rows, "strata": strata(detail), "detail": detail}, f, indent=1)
    return rows
