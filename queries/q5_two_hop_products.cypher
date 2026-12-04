// Q5 — Two-hop product reach: what do the customers within 2 referral hops
// of C0265 buy? order_value is the total value of paid orders containing the
// product — an order with two listed products counts toward both, by design.
MATCH (seed:Customer {id: 'C0265'})-[:REFERRED*1..2]->(c:Customer)-[:PLACED]->(o:Order)-[:CONTAINS]->(p:Product)
WHERE o.status = 'paid'
RETURN p.name, count(o) AS orders, sum(o.amount) AS order_value
ORDER BY order_value DESC
LIMIT 5;
