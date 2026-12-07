"""Route planning: Dijkstra, bidirectional Dijkstra, ALT-A*, certified epsilon-A* (ours), Pareto and
fuel-constrained label setting, and incremental landmark repair for a dynamic graph."""
import random
from heapq import heappop, heappush
from array import array
from collections import Counter

from .model import INF, PID


class Leg:
    """Immutable summary of a path. need/gap/tail make fuel feasibility O(1) for any ship."""
    __slots__ = ("edges", "nodes", "cost", "dist", "fuel", "time", "var", "hazard", "risk", "mincap",
                 "need", "gap", "tail", "stops", "points", "epoch")

    def __init__(self, g, src, edges, w):
        self.edges = tuple(edges)
        nodes = [src]
        cost = dist = fuel = time = var = haz = risk = 0.0
        mincap, since, gap, need = INF, 0.0, 0.0, None
        points = []                          # (refuel node, fuel burned since the previous one)
        if g.refuel[src]:
            need = 0.0
            points.append((src, 0.0))
        u = src
        for e in self.edges:
            u = g.ev[e] if g.eu[e] == u else g.eu[e]
            nodes.append(u)
            cost += w[e]
            dist += g.dist[e]
            f = g.fuel[e]
            fuel += f
            since += f
            time += g.mean_time(e)
            var += g.var_time(e)
            haz += g.hazard(e)
            risk += g.risk[e]
            mincap = min(mincap, g.cap[e])
            if g.refuel[u]:
                points.append((u, since))
                if need is None:
                    need = since
                else:
                    gap = max(gap, since)
                since = 0.0
        self.nodes = tuple(nodes)
        self.cost, self.dist, self.fuel, self.time, self.var = cost, dist, fuel, time, var
        self.hazard, self.risk, self.mincap, self.epoch = haz, risk, mincap, g.epoch
        self.stops = need is not None        # passes at least one refuel point
        self.need = since if need is None else need   # fuel required before first refuel
        self.gap = max(gap, since) if self.stops else 0.0
        self.tail = since
        self.points = tuple(points)

    def fuel_after(self, fuel, tank):
        """Upper bound on arrival fuel (every depot full), or None if infeasible even then: an O(1) reject."""
        if fuel + 1e-9 < self.need or (self.stops and tank + 1e-9 < self.gap):
            return None
        return tank - self.tail if self.stops else fuel - self.fuel


class Router:
    def __init__(self, g, landmarks=4, seed=0, cache_limit=400_000):
        self.g = g
        self.c = Counter()                   # nodes, queries, labels, cache_hits, certified ...
        self.eps = 0.05
        self.mode = "certified"
        self.cache = {}
        self.cache_limit = cache_limit
        self.D = [[] for _ in g.w]           # D[profile][landmark] = distance array
        self.P = [[] for _ in g.w]           # parent edges of each landmark tree
        if landmarks:
            self._build(landmarks, random.Random(seed))

    # ---------------------------------------------------------------- preprocessing
    def tree(self, src, p):
        g, w = self.g, self.g.w[p]
        dist = [INF] * g.n
        par = array("i", [-1]) * g.n
        dist[src] = 0.0
        h = [(0.0, src)]
        while h:
            d, u = heappop(h)
            if d > dist[u]:
                continue
            for v, e in g.nbrs(u):
                nd = d + w[e]
                if nd < dist[v]:
                    dist[v] = nd
                    par[v] = e
                    heappush(h, (nd, v))
        self.c["prep_nodes"] += g.n
        return array("d", dist), par

    def _build(self, k, rnd):
        bal = PID["balanced"]
        far = [INF] * self.g.n
        L = rnd.randrange(self.g.n)
        d0, _ = self.tree(L, bal)
        L = max(range(self.g.n), key=lambda v: d0[v] if d0[v] < INF else -1)
        for _ in range(k):                   # farthest-point landmark selection
            for p in range(len(self.g.w)):
                d, par = self.tree(L, p)
                self.D[p].append(d)
                self.P[p].append(par)
                if p == bal:
                    far = [a if a < b else b for a, b in zip(far, d)]
            L = max(range(self.g.n), key=lambda v: far[v] if far[v] < INF else -1)

    # ---------------------------------------------------------------- dynamic maintenance
    def add_node(self):
        for p in range(len(self.D)):
            for D, P in zip(self.D[p], self.P[p]):
                D.append(INF)
                P.append(-1)

    def edge_cheaper(self, e):
        """Restore |D[u]-D[v]| <= w(e) after a weight decrease (Ramalingam-Reps style partial Dijkstra).
        Weight increases never violate the invariant, so they cost O(1)."""
        g = self.g
        touched = 0
        for p, w in enumerate(g.w):
            for D, P in zip(self.D[p], self.P[p]):
                h = []
                for a, b in ((g.eu[e], g.ev[e]), (g.ev[e], g.eu[e])):
                    if D[a] + w[e] < D[b]:
                        D[b] = D[a] + w[e]
                        P[b] = e
                        h = [(D[b], b)]
                while h:
                    d, u = heappop(h)
                    if d > D[u]:
                        continue
                    touched += 1
                    for v, f in g.nbrs(u):
                        nd = d + w[f]
                        if nd < D[v]:
                            D[v] = nd
                            P[v] = f
                            heappush(h, (nd, v))
        self.c["landmark_repair_nodes"] += touched

    # ---------------------------------------------------------------- point-to-point algorithms
    def _unwind(self, par, s, t):
        out, u, g = [], t, self.g
        while u != s:
            e = par[u]
            out.append(e)
            u = g.eu[e] if g.ev[e] == u else g.ev[e]
        out.reverse()
        return out

    def dijkstra(self, s, t, p, mincap=0):
        return self._search(s, t, p, mincap, [])

    def astar(self, s, t, p, mincap=0):
        return self._search(s, t, p, mincap, [(D, D[t]) for D in self.D[p] if D[t] < INF])

    def certified(self, s, t, p, mincap=0):
        """Certified epsilon-A* (our algorithm).
        1. Splice landmark-tree paths at their meeting node -> real path, upper bound UB.
        2. ALT gives lower bound LB. If UB <= (1+eps) LB answer immediately, no search.
        3. Otherwise bidirectional Dijkstra whose incumbent starts at UB/(1+eps) and whose labels are pruned by
           the two tightest landmarks. Finding nothing better proves UB is (1+eps)-optimal."""
        act = [(D, D[t]) for D in self.D[p] if D[t] < INF]
        lb = max((abs(D[s] - dt) for D, dt in act), default=0.0)
        ub, path = INF, None
        for k, D in enumerate(self.D[p]):
            if D[s] < INF and D[t] < INF:
                cand = self._splice(s, t, self.P[p][k])
                w, cap = self.g.w[p], self.g.cap
                c = sum(w[e] for e in cand)
                if c < ub and all(cap[e] >= mincap for e in cand):
                    ub, path = c, cand
        if path is not None and ub <= (1 + self.eps) * lb + 1e-9:
            self.c["certified_no_search"] += 1
            return path
        act = sorted(((D, D[s], dt) for D, dt in act), key=lambda a: -abs(a[1] - a[2]))[:2]
        found = self.bidirectional(s, t, p, mincap, act, ub / (1 + self.eps))
        return found if found is not None else path

    def _splice(self, s, t, par):
        g = self.g
        pos, ea, u = {s: 0}, [], s
        while par[u] >= 0:
            e = par[u]
            ea.append(e)
            u = g.eu[e] if g.ev[e] == u else g.ev[e]
            pos[u] = len(ea)
        eb, u = [], t
        while u not in pos:
            e = par[u]
            if e < 0:
                return []                    # different components; caller has excluded this case
            eb.append(e)
            u = g.eu[e] if g.ev[e] == u else g.ev[e]
        return ea[:pos[u]] + eb[::-1]

    def _search(self, s, t, p, mincap, act, bound=INF):
        if s == t:
            return []
        g, w, cap = self.g, self.g.w[p], self.g.cap
        start, adj, aeid, extra = g.start, g.adj, g.aeid, g.extra
        dist, par, hv, closed = {s: 0.0}, {}, {}, set()
        heap = [(0.0, s)]
        settled = 0
        try:
            while heap:
                f, u = heappop(heap)
                if u in closed:
                    continue
                closed.add(u)
                settled += 1
                if u == t:
                    return self._unwind(par, s, t)
                du = dist[u]
                a, b = start[u], start[u + 1]
                it = zip(adj[a:b], aeid[a:b])
                if u in extra:
                    it = list(it) + extra[u]
                for v, e in it:
                    nd = du + w[e]
                    if nd >= bound or cap[e] < mincap or nd >= dist.get(v, INF):
                        continue
                    h = hv.get(v)
                    if h is None:
                        h = 0.0
                        for D, dt in act:
                            x = D[v] - dt
                            if x < 0:
                                x = -x
                            if x > h:
                                h = x
                        hv[v] = h
                    if nd + h >= bound:
                        continue
                    dist[v] = nd
                    par[v] = e
                    heappush(heap, (nd + h, v))
            return None
        finally:
            self.c["nodes"] += settled

    def bidirectional(self, s, t, p, mincap=0, act=(), best=INF):
        """Alternating Dijkstra. Optional: act = landmark rows (D, D[s], D[t]) for pruning, best = cost to beat."""
        if s == t:
            return []
        g, w, cap = self.g, self.g.w[p], self.g.cap
        start, adj, aeid, extra = g.start, g.adj, g.aeid, g.extra
        dist, par, closed = ({s: 0.0}, {t: 0.0}), ({}, {}), (set(), set())
        heaps = ([(0.0, s)], [(0.0, t)])
        goal = ([(D, dt) for D, _, dt in act], [(D, ds) for D, ds, _ in act])
        meet, settled = None, 0
        while heaps[0] and heaps[1] and heaps[0][0][0] + heaps[1][0][0] < best:
            k = 0 if heaps[0][0][0] <= heaps[1][0][0] else 1
            heap, dk, do, gk = heaps[k], dist[k], dist[1 - k], goal[k]
            d, u = heappop(heap)
            if u in closed[k]:
                continue
            closed[k].add(u)
            settled += 1
            a, b = start[u], start[u + 1]
            it = zip(adj[a:b], aeid[a:b])
            if u in extra:
                it = list(it) + extra[u]
            for v, e in it:
                nd = d + w[e]
                if nd >= best or cap[e] < mincap or nd >= dk.get(v, INF):
                    continue
                for D, x in gk:
                    h = D[v] - x
                    if nd + h >= best or nd - h >= best:
                        break
                else:
                    dk[v] = nd
                    par[k][v] = e
                    heappush(heap, (nd, v))
                    x = nd + do.get(v, INF)
                    if x < best:
                        best, meet = x, v
        self.c["nodes"] += settled
        if meet is None:
            return None
        return self._unwind(par[0], s, meet) + self._unwind(par[1], t, meet)[::-1]

    def nearest(self, s, p, accept, k, max_settle=2000):
        """Dijkstra frontier from s until k accepted nodes are settled. Returns [(node, cost)]."""
        g, w = self.g, self.g.w[p]
        dist, out, heap, settled = {s: 0.0}, [], [(0.0, s)], 0
        while heap and settled < max_settle:
            d, u = heappop(heap)
            if d > dist[u]:
                continue
            settled += 1
            if accept(u):
                out.append((u, d))
                if len(out) >= k:
                    break
            for v, e in g.nbrs(u):
                nd = d + w[e]
                if nd < dist.get(v, INF):
                    dist[v] = nd
                    heappush(heap, (nd, v))
        self.c["frontier_nodes"] += settled
        return out

    # ---------------------------------------------------------------- multi-criteria
    def pareto(self, s, t, mincap=0, beam=6, max_labels=20000, stretch=1.6):
        """Label-setting over (time, fuel, hazard) with dominance, ALT corridor and per-node beam.
        Exact front when beam and stretch are infinite; otherwise a subset of mutually non-dominated paths."""
        g, p = self.g, PID["balanced"]
        ref = self.astar(s, t, p, mincap)
        if not ref:
            return []
        w = g.w[p]
        bound = stretch * sum(w[e] for e in ref)
        act = [(D, D[t]) for D in self.D[p] if D[t] < INF]
        front, heap, tick = {s: [(0.0, 0.0, 0.0)]}, [(0.0, 0, s, (0.0, 0.0, 0.0), 0.0, None)], 0
        res = []
        while heap and tick < max_labels:
            _, _, u, lab, c, chain = heappop(heap)
            self.c["labels"] += 1
            if lab not in front[u]:
                continue                     # dominated after being pushed
            if u == t:
                path = []
                while chain:
                    path.append(chain[0])
                    chain = chain[1]
                res.append((lab, path[::-1]))
                continue
            for v, e in g.nbrs(u):
                if g.cap[e] < mincap or w[e] == INF:
                    continue
                nc = c + w[e]
                h = max((abs(D[v] - dt) for D, dt in act), default=0.0)
                if nc + h > bound:
                    self.c["labels_pruned"] += 1
                    continue
                nl = (lab[0] + g.mean_time(e), lab[1] + g.fuel[e], lab[2] + g.hazard(e))
                fv = front.setdefault(v, [])
                if any(x[0] <= nl[0] and x[1] <= nl[1] and x[2] <= nl[2] for x in fv):
                    self.c["labels_pruned"] += 1
                    continue
                fv[:] = [x for x in fv if not (nl[0] <= x[0] and nl[1] <= x[1] and nl[2] <= x[2])]
                if len(fv) >= beam:
                    self.c["labels_pruned"] += 1
                    continue
                fv.append(nl)
                tick += 1
                heappush(heap, (nc + h, tick, v, nl, nc, (e, chain)))
        return [r for r in res if r[0] in front[t]]

    def fuel_constrained(self, s, t, p, mincap, fuel, tank, beam=4, max_labels=4000, room=lambda v: INF):
        """Resource-constrained shortest path (NP-hard): labels (cost, fuel left), refuel stops, dominance, beam."""
        g, w = self.g, self.g.w[p]
        act = [(D, D[t]) for D in self.D[p] if D[t] < INF]
        if g.refuel[s]:
            fuel = min(tank, fuel + room(s))
        front, heap, tick = {s: [(0.0, fuel)]}, [(0.0, 0, s, 0.0, fuel, None)], 0
        while heap and tick < max_labels:
            _, _, u, c, f, chain = heappop(heap)
            self.c["labels"] += 1
            if (c, f) not in front[u]:
                continue
            if u == t:
                path = []
                while chain:
                    path.append(chain[0])
                    chain = chain[1]
                return path[::-1]
            for v, e in g.nbrs(u):
                nf, nc = f - g.fuel[e], c + w[e]
                if nf < 0 or nc == INF or g.cap[e] < mincap:
                    continue
                if g.refuel[v]:
                    nf = min(tank, nf + room(v))
                fv = front.setdefault(v, [])
                if any(a <= nc and b >= nf for a, b in fv):
                    self.c["labels_pruned"] += 1
                    continue
                fv[:] = [x for x in fv if not (nc <= x[0] and nf >= x[1])]
                if len(fv) >= beam:
                    continue
                fv.append((nc, nf))
                tick += 1
                h = max((abs(D[v] - dt) for D, dt in act), default=0.0)
                heappush(heap, (nc + h, tick, v, nc, nf, (e, chain)))
        return None

    # ---------------------------------------------------------------- memoised legs
    def _fresh(self, leg):
        """Lazy invalidation: only a leg that contains a changed edge is recomputed."""
        g = self.g
        if leg is None or leg.epoch == g.epoch:
            return True
        ch, ep = g.changed, leg.epoch
        if all(ch[e] <= ep for e in leg.edges):
            leg.epoch = g.epoch
            return True
        self.c["legs_invalidated"] += 1
        return False

    def put(self, key, leg):
        if len(self.cache) < self.cache_limit or key in self.cache:
            self.cache[key] = leg

    def leg(self, s, t, p, mincap=0):
        key = (s, t, p, 0)
        leg = self._get(key)
        if leg is not None and leg.mincap < mincap:
            leg = self._get((s, t, p, mincap))
        return leg

    def _get(self, key):
        hit = self.cache.get(key, 0)
        # shortcut: an unreachable verdict is cached per epoch via (None, epoch), so reopened routes are retried
        if isinstance(hit, tuple):
            if hit[1] == self.g.epoch:
                return None
        elif hit != 0 and self._fresh(hit):
            self.c["cache_hits"] += 1
            return hit
        self.c["queries"] += 1
        s, t, p, mc = key
        edges = getattr(self, self.mode)(s, t, p, mc)
        leg = None if edges is None else Leg(self.g, s, edges, self.g.w[p])
        self.put(key, (None, self.g.epoch) if leg is None else leg)
        return leg

    def leg_fuel(self, s, t, p, mincap, fuel, tank):
        key = ("fuel", s, t, p, mincap, round(fuel, 6), tank)
        hit = self.cache.get(key, 0)
        if isinstance(hit, tuple):
            if hit[1] == self.g.epoch:
                return None
        elif hit != 0 and self._fresh(hit):
            return hit
        edges = self.fuel_constrained(s, t, p, mincap, fuel, tank)
        leg = None if edges is None else Leg(self.g, s, edges, self.g.w[p])
        self.put(key, (None, self.g.epoch) if leg is None else leg)
        return leg
