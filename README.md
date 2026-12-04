# Graph Database — Cypher-Style Queries over a SaaS Customer Graph

A small, real property-graph database with a Cypher-subset query language,
built from scratch in stdlib-only Python. The graph is a SaaS customer
network — customers, orders, products, payment methods, plans — and the
queries answer the questions that are awkward in SQL: multi-hop referrals,
shared-payment-method rings, shortest paths, churn spreading down a
referral tree.

> **Synthetic data throughout.** Fictional company ("Northwind Analytics"),
> seeded generator (seed 42). This is a portfolio demo of the graph layer,
> not production Neo4j/Neptune experience. The engine is a Cypher *subset*,
> not Cypher — see [What it is not](#what-it-is-not).

## Why this exists

The latest Data Engineer postings keep naming graph databases as a hard
requirement: BETA Technologies lists a graph DB (Neo4j / Neptune / Stardog)
as a minimum for its Data Platform Engineer role, and referral/fraud
questions show up wherever customer data lives. No earlier project in this
series covered the graph layer — project 31 (GraphRAG) builds a knowledge
graph for *retrieval* over documents, but it has no database, no query
language, and no multi-hop traversal over customers. This is that layer:
store the graph, query it in a graph language, and prove every answer
against SQL.

## What it does

- **Property graph** (`src/graphdb.py`) — nodes and edges in SQLite
  (`nodes(id, label, props JSON)`, `edges(id, type, src, dst, props JSON)`),
  loaded into adjacency indexes in memory. `add_edge` is idempotent on
  edge id (re-adding replaces instead of double-counting — a real bug this
  project caught: see [Build notes](#build-notes)).
- **Cypher-subset engine** (`src/graphdb.py`) — tokenizer, recursive-descent
  parser, backtracking pattern matcher:
  - node patterns `(a:Customer {plan: 'pro'})`, relationship patterns
    `-[:REFERRED]->`, `<-[:PAYS_WITH]-`, `-[:TYPE]-` (undirected),
  - variable-length paths `-[:REFERRED*1..4]->`, `-[:REFERRED*2]-`, `-[:REFERRED*]->`,
  - `WHERE` with `=`, `<>`, `<`, `<=`, `>`, `>=`, `IN (...)`,
    `STARTS WITH`, `AND` / `OR` / `NOT`,
  - `RETURN` with `count()` / `sum()` / `avg()` / `min()` / `max()`,
    `length()`, aliases, `DISTINCT`, `ORDER BY`, `LIMIT`,
  - `shortestPath((a)-[*]-(b))` via BFS,
  - Cypher relationship uniqueness: no edge is traversed twice in one match.
- **Demo queries** (`queries/*.cypher`) — 9 statements across 8 files,
  each answering a business question (see [Results](#results)).
- **SQL verification** (`src/eval.py`) — every Cypher result is checked
  against a hand-written SQL equivalent over the same tables (recursive
  CTEs for the multi-hop queries, an independent BFS for shortest path).
  9/9 checks pass.

## The graph

Seeded generator (`src/generate.py`, seed 42) — 2,649 nodes, 6,804 edges:

| Label | Count | | Edge type | Count |
|---|---|---|---|---|
| Customer | 300 | | PLACED | 2,001 |
| Order | 2,001 | | CONTAINS | 3,992 |
| Product | 24 | | PAYS_WITH | 355 |
| PaymentMethod | 320 | | REFERRED | 158 |
| Plan | 4 | | ON_PLAN | 300 |

Deliberate structure: ~53% of customers were referred by an earlier
customer (chains to depth 4); 30 payment methods are shared by 2–7
customers; churn is concentrated among customers whose referrer churned.

## Results

Every number below comes from `python run.py` on the seeded graph, and
every one is verified against SQL (`results/summary.json`).

**Q1 — Referral reach.** The biggest referrer, C0265 (Ravi Kowalski,
growth plan), reaches **12 customers** in 4 hops: 5 at depth 1, 4 at depth 2,
1 at depth 3, 2 at depth 4.

**Q2 — Fraud rings.** Of 248 payment methods in use, **27 are shared by
3+ customers**. Four methods tie for the largest ring at **7 customers**
(M0044, M0064, M0106, M0197).

**Q2b — Ring detail.** The M0044 ring (7 customers) placed **32 paid orders
worth $11,999.24**.

**Q3 — Shortest path.** C0265 → C0043 → C0068 in **2 hops** — the pure
referral chain. (C0068 is on the starter plan while C0265 is on growth, and
they share no payment method, so no shortcut exists through a plan node or
a shared card.)

**Q4 — Churn contagion.** Customers whose referrer churned: **18 of 34
churned (52.9%)**. Customers whose referrer did not churn: **23 of 124
(18.6%)**. Overall churn is 25.0% (75 of 300). Being referred by a churned
customer nearly triples the churn rate — the referral tree is a churn
signal, not just a growth channel.

**Q5 — Two-hop product reach.** What the 9 customers within 2 referral
hops of C0265 buy (paid orders; `order_value` is the total value of paid
orders containing the product — an order with two listed products counts
toward both, by design):

| Product | Orders | Order value |
|---|---|---|
| CSV Import | 10 | $3,331.25 |
| SSO Add-on | 9 | $2,865.33 |
| Team Seats Pack | 8 | $2,578.10 |
| Training Credits | 6 | $2,012.90 |
| Priority Support | 7 | $1,910.65 |

**Q6 — Top referrers.** Three customers tie at 5 direct referrals:
C0176 (starter), C0263 (starter), C0265 (growth). The next tier is 4.

**Q7 — Shared-method neighbours.** C0061 (a member of the M0044 ring)
shares a payment method with **7 distinct customers**.

**Q8 — Churned in the tree.** 2 of the 12 customers in C0265's referral
tree have churned (C0222 at depth 1, C0056 at depth 2) — and C0265 himself
has churned, which is consistent with the Q4 contagion finding.

**Cypher vs SQL timing** (single runs, this machine, informational only —
the engine has no indexes, SQL has the SQLite ones):

| Query | Cypher | SQL |
|---|---|---|
| Q1 referral reach (1–4 hops) | 0.70 ms | 0.69 ms |
| Q2 fraud rings | 4.65 ms | 0.35 ms |
| Q6 top referrers | 2.41 ms | 0.40 ms |

The traversal query matches SQL; the aggregation scans are slower, because
the engine does a full scan where SQLite uses its indexes. The point of
the graph layer is not speed at this scale — it is that the multi-hop
questions are one readable pattern instead of a recursive CTE.

## How to run

```bash
python run.py               # generate (if needed) + run all queries + verify vs SQL
python run.py --regenerate  # rebuild data/graph.db from seed 42
PYTHONPATH=src python -m pytest tests/ -q   # 36 tests
PYTHONPATH=src python src/eval.py           # SQL-equivalence checks only
```

Example — ask it yourself (interactive):

```bash
PYTHONPATH=src python -c "
from graphdb import Graph, execute
g = Graph.load('data/graph.db')
print(execute(g, \"MATCH (c:Customer)-[:PAYS_WITH]->(m:PaymentMethod) RETURN m.id, count(c) AS n ORDER BY n DESC LIMIT 3\"))
"
```

## Example queries

```cypher
-- everyone in a referrer's tree, 1-4 hops out
MATCH (seed:Customer {id: 'C0265'})-[r:REFERRED*1..4]->(c:Customer)
RETURN length(r) AS depth, c.id ORDER BY depth;

-- payment methods shared by the most customers (fraud rings)
MATCH (c:Customer)-[:PAYS_WITH]->(m:PaymentMethod)
RETURN m.id, count(c) AS customers ORDER BY customers DESC, m.id LIMIT 10;

-- shortest path between two customers, over any relationship type
MATCH p = shortestPath((a:Customer {id: 'C0265'})-[*]-(b:Customer {id: 'C0068'}))
RETURN p, length(p) AS hops;

-- churn contagion: referred by a churned customer vs not
MATCH (ref:Customer)-[:REFERRED]->(c:Customer)
WHERE ref.churned = true AND c.churned = true
RETURN count(c) AS n;
```

## Verification

- **9/9 SQL-equivalence checks pass** (`src/eval.py`): every Cypher
  result matches hand-written SQL over the same tables, including the
  recursive-CTE equivalents of the multi-hop queries and an independent
  BFS for shortest path.
- **36/36 tests pass** (`tests/`): engine unit tests on a hand-built
  graph with hand-derived expectations, plus integration tests asserting
  the exact numbers in this README.
- **Reproducible**: deleting `data/` and `results/` and re-running
  `python run.py` twice produces byte-identical `summary.json` (excluding
  wall-clock timings).

## Build notes

Three real bugs caught by the verification loop, all fixed in this run:

1. **Set iteration made generation non-reproducible.** The churn-contagion
   loop iterated a Python `set`, whose order depends on the per-process
   hash seed — two runs from the same seed produced different churn
   numbers (and different query results). Fixed by iterating
   `sorted(referred)`. The from-scratch re-run then reproduced
   byte-identically.
2. **Duplicate edge ids double-counted in memory but not on disk.** The
   generator can assign the same (customer, method) pair twice; `add_edge`
   overwrote the dict entry but appended to the adjacency lists again, so
   the Cypher count (356) disagreed with the SQL count (355) for one
   method. Fixed by making `add_edge`/`add_node` idempotent on id
   (re-add replaces the old adjacency entries), with a regression test.
3. **Bare `*` parsed as exactly 1 hop.** `parse_varlen` set `hi = lo`
   whenever no `..` was present, so `-[r:REFERRED*]->` only matched
   1-hop paths. Fixed: bare `*` is unbounded `(1, None)`; only `*2`
   means exactly 2. Caught by the unbounded variable-length unit test.

Two earlier parser bugs, also caught by the first runs: the tokenizer
merged `->` / `<-` into single tokens (the parser expected `-` then `>`),
and node `{id: '...'}` filters compared against `props` instead of the
node id. Both fixed, with tests.

## What it is not

- Not Neo4j, Neptune, or Stardog: no server, no indexes, no transactions,
  no `CREATE`/`DELETE`/`MERGE`, no APOC, no Cypher planner. The subset
  covers `MATCH`/`WHERE`/`RETURN` (+ `shortestPath`) only.
- Not production graph-DB experience: the data is synthetic, the graph
  fits in memory, and the engine is a teaching implementation.
- The plan nodes are high-degree hubs (4 plans for 300 customers), so
  undirected shortest paths can route through a shared plan — the Q3
  example was chosen so the referral chain is genuinely the shortest path,
  and the README says so.
- `order_value` in Q5 double-counts an order across the products it
  contains; it is labelled as order value, not product revenue.

## Files

```
src/graphdb.py    engine: storage, tokenizer, parser, executor
src/generate.py   seeded graph generator (seed 42)
src/eval.py       SQL-equivalence checks + independent BFS
run.py            end-to-end harness (generate, query, verify, summarise)
queries/          8 .cypher files, 9 statements
tests/            36 tests (engine units + query integration)
data/             graph.db, nodes.csv, edges.csv (generated)
results/          summary.json + one JSON file per query (generated)
```
