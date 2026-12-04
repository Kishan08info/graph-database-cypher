// Q1 — Referral reach: everyone in C0265's referral tree, 1-4 hops out.
// C0265 (Ravi Kowalski, growth) is the biggest referrer in the graph.
// A customer reachable by several routes appears once per route; run.py
// keeps each customer's minimum depth.
MATCH (seed:Customer {id: 'C0265'})-[r:REFERRED*1..4]->(c:Customer)
RETURN length(r) AS depth, c.id
ORDER BY depth;
