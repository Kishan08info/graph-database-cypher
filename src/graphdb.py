"""graphdb.py — a small, real property-graph database with a Cypher-subset
query language. Stdlib only.

Storage: SQLite tables ``nodes(id, label, props JSON)`` and
``edges(id, type, src, dst, props JSON)``.

Supported Cypher subset (case-insensitive keywords):

    MATCH (a:Customer)-[:REFERRED*1..3]->(b:Customer)
    WHERE a.churned = false AND b.plan IN ('pro', 'enterprise')
    RETURN b.id, count(a) AS referrers
    ORDER BY referrers DESC LIMIT 10

  - Node patterns: (var:Label {prop: value, ...}), var and label optional.
  - Relationship patterns: -[:TYPE]->, <-[:TYPE]-, -[:TYPE]- (undirected),
    variable length -[:TYPE*1..3]->, -[*]->, -[*2]-.
  - WHERE: =, <>, !=, <, <=, >, >=, IN (...), STARTS WITH, AND, OR, NOT.
  - RETURN: var, var.prop, count(var|*), sum/avg/min/max(var.prop),
    length(var), aliases with AS, DISTINCT, ORDER BY, LIMIT.
  - shortestPath: MATCH p = shortestPath((a:Customer {id: 'C0001'})-[*]-(b:Customer {id: 'C0050'}))
    RETURN p, length(p)

Relationship uniqueness follows Cypher: within one MATCH, a relationship
may only be traversed once. Variable-length paths are simple paths (no
repeated relationship).

This is a demo engine, not Neo4j: no indexes beyond adjacency dicts, no
transactions, no CREATE/DELETE. What it does do — pattern matching,
variable-length traversal, aggregation, shortest paths — it does for real.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict

# --------------------------------------------------------------------------
# Storage
# --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    id    TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    props TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edges (
    id    TEXT PRIMARY KEY,
    type  TEXT NOT NULL,
    src   TEXT NOT NULL,
    dst   TEXT NOT NULL,
    props TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst);
CREATE INDEX IF NOT EXISTS idx_edges_type ON edges(type);
CREATE INDEX IF NOT EXISTS idx_nodes_label ON nodes(label);
"""


class Graph:
    """In-memory property graph loaded from (or saved to) SQLite."""

    def __init__(self):
        self.nodes = {}          # id -> {"label": str, "props": dict}
        self.edges = {}          # id -> {"type": str, "src": str, "dst": str, "props": dict}
        self.out = defaultdict(list)   # node id -> [edge id]
        self.in_ = defaultdict(list)   # node id -> [edge id]
        self.by_label = defaultdict(list)

    # -- mutation ------------------------------------------------------
    # add_node / add_edge are idempotent on id: re-adding the same id
    # replaces the old record instead of duplicating adjacency entries.
    # (The generator can assign the same (customer, method) pair twice;
    # without this, the adjacency lists would count that edge twice while
    # the dict — and the saved DB — hold it once.)
    def add_node(self, node_id, label, **props):
        if node_id in self.nodes:
            self.by_label[self.nodes[node_id]["label"]].remove(node_id)
        self.nodes[node_id] = {"label": label, "props": dict(props)}
        self.by_label[label].append(node_id)

    def add_edge(self, edge_id, type_, src, dst, **props):
        if src not in self.nodes or dst not in self.nodes:
            raise ValueError(f"edge {edge_id} references unknown node")
        if edge_id in self.edges:
            old = self.edges[edge_id]
            self.out[old["src"]].remove(edge_id)
            self.in_[old["dst"]].remove(edge_id)
        self.edges[edge_id] = {"type": type_, "src": src, "dst": dst, "props": dict(props)}
        self.out[src].append(edge_id)
        self.in_[dst].append(edge_id)

    # -- persistence ---------------------------------------------------
    def save(self, path):
        from pathlib import Path as _Path
        _Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        try:
            conn.executescript(SCHEMA)
            conn.execute("DELETE FROM nodes")
            conn.execute("DELETE FROM edges")
            conn.executemany(
                "INSERT INTO nodes VALUES (?,?,?)",
                [(nid, n["label"], json.dumps(n["props"], sort_keys=True))
                 for nid, n in self.nodes.items()],
            )
            conn.executemany(
                "INSERT INTO edges VALUES (?,?,?,?,?)",
                [(eid, e["type"], e["src"], e["dst"], json.dumps(e["props"], sort_keys=True))
                 for eid, e in self.edges.items()],
            )
            conn.commit()
        finally:
            conn.close()

    @classmethod
    def load(cls, path):
        g = cls()
        conn = sqlite3.connect(path)
        try:
            for nid, label, props in conn.execute("SELECT id, label, props FROM nodes"):
                g.nodes[nid] = {"label": label, "props": json.loads(props)}
                g.by_label[label].append(nid)
            for eid, type_, src, dst, props in conn.execute(
                "SELECT id, type, src, dst, props FROM edges"
            ):
                g.edges[eid] = {"type": type_, "src": src, "dst": dst,
                                "props": json.loads(props)}
                g.out[src].append(eid)
                g.in_[dst].append(eid)
        finally:
            conn.close()
        return g

    # -- stats ---------------------------------------------------------
    def stats(self):
        labels = defaultdict(int)
        for n in self.nodes.values():
            labels[n["label"]] += 1
        types = defaultdict(int)
        for e in self.edges.values():
            types[e["type"]] += 1
        return {"nodes": len(self.nodes), "edges": len(self.edges),
                "labels": dict(labels), "types": dict(types)}


# --------------------------------------------------------------------------
# Tokenizer
# --------------------------------------------------------------------------

KEYWORDS = {
    "MATCH", "WHERE", "RETURN", "ORDER", "BY", "ASC", "DESC", "LIMIT",
    "DISTINCT", "AS", "AND", "OR", "NOT", "IN", "COUNT", "SUM", "AVG",
    "MIN", "MAX", "LENGTH", "SHORTESTPATH", "STARTS", "WITH", "TRUE", "FALSE",
    "NULL",
}

TOKEN_RE = re.compile(r"""
    \s*(?:
      (?P<string>'(?:[^']|'')*')
    | (?P<number>-?\d+(?:\.\d+)?)
    | (?P<op><-|->|\.\.|<>|<=|>=|!=|[()\[\]{},:.*=<>\-|])
    | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
    )
""", re.VERBOSE)


class Token:
    def __init__(self, kind, value):
        self.kind = kind      # 'string' | 'number' | 'op' | 'ident' | 'eof'
        self.value = value

    def __repr__(self):
        return f"Token({self.kind}, {self.value!r})"


def tokenize(text):
    tokens = []
    pos = 0
    while pos < len(text):
        m = TOKEN_RE.match(text, pos)
        if not m or m.end() == pos:
            raise ValueError(f"cannot tokenize at {text[pos:pos+20]!r}")
        pos = m.end()
        if m.group("string") is not None:
            tokens.append(Token("string", m.group("string")[1:-1].replace("''", "'")))
        elif m.group("number") is not None:
            raw = m.group("number")
            tokens.append(Token("number", float(raw) if "." in raw else int(raw)))
        elif m.group("op") is not None:
            tokens.append(Token("op", m.group("op")))
        else:
            tokens.append(Token("ident", m.group("ident")))
    tokens.append(Token("eof", None))
    return tokens


# --------------------------------------------------------------------------
# Parser — produces a Query AST
# --------------------------------------------------------------------------

class NodePat:
    def __init__(self, var, label, props):
        self.var, self.label, self.props = var, label, props

    def __repr__(self):
        return f"({self.var or ''}{':' + self.label if self.label else ''} {self.props})"


class RelPat:
    def __init__(self, var, type_, direction, varlen):
        self.var, self.type, self.direction = var, type_, direction
        self.varlen = varlen    # None or (min, max); max may be None (unbounded)

    def __repr__(self):
        return f"-[{self.var or ''}{':' + self.type if self.type else ''}" \
               f"{'*' + str(self.varlen) if self.varlen else ''}]->"


class Query:
    def __init__(self):
        self.patterns = []       # list of chains: [node, rel, node, rel, node, ...]
        self.shortest = None     # (path_var, node_a, node_b, direction) or None
        self.where = None
        self.returns = []        # list of (kind, var, prop, alias)
        self.distinct = False
        self.order_by = []       # list of (key, desc)
        self.limit = None


class Parser:
    def __init__(self, tokens):
        self.toks = tokens
        self.i = 0

    def peek(self):
        return self.toks[self.i]

    def next(self):
        t = self.toks[self.i]
        self.i += 1
        return t

    def is_kw(self, word):
        t = self.peek()
        return t.kind == "ident" and t.value.upper() == word

    def expect_kw(self, word):
        if not self.is_kw(word):
            raise ValueError(f"expected {word}, got {self.peek()!r}")
        self.next()

    def expect_op(self, op):
        t = self.next()
        if t.kind != "op" or t.value != op:
            raise ValueError(f"expected {op!r}, got {t!r}")

    def match_op(self, op):
        t = self.peek()
        if t.kind == "op" and t.value == op:
            self.i += 1
            return True
        return False

    def match_kw(self, word):
        if self.is_kw(word):
            self.i += 1
            return True
        return False

    # -- literals ------------------------------------------------------
    def parse_literal(self):
        t = self.next()
        if t.kind in ("string", "number"):
            return t.value
        if t.kind == "ident" and t.value.upper() == "TRUE":
            return True
        if t.kind == "ident" and t.value.upper() == "FALSE":
            return False
        if t.kind == "ident" and t.value.upper() == "NULL":
            return None
        raise ValueError(f"expected literal, got {t!r}")

    # -- node / rel patterns -------------------------------------------
    def parse_node(self):
        self.expect_op("(")
        var = None
        label = None
        if self.peek().kind == "ident":
            var = self.next().value
        if self.match_op(":"):
            label = self.next().value
        props = {}
        if self.match_op("{"):
            while True:
                key = self.next().value
                self.expect_op(":")
                props[key] = self.parse_literal()
                if not self.match_op(","):
                    break
            self.expect_op("}")
        self.expect_op(")")
        return NodePat(var, label, props)

    def parse_rel(self):
        """Parse -[...]-, -[...]>, <-[...]- (cursor is at the leading '-' or '<-').

        Note: the tokenizer merges '->' and '<-' into single tokens.
        """
        direction = None
        leading_in = False
        t = self.peek()
        if t.value == "<-":
            self.next()
            direction = "in"
            leading_in = True
        elif t.value == "-":
            self.next()
        else:
            raise ValueError(f"expected '-' or '<-' before relationship, got {t!r}")
        self.expect_op("[")
        var = None
        type_ = None
        varlen = None
        if self.peek().kind == "ident":
            var = self.next().value
        if self.match_op(":"):
            type_ = self.next().value
        if self.match_op("*"):
            varlen = self.parse_varlen()
        self.expect_op("]")
        if leading_in:
            # <-[...]- : the trailing dash closes the incoming arrow
            self.expect_op("-")
            direction = "in"
        elif self.peek().value == "->":
            self.next()
            direction = "out"
        elif self.peek().value == "-":
            self.next()
            if self.match_op(">"):
                direction = "out"
            else:
                direction = "both"
        elif self.peek().value == ">":
            self.next()
            direction = "out"
        else:
            raise ValueError(f"expected '-' or '>' after relationship, got {self.peek()!r}")
        return RelPat(var, type_, direction, varlen)

    def parse_varlen(self):
        """After '*': optional min, optional '..', optional max. Returns (min, max).

        Bare '*' is unbounded (1, None); '*2' means exactly 2; '*1..3' is a range.
        """
        lo, hi = 1, None
        num_given = False
        t = self.peek()
        if t.kind == "number":
            lo = self.next().value
            num_given = True
        if self.peek().value == "..":
            self.next()
            if self.peek().kind == "number":
                hi = self.next().value
        elif num_given:
            hi = lo  # *2 means exactly 2
        if hi is not None and hi < lo:
            raise ValueError("variable-length range is empty")
        return (lo, hi)

    def parse_pattern_chain(self):
        chain = [self.parse_node()]
        while self.peek().value in ("-", "<-"):
            chain.append(self.parse_rel())
            chain.append(self.parse_node())
        return chain

    # -- WHERE expressions ----------------------------------------------
    def parse_where(self):
        return self.parse_or()

    def parse_or(self):
        left = self.parse_and()
        while self.match_kw("OR"):
            left = ("or", left, self.parse_and())
        return left

    def parse_and(self):
        left = self.parse_not()
        while self.match_kw("AND"):
            left = ("and", left, self.parse_not())
        return left

    def parse_not(self):
        if self.match_kw("NOT"):
            return ("not", self.parse_not())
        return self.parse_comparison()

    def parse_comparison(self):
        left = self.parse_operand()
        t = self.peek()
        if t.kind == "op" and t.value in ("=", "<>", "!=", "<", "<=", ">", ">="):
            op = self.next().value
            return ("cmp", op, left, self.parse_operand())
        if self.is_kw("IN"):
            self.next()
            self.expect_op("(")
            vals = [self.parse_literal()]
            while self.match_op(","):
                vals.append(self.parse_literal())
            self.expect_op(")")
            return ("in", left, vals)
        if self.is_kw("STARTS"):
            self.next()
            self.expect_kw("WITH")
            return ("startswith", left, self.parse_literal())
        return left

    def parse_operand(self):
        t = self.peek()
        if t.kind == "ident" and self.toks[self.i + 1].value == ".":
            var = self.next().value
            self.next()  # '.'
            prop = self.next().value
            return ("prop", var, prop)
        if t.kind == "ident" and t.value.upper() in ("TRUE", "FALSE", "NULL"):
            return ("lit", self.parse_literal())
        if t.kind in ("string", "number"):
            return ("lit", self.parse_literal())
        if t.kind == "ident":
            return ("var", self.next().value)
        raise ValueError(f"unexpected operand {t!r}")

    # -- RETURN ----------------------------------------------------------
    def parse_return_item(self):
        t = self.peek()
        if t.kind == "ident" and t.value.upper() in ("COUNT", "SUM", "AVG", "MIN", "MAX"):
            fn = self.next().value.upper()
            self.expect_op("(")
            if self.match_op("*"):
                arg = ("star",)
            else:
                var = self.next().value
                prop = None
                if self.match_op("."):
                    prop = self.next().value
                arg = ("ref", var, prop)
            self.expect_op(")")
            alias = None
            if self.match_kw("AS"):
                alias = self.next().value
            return ("agg", fn, arg, alias)
        if t.kind == "ident" and t.value.upper() == "LENGTH":
            self.next()
            self.expect_op("(")
            var = self.next().value
            self.expect_op(")")
            alias = None
            if self.match_kw("AS"):
                alias = self.next().value
            return ("length", var, None, alias)
        var = self.next().value
        prop = None
        if self.match_op("."):
            prop = self.next().value
        alias = None
        if self.match_kw("AS"):
            alias = self.next().value
        return ("ref", var, prop, alias)

    # -- whole query ------------------------------------------------------
    def parse_query(self):
        q = Query()
        self.expect_kw("MATCH")
        # shortestPath form: MATCH p = shortestPath((a)-[*]-(b))
        if (self.peek().kind == "ident"
                and self.toks[self.i + 1].value == "="
                and self.toks[self.i + 2].value.upper() == "SHORTESTPATH"):
            path_var = self.next().value
            self.next()  # '='
            self.next()  # shortestPath
            self.expect_op("(")
            node_a = self.parse_node()
            direction = "both"
            if self.peek().value == "<-":
                self.next()
                direction = "in"
            else:
                self.expect_op("-")
            self.expect_op("[")
            self.expect_op("*")
            self.expect_op("]")
            if self.peek().value == "->":
                self.next()
                direction = "out"
            elif self.peek().value == "-":
                self.next()
                if self.match_op(">"):
                    direction = "out"
            elif self.match_op(">"):
                direction = "out"
            node_b = self.parse_node()
            self.expect_op(")")
            q.shortest = (path_var, node_a, node_b, direction)
        else:
            q.patterns.append(self.parse_pattern_chain())
            while self.match_op(","):
                q.patterns.append(self.parse_pattern_chain())
        if self.match_kw("WHERE"):
            q.where = self.parse_where()
        self.expect_kw("RETURN")
        if self.match_kw("DISTINCT"):
            q.distinct = True
        q.returns.append(self.parse_return_item())
        while self.match_op(","):
            q.returns.append(self.parse_return_item())
        if self.match_kw("ORDER"):
            self.expect_kw("BY")
            while True:
                key_tok = self.next()
                key = key_tok.value
                if self.match_op("."):
                    key = key + "." + self.next().value
                desc = False
                if self.match_kw("DESC"):
                    desc = True
                elif self.match_kw("ASC"):
                    desc = False
                q.order_by.append((key, desc))
                if not self.match_op(","):
                    break
        if self.match_kw("LIMIT"):
            q.limit = self.next().value
        if self.peek().kind != "eof":
            raise ValueError(f"trailing tokens after query: {self.toks[self.i:]!r}")
        return q


def parse(text):
    return Parser(tokenize(text)).parse_query()


# --------------------------------------------------------------------------
# Executor
# --------------------------------------------------------------------------

def _node_matches(graph, node_id, pat):
    node = graph.nodes[node_id]
    if pat.label and node["label"] != pat.label:
        return False
    for k, v in pat.props.items():
        actual = node_id if k == "id" else node["props"].get(k)
        if actual != v:
            return False
    return True


def _rel_matches(graph, edge_id, pat):
    edge = graph.edges[edge_id]
    if pat.type and edge["type"] != pat.type:
        return False
    return True


def _candidate_nodes(graph, pat):
    if pat.label:
        pool = graph.by_label.get(pat.label, [])
    else:
        pool = list(graph.nodes)
    return [nid for nid in pool if _node_matches(graph, nid, pat)]


def _expand_varlen(graph, start_id, rel_pat, used_edges):
    """Yield (end_node_id, [edge ids]) for paths of length lo..hi from start.

    Paths are simple in relationships (no edge reused) and follow direction.
    """
    lo, hi = rel_pat.varlen
    results = []

    def dfs(current, depth, path_edges, visited_nodes):
        if depth >= lo:
            results.append((current, list(path_edges)))
        if hi is not None and depth >= hi:
            return
        for eid in _outgoing(graph, current, rel_pat, used_edges, path_edges):
            edge = graph.edges[eid]
            nxt = edge["dst"] if edge["src"] == current else edge["src"]
            if eid in path_edges:
                continue
            dfs(nxt, depth + 1, path_edges + [eid], visited_nodes | {nxt})

    dfs(start_id, 0, [], {start_id})
    return results


def _outgoing(graph, node_id, rel_pat, used_edges, path_edges):
    """Edge ids leaving/entering node_id matching rel_pat and direction."""
    out = []
    if rel_pat.direction in ("out", "both"):
        for eid in graph.out[node_id]:
            if eid in used_edges or eid in path_edges:
                continue
            if _rel_matches(graph, eid, rel_pat):
                out.append(eid)
    if rel_pat.direction in ("in", "both"):
        for eid in graph.in_[node_id]:
            if eid in used_edges or eid in path_edges:
                continue
            if _rel_matches(graph, eid, rel_pat):
                out.append(eid)
    return out


def _match_chain(graph, chain, bindings, used_edges):
    """Yield extended bindings matching one pattern chain.

    bindings: var -> node id | [edge ids] (var-length rel) | [node ids] (path)
    used_edges: set of edge ids already consumed in this MATCH.
    """
    # bind first node
    first = chain[0]
    if first.var and first.var in bindings:
        starts = [bindings[first.var]] if _node_matches(graph, bindings[first.var], first) else []
    else:
        starts = _candidate_nodes(graph, first)
    for start in starts:
        b = dict(bindings)
        if first.var:
            b[first.var] = start
        yield from _match_steps(graph, chain, 1, start, b, used_edges)


def _match_steps(graph, chain, idx, current_node, bindings, used_edges):
    if idx >= len(chain):
        yield bindings
        return
    rel_pat, node_pat = chain[idx], chain[idx + 1]
    if rel_pat.varlen is None:
        for eid in _outgoing(graph, current_node, rel_pat, used_edges, []):
            edge = graph.edges[eid]
            nxt = edge["dst"] if edge["src"] == current_node else edge["src"]
            if rel_pat.direction == "out" and edge["src"] != current_node:
                continue
            if rel_pat.direction == "in" and edge["dst"] != current_node:
                continue
            if node_pat.var and node_pat.var in bindings and bindings[node_pat.var] != nxt:
                continue
            if not _node_matches(graph, nxt, node_pat):
                continue
            b = dict(bindings)
            if rel_pat.var:
                b[rel_pat.var] = eid
            if node_pat.var:
                b[node_pat.var] = nxt
            yield from _match_steps(graph, chain, idx + 2, nxt, b, used_edges | {eid})
    else:
        for end_node, path_edges in _expand_varlen(graph, current_node, rel_pat, used_edges):
            if node_pat.var and node_pat.var in bindings and bindings[node_pat.var] != end_node:
                continue
            if not _node_matches(graph, end_node, node_pat):
                continue
            b = dict(bindings)
            if rel_pat.var:
                b[rel_pat.var] = path_edges
            if node_pat.var:
                b[node_pat.var] = end_node
            yield from _match_steps(graph, chain, idx + 2, end_node, b,
                                    used_edges | set(path_edges))


def _shortest_path(graph, start_id, end_id, direction):
    """BFS shortest path. Returns list of node ids, or None."""
    if start_id == end_id:
        return [start_id]
    prev = {start_id: None}
    queue = [start_id]
    while queue:
        cur = queue.pop(0)
        nbrs = []
        if direction in ("out", "both"):
            nbrs += [graph.edges[e]["dst"] for e in graph.out[cur]]
        if direction in ("in", "both"):
            nbrs += [graph.edges[e]["src"] for e in graph.in_[cur]]
        for nxt in nbrs:
            if nxt not in prev:
                prev[nxt] = cur
                if nxt == end_id:
                    path = [nxt]
                    while prev[path[-1]] is not None:
                        path.append(prev[path[-1]])
                    return list(reversed(path))
                queue.append(nxt)
    return None


# -- WHERE evaluation -------------------------------------------------------

def _resolve_operand(graph, bindings, operand):
    kind = operand[0]
    if kind == "lit":
        return operand[1]
    if kind == "var":
        return bindings.get(operand[1])
    if kind == "prop":
        _, var, prop = operand
        node_id = bindings.get(var)
        if node_id is None or not isinstance(node_id, str):
            return None
        node = graph.nodes.get(node_id)
        if node is None:
            return None
        if prop == "id":
            return node_id
        return node["props"].get(prop)
    raise ValueError(f"bad operand {operand!r}")


def _eval_where(graph, bindings, expr):
    if expr is None:
        return True
    kind = expr[0]
    if kind == "and":
        return _eval_where(graph, bindings, expr[1]) and _eval_where(graph, bindings, expr[2])
    if kind == "or":
        return _eval_where(graph, bindings, expr[1]) or _eval_where(graph, bindings, expr[2])
    if kind == "not":
        return not _eval_where(graph, bindings, expr[1])
    if kind == "cmp":
        _, op, left, right = expr
        lv = _resolve_operand(graph, bindings, left)
        rv = _resolve_operand(graph, bindings, right)
        if lv is None or rv is None:
            return False
        if op == "=":
            return lv == rv
        if op in ("<>", "!="):
            return lv != rv
        if op == "<":
            return lv < rv
        if op == "<=":
            return lv <= rv
        if op == ">":
            return lv > rv
        if op == ">=":
            return lv >= rv
    if kind == "in":
        lv = _resolve_operand(graph, bindings, expr[1])
        return lv in expr[2]
    if kind == "startswith":
        lv = _resolve_operand(graph, bindings, expr[1])
        return isinstance(lv, str) and lv.startswith(expr[2])
    # bare operand (truthy check)
    return bool(_resolve_operand(graph, bindings, expr))


# -- RETURN projection -------------------------------------------------------

def _return_name(item):
    kind = item[0]
    if kind == "agg":
        _, fn, arg, alias = item
        if alias:
            return alias
        if arg[0] == "star":
            return f"{fn.lower()}(*)"
        return f"{fn.lower()}({arg[1]}{'.' + arg[2] if arg[2] else ''})"
    if kind == "length":
        return item[3] or f"length({item[1]})"
    _, var, prop, alias = item
    if alias:
        return alias
    return f"{var}.{prop}" if prop else var


def _project_value(graph, bindings, item):
    kind = item[0]
    if kind == "ref":
        _, var, prop, _ = item
        val = bindings.get(var)
        if prop is None:
            if isinstance(val, list):  # path variable
                return val
            if isinstance(val, str) and val in graph.nodes:
                node = graph.nodes[val]
                return {"id": val, "label": node["label"], **node["props"]}
            return val
        if isinstance(val, str) and val in graph.nodes:
            if prop == "id":
                return val
            return graph.nodes[val]["props"].get(prop)
        return None
    if kind == "length":
        val = bindings.get(item[1])
        if isinstance(val, list):
            return len(val) - 1 if val and isinstance(val[0], str) and val[0] in graph.nodes else len(val)
        return None
    raise ValueError(f"cannot project non-aggregate item {item!r} in grouped query")


def _agg_value(graph, rows, item):
    _, fn, arg, _ = item
    if fn == "COUNT" and arg[0] == "star":
        return len(rows)
    vals = []
    for bindings in rows:
        if arg[0] == "ref":
            _, var, prop = arg
            val = bindings.get(var)
            if prop is None:
                vals.append(val)
            elif isinstance(val, str) and val in graph.nodes:
                vals.append(val if prop == "id" else graph.nodes[val]["props"].get(prop))
            else:
                vals.append(None)
    vals = [v for v in vals if v is not None]
    if fn == "COUNT":
        return len(vals)
    if not vals:
        return None
    if fn == "SUM":
        return sum(vals)
    if fn == "AVG":
        return sum(vals) / len(vals)
    if fn == "MIN":
        return min(vals)
    if fn == "MAX":
        return max(vals)
    raise ValueError(f"unknown aggregate {fn}")


def execute(graph, text):
    """Run a Cypher-subset query. Returns (columns, rows) — rows are lists."""
    q = parse(text)
    bindings_list = []

    if q.shortest is not None:
        path_var, node_a, node_b, direction = q.shortest
        starts = _candidate_nodes(graph, node_a)
        ends = _candidate_nodes(graph, node_b)
        for s in starts:
            for e in ends:
                path = _shortest_path(graph, s, e, direction)
                if path is None:
                    continue
                b = {}
                if node_a.var:
                    b[node_a.var] = s
                if node_b.var:
                    b[node_b.var] = e
                b[path_var] = path
                bindings_list.append(b)
    else:
        partial = [({}, set())]
        for chain in q.patterns:
            nxt = []
            for bindings, used in partial:
                for b in _match_chain(graph, chain, bindings, used):
                    used2 = set(used)
                    for v, val in b.items():
                        if isinstance(val, str) and val in graph.edges:
                            used2.add(val)
                        elif isinstance(val, list):
                            used2.update(x for x in val if x in graph.edges)
                    nxt.append((b, used2))
            partial = nxt
        bindings_list = [b for b, _ in partial]

    rows = [b for b in bindings_list if _eval_where(graph, b, q.where)]

    columns = [_return_name(it) for it in q.returns]
    has_agg = any(it[0] == "agg" for it in q.returns)

    if has_agg:
        group_keys = [it for it in q.returns if it[0] != "agg"]
        groups = {}
        order = []
        for b in rows:
            key = tuple(_project_value(graph, b, it) for it in group_keys)
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(b)
        out = []
        for key in order:
            gb = groups[key]
            row = []
            for it in q.returns:
                if it[0] == "agg":
                    row.append(_agg_value(graph, gb, it))
                else:
                    row.append(_project_value(graph, gb[0], it))
            out.append(row)
    else:
        out = [[_project_value(graph, b, it) for it in q.returns] for b in rows]

    if q.distinct:
        seen, dedup = set(), []
        for r in out:
            t = tuple(json.dumps(v, sort_keys=True, default=str) for v in r)
            if t not in seen:
                seen.add(t)
                dedup.append(r)
        out = dedup

    if q.order_by:
        name_to_idx = {c: i for i, c in enumerate(columns)}
        for key, desc in reversed(q.order_by):
            idx = name_to_idx.get(key)
            if idx is None:
                # ORDER BY may name a var.prop that is a return alias-less column
                raise ValueError(f"ORDER BY key {key!r} is not a returned column")
            out.sort(key=lambda r: (r[idx] is None, r[idx]), reverse=desc)

    if q.limit is not None:
        out = out[: q.limit]

    return columns, out


def run_file(graph, path):
    """Run every ;-separated statement in a .cypher file."""
    text = open(path).read()
    # strip full-line // comments BEFORE splitting on ';'
    text = "\n".join(ln for ln in text.splitlines()
                     if not ln.strip().startswith("//"))
    results = []
    for stmt in [s.strip() for s in text.split(";") if s.strip()]:
        results.append((stmt, *execute(graph, stmt)))
    return results
