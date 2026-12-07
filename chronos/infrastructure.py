"""Infrastructure selection = 0/1 knapsack. Core algorithm: reduced-cost variable fixing + exact DP on the core."""
import time
from .model import FACILITIES, NR, RES_IMPORTANCE


def candidates(world, ledger, planets, now):
    """[(value, cost, planet, facility)], value justified in README section 3.4."""
    out = []
    for p in planets:
        if world.pop[p] <= 0:
            continue
        base = 0.5 + world.strategic[p] / 10
        popf = min(2.0, world.pop[p] / 5000)
        for f, (_, cost, days, res, gain, _, popi, strat, cat) in enumerate(FACILITIES):
            if now + days >= world.horizon:
                continue
            v = strat * base + 5 * popi * popf
            if res is not None:
                r = ledger.rate[p * NR + res]
                if r < 0:                    # local production removes a predicted shortage
                    v += RES_IMPORTANCE[res] * min(gain, -r) * 0.5 * (world.horizon - now - days) / world.horizon
            if cat == "science":
                v *= 0.7 + world.tech[p] / 20
            if f == 4:
                v *= 1.5 - world.defense[p] / 20
            out.append((v, cost, p, f))
    return out


def _greedy_order(items):
    return sorted(range(len(items)), key=lambda i: -items[i][0] / items[i][1])


def greedy(items, W, counter):
    take, left = [], W
    for i in _greedy_order(items):
        if items[i][1] <= left:
            take.append(i)
            left -= items[i][1]
    best = max((i for i in range(len(items)) if items[i][1] <= W), key=lambda i: items[i][0], default=None)
    if best is not None and items[best][0] > sum(items[i][0] for i in take):
        take = [best]                        # makes the 1/2-approximation guarantee hold
    counter["candidates"] += len(items)
    return take


def lp_bound(items, W):
    left, v = W, 0.0
    for i in _greedy_order(items):
        a, c = items[i][:2]
        if c > left:
            return v + a * left / c
        v += a
        left -= c
    return v


def dp(items, W, counter, idx=None):
    """Exact O(nW) dynamic program with per-item bit rows for reconstruction."""
    idx = list(range(len(items))) if idx is None else idx
    W = min(W, sum(items[i][1] for i in idx))
    best = [0.0] * (W + 1)
    keep = []
    for i in idx:
        v, c = items[i][:2]
        row = bytearray(W + 1)
        for b in range(W, c - 1, -1):
            x = best[b - c] + v
            if x > best[b] + 1e-12:
                best[b] = x
                row[b] = 1
        keep.append(row)
    counter["dp_cells"] += len(idx) * (W + 1)
    out, b = [], W
    for k in range(len(idx) - 1, -1, -1):
        if keep[k][b]:
            out.append(idx[k])
            b -= items[idx[k]][1]
    return out


def branch_and_bound(items, W, counter, deadline=float("inf"), idx=None, max_nodes=10**12):
    """Depth-first B&B with Dantzig bound; anytime (returns incumbent on timeout)."""
    order = sorted(range(len(items)) if idx is None else idx, key=lambda i: -items[i][0] / items[i][1])
    n = len(order)
    V = [items[i][0] for i in order]
    C = [items[i][1] for i in order]
    sv, sc = [0.0], [0]
    for v, c in zip(V, C):
        sv.append(sv[-1] + v)
        sc.append(sc[-1] + c)
    from bisect import bisect_right

    def ub(k, v, left):
        j = bisect_right(sc, sc[k] + left) - 1
        r = v + sv[j] - sv[k]
        return r + V[j] * (left - sc[j] + sc[k]) / C[j] if j < n else r
    best, best_set = 0.0, []
    stack = [(0, 0.0, W, None)]
    nodes = 0
    while stack:
        k, v, left, chain = stack.pop()
        nodes += 1
        if nodes >= max_nodes or nodes % 1024 == 0 and time.perf_counter() > deadline:
            counter["bb_incomplete"] += 1
            break
        if v > best + 1e-12:
            best, best_set = v, chain
        if k == n or ub(k, v, left) <= best + 1e-9:
            continue
        stack.append((k + 1, v, left, chain))
        if C[k] <= left:
            stack.append((k + 1, v + V[k], left - C[k], (order[k], chain)))
    counter["bb_nodes"] += nodes
    out = []
    while best_set:
        out.append(best_set[0])
        best_set = best_set[1]
    return out


def core(items, W, counter, deadline=float("inf"), max_cells=3_000_000):
    """Ours: greedy LB + LP UB; item j is fixed when flipping it costs more than the gap (provably safe).
    The core goes to B&B with a node cap; if the cap is hit, to exact DP when the table fits max_cells;
    otherwise the B&B incumbent is kept, with gap (LP bound - value) known. Never worse than greedy."""
    if not items:
        return []
    order = _greedy_order(items)
    left, take, lam = W, [], 0.0
    for i in order:
        if items[i][1] > left:
            lam = items[i][0] / items[i][1]  # break item density = LP dual price
            break
        left -= items[i][1]
        take.append(i)
    g = greedy(items, W, counter)
    LB, UB = sum(items[i][0] for i in g), lp_bound(items, W)
    inset = set(take)
    f1, free = [], []
    for i, (v, c, *_) in enumerate(items):
        if UB - abs(v - lam * c) < LB - 1e-9:
            if i in inset:
                f1.append(i)
        else:
            free.append(i)
    counter["kp_fixed"] += len(items) - len(free)
    counter["kp_items"] += len(items)
    rest = W - sum(items[i][1] for i in f1)
    before = counter["bb_incomplete"]
    sol = branch_and_bound(items, rest, counter, deadline, free, 200_000)
    if counter["bb_incomplete"] > before:
        if len(free) * (min(rest, sum(items[i][1] for i in free)) + 1) <= max_cells:
            sol = dp(items, rest, counter, free)
    sol = f1 + sol
    return sol if sum(items[i][0] for i in sol) >= LB else g
