"""run.py — run the whole demo end to end.

    python run.py [--regenerate]

Generates the graph if data/graph.db is missing (or --regenerate), runs every
query in queries/*.cypher, verifies each result against SQL (src/eval.py),
and writes results/summary.json plus one JSON file per query.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from eval import run_all as run_eval
from generate import generate, write_csvs
from graphdb import Graph, run_file

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RESULTS = ROOT / "results"
QUERIES = ROOT / "queries"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--regenerate", action="store_true")
    args = ap.parse_args()

    db_path = DATA / "graph.db"
    if args.regenerate or not db_path.exists():
        print("generating graph ...")
        g = generate()
        g.save(db_path)
        write_csvs(g, DATA)
    else:
        g = Graph.load(db_path)
    print("graph:", json.dumps(g.stats()))

    RESULTS.mkdir(parents=True, exist_ok=True)
    summary = {"graph": g.stats(), "queries": {}, "eval": {}}

    for path in sorted(QUERIES.glob("*.cypher")):
        t0 = time.perf_counter()
        stmts = run_file(g, path)
        dt = time.perf_counter() - t0
        out = []
        for stmt, cols, rows in stmts:
            out.append({"cypher": stmt, "columns": cols,
                        "rows": [list(r) for r in rows]})
        summary["queries"][path.stem] = {"seconds": round(dt, 4), "statements": out}
        (RESULTS / f"{path.stem}.json").write_text(json.dumps(out, indent=2, default=str))
        n_rows = sum(len(s["rows"]) for s in out)
        print(f"{path.name}: {len(stmts)} statement(s), {n_rows} row(s), {dt:.3f}s")

    print("verifying against SQL ...")
    eval_results = run_eval(g)
    summary["eval"] = eval_results
    for name, r in eval_results.items():
        print(f"  {name}: {'PASS' if r['match'] else 'FAIL'}")

    # headline numbers, derived from the verified query outputs
    q1 = summary["queries"]["q1_referral_reach"]["statements"][0]["rows"]
    depth_min = {}
    for depth, cid in q1:
        depth_min[cid] = min(depth_min.get(cid, 99), depth)
    from collections import Counter
    depth_dist = dict(sorted(Counter(depth_min.values()).items()))
    q2 = summary["queries"]["q2_fraud_rings"]["statements"][0]["rows"]
    q4 = summary["queries"]["q4_churn_contagion"]["statements"]
    n_ref_churned, n_ref_churned_churned = q4[0]["rows"][0][0], q4[1]["rows"][0][0]
    n_ref_ok, n_ref_ok_churned = q4[2]["rows"][0][0], q4[3]["rows"][0][0]
    q3 = summary["queries"]["q3_shortest_path"]["statements"][0]["rows"][0]
    q8 = summary["queries"]["q8_churned_in_tree"]["statements"][0]["rows"]
    churned_depths = {}
    for cid, depth in q8:
        churned_depths[cid] = min(churned_depths.get(cid, 99), depth)
    summary["headlines"] = {
        "referral_tree_customers": len(depth_min),
        "referral_depth_distribution": {str(k): v for k, v in depth_dist.items()},
        "largest_ring_customers": q2[0][1],
        "largest_ring_method": q2[0][0],
        "rings_with_3_or_more": eval_results["q2_fraud_rings"]["rings_ge3"],
        "shortest_path_hops": q3[1],
        "shortest_path": " -> ".join(q3[0]),
        "churn_rate_referrer_churned": round(n_ref_churned_churned / n_ref_churned, 4),
        "churn_rate_referrer_ok": round(n_ref_ok_churned / n_ref_ok, 4),
        "churned_in_referral_tree": len(churned_depths),
        "overall_churn_rate": round(
            sum(1 for n in g.nodes.values()
                if n["label"] == "Customer" and n["props"]["churned"]) / 300, 4),
    }
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    print(json.dumps(summary["headlines"], indent=2))
    ok = all(r["match"] for r in eval_results.values())
    print("ALL SQL CHECKS PASS" if ok else "SQL CHECK FAILURES — see above")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
