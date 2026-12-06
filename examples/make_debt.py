"""A ten-year debt schedule with six tranches, for the second agent comparison.

    uv run python examples/make_debt.py

Writes examples/workbooks/debt_schedule.xlsx and its repaired twin in examples/repaired/. Each tranche sheet has
120 monthly rows; interest is the opening balance times (base rate + the tranche's spread) / 12. In Tranche C,
month 61 holds a pasted number instead of its formula, so a change to the base rate stops reaching that month,
and the balances after it carry the old interest forward. The total still moves, only by the wrong amount.
"""

from __future__ import annotations

import os

import openpyxl

HERE = os.path.dirname(os.path.abspath(__file__))
TRANCHES = [("A", 40_000_000, 0.0125), ("B", 25_000_000, 0.0175), ("C", 30_000_000, 0.0225),
            ("D", 15_000_000, 0.0300), ("E", 20_000_000, 0.0350), ("F", 10_000_000, 0.0450)]
MONTHS = 120


def build(path: str, defects: bool = True) -> None:
    wb = openpyxl.Workbook()
    r = wb.active
    r.title = "Rates"
    r.append(["Input", "Value"])
    r.append(["Base rate", 0.0425])
    r.append(["Amortisation per month (share of principal)", 1 / 240])
    for i, (name, principal, spread) in enumerate(TRANCHES):
        r.append([f"Tranche {name} principal", principal])
        r.append([f"Tranche {name} spread", spread])
    for i, (name, principal, spread) in enumerate(TRANCHES):
        ws = wb.create_sheet(f"Tranche {name}")
        prow, srow = 4 + 2 * i, 5 + 2 * i
        ws.append(["Month", "Opening", "Interest", "Repayment", "Closing"])
        for m in range(1, MONTHS + 1):
            row = m + 1
            opening = f"=Rates!$B${prow}" if m == 1 else f"=E{row - 1}"
            ws.append([m, opening, f"=B{row}*(Rates!$B$2+Rates!$B${srow})/12",
                       f"=Rates!$B${prow}*Rates!$B$3", f"=B{row}-D{row}"])
        if defects and name == "C":
            # month 61: the interest cell was overwritten with the number it showed at the time
            ws.cell(row=62, column=3).value = 76_562.50
    s = wb.create_sheet("Summary")
    s.append(["Tranche", "Total interest", "Balance at maturity"])
    for i, (name, _, _) in enumerate(TRANCHES):
        s.append([f"Tranche {name}", f"=SUM('Tranche {name}'!C2:C{MONTHS + 1})", f"='Tranche {name}'!E{MONTHS + 1}"])
    n = len(TRANCHES) + 1
    s.append(["Total", f"=SUM(B2:B{n})", f"=SUM(C2:C{n})"])
    wb.save(path)


if __name__ == "__main__":
    build(os.path.join(HERE, "workbooks", "debt_schedule.xlsx"))
    build(os.path.join(HERE, "repaired", "debt_schedule.xlsx"), defects=False)
    print(os.path.join(HERE, "workbooks", "debt_schedule.xlsx"))
