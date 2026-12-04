// Q2 — Fraud rings: payment methods shared by the most customers.
// A method shared by 3+ customers is a ring worth investigating.
MATCH (c:Customer)-[:PAYS_WITH]->(m:PaymentMethod)
RETURN m.id, count(c) AS customers
ORDER BY customers DESC, m.id
LIMIT 10;
