// Q2b — Ring detail: paid orders and paid value for the joint-largest ring
// (M0044, 7 customers). Each customer appears once for this one method, so
// no order is double-counted here.
MATCH (c:Customer)-[:PAYS_WITH]->(m:PaymentMethod {id: 'M0044'}),
      (c)-[:PLACED]->(o:Order)
WHERE o.status = 'paid'
RETURN count(o) AS paid_orders, sum(o.amount) AS paid_total;
