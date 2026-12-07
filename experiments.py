"""Reproduces every table in README.md.  python3 experiments.py [names...] | charts | tables
Each case runs in its own process so peak memory is honest. Results: results/*.json"""
import json
import random
import subprocess
import sys
import time
from collections import Counter

from chronos import allocation, infrastructure, scheduling
from chronos.generator import EVENT_TYPES, SIZES, generate, make_events
from chronos.ledger import Ledger
from chronos.model import INF
from chronos.planner import Optimizer, peak_mb
from chronos.routing import Router

CASES = {
    "scale": [(s, k) for s, n in (("small", 5), ("medium", 5), ("large", 2), ("extreme", 1))
              for k in range(1, n + 1)],
    "routing": [(s,) for s in SIZES],
    "knapsack": [(n,) for n in (20, 50, 200, 1000, 5000, 20000, 80000)],
    "flow": [(s, k) for s in ("small", "medium", "large") for k in (2, 6, 16)],
    "sched": [(s, v, k) for s in ("small", "medium") for v in ("naive", "greedy", "genetic", "lns", "hybrid")
              for k in (1, 2, 3)],
    "replan": [(s,) for s in ("small", "medium", "large")],
    "proactive": [(s, on, k) for s in ("small", "medium") for on in (1, 0) for k in (1, 2, 3)],
    "pareto": [(v,) for v in ("exhaustive", "dominance", "dominance+corridor", "all")],
}


def scale(size, seed):
    w = generate(*SIZES[size], seed)
    rep = Optimizer(w, seed=seed).initial_plan().run().report()
    rep["peak_mb"] = peak_mb()
    return rep


def routing(size):
    w = generate(*SIZES[size], 1)
    g, rnd = w.galaxy, random.Random(7)
    t = time.perf_counter()
    r = Router(g, 4)
    out = {"prep_s": time.perf_counter() - t}
    for kind in ("mission", "random"):       # random pairs across the galaxy = worst case
        nq = 60 if g.n <= 10000 else 12
        qs = [(m.origin, m.dest, m.profile) for m in rnd.sample(w.missions, min(nq, len(w.missions)))] \
            if kind == "mission" else [(rnd.randrange(g.n), rnd.randrange(g.n), 1) for _ in range(nq)]
        ref = None
        for a in ("dijkstra", "bidirectional", "astar", "certified"):
            r.c.clear()
            t = time.perf_counter()
            cs = [sum(g.w[p][e] for e in getattr(r, a)(s, d, p) or ()) for s, d, p in qs]
            dt = time.perf_counter() - t
            ref = ref or cs
            ratio = [c / o for c, o in zip(cs, ref) if o]
            out[f"{kind}/{a}"] = {"ms": 1000 * dt / len(qs), "nodes": r.c["nodes"] / len(qs),
                                  "cost_ratio": sum(ratio) / len(ratio), "worst_ratio": max(ratio),
                                  "no_search": r.c["certified_no_search"] / len(qs)}
    return out


def knapsack(n):
    rnd = random.Random(n)
    w = generate(max(20, n // 6), max(40, n // 2), 1, 0, 1)
    its = infrastructure.candidates(w, Ledger(w), range(w.galaxy.n), 0)
    its = rnd.sample(its, min(n, len(its)))
    W = 15 * len(its)
    out = {"n": len(its), "W": W, "lp": infrastructure.lp_bound(its, W)}
    for name in ("greedy", "dp", "branch_and_bound", "core"):
        if name == "dp" and len(its) * W > 2e8:
            out[name] = None                 # more than ~1 minute / 200 MB
            continue
        c = Counter()
        t = time.perf_counter()
        kw = {"deadline": t + 10} if name in ("branch_and_bound", "core") else {}
        s = getattr(infrastructure, name)(its, W, c, **kw)
        out[name] = {"value": sum(its[i][0] for i in s), "s": time.perf_counter() - t,
                     "states": c["dp_cells"] + c["bb_nodes"], "fixed": c["kp_fixed"]}
    return out


def flow(size, k):
    w = generate(*SIZES[size], 1)
    o = Optimizer(w, 600)
    o.router = Router(w.galaxy, 0)
    o.ledger = Ledger(w)
    o.fleet = scheduling.Fleet(o.router, w.ships, w.missions)
    dem = o._predict(range(w.galaxy.n))
    sup = o._supply(range(w.galaxy.n))
    # scarcity stress: only a tenth of the suppliers, so demands really compete
    sup = {i: x for i, x in sup.items() if i % 10 == 0}
    t = time.perf_counter()
    arcs = allocation.build_arcs(o.router, dem, sup, k)
    out = {"demands": len(dem), "suppliers": len(sup), "arcs": sum(map(len, arcs)), "arc_s": time.perf_counter() - t}
    for name in ("greedy", "min_cost_flow"):
        c = Counter()
        t = time.perf_counter()
        fl = getattr(allocation, name)(dem, sup, arcs, 0, c)
        out[name] = {"cost": allocation.flow_cost(dem, arcs, fl, 0), "s": time.perf_counter() - t,
                     "moved": sum(x for *_, x in fl), "states": c["flow_states"]}
    return out


def sched(size, variant, seed):
    """Same time budget, same router, only the scheduler differs. Supply missions off: identical mission sets."""
    w = generate(*SIZES[size], seed)
    r = Router(w.galaxy, 4, seed)
    r.mode = "certified"
    ids = list(range(len(w.missions)))
    c = Counter()
    f = scheduling.Fleet(r, w.ships, w.missions, random.Random(seed), c, Ledger(w))
    budget = {"small": 6, "medium": 20}[size]
    t0 = time.perf_counter()
    end = t0 + budget
    order = sorted(ids, key=lambda i: f.rule(w.missions[i]))
    hist = []
    if variant == "naive":                   # first come first served, nearest capable ship
        f.construct(ids, end, k=1)
    elif variant == "genetic":
        f, hist = scheduling.genetic(f, ids, end, seed=seed, patience=10**9)
    else:
        f.construct(order, end)
        hist = [(time.perf_counter(), f.total())]
        if variant == "hybrid":
            b, h = scheduling.genetic(f, ids, time.perf_counter() + 0.35 * budget, seed=seed)
            hist += h
            f = b if b.total() > f.total() else f
        if variant in ("lns", "hybrid"):
            h, _ = scheduling.lns(f, [i for i in ids if i not in f.owner], end, seed)
            hist += h
    return {"value": f.total(), "assigned": len(f.owner), "s": time.perf_counter() - t0, "candidates": c["candidates"],
            "peak_mb": peak_mb(), "hist": [(round(t - t0, 3), round(v, 2)) for t, v in hist]}


def replan(size):
    """Adversarial events aimed at routes in use; incremental repair versus rebuilding the schedule.
    The rebuild baseline is favoured: warm route cache, greedy only, same objective."""
    w = generate(*SIZES[size], 1)
    w.events = []
    o = Optimizer(w, {"small": 5, "medium": 15, "large": 60}[size]).initial_plan()
    o.budget = INF                           # disables only the time-dependent throttling of the polish step
    o.left = lambda: 60.0
    used = [e for e, s in o.users.items() if s]
    types = [t for t in EVENT_TYPES if t != "ship_destroyed"] + ["ship_destroyed"]
    evs = make_events(random.Random(5), w.galaxy, len(w.ships), len(w.missions), 36, 30, used, types, t0=0.1)
    rows = []
    for e in evs:
        o.advance(e.time)
        before, q0 = o.fleet.total(), o.router.c["queries"]
        t = time.perf_counter()
        info = o.handle(e)
        inc = time.perf_counter() - t
        q1 = o.router.c["queries"]
        for s in range(len(w.ships)):        # bring both variants to the same instant (not timed)
            o.fleet.freeze(s)
        o._drain()
        o.verify()
        val, q2 = o.fleet.total(), o.router.c["queries"]
        t = time.perf_counter()
        f = scheduling.Fleet(o.router, w.ships, w.missions, random.Random(1), ledger=o.ledger)
        f.now, f.base, f.loaded = o.fleet.now, list(o.fleet.base), [-1] * len(w.ships)
        f.at, keep = {}, 0.0
        for s in range(len(w.ships)):        # the mission under way is kept in both variants
            if o.fleet.seq[s]:
                g, _, f.base[s] = o.fleet.evaluate(s, o.fleet.seq[s][:1])
                keep += g
        f.tail = list(f.base)
        under_way = {q[0] for q in o.fleet.seq if q}
        for s in range(len(w.ships)):
            f.at.setdefault(f.base[s][0], set()).add(s)
        ids = list((set(o.fleet.owner) | o.open) - under_way)
        ids.sort(key=lambda i: f.rule(w.missions[i]))
        f.construct(ids)
        rows.append({"type": e.type, "inc_ms": inc * 1000, "full_ms": (time.perf_counter() - t) * 1000,
                     "before": before, "inc_value": val, "full_value": keep + f.total(), "inc_queries": q1 - q0,
                     "full_queries": o.router.c["queries"] - q2, "touched": info.get("ships_touched", 0),
                     "ships": len(w.ships)})
    return rows


def proactive(size, on, seed):
    w = generate(*SIZES[size], seed)
    rnd = random.Random(seed)
    for i in range(len(w.stock)):            # crisis scenario: thin reserves
        if rnd.random() < 0.3:
            w.stock[i] *= 0.3
    o = Optimizer(w, {"small": 5, "medium": 15}[size], seed=seed)
    if not on:
        o._predict_and_allocate = lambda *a, **k: []
    o.initial_plan()
    r = o.run().report()
    return {k: r["statistics"][k] for k in ("population_survival_rate", "resource_shortages", "completed_missions")} \
        | {"score": r["score"], "security": r["components"]["resource_security"], "missing": sum(o.ledger.short)}


def pareto(variant):
    g = generate(40, 110, 10, 0, 3).galaxy
    r = Router(g, 4)
    rnd, n, t = random.Random(2), 0, time.perf_counter()
    qs = [(rnd.randrange(g.n), rnd.randrange(g.n)) for _ in range(10)]
    lim = 200_000
    for a, b in qs:
        if variant == "exhaustive":          # simple-path enumeration without dominance
            stack, k = [(a, frozenset([a]))], 0
            while stack and k < lim:
                u, seen = stack.pop()
                k += 1
                if u != b:
                    stack += [(v, seen | {v}) for v, _ in g.nbrs(u) if v not in seen]
            r.c["labels"] += k
        else:
            kw = {"dominance": dict(beam=10**9, stretch=1e9, max_labels=lim),
                  "dominance+corridor": dict(beam=10**9, stretch=1.6, max_labels=lim), "all": {}}[variant]
            n += len(r.pareto(a, b, **kw))
    return {"labels": r.c["labels"] / 10, "front": n / 10, "ms": (time.perf_counter() - t) * 100,
            "pruned": r.c["labels_pruned"] / 10}


def load(name):
    with open(f"results/{name}.json") as f:
        return json.load(f)


def avg(xs):
    xs = list(xs)
    return sum(xs) / len(xs)


def charts():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    C = ["#257de0", "#f47230", "#00b894", "#f2a600"]
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
                         "grid.color": "#e8e7e3", "axes.edgecolor": "#b5b4ae", "axes.axisbelow": True,
                         "figure.facecolor": "#ffffff", "axes.facecolor": "#ffffff", "text.color": "#191919",
                         "axes.labelcolor": "#666666", "xtick.color": "#666666", "ytick.color": "#666666"})

    def save(fig, name):
        fig.tight_layout()
        fig.savefig(f"results/{name}.png", dpi=140)

    rt = load("routing")
    sizes = [c[0] for c in CASES["routing"]]
    n = [SIZES[s][0] for s in sizes]
    fig, ax = plt.subplots(1, 2, figsize=(10, 4), sharey=True)
    for a, kind in zip(ax, ("mission", "random")):
        for c, mk, alg in zip(C, "osD^", ("dijkstra", "bidirectional", "astar", "certified")):
            a.plot(n, [rt[s][f"{kind}/{alg}"]["nodes"] for s in sizes], color=c, marker=mk, lw=2, ms=7,
                   label={"astar": "ALT A*", "certified": "certified ε (ours)"}.get(alg, alg))
        a.set(xscale="log", yscale="log", xlabel="planets",
              title={"mission": "Mission queries (mostly regional)", "random": "Random pairs (worst case)"}[kind])
    ax[0].set_ylabel("nodes settled per query")
    ax[0].legend(frameon=False)
    save(fig, "routing")

    sc = load("sched")
    fig, ax = plt.subplots(1, 2, figsize=(10, 4))
    for a, s in zip(ax, ("small", "medium")):
        for c, v in zip(C, ("genetic", "lns", "hybrid")):
            h = sc[f"{s},{v},1"]["hist"]
            a.step([x for x, _ in h] + [sc[f"{s},{v},1"]["s"]], [y for _, y in h] + [h[-1][1]], where="post",
                   color=c, lw=2, label=v, ls={"genetic": "--", "lns": "-", "hybrid": "-."}[v])
        a.set(title=f"{s}: best schedule value over time (seed 1)", xlabel="seconds")
    ax[0].set_ylabel("expected mission value")
    ax[0].legend(frameon=False)
    save(fig, "convergence")

    rp = load("replan")
    fig, ax = plt.subplots(figsize=(6.5, 4))
    for c, mk, k, lab in ((C[0], "o", "inc_ms", "incremental"), (C[1], "s", "full_ms", "full rebuild")):
        ys = [avg(r[k] for r in rp[s]) for s in ("small", "medium", "large")]
        ax.plot(n[:3], ys, color=c, marker=mk, lw=2, ms=8, label=lab)
        for x, y in zip(n, ys):
            ax.annotate(f"{y:,.0f} ms", (x, y), textcoords="offset points",
                        xytext=(-8, 9 if k == "full_ms" else -17), ha="left" if x < 5000 else "right", color="#666666")
    ax.set(xscale="log", yscale="log", xlabel="planets", ylim=(2, 4000), ylabel="mean ms per event",
           title="Re-planning: adversarial events on routes in use")
    ax.legend(frameon=False)
    save(fig, "replan")

    sl = load("scale")
    fig, ax = plt.subplots(1, 2, figsize=(10, 4))
    for a, f, lab in ((ax[0], lambda r: r["statistics"]["planning_time_s"], "planning time (s)"),
                      (ax[1], lambda r: r["peak_mb"], "peak memory (MB)")):
        ys = [avg(f(r) for k, r in sl.items() if k.split(",")[0] == s) for s in sizes]
        a.plot(n, ys, color=C[0], marker="o", lw=2, ms=8)
        for x, y in zip(n, ys):
            a.annotate(f"{y:,.0f}", (x, y), textcoords="offset points", xytext=(-4, 8), color="#666666")
        a.set(xscale="log", yscale="log", xlabel="planets", title=lab)
    save(fig, "scale")


def tables():
    def row(*c):
        print("| " + " | ".join(str(x) for x in c) + " |")

    def head(title, *c):
        print(f"\n**{title}**\n")
        row(*c)
        row(*["---"] * len(c))
    sl = load("scale")
    head("scale", "dataset", "seeds", "score", "survival", "done / late / failed", "open", "planning s", "total s",
         "avg / max replan ms", "peak MB", "search reduction (routing)")
    for s in SIZES:
        R = [r for k, r in sl.items() if k.split(",")[0] == s]
        S = [r["statistics"] for r in R]

        def m(k):
            return avg(x[k] for x in S)
        row(s, len(R), f"{avg(r['score'] for r in R):.2f} [{min(r['score'] for r in R):.2f}, "
            f"{max(r['score'] for r in R):.2f}]", f"{m('population_survival_rate'):.4f}",
            f"{m('completed_missions'):.0f} / {m('late_missions'):.0f} / {m('failed_missions'):.0f}",
            f"{m('open_missions'):.0f}", f"{m('planning_time_s'):.1f}", f"{m('total_time_s'):.1f}",
            f"{m('avg_replan_ms'):.0f} / {max(x['max_replan_ms'] for x in S):.0f}", f"{avg(r['peak_mb'] for r in R):.0f}",
            f"{avg(x['search_space_reduction_pct']['routing_vs_half_graph_dijkstra'] for x in S):.1f}%")
    rt = load("routing")
    head("routing", "dataset", "queries", "algorithm", "nodes/query", "ms/query", "mean cost ratio", "worst ratio",
         "answered without search")
    for s, r in rt.items():
        for k, x in r.items():
            if k != "prep_s":
                q, a = k.split("/")
                row(s, q, a, f"{x['nodes']:.0f}", f"{x['ms']:.2f}", f"{x['cost_ratio']:.4f}",
                    f"{x['worst_ratio']:.4f}", f"{100 * x['no_search']:.0f}%")
    print("\nlandmark preprocessing s:", {s: round(r["prep_s"], 2) for s, r in rt.items()})
    head("knapsack", "n", "greedy value/LP, s", "DP value/LP, s, cells", "B&B value/LP, s, nodes",
         "core (ours) value/LP, s, states", "fixed by core")
    for r in load("knapsack").values():
        def c(k):
            x = r[k]
            return "skipped" if x is None else f"{x['value'] / r['lp']:.6f}, {x['s']:.3f}, {x['states']:,}"
        row(r["n"], c("greedy").rsplit(",", 1)[0], c("dp"), c("branch_and_bound"), c("core"),
            f"{100 * r['core']['fixed'] / r['n']:.1f}%")
    head("flow", "case (size,k)", "demands", "arcs / full", "greedy cost", "MCF cost", "MCF saving", "greedy s",
         "MCF s", "MCF states")
    for k, r in load("flow").items():
        g, f = r["greedy"], r["min_cost_flow"]
        row(k, r["demands"], f"{r['arcs']:,} / {r['demands'] * r['suppliers'] // 7:,}", f"{g['cost']:,.0f}",
            f"{f['cost']:,.0f}", f"{abs(round(100 * (1 - f['cost'] / max(1e-9, g['cost'])), 2)):.2f}%", f"{g['s']:.3f}",
            f"{f['s']:.3f}", f"{f['states']:,}")
    sc = load("sched")
    head("sched", "dataset", "scheduler", "value (mean of 3)", "vs naive", "assigned", "seconds", "candidates", "peak MB")
    for s in ("small", "medium"):
        base = avg(sc[f"{s},naive,{k}"]["value"] for k in (1, 2, 3))
        for v in ("naive", "greedy", "genetic", "lns", "hybrid"):
            R = [sc[f"{s},{v},{k}"] for k in (1, 2, 3)]
            val = avg(r["value"] for r in R)
            row(s, v, f"{val:,.1f}", f"{100 * (val / base - 1):+.2f}%", f"{avg(r['assigned'] for r in R):.0f}",
                f"{avg(r['s'] for r in R):.2f}", f"{avg(r['candidates'] for r in R):,.0f}",
                f"{avg(r['peak_mb'] for r in R):.0f}")
    head("replan", "dataset", "events", "incremental ms (mean / max)", "rebuild ms (mean)", "speed-up",
         "incremental value / rebuild value", "route queries inc / full", "ships touched")
    for s, R in load("replan").items():
        i, f = avg(r["inc_ms"] for r in R), avg(r["full_ms"] for r in R)
        row(s, len(R), f"{i:.1f} / {max(r['inc_ms'] for r in R):.0f}", f"{f:.0f}", f"{f / i:.1f}x",
            f"{avg(r['inc_value'] / r['full_value'] for r in R if r['full_value'] > 0):.3f}",
            f"{avg(r['inc_queries'] for r in R):.0f} / {avg(r['full_queries'] for r in R):.0f}",
            f"{100 * avg(r['touched'] / r['ships'] for r in R):.1f}%")
    head("replan by type (large)", "event", "incremental ms", "rebuild ms", "ships touched of")
    R = load("replan")["large"]
    for t in EVENT_TYPES:
        Q = [r for r in R if r["type"] == t]
        row(t, f"{avg(r['inc_ms'] for r in Q):.1f}", f"{avg(r['full_ms'] for r in Q):.0f}",
            f"{avg(r['touched'] for r in Q):.1f} / {Q[0]['ships']}")
    pr = load("proactive")
    head("proactive", "dataset", "mode", "score", "survival", "shortages", "missing units")
    for s in ("small", "medium"):
        for on in (1, 0):
            R = [pr[f"{s},{on},{k}"] for k in (1, 2, 3)]
            row(s, "proactive" if on else "no prediction", f"{avg(r['score'] for r in R):.2f}",
                f"{avg(r['population_survival_rate'] for r in R):.4f}", f"{avg(r['resource_shortages'] for r in R):.1f}",
                f"{avg(r['missing'] for r in R):,.0f}")
    head("pareto", "variant", "labels/query", "front size", "ms/query")
    for k, r in load("pareto").items():
        row(k, f"{r['labels']:,.0f}", f"{r['front']:.1f}" if r["front"] else "-", f"{r['ms']:.1f}")


def main():
    if sys.argv[1:2] == ["--case"]:
        print(json.dumps(globals()[sys.argv[2]](*json.loads(sys.argv[3]))))
        return
    names = sys.argv[1:] or [*CASES, "charts", "tables"]
    for name in names:
        if name in ("charts", "tables"):
            globals()[name]()
            continue
        out = {}
        for case in CASES[name]:
            p = subprocess.run([sys.executable, __file__, "--case", name, json.dumps(case)], capture_output=True,
                               text=True)
            if p.returncode:
                sys.exit(f"{name} {case} failed:\n{p.stderr}")
            out[",".join(map(str, case))] = json.loads(p.stdout)
            print(name, *case, "ok", file=sys.stderr, flush=True)
            with open(f"results/{name}.json", "w") as f:
                json.dump(out, f, indent=1)


if __name__ == "__main__":
    main()
