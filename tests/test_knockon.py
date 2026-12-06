"""Behaviour tests on the demo workbooks (built fresh into a temp dir)."""

from __future__ import annotations

import os
import sys

import pytest

from knockon import refs
from knockon.gate import check_edit
from knockon.parse import read_workbook
from knockon.queries import Q
from knockon.risks import scan
from knockon.store import Store
from knockon.whatif import whatif

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "examples"))
import make_demo  # noqa: E402
import make_more  # noqa: E402


@pytest.fixture(scope="module")
def books(tmp_path_factory):
    d = tmp_path_factory.mktemp("books")
    make_demo.build(str(d / "saas_plan.xlsx"))
    make_more.headcount(str(d / "headcount_budget.xlsx"))
    make_more.loan(str(d / "loan_schedule.xlsx"))
    make_demo.build(str(d / "saas_fixed.xlsx"), defects=False)
    return d


def _store(books, name, tmp_path):
    s = Store.create(str(tmp_path / (name + ".rl")))
    s.load(read_workbook(str(books / (name + ".xlsx"))))
    return s


def test_refs_parse_sheet_qualified_ranges_and_names():
    r = refs.classify("'P&L'!$C$5:H5", "Summary")
    assert r.kind == "area" and r.area.key == "P&L!C5:H5"
    assert refs.classify("TaxRate", "P&L").kind == "name"
    assert refs.classify("[1]Sheet1!A1", "S").kind == "external"
    assert refs.classify("A:A", "S").area.r2 == refs.MAX_ROW


def test_relative_signature_is_shared_by_copies_and_shift_moves_relative_parts():
    assert refs.relative_signature("=C5*0.18", 10, 3) == refs.relative_signature("=D5*0.18", 10, 4)
    assert refs.relative_signature("=$C$5", 1, 1) != refs.relative_signature("=$D$5", 1, 2)
    assert refs.shift("G5*(1-Churn)+$C$5", 0, 1) == "H5*(1-Churn)+$C$5"


def test_impact_crosses_sheets_ranges_and_named_ranges(books, tmp_path):
    s = _store(books, "saas_plan", tmp_path)
    down = {r["cell"] for r in s.run(Q["impact"], {"key": "Assumptions!C6"})}
    # Churn is read through the defined name Churn, then through ranges into Summary.
    assert {"Revenue!C6", "Summary!C5", "Summary!C7"} <= down
    assert "Assumptions!C12" not in down


def test_find_resolves_header_text_with_typos_and_run_together_words(books, tmp_path):
    from knockon.gate import resolve

    s = _store(books, "saas_plan", tmp_path)
    assert resolve(s, "net income 2032") == "P&L!H15"
    assert resolve(s, "netincome 2032") == "P&L!H15"
    assert resolve(s, "taxrate") == "Assumptions!C12"
    assert resolve(s, "qqqq zzzz") is None


def test_cell_references_resolve_exactly_and_are_never_guessed(books, tmp_path):
    from knockon.gate import resolve

    s = _store(books, "saas_plan", tmp_path)
    assert resolve(s, "assumptions!c12") == "Assumptions!C12"
    assert resolve(s, "'Assumptions'!$C$12") == "Assumptions!C12"
    assert resolve(s, "Assumptions!C99") is None
    assert resolve(s, "Nosuchsheet!A1") is None


def test_risk_rules_find_every_seeded_defect(books, tmp_path):
    found = {(f.rule, f.cell) for f in scan(_store(books, "saas_plan", tmp_path))}
    assert ("inconsistent_formula", "Revenue!H6") in found
    assert ("constant_shadows_input", "P&L!C14") in found
    assert ("constant_shadows_input", "Costs!D8") in found
    assert ("blank_reference", "P&L!C17") in found
    assert ("unused_input", "Assumptions!C13") in found
    hc = {(f.rule, f.data.get("missed", f.cell)) for f in scan(_store(books, "headcount_budget", tmp_path))}
    assert ("range_gap", "Departments!H11") in hc
    loan = {(f.rule, f.cell) for f in scan(_store(books, "loan_schedule", tmp_path))}
    assert ("pasted_value", "Schedule!D9") in loan


def test_repaired_model_has_no_high_findings(books, tmp_path):
    assert [f for f in scan(_store(books, "saas_fixed", tmp_path)) if f.severity == "high"] == []


@pytest.mark.parametrize("inp,target,verdict", [
    ("tax rate", "net income 2032", "no_effect"),
    ("Assumptions!C10", "P&L!H6", "partial"),
    ("Assumptions!C8", "Summary!C5", "caution"),
])
def test_gate_verdicts(books, tmp_path, inp, target, verdict):
    res = check_edit(_store(books, "saas_plan", tmp_path), inp, [target])
    assert res["targets"][0]["verdict"] == verdict
    assert res["ok"] is False


def test_gate_reaches_on_repaired_model(books, tmp_path):
    res = check_edit(_store(books, "saas_fixed", tmp_path), "tax rate", ["net income 2032"])
    assert res["targets"][0]["verdict"] == "reaches" and res["ok"]


def _snapshot(s: Store) -> tuple:
    nodes = s.run("MATCH (n) RETURN labels(n)[0] AS l, n.key AS k, n.formula AS f, n.value AS v ORDER BY l, k")
    rels = s.run("MATCH (a)-[r]->(b) RETURN a.key AS a, type(r) AS t, b.key AS b ORDER BY a, t, b")
    return tuple(tuple(sorted(r.items())) for r in nodes), tuple(tuple(sorted(r.items())) for r in rels)


def test_whatif_rolls_back_and_leaves_the_graph_unchanged(books, tmp_path):
    s = _store(books, "saas_plan", tmp_path)
    before = _snapshot(s)
    res = whatif(s, "P&L!H14", "=MAX(0,H12*TaxRate)")
    assert any(i["cell"] == "Assumptions!C12" for i in res["inputs_gained"])
    assert _snapshot(s) == before
    # and after reopening the file
    s.close()
    s = Store(str(tmp_path / "saas_plan.rl"))
    assert _snapshot(s) == before


def test_whatif_value_over_formula_reports_lost_inputs(books, tmp_path):
    res = whatif(_store(books, "saas_plan", tmp_path), "Revenue!E8", "4500000")
    assert res["inputs_after"] == 0 and len(res["inputs_lost"]) == res["inputs_before"] > 0
    assert any("overwrites the formula" in w for w in res["warnings"])


def test_bench_recall_against_recalculation(books, tmp_path):
    pytest.importorskip("formualizer")
    from knockon.bench import bench_workbook

    res = bench_workbook(str(books / "saas_plan.xlsx"), store_path=str(tmp_path / "b.rl")).totals()
    assert res["recall"] == 1.0 and res["inputs_tested"] > 0


def test_frontier_walk_matches_quantified_path_query(books, tmp_path):
    from knockon.queries import impact

    s = _store(books, "saas_plan", tmp_path)
    for r in s.run(Q["inputs"]):
        qpp = {(x["cell"], x["is_output"]) for x in s.run(Q["impact"], {"key": r["cell"]})}
        assert {(x["cell"], x["is_output"]) for x in impact(s, r["cell"])} == qpp


def test_multi_cell_array_formula_members_depend_on_the_anchor(tmp_path):
    import openpyxl
    from openpyxl.worksheet.formula import ArrayFormula

    from knockon.queries import impact

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    for i in range(1, 4):
        ws[f"A{i}"] = i
    ws["C1"] = ArrayFormula("C1:E1", "=TRANSPOSE(A1:A3)")
    ws["G1"] = "=E1*2"
    path = str(tmp_path / "arr.xlsx")
    wb.save(path)
    s = Store.create(str(tmp_path / "arr.rl"))
    s.load(read_workbook(path))
    assert {"S!C1", "S!D1", "S!E1", "S!G1"} <= {r["cell"] for r in impact(s, "S!A2")}


def test_circular_references_through_ranges_and_self(tmp_path):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"], ws["A2"], ws["C1"] = "=B1+1", "=SUM(A1:A2)", 3, "=C1"
    path = str(tmp_path / "cyc.xlsx")
    wb.save(path)
    s = Store.create(str(tmp_path / "cyc.rl"))
    s.load(read_workbook(path))
    cycles = sorted(tuple(f.data["cells"]) for f in scan(s) if f.rule == "circular_reference")
    assert cycles == [("S!A1", "S!B1"), ("S!C1",)]


def test_indirect_and_offset_are_reported_as_dynamic(tmp_path):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["A2"], ws["B1"] = 5, 7, "A2"
    ws["C1"] = "=INDIRECT(B1)*2"
    ws["C2"] = "=SUM(OFFSET(A1,0,0,2,1))"
    ws["D1"] = "=C1+C2"
    path = str(tmp_path / "dyn.xlsx")
    wb.save(path)
    s = Store.create(str(tmp_path / "dyn.rl"))
    s.load(read_workbook(path))
    dyn = {f.cell for f in scan(s) if f.rule == "dynamic_reference"}
    assert dyn == {"S!C1", "S!C2"}


def _one_sheet(tmp_path, name, cells, sheet="S", extra=None):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    for k, v in cells.items():
        ws[k] = v
    if extra:
        extra(wb)
    path = str(tmp_path / f"{name}.xlsx")
    wb.save(path)
    s = Store.create(str(tmp_path / f"{name}.rl"))
    s.load(read_workbook(path))
    return s


def test_ref_errors_are_found_bare_and_sheet_qualified(tmp_path):
    s = _one_sheet(tmp_path, "referr", {"B1": 0.5, "B2": "=#REF!+B1", "B3": "=Other!#REF!+B1", "B5": "=B2+B3"},
                   extra=lambda wb: wb.create_sheet("Other"))
    assert {f.cell for f in scan(s) if f.rule == "ref_error"} == {"S!B2", "S!B3"}
    assert check_edit(s, "S!B1", ["S!B5"])["targets"][0]["verdict"] != "reaches"


def test_percent_literal_counts_as_a_typed_copy_of_the_input(tmp_path):
    s = _one_sheet(tmp_path, "pct", {"A1": "Tax rate", "B1": 0.21, "A2": "Pretax", "B2": 1000,
                                     "A3": "Tax", "B3": "=B2*21%", "A4": "Net", "B4": "=B2-B3+B1*0"})
    assert check_edit(s, "S!B1", ["S!B4"])["targets"][0]["verdict"] == "partial"


def test_pattern_rules_work_on_sheets_named_like_cells(tmp_path):
    def data(wb):
        d = wb.create_sheet("Q1")
        for c in "BCDEFG":
            d[f"{c}2"] = 10

    cells = {"B1": 1.5} | {f"{c}3": f"='Q1'!{c}2*$B$1" for c in "BCDEFG"} | {"E3": 15, "H3": "=SUM(B3:G3)"}
    s = _one_sheet(tmp_path, "q1", cells, sheet="Calc", extra=data)
    assert ("pasted_value", "Calc!E3") in {(f.rule, f.cell) for f in scan(s)}
    assert refs.shift("'Q1'!B2", 0, 1) == "'Q1'!C2"


def test_index_into_a_folder_keeps_the_folder(books, tmp_path):
    from knockon.cli import index

    out = tmp_path / "out"
    out.mkdir()
    (out / "notes.txt").write_text("keep")
    index(str(books / "saas_plan.xlsx"), str(out), quiet=True)
    assert sorted(os.listdir(out)) == ["notes.txt", "saas_plan.rl"]
