"""Closed-form lazy stock ledger: nothing is ticked; each planet-resource advances only when touched."""
from array import array
from heapq import heappop, heappush

from .model import CRITICAL, INF, NR


class Ledger:
    def __init__(self, world):
        self.w = world
        n = len(world.stock)
        self.stock = array("d", world.stock)
        self.rate = array("d", (a - b for a, b in zip(world.prod, world.cons)))
        self.t0 = array("d", bytes(8 * n))
        self.short = array("d", bytes(8 * n))
        self.waste = 0.0                     # delivered units that did not fit in storage
        self.ops = {}                        # idx -> heap[(time, seq, kind, value)]
        self.seq = 0

    def add_planet(self, stock, rates):
        for s, r in zip(stock, rates):
            self.stock.append(s)
            self.rate.append(r)
            self.t0.append(0.0)
            self.short.append(0.0)

    def _run(self, i, t):
        dt = t - self.t0[i]
        if dt <= 0:
            return
        r, s = self.rate[i], self.stock[i]
        if r >= 0:
            # storage full: production is throttled; a stock delivered above cap never occurs (see _apply)
            self.stock[i] = max(s, min(self.w.cap[i], s + r * dt))
        elif s + r * dt >= 0:
            self.stock[i] = s + r * dt
        else:
            self.short[i] += -r * dt - s
            self.stock[i] = 0.0
        self.t0[i] = t

    def flush(self, i, t):
        q = self.ops.get(i)
        while q and q[0][0] <= t:
            tm, _, kind, x = heappop(q)
            self._run(i, tm)
            self._apply(i, kind, x)
        self._run(i, t)

    def _apply(self, i, kind, x):
        if kind == "rate":
            self.rate[i] += x
        else:
            room = max(0.0, self.w.cap[i] - self.stock[i])
            self.stock[i] += min(x, room)
            self.waste += max(0.0, x - room)

    def schedule(self, i, t, kind, x):
        """Apply later (deliveries, finished buildings)."""
        self.seq += 1
        heappush(self.ops.setdefault(i, []), (max(t, self.t0[i]), self.seq, kind, x))

    def withdraw(self, i, t, x):
        self.flush(i, t)
        x = min(x, self.stock[i])
        self.stock[i] -= x
        return x

    def change_rate(self, i, t, dx):
        self.flush(i, t)
        self.rate[i] += dx

    def predict(self, i, t, horizon, inbound=()):
        """(shortage time or inf, total missing units until horizon), given inbound [(time, amount)].
        Walks the piecewise-linear stock curve; O(#changes log #changes)."""
        self.flush(i, t)
        s, r, cap = self.stock[i], self.rate[i], self.w.cap[i]
        pts = list(self.ops.get(i, ())) + [(a, 0, "add", x) for a, x in inbound]
        if not pts:                          # overwhelmingly common
            if r >= 0:
                return INF, 0.0
            first = t + s / -r
            return (first, -r * (horizon - t) - s) if first < horizon else (INF, 0.0)
        first, miss, now = INF, 0.0, t
        for tm, _, kind, x in sorted(pts) + [(horizon, 0, "add", 0.0)]:
            tm = min(max(tm, now), horizon)
            end = s + r * (tm - now)
            if end < 0:
                first = min(first, now + s / -r)
                miss -= end
                end = 0.0
            s, now = min(cap, end), tm
            if kind == "rate":
                r += x
            else:
                s = min(cap, s + x)
        return first, miss

    def finish(self, horizon):
        """Flush everything; returns (population survival, resource security, shortages, planets with shortage)."""
        w = self.w
        n = len(w.pop)
        alive = total = need = unmet = 0.0
        bad = set()
        events = 0
        for p in range(n):
            loss = 0.0
            for r in range(NR):
                i = p * NR + r
                self.flush(i, horizon)
                c = w.cons[i] * horizon
                need += c
                sh = min(self.short[i], c) if c else 0.0
                if sh > 1e-6:
                    events += 1
                    unmet += sh
                    if r in CRITICAL:
                        bad.add(p)
                        loss = max(loss, sh / c)
            total += w.pop[p]
            alive += w.pop[p] * (1 - 0.8 * loss)
        return alive / total if total else 1.0, 1 - unmet / need if need else 1.0, events, bad
