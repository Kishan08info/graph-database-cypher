"""Unit tests for the Cypher-subset engine, on a small hand-built graph.

The graph is tiny and fully known, so every expected value is hand-derived,
not copied from the engine's own output.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from graphdb import Graph, execute, parse  # noqa: E402


@pytest.fixture()
def g():
    graph = Graph()
    # customers: A referred B and C; B referred D; A and D share a card
    graph.add_node("A", "Customer", name="Ann", plan="pro", churned=False, age=30)
    graph.add_node("B", "Customer", name="Ben", plan="growth", churned=True, age=41)
    graph.add_node("C", "Customer", name="Cid", plan="starter", churned=False, age=25)
    graph.add_node("D", "Customer", name="Dee", plan="pro", churned=True, age=52)
    graph.add_node("M1", "PaymentMethod", last4="1111", type="visa")
    graph.add_node("M2", "PaymentMethod", last4="2222", type="amex")
    graph.add_node("O1", "Order", amount=100.0, status="paid")
    graph.add_node("O2", "Order", amount=50.0, status="refunded")
    graph.add_node("O3", "Order", amount=200.0, status="paid")
    graph.add_edge("e1", "REFERRED", "A", "B")
    graph.add_edge("e2", "REFERRED", "A", "C")
    graph.add_edge("e3", "REFERRED", "B", "D")
    graph.add_edge("e4", "PAYS_WITH", "A", "M1")
    graph.add_edge("e5", "PAYS_WITH", "D", "M1")
    graph.add_edge("e6", "PAYS_WITH", "B", "M2")
    graph.add_edge("e7", "PLACED", "A", "O1")
    graph.add_edge("e8", "PLACED", "B", "O2")
    graph.add_edge("e9", "PLACED", "D", "O3")
    return graph


def run(g, q):
    return execute(g, q)


def test_node_label_and_props(g):
    cols, rows = run(g, "MATCH (c:Customer {plan: 'pro'}) RETURN c.id ORDER BY c.id")
    assert rows == [["A"], ["D"]]


def test_node_id_filter(g):
    cols, rows = run(g, "MATCH (c:Customer {id: 'B'}) RETURN c.name")
    assert rows == [["Ben"]]


def test_one_hop_out(g):
    _, rows = run(g, "MATCH (a:Customer {id: 'A'})-[:REFERRED]->(b:Customer) RETURN b.id ORDER BY b.id")
    assert rows == [["B"], ["C"]]


def test_one_hop_incoming(g):
    _, rows = run(g, "MATCH (a:Customer)<-[:REFERRED]-(b:Customer {id: 'A'}) RETURN a.id ORDER BY a.id")
    assert rows == [["B"], ["C"]]


def test_undirected(g):
    _, rows = run(g, "MATCH (a:Customer {id: 'A'})-[:PAYS_WITH]-(m:PaymentMethod) RETURN m.id")
    assert rows == [["M1"]]


def test_variable_length(g):
    _, rows = run(g, "MATCH (a:Customer {id: 'A'})-[r:REFERRED*1..2]->(b:Customer) RETURN b.id, length(r) AS d ORDER BY d, b.id")
    assert rows == [["B", 1], ["C", 1], ["D", 2]]


def test_variable_length_bounded_exactly(g):
    _, rows = run(g, "MATCH (a:Customer {id: 'A'})-[r:REFERRED*2]->(b:Customer) RETURN b.id")
    assert rows == [["D"]]


def test_variable_length_unbounded(g):
    _, rows = run(g, "MATCH (a:Customer {id: 'A'})-[r:REFERRED*]->(b:Customer) RETURN DISTINCT b.id ORDER BY b.id")
    assert rows == [["B"], ["C"], ["D"]]


def test_where_comparison_and(g):
    _, rows = run(g, "MATCH (c:Customer) WHERE c.age > 30 AND c.churned = true RETURN c.id ORDER BY c.id")
    assert rows == [["B"], ["D"]]


def test_where_in_and_not(g):
    _, rows = run(g, "MATCH (c:Customer) WHERE c.plan IN ('pro', 'growth') AND NOT c.churned = true RETURN c.id ORDER BY c.id")
    assert rows == [["A"]]


def test_where_startswith(g):
    _, rows = run(g, "MATCH (c:Customer) WHERE c.name STARTS WITH 'B' RETURN c.id")
    assert rows == [["B"]]


def test_where_or(g):
    _, rows = run(g, "MATCH (c:Customer) WHERE c.plan = 'starter' OR c.age >= 52 RETURN c.id ORDER BY c.id")
    assert rows == [["C"], ["D"]]


def test_aggregation_count_sum_avg(g):
    _, rows = run(g, "MATCH (c:Customer)-[:PLACED]->(o:Order) WHERE o.status = 'paid' RETURN count(o) AS n, sum(o.amount) AS total, avg(o.amount) AS avg_amt")
    assert rows == [[2, 300.0, 150.0]]


def test_group_by(g):
    _, rows = run(g, "MATCH (c:Customer)-[:PLACED]->(o:Order) RETURN o.status, count(o) AS n ORDER BY n DESC, o.status")
    assert rows == [["paid", 2], ["refunded", 1]]


def test_order_by_and_limit(g):
    _, rows = run(g, "MATCH (c:Customer) RETURN c.id, c.age ORDER BY c.age DESC LIMIT 2")
    assert rows == [["D", 52], ["B", 41]]


def test_distinct(g):
    _, rows = run(g, "MATCH (c:Customer)-[:PLACED]->(o:Order) RETURN DISTINCT o.status ORDER BY o.status")
    assert rows == [["paid"], ["refunded"]]


def test_multi_pattern_join(g):
    _, rows = run(g, "MATCH (c:Customer)-[:PAYS_WITH]->(m:PaymentMethod), (c)-[:PLACED]->(o:Order) WHERE o.status = 'paid' RETURN c.id, m.id ORDER BY c.id")
    assert rows == [["A", "M1"], ["D", "M1"]]


def test_shared_method_two_hops(g):
    _, rows = run(g, "MATCH (a:Customer {id: 'A'})-[:PAYS_WITH]->(m:PaymentMethod)<-[:PAYS_WITH]-(b:Customer) WHERE b.id <> 'A' RETURN b.id")
    assert rows == [["D"]]


def test_shortest_path(g):
    _, rows = run(g, "MATCH p = shortestPath((a:Customer {id: 'A'})-[*]-(b:Customer {id: 'D'})) RETURN p, length(p) AS hops")
    assert len(rows) == 1
    path, hops = rows[0]
    assert hops == 2
    assert path[0] == "A" and path[-1] == "D"
    # either A-B-D (referrals) or A-M1-D (shared card) is a valid 2-hop path
    assert path in (["A", "B", "D"], ["A", "M1", "D"])


def test_shortest_path_same_node(g):
    _, rows = run(g, "MATCH p = shortestPath((a:Customer {id: 'A'})-[*]-(b:Customer {id: 'A'})) RETURN p, length(p) AS hops")
    assert rows == [[["A"], 0]]


def test_shortest_path_none(g):
    g2 = Graph()
    g2.add_node("X", "Customer", name="X")
    g2.add_node("Y", "Customer", name="Y")
    _, rows = run(g2, "MATCH p = shortestPath((a:Customer {id: 'X'})-[*]-(b:Customer {id: 'Y'})) RETURN p")
    assert rows == []


def test_variable_length_no_path_back(g):
    # A -REFERRED-> B -REFERRED-> D, and no 2-step walk returns to A.
    _, rows = run(g, "MATCH (a:Customer {id: 'A'})-[r:REFERRED*2]->(b:Customer {id: 'A'}) RETURN b.id")
    assert rows == []


def test_whole_node_projection(g):
    _, rows = run(g, "MATCH (c:Customer {id: 'A'}) RETURN c")
    assert rows[0][0]["id"] == "A"
    assert rows[0][0]["label"] == "Customer"
    assert rows[0][0]["plan"] == "pro"


def test_bad_queries_raise(g):
    with pytest.raises(ValueError):
        parse("MATCH (a:Customer) RETURN a.name; DROP TABLE nodes")
    with pytest.raises(ValueError):
        parse("SELECT * FROM nodes")
    with pytest.raises(ValueError):
        parse("MATCH (a:Customer)-[:REFERRED]->(b:Customer)")
    with pytest.raises(ValueError):
        parse("MATCH (a:Customer RETURN a")


def test_duplicate_edge_id_counted_once(g):
    # re-adding the same edge id must replace, not duplicate, the adjacency
    g.add_edge("e4", "PAYS_WITH", "A", "M1")
    _, rows = run(g, "MATCH (c:Customer)-[:PAYS_WITH]->(m:PaymentMethod) RETURN m.id, count(c) AS n ORDER BY m.id")
    assert rows == [["M1", 2], ["M2", 1]]
    assert g.stats()["edges"] == 9


def test_persistence_roundtrip(g, tmp_path):
    path = tmp_path / "g.db"
    g.save(str(path))
    g2 = Graph.load(str(path))
    assert g2.stats() == g.stats()
    _, rows = run(g2, "MATCH (a:Customer {id: 'A'})-[r:REFERRED*1..2]->(b:Customer) RETURN b.id ORDER BY b.id")
    assert rows == [["B"], ["C"], ["D"]]
