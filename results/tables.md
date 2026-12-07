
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
