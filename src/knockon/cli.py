"""knockon command line."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from .gate import check_edit, resolve
from .parse import read_workbook
from .queries import Q, find, impact
from .risks import scan
from .store import Store, StoreLocked, build, is_current


def _default_store(xlsx: str) -> str:
    base, _ = os.path.splitext(xlsx)
    return base + ".rl"


def _table(rows: list[dict], cols: list[str], limit: int | None = None) -> str:
    rows = rows[:limit] if limit else rows
    if not rows:
        return "(none)"
    cells = [[("" if r.get(c) is None else str(r.get(c))) for c in cols] for r in rows]
    width = [min(60, max(len(c), *(len(x[i]) for x in cells))) for i, c in enumerate(cols)]
    line = lambda xs: "  ".join(x[:60].ljust(width[i]) for i, x in enumerate(xs))
    return "\n".join([line(cols), line(["-" * w for w in width])] + [line(x) for x in cells])


def _emit(args, data, human: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, indent=1, default=str))
    else:
        print(human)


def _open(path: str, scratch: bool = False) -> Store:
    """Open a store read-only, so queries never touch the file. scratch=True opens a private copy
    read-write instead, for commands that run (and roll back) transactions."""
    if path.endswith(".xlsx") or path.endswith(".xlsm"):
        store_path = _default_store(path)
        index(path, store_path, quiet=True)
        path = store_path
    if not os.path.exists(path):
        sys.exit(f"no store at {path}; run `knockon index <workbook.xlsx>` first")
    if scratch:
        return Store.scratch(path)
    return Store(path, read_only=True)


def index(xlsx: str, out: str | None, quiet: bool = False, force: bool = False) -> dict:
    out = out or _default_store(xlsx)
    if os.path.isdir(out):
        out = os.path.join(out, os.path.basename(_default_store(xlsx)))
    if os.path.splitext(out)[1].lower() in (".xlsx", ".xlsm", ".xls", ".csv"):
        sys.exit(f"refusing to write a store over {out}")
    try:
        current = is_current(out, xlsx)
    except StoreLocked as e:
        sys.exit(str(e))
    if current and not force:
        if not quiet:
            print(f"{out} is up to date with {xlsx} (same SHA-256); --force rebuilds it")
        return {"store": out, "up_to_date": True}
    t = time.perf_counter()
    g = read_workbook(xlsx)
    build(g, out)
    counts = g.counts()
    counts.update({"store": out, "seconds": round(time.perf_counter() - t, 3), "warnings": g.warnings[:20]})
    if not quiet:
        print(f"indexed {xlsx} -> {out} in {counts['seconds']}s")
        print("  " + ", ".join(f"{k}={v}" for k, v in counts.items() if isinstance(v, int)))
        for w in g.warnings[:5]:
            print("  warning:", w)
    return counts


def cmd_index(args) -> None:
    data = index(args.workbook, args.out, quiet=args.json, force=args.force)
    if args.json:
        print(json.dumps(data, indent=1))



def _key(store: Store, ref: str) -> str:
    k = resolve(store, ref)
    if k is None:
        sys.exit(f"no cell matches '{ref}'")
    return k


def cmd_impact(args) -> None:
    s = _open(args.store)
    key = _key(s, args.cell)
    rows = impact(s, key)
    outs = [r for r in rows if r["is_output"]]
    human = (f"{key}: {len(rows)} cell(s) downstream, {len(outs)} of them output(s)\n\n"
             + _table(rows, ["cell", "label", "formula", "is_output"], args.limit))
    _emit(args, {"cell": key, "downstream": rows}, human)


def cmd_lineage(args) -> None:
    s = _open(args.store)
    key = _key(s, args.cell)
    rows = s.run(Q["lineage"], {"key": key})
    consts = s.run(Q["lineage_constants"], {"key": key})
    inputs = [r for r in rows if r["kind"] == "input"]
    human = (f"{key}: built from {len(rows)} cell(s), {len(inputs)} typed input(s)\n\n"
             + _table(inputs, ["cell", "label", "value"], args.limit)
             + (f"\n\ntyped numbers inside formulas on this lineage:\n" + _table(consts, ["cell", "formula", "constant"], args.limit)
                if consts else ""))
    _emit(args, {"cell": key, "upstream": rows, "constants": consts}, human)


def cmd_why(args) -> None:
    s = _open(args.store)
    src, dst = _key(s, args.source), _key(s, args.target)
    rows = s.run(Q["why"], {"source": src, "target": dst})
    if not rows:
        human = f"no dependency path: {dst} does not depend on {src}"
    else:
        p, hops = rows[0]["path"], rows[0]["hops"]
        human = p[0] + "".join(f"\n  -[{h}]-> {n}" for h, n in zip(hops, p[1:]))
    _emit(args, {"source": src, "target": dst, "path": rows[0] if rows else None}, human)


def cmd_find(args) -> None:
    s = _open(args.store)
    rows = find(s, args.text, args.limit)
    shown = [r | {"matched_by": "+".join(r["matched_by"]), "similarity": r["header_similarity"]} for r in rows]
    _emit(args, rows, _table(shown, ["cell", "label", "formula", "matched_by", "similarity"]))


def cmd_risks(args) -> None:
    s = _open(args.store)
    fs = scan(s)
    human = "\n".join(f"[{f.severity:6}] {f.rule:24} {f.detail}" for f in fs) or "no findings"
    _emit(args, [f.to_dict() for f in fs], human)


def cmd_check(args) -> None:
    s = _open(args.store)
    res = check_edit(s, args.input, args.expect)
    lines = [f"{res.get('input')} ({res.get('label')}) = {res.get('value')}: {res.get('downstream')} cell(s) downstream"]
    for t in res.get("targets", []):
        lines.append(f"  -> {t['target']} ({t.get('label', '')}): {t['verdict'].upper()}")
        if t.get("path"):
            lines.append("     path: " + " <- ".join(t["path"]))
    for w in res.get("warnings", []):
        if w not in res.get("read_as", []):  # the target line already shows the cell and its label
            lines.append("  ! " + w)
    lines.append("OK" if res.get("ok") else "NOT OK")
    _emit(args, res, "\n".join(lines))
    if args.strict and not res.get("ok"):
        sys.exit(2)


def cmd_whatif(args) -> None:
    from .whatif import whatif

    s = _open(args.store, scratch=True)
    key = _key(s, args.cell)
    res = whatif(s, key, args.new)
    lines = [f"{key} ({res['label']}): {res['before']}  ->  {res['after']}",
             f"  inputs feeding this cell: {res['inputs_before']} -> {res['inputs_after']}",
             f"  outputs below this cell: {len(res['outputs_below'])}"]
    lines += ["  ! " + w for w in res["warnings"]]
    lines += [f"  resolved: {r['rule']} at {r['cell']}" for r in res["resolved_findings"]]
    lines.append("  (simulated in a Relate transaction and rolled back; the store is unchanged)")
    _emit(args, res, "\n".join(lines))


def cmd_review(args) -> None:
    from .review import review

    gb, ga = read_workbook(args.before), read_workbook(args.after)
    with Store.temporary("before.rl") as sb, Store.temporary("after.rl") as sa:
        sb.load(gb)
        sa.load(ga)
        rv = review(gb, sb, ga, sa)
    lines = [f"{len(rv.changes)} changed cell(s), {len(rv.outputs_reached())} output(s) reached"]
    for c in rv.changes[: args.limit]:
        lines.append(f"  {c.change:17} {c.cell} ({c.label}): {c.before} -> {c.after}; "
                     f"{c.downstream} downstream, {len(c.outputs)} output(s)")
    for f in rv.new_findings:
        lines.append(f"  NEW [{f.severity}] {f.rule}: {f.detail}")
    for f in rv.resolved_findings:
        lines.append(f"  resolved {f['rule']} at {f['cell']}")
    data = {"changes": [c.__dict__ for c in rv.changes], "outputs_reached": rv.outputs_reached(),
            "new_findings": [f.to_dict() for f in rv.new_findings], "resolved_findings": rv.resolved_findings}
    _emit(args, data, "\n".join(lines))


def cmd_cypher(args) -> None:
    s = _open(args.store)
    rows = s.run(args.query)
    cols = list(rows[0].keys()) if rows else []
    _emit(args, rows, _table(rows, cols, args.limit))


def cmd_bench(args) -> None:
    from .bench import run

    rows = run(args.workbooks, args.out, max_inputs=args.max_inputs)
    cols = ["workbook", "formulas", "inputs_tested", "changed_cells", "recall", "precision", "one_hop_recall",
            "median_graph_ms", "median_recalc_ms"]
    _emit(args, rows, _table(rows, cols))
    if args.out and not args.json:
        with open(args.out) as fh:
            st = json.load(fh)["strata"]
        print("\npooled over all workbooks (inputs whose downstream holds INDIRECT/OFFSET reported apart):")
        print(_table(st, ["stratum", "inputs", "changed_cells", "recall", "precision", "one_hop_recall"]))


def cmd_report(args) -> None:
    from .report import build

    s = _open(args.store)
    out = args.out or os.path.splitext(s.path)[0] + ".html"
    res = build(s, args.title or os.path.basename(os.path.splitext(s.path)[0]), out)
    _emit(args, res, f"wrote {res['out']}: {res['findings']} finding(s), {res['nodes']} cells drawn")


def cmd_mcp(args) -> None:
    from .mcp_server import serve

    serve(args.store)


def cmd_gate_eval(args) -> None:
    from .gate_eval import run

    data = run(args.tasks, args.workbooks, args.repaired, args.out)
    lines = []
    for variant, s in data["summary"].items():
        lines.append(f"{variant}: {s['requests']} requests; truth silent={s['silent']} partial={s['partial']} "
                     f"wrong_value={s['wrong_value']} correct={s['correct']}; gate correct {s['gate_correct']}/"
                     f"{s['requests']}; wrong answers flagged {s['wrong_answers_flagged']}/"
                     f"{s['wrong_answers_without_gate']}; false alarms {s['false_alarms']}")
    _emit(args, data["summary"], "\n".join(lines))


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="knockon", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(fn=fn)
        sp.add_argument("--json", action="store_true", help="machine-readable output")
        return sp

    sp = add("index", cmd_index, "read an .xlsx into a Relate store (.rl)")
    sp.add_argument("workbook")
    sp.add_argument("-o", "--out", help="store path or folder (default: next to the workbook, .rl)")
    sp.add_argument("--force", action="store_true", help="rebuild even if the store matches the workbook")

    for name, fn, h in (("impact", cmd_impact, "cells downstream of a cell"),
                        ("lineage", cmd_lineage, "inputs and typed numbers upstream of a cell")):
        sp = add(name, fn, h)
        sp.add_argument("store", help=".rl store or .xlsx workbook")
        sp.add_argument("cell", help="cell key like 'P&L!H15' or label text like 'net income 2032'")
        sp.add_argument("--limit", type=int, default=40)

    sp = add("why", cmd_why, "shortest dependency path from one cell to another")
    sp.add_argument("store")
    sp.add_argument("source")
    sp.add_argument("target")

    sp = add("find", cmd_find, "find cells by row/column header text")
    sp.add_argument("store")
    sp.add_argument("text")
    sp.add_argument("--limit", type=int, default=10)

    sp = add("risks", cmd_risks, "risk findings")
    sp.add_argument("store")

    sp = add("check", cmd_check, "pre-edit gate: will changing INPUT move the EXPECTed cells?")
    sp.add_argument("store")
    sp.add_argument("input")
    sp.add_argument("--expect", action="append", default=[], help="cell or label that should move (repeatable)")
    sp.add_argument("--strict", action="store_true", help="exit 2 unless every expected cell is reached cleanly")

    sp = add("whatif", cmd_whatif, "simulate a new formula or value in a transaction, then roll back")
    sp.add_argument("store")
    sp.add_argument("cell")
    sp.add_argument("new", help="new formula ('=...') or value")

    sp = add("review", cmd_review, "review an edit: diff two workbook versions and trace the changes")
    sp.add_argument("before")
    sp.add_argument("after")
    sp.add_argument("--limit", type=int, default=40)

    sp = add("cypher", cmd_cypher, "run a read-only Cypher query against a store")
    sp.add_argument("store")
    sp.add_argument("query")
    sp.add_argument("--limit", type=int, default=50)

    sp = add("bench", cmd_bench, "compare graph impact with recalculation (needs the verify extra)")
    sp.add_argument("workbooks", nargs="+")
    sp.add_argument("--out", default=None)
    sp.add_argument("--max-inputs", type=int, default=40)

    sp = add("report", cmd_report, "write a self-contained HTML page with findings and the dependency graph")
    sp.add_argument("store", help=".rl store or .xlsx workbook")
    sp.add_argument("-o", "--out", help="output .html (default: next to the store)")
    sp.add_argument("--title")

    sp = add("mcp", cmd_mcp, "serve the tools to an MCP client over stdio")
    sp.add_argument("store", help=".rl store or .xlsx workbook")

    sp = add("gate-eval", cmd_gate_eval, "evaluate the pre-edit gate on scripted edit requests (needs verify extra)")
    sp.add_argument("--tasks", default="examples/tasks/edit_tasks.json")
    sp.add_argument("--workbooks", default="examples/workbooks")
    sp.add_argument("--repaired", default="examples/repaired")
    sp.add_argument("--out", default="results/gate_eval.json")

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
