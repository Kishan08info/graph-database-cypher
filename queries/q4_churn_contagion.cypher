// Q4 — Churn contagion: do customers churn more when their referrer churned?
// Four counts; run.py turns them into rates.
MATCH (ref:Customer)-[:REFERRED]->(c:Customer)
WHERE ref.churned = true
RETURN count(c) AS n;

MATCH (ref:Customer)-[:REFERRED]->(c:Customer)
WHERE ref.churned = true AND c.churned = true
RETURN count(c) AS n;

MATCH (ref:Customer)-[:REFERRED]->(c:Customer)
WHERE ref.churned = false
RETURN count(c) AS n;

MATCH (ref:Customer)-[:REFERRED]->(c:Customer)
WHERE ref.churned = false AND c.churned = true
RETURN count(c) AS n;
