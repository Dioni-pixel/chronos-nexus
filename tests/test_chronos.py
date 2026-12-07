"""Run: python3 -m unittest discover -s tests -v"""
import itertools
import math
import os
import random
import sys
import tempfile
import unittest
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from chronos import allocation, infrastructure  # noqa: E402
from chronos.generator import EVENT_TYPES, edge_attrs, generate, make_events  # noqa: E402
from chronos.ledger import Ledger  # noqa: E402
from chronos.model import INF, NR, Event, World  # noqa: E402
from chronos.planner import Optimizer  # noqa: E402
from chronos.routing import Router  # noqa: E402


def cost(g, p, path):
    return INF if path is None else sum(g.w[p][e] for e in path)


class Routing(unittest.TestCase):
    def check(self, r, rnd, trials=40):
        g = r.g
        for _ in range(trials):
            s, t, p = rnd.randrange(g.n), rnd.randrange(g.n), rnd.randrange(3)
            mc = rnd.choice([0, 0, 200, 400])
            opt = cost(g, p, r.dijkstra(s, t, p, mc))
            for name in ("bidirectional", "astar"):
                got = cost(g, p, getattr(r, name)(s, t, p, mc))
                self.assertTrue(got == opt or math.isclose(got, opt, rel_tol=1e-9), (name, got, opt))
            path = r.certified(s, t, p, mc)
            self.assertLessEqual(cost(g, p, path), (1 + r.eps) * opt + 1e-6)
            if path:
                self.assertTrue(all(g.cap[e] >= mc for e in path))

    def test_all_algorithms_agree_through_dynamic_updates(self):
        rnd = random.Random(3)
        g = generate(200, 800, 20, 0, 5).galaxy
        r = Router(g, 4)
        self.check(r, rnd)
        for _ in range(25):
            e = rnd.randrange(g.m)
            g.up[e] ^= 1
            if rnd.random() < 0.4:           # genuine decreases below the build-time weight
                g.dist[e] *= 0.2
                g.time[e] *= 0.2
                g.fuel[e] *= 0.2
            if g.touch_edge(e):
                r.edge_cheaper(e)
            self.check(r, rnd, 4)
        v = g.add_node(10, 10, "colony")
        r.add_node()
        for u in (0, 100, 199):              # shortcut through a new colony
            r.edge_cheaper(g.add_edge(u, v, **edge_attrs(rnd, 1.0)))
        self.check(r, rnd)

    def test_pareto_front_is_nondominated_and_contains_fastest(self):
        g = generate(60, 180, 10, 0, 2).galaxy
        r = Router(g, 3)
        fr = [lab for lab, _ in r.pareto(0, 40, beam=10**6, stretch=1e9, max_labels=10**7)]
        self.assertTrue(fr)
        for a, b in itertools.permutations(fr, 2):
            self.assertFalse(all(x <= y for x, y in zip(a, b)))
        dist = {0: 0.0}                      # Bellman-Ford on time only
        for _ in range(g.n):
            for e in range(g.m):
                for u, v in ((g.eu[e], g.ev[e]), (g.ev[e], g.eu[e])):
                    if u in dist:
                        dist[v] = min(dist.get(v, INF), dist[u] + g.mean_time(e))
        self.assertAlmostEqual(min(x[0] for x in fr), dist[40])

    def test_stale_leg_is_recomputed(self):
        g = generate(100, 500, 10, 0, 1).galaxy
        r = Router(g, 2)
        leg = r.leg(0, 50, 1)
        other = r.leg(1, 2, 1)
        e = next(e for e in leg.edges if e not in other.edges)
        g.up[e] = 0
        g.touch_edge(e)
        self.assertNotIn(e, r.leg(0, 50, 1).edges)
        self.assertIs(r.leg(1, 2, 1), other)


class Knapsack(unittest.TestCase):
    def test_exact_methods_match_brute_force(self):
        rnd = random.Random(1)
        for _ in range(40):
            it = [(rnd.uniform(1, 30), rnd.randint(3, 25), 0, 0) for _ in range(11)]
            W = rnd.randint(0, 120)
            opt = max(sum(it[i][0] for i in c) for k in range(12) for c in itertools.combinations(range(11), k)
                      if sum(it[i][1] for i in c) <= W)
            c = Counter()
            for f in (infrastructure.dp, infrastructure.branch_and_bound, infrastructure.core):
                s = f(it, W, c)
                self.assertEqual(len(s), len(set(s)))
                self.assertLessEqual(sum(it[i][1] for i in s), W)
                self.assertAlmostEqual(sum(it[i][0] for i in s), opt, msg=f.__name__)
            gv = sum(it[i][0] for i in infrastructure.greedy(it, W, c))
            self.assertGreaterEqual(gv, opt / 2 - 1e-9)
            self.assertGreaterEqual(infrastructure.lp_bound(it, W), opt - 1e-9)


class Flow(unittest.TestCase):
    def test_min_cost_flow_is_optimal(self):
        """Against exhaustive assignment of unit demands."""
        rnd = random.Random(4)
        for _ in range(40):
            dem = [allocation.Demand(100 + i, 0, 1, rnd.uniform(0, 20)) for i in range(4)]
            sup = {j * NR: rnd.randint(0, 2) for j in range(3)}
            arcs = [sorted(((j, rnd.uniform(1, 3000)) for j in range(3)), key=lambda a: a[1]) for _ in dem]
            fl = allocation.min_cost_flow(dem, sup, arcs, 0, Counter())
            best = INF
            for a in itertools.product([None, 0, 1, 2], repeat=4):
                if all(a.count(j) <= sup[j * NR] for j in range(3)):
                    best = min(best, sum(allocation.penalty(d, 0) if j is None else dict(x)[j]
                                         for j, d, x in zip(a, dem, arcs)))
            self.assertAlmostEqual(allocation.flow_cost(dem, arcs, fl, 0), best, places=5)
            gr = allocation.greedy(dem, sup, arcs, 0, Counter())
            self.assertGreaterEqual(allocation.flow_cost(dem, arcs, gr, 0), best - 1e-6)


class Stocks(unittest.TestCase):
    def test_spec_example_shortage_in_25_days(self):
        w = generate(10, 20, 1, 0, 1)
        L = Ledger(w)
        L.stock[0], L.rate[0], w.cap[0] = 10000, -400, 20000
        self.assertEqual(L.predict(0, 0.0, 30.0)[0], 25.0)
        self.assertAlmostEqual(L.predict(0, 0.0, 30.0)[1], 2000)
        self.assertEqual(L.predict(0, 0.0, 30.0, [(20, 2000)])[0], INF)
        self.assertEqual(L.predict(0, 0.0, 30.0, [(28, 2000)])[0], 25.0)

    def test_delivery_overflow_and_shortage_accounting(self):
        w = generate(10, 20, 1, 0, 1)
        L = Ledger(w)
        L.stock[0], L.rate[0], w.cap[0] = 10, -5, 50
        L.schedule(0, 4, "add", 100)         # empty at t=2, 10 units short, then 50 fit and 50 are wasted
        L.flush(0, 4)
        self.assertAlmostEqual(L.short[0], 10)
        self.assertAlmostEqual(L.stock[0], 50)
        self.assertAlmostEqual(L.waste, 50)


class EndToEnd(unittest.TestCase):
    def test_plan_stays_feasible_after_every_event(self):
        for seed in (1, 2, 3):
            w = generate(150, 700, 70, 0, seed)
            opt = Optimizer(w, 2.0, seed=seed).initial_plan()
            opt.verify()
            used = [e for e, s in opt.users.items() if s]
            w.events = make_events(random.Random(seed), w.galaxy, len(w.ships), 70, 48, 30, used, EVENT_TYPES)
            handle, n = opt.handle, [0]

            def checked(e):
                r = handle(e)
                opt.verify()
                n[0] += 1
                return r
            opt.handle = checked
            rep = opt.run().report()
            self.assertGreaterEqual(n[0], 48)
            self.assertTrue(0 < rep["score"] <= 100)
            st = [m.status for m in w.missions]
            self.assertFalse("pending" in st and any(m.status == "pending" and m.deadline < 30 for m in w.missions))

    def test_refuelling_uses_scarce_planet_stock(self):
        w = generate(150, 700, 70, 0, 4)
        for p in range(150):                 # nearly dry depots: ships must compete
            w.stock[p * NR + 3] = 0.1 * w.cap[p * NR + 3] + 15
            w.prod[p * NR + 3] = w.cons[p * NR + 3]
        o = Optimizer(w, 2.0).initial_plan()
        o.verify()
        before = sum(o.ledger.stock[3::NR])
        w.events, o.follow = [], []
        drop = Event(2.0, "production_drop", max(o.fleet.reserved, key=o.fleet.reserved.get), 1.0, {"resource": 3})
        o.advance(2.0)
        o.handle(drop)                       # booked depot loses its production: bookings must shrink
        o.verify()
        rep = o.run().report()
        self.assertGreater(o.fleet.drawn, 0)
        self.assertLess(o.fleet.shortfall, 1e-3)
        self.assertLess(sum(o.ledger.stock[3::NR]), before)
        rich = generate(150, 700, 70, 0, 4)
        r2 = Optimizer(rich, 2.0).initial_plan()
        self.assertGreaterEqual(r2.fleet.total(), o.greedy_value * 0.9)
        self.assertEqual(rep["statistics"]["refuel_shortfall"], 0)

    def test_unaffected_ships_keep_their_plan(self):
        w = generate(300, 1500, 150, 0, 1)
        opt = Optimizer(w, 2.0).initial_plan()
        e = next(e for e, s in opt.users.items() if opt._ships_using(e))
        before = [list(q) for q in opt.fleet.seq]
        info = opt.handle(Event(0.0, "route_blocked", e))
        same = sum(a == b for a, b in zip(before, opt.fleet.seq))
        self.assertGreaterEqual(same, len(before) - info["ships_touched"])
        self.assertLess(info["ships_touched"], len(before) // 2)
        self.assertFalse(opt._ships_using(e))

    def test_save_load_roundtrip_and_validation(self):
        w = generate(50, 150, 10, 6, 1)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "g.json")
            w.save(p)
            x = World.load(p)
            self.assertEqual(list(x.galaxy.w[0]), list(w.galaxy.w[0]))
            self.assertEqual(x.missions, w.missions)
        w.missions[0].dest = 999
        with self.assertRaises(ValueError):
            w.validate()

    def test_degenerate_inputs(self):
        w = generate(20, 40, 0, 12, 1)
        Optimizer(w, 1.0).initial_plan().run().report()
        w = generate(20, 40, 5, 0, 1)        # hostile event targets
        w.events = [Event(1.0, t, 10**6) for t in EVENT_TYPES if t != "new_colony"]
        Optimizer(w, 1.0).initial_plan().run().report()
        w = generate(20, 40, 5, 12, 1)       # nearly disconnected galaxy
        for e in range(0, w.galaxy.m, 2):
            w.galaxy.up[e] = 0
            w.galaxy.touch_edge(e)
        o = Optimizer(w, 1.0).initial_plan()
        o.verify()
        o.run().report()
        w = generate(20, 40, 5, 0, 1)        # no fleet, no budget
        w.ships, w.budget = [], 0
        Optimizer(w, 1.0).initial_plan().run().report()


if __name__ == "__main__":
    unittest.main()
