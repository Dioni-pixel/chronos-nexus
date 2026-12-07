"""Synthetic galaxies of any size, deterministic per seed."""
import math
import random
from array import array

from .model import EDGE_COLS, NR, PID, Event, Galaxy, Mission, Ship, World

SIZES = {"small": (100, 500, 50, 12), "medium": (1000, 10000, 500, 40),
         "large": (10000, 100000, 5000, 100), "extreme": (100000, 1000000, 50000, 200)}


def edge_attrs(rnd, d, worm=False):
    dist = 5.0 if worm else max(1.0, d * rnd.uniform(1, 1.3))
    t = dist * rnd.uniform(0.02, 0.035)
    return {"dist": dist, "time": t, "tlo": t * 0.8, "thi": t * 1.5, "fuel": dist * rnd.uniform(0.5, 1.5),
            "risk": 0.05 if worm else rnd.uniform(0, 0.015), "cap": float(rnd.choice([150, 300, 500, 1000])),
            "rel": 0.97 if worm else rnd.uniform(0.993, 0.9995)}


def generate(n, m, nm, ne, seed=1):
    rnd = random.Random(seed)
    side = 10 * math.sqrt(n)
    cs = 20.0                                # ~4 nodes per grid cell
    gw = int(side / cs) + 1
    xs = [rnd.uniform(0, side) for _ in range(n)]
    ys = [rnd.uniform(0, side) for _ in range(n)]
    cells = {}
    for i in range(n):
        cells.setdefault((int(xs[i] / cs), int(ys[i] / cs)), []).append(i)

    def near(i, r=1):
        cx, cy = int(xs[i] / cs), int(ys[i] / cs)
        return cells.get((cx + rnd.randint(-r, r), cy + rnd.randint(-r, r)))

    edges = {}
    cols = {c: array("d") for c in EDGE_COLS}
    worm = bytearray()

    def add(u, v, w=False):
        key = (u, v) if u < v else (v, u)
        if u == v or key in edges:
            return
        edges[key] = len(edges)
        a = edge_attrs(rnd, math.hypot(xs[u] - xs[v], ys[u] - ys[v]), w)
        for c in EDGE_COLS:
            cols[c].append(a[c])
        worm.append(w)

    order = []                               # serpentine chain guarantees connectivity
    for cy in range(gw + 1):
        for cx in (range(gw + 1) if cy % 2 == 0 else range(gw, -1, -1)):
            order += cells.get((cx, cy), [])
    for a, b in zip(order, order[1:]):
        add(a, b)
    for _ in range(max(1, m // 100)):
        add(rnd.randrange(n), rnd.randrange(n), True)
    m = min(m, n * (n - 1) // 2)
    misses = 0
    while len(edges) < m:
        before = len(edges)
        u = rnd.randrange(n)
        c = near(u, 1 + misses // 50)
        if c:
            add(u, rnd.choice(c))
        misses = 0 if len(edges) > before else misses + 1
    kinds = [rnd.choices(["planet", "colony", "station"], [6, 3, 1])[0] for _ in range(n)]
    g = Galaxy(xs, ys, kinds, [k[0] for k in edges], [k[1] for k in edges], cols, worm)
    del edges
    g.refuel = bytearray(k == "station" or rnd.random() < 0.35 for k in kinds)

    pop = array("d", (0 if k == "station" else rnd.lognormvariate(8, 1) for k in kinds))
    prod, cons, stock, cap = (array("d") for _ in range(4))
    for i in range(n):
        for _ in range(NR):
            c = 0.0 if kinds[i] == "station" else rnd.uniform(5, 20)
            p = c * rnd.uniform(1.0, 1.6)
            if c and rnd.random() < 0.06:
                p = c * rnd.uniform(0, 0.7)  # structural deficit
            k = rnd.uniform(400, 900)
            cons.append(c)
            prod.append(p)
            cap.append(k)
            stock.append(k * rnd.uniform(0.15, 0.7))
    ns = max(10, nm // 4)
    ships = []
    for i in range(ns):
        tank = rnd.uniform(200, 500)
        ships.append(Ship(i, rnd.randrange(n), rnd.choice([100, 200, 400]), tank, rnd.uniform(0.8, 2.0),
                          tank * rnd.uniform(0.5, 1), rnd.uniform(0, 3), rnd.uniform(0.96, 0.999),
                          rnd.uniform(0.5, 2), rnd.choice([0, 1, 1, 3, 5, 7])))
    missions = [rand_mission(rnd, i, n, near, 0, 30) for i in range(nm)]
    return World(g, pop, array("d", (rnd.randint(1, 10) for _ in range(n))),
                 array("d", (rnd.randint(1, 10) for _ in range(n))),
                 array("d", (rnd.randint(1, 10) for _ in range(n))), prod, cons, stock, cap,
                 ships, missions, make_events(rnd, g, ns, nm, ne, 30), 20 * n, 30.0)


def rand_mission(rnd, i, n, near, t, horizon):
    o = rnd.randrange(n)
    c = near(o, 4) if rnd.random() < 0.95 else None   # trade is mostly regional
    d = rnd.choice(c) if c else rnd.randrange(n)
    if d == o:
        d = (o + 1) % n
    emer = rnd.random() < 0.2
    pr = rnd.randint(4, 5) if emer else rnd.randint(1, 4)
    return Mission(i, o, d, 4 if emer else rnd.randrange(NR), rnd.randint(10, 100 if emer else 250),
                   t + rnd.uniform(3, max(4, horizon - t)), pr, rnd.random(), 1 if emer else rnd.choice([0, 0, 0, 2]),
                   PID["emergency"] if emer else PID[rnd.choice(["cargo", "balanced"])])


EVENT_TYPES = ["wormhole_collapse", "route_blocked", "pirate_blockade", "ship_destroyed", "emergency_request",
               "production_drop", "new_colony", "population_growth", "resource_unavailable", "new_mission",
               "route_danger", "ship_failure"]


def make_events(rnd, g, ns, nm, ne, horizon, edge_pool=None, types=EVENT_TYPES, t0=1.0):
    """edge_pool lets the benchmark aim route events at edges the plan actually uses (adversarial case)."""
    out = []
    worms = [e for e in range(g.m) if g.wormhole[e]]
    for k in range(ne):
        ty = types[k % len(types)]
        t = rnd.uniform(t0, horizon * 0.8)
        sev, data, tgt = rnd.random(), {}, -1
        if ty == "wormhole_collapse" and worms:
            tgt = rnd.choice(worms)
        elif ty in ("wormhole_collapse", "route_blocked", "pirate_blockade", "route_danger"):
            tgt = rnd.choice(edge_pool) if edge_pool else rnd.randrange(g.m)
            data = {"duration": rnd.uniform(3, 8)} if ty == "pirate_blockade" else {}
        elif ty.startswith("ship"):
            tgt = rnd.randrange(ns)
        elif ty == "new_colony":
            data = {"x": rnd.uniform(0, max(g.x)), "y": rnd.uniform(0, max(g.y)),
                    "links": [rnd.randrange(g.n) for _ in range(3)], "seed": rnd.randrange(10**9)}
        elif ty == "new_mission":
            o, d = rnd.randrange(g.n), rnd.randrange(g.n)
            if edge_pool:
                d = g.adj[g.start[o]]
            data = {"origin": o, "dest": d, "resource": rnd.randrange(NR), "amount": rnd.randint(10, 200),
                    "deadline": t + rnd.uniform(4, 10), "priority": 5, "importance": 1.0, "profile": 0}
        else:
            tgt = rnd.randrange(g.n)
            data = {"resource": 4 if ty == "emergency_request" else rnd.randrange(NR),
                    "amount": rnd.randint(30, 100), "duration": rnd.uniform(3, 8)}
        out.append(Event(t, ty, tgt, sev, data))
    out.sort(key=lambda e: e.time)
    return out
