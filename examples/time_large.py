"""Time indexing and queries on the large synthetic model (examples/make_large.py).

    uv run python examples/make_large.py && uv run python examples/time_large.py
"""

from __future__ import annotations

import json
import os
import time

from knockon.gate import check_edit
from knockon.parse import read_workbook
from knockon.queries import Q, impact
from knockon.risks import scan
from knockon.store import Store

HERE = os.path.dirname(os.path.abspath(__file__))
XLSX = os.path.join(HERE, "large", "consolidation.xlsx")
STORE = os.path.join(HERE, "large", "consolidation.rl")


def timed(fn):
    t = time.perf_counter()
    out = fn()
    return out, round(time.perf_counter() - t, 3)


def main() -> None:
    g, parse_s = timed(lambda: read_workbook(XLSX))
    store = Store.create(STORE)
    _, load_s = timed(lambda: store.load(g))
    c = g.counts()
    rows = {"cells": c["cells"], "formulas": c["formulas"], "relationships": c["relationships"],
            "parse_s": parse_s, "load_s": load_s}
    for key in ("Drivers!B2", "Region 07!C50", "Region 07!AL50"):
        r, s = timed(lambda: impact(store, key))
        rows[f"impact {key}"] = {"downstream": len(r), "outputs": sum(x["is_output"] for x in r), "seconds": s}
    r, s = timed(lambda: store.run(Q["why"], {"source": "Region 07!C50", "target": "Consolidation!C22"}))
    rows["why Region 07!C50 -> Consolidation!C22"] = {"hops": len(r[0]["hops"]) if r else None, "seconds": s}
    r, s = timed(lambda: store.run(Q["lineage"], {"key": "Consolidation!C22"}))
    rows["lineage Consolidation!C22"] = {"cells": len(r), "seconds": s}
    r, s = timed(lambda: scan(store))
    rows["risk scan"] = {"findings": len(r), "seconds": s}
    r, s = timed(lambda: check_edit(store, "Drivers!B2", ["Consolidation!C22"]))
    rows["check_edit Drivers!B2 -> Consolidation!C22"] = {"verdict": r["targets"][0]["verdict"], "seconds": s}
    store.close()
    rows["store_bytes"] = os.path.getsize(STORE) if os.path.isfile(STORE) else None
    print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
