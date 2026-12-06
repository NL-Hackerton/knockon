"""Risk scan over the Enron corpus: one line per workbook with its formula count, scan time and findings by rule.

    uv run python examples/enron_risks.py > results/enron_risks.txt
"""

from __future__ import annotations

import glob
import os
import sys
import time
from collections import Counter

from knockon.parse import read_workbook
from knockon.risks import scan
from knockon.store import Store

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> None:
    for path in sorted(glob.glob(os.path.join(HERE, "..", "corpus", "enron", "*.xlsx"))):
        g = read_workbook(path)
        with Store.temporary() as s:
            s.load(g)
            t = time.perf_counter()
            findings = scan(s)
            seconds = time.perf_counter() - t
        counts = dict(Counter(f.rule for f in findings))
        print(os.path.basename(path), g.counts()["formulas"], f"{seconds:.2f} s", counts)
        sys.stdout.flush()


if __name__ == "__main__":
    main()
