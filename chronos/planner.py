"""GalacticOptimizer: decomposition, meta-optimization layer, event simulation, incremental re-planning, scoring."""
import math
import random
import resource
import time
from collections import Counter
from heapq import heappop, heappush

from . import allocation, infrastructure, scheduling
from .generator import edge_attrs
from .ledger import Ledger
from .model import FACILITIES, INF, NR, PID, RES, RES_IMPORTANCE, Mission, Ship
from .routing import Leg, Router

BUDGETS = [(200, 10.0), (2000, 30.0), (20000, 120.0), (10**9, 600.0)]     # planets -> seconds
W_POS = {"population_survival": 30, "resource_security": 20, "economic_growth": 10, "scientific_progress": 10,
         "territorial_expansion": 5, "mission_success": 25}
W_NEG = {"transport_cost": 4, "resource_waste": 2, "mission_failures": 5, "risk": 4, "energy": 1, "compute": 1}


def peak_mb():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


class Optimizer:
    def __init__(self, world, time_budget=None, mem_budget_mb=4096, seed=0, verbose=False, force=None):
        self.t0 = time.perf_counter()
        self.w, self.g = world, world.galaxy
        self.budget = time_budget or next(b for n, b in BUDGETS if self.g.n <= n)
        self.mem_budget = mem_budget_mb
        self.rnd = random.Random(seed)
        self.seed, self.verbose = seed, verbose
        self.force = force or {}             # {"route":..., "alloc":..., "sched":..., "infra":...}
        self.c = Counter()
        self.choice, self.predictions, self.replans, self.warn = {}, [], [], []
        self.plan = None
        self.built, self.build_value, self.build_bound = [], Counter(), 1.0
        self.money = world.budget
        self.arrived = Counter()
        self.delivered = 0.0
        self.lost_cargo = 0.0
        self.totals = Counter()
        self.log = []                        # executed missions
        self.dirty = set()                   # ships whose plan was rewritten by the current event
        self.users = {}                      # edge -> ships whose committed plan (once) used it
        self.heap = []                       # (finish time, ship, version)
        self.open = set()                    # unassigned mission ids
        self.disabled = set()                # unavailable planet-resources
        self.inbound = {}                    # planet-resource -> set of planned mission ids
        self.follow = []                     # scheduled recovery events

    def left(self):
        return self.budget - (time.perf_counter() - self.t0)

    def at(self, frac):
        return self.t0 + self.budget * frac

    def say(self, *a):
        if self.verbose:
            print(f"[{time.perf_counter() - self.t0:7.2f}s]", *a, flush=True)

    # ------------------------------------------------------------ meta-optimization layer
    def choose_router(self):
        """Race the candidate algorithms on sample queries and pick the lowest predicted total time
        (preprocessing + expected queries x measured time per query)."""
        ms = self.w.missions
        if not ms:
            self.choice["route"] = "dijkstra"
            return Router(self.g, 0)
        nq = 12 * len(ms) + 200
        probe = [self.rnd.choice(ms) for _ in range(24)]

        def race(r, f):
            t = time.perf_counter()
            for m in probe:
                f(m.origin, m.dest, m.profile)
            return (time.perf_counter() - t) / len(probe)
        bare = Router(self.g, 0)
        t = time.perf_counter()
        bare.tree(0, 0)
        per_tree = time.perf_counter() - t
        est = {"dijkstra": race(bare, bare.dijkstra) * nq, "bidirectional": race(bare, bare.bidirectional) * nq}
        prep = per_tree * 4 * len(self.g.w)
        pick = self.force.get("route")
        if pick in ("dijkstra", "bidirectional") or (pick is None and prep > 0.3 * self.budget):
            r, pick = bare, pick or min(est, key=est.get)
        else:
            r = Router(self.g, 4, self.seed)
            est["astar"] = prep + race(r, r.astar) * nq
            est["certified"] = prep + race(r, r.certified) * nq
            pick = pick or min(est, key=est.get)
        r.mode = pick
        r.cache_limit = int(min(1_500_000, max(20_000, (self.mem_budget - peak_mb()) * 400)))   # ~2 KB per leg
        self.choice["route"] = f"{pick} (predicted s: " + ", ".join(f"{k}={v:.2f}" for k, v in est.items()) + ")"
        return r

    # ------------------------------------------------------------ initial plan
    def initial_plan(self):
        self.router = self.choose_router()
        self.say("router", self.choice["route"])
        self.ledger = Ledger(self.w)
        self.fleet = scheduling.Fleet(self.router, self.w.ships, self.w.missions, self.rnd, self.c,
                                      self.ledger)
        # at scale, label-setting per infeasible fuel leg is too slow; another ship is tried instead
        self.fleet.use_fuel_search = self.g.n <= 20000
        self._plan_infra()
        self.open = {m.id for m in self.w.missions}
        self._predict_and_allocate(range(self.g.n))
        self.say("allocation", self.choice.get("alloc"), "supply missions", sum(m.supply for m in self.w.missions))
        self._schedule()
        self._drain()
        self.fleet.on_commit = self._index
        for s in range(len(self.w.ships)):
            self._index(s)
        self._cancel_unassigned_supply()
        for mid in self.open:
            self.w.missions[mid].status = "pending"
        self.t_plan = time.perf_counter() - self.t0
        self.say("planned", len(self.fleet.owner), "open", len(self.open), "value", round(self.fleet.total()))
        return self

    def _plan_infra(self, planets=None, budget=None):
        w = self.w
        planets = range(self.g.n) if planets is None else planets
        items = infrastructure.candidates(w, self.ledger, planets, self.fleet.now)
        budget = int(self.money * 0.85) if budget is None else budget   # 15% reserve for events
        if not items or budget <= 0:
            return []
        n = len(items)
        pick = self.force.get("infra") or ("dp" if n * budget <= 400_000 else "core")
        dl = time.perf_counter() + 0.08 * self.budget
        if pick == "dp":
            sol = infrastructure.dp(items, budget, self.c)
        elif pick == "greedy":
            sol = infrastructure.greedy(items, budget, self.c)
        else:
            sol = infrastructure.core(items, budget, self.c, dl)
        if not self.built:
            self.choice["infra"] = pick
            self.build_bound = max(1e-9, infrastructure.lp_bound(items, self.money))
        for i in sol:
            v, cost, p, f = items[i]
            name, _, days, res, gain, en, popi, _, cat = FACILITIES[f]
            self.money -= cost
            done = self.fleet.now + days
            self.built.append((p, name, self.fleet.now, done, cost))
            self.build_value[cat] += v
            if res is not None:
                self.ledger.schedule(p * NR + res, done, "rate", gain)
            if en:
                self.ledger.schedule(p * NR + 2, done, "rate", en)
                self.totals["energy"] -= en * max(0.0, w.horizon - done)
        return sol

    def _predict(self, planets):
        out = []
        for p in planets:
            for r in range(NR):
                i = p * NR + r
                inb = [(m.deadline, m.amount) for m in (self.w.missions[q] for q in self.inbound.get(i, ()))]
                t, miss = self.ledger.predict(i, self.fleet.now, self.w.horizon, inb)
                if t < self.w.horizon and miss >= 5:
                    out.append(allocation.Demand(p, r, int(min(math.ceil(miss), self.w.cap[i])), t))
        return out

    def _supply(self, planets):
        s = {}
        L = self.ledger
        for p in planets:
            for r in range(NR):
                i = p * NR + r
                if i in self.disabled:
                    continue
                L.flush(i, self.fleet.now)
                if L.rate[i] >= 0 and i not in self.inbound:
                    x = int(L.stock[i] - 0.1 * self.w.cap[i] - self._booked(i))   # 10% safety stock stays home
                    if x >= 10:
                        s[i] = x
        return s

    def _predict_and_allocate(self, planets, local=False):
        """Predict shortages, route surplus to them, turn flows into supply missions."""
        dem = self._predict(planets)
        self.predictions += [(d.planet, RES[d.res], round(d.deadline, 2), d.amount, round(self.fleet.now, 2))
                             for d in dem]
        if not dem:
            return []
        dem.sort(key=lambda d: -allocation.penalty(d, self.fleet.now) * self.w.pop[d.planet])
        if not local:
            cap = 8 * len(self.w.ships)      # only the most harmful shortages can be served by this fleet
            if len(dem) > cap:
                self.c["demands_pruned"] += len(dem) - cap
                dem = dem[:cap]
            supply = self._supply(range(self.g.n))
        else:
            supply = _LazySupply(self)
        arcs = allocation.build_arcs(self.router, dem, supply, 6)
        self.c["flow_arcs"] += sum(map(len, arcs))
        self.c["flow_arcs_full"] += len(dem) * max(1, self.g.n)
        pick = self.force.get("alloc") or "min_cost_flow"
        if pick == "greedy":
            fl = allocation.greedy(dem, supply, arcs, self.fleet.now, self.c)
        else:
            fl = allocation.min_cost_flow(dem, supply, arcs, self.fleet.now, self.c,
                                          time.perf_counter() + 0.15 * max(0.5, self.left()))
        if not local:
            self.choice["alloc"] = pick
        caps = sorted(s.capacity for s in self.w.ships if s.alive)
        big = caps[len(caps) // 2] if caps else 0
        new = []
        for i, s, x in fl:
            d = dem[i]
            while x >= 5 and big:
                q = self._withdraw(s * NR + d.res, min(x, big))   # escrow at planning time
                q = int(q)
                x -= min(x, big)
                if q < 1:
                    break
                imp = RES_IMPORTANCE[d.res] / 10 * min(1.0, 0.4 + self.w.pop[d.planet] / 10000)
                pr = 5 if d.deadline - self.fleet.now < 5 else 4 if d.res in (0, 1, 2, 4) else 2
                prof = PID["emergency"] if pr == 5 else PID["cargo"]
                # arriving after depletion still helps, so the deadline is never hopeless
                dl = max(d.deadline, self.fleet.now + 3)
                m = Mission(len(self.w.missions), s, d.planet, d.res, q, dl, pr, imp, 0, prof, True)
                self.w.missions.append(m)
                self.open.add(m.id)
                self.inbound.setdefault(d.planet * NR + d.res, set()).add(m.id)
                new.append(m.id)
        return new

    def _schedule(self):
        ids = sorted(self.open, key=lambda i: scheduling.Fleet.rule(self.w.missions[i]))
        share = 0.80 if self.w.events else 0.92
        end = self.at(share)
        pick = self.force.get("sched") or ("hybrid" if len(ids) <= 400 else "greedy+lns")
        self.hist = []
        f = self.fleet
        t = time.perf_counter()
        # construction degrades gracefully: fewer candidate ships when the probe predicts an overrun
        probe = ids[:200]
        f.construct(probe, end)
        per = (time.perf_counter() - t) / max(1, len(probe))
        k = 8
        while k > 2 and per * (k / 8) * (len(ids) - len(probe)) > 0.9 * (end - time.perf_counter()):
            k //= 2
        if not f.construct(ids[len(probe):], end, k):
            self.warn.append("greedy construction hit the time budget; remaining missions stay open")
        self.choice["construct_k"] = k
        self.greedy_value = f.total()
        self.say("greedy", round(f.total()), "k", k)
        if pick in ("genetic", "hybrid"):
            stop = end if pick == "genetic" else time.perf_counter() + 0.35 * max(0.0, end - time.perf_counter())
            best, self.hist = scheduling.genetic(f, ids, stop, seed=self.seed)
            if best.total() > f.total():
                best.rnd = f.rnd
                self.fleet = f = best
        if pick in ("greedy+lns", "hybrid"):
            n = len(ids)
            h, self.op_gain = scheduling.lns(f, [i for i in ids if i not in f.owner], end, self.seed,
                                             iters=4000 + 300 * n, window=0.1 * self.budget)
            self.hist += h
        if pick == "hybrid" and end - time.perf_counter() > 0.02 * self.budget:
            self._pareto_refine(30)
        self.choice["sched"] = pick
        self.open = {i for i in ids if i not in f.owner}

    def _pareto_refine(self, top):
        """Replace the loaded leg of the most valuable emergency missions by the Pareto path that maximises
        the true (non-additive) objective: value x P(success) x P(on time) - cost."""
        f = self.fleet
        em = sorted((m for m in self.w.missions if m.id in f.owner and m.profile == 0), key=lambda m: -m.value)
        for m in em[:top]:
            s = f.owner[m.id]
            key = (m.origin, m.dest, m.profile, 0)
            old = self.router.cache.get(key)
            best, keep = f.score[s], old
            for _, path in self.router.pareto(m.origin, m.dest, m.amount):
                self.router.cache[key] = Leg(self.g, m.origin, path, self.g.w[m.profile])
                ev = f.evaluate(s, f.seq[s], keep=False)
                if ev and ev[0] > best + 1e-9:
                    best, keep = ev[0], self.router.cache[key]
            if old is None:
                self.router.cache.pop(key, None)
                continue
            self.router.cache[key] = keep
            if keep is not old:
                self.c["pareto_improved"] += 1
                f.commit(s, f.seq[s], f.evaluate(s, f.seq[s], keep=False))

    def _cancel_unassigned_supply(self):
        for mid in [i for i in self.open if self.w.missions[i].supply]:
            m = self.w.missions[mid]
            m.status = "dropped"
            self.open.discard(mid)
            self.inbound.get(m.dest * NR + m.resource, set()).discard(mid)
            self.ledger.schedule(m.origin * NR + m.resource, self.fleet.now, "add", m.amount)   # escrow released

    # ------------------------------------------------------------ plan index
    def _index(self, s):
        f = self.fleet
        self.dirty.add(s)
        for mid, legs, *_ in f.stops[s]:
            self.w.missions[mid].status = "planned"
            for leg in legs:
                for e in leg.edges:
                    self.users.setdefault(e, set()).add(s)
        if f.stops[s]:
            heappush(self.heap, (f.stops[s][0][3], s, f.version[s]))

    def _drain(self):
        """Missions ejected by repairs return to the open pool; stranded cargo is a failure."""
        self.fleet.settle()
        for q in self.fleet.ejected:
            if q < 0:
                m = self.w.missions[-1 - q]
                self._fail(m)
            elif q not in self.fleet.owner:
                self.open.add(q)
                self.w.missions[q].status = "pending"
        self.fleet.ejected.clear()

    def _fail(self, m):
        m.status = "failed"
        self.open.discard(m.id)
        self.lost_cargo += m.amount
        self.inbound.get(m.dest * NR + m.resource, set()).discard(m.id)

    def advance(self, t):
        """Execute every mission that finishes by t. O(log ships) per completion."""
        f = self.fleet
        while self.heap and self.heap[0][0] <= t:
            tm, s, ver = heappop(self.heap)
            if ver != f.version[s] or not f.stops[s]:
                continue
            f.now = max(f.now, tm)
            stop = f.pop_done(s)
            self._drain()
            mid, legs, dep, fin, p, sd, _ = stop
            m, ship = self.w.missions[mid], self.w.ships[s]
            for leg in legs:
                self.totals["distance"] += leg.dist
                self.totals["fuel"] += leg.fuel
                self.totals["risk"] += leg.risk
                self.totals["cost"] += leg.fuel + ship.op_cost * leg.time / ship.speed
            actual = max(dep, self.rnd.gauss(fin, sd))
            if self.rnd.random() < p:
                m.status = "done" if actual <= m.deadline else "late"
                self.delivered += m.amount
                i = m.dest * NR + m.resource
                self.ledger.schedule(i, actual, "add", m.amount)
                self.inbound.get(i, set()).discard(mid)
            else:
                self._fail(m)
            self.log.append((mid, s, round(dep, 3), round(actual, 3), m.status))
        f.now = max(f.now, t)

    # ------------------------------------------------------------ dynamic events
    def run(self):
        ev = [(e.time, i, e) for i, e in enumerate(self.w.events)]
        self.follow = sorted(ev)
        horizon = self.w.horizon
        while self.follow:
            t, _, e = heappop(self.follow)
            if t >= horizon:
                continue
            self.advance(t)
            a = time.perf_counter()
            info = self.handle(e)
            dt = time.perf_counter() - a
            info.update(time=round(t, 3), type=e.type, ms=round(dt * 1000, 3), target=e.target)
            self.replans.append(info)
        self.advance(horizon)
        self.fleet.avail.clear()
        for s in range(len(self.w.ships)):   # flights still under way at the horizon
            self.fleet.freeze(s)
        self._drain()
        for d, fu, co, ri in self.fleet.sunk:
            self.totals["distance"] += d
            self.totals["fuel"] += fu
            self.totals["cost"] += fu + co
            self.totals["risk"] += ri
        for m in self.w.missions:
            if m.status in ("pending", "planned") and m.deadline < horizon:
                m.status = "failed"
        self.exec_time = time.perf_counter() - self.t0
        return self

    def handle(self, e):
        """Map event -> minimal set of invalid decisions -> local repair. Returns a decision record."""
        f, g, w = self.fleet, self.g, self.w
        ty, i = e.type, e.target
        hit, again, note = set(), set(), ""
        self.dirty.clear()
        f.avail.clear()                      # stocks have grown since the last event
        need = ("ship" if ty.startswith("ship") else "node" if ty in
                ("emergency_request", "production_drop", "population_growth", "resource_unavailable") else None)
        bad = need and not 0 <= i < (len(w.ships) if need == "ship" else g.n)
        if ty == "new_mission":
            bad = not all(0 <= e.data.get(k, -1) < g.n for k in ("origin", "dest"))
        if bad or not 0 <= e.data.get("resource", 0) < NR:
            return {"invalidated": 0, "reassigned": 0, "note": "ignored: unknown target"}
        if ty in ("wormhole_collapse", "route_blocked", "pirate_blockade", "route_danger"):
            if not 0 <= i < g.m or not g.up[i]:
                return {"invalidated": 0, "reassigned": 0, "note": "route absent or already closed"}
            if ty == "route_danger":
                g.risk[i] = min(0.9, g.risk[i] + 0.1 + 0.3 * e.severity)
                g.rel[i] *= 1 - 0.1 * e.severity
            else:
                g.up[i] = 0
                if "duration" in e.data:
                    self._later(e, "route_restored", e.data["duration"])
            g.touch_edge(i)
            hit = self._ships_using(i)
        elif ty == "route_restored":
            g.up[i] = 1
            if g.touch_edge(i):
                self.router.edge_cheaper(i)
            again = set(self.rnd.sample(sorted(self.open), min(10, len(self.open))))
        elif ty == "ship_destroyed" and w.ships[i].alive:
            f.freeze(i)
            w.ships[i].alive = False
            hit = set()
            for k, mid in enumerate(list(f.seq[i])):
                if k == 0 and f.loaded[i] == mid:
                    self._fail(w.missions[mid])
                else:
                    again.add(mid)
            f.loaded[i] = -1
            f.commit(i, [], (0.0, [], f.base[i]))
        elif ty == "ship_failure" and w.ships[i].alive:
            f.freeze(i)
            n, t, v, fu = f.base[i]
            f.base[i] = (n, t + 1 + 4 * e.severity, v, fu)
            hit = {i}
        elif ty in ("emergency_request", "new_mission"):
            d = e.data
            if ty == "new_mission":
                m = Mission(len(w.missions), d["origin"], d["dest"], d["resource"], int(d["amount"]), d["deadline"],
                            d.get("priority", 5), d.get("importance", 1.0), d.get("caps", 0), d.get("profile", 0))
            else:
                r, amt = d["resource"], int(d["amount"])
                src = self.router.nearest(i, PID["emergency"],
                                          lambda u: u != i and self._spare(u * NR + r) >= amt, 1)
                if not src:
                    return {"invalidated": 0, "reassigned": 0, "note": "no supplier in reach"}
                self._withdraw(src[0][0] * NR + r, amt)
                m = Mission(len(w.missions), src[0][0], i, r, amt, e.time + 6, 5, 1.0, 0, 0, True)
                self.inbound.setdefault(i * NR + r, set()).add(m.id)
            w.missions.append(m)
            again.add(m.id)
        elif ty in ("production_drop", "population_growth", "resource_unavailable", "resource_restored"):
            r = e.data.get("resource", 0)
            k = i * NR + r
            if ty == "production_drop":
                dx = -0.6 * w.prod[k] * (0.5 + e.severity)
                dx = max(dx, -w.prod[k])
                w.prod[k] += dx
                self.ledger.change_rate(k, f.now, dx)
            elif ty == "population_growth":
                w.pop[i] *= 1 + 0.5 * e.severity
                for q in range(NR):
                    dx = w.cons[i * NR + q] * 0.4 * e.severity
                    w.cons[i * NR + q] += dx
                    self.ledger.change_rate(i * NR + q, f.now, -dx)
            elif ty == "resource_unavailable":
                if k in self.disabled:
                    return {"invalidated": 0, "reassigned": 0, "note": "already unavailable"}
                self.disabled.add(k)
                self.ledger.change_rate(k, f.now, -w.prod[k])
                e.data["lost"] = w.prod[k]
                self._later(e, "resource_restored", e.data.get("duration", 5))
            else:
                self.disabled.discard(k)
                self.ledger.change_rate(k, f.now, e.data["lost"])
            if ty != "resource_restored":
                again |= set(self._predict_and_allocate([i], local=True))
        elif ty == "new_colony":
            i = self._new_colony(e)
            b = len(self.built)
            self._plan_infra([i], min(self.money, 300))
            note = f"colony {i}, {len(self.built) - b} facilities"
            again |= set(self._predict_and_allocate([i], local=True))
        else:
            return {"invalidated": 0, "reassigned": 0, "note": "no effect"}

        # ---- repair only what is invalid
        if need == "node":
            f.fuel_changed(i)
        f.settle()
        for s in sorted(hit):
            f.freeze(s)
            f.ejected += f.repair(s)
        again |= {q for q in f.ejected if q >= 0}
        self._drain()
        self.open |= again
        ok, dirty = 0, set(hit)
        queue = sorted(again, key=lambda q: -w.missions[q].value)
        for mid in queue:
            m = w.missions[mid]
            if mid in f.owner:
                continue
            x = f.insert_best(m, f.nearby(m, 6), eject=m.priority >= 5)
            if x is None:
                continue
            f.commit(x[1], x[2], x[3])
            self.open.discard(mid)
            dirty.add(x[1])
            ok += 1
            if x[4] is not None:             # bumped mission gets one chance elsewhere
                b = w.missions[x[4]]
                self.open.add(b.id)
                b.status = "pending"
                y = f.insert_best(b, f.nearby(b, 4))
                if y:
                    f.commit(y[1], y[2], y[3])
                    self.open.discard(b.id)
                    dirty.add(y[1])
        self._drain()
        # budgeted polish of the touched neighbourhood only
        polish = min(0.3, 0.5 * max(0.0, self.left()) / (len(self.follow) + 1))
        dirty = [s for s in dirty if w.ships[s].alive and f.seq[s]]
        if dirty and polish > 0.001:
            loc = [q for q in again if q in self.open]
            before = set(f.owner)
            scheduling.lns(f, loc, time.perf_counter() + polish, self.seed, iters=40, focus=dirty)
            self._drain()
            self.open = (self.open | (before - set(f.owner))) - set(f.owner)
        for q in list(self.open & again):
            if w.missions[q].supply:
                self._cancel_one(q)
        return {"invalidated": len(hit) + len(again), "reassigned": ok, "note": note,
                "ships_touched": len(self.dirty), "ships_kept": len(w.ships) - len(self.dirty)}

    def _cancel_one(self, q):
        m = self.w.missions[q]
        m.status = "dropped"
        self.open.discard(q)
        self.inbound.get(m.dest * NR + m.resource, set()).discard(q)
        self.ledger.schedule(m.origin * NR + m.resource, self.fleet.now, "add", m.amount)

    def _booked(self, i):
        """Depot fuel already promised to ships must not be exported."""
        return self.fleet.reserved.get(i // NR, 0.0) if i % NR == scheduling.FUEL else 0.0

    def _withdraw(self, i, x):
        x = self.ledger.withdraw(i, self.fleet.now, x)
        if i % NR == scheduling.FUEL:
            self.fleet.fuel_changed(i // NR)
        return x

    def _spare(self, i):
        if i in self.disabled or i in self.inbound and self.inbound[i]:
            return 0
        self.ledger.flush(i, self.fleet.now)
        return int(self.ledger.stock[i] - 0.1 * self.w.cap[i] - self._booked(i)) if self.ledger.rate[i] >= 0 else 0

    def _later(self, e, ty, dt):
        heappush(self.follow, (e.time + dt, 10**6 + len(self.replans), type(e)(e.time + dt, ty, e.target, 0, e.data)))

    def _ships_using(self, e):
        """Inverted index lookup with lazy validation: O(candidates x remaining plan length)."""
        f, out = self.fleet, set()
        for s in self.users.pop(e, ()):
            if any(e in leg.edges for st in f.stops[s] for leg in st[1]):
                out.add(s)
        self.users[e] = set(out)
        return out

    def _new_colony(self, e):
        g, w, d = self.g, self.w, e.data
        rnd = random.Random(d.get("seed", 0))
        v = g.add_node(d["x"], d["y"], "colony", 1)
        self.router.add_node()
        for u in {u for u in d["links"] if 0 <= u < v}:
            k = g.add_edge(u, v, **edge_attrs(rnd, max(5.0, math.hypot(g.x[u] - g.x[v], g.y[u] - g.y[v]))))
            self.router.edge_cheaper(k)
        for a, x in ((w.pop, 500.0), (w.tech, 1.0), (w.defense, 1.0), (w.strategic, 8.0)):
            a.append(x)
        st = []
        for _ in range(NR):
            c, p = rnd.uniform(3, 8), rnd.uniform(1, 6)
            w.cons.append(c)
            w.prod.append(p)
            w.cap.append(300.0)
            st.append(rnd.uniform(30, 80))
        w.stock.extend(st)
        self.ledger.add_planet(st, [w.prod[v * NR + r] - w.cons[v * NR + r] for r in range(NR)])
        for r in range(NR):
            self.ledger.t0[v * NR + r] = self.fleet.now
        return v

    # ------------------------------------------------------------ results
    def report(self):
        w, T = self.w, self.totals
        surv, sec, shortages, bad = self.ledger.finish(w.horizon)
        st = Counter(m.status for m in w.missions)
        base = [m for m in w.missions if not m.supply or m.status != "dropped"]
        val = sum(m.value for m in base) or 1.0
        got = sum(m.value * (1.0 if m.status == "done" else 0.2 if m.status == "late" else 0) for m in base)
        col = [p for p in range(self.g.n) if self.g.kind[p] == "colony"]
        exe = max(1, len(self.log))
        moved = self.delivered + self.lost_cargo
        third = self.build_bound / 3         # an even split of the LP bound is full marks
        comp = {
            "population_survival": surv, "resource_security": max(0.0, sec),
            "economic_growth": min(1.0, self.build_value["economy"] / third),
            "scientific_progress": min(1.0, self.build_value["science"] / third),
            "territorial_expansion": 0.5 * (sum(p not in bad for p in col) / len(col) if col else 1.0)
            + 0.5 * min(1.0, self.build_value["expansion"] / third),
            "mission_success": got / val,
        }
        neg = {
            "transport_cost": min(1.0, T["cost"] / exe / 1000),
            "resource_waste": (self.ledger.waste + self.lost_cargo) / moved if moved else 0.0,
            "mission_failures": st["failed"] / max(1, len(base)),
            "risk": min(1.0, T["risk"] / exe),
            "energy": min(1.0, T["energy"] / max(1.0, sum(w.prod[2::NR]) * w.horizon)),
            "compute": min(1.0, self.exec_time / self.budget),
        }
        score = sum(W_POS[k] * v for k, v in comp.items()) - sum(W_NEG[k] * v for k, v in neg.items())
        rc, c = self.router.c, self.c
        reductions = {
            # versus Dijkstra settling half the graph per query (average for random pairs)
            "routing_vs_half_graph_dijkstra": 1 - rc["nodes"] / max(1, rc["queries"] * self.g.n / 2),
            "supplier_arcs_vs_full_bipartite": 1 - c["flow_arcs"] / max(1, c["flow_arcs_full"]),
            "knapsack_items_fixed": c["kp_fixed"] / max(1, c["kp_items"]),
        }
        ms = [r["ms"] for r in self.replans]
        stats = {
            "total_civilization_score": round(score, 3),
            "population_survival_rate": round(surv, 4),
            "resources_delivered": round(self.delivered), "resource_shortages": shortages,
            "resource_waste": round(self.ledger.waste + self.lost_cargo),
            "completed_missions": st["done"], "late_missions": st["late"], "failed_missions": st["failed"],
            "open_missions": st["pending"] + st["planned"], "dropped_supply_missions": st["dropped"],
            "total_distance": round(T["distance"]), "total_fuel": round(T["fuel"]),
            "fuel_drawn_from_stocks": round(self.fleet.drawn),
            "refuel_shortfall": round(self.fleet.shortfall, 3),
            "total_transport_cost": round(T["cost"]), "total_risk": round(T["risk"], 2),
            "graph_nodes_explored": rc["nodes"] + rc["frontier_nodes"] + rc["landmark_repair_nodes"],
            "preprocessing_nodes": rc["prep_nodes"],
            "candidate_solutions": c["candidates"],
            "states_explored": rc["labels"] + c["dp_cells"] + c["bb_nodes"] + c["flow_states"],
            "search_space_reduction_pct": {k: round(100 * v, 2) for k, v in reductions.items()},
            "events_handled": len(self.replans),
            "avg_replan_ms": round(sum(ms) / len(ms), 3) if ms else 0.0,
            "max_replan_ms": max(ms, default=0.0),
            "planning_time_s": round(self.t_plan, 3), "total_time_s": round(self.exec_time, 3),
            "time_budget_s": self.budget, "peak_memory_mb": round(peak_mb(), 1),
            "memory_budget_mb": self.mem_budget,
        }
        return {"score": round(score, 3), "components": {k: round(v, 4) for k, v in comp.items()},
                "penalties": {k: round(v, 4) for k, v in neg.items()}, "statistics": stats,
                "algorithms": self.choice, "counters": {**rc, **c}, "warnings": self.warn}

    def snapshot(self):
        """Forward plan, in output-section order. Call after initial_plan()."""
        f, ms = self.fleet, self.w.missions
        assign, sched, routes, alloc = [], [], {}, []
        for s, stops in enumerate(f.stops):
            if stops:
                assign.append({"ship": s, "missions": [x[0] for x in stops]})
            for mid, legs, dep, fin, p, sd, _ in stops:
                m = ms[mid]
                sched.append({"mission": mid, "ship": s, "depart": round(dep, 3), "arrive": round(fin, 3),
                              "arrive_sd": round(sd, 3), "p_success": round(p, 4), "priority": m.priority,
                              "cargo": [RES[m.resource], m.amount], "deadline": round(m.deadline, 2)})
                routes[mid] = [list(leg.nodes) for leg in legs]
                if m.supply:
                    alloc.append({"from": m.origin, "to": m.dest, "resource": RES[m.resource], "amount": m.amount,
                                  "mission": mid})
        return {"spacecraft_assignments": assign, "resource_allocation": alloc, "mission_schedule": sched,
                "routes": routes, "delayed_missions": sorted(self.open),
                "infrastructure": [{"planet": p, "type": n, "start": round(a, 2), "done": round(b, 2), "cost": c}
                                   for p, n, a, b, c in self.built],
                "predicted_shortages": [{"planet": p, "resource": r, "day": d, "missing": a, "predicted_at": t}
                                        for p, r, d, a, t in self.predictions]}

    def verify(self):
        """Independent feasibility check of the committed plan, edge by edge. Raises AssertionError."""
        f, g = self.fleet, self.g
        seen, booked = set(), Counter()
        for s, stops in enumerate(f.stops):
            ship = self.w.ships[s]
            node, t, _, fuel = f.base[s]
            assert [x[0] for x in stops] == f.seq[s], "sequence/stops mismatch"
            assert ship.alive or not stops, "dead ship scheduled"
            for k, (mid, legs, dep, fin, p, sd, taken) in enumerate(stops):
                m = self.w.missions[mid]
                assert mid not in seen and f.owner[mid] == s, "mission assigned twice"
                seen.add(mid)
                assert m.amount <= ship.capacity and not (m.caps & ~ship.caps), "ship constraint"
                assert dep >= t - 1e-6 and dep >= ship.available - 1e-6, "departs before available"
                t = dep
                taken = iter(taken)

                def fill(fuel):
                    v, x = next(taken)
                    assert v == node and x >= 0 and fuel + x <= ship.tank + 1e-6, "refuelling record"
                    booked[v] += x
                    return fuel + x
                for j, leg in enumerate(legs):
                    load = j == 1 or (k == 0 and f.loaded[s] == mid)
                    if g.refuel[node]:
                        fuel = fill(fuel)
                    for e, v in zip(leg.edges, leg.nodes[1:]):
                        assert g.up[e], "closed route used"
                        assert {node, v} == {g.eu[e], g.ev[e]}, "discontinuous path"
                        assert not load or g.cap[e] >= m.amount, "route capacity"
                        fuel -= g.fuel[e]
                        assert fuel >= -1e-6, "fuel exhausted"
                        t += g.mean_time(e) / ship.speed
                        node = v
                        if g.refuel[node]:
                            fuel = fill(fuel)
                assert next(taken, None) is None, "unused refuelling record"
                assert node == m.dest and abs(t - fin) < 1e-6, "arrival mismatch"
        for v, x in booked.items():
            i = v * NR + scheduling.FUEL
            self.ledger.flush(i, f.now)
            low = self.ledger.stock[i] + min(0.0, self.ledger.rate[i]) * max(0.0, self.w.horizon - f.now)
            assert x <= max(0.0, low - 0.1 * self.w.cap[i]) + 1e-3, "depot over-booked"
            assert abs(x - f.reserved[v]) < 1e-3, "reservation index mismatch"
        assert f.shortfall < 1e-3, "ship loaded fuel the planet did not have"
        assert seen == set(f.owner), "owner index mismatch"
        assert not (seen & self.open), "mission both open and planned"
        assert self.money >= 0 and sum(b[4] for b in self.built) + self.money == self.w.budget, "budget"
        return True


class _LazySupply(dict):
    """Supply view evaluated on demand, so a local re-plan never scans the galaxy."""

    def __init__(self, opt):
        super().__init__()
        self.opt = opt

    def get(self, i, default=0):
        if i not in self:
            self[i] = self.opt._spare(i)
        return self[i]
