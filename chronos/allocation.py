"""Resource allocation on a sparse supplier graph: exact min-cost flow (localised SSP) or regret-free greedy."""
import time
from collections import namedtuple
from heapq import heappop, heappush

from .model import INF, NR, PID, RES_IMPORTANCE

Demand = namedtuple("Demand", "planet res amount deadline")


def penalty(d, now):
    """Cost of leaving one unit of demand unmet; grows with importance and urgency."""
    return RES_IMPORTANCE[d.res] * (100.0 + 300.0 / (1.0 + max(0.0, d.deadline - now)))


def build_arcs(router, demands, supply, k):
    """Search-space reduction: exact nearest k suppliers per demand instead of all |S|x|D| arcs.
    One early-terminating Dijkstra per planet-resource. Returns arcs[i] = [(supplier planet, unit cost)]."""
    out = []
    for d in demands:
        r = d.res
        out.append(router.nearest(d.planet, PID["cargo"],
                                  lambda u, r=r, me=d.planet: u != me and supply.get(u * NR + r, 0) >= 10, k))
    return out


def greedy(demands, supply, arcs, now, counter):
    left, flows = dict(supply), []
    for i in sorted(range(len(demands)), key=lambda i: -penalty(demands[i], now)):
        need = demands[i].amount
        for s, c in arcs[i]:                 # already sorted by cost
            key = s * NR + demands[i].res
            x = min(need, left[key])
            counter["candidates"] += 1
            if x > 0 and c < penalty(demands[i], now):
                flows.append((i, s, x))
                left[key] -= x
                need -= x
    return flows


def min_cost_flow(demands, supply, arcs, now, counter, deadline=INF):
    """Successive shortest augmenting paths with potentials. Each search stops at the first free supplier
    (or the 'leave unmet' sink), so work stays local to the contested region. Exact unless time runs out,
    in which case remaining demands fall back to greedy on the residual supply."""
    nd = len(demands)
    sid, keys = {}, []
    adj = []                                 # demand -> {supplier idx: cost}
    for d, a in zip(demands, arcs):
        row = {}
        for s, c in a:
            key = s * NR + d.res
            if key not in sid:
                sid[key] = len(keys)
                keys.append(key)
            row[sid[key]] = c
        adj.append(row)
    ns = len(keys)
    free = [int(supply[k]) for k in keys]
    users = [dict() for _ in range(ns)]      # supplier -> {demand: flow}
    pen = [penalty(d, now) for d in demands]
    T = nd + ns
    pot = [0.0] * (T + 1)
    done = [False] * nd
    for i in range(nd):
        if time.perf_counter() > deadline:
            break
        need = int(demands[i].amount)
        while need > 0:
            dist, par, heap, closed = {i: 0.0}, {}, [(0.0, i)], []
            seen = set()
            while heap:
                du, u = heappop(heap)
                if u in seen:
                    continue
                seen.add(u)
                closed.append((u, du))
                counter["flow_states"] += 1
                if u == T:
                    break
                nxt = []
                if u < nd:
                    nxt = [(nd + j, c) for j, c in adj[u].items()]
                    nxt.append((T, pen[u]))
                else:
                    j = u - nd
                    if free[j] > 0:
                        nxt.append((T, 0.0))
                    else:
                        nxt = [(k, -adj[k][j]) for k in users[j]]
                for v, c in nxt:
                    d2 = du + max(0.0, c + pot[u] - pot[v])
                    if d2 < dist.get(v, INF):
                        dist[v] = d2
                        par[v] = u
                        heappush(heap, (d2, v))
            dT = dist[T]
            for u, du in closed:
                pot[u] += du - dT
            path, u = [T], T
            while u != i:
                u = par[u]
                path.append(u)
            path.reverse()
            last = path[-2]
            x = need
            if last >= nd:
                x = min(x, free[last - nd])
            for a, b in zip(path, path[1:-1]):
                if a >= nd:                  # cancels flow a->b
                    x = min(x, users[a - nd][b])
            for a, b in zip(path, path[1:-1]):
                if a < nd:
                    users[b - nd][a] = users[b - nd].get(a, 0) + x
                else:
                    users[a - nd][b] -= x
                    if not users[a - nd][b]:
                        del users[a - nd][b]
            if last >= nd:
                free[last - nd] -= x
            need -= x
        done[i] = True
    flows = [(i, keys[j] // NR, x) for j in range(ns) for i, x in users[j].items()]
    rest = [i for i in range(nd) if not done[i]]
    if rest:
        have = {}
        for i, _, x in flows:
            have[i] = have.get(i, 0) + x
        sub = [demands[i]._replace(amount=int(demands[i].amount) - have.get(i, 0)) for i in rest]
        left = {**supply, **{k: f for k, f in zip(keys, free)}}
        flows += [(rest[a], s, x) for a, s, x in greedy(sub, left, [arcs[i] for i in rest], now, counter)]
    return flows


def flow_cost(demands, arcs, flows, now):
    got = [0] * len(demands)
    total = 0.0
    for i, s, x in flows:
        got[i] += x
        total += x * dict(arcs[i])[s]
    return total + sum(penalty(d, now) * (int(d.amount) - g) for d, g in zip(demands, got))
