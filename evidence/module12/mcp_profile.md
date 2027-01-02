# MCP CPU profile (2027-01-01, on a laptop, not on AWS)

Why: in load test phase B, MCP sat at 90-100% of its 0.25 vCPU while reads missed 500 ms p95 (`loadtest.md`).

Setup: MCP in a container capped at the stated CPU and 512 MB, TLS Postgres, test tokens (no Entra, no API). One
"read" = a `whoami` session plus a data-tool session, as the API does. One short run per row: compare rows, do not
carry the numbers to AWS.

| variant | CPU per read | p50, 1 user / 5 users | reads per second, 5 users |
|---|---|---|---|
| code before the pool | 60-80 ms | 234 ms / 1593 ms | 3.1 |
| connection pool | 32-38 ms | 120 ms / 799 ms | 6.2 |
| pool, quiet MCP logging, one session per read | 22 ms | 89 ms / 518 ms | 7.0 |
| code before the pool, 0.5 CPU | 44-63 ms | 104 ms / 658 ms | 7.5 |
| pool, quiet MCP logging, 0.5 CPU | 19-22 ms | 52 ms / 225 ms | 21.2 |
| protocol only (no token check, no database), 0.25 CPU | 26-31 ms | 108 ms / 503 ms | 9.3 |

Reading: opening a database connection per query was about half of MCP's CPU. Most of the rest is MCP's session per
call. The `ClosedResourceError` traceback logged per session hardly matters.
