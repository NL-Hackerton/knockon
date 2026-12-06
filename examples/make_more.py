"""Build two more synthetic workbooks for the gate evaluation.

headcount_budget.xlsx  - a department budget. Defects: the total salary SUM stops one row short
                         (the last department is outside the range), and one department types the
                         benefits rate (0.3) instead of reading the input.
loan_schedule.xlsx     - a 10-year loan schedule. Defect: year 6 interest was pasted as a value over
                         its formula, so the interest-rate input stops reaching years 6-10.
"""

from __future__ import annotations

import os

import openpyxl
from openpyxl.workbook.defined_name import DefinedName

HERE = os.path.dirname(os.path.abspath(__file__))


def headcount(path: str, defects: bool = True) -> None:
    wb = openpyxl.Workbook()
    a = wb.active
    a.title = "Inputs"
    a["B2"] = "Headcount budget FY2027 (synthetic)"
    for r, (label, v) in enumerate([("Benefits rate", 0.30), ("Annual raise", 0.035), ("Payroll tax rate", 0.0765),
                                    ("Equipment per hire", 2400), ("Months in year", 12)], start=4):
        a[f"B{r}"] = label
        a[f"C{r}"] = v
    wb.defined_names["Benefits"] = DefinedName("Benefits", attr_text="Inputs!$C$4")

    d = wb.create_sheet("Departments")
    heads = ["Department", "Headcount", "Base salary", "Salary after raise", "Benefits", "Payroll tax", "Total cost"]
    for i, h in enumerate(heads):
        d.cell(row=3, column=2 + i, value=h)
    depts = [("Engineering", 42, 152000), ("Product", 9, 141000), ("Design", 7, 118000), ("Sales", 23, 96000),
             ("Marketing", 11, 104000), ("Support", 16, 71000), ("Finance", 6, 112000), ("People", 5, 98000)]
    for i, (name, hc, sal) in enumerate(depts):
        r = 4 + i
        d[f"B{r}"] = name
        d[f"C{r}"] = hc
        d[f"D{r}"] = sal
        d[f"E{r}"] = f"=D{r}*(1+Inputs!$C$5)"
        d[f"F{r}"] = f"=C{r}*E{r}*Benefits"
        d[f"G{r}"] = f"=C{r}*E{r}*Inputs!$C$6"
        d[f"H{r}"] = f"=C{r}*E{r}+F{r}+G{r}"
    if defects:
        d["F7"] = "=C7*E7*0.3"  # defect: Sales types the benefits rate
    last = 4 + len(depts) - 1
    d[f"B{last + 2}"] = "Total"
    d[f"C{last + 2}"] = f"=SUM(C4:C{last})"
    d[f"H{last + 2}"] = f"=SUM(H4:H{last - 1 if defects else last})"  # defect: range stops one row short

    s = wb.create_sheet("Summary")
    s["B3"] = "Total people cost"
    s["C3"] = f"=Departments!H{last + 2}"
    s["B4"] = "Total headcount"
    s["C4"] = f"=Departments!C{last + 2}"
    s["B5"] = "Equipment budget"
    s["C5"] = f"=Departments!C{last + 2}*Inputs!C7"
    s["B6"] = "Total budget"
    s["C6"] = "=C3+C5"
    s["B7"] = "Cost per head"
    s["C7"] = "=C6/C4"
    wb.save(path)


def loan(path: str, defects: bool = True) -> None:
    wb = openpyxl.Workbook()
    a = wb.active
    a.title = "Terms"
    a["B2"] = "Equipment loan (synthetic)"
    for r, (label, v) in enumerate([("Principal", 2500000), ("Interest rate", 0.065), ("Years", 10),
                                    ("Fee rate", 0.01)], start=4):
        a[f"B{r}"] = label
        a[f"C{r}"] = v
    sch = wb.create_sheet("Schedule")
    for i, h in enumerate(["Year", "Opening", "Interest", "Payment", "Principal repaid", "Closing"]):
        sch.cell(row=3, column=2 + i, value=h)
    for y in range(1, 11):
        r = 3 + y
        sch[f"B{r}"] = y
        sch[f"C{r}"] = "=Terms!$C$4" if y == 1 else f"=G{r - 1}"
        sch[f"D{r}"] = f"=C{r}*Terms!$C$5"
        sch[f"E{r}"] = "=PMT(Terms!$C$5,Terms!$C$6,-Terms!$C$4)"
        sch[f"F{r}"] = f"=E{r}-D{r}"
        sch[f"G{r}"] = f"=C{r}-F{r}"
    if defects:
        sch["D9"] = 101237.42  # defect: year 6 interest pasted as a value
    s = wb.create_sheet("Summary")
    s["B3"] = "Total interest"
    s["C3"] = "=SUM(Schedule!D4:D13)"
    s["B4"] = "Total payments"
    s["C4"] = "=SUM(Schedule!E4:E13)"
    s["B5"] = "Upfront fee"
    s["C5"] = "=Terms!C4*Terms!C7"
    s["B6"] = "Total cost of borrowing"
    s["C6"] = "=C3+C5"
    s["B7"] = "Balance after year 10"
    s["C7"] = "=Schedule!G13"
    wb.save(path)


if __name__ == "__main__":
    for folder, defects in (("workbooks", True), ("repaired", False)):
        out = os.path.join(HERE, folder)
        os.makedirs(out, exist_ok=True)
        headcount(os.path.join(out, "headcount_budget.xlsx"), defects)
        loan(os.path.join(out, "loan_schedule.xlsx"), defects)
    print(os.path.join(HERE, "workbooks"))
