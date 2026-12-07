# Chronos Nexus: Autonomous Interstellar Civilization Optimization

An anytime optimizer for a dynamic galaxy of up to 100,000 planets and 1,000,000 routes. It plans routes, resource transfers, fleet schedules and construction, predicts shortages, and repairs only the invalid part of the plan after each event. All algorithms are hand written in pure Python (standard library only). `matplotlib` is used only to draw the charts.

## 1. Build and run

Requires Linux or macOS and Python 3.10 or newer. Nothing needs compiling.

```bash
python3 -m chronos run --size small                                   # generated galaxy
python3 -m chronos run --size extreme --time 600 --memory 4096
python3 -m chronos generate --size medium --seed 7 --out galaxy.json  # write a dataset
python3 -m chronos run --dataset galaxy.json --out plan.json          # unseen galaxy -> full plan
python3 -m unittest discover -s tests -v                              # tests
python3 experiments.py                                                # all experiments (about 30 min)
python3 experiments.py charts tables                                  # redraw from saved results
```

`run` prints score, statistics, chosen algorithms and counters. `--out` also writes the plan: assignments, allocation, schedule, routes, delayed missions, construction, predicted shortages, re-planning decisions and executed missions.

| File | Responsibility |
|---|---|
| `chronos/model.py` | dynamic graph, entities, JSON input, input validation |
| `chronos/generator.py` | reproducible galaxies and events |
| `chronos/routing.py` | all shortest-path algorithms, landmark maintenance, leg cache |
| `chronos/ledger.py` | closed-form stocks, shortage prediction |
| `chronos/allocation.py` | sparse arcs, min-cost flow, greedy |
| `chronos/infrastructure.py` | knapsack: greedy, DP, B&B, core |
| `chronos/scheduling.py` | fleet model, frontier dispatch, GA, adaptive LNS, repair |
| `chronos/planner.py` | meta-optimizer, events, scoring, statistics, independent verifier |
| `experiments.py`, `tests/` | experiments and tests |

**Dataset JSON** (columns are parallel arrays): `nodes{x,y,kind,refuel}`, `routes{u,v,dist,time,tlo,thi,fuel,risk,cap,rel,wormhole,up}`, `planets{pop,tech,defense,strategic,prod,cons,stock,cap}` (the last four are flat, index `planet*7+resource`), `ships[]`, `missions[]`, `events[]`, `budget`, `horizon`. Run `generate --size small` for a complete example. Resources 0 to 6 are food, water, energy, fuel, medicine, minerals, materials. Time is in days.

## 2. Formal problem definition

**Graph.** G_t = (V_t, E_t), undirected. Each e has distance d_e, fuel f_e, triangular travel time (lo, mode, hi), risk r_e, reliability q_e, capacity c_e, availability a_e(t).

**Route cost.** For profile k with weights w:

    C_k(e) = w1 d_e + w2 f_e + w3 E[T_e] + w4 h_e,   h_e = -ln(q_e (1 - r_e))

Survival of a path is a product of probabilities, so its negative log is additive and a shortest path handles it exactly. Profiles: emergency (time and safety), cargo (fuel and distance), balanced.

**Decisions.** Each ship s gets an ordered sequence of missions; flows x_ij^r move resource r from i to j; y_pf in {0,1} builds facility f on planet p.

**Scheduling objective.** Mission m with value v_m = 20 · priority · (0.5 + importance):

    gain(m) = v_m · P_survive · (0.2 + 0.8 · P(T <= deadline)) - 0.01 fuel - 0.2 op_cost · time - 2 risk

P(T <= deadline) uses a normal approximation of the summed leg times, so variable travel times steer the choice. Late delivery keeps 20% of the value.

**Constraints.** Cargo <= ship capacity; capability mask; departure >= availability; fuel never below 0 with refuelling only at refuel nodes; Σ fuel reserved by all ships at node v <= min projected stock of v - 10% storage; c_e >= cargo on loaded legs; only available routes; each mission at most once; construction cost <= budget; transfers leave 10% safety stock.

**Allocation.** min Σ cost_ij x_ij + Σ penalty_j unmet_j, subject to supply and demand, where penalty = importance · (100 + 300 / (1 + days left)).

**Infrastructure.** max Σ value_pf y_pf subject to Σ cost_f y_pf <= B. The value combines strategic value, population impact, and the predicted deficit the facility removes, scaled by the time left after construction.

**Civilization score** (at most 100):

| + component | weight | definition |
|---|---|---|
| population survival | 30 | population-weighted 1 - 0.8 · worst critical shortage fraction |
| mission success | 25 | value delivered / value requested (late = 0.2) |
| resource security | 20 | 1 - unmet / total consumption |
| economic growth, scientific progress | 10 each | built value of the category / (LP bound / 3), capped at 1 |
| territorial expansion | 5 | half colonies without critical shortage, half expansion buildings |

| - penalty | weight | definition |
|---|---|---|
| mission failures | 5 | failed / all |
| transport cost, risk | 4 each | per executed mission, normalised |
| resource waste | 2 | overflow + lost cargo, per unit moved |
| energy, compute | 1 each | building energy / production; time used / budget |

Weights put irreversible loss (lives) above recoverable loss (unfinished deliveries) above growth. Penalties total 17, so refusing to act is never better than acting well.

### Assumptions

1. Routes are undirected, and capacity is per convoy rather than shared over time.
2. Refuelling is instant and draws on the planet's own fuel stock. Ships may take only fuel the planet will not need before the horizon (lowest projected stock minus 10% safety). Future production and deliveries are not promised in advance.
3. Goods of a planned transfer are escrowed at planning time and returned if it is cancelled.
4. A full store throttles production. Waste means delivered goods that do not fit, plus lost cargo.
5. Plans use expected times. Success and lateness are sampled when a mission ends. A failed mission loses its cargo but not its ship; ships are lost through events.
6. A ship finishes the edge it is on before changing course.

## 3. Decomposition and NP-hardness

| Subproblem | Hardness | Algorithms here | Guarantee |
|---|---|---|---|
| single-objective route | P | Dijkstra, bidirectional, ALT A*, certified ε (ours) | optimal / (1+ε) |
| multi-objective route | exponential front, NP-hard decision | Pareto label setting, dominance, corridor, beam | exact without beam and corridor |
| fuel-limited route | NP-hard (constrained shortest path) | label setting (cost, fuel), beam | heuristic |
| allocation on sparse arcs | P | localised successive shortest paths; greedy | optimal on the sparse graph |
| infrastructure | NP-hard (0/1 knapsack) | greedy, DP, B&B, core (ours) | 1/2, exact, exact, exact or known gap |
| fleet schedule | strongly NP-hard (pickup and delivery with deadlines) | frontier greedy (ours), GA, adaptive LNS, hybrid | heuristic, anytime |
| landmarks on a dynamic graph | P | incremental decrease repair | exact invariant |

Exact scheduling would search up to m!·s^m sequences. At m = 50 that is already impractical, which justifies metaheuristics.

## 4. Data structures

| Structure | Why | Update cost |
|---|---|---|
| CSR arrays + overflow adjacency | 1M routes in compact arrays, no object per edge | attribute change O(1), new edge O(1) |
| per-profile weights, closed = ∞ | no availability branch in inner loops | O(1) per route event |
| landmark rows and parents | lower and upper bounds without search | increase O(1); decrease O(changed region) |
| leg cache with epoch stamps | memoization with lazy invalidation | O(1) to invalidate, O(path) on next use |
| `Leg.need / gap / tail` | O(1) fuel reject for any ship | fixed at creation |
| depot reservations (node -> fuel, ship -> node -> fuel) | ships never plan on the same fuel twice; over-booked depots found at once | O(depots on the changed plans) |
| inverted index route -> ships | finds affected ships directly | O(1) insert, lazily cleaned |
| completion heap with versions | stale entries ignored | O(log ships) |
| lazy ledger | stock advances only when touched | O(log changes) |

## 5. Algorithms

### 5.1 Certified ε-routing (ours)

```
CERTIFIED(s, t, ε):
  UB, path <- best real path made by splicing two landmark-tree paths at their meeting node
  LB       <- max over landmarks |D[s] - D[t]|
  if UB <= (1+ε) LB: return path                        # no search at all
  best <- UB / (1+ε)
  run bidirectional Dijkstra; discard a label v when g + |D[v] - D[goal]| >= best
  return the path found, or the spliced path if nothing beat `best`
```

*Correctness.* If every current edge satisfies |D[u] - D[v]| <= w(u,v), then |D[v] - D[t]| is a consistent lower bound. Suppose OPT < UB/(1+ε). Every vertex on an optimal path has g + h <= OPT < best, so it is never discarded, and bidirectional Dijkstra returns OPT. Otherwise UB <= (1+ε) OPT and returning the spliced path meets the bound. Deleting an edge or raising its weight cannot break the invariant. Lowering a weight or adding an edge triggers a partial Dijkstra that lowers D until the invariant holds again.

The tests compare all four algorithms after random closings, openings, weight decreases and a new shortcut colony.

### 5.2 Multi-criteria and fuel-limited routes

Labels are (time, fuel, hazard) or (cost, fuel left). A label is dropped when another at the same node is no worse in every criterion. Dominance is safe because extension adds the same amount to both labels, so dominance is preserved. The corridor (f <= 1.6 × best cost) and the beam (6 labels per node) are heuristic cuts. They fail when the good trade-off is a long detour. For the 30 most valuable emergency missions of a hybrid run, the planner chooses the Pareto path that maximises the real non-additive objective.

### 5.3 Prediction and proactive supply

Stock is piecewise linear, so the shortage time is closed form: 10,000 / (700 - 300) = 25 days, as in the specification (checked by a test). Scheduled buildings and inbound deliveries are included. Each predicted shortage becomes a demand with that deadline, then a supply mission.

### 5.4 Allocation: localised min-cost flow

```
for each demand (most harmful first):
  while it needs units:
    Dijkstra on reduced costs over residual arcs, stop at first free supplier or "leave unmet"
    augment; update potentials of settled vertices only
```

*Arc generation.* One early-terminating Dijkstra per demand finds its k = 6 nearest suppliers with true route costs, replacing |S|·|D| shortest-path queries.

*Correctness.* Stopping at the sink and adding d(v) - d(sink) to settled vertices keeps every residual reduced cost non-negative, so the flow is optimal for the units shipped so far. Optimality is for the sparse graph; a supplier outside the k nearest is never used. Tests compare with exhaustive enumeration.

### 5.5 Infrastructure: core with variable fixing (ours)

```
LB <- max(density greedy, best single item);  UB <- LP bound;  λ <- density of break item
for each item j:  if UB - |v_j - λ c_j| < LB: fix j to its LP value
B&B on the rest (200k nodes); if unfinished, DP when the table fits; otherwise the incumbent
```

*Correctness.* With dual price λ, changing item j away from its LP value costs at least |v_j - λ c_j| in the bound. If the result is below a known solution, no better solution contains that change. Greedy's 1/2 guarantee comes from the single-item comparison. The result is exact unless the node cap is hit and the DP does not fit; then the gap is at most LP bound minus value.

### 5.6 Fleet scheduling

**Frontier dispatch (ours).** One Dijkstra from the pickup point settles nodes until k capable ships, indexed by the node where their plan ends, have been met. One search replaces |ships| route queries. Missions are ordered by value / sqrt(deadline).

**Genetic.** Permutation chromosome, frontier greedy as decoder, order crossover, insertion mutation, tournament, two elites.

**Adaptive LNS.** Four operators: insert (may eject one mission), relocate, ruin and recreate, tail exchange. They are selected in proportion to gain per second. Worse moves are accepted with simulated-annealing probability, with temperature scaled to one mission so it does not depend on problem size. Only 8 slots per insertion are evaluated exactly, ranked by geometric detour (granular neighbourhood). The search stops on stagnation and restores the best state.

**Hybrid.** Greedy -> GA -> LNS -> Pareto refinement -> constraint repair -> dynamic re-planning.

**Depot fuel.** A plan reserves fuel at each depot it passes, filling up as far as unreserved stock allows. Reservations become withdrawals when the ship loads. Exports from the allocator respect reservations. If a depot is over-booked after an event, only the ships booked there are re-planned. If a cheap route's depots are dry, a fuel-constrained search uses the real remaining stocks. Moves that over-book a depot are rejected. Re-evaluation keeps planned legs whose routes did not change: without this, 13 of 6,523 valid plans failed re-evaluation in a scarce-fuel stress run; with it, 0 of 6,738 did.

*Guarantee.* None on quality, but the plan is feasible after every move, and the result is never worse than greedy. Geometric ranking can miss wormhole shortcuts, and frontier dispatch can miss a distant ship that is free much earlier.

### 5.7 Meta-optimization layer

| Decision | Rule |
|---|---|
| router | race candidates on 24 sample queries; minimise preprocessing + predicted queries × measured time; skip landmarks when they would cost over 30% of the budget |
| allocation | min-cost flow; greedy on the remainder if its time share ends |
| scheduling | hybrid for at most 400 missions, otherwise greedy + LNS |
| candidates k | halved until predicted construction fits the budget |
| knapsack | DP for tiny tables, core otherwise |
| LNS operators | online bandit |
| fuel-constrained search | off above 20,000 planets; another ship is tried instead |
| cache size | from remaining memory budget |

The time budget is checked inside every long loop. The memory budget limits the cache, the only structure that grows with search. It is not an operating-system limit.

## 6. Dynamic re-planning

| Event | Invalid decisions | Kept |
|---|---|---|
| route closed or more dangerous, wormhole collapse, pirates | ships whose remaining plan uses that route (index lookup); cached legs containing it | everything else |
| route reopened | none; landmarks repaired; up to 10 open missions retried | all plans |
| ship destroyed | that ship's missions; cargo on board is lost | other ships |
| ship failure | that ship's timings | other ships |
| emergency, new mission | none; one insertion, may bump a less valuable mission | all other ships |
| production drop, population growth, resource unavailable | forecast of that planet; ships booked at its depot if fuel became short | other forecasts and ships |
| new colony | none; node added, landmarks extended, local construction and supply | everything |

```
REPLAN(event):
  update graph / ledger / ship;  A <- affected ships by index
  for s in A: freeze executed part at `now`; re-evaluate; eject missions until feasible
  reinsert ejected and new missions by best insertion near their origin
  short LNS centred on the ships touched (at most 40 iterations)
```

With a affected ships, L missions per ship, r missions to reinsert and R the cost of a route query, repair costs O(a·L·(L + R) + r·8·(L + R)). A rebuild costs O(M·(F + k·R)), with frontier size F over all M missions. The tests run an independent edge-by-edge verifier after every event.

## 7. Complexity

n nodes, m edges, k landmarks, q nodes settled by a query, M missions, S ships.

| Algorithm | Best | Average (what to expect) | Worst | Space |
|---|---|---|---|---|
| Dijkstra | O(1) | O(q log q) with q about n/2 | O((n+m) log n) | O(n) |
| Bidirectional | O(1) | two balls of half radius | O((n+m) log n) | O(n) |
| ALT A* | O(path) | depends on landmark geometry | O((n+m)(k + log n)) | O(nk) shared |
| Certified ε | O(k·path), no search | below bidirectional nodes | O((n+m) log n) + O(k·path) | O(nk) shared |
| Landmark build | - | - | O(k(n+m) log n) per profile | O(nk) per profile |
| Landmark decrease | O(k) | O(changed region) | O(k(n+m) log n) | O(1) extra |
| Pareto labels | O(path) | problem dependent | exponential; capped at 20,000 | O(labels) |
| Arc generation (D demands) | O(D) | O(D·q log q), local q | capped at 2,000 settled each | O(D·k) |
| Min-cost flow (A augmentations) | O(D) | local search per augmentation | O(A·(E log V)) | O(E) |
| Knapsack DP | O(nW) | O(nW) | O(nW) | O(nW) |
| Knapsack B&B | O(n log n) | problem dependent | O(2^n log n); capped | O(n) |
| Core | O(n log n) | small free set | O(n log n) + 200k nodes + 3M cells | O(n) + table |
| Frontier greedy | O(M log M) | O(M(F + kR)) | F <= 1,500 | O(M + S) |
| GA (P individuals, G generations) | - | P·G decodes | O(P·G·M(F+kR)) | O(P(M+S)) |
| LNS iteration | O(1) | at most 8 exact slots per insertion | O(8(L+R)) per insertion | O(M) |
| Shortage prediction | O(1) | O(1) | O(c log c), c scheduled changes | O(c) |

Theory versus observation: bidirectional and Dijkstra share a worst-case bound, yet section 8 shows more than one order of magnitude between them. ALT A* settles fewer nodes than Dijkstra but pays k array reads per edge, so it loses to bidirectional search in time on large graphs.

## 8. Experiments

**Method.** One process per case, so peak memory is honest. AMD64 Linux, CPython 3.14, single thread. Generated galaxies have spatially local routes, 1% random wormholes and regional missions. Schedulers are compared with equal time and identical missions. Adversarial events target routes the plan uses. Raw data is in `results/`. Every number below was produced by `experiments.py`.

**scale**

| dataset | seeds | score | survival | done / late / failed | open | planning s | total s | avg / max replan ms | peak MB | search reduction (routing) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| small | 5 | 90.12 [87.10, 93.15] | 0.9999 | 56 / 0 / 8 | 0 | 6.5 | 6.5 | 3 / 21 | 22 | 81.8% |
| medium | 5 | 91.17 [90.44, 92.89] | 0.9996 | 574 / 3 / 65 | 0 | 24.0 | 24.7 | 14 / 258 | 51 | 89.7% |
| large | 2 | 90.20 [90.16, 90.24] | 0.9994 | 5320 / 85 / 874 | 0 | 96.0 | 100.2 | 32 / 449 | 179 | 98.5% |
| extreme | 1 | 90.60 [90.60, 90.60] | 0.9996 | 52113 / 1285 / 9383 | 0 | 480.9 | 500.6 | 63 / 1176 | 1056 | 99.9% |

**routing**

| dataset | queries | algorithm | nodes/query | ms/query | mean cost ratio | worst ratio | answered without search |
| --- | --- | --- | --- | --- | --- | --- | --- |
| small | mission | dijkstra | 62 | 0.17 | 1.0000 | 1.0000 | 0% |
| small | mission | bidirectional | 32 | 0.13 | 1.0000 | 1.0000 | 0% |
| small | mission | astar | 13 | 0.06 | 1.0000 | 1.0000 | 0% |
| small | mission | certified | 18 | 0.08 | 1.0012 | 1.0445 | 16% |
| small | random | dijkstra | 50 | 0.14 | 1.0000 | 1.0000 | 0% |
| small | random | bidirectional | 25 | 0.08 | 1.0000 | 1.0000 | 0% |
| small | random | astar | 9 | 0.05 | 1.0000 | 1.0000 | 0% |
| small | random | certified | 11 | 0.05 | 1.0011 | 1.0268 | 27% |
| medium | mission | dijkstra | 446 | 2.19 | 1.0000 | 1.0000 | 0% |
| medium | mission | bidirectional | 95 | 0.59 | 1.0000 | 1.0000 | 0% |
| medium | mission | astar | 86 | 0.59 | 1.0000 | 1.0000 | 0% |
| medium | mission | certified | 78 | 0.50 | 1.0008 | 1.0486 | 10% |
| medium | random | dijkstra | 539 | 2.64 | 1.0000 | 1.0000 | 0% |
| medium | random | bidirectional | 103 | 0.59 | 1.0000 | 1.0000 | 0% |
| medium | random | astar | 87 | 0.65 | 1.0000 | 1.0000 | 0% |
| medium | random | certified | 85 | 0.55 | 1.0024 | 1.0493 | 7% |
| large | mission | dijkstra | 1728 | 10.57 | 1.0000 | 1.0000 | 0% |
| large | mission | bidirectional | 149 | 0.97 | 1.0000 | 1.0000 | 0% |
| large | mission | astar | 302 | 2.51 | 1.0000 | 1.0000 | 0% |
| large | mission | certified | 137 | 0.98 | 1.0018 | 1.0495 | 7% |
| large | random | dijkstra | 4939 | 28.96 | 1.0000 | 1.0000 | 0% |
| large | random | bidirectional | 333 | 2.08 | 1.0000 | 1.0000 | 0% |
| large | random | astar | 989 | 7.99 | 1.0000 | 1.0000 | 0% |
| large | random | certified | 319 | 2.31 | 1.0000 | 1.0000 | 0% |
| extreme | mission | dijkstra | 4348 | 75.26 | 1.0000 | 1.0000 | 0% |
| extreme | mission | bidirectional | 202 | 2.46 | 1.0000 | 1.0000 | 0% |
| extreme | mission | astar | 326 | 5.72 | 1.0000 | 1.0000 | 0% |
| extreme | mission | certified | 184 | 2.79 | 1.0000 | 1.0000 | 8% |
| extreme | random | dijkstra | 43085 | 713.74 | 1.0000 | 1.0000 | 0% |
| extreme | random | bidirectional | 1001 | 9.86 | 1.0000 | 1.0000 | 0% |
| extreme | random | astar | 7174 | 121.76 | 1.0000 | 1.0000 | 0% |
| extreme | random | certified | 995 | 11.54 | 1.0000 | 1.0000 | 0% |

landmark preprocessing s: {'small': 0.0, 'medium': 0.04, 'large': 0.47, 'extreme': 11.39}

**knapsack**

| n | greedy value/LP, s | DP value/LP, s, cells | B&B value/LP, s, nodes | core (ours) value/LP, s, states | fixed by core |
| --- | --- | --- | --- | --- | --- |
| 20 | 0.933526, 0.000 | 0.933526, 0.000, 6,020 | 0.933526, 0.000, 23 | 0.933526, 0.000, 4 | 85.0% |
| 50 | 0.914930, 0.000 | 0.937423, 0.002, 37,550 | 0.937423, 0.000, 360 | 0.937423, 0.000, 182 | 60.0% |
| 200 | 0.999893, 0.000 | 0.999893, 0.041, 600,200 | 0.999893, 0.000, 40 | 0.999893, 0.000, 4 | 99.0% |
| 1000 | 0.998251, 0.000 | 0.999906, 1.068, 15,001,000 | 0.999906, 0.010, 22,477 | 0.999906, 0.006, 11,681 | 78.5% |
| 5000 | 0.999594, 0.002 | skipped | 0.999994, 0.007, 10,867 | 0.999994, 0.007, 3,777 | 70.9% |
| 20000 | 0.999900, 0.007 | skipped | 0.999920, 10.002, 20,105,216 | 0.999920, 0.120, 200,000 | 70.1% |
| 80000 | 0.999970, 0.064 | skipped | 1.000000, 0.183, 180,694 | 1.000000, 0.259, 130,183 | 59.6% |

**flow**

| case (size,k) | demands | arcs / full | greedy cost | MCF cost | MCF saving | greedy s | MCF s | MCF states |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| small,2 | 10 | 20 / 98 | 34,664 | 34,664 | 0.00% | 0.000 | 0.000 | 48 |
| small,6 | 10 | 60 / 98 | 34,664 | 34,664 | 0.00% | 0.000 | 0.000 | 48 |
| small,16 | 10 | 98 / 98 | 34,664 | 34,664 | 0.00% | 0.000 | 0.000 | 48 |
| medium,2 | 130 | 260 / 12,387 | 1,235,570 | 1,231,745 | 0.31% | 0.000 | 0.001 | 572 |
| medium,6 | 130 | 780 / 12,387 | 571,803 | 568,567 | 0.57% | 0.000 | 0.001 | 607 |
| medium,16 | 130 | 2,080 / 12,387 | 571,803 | 568,567 | 0.57% | 0.002 | 0.002 | 607 |
| large,2 | 1556 | 3,112 / 1,467,085 | 15,852,947 | 14,942,900 | 5.74% | 0.003 | 0.012 | 7,503 |
| large,6 | 1556 | 9,336 / 1,467,085 | 7,001,366 | 6,906,183 | 1.36% | 0.007 | 0.018 | 7,923 |
| large,16 | 1556 | 24,896 / 1,467,085 | 7,001,366 | 6,906,183 | 1.36% | 0.014 | 0.035 | 7,923 |

**sched**

| dataset | scheduler | value (mean of 3) | vs naive | assigned | seconds | candidates | peak MB |
| --- | --- | --- | --- | --- | --- | --- | --- |
| small | naive | 1,840.4 | +0.00% | 39 | 0.01 | 48 | 18 |
| small | greedy | 2,145.0 | +16.55% | 44 | 0.03 | 304 | 18 |
| small | genetic | 2,219.6 | +20.60% | 45 | 6.01 | 150,156 | 21 |
| small | lns | 2,271.1 | +23.40% | 46 | 6.00 | 867,660 | 20 |
| small | hybrid | 2,268.8 | +23.27% | 46 | 6.00 | 597,298 | 21 |
| medium | naive | 20,448.9 | +0.00% | 419 | 0.37 | 531 | 22 |
| medium | greedy | 24,126.3 | +17.98% | 471 | 1.47 | 4,211 | 25 |
| medium | genetic | 24,140.4 | +18.05% | 471 | 20.36 | 155,320 | 62 |
| medium | lns | 24,845.1 | +21.50% | 495 | 20.00 | 680,578 | 46 |
| medium | hybrid | 24,764.3 | +21.10% | 495 | 20.01 | 388,878 | 52 |

**replan**

| dataset | events | incremental ms (mean / max) | rebuild ms (mean) | speed-up | incremental value / rebuild value | route queries inc / full | ships touched |
| --- | --- | --- | --- | --- | --- | --- | --- |
| small | 36 | 6.8 / 63 | 10 | 1.4x | 1.018 | 6 / 4 | 25.2% |
| medium | 36 | 7.6 / 74 | 138 | 18.1x | 1.006 | 9 / 129 | 2.6% |
| large | 36 | 42.2 / 421 | 2504 | 59.3x | 0.987 | 24 / 1481 | 0.7% |

**replan by type (large)**

| event | incremental ms | rebuild ms | ships touched of |
| --- | --- | --- | --- |
| wormhole_collapse | 0.1 | 814 | 0.0 / 1250 |
| route_blocked | 0.1 | 1564 | 0.0 / 1250 |
| pirate_blockade | 0.1 | 1095 | 0.0 / 1250 |
| ship_destroyed | 245.5 | 3758 | 47.3 / 1250 |
| emergency_request | 8.7 | 3364 | 6.0 / 1250 |
| production_drop | 0.2 | 2640 | 0.0 / 1250 |
| new_colony | 68.7 | 3573 | 5.7 / 1250 |
| population_growth | 0.1 | 1289 | 0.0 / 1250 |
| resource_unavailable | 83.1 | 5180 | 20.0 / 1250 |
| new_mission | 36.8 | 2763 | 9.0 / 1250 |
| route_danger | 50.7 | 1646 | 13.3 / 1250 |
| ship_failure | 12.4 | 2362 | 3.3 / 1250 |

**proactive**

| dataset | mode | score | survival | shortages | missing units |
| --- | --- | --- | --- | --- | --- |
| small | proactive | 91.64 | 1.0000 | 1.0 | 16 |
| small | no prediction | 88.85 | 0.9962 | 15.3 | 1,468 |
| medium | proactive | 91.91 | 0.9990 | 27.7 | 1,274 |
| medium | no prediction | 90.27 | 0.9838 | 155.7 | 18,610 |

**pareto**

| variant | labels/query | front size | ms/query |
| --- | --- | --- | --- |
| exhaustive | 200,000 | - | 168.8 |
| dominance | 212 | 3.1 | 2.0 |
| dominance+corridor | 21 | 2.9 | 0.2 |
| all | 20 | 2.6 | 0.2 |

![routing](results/routing.png)
![convergence](results/convergence.png)
![replan](results/replan.png)
![scale](results/scale.png)

### What the results show

- **All four sizes finish inside their budgets** (10, 30, 120 and 600 s). Mean scores are 90 to 91 at every size. Extreme used about 501 s and 1,056 MB on one seed. Small-galaxy scores spread by about 6 points between seeds, so smaller differences are not meaningful there. Unserved missions past their deadline are counted as failed, which is why "open" is 0. In every run, no ship loaded fuel a planet did not have (`refuel_shortfall` = 0). Extreme ships drew 5.4 M units from planet stocks.
- **Routing.** Against Dijkstra on extreme random pairs, bidirectional and certified search settle about 43 times fewer nodes. Our certified method settles the fewest nodes on large and extreme, but only 8 to 9% fewer than bidirectional on mission queries and 1 to 4% fewer on random pairs. Its bound checks make it slightly slower there. It is fastest on medium; ALT A* is fastest on small. No router wins everywhere, so the meta-layer measures them. Worst observed ratio is 1.0495, inside the 1.05 guarantee.
- **Knapsack.** Core matches B&B everywhere and fixes 60 to 99% of items. At n = 20,000 it returned the same value in 0.12 s that B&B held after 10 s (both unproven, within 0.008% of the LP bound). At n = 80,000 plain B&B was faster.
- **Allocation.** Min-cost flow beats greedy by 0.6 to 1.4% at k = 6, and 5.7% under scarcity at k = 2. On small they tie. Raising k from 6 to 16 changed nothing, while k = 2 more than doubles cost, so k = 6 is justified.
- **Scheduling.** Greedy alone is about 18% above first-come-first-served; LNS and hybrid reach 21 to 23%. **Hybrid does not beat LNS**: it is 0.1% worse on small and 0.3% worse on medium, because the GA consumes 35% of the time. It evaluates fewer candidates with similar memory. LNS converges much faster. This is why hybrid is limited to small instances.
- **Re-planning.** 1.4x faster than a rebuild on small, 18x on medium and 59x on large, touching 0.7% of ships on large. Value relative to the rebuild is 1.018, 1.006 and 0.987: on large, speed costs about 1.3% of schedule value. The rebuild uses greedy with a warm cache, which favours its speed. There are only three events per type; types touching 0 ships hit routes whose users had already passed, or planets with no booked fuel. The rebuild baseline does not count fuel reserved for missions under way, which slightly favours it.
- **Prediction.** Cuts shortages by 82% on medium (156 to 28) and 93% on small, and missing units by 93% or more.
- **Dominance.** Reduces labels from over 200,000 (the enumeration was capped, so it is a lower bound) to 212; the corridor reduces them to 21 and loses 0.2 of 3.1 front paths on average.
- Several experiments ran concurrently on a 16-thread machine, so times carry some noise.

## 9. Search-space reduction summary

| Technique | Where |
|---|---|
| lower and upper bounds | certified routing, knapsack B&B, variable fixing |
| dominance, beam, corridor | Pareto and fuel labels |
| memoization, duplicate elimination | leg cache, closed sets |
| state compression | optimistic fuel profile of a path in three numbers (O(1) reject before the exact depot walk); closed-form stocks |
| sparse neighbourhoods | k nearest suppliers and ships; 8 insertion slots |
| lateness cut | a mission hopeless after a leg is not evaluated further |
| locality | event index, focused LNS |

Reported routing reduction compares settled nodes with Dijkstra settling half the graph per query, its expectation for random pairs. Regional queries are easier than that, so treat it as an upper estimate. The tables above give measured Dijkstra counts.

## 10. Limitations

- Traffic on a route is not coupled between ships. Ships always fill up as far as they may, so early ships can take depot fuel that a later ship would use better. Empty depots are not restocked specifically for ships.
- Only predicted demands up to 8 per ship are allocated; the fleet could not serve more.
- Success is sampled at mission end, so a failure mid-route is not re-planned in flight.
- LNS gains shrink at 10,000 planets and more because a fixed budget allows fewer moves per mission.
- The memory budget bounds the cache but is not enforced by the operating system.
- The generator is our own. A hidden galaxy with different geometry changes router rankings, which is why the router is raced rather than fixed.
- Scores carry sampling noise: mission outcomes are random, and time budgets make runs vary slightly between machines.

## 11. Conclusions

Decomposition, sparse neighbourhoods and event locality matter more than any single algorithm. They make a 100,000-planet instance solvable in pure Python in minutes and keep event reactions in tens of milliseconds. The measurements also bound our claims: certified routing is a modest gain over bidirectional search, and the GA stage does not pay for itself against LNS at equal time. Both findings are encoded in the meta-layer.
