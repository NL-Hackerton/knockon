"""A single self-contained HTML page: findings, and the dependency graph laid out like the sheets."""

from __future__ import annotations

import html
import json
import os
from importlib import resources

from .risks import scan
from .store import Store

_CELL_EDGES = """
MATCH (a:Cell)-[:READS]->(b:Cell) RETURN a.key AS a, b.key AS b
UNION
MATCH (a:Cell)-[:READS]->(:Range)-[:CONTAINS]->(b:Cell) RETURN a.key AS a, b.key AS b
UNION
MATCH (a:Cell)-[:READS]->(:Name)-[:REFERS_TO]->(b:Cell) RETURN a.key AS a, b.key AS b
"""

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Knock-On report: {title}</title>
<style>
body{{font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;color:#1d2433}}
header{{padding:16px 24px;border-bottom:1px solid #dde2ea}}
h1{{font-size:20px;margin:0 0 4px}} .sub{{color:#5b6475}}
main{{display:grid;grid-template-columns:minmax(360px,32%) 1fr;height:calc(100vh - 74px)}}
#list{{overflow:auto;padding:12px 16px;border-right:1px solid #dde2ea}}
#cy{{width:100%;height:100%}}
.f{{padding:8px 10px;border:1px solid #e3e7ee;border-radius:6px;margin:0 0 8px;cursor:pointer}}
.f:hover{{border-color:#8aa1c4}} .high{{border-left:4px solid #c62828}} .medium{{border-left:4px solid #ef8f00}}
.low{{border-left:4px solid #8a94a6}} .rule{{font-weight:600}} .cell{{font-family:ui-monospace,monospace;color:#33507a}}
.legend span{{display:inline-block;margin-right:12px}} .dot{{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px;vertical-align:-1px}}
</style></head><body>
<header><h1>{title}</h1><div class="sub">{summary}</div>
<div class="legend sub"><span><i class="dot" style="background:#2e7d32"></i>input</span>
<span><i class="dot" style="background:#90a4ae"></i>formula</span><span><i class="dot" style="background:#1565c0"></i>output</span>
<span><i class="dot" style="background:#c62828"></i>finding</span><span>Click a finding to highlight its cells and what they reach.</span></div></header>
<main><div id="list">{findings}</div><div id="cy"></div></main>
<script>{cytoscape}</script>
<script>
const data = {data};
const cy = cytoscape({{container: document.getElementById('cy'), elements: data.elements, layout: {{name: 'preset'}},
  wheelSensitivity: 0.2,
  style: [
    {{selector: 'node', style: {{'width': 9, 'height': 9, 'background-color': '#90a4ae', 'label': '', 'font-size': 7}}}},
    {{selector: 'node[kind="input"]', style: {{'background-color': '#2e7d32'}}}},
    {{selector: 'node[?output]', style: {{'background-color': '#1565c0', 'width': 12, 'height': 12}}}},
    {{selector: 'node[?flag]', style: {{'background-color': '#c62828', 'width': 12, 'height': 12}}}},
    {{selector: 'node.sheet', style: {{'shape': 'round-rectangle', 'background-opacity': 0.04, 'border-width': 1,
      'border-color': '#c5ccd8', 'label': 'data(label)', 'font-size': 14, 'text-valign': 'top', 'color': '#5b6475'}}}},
    {{selector: 'edge', style: {{'width': 0.6, 'line-color': '#c9d1dc', 'curve-style': 'straight', 'target-arrow-shape': 'none'}}}},
    {{selector: '.hl', style: {{'background-color': '#ef6c00', 'line-color': '#ef6c00', 'width': 2, 'z-index': 9}}}},
    {{selector: 'node.hl', style: {{'label': 'data(id)', 'width': 12, 'height': 12}}}},
    {{selector: '.dim', style: {{'opacity': 0.15}}}}
  ]}});
cy.on('tap', 'node', e => {{ const n = e.target; if (n.hasClass('sheet')) return; select([n.id()]); }});
function select(keys) {{
  cy.elements().removeClass('hl dim');
  const seed = cy.collection(keys.map(k => cy.getElementById(k)).filter(n => n.length));
  // edges point from a formula to what it reads, so everything downstream is a predecessor
  const down = seed.predecessors();
  cy.elements().not('.sheet').addClass('dim'); seed.union(down).removeClass('dim').addClass('hl');
  if (seed.length) cy.animate({{fit: {{eles: seed.union(down).union(seed.union(down).parents()), padding: 50}}}}, {{duration: 300}});
}}
document.querySelectorAll('.f').forEach(el => el.addEventListener('click', () => select(JSON.parse(el.dataset.cells))));
</script></body></html>
"""

def _script_json(data) -> str:
    """JSON safe to place inside <script>: workbook text cannot close the block."""
    return (json.dumps(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))



def build(store: Store, title: str, out: str, max_nodes: int = 6000) -> dict:
    findings = scan(store)
    cells = store.run("MATCH (c:Cell) WHERE c.kind IN ['formula', 'input', 'empty'] "
                      "RETURN c.key AS key, c.sheet AS sheet, c.row AS row, c.col AS col, c.kind AS kind, "
                      "c.label AS label, NOT EXISTS { (c)<-[:READS|CONTAINS|REFERS_TO]-() } AS unread")
    edges = store.run(_CELL_EDGES)
    used = {e["a"] for e in edges} | {e["b"] for e in edges}
    cells = [c for c in cells if c["key"] in used][:max_nodes]
    keep = {c["key"] for c in cells}
    flagged = {m for f in findings if f.severity == "high" for m in (f.data.get("cells") or [f.cell])}
    flagged |= {f.data["missed"] for f in findings if f.rule == "range_gap"}

    order = [r["name"] for r in store.run("MATCH (s:Sheet) RETURN s.name AS name ORDER BY s.index")]
    present = {c["sheet"] for c in cells}
    sheets = [s for s in order if s in present] + sorted(present - set(order))
    width = {s: max(c["col"] for c in cells if c["sheet"] == s) for s in sheets}
    x0, offsets = 0, {}
    for s in sheets:
        offsets[s] = x0
        x0 += (width[s] + 3) * 34
    elements = [{"data": {"id": f"sheet::{s}", "label": s}, "classes": "sheet"} for s in sheets]
    for c in cells:
        elements.append({"data": {"id": c["key"], "parent": f"sheet::{c['sheet']}", "kind": c["kind"],
                                  "output": bool(c["unread"] and c["kind"] == "formula"),
                                  "flag": c["key"] in flagged, "label": c["label"] or ""},
                         "position": {"x": offsets[c["sheet"]] + c["col"] * 34, "y": c["row"] * 22}})
    for i, e in enumerate(edges):
        if e["a"] in keep and e["b"] in keep:
            elements.append({"data": {"id": f"e{i}", "source": e["a"], "target": e["b"]}})

    items = []
    for f in findings:
        cells_ = f.data.get("cells") or [f.cell]
        if f.rule == "range_gap":
            cells_ = [f.data["missed"]] + f.data["readers"]
        items.append(f'<div class="f {f.severity}" data-cells=\'{html.escape(json.dumps(cells_))}\'>'
                     f'<div class="rule">{html.escape(f.rule.replace("_", " "))} '
                     f'<span class="cell">{html.escape(f.cell)}</span></div>'
                     f'<div>{html.escape(f.detail)}</div></div>')
    counts = store.run("MATCH (c:Cell) RETURN c.kind AS kind, count(*) AS n")
    n = {r["kind"]: r["n"] for r in counts}
    high = sum(1 for f in findings if f.severity == "high")
    summary = (f"{n.get('formula', 0):,} formulas, {n.get('input', 0):,} typed values, {len(edges):,} cell-to-cell "
               f"dependencies; {len(findings)} findings ({high} high). Graph: Relate store {os.path.basename(store.path)}.")
    asset = resources.files("knockon").joinpath("assets/cytoscape.min.js").read_text(encoding="utf-8")
    page = _PAGE.format(title=html.escape(title), summary=html.escape(summary),
                        findings="\n".join(items) or "<p>No findings.</p>",
                        cytoscape=asset, data=_script_json({"elements": elements}))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(page)
    return {"out": out, "findings": len(findings), "nodes": len(cells), "edges": len(edges)}
