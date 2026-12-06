"""Build examples/workbooks/saas_plan.xlsx: a small five-sheet SaaS operating plan.

The workbook is synthetic and contains a handful of deliberate defects of the kind
spreadsheet audits find in practice (see README, "Demo workbook"):

* Revenue!H6 breaks the row pattern (it skips the churn term).
* Costs!C8:H8 multiply by a typed 1.04 instead of the inflation input.
* 0.21 (tax rate) is typed into P&L!C14:H14 while Assumptions!C12 holds the same input.
* P&L!C17:H17 reads row 16 of Costs, which is blank since a row was deleted.
* Assumptions!C13 (marketing uplift) is read by nothing.
"""

from __future__ import annotations

import os
import sys

import openpyxl
from openpyxl.workbook.defined_name import DefinedName

HERE = os.path.dirname(os.path.abspath(__file__))
YEARS = [2027, 2028, 2029, 2030, 2031, 2032]
COLS = "CDEFGH"


def build(path: str, defects: bool = True) -> None:
    """defects=False writes the repaired model (the intended formulas), used as ground truth."""
    wb = openpyxl.Workbook()
    a = wb.active
    a.title = "Assumptions"
    a["B2"] = "Northwind SaaS operating plan (synthetic)"
    rows = [
        (4, "Starting customers", 420),
        (5, "New customers per year", 180),
        (6, "Annual churn rate", 0.08),
        (7, "Price per customer (ARR)", 12000),
        (8, "Price increase per year", 0.05),
        (9, "Hosting cost per customer", 1500),
        (10, "Cost inflation", 0.04),
        (11, "Headcount cost per FTE", 95000),
        (12, "Tax rate", 0.21),
        (13, "Marketing uplift", 0.15),
        (14, "Customers per support FTE", 60),
    ]
    for r, label, value in rows:
        a[f"B{r}"] = label
        a[f"C{r}"] = value
    wb.defined_names["Churn"] = DefinedName("Churn", attr_text="Assumptions!$C$6")
    wb.defined_names["TaxRate"] = DefinedName("TaxRate", attr_text="Assumptions!$C$12")

    rv = wb.create_sheet("Revenue")
    rv["B3"] = "Revenue build"
    for i, y in enumerate(YEARS):
        rv[f"{COLS[i]}4"] = y
    rv["B5"] = "Opening customers"
    rv["B6"] = "Closing customers"
    rv["B7"] = "Price per customer"
    rv["B8"] = "Recurring revenue"
    for i, c in enumerate(COLS):
        prev = COLS[i - 1] if i else None
        rv[f"{c}5"] = "=Assumptions!$C$4" if i == 0 else f"={prev}6"
        rv[f"{c}6"] = f"={c}5*(1-Churn)+Assumptions!$C$5"
        rv[f"{c}7"] = "=Assumptions!$C$7" if i == 0 else f"={prev}7*(1+Assumptions!$C$8)"
        rv[f"{c}8"] = f"=AVERAGE({c}5:{c}6)*{c}7"
    if defects:
        rv["H6"] = "=H5+Assumptions!$C$5"  # defect: churn term dropped in the last year

    co = wb.create_sheet("Costs")
    co["B3"] = "Cost build"
    for i, y in enumerate(YEARS):
        co[f"{COLS[i]}4"] = y
    co["B5"] = "Hosting per customer"
    co["B6"] = "Hosting"
    co["B7"] = "Support FTE"
    co["B8"] = "Headcount cost per FTE"
    co["B9"] = "Support cost"
    co["B10"] = "Total cost of revenue"
    for i, c in enumerate(COLS):
        prev = COLS[i - 1] if i else None
        co[f"{c}5"] = "=Assumptions!$C$9" if i == 0 else f"={prev}5*(1+Assumptions!$C$10)"
        co[f"{c}6"] = f"={c}5*Revenue!{c}6"
        co[f"{c}7"] = f"=ROUNDUP(Revenue!{c}6/Assumptions!$C$14,0)"
        co[f"{c}8"] = ("=Assumptions!$C$11" if i == 0
                       else f"={prev}8*1.04" if defects  # defect: typed inflation
                       else f"={prev}8*(1+Assumptions!$C$10)")
        co[f"{c}9"] = f"={c}7*{c}8"
        co[f"{c}10"] = f"=SUM({c}6,{c}9)"

    pl = wb.create_sheet("P&L")
    pl["B3"] = "Profit and loss"
    for i, y in enumerate(YEARS):
        pl[f"{COLS[i]}4"] = y
    pl["B5"] = "Revenue"
    pl["B6"] = "Cost of revenue"
    pl["B7"] = "Gross profit"
    pl["B8"] = "Gross margin"
    pl["B10"] = "Sales and marketing"
    pl["B11"] = "General and administrative"
    pl["B12"] = "Operating profit"
    pl["B14"] = "Tax"
    pl["B15"] = "Net income"
    pl["B17"] = "Other operating cost"
    for i, c in enumerate(COLS):
        pl[f"{c}5"] = f"=Revenue!{c}8"
        pl[f"{c}6"] = f"=Costs!{c}10"
        pl[f"{c}7"] = f"={c}5-{c}6"
        pl[f"{c}8"] = f"=IF({c}5=0,0,{c}7/{c}5)"
        pl[f"{c}10"] = f"={c}5*0.18" if defects else f"={c}5*0.18*(1+Assumptions!$C$13)"  # defect: uplift unused
        pl[f"{c}11"] = f"={c}5*0.07+250000"
        pl[f"{c}12"] = f"={c}7-{c}10-{c}11-{c}17"
        pl[f"{c}14"] = f"=MAX(0,{c}12*0.21)" if defects else f"=MAX(0,{c}12*TaxRate)"  # defect: typed tax rate
        pl[f"{c}15"] = f"={c}12-{c}14"
        pl[f"{c}17"] = f"=Costs!{c}16" if defects else 0  # defect: points at a deleted row

    sm = wb.create_sheet("Summary")
    sm["B3"] = "Plan summary"
    sm["B5"] = "Total revenue 2027-2032"
    sm["C5"] = "=SUM('P&L'!C5:H5)"
    sm["B6"] = "Total net income 2027-2032"
    sm["C6"] = "=SUM('P&L'!C15:H15)"
    sm["B7"] = "Customers at end of 2032"
    sm["C7"] = "=Revenue!H6"
    sm["B8"] = "Gross margin 2032"
    sm["C8"] = "='P&L'!H8"
    sm["B9"] = "Net income 2032 after tax"
    sm["C9"] = "='P&L'!H15*(1-TaxRate)+'P&L'!H14*TaxRate"

    os.makedirs(os.path.dirname(path), exist_ok=True)
    wb.save(path)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "workbooks", "saas_plan.xlsx")
    build(out)
    build(os.path.join(HERE, "repaired", "saas_plan.xlsx"), defects=False)
    print(out)
