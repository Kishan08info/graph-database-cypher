// Q3 — Shortest path between the biggest referrer and a customer 2 hops
// down his referral tree (C0265 -> C0043 -> C0068). The path runs over ANY
// relationship type, so a shared payment method or plan node could shortcut
// it — C0068 is on the starter plan (C0265 is on growth) and shares no
// payment method with C0265, so the referral chain is the shortest path.
MATCH p = shortestPath((a:Customer {id: 'C0265'})-[*]-(b:Customer {id: 'C0068'}))
RETURN p, length(p) AS hops;
