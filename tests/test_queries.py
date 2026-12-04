"""Integration tests: the shipped .cypher files against the real graph,
plus the SQL-equivalence eval. Expected values come from the verified
run (results/summary.json) and are asserted as exact numbers.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from eval import run_all  # noqa: E402
from graphdb import Graph, run_file  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "graph.db"


def load_graph():
    return Graph.load(str(DB))


def test_all_queries_run():
    g = load_graph()
    for path in sorted((ROOT / "queries").glob("*.cypher")):
        stmts = run_file(g, path)
        assert stmts, f"{path.name} produced no statements"
        for stmt, cols, rows in stmts:
            assert cols, f"{path.name}: no columns"
            assert rows, f"{path.name}: no rows for {stmt[:60]}"


def test_referral_tree_size():
    g = load_graph()
    _, cols, rows = run_file(g, ROOT / "queries" / "q1_referral_reach.cypher")[0]
    customers = {cid for _, cid in rows}
    assert len(customers) == 12
    depths = {}
    for d, cid in rows:
        depths[cid] = min(depths.get(cid, 99), d)
    assert sorted(depths.values()) == [1, 1, 1, 1, 1, 2, 2, 2, 2, 3, 4, 4]


def test_fraud_rings():
    g = load_graph()
    _, cols, rows = run_file(g, ROOT / "queries" / "q2_fraud_rings.cypher")[0]
    assert rows[0] == ["M0044", 7]
    assert sum(1 for _, c in rows if c >= 3) == 10  # top 10 all rings
    _, _, (detail,) = run_file(g, ROOT / "queries" / "q2b_ring_detail.cypher")[0]
    assert detail[0] == 32  # paid orders in the M0044 ring
    assert round(detail[1], 2) == 11999.24


def test_shortest_path_is_referral_chain():
    g = load_graph()
    _, _, rows = run_file(g, ROOT / "queries" / "q3_shortest_path.cypher")[0]
    (path, hops), = rows
    assert hops == 2
    assert path == ["C0265", "C0043", "C0068"]


def test_churn_contagion_rates():
    g = load_graph()
    stmts = run_file(g, ROOT / "queries" / "q4_churn_contagion.cypher")
    counts = [s[2][0][0] for s in stmts]
    assert counts == [34, 18, 124, 23]
    assert round(counts[1] / counts[0], 4) == 0.5294
    assert round(counts[3] / counts[2], 4) == 0.1855


def test_two_hop_products():
    g = load_graph()
    _, _, rows = run_file(g, ROOT / "queries" / "q5_two_hop_products.cypher")[0]
    assert rows[0][0] == "CSV Import"
    assert round(rows[0][2], 2) == 3331.25


def test_top_referrers():
    g = load_graph()
    _, _, rows = run_file(g, ROOT / "queries" / "q6_top_referrers.cypher")[0]
    assert rows[0][2] == 5
    assert {r[0] for r in rows if r[2] == 5} == {"C0176", "C0263", "C0265"}


def test_shared_method_neighbours():
    g = load_graph()
    _, _, rows = run_file(g, ROOT / "queries" / "q7_shared_method_neighbours.cypher")[0]
    assert len(rows) == 7
    assert sorted(r[0] for r in rows) == ["C0027", "C0036", "C0038", "C0080",
                                          "C0175", "C0201", "C0230"]
    assert "C0061" not in {r[0] for r in rows}


def test_sql_equivalence_all_pass():
    g = load_graph()
    results = run_all(g)
    failed = [k for k, v in results.items() if not v["match"]]
    assert not failed, f"SQL checks failed: {failed}"


def test_summary_matches_rerun():
    g = load_graph()
    summary = json.loads((ROOT / "results" / "summary.json").read_text())
    assert summary["headlines"]["referral_tree_customers"] == 12
    assert summary["headlines"]["rings_with_3_or_more"] == 27
    assert summary["headlines"]["shortest_path_hops"] == 2
    assert summary["headlines"]["churn_rate_referrer_churned"] == 0.5294
    assert summary["headlines"]["churn_rate_referrer_ok"] == 0.1855
    assert all(v["match"] for v in summary["eval"].values())
