// Q7 — Shared-method neighbours: who shares a payment method with C0061?
// C0061 is a member of the M0044 ring (7 customers). Two hops through
// PaymentMethod, both directions of PAYS_WITH. 7 distinct neighbours.
MATCH (a:Customer {id: 'C0061'})-[:PAYS_WITH]->(m:PaymentMethod)<-[:PAYS_WITH]-(b:Customer)
WHERE b.id <> 'C0061'
RETURN DISTINCT b.id, b.name;
