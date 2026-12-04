// Q8 — Churned members of C0265's referral tree, by depth.
MATCH (seed:Customer {id: 'C0265'})-[r:REFERRED*1..4]->(c:Customer)
WHERE c.churned = true
RETURN c.id, length(r) AS depth
ORDER BY depth;
