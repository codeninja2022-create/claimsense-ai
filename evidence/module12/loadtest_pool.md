# Load test on the deployed stack (2027-01-02 02:29 UTC)

Targets: run median < 20 s and p95 < 40 s (live); reads p95 < 500 ms; errors < 1%; cap of 4 holds.


## B. Reads (mock)
`N_users`: 2-5 s think time. `max_N_users`: none, to find the maximum.

| level | reads | errors | p50 s | p95 s | per s | pass |
|---|---|---|---|---|---|---|
| 1_users | 44 | 0 | 0.42303729988634586 | 0.554530099965632 | 0.2 | False |
| 2_users | 92 | 0 | 0.42630990012548864 | 0.633473000023514 | 0.5 | False |
| 5_users | 221 | 0 | 0.45211299997754395 | 0.7179000999312848 | 1.2 | False |
| 10_users | 440 | 0 | 0.5525464999955148 | 1.2792026000097394 | 2.4 | False |
| max_5_users | 506 | 0 | 1.1213283999823034 | 1.613106699893251 | 4.2 | n/a |
| max_10_users | 528 | 0 | 2.2384333999361843 | 3.0089853999670595 | 4.3 | n/a |

Milliseconds per step, p50 / p95:

| level | step | p50 | p95 |
|---|---|---|---|
| 1_users | verify | 1 | 1 |
| 1_users | obo | 150 | 186 |
| 1_users | whoami | 51 | 120 |
| 1_users | tool | 107 | 179 |
| 1_users | audit | 48 | 60 |
| 1_users | total | 369 | 483 |
| 1_users | outside_api | 46 | 117 |
| 2_users | verify | 1 | 1 |
| 2_users | obo | 149 | 203 |
| 2_users | whoami | 52 | 145 |
| 2_users | tool | 105 | 195 |
| 2_users | audit | 48 | 55 |
| 2_users | total | 367 | 544 |
| 2_users | outside_api | 46 | 108 |
| 5_users | verify | 1 | 1 |
| 5_users | obo | 147 | 188 |
| 5_users | whoami | 53 | 210 |
| 5_users | tool | 111 | 262 |
| 5_users | audit | 48 | 61 |
| 5_users | total | 393 | 649 |
| 5_users | outside_api | 48 | 105 |
| 10_users | verify | 1 | 1 |
| 10_users | obo | 148 | 195 |
| 10_users | whoami | 124 | 505 |
| 10_users | tool | 151 | 565 |
| 10_users | audit | 49 | 83 |
| 10_users | total | 490 | 1202 |
| 10_users | outside_api | 46 | 103 |
| max_5_users | verify | 1 | 3 |
| max_5_users | obo | 147 | 197 |
| max_5_users | whoami | 388 | 752 |
| max_5_users | tool | 451 | 797 |
| max_5_users | audit | 56 | 114 |
| max_5_users | total | 1073 | 1562 |
| max_5_users | outside_api | 46 | 92 |
| max_10_users | verify | 1 | 4 |
| max_10_users | obo | 170 | 223 |
| max_10_users | whoami | 872 | 1353 |
| max_10_users | tool | 960 | 1458 |
| max_10_users | audit | 70 | 202 |
| max_10_users | total | 2171 | 2944 |
| max_10_users | outside_api | 67 | 102 |

## CPU during the run (CloudWatch, per-minute average, % of the task's size)
| load | MCP (0.25 vCPU) | API (0.5 vCPU) | database |
|---|---|---|---|
| 5 users with think time | 30-36 | 22-29 | 5-8 |
| 10 users with think time | 50-61 | 45-53 | 8-10 |
| no think time (maximum) | 95-99 | 84-90 | 13-14 |

No `PoolTimeout`, connection error or ERROR line in the MCP log during the run. One user (`sam`) signed in; the other
"users" are parallel requests with that token. An earlier run the same evening is not kept: another account had signed
in, so claim reads returned 403.

Against the run before the pool (`loadtest.md`, no think time): maximum reads per second 2.0 -> 4.3; p95 with 5 users
3.2 s -> 1.6 s, with 10 users 6.1 s -> 3.0 s.
