"""Regional product plans rolled up to a group consolidation, with tax and net income.

    uv run python examples/make_large.py                      # examples/large/consolidation.xlsx, ~90k formulas
    uv run python examples/make_large.py group                # examples/workbooks/group_plan.xlsx (+ repaired twin)

group_plan.xlsx is the agent-demo model: 12 regions x 60 products x 24 months, about 19,000 formulas. One
region's tax row types 0.21 instead of reading the tax-rate driver, so raising the tax rate moves group net
income only in part. Too large to read formula by formula, which is the point of the demo.
"""

from __future__ import annotations

import os
import sys

import openpyxl

from knockon.refs import num_to_col

HERE = os.path.dirname(os.path.abspath(__file__))


def build(path: str, regions: int = 20, products: int = 120, months: int = 36, defect_region: int | None = None
          ) -> None:
    wb = openpyxl.Workbook(write_only=True)
    a = wb.create_sheet("Drivers")
    a.append(["Driver", "Value"])
    a.append(["Monthly growth", 0.012])
    a.append(["Price index", 1.0])
    a.append(["Discount", 0.05])
    a.append(["FX rate", 1.08])
    a.append(["Tax rate", 0.21])
    first, last = 3, 3 + months - 1  # month columns C.. on region sheets
    total_col = num_to_col(last + 1)
    for r in range(regions):
        ws = wb.create_sheet(f"Region {r + 1:02d}")
        ws.append(["Product", "Base units"] + [f"M{m + 1}" for m in range(months)] + ["Total"])
        for p in range(products):
            row = p + 2
            cells = [f"P{p + 1:04d}", 100 + (p * 37 + r * 11) % 900]
            for m in range(months):
                if m == 0:
                    cells.append(f"=B{row}*Drivers!$B$3*(1-Drivers!$B$4)")
                else:
                    prev = num_to_col(first + m - 1)
                    cells.append(f"={prev}{row}*(1+Drivers!$B$2)")
            cells.append(f"=SUM({num_to_col(first)}{row}:{num_to_col(last)}{row})")
            ws.append(cells)
        tot = products + 2
        ws.append(["Total", f"=SUM(B2:B{tot - 1})"]
                  + [f"=SUM({num_to_col(first + m)}2:{num_to_col(first + m)}{tot - 1})" for m in range(months)]
                  + [f"=SUM({num_to_col(last + 1)}2:{num_to_col(last + 1)}{tot - 1})"])
        rate = "0.21" if defect_region == r + 1 else "Drivers!$B$6"
        ws.append(["Tax", ""] + [f"={num_to_col(first + m)}{tot}*{rate}" for m in range(months)]
                  + [f"=SUM({num_to_col(first)}{tot + 1}:{num_to_col(last)}{tot + 1})"])
        ws.append(["Net", ""] + [f"={num_to_col(first + m)}{tot}-{num_to_col(first + m)}{tot + 1}"
                                 for m in range(months)]
                  + [f"=SUM({num_to_col(first)}{tot + 2}:{num_to_col(last)}{tot + 2})"])
    c = wb.create_sheet("Consolidation")
    c.append(["Region", "Revenue (local)", "Revenue (reporting)", "Net income (reporting)"])
    for r in range(regions):
        row = r + 2
        sheet = f"'Region {r + 1:02d}'"
        c.append([f"Region {r + 1:02d}", f"={sheet}!{total_col}{products + 2}", f"=B{row}*Drivers!$B$5",
                  f"={sheet}!{total_col}{products + 4}*Drivers!$B$5"])
    c.append(["Group", f"=SUM(B2:B{regions + 1})", f"=SUM(C2:C{regions + 1})", f"=SUM(D2:D{regions + 1})"])
    wb.save(path)


if __name__ == "__main__":
    if sys.argv[1:2] == ["group"]:
        build(os.path.join(HERE, "workbooks", "group_plan.xlsx"), 12, 60, 24, defect_region=7)
        build(os.path.join(HERE, "repaired", "group_plan.xlsx"), 12, 60, 24, defect_region=None)
        print(os.path.join(HERE, "workbooks", "group_plan.xlsx"))
    else:
        args = [int(x) for x in sys.argv[1:4]]
        out = os.path.join(HERE, "large", "consolidation.xlsx")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        build(out, *args)
        print(out)
