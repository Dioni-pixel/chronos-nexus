"""Fleet scheduling: a mission sequence per ship. Frontier greedy construction, GA, adaptive LNS with SA acceptance."""
import math
import random
import time
from collections import Counter
from heapq import nsmallest

from .model import INF, NR
from .routing import Leg

FUEL = 3


class Fleet:
    COST_FUEL, COST_RISK = 0.01, 2.0

    def __init__(self, router, ships, missions, rnd=None, counter=None, ledger=None):
        self.r, self.ships, self.missions = router, ships, missions
        self.rnd = rnd or random.Random(0)
        self.c = counter if counter is not None else Counter()
        n = len(ships)
        self.base = [(s.location, s.available, 0.0, s.fuel) for s in ships]   # node, time, variance, fuel
        self.loaded = [-1] * n               # mission currently on board
        self.seq = [[] for _ in range(n)]
        self.stops = [[] for _ in range(n)]
        self.score = [0.0] * n
        self.tail = list(self.base)
        self.version = [0] * n
        self.owner = {}
        self.now = 0.0
        self.at = {}                         # tail node -> ships ending there
        for s in range(n):
            self.at.setdefault(self.base[s][0], set()).add(s)
        self.sunk = []                       # (distance, fuel, op cost, risk) already spent by re-planned legs
        self.ejected = []                    # missions thrown out by repairs, drained by the planner
        self.ledger = ledger                 # None = unlimited depots
        self.avail = {}                      # node -> fuel ships may take (cached)
        self.reserved = {}                   # node -> fuel reserved by all committed plans
        self.res = [{} for _ in range(n)]    # ship -> {node: reserved}
        self.over = set()                    # nodes promised more fuel than they can give
        self.drawn = self.shortfall = 0.0
        self.on_commit = None
        self.use_fuel_search = True

    # ---------------------------------------------------------------- depot fuel
    def supply(self, v):
        """Fuel node v can give ships without ever running short itself: lowest projected stock until the
        horizon minus 10% safety. Later production and deliveries are not counted, so it only ever grows
        unless an event or a withdrawal lowers it."""
        a = self.avail.get(v)
        if a is None:
            L = self.ledger
            if L is None:
                return INF
            i = v * NR + FUEL
            L.flush(i, self.now)
            low = L.stock[i] + min(0.0, L.rate[i]) * max(0.0, L.w.horizon - self.now)
            a = self.avail[v] = max(0.0, low - 0.1 * L.w.cap[i])
        return a

    def fuel_changed(self, v):
        self.avail.pop(v, None)
        if self.reserved.get(v, 0.0) > self.supply(v) + 1e-6:
            self.over.add(v)

    def _book(self, s, v, x):
        self.reserved[v] = self.reserved.get(v, 0.0) + x
        r = self.res[s]
        r[v] = r.get(v, 0.0) + x
        if x > 0 and self.reserved[v] > self.supply(v) + 1e-6:
            self.over.add(v)

    def _reserve(self, s):
        """Replace the reservations of ship s by those of its current stops."""
        for v, x in self.res[s].items():
            self.reserved[v] -= x
        self.res[s] = {}
        for stop in self.stops[s]:
            for v, x in stop[6]:
                self._book(s, v, x)

    def _consume(self, s, v, x):
        """Reserved fuel is physically loaded."""
        if x <= 0:
            return
        self._book(s, v, -x)
        self.drawn += x
        if self.ledger is not None:
            self.shortfall += x - self.ledger.withdraw(v * NR + FUEL, self.now, x)
            self.avail.pop(v, None)

    def settle(self):
        """Depots promised too much (event, export, restored state): re-plan only the ships booked there."""
        while self.over:
            v = self.over.pop()
            for s in range(len(self.ships)):
                if self.reserved.get(v, 0.0) <= self.supply(v) + 1e-6:
                    break
                if self.res[s].get(v, 0.0) > 0:
                    self.freeze(s)
                    self.ejected += self.repair(s)

    def _fly(self, s, leg, fuel, draws, own):
        """Fly a leg, filling up at each depot as far as its unreserved stock allows.
        Returns (fuel on arrival, [(node, taken)], new draws) or None."""
        tank = self.ships[s].tank
        if leg.fuel_after(fuel, tank) is None:
            return None
        taken, nd = [], {}
        for v, b in leg.points:
            fuel -= b
            if fuel < -1e-9:
                return None
            x = min(tank - fuel, self.supply(v) - self.reserved.get(v, 0.0) + own.get(v, 0.0)
                    - draws.get(v, 0.0) - nd.get(v, 0.0))
            x = max(0.0, x)
            if x:
                nd[v] = nd.get(v, 0.0) + x
                fuel += x
            taken.append((v, x))
        fuel -= leg.tail
        return None if fuel < -1e-9 else (fuel, taken, nd)

    # ---------------------------------------------------------------- evaluation
    def extend(self, s, state, m, first_loaded=False, draws=None, own=None, keep=()):
        """Append mission m. Returns (state, gain, stop) or None if physically infeasible."""
        ship = self.ships[s]
        node, t, var, fuel = state
        if m.amount > ship.capacity or (m.caps & ~ship.caps) or not ship.alive:
            return None
        self.c["candidates"] += 1
        t = max(t, self.now)
        dep = t
        legs, taken = [], []
        draws, own = {} if draws is None else draws, {} if own is None else own
        cost = haz = 0.0
        hops = [(node, m.dest, m.amount)] if first_loaded else [(node, m.origin, 0), (m.origin, m.dest, m.amount)]
        for h, (a, b, cap) in enumerate(hops):
            leg = fly = None
            if keep:                         # a still valid planned leg is kept, so freed depots cannot break a plan
                leg = self._planned(keep[h - len(hops)], a, b, cap) if len(keep) >= len(hops) else None
                fly = self._fly(s, leg, fuel, draws, own) if leg else None
            if fly is None:
                leg = self.r.leg(a, b, m.profile, cap)
                if leg is None:
                    return None
                fly = self._fly(s, leg, fuel, draws, own)
            if fly is None:
                if not self.use_fuel_search:
                    return None
                leg = self.r.leg_fuel(a, b, m.profile, cap, fuel, ship.tank)   # optimistic, cached
                if leg is None:
                    return None
                fly = self._fly(s, leg, fuel, draws, own)
                if fly is None:              # depots on that route are dry: search with real stocks
                    self.c["dry_depot_searches"] += 1
                    edges = self.r.fuel_constrained(
                        a, b, m.profile, cap, fuel, ship.tank, max_labels=1000,
                        room=lambda v: max(0.0, self.supply(v) - self.reserved.get(v, 0.0) + own.get(v, 0.0)
                                           - draws.get(v, 0.0)))
                    if edges is None:
                        return None
                    leg = Leg(self.r.g, a, edges, self.r.g.w[m.profile])
                    fly = self._fly(s, leg, fuel, draws, own)
                    if fly is None:
                        return None
            fuel = fly[0]
            taken += fly[1]
            for v, x in fly[2].items():
                draws[v] = draws.get(v, 0.0) + x
            dt = leg.time / ship.speed
            t += dt
            var += leg.var / ship.speed ** 2
            haz += leg.hazard
            cost += self.COST_FUEL * leg.fuel + ship.op_cost * dt * 0.2 + self.COST_RISK * leg.risk
            legs.append(leg)
            if t > m.deadline + 4 * math.sqrt(var) + 1e-9:
                self.c["pruned_late"] += 1
                if not first_loaded:
                    return None
        p = math.exp(-haz) * ship.reliability
        sd = math.sqrt(var)
        on = 0.5 * (1 + math.erf((m.deadline - t) / (sd * 1.41421356))) if sd > 1e-9 else float(t <= m.deadline)
        gain = m.value * p * (0.2 + 0.8 * on) - cost
        return (m.dest, t, var, fuel), gain, (m.id, tuple(legs), dep, t, p, sd, tuple(taken))

    def _planned(self, leg, a, b, cap):
        """The planned leg (or its remainder when already under way) if none of its routes changed."""
        if leg.nodes[-1] != b or a not in leg.nodes or leg.mincap < cap or not self.r._fresh(leg):
            return None
        k = leg.nodes.index(a)
        return leg if k == 0 else Leg(self.r.g, a, leg.edges[k:], self.r.g.w[1])

    def evaluate(self, s, seq, keep=True):
        """Full simulation of one ship. Returns (score, stops, tail) or None."""
        st, score, stops, draws = self.base[s], 0.0, [], {}
        old = self.stops[s]
        for k, mid in enumerate(seq):
            keep = keep and k < len(old) and old[k][0] == mid      # unchanged prefix only
            x = self.extend(s, st, self.missions[mid], k == 0 and self.loaded[s] == mid, draws, self.res[s],
                            old[k][1] if keep else ())
            if x is None:
                return None
            st, g, stop = x
            score += g
            stops.append(stop)
        return score, stops, st

    def commit(self, s, seq, ev):
        for mid in self.seq[s]:
            if self.owner.get(mid) == s:
                del self.owner[mid]
        self.at[self.tail[s][0]].discard(s)
        self.seq[s] = list(seq)
        self.score[s], self.stops[s], self.tail[s] = ev
        self._reserve(s)
        self.at.setdefault(self.tail[s][0], set()).add(s)
        for mid in seq:
            self.owner[mid] = s
        self.version[s] += 1
        if self.on_commit:
            self.on_commit(s)

    def total(self):
        return sum(self.score)

    # ---------------------------------------------------------------- construction
    def nearby(self, m, k):
        """Frontier dispatch (ours): one Dijkstra from the pickup point yields the k nearest capable fleet tails,
        replacing |ships| shortest-path queries."""
        found = []

        def accept(u):
            hit = False
            for s in self.at.get(u, ()):
                sh = self.ships[s]
                if sh.alive and m.amount <= sh.capacity and not (m.caps & ~sh.caps):
                    found.append(s)
                    hit = True
            return hit
        self.r.nearest(m.origin, m.profile, accept, k, max_settle=1500)
        for _ in range(min(3, k - len(found), len(self.ships))):   # sparse region: sample the rest of the fleet
            s = self.rnd.randrange(len(self.ships))
            if s not in found:
                found.append(s)
        return found

    def append_best(self, m, k=8):
        best = None
        for s in self.nearby(m, k):
            x = self.extend(s, self.tail[s], m, False)
            if x and x[1] > 0:
                # prefer ships that finish early: they stay useful for later missions
                key = x[1] - 0.02 * m.value * max(0.0, x[0][1] - self.now)
                if best is None or key > best[0]:
                    best = (key, s, x)
        if best is None:
            return False
        _, s, (st, g, stop) = best
        self.at[self.tail[s][0]].discard(s)
        self.seq[s].append(m.id)
        self.stops[s].append(stop)
        self.score[s] += g
        self.tail[s] = st
        for v, x in stop[6]:
            self._book(s, v, x)
        self.at.setdefault(st[0], set()).add(s)
        self.owner[m.id] = s
        self.version[s] += 1
        if self.on_commit:
            self.on_commit(s)
        return True

    @staticmethod
    def rule(m):
        return -m.value / math.sqrt(max(0.5, m.deadline))

    def construct(self, mids, deadline=INF, k=8):
        for mid in mids:
            if time.perf_counter() > deadline:
                return False
            self.append_best(self.missions[mid], k)
        return True

    def insert_best(self, m, ships, eject=False):
        """Best insertion over all positions; optionally bump one less valuable mission. Returns
        (gain, ship, seq, eval, bumped) or None."""
        best, slots = None, []
        ms, g = self.missions, self.r.g

        def d(a, b):
            return math.hypot(g.x[a] - g.x[b], g.y[a] - g.y[b])
        for s in set(ships):
            sh = self.ships[s]
            if not sh.alive or m.amount > sh.capacity or (m.caps & ~sh.caps):
                continue
            self.freeze(s)
            lo = 1 if self.loaded[s] >= 0 else 0
            seq = self.seq[s]
            for pos in range(lo, len(seq) + 1):
                a = ms[seq[pos - 1]].dest if pos else self.base[s][0]
                detour = d(a, m.origin)
                if pos < len(seq):
                    b = ms[seq[pos]].origin
                    detour += d(m.dest, b) - d(a, b)
                slots.append((detour, s, pos))
        # granular neighbourhood: only the geometrically most promising slots get exact routing
        for _, s, pos in nsmallest(8, slots):
            seq = self.seq[s]
            trials = [(seq[:pos] + [m.id] + seq[pos:], None)]
            if eject and pos < len(seq):
                trials.append((seq[:pos] + [m.id] + seq[pos + 1:], seq[pos]))
            for tr, out in trials:
                ev = self.evaluate(s, tr)
                if ev and (best is None or ev[0] - self.score[s] > best[0]):
                    best = (ev[0] - self.score[s], s, tr, ev, out)
        return best if best and best[0] > 1e-9 else None

    # ---------------------------------------------------------------- time
    def freeze(self, s):
        """Make 'now' the base of ship s: executed edges are sunk, only the future may change."""
        node, t, var, fuel = self.base[s]
        if t >= self.now:
            return
        if not self.seq[s]:
            self.base[s] = (node, self.now, 0.0, fuel)
            self.at[self.tail[s][0]].discard(s)
            self.tail[s] = self.base[s]
            self.at.setdefault(node, set()).add(s)
            return
        ship, g = self.ships[s], self.r.g
        mid, legs, *_, taken = self.stops[s][0]
        taken = iter(taken)                  # one entry per depot passed, in flight order
        hops = [(leg, self.loaded[s] == mid or k == 1) for k, leg in enumerate(legs)]
        sd, sf, sr, st = 0.0, 0.0, 0.0, t
        load = self.loaded[s] >= 0
        for leg, on_board in hops:
            if t >= self.now:
                break
            load = on_board
            if g.refuel[node]:
                v, x = next(taken)
                fuel += x
                self._consume(s, v, x)
            for k, e in enumerate(leg.edges):
                if t >= self.now:
                    break
                t += g.mean_time(e) / ship.speed
                fuel -= g.fuel[e]
                node = leg.nodes[k + 1]
                if g.refuel[node]:
                    v, x = next(taken)
                    fuel += x
                    self._consume(s, v, x)
                sd += g.dist[e]
                sf += g.fuel[e]
                sr += g.risk[e]
        self.base[s] = (node, t, 0.0, fuel)
        self.loaded[s] = mid if load else -1
        self.sunk.append((sd, sf, ship.op_cost * (t - st), sr))
        self.ejected += self.repair(s)

    def pop_done(self, s):
        """First mission finished on schedule; the remaining plan is untouched."""
        stop = self.stops[s].pop(0)
        self.seq[s].pop(0)
        self.owner.pop(stop[0], None)
        self.loaded[s] = -1
        m = self.missions[stop[0]]
        fuel = self.base[s][3] - sum(leg.fuel for leg in stop[1])
        for v, x in stop[6]:
            fuel += x
            self._consume(s, v, x)
        fuel = max(0.0, fuel)                # rounding only
        self.base[s] = (m.dest, stop[3], stop[5] ** 2, fuel)
        self.ejected += self.repair(s)
        return stop

    def repair(self, s):
        """Constraint repair: re-evaluate ship s; eject the missions that no longer fit. Returns ejected ids."""
        seq, out = list(self.seq[s]), []
        ev = self.evaluate(s, seq)
        while ev is None and seq:
            lo = 1 if self.loaded[s] >= 0 and len(seq) > 1 else 0
            best = None
            for k in range(lo, len(seq)):
                e2 = self.evaluate(s, seq[:k] + seq[k + 1:]) if not (k == 0 and self.loaded[s] >= 0) else None
                if e2 and (best is None or e2[0] > best[0]):
                    best = (e2[0], k, e2)
            if best is None:
                k = len(seq) - 1
                if k == 0 and self.loaded[s] >= 0:
                    self.loaded[s] = -1      # cargo is stranded and lost
                    out.append(-1 - seq.pop())
                    ev = (0.0, [], self.base[s])
                    break
                out.append(seq.pop())
                ev = self.evaluate(s, seq)
            else:
                out.append(seq.pop(best[1]))
                ev = best[2]
        self.commit(s, seq, ev if ev else (0.0, [], self.base[s]))
        return out


# -------------------------------------------------------------------- metaheuristics
def decode(fleet, order, k=8):
    """Permutation -> schedule on a blank copy of the fleet sharing routes and cache."""
    f = Fleet(fleet.r, fleet.ships, fleet.missions, random.Random(1), fleet.c, fleet.ledger)
    f.now = fleet.now
    f.construct(order, k=k)
    return f


def genetic(fleet, mids, deadline, pop=16, gens=10**9, patience=25, seed=0, start=None):
    """Permutation GA: OX crossover, swap mutation, tournament, elitism. Returns (best fleet, history)."""
    rnd = random.Random(seed)
    base = sorted(mids, key=lambda i: Fleet.rule(fleet.missions[i]))
    P = []
    for i in range(pop):
        o = base[:]
        for _ in range(0 if i == 0 else 2 + len(o) // 8 * (i % 4)):
            a, b = rnd.randrange(len(o)), rnd.randrange(len(o))
            o[a], o[b] = o[b], o[a]
        f = decode(fleet, o)
        P.append((f.total(), i, o, f))
        if time.perf_counter() > deadline:
            break
    P.sort(key=lambda x: (-x[0], x[1]))
    hist, stale, tick = [(time.perf_counter(), P[0][0])], 0, pop
    while gens > 0 and stale < patience and time.perf_counter() < deadline and len(mids) > 1 and len(P) > 1:
        gens -= 1
        new = P[:2]
        while len(new) < pop and time.perf_counter() < deadline:
            a, b = (min(rnd.sample(P, min(3, len(P))), key=lambda x: -x[0])[2] for _ in "ab")
            i, j = sorted(rnd.sample(range(len(a) + 1), 2))
            mid = set(a[i:j])
            rest = [x for x in b if x not in mid]
            o = rest[:i] + a[i:j] + rest[i:]
            if rnd.random() < 0.6:
                x, y = rnd.randrange(len(o)), rnd.randrange(len(o))
                o.insert(y, o.pop(x))
            f = decode(fleet, o)
            tick += 1
            new.append((f.total(), tick, o, f))
        fleet.c["ga_individuals"] += len(new) - 2
        new.sort(key=lambda x: (-x[0], x[1]))
        stale = 0 if new[0][0] > P[0][0] + 1e-9 else stale + 1
        P = new
        hist.append((time.perf_counter(), P[0][0]))
    return P[0][3], hist


def lns(fleet, open_ids, deadline, seed=0, iters=10**9, focus=None, window=INF):
    """Adaptive large neighbourhood search. Operators are chosen by a bandit on gain per second;
    worse states are accepted with simulated-annealing probability and the best state is restored at the end.
    All deltas touch at most a handful of ships, never the whole schedule."""
    rnd = random.Random(seed)
    fleet.settle()
    pending = list(open_ids)
    ops = {"insert": [1.0, 1e-3], "relocate": [1.0, 1e-3], "ruin": [1.0, 1e-3], "cross": [1.0, 1e-3]}
    t_begin = time.perf_counter()
    cur = best = fleet.total()
    best_seq = {}                            # ship -> sequence at best state, only for ships changed since
    T0 = 0.05 * cur / max(1, len(fleet.owner)) + 1e-6   # scale of one mission, independent of problem size
    mark = (t_begin, best)
    hist = [(t_begin, cur)]
    active = list(focus) if focus is not None else list(range(len(fleet.ships)))
    near_cache = {}

    def near(m):
        c = near_cache.get(m.id)
        if c is None:
            c = near_cache[m.id] = fleet.nearby(m, 5)
        return c + [rnd.choice(active)]

    def snap(s):                             # full state: restoring needs no re-evaluation
        return list(fleet.seq[s]), (fleet.score[s], list(fleet.stops[s]), fleet.tail[s])

    def apply(s, seq, ev):
        best_seq.setdefault(s, snap(s))
        fleet.commit(s, seq, ev)

    n, lost = 0, []
    while active and n < iters:
        now = time.perf_counter()
        if now >= deadline:
            break
        if now - mark[0] > window:           # stagnation: more time no longer buys quality
            if best - mark[1] < 2e-4 * abs(best):
                break
            mark = (now, best)
        n += 1
        tot = {o: g / t for o, (g, t) in ops.items()}
        hi = max(tot.values())
        # probability matching with a floor keeps every operator alive
        name = rnd.choices(list(tot), [0.1 * hi + v + 1e-12 for v in tot.values()])[0]
        T = T0 * max(0.02, 1 - (now - t_begin) / max(1e-9, deadline - t_begin)) if deadline < INF else T0 * 0.2
        undo, before = {}, cur
        removed = []

        def mod(s, seq, ev):
            undo.setdefault(s, snap(s))
            apply(s, seq, ev)
        if fleet.ejected:
            pending += [q for q in fleet.ejected if q >= 0]
            if any(q < 0 for q in fleet.ejected):   # cargo stranded: older states are no longer reachable
                lost += [q for q in fleet.ejected if q < 0]
                best_seq.clear()
                best = cur
            fleet.ejected.clear()
        if name == "insert":
            if pending:
                i = rnd.randrange(len(pending))
                mid = pending[i]
                if mid in fleet.owner:       # lazy O(1) deletion
                    pending[i] = pending[-1]
                    pending.pop()
                    continue
                m = fleet.missions[mid]
                x = fleet.insert_best(m, near(m), eject=True)
                if x:
                    mod(x[1], x[2], x[3])
                    if x[4] is not None:
                        removed.append(x[4])
        else:
            s = rnd.choice(active)
            fleet.freeze(s)
            lo = 1 if fleet.loaded[s] >= 0 else 0
            movable = fleet.seq[s][lo:]
            if name == "cross":
                s2 = rnd.choice(near(fleet.missions[movable[0]])) if movable else s
                if s2 != s and fleet.ships[s].alive and fleet.ships[s2].alive:
                    fleet.freeze(s2)
                    lo2 = 1 if fleet.loaded[s2] >= 0 else 0
                    i, j = rnd.randint(lo, len(fleet.seq[s])), rnd.randint(lo2, len(fleet.seq[s2]))
                    a = fleet.seq[s][:i] + fleet.seq[s2][j:]
                    b = fleet.seq[s2][:j] + fleet.seq[s][i:]
                    ea, eb = fleet.evaluate(s, a), fleet.evaluate(s2, b)
                    if ea and eb:
                        mod(s, a, ea)
                        mod(s2, b, eb)
            elif movable:
                take = [rnd.choice(movable)] if name == "relocate" else rnd.sample(movable, min(3, len(movable)))
                if name == "ruin":           # also loosen one neighbouring ship
                    s2 = rnd.choice(near(fleet.missions[take[0]]))
                    fleet.freeze(s2)
                    if s2 != s:
                        lo2 = 1 if fleet.loaded[s2] >= 0 else 0
                        take += fleet.seq[s2][lo2:][:2]
                for mid in take:
                    o = fleet.owner.get(mid)
                    if o is None:
                        continue
                    sq = [q for q in fleet.seq[o] if q != mid]
                    ev = fleet.evaluate(o, sq)
                    if ev:
                        mod(o, sq, ev)
                        removed.append(mid)
                for mid in sorted(removed, key=lambda q: -fleet.missions[q].value):
                    m = fleet.missions[mid]
                    x = fleet.insert_best(m, set(near(m)) | {s})
                    if x:
                        mod(x[1], x[2], x[3])
        delta = sum(fleet.score[s] - old[0] for s, (_, old) in undo.items())
        cur = before + delta
        if undo and (fleet.over or delta < 0 and rnd.random() >= math.exp(delta / T)):
            for s, (sq, ev) in undo.items():
                fleet.commit(s, sq, ev)
            cur, delta = before, 0.0
            fleet.over = {v for v in fleet.over if fleet.reserved[v] > fleet.supply(v) + 1e-6}
            if fleet.over:                   # booked out by a re-timed ship, not by this move
                fleet.settle()
        else:
            pending += [q for q in removed if q not in fleet.owner]
            if cur > best + 1e-9:
                best = cur
                best_seq.clear()
                hist.append((time.perf_counter(), best))
        st = ops[name]
        st[0] = 0.995 * st[0] + max(0.0, delta)
        st[1] = 0.995 * st[1] + time.perf_counter() - now
    if not any(q < 0 for q in fleet.ejected):
        for s, (sq, ev) in best_seq.items():
            fleet.commit(s, sq, ev)
    fleet.over = {v for v in fleet.over if fleet.reserved[v] > fleet.supply(v) + 1e-6}
    fleet.settle()
    fleet.ejected += lost                    # stranded cargo is accounted for by the planner
    fleet.c["lns_iterations"] += n
    return hist, {o: round(g / t, 2) for o, (g, t) in ops.items()}

