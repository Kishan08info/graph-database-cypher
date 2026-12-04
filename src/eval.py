"""eval.py — verify every Cypher result against an independent SQL query
over the same SQLite tables (and an independent BFS for shortest path).

Each check compares the Cypher engine's output with hand-written SQL that
expresses the same question. A mismatch means the engine is wrong, not the
data. Timings are wall-clock on this machine, single runs, informational.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from graphdb import Graph, execute

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "graph.db"

SEED_CUSTOMER = "C0265"
RING_METHOD = "M0044"
TARGET_CUSTOMER = "C0068"


def _sql(query, params=()):
    conn = sqlite3.connect(DB)
    try:
        return conn.execute(query, params).fetchall()
    finally:
        conn.close()


def _independent_bfs(start, end):
    """BFS over the raw edges table — independent of graphdb._shortest_path."""
    conn = sqlite3.connect(DB)
    adj = {}
    try:
        for src, dst in conn.execute("SELECT src, dst FROM edges"):
            adj.setdefault(src, []).append(dst)
            adj.setdefault(dst, []).append(src)
    finally:
        conn.close()
    prev = {start: None}
    queue = [start]
    while queue:
        cur = queue.pop(0)
        for nxt in adj.get(cur, []):
            if nxt not in prev:
                prev[nxt] = cur
                if nxt == end:
                    path = [nxt]
                    while prev[path[-1]] is not None:
                        path.append(prev[path[-1]])
                    return list(reversed(path))
                queue.append(nxt)
    return None


def check_q1(graph):
    # Cypher: (depth, customer) rows, duplicates possible -> min depth each
    _, rows = execute(graph,
        "MATCH (seed:Customer {id: 'C0265'})-[r:REFERRED*1..4]->(c:Customer) "
        "RETURN length(r) AS depth, c.id")
    cypher = {}
    for depth, cid in rows:
        cypher[cid] = min(cypher.get(cid, 99), depth)
    sql = _sql("""WITH RECURSIVE reach(node, depth) AS (
          SELECT dst, 1 FROM edges WHERE type='REFERRED' AND src='C0265'
          UNION ALL
          SELECT e.dst, r.depth+1 FROM edges e JOIN reach r ON e.src=r.node
          WHERE e.type='REFERRED' AND r.depth < 4)
        SELECT node, MIN(depth) FROM reach GROUP BY node""")
    return cypher == dict(sql), {"cypher_customers": len(cypher), "sql_customers": len(sql)}


def check_q2(graph):
    _, rows = execute(graph,
        "MATCH (c:Customer)-[:PAYS_WITH]->(m:PaymentMethod) "
        "RETURN m.id, count(c) AS customers")
    cypher = dict(rows)
    sql = dict(_sql("SELECT dst, COUNT(*) FROM edges "
                    "WHERE type='PAYS_WITH' GROUP BY dst"))
    return cypher == sql, {"methods": len(cypher),
                           "rings_ge3": sum(1 for v in cypher.values() if v >= 3)}


def check_q2b(graph):
    _, rows = execute(graph,
        "MATCH (c:Customer)-[:PAYS_WITH]->(m:PaymentMethod {id: 'M0044'}), "
        "(c)-[:PLACED]->(o:Order) WHERE o.status = 'paid' "
        "RETURN count(o) AS paid_orders, sum(o.amount) AS paid_total")
    (n, total), = rows
    (sn, stotal), = _sql("""SELECT COUNT(*), ROUND(SUM(json_extract(o.props,'$.amount')),2)
        FROM edges pw JOIN edges pl ON pl.type='PLACED' AND pl.src=pw.src
        JOIN nodes o ON o.id=pl.dst AND json_extract(o.props,'$.status')='paid'
        WHERE pw.type='PAYS_WITH' AND pw.dst='M0044'""")
    return n == sn and round(total, 2) == stotal, {"paid_orders": n, "paid_total": round(total, 2)}


def check_q3(graph):
    _, rows = execute(graph,
        "MATCH p = shortestPath((a:Customer {id: 'C0265'})-[*]-(b:Customer {id: 'C0068'})) "
        "RETURN p, length(p) AS hops")
    (path, hops), = rows
    ref = _independent_bfs(SEED_CUSTOMER, TARGET_CUSTOMER)
    ok = (path[0] == SEED_CUSTOMER and path[-1] == TARGET_CUSTOMER
          and hops == len(path) - 1 and len(path) == len(ref))
    # every consecutive pair must share an edge (either direction)
    conn = sqlite3.connect(DB)
    try:
        edge_pairs = {(s, d) for s, d in conn.execute("SELECT src, dst FROM edges")}
    finally:
        conn.close()
    for a, b in zip(path, path[1:]):
        if (a, b) not in edge_pairs and (b, a) not in edge_pairs:
            ok = False
    return ok, {"hops": hops, "path": " -> ".join(path)}


def check_q4(graph):
    stmts = [
        "MATCH (ref:Customer)-[:REFERRED]->(c:Customer) WHERE ref.churned = true RETURN count(c) AS n",
        "MATCH (ref:Customer)-[:REFERRED]->(c:Customer) WHERE ref.churned = true AND c.churned = true RETURN count(c) AS n",
        "MATCH (ref:Customer)-[:REFERRED]->(c:Customer) WHERE ref.churned = false RETURN count(c) AS n",
        "MATCH (ref:Customer)-[:REFERRED]->(c:Customer) WHERE ref.churned = false AND c.churned = true RETURN count(c) AS n",
    ]
    cypher = [execute(graph, s)[1][0][0] for s in stmts]
    sql = []
    for ref_churned in (1, 0):
        for c_churned in (None, 1):
            q = """SELECT COUNT(*) FROM edges e
                   JOIN nodes r ON r.id=e.src JOIN nodes c ON c.id=e.dst
                   WHERE e.type='REFERRED'
                   AND json_extract(r.props,'$.churned')=?"""
            params = [ref_churned]
            if c_churned is not None:
                q += " AND json_extract(c.props,'$.churned')=?"
                params.append(c_churned)
            sql.append(_sql(q, params)[0][0])
    return cypher == sql, {
        "referred_by_churned": cypher[0], "of_them_churned": cypher[1],
        "referred_by_ok": cypher[2], "of_them_churned_ok": cypher[3],
        "churn_rate_if_referrer_churned": round(cypher[1] / cypher[0], 4),
        "churn_rate_if_referrer_ok": round(cypher[3] / cypher[2], 4),
    }


def check_q5(graph):
    _, rows = execute(graph,
        "MATCH (seed:Customer {id: 'C0265'})-[:REFERRED*1..2]->(c:Customer)"
        "-[:PLACED]->(o:Order)-[:CONTAINS]->(p:Product) "
        "WHERE o.status = 'paid' "
        "RETURN p.name, count(o) AS orders, sum(o.amount) AS order_value "
        "ORDER BY order_value DESC LIMIT 5")
    cypher = [(name, n, round(v, 2)) for name, n, v in rows]
    sql = _sql("""WITH RECURSIVE reach(node, depth) AS (
          SELECT dst, 1 FROM edges WHERE type='REFERRED' AND src='C0265'
          UNION ALL
          SELECT e.dst, r.depth+1 FROM edges e JOIN reach r ON e.src=r.node
          WHERE e.type='REFERRED' AND r.depth < 2)
        SELECT json_extract(pn.props,'$.name'), COUNT(*),
               ROUND(SUM(json_extract(on2.props,'$.amount')),2)
        FROM (SELECT DISTINCT node FROM reach) r
        JOIN edges pl ON pl.type='PLACED' AND pl.src=r.node
        JOIN nodes on2 ON on2.id=pl.dst AND json_extract(on2.props,'$.status')='paid'
        JOIN edges co ON co.type='CONTAINS' AND co.src=pl.dst
        JOIN nodes pn ON pn.id=co.dst
        GROUP BY pn.id ORDER BY 3 DESC LIMIT 5""")
    return cypher == sql, {"top_product": cypher[0][0], "top_value": cypher[0][2]}


def check_q6(graph):
    _, rows = execute(graph,
        "MATCH (r:Customer)-[:REFERRED]->(c:Customer) "
        "RETURN r.id, r.plan, count(c) AS referred")
    cypher = {(rid, plan): n for rid, plan, n in rows}
    sql = {(rid, plan): n for rid, plan, n in _sql(
        "SELECT e.src, json_extract(r.props,'$.plan'), COUNT(*) FROM edges e "
        "JOIN nodes r ON r.id=e.src WHERE e.type='REFERRED' GROUP BY e.src")}
    return cypher == sql, {"referrers": len(cypher),
                           "top": max(cypher.items(), key=lambda kv: kv[1])}


def check_q7(graph):
    _, rows = execute(graph,
        "MATCH (a:Customer {id: 'C0061'})-[:PAYS_WITH]->(m:PaymentMethod)"
        "<-[:PAYS_WITH]-(b:Customer) WHERE b.id <> 'C0061' "
        "RETURN DISTINCT b.id, b.name")
    cypher = {(cid, name) for cid, name in rows}
    sql = {(cid, name) for cid, name in _sql(
        """SELECT DISTINCT b.id, json_extract(b.props,'$.name')
           FROM edges e1 JOIN edges e2 ON e2.type='PAYS_WITH'
             AND e2.dst=e1.dst AND e2.src<>'C0061'
           JOIN nodes b ON b.id=e2.src
           WHERE e1.type='PAYS_WITH' AND e1.src='C0061'""")}
    return cypher == sql, {"neighbours": len(cypher)}


def check_q8(graph):
    _, rows = execute(graph,
        "MATCH (seed:Customer {id: 'C0265'})-[r:REFERRED*1..4]->(c:Customer) "
        "WHERE c.churned = true RETURN c.id, length(r) AS depth")
    cypher = {}
    for cid, depth in rows:
        cypher[cid] = min(cypher.get(cid, 99), depth)
    sql = dict(_sql("""WITH RECURSIVE reach(node, depth) AS (
          SELECT dst, 1 FROM edges WHERE type='REFERRED' AND src='C0265'
          UNION ALL
          SELECT e.dst, r.depth+1 FROM edges e JOIN reach r ON e.src=r.node
          WHERE e.type='REFERRED' AND r.depth < 4)
        SELECT node, MIN(depth) FROM reach
        WHERE json_extract((SELECT props FROM nodes WHERE id=node),'$.churned')=1
        GROUP BY node"""))
    return cypher == sql, {"churned_in_tree": len(cypher)}


CHECKS = [
    ("q1_referral_reach", check_q1),
    ("q2_fraud_rings", check_q2),
    ("q2b_ring_detail", check_q2b),
    ("q3_shortest_path", check_q3),
    ("q4_churn_contagion", check_q4),
    ("q5_two_hop_products", check_q5),
    ("q6_top_referrers", check_q6),
    ("q7_shared_method_neighbours", check_q7),
    ("q8_churned_in_tree", check_q8),
]


def run_all(graph):
    results = {}
    for name, fn in CHECKS:
        t0 = time.perf_counter()
        ok, detail = fn(graph)
        dt = time.perf_counter() - t0
        results[name] = {"match": ok, "seconds": round(dt, 4), **detail}
    return results


if __name__ == "__main__":
    graph = Graph.load(DB)
    results = run_all(graph)
    for name, r in results.items():
        print(f"{name}: {'PASS' if r['match'] else 'FAIL'}  ({r['seconds']}s)")
    print(json.dumps(results, indent=2, default=str))
    raise SystemExit(0 if all(r["match"] for r in results.values()) else 1)
