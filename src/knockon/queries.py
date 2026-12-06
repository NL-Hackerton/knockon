"""Named Cypher queries. The CLI, the MCP server, the report and the README all use these."""

from __future__ import annotations

from .store import DEPENDS

Q: dict[str, str] = {
    # Everything downstream of one cell: the cells whose value can change if it changes.
    "impact": f"""
MATCH (x:Cell {{key: $key}})<-[:{DEPENDS}]-+(d:Cell)
WITH DISTINCT d
OPTIONAL MATCH (d)<-[:{DEPENDS}]-(nxt)
WITH d, count(nxt) AS readers
RETURN d.key AS cell, d.label AS label, d.formula AS formula, d.value AS value, readers = 0 AS is_output
ORDER BY is_output DESC, d.sheet, d.row, d.col
""",
    # Everything upstream of one cell: what its value is built from.
    "lineage": f"""
MATCH (x:Cell {{key: $key}})-[:{DEPENDS}]->+(p:Cell)
WITH DISTINCT p
RETURN p.key AS cell, p.label AS label, p.kind AS kind, p.formula AS formula, p.value AS value
ORDER BY p.kind, p.sheet, p.row, p.col
""",
    # Hardcoded numbers inside formulas that feed a given output.
    "lineage_constants": f"""
MATCH (x:Cell {{key: $key}})
MATCH (x)-[:{DEPENDS}]->*(p:Cell)-[:USES_CONSTANT]->(k:Constant)
WHERE NOT k.value IN [0, 1, -1]
RETURN DISTINCT p.key AS cell, p.label AS label, p.formula AS formula, k.value AS constant
ORDER BY p.key
""",
    # One shortest dependency path, for "why does A affect B?".
    "why": f"""
MATCH (src:Cell {{key: $source}}) MATCH (dst:Cell {{key: $target}})
MATCH p = shortestPath((dst)-[:{DEPENDS}*]->(src))
RETURN [n IN nodes(p) | coalesce(n.key, n.name)] AS path,
       [r IN relationships(p) | type(r)] AS hops
""",
    "find": """
CALL db.index.fulltext.queryNodes('cell_label', $text) YIELD node, score
WHERE node.kind IN ['input', 'formula']
RETURN node.key AS cell, node.label AS label, node.kind AS kind, node.formula AS formula, node.value AS value, score
ORDER BY score DESC LIMIT $limit
""",
    # Outputs: formula cells nothing else reads. Inputs: typed values some formula reads.
    "outputs": f"""
MATCH (c:Cell {{kind: 'formula'}})
WHERE NOT (c)<-[:{DEPENDS}]-()
OPTIONAL MATCH (c)-[:{DEPENDS}]->+(p:Cell {{kind: 'input'}})
WITH c, count(DISTINCT p) AS inputs
RETURN c.key AS cell, c.label AS label, c.value AS value, inputs
ORDER BY inputs DESC, c.sheet, c.row, c.col
""",
    "inputs": f"""
MATCH (c:Cell {{kind: 'input'}})<-[:{DEPENDS}]-()
WITH DISTINCT c
RETURN c.key AS cell, c.label AS label, c.value AS value
ORDER BY c.sheet, c.row, c.col
""",
    "summary": """
MATCH (n) WITH labels(n)[0] AS label, count(*) AS n RETURN label, n ORDER BY label
""",
    # Vector + graph: the headers closest to the query (hashed-trigram vectors, cosine), then the cells filed
    # under them. A cell under both a matching row header and a matching column header scores highest.
    "find_by_headers": """
MATCH (h:Header) SEARCH h IN (VECTOR INDEX header_emb FOR vector($q, $dim, FLOAT32) LIMIT $k)
WITH h, vector.similarity.cosine(h.emb, vector($q, $dim, FLOAT32)) AS sim
WHERE sim >= $min_sim
MATCH (c:Cell)-[:ROW_HEADER|COL_HEADER]->(h)
WHERE c.kind IN ['input', 'formula']
WITH c, sum(2 * sim - 1) AS score, max(sim) AS best, collect(h.text) AS headers
RETURN c.key AS cell, c.label AS label, c.kind AS kind, c.formula AS formula, c.value AS value, score, best,
       headers
ORDER BY score DESC, c.key LIMIT $limit
""",
}


def find(store, text: str, limit: int = 10) -> list[dict]:
    """Hybrid header search: vector search on header texts, then the cells filed under them (a cell scores the
    summed cosine of its matching row and column headers), plus a bonus for full-text (BM25) hits on cell
    labels by rank. The vectors catch typos and run-together words; full-text breaks ties on exact words."""
    from .embed import DIM, embed

    try:
        text_rows = store.run(Q["find"], {"text": text, "limit": 25})
    except Exception:  # the full-text parser rejects some inputs (lone operators, quotes)
        text_rows = []
    # Relate's vector.similarity.cosine is scaled to [0, 1]: 0.5 is orthogonal, 0.7 is a cosine of 0.4.
    header_rows = store.run(Q["find_by_headers"], {"q": embed(text), "dim": DIM, "k": 12, "min_sim": 0.7,
                                                   "limit": 50})
    fused: dict[str, dict] = {}

    def row(r: dict) -> dict:
        return fused.setdefault(r["cell"], {k: r[k] for k in ("cell", "label", "kind", "formula", "value")}
                                | {"score": 0.0, "matched_by": [], "header_similarity": None})

    for r in header_rows:
        x = row(r)
        x["score"] += r["score"]
        x["matched_by"].append("headers")
        x["header_similarity"] = round(r["best"], 3)
    for rank, r in enumerate(text_rows):
        x = row(r)
        x["score"] += 0.5 / (1 + rank / 5)
        x["matched_by"].append("text")
    for x in fused.values():
        x["score"] = round(x["score"], 4)
    return sorted(fused.values(), key=lambda r: (-r["score"], r["cell"]))[:limit]


_STEP = {
    (label, "down"): f"UNWIND $keys AS k MATCH (x:{label} {{key: k}})<-[:{DEPENDS}]-(d) "
                     "RETURN DISTINCT labels(d)[0] AS label, d.key AS key"
    for label in ("Cell", "Range", "Name")
} | {
    (label, "up"): f"UNWIND $keys AS k MATCH (x:{label} {{key: k}})-[:{DEPENDS}]->(d) "
                   "RETURN DISTINCT labels(d)[0] AS label, d.key AS key"
    for label in ("Cell", "Range", "Name")
}

_ROWS = f"""
UNWIND $keys AS k MATCH (d:Cell {{key: k}})
RETURN d.key AS cell, d.label AS label, d.formula AS formula, d.value AS value,
       NOT EXISTS {{ (d)<-[:{DEPENDS}]-() }} AS is_output
ORDER BY is_output DESC, d.sheet, d.row, d.col
"""

# The single quantified-path query in Q["impact"] reads well and is fine on ordinary workbooks, but on a
# model where one driver feeds tens of thousands of cells it enumerates a huge number of paths. The
# frontier walk below returns the same cells and visits each node once.


def walk(store, key: str, direction: str = "down", levels: list[int] | None = None,
         visited: set[str] | None = None) -> list[str]:
    """Breadth-first walk from a cell, one batched one-hop Cypher query per label and level.
    direction "down" follows readers (what changes if `key` changes), "up" follows what `key` reads.
    Returns the cells reached (not `key` itself). `levels` receives the number of new cells per level;
    `visited` receives every node key reached, including ranges and names."""
    seen: set[tuple[str, str]] = {("Cell", key)}
    frontier: dict[str, list[str]] = {"Cell": [key]}
    cells: list[str] = []
    while frontier:
        nxt: dict[str, list[str]] = {}
        new_cells = 0
        for label, keys in frontier.items():
            for i in range(0, len(keys), 5000):
                for r in store.run(_STEP[(label, direction)], {"keys": keys[i:i + 5000]}):
                    node = (r["label"], r["key"])
                    if node in seen or (r["label"], direction) not in _STEP:
                        continue
                    seen.add(node)
                    nxt.setdefault(r["label"], []).append(r["key"])
                    if r["label"] == "Cell":
                        cells.append(r["key"])
                        new_cells += 1
        if levels is not None and nxt:
            levels.append(new_cells)
        frontier = nxt
    if visited is not None:
        visited.update(k for _, k in seen)
    return cells


def downstream_frontier(store, key: str, levels: list[int] | None = None) -> list[str]:
    return walk(store, key, "down", levels)


def impact(store, key: str) -> list[dict]:
    """Same rows as Q['impact'], computed by the frontier walk."""
    keys = walk(store, key, "down")
    out: list[dict] = []
    for i in range(0, len(keys), 5000):
        out.extend(store.run(_ROWS, {"keys": keys[i:i + 5000]}))
    out.sort(key=lambda r: not r["is_output"])
    return out
