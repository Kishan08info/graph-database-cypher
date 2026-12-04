// Q6 — Top referrers by direct (1-hop) referrals.
MATCH (r:Customer)-[:REFERRED]->(c:Customer)
RETURN r.id, r.plan, count(c) AS referred
ORDER BY referred DESC
LIMIT 10;
