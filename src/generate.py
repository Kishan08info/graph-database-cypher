"""generate.py — build the Northwind Analytics customer graph (seeded, seed 42).

Nodes: Customer (300), Order (~2,000), Product (24), PaymentMethod (~320),
Plan (4). Edges: REFERRED, PLACED, CONTAINS, PAYS_WITH, ON_PLAN.

Deliberate structure, so the queries have something real to find:
  - referral chains up to depth 4 (about 40% of customers were referred),
  - ~30 payment methods shared by 2-6 customers (shared-card rings),
  - churn concentrated among customers whose referrer churned (contagion),
  - a few high-value enterprise customers at the centre of referral trees.
"""

from __future__ import annotations

import csv
import json
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from graphdb import Graph

SEED = 42

FIRST = ["Ava", "Liam", "Maya", "Noah", "Zoe", "Ethan", "Ivy", "Lucas", "Nora",
         "Owen", "Ruby", "Felix", "Lena", "Marcus", "Priya", "Diego", "Sana",
         "Tom", "Hana", "Kenji", "Amara", "Jasper", "Tara", "Omar", "Elsa",
         "Ravi", "Clara", "Yusuf", "Mina", "Andre"]
LAST = ["Tanaka", "Patel", "Garcia", "Kim", "Novak", "Silva", "Okafor",
        "Lindqvist", "Moreau", "Rossi", "Haddad", "Kowalski", "Nguyen",
        "Fischer", "Ali", "Costa", "Weber", "Singh", "Dubois", "Larsen"]

PLANS = {
    "starter": {"price": 29, "weight": 0.34},
    "growth": {"price": 79, "weight": 0.33},
    "pro": {"price": 199, "weight": 0.22},
    "enterprise": {"price": 499, "weight": 0.11},
}
CHANNELS = ["organic", "paid search", "referral", "social", "partner"]
COUNTRIES = ["US", "CA", "GB", "DE", "IN", "AU"]

PRODUCTS = [
    ("Analytics Dashboard", "reporting", 49), ("API Access", "platform", 99),
    ("SSO Add-on", "security", 149), ("Data Export", "reporting", 29),
    ("Custom Reports", "reporting", 79), ("Audit Log", "security", 59),
    ("Slack Integration", "integrations", 39), ("Salesforce Sync", "integrations", 199),
    ("Zapier Connector", "integrations", 29), ("Mobile App", "platform", 0),
    ("Team Seats Pack", "platform", 89), ("Priority Support", "support", 129),
    ("Onboarding Pack", "support", 249), ("Dedicated CSM", "support", 399),
    ("Sandbox Env", "platform", 59), ("EU Data Residency", "security", 179),
    ("HIPAA Pack", "security", 299), ("Usage Alerts", "reporting", 19),
    ("Forecasting Module", "reporting", 119), ("Churn Alerts", "reporting", 69),
    ("Webhook Pack", "integrations", 49), ("CSV Import", "platform", 9),
    ("White-label", "platform", 349), ("Training Credits", "support", 99),
]


def _pick_plan(rng):
    r = rng.random()
    acc = 0.0
    for plan, spec in PLANS.items():
        acc += spec["weight"]
        if r <= acc:
            return plan
    return "enterprise"


def generate(seed=SEED):
    rng = random.Random(seed)
    g = Graph()

    # -- plans ------------------------------------------------------------
    for plan, spec in PLANS.items():
        g.add_node(f"plan:{plan}", "Plan", name=plan, monthly_price=spec["price"])

    # -- products ---------------------------------------------------------
    for i, (name, cat, price) in enumerate(PRODUCTS, start=1):
        g.add_node(f"P{i:03d}", "Product", name=name, category=cat, price=price)

    # -- customers --------------------------------------------------------
    start = date(2025, 7, 1)
    customers = []
    for i in range(1, 301):
        cid = f"C{i:04d}"
        plan = _pick_plan(rng)
        signup = start + timedelta(days=rng.randrange(0, 365))
        channel = rng.choice(CHANNELS)
        # churn: base 18%, higher for starter, lower for enterprise
        base = {"starter": 0.26, "growth": 0.18, "pro": 0.12, "enterprise": 0.07}[plan]
        churned = rng.random() < base
        g.add_node(cid, "Customer",
                   name=f"{rng.choice(FIRST)} {rng.choice(LAST)}",
                   plan=plan, channel=channel,
                   country=rng.choice(COUNTRIES),
                   signup_date=signup.isoformat(), churned=churned)
        g.add_edge(f"E-ON-{cid}", "ON_PLAN", cid, f"plan:{plan}")
        customers.append((cid, plan, signup, churned))

    # -- referrals: ~40% referred by an earlier customer; chains to depth 4
    referred = set()
    for cid, plan, signup, churned in customers:
        if rng.random() < 0.55:
            earlier = [c for c in customers if c[2] < signup and c[0] != cid]
            if earlier:
                referrer = rng.choice(earlier)[0]
                g.add_edge(f"E-REF-{cid}", "REFERRED", referrer, cid)
                referred.add(cid)
    # churn contagion: customers whose referrer churned are more likely churned.
    # NOTE: iterate sorted(referred), not the set itself — set order depends on
    # the per-process hash seed, which would make generation non-reproducible.
    referrer_of = {}
    for e in g.edges.values():
        if e["type"] == "REFERRED":
            referrer_of[e["dst"]] = e["src"]
    for cid in sorted(referred):
        ref = referrer_of[cid]
        if g.nodes[ref]["props"]["churned"] and not g.nodes[cid]["props"]["churned"]:
            if rng.random() < 0.45:
                g.nodes[cid]["props"]["churned"] = True

    # -- payment methods: mostly 1 per customer, ~30 shared by 2-6 customers
    methods = []
    for i in range(1, 321):
        mid = f"M{i:04d}"
        g.add_node(mid, "PaymentMethod",
                   last4=f"{rng.randrange(1000, 9999)}",
                   type=rng.choice(["visa", "mastercard", "amex"]))
        methods.append(mid)
    shared = rng.sample(methods, 30)
    shared_assign = {}
    for mid in shared:
        shared_assign[mid] = rng.randrange(2, 7)
    mi = 0
    for cid, plan, signup, churned in customers:
        n_methods = 2 if rng.random() < 0.15 else 1
        for _ in range(n_methods):
            # prefer a shared method that still needs members
            avail = [m for m, need in shared_assign.items() if need > 0]
            if avail and rng.random() < 0.5:
                mid = rng.choice(avail)
                shared_assign[mid] -= 1
            else:
                mid = methods[mi % len(methods)]
                mi += 1
            g.add_edge(f"E-PAY-{cid}-{mid}", "PAYS_WITH", cid, mid)

    # -- orders: ~2,000, amount scales with plan, status mix
    oid_n = 0
    for cid, plan, signup, churned in customers:
        n_orders = rng.randrange(3, 11)
        for _ in range(n_orders):
            oid_n += 1
            oid = f"O{oid_n:05d}"
            base = PLANS[plan]["price"]
            amount = round(base * rng.uniform(0.8, 3.5), 2)
            r = rng.random()
            status = "paid" if r < 0.82 else ("refunded" if r < 0.91 else "failed")
            odate = signup + timedelta(days=rng.randrange(0, 330))
            g.add_node(oid, "Order", amount=amount, status=status,
                       date=odate.isoformat())
            g.add_edge(f"E-PL-{oid}", "PLACED", cid, oid)
            for prod in rng.sample(PRODUCTS, rng.randrange(1, 4)):
                pid = f"P{PRODUCTS.index(prod) + 1:03d}"
                g.add_edge(f"E-CO-{oid}-{pid}", "CONTAINS", oid, pid)

    return g


def write_csvs(g, data_dir):
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    with open(data_dir / "nodes.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "label", "props_json"])
        for nid, n in sorted(g.nodes.items()):
            w.writerow([nid, n["label"], json.dumps(n["props"], sort_keys=True)])
    with open(data_dir / "edges.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "type", "src", "dst", "props_json"])
        for eid, e in sorted(g.edges.items()):
            w.writerow([eid, e["type"], e["src"], e["dst"], json.dumps(e["props"], sort_keys=True)])


if __name__ == "__main__":
    import sys
    out = Path(__file__).resolve().parent.parent / "data"
    g = generate()
    g.save(out / "graph.db")
    write_csvs(g, out)
    print(json.dumps(g.stats(), indent=2))
