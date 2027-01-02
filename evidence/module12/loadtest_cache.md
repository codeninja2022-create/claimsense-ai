# Load test on the deployed stack (2027-01-02 03:30 UTC)

Targets: run median < 20 s and p95 < 40 s (live); reads p95 < 500 ms; errors < 1%; cap of 4 holds.


## B. Reads (mock)
`N_users`: 2-5 s think time. `max_N_users`: none, to find the maximum.

| level | reads | errors | p50 s | p95 s | per s | pass |
|---|---|---|---|---|---|---|
| mixed_3_users | 139 | 0 | 0.23916409979574382 | 0.3735713998321444 | 0.8 | True |
| 1_users | 44 | 0 | 0.23599900002591312 | 0.3240120999980718 | 0.2 | True |
| 2_users | 92 | 0 | 0.24005159991793334 | 0.30118230008520186 | 0.5 | True |
| 5_users | 235 | 0 | 0.24169230018742383 | 0.39364799996837974 | 1.3 | True |
| 10_users | 472 | 0 | 0.29525880003347993 | 0.5985310000833124 | 2.6 | False |
| max_5_users | 661 | 0 | 0.8985961000435054 | 1.1272760999854654 | 5.5 | n/a |
| max_10_users | 678 | 0 | 1.7866338000167161 | 2.191700599854812 | 5.6 | n/a |

Milliseconds per step, p50 / p95:

| level | step | p50 | p95 |
|---|---|---|---|
| mixed_3_users | verify | 1 | 1 |
| mixed_3_users | obo | 0 | 0 |
| mixed_3_users | whoami | 56 | 113 |
| mixed_3_users | tool | 67 | 125 |
| mixed_3_users | audit | 47 | 61 |
| mixed_3_users | total | 176 | 291 |
| mixed_3_users | outside_api | 49 | 105 |
| 1_users | verify | 1 | 1 |
| 1_users | obo | 0 | 0 |
| 1_users | whoami | 57 | 80 |
| 1_users | tool | 70 | 103 |
| 1_users | audit | 47 | 59 |
| 1_users | total | 182 | 255 |
| 1_users | outside_api | 45 | 95 |
| 2_users | verify | 1 | 1 |
| 2_users | obo | 0 | 0 |
| 2_users | whoami | 58 | 66 |
| 2_users | tool | 70 | 100 |
| 2_users | audit | 47 | 54 |
| 2_users | total | 180 | 223 |
| 2_users | outside_api | 47 | 114 |
| 5_users | verify | 1 | 1 |
| 5_users | obo | 0 | 0 |
| 5_users | whoami | 57 | 134 |
| 5_users | tool | 71 | 156 |
| 5_users | audit | 47 | 84 |
| 5_users | total | 182 | 322 |
| 5_users | outside_api | 46 | 105 |
| 10_users | verify | 1 | 1 |
| 10_users | obo | 0 | 0 |
| 10_users | whoami | 66 | 216 |
| 10_users | tool | 98 | 263 |
| 10_users | audit | 48 | 99 |
| 10_users | total | 241 | 517 |
| 10_users | outside_api | 46 | 108 |
| max_5_users | verify | 1 | 3 |
| max_5_users | obo | 0 | 0 |
| max_5_users | whoami | 321 | 474 |
| max_5_users | tool | 328 | 506 |
| max_5_users | audit | 111 | 200 |
| max_5_users | total | 821 | 1070 |
| max_5_users | outside_api | 76 | 98 |
| max_10_users | verify | 1 | 4 |
| max_10_users | obo | 0 | 0 |
| max_10_users | whoami | 711 | 1016 |
| max_10_users | tool | 708 | 1072 |
| max_10_users | audit | 193 | 366 |
| max_10_users | total | 1700 | 2105 |
| max_10_users | outside_api | 86 | 126 |

First read per person in `mixed_3_users` (token not cached yet):

| person | status | token exchange ms | whole read in the API ms |
|---|---|---|---|
| bob | 200 | 220.8 | 1156.0 |
| sam | 200 | 344.3 | 661.0 |
| alice | 200 | 210.8 | 521.5 |

## CPU during the run (CloudWatch, per-minute average, % of the task's size)
| load | MCP (0.5 vCPU) | API (0.5 vCPU) |
|---|---|---|
| 5 users with think time | 16-18 | 24-27 |
| 10 users with think time | 27-31 | 44-50 |
| no think time (maximum) | 47-59 | 80-100 |

Rows are matched to levels by their order and length, not by a timestamp per level. No error line in the MCP or API
logs during the run. The mixed level ran first, right after the API task restarted. Three sign-ins (`sam`, `alice`,
`bob`); in the other levels the parallel "users" all use `sam`'s token, so almost every read finds it cached. Each first
read above is a single sample on a freshly started task.

## Against the earlier runs (p95 seconds, with think time)
| users | pool only (`loadtest_pool.md`) | pool + token cache + MCP 0.5 vCPU |
|---|---|---|
| 1 | 0.55 | 0.32 |
| 2 | 0.63 | 0.30 |
| 5 | 0.72 | 0.39 |
| 10 | 1.28 | 0.60 |

Maximum reads per second: 2.0 (before the pool), 4.3 (pool), 5.6 (now; the API's CPU is at 100%).
