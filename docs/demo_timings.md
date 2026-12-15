# DeskRelay demo timings

Latest `scripts/e2e_api.py` run against the live server over HTTP. This file is
overwritten by every run; the raw numbers are in `logs/e2e_20261215-164508.json` (gitignored).

- Run: 2026-12-15 14:45:08 PST
- Server: http://127.0.0.1:8010
- Chat model: gpt-4o-mini
- Result: **PASS**

| Step | Seconds |
|---|---|
| Reset and reseed (`scripts/seed.py --url`) | 31.32 |
| Maya asks before the correction: evidence cards on screen | 0.88 |
| Maya asks before the correction: first answer token | 2.45 |
| Maya asks before the correction: full answer (server recall + answer) | 3.19 (0.87 + 2.31) |
| Maya approves: `POST /api/corrections` returns 202 | 0.00 |
| Maya approve -> remembered (write, then a recall that finds the record) | 9.17 |
| Omar asks while the correction is indexing: evidence cards on screen | 1.06 |
| Omar asks while the correction is indexing: first answer token | 2.22 |
| Omar asks while the correction is indexing: full answer (server recall + answer) | 2.46 (1.06 + 1.40) |
| Ben asks in a new session: evidence cards on screen | 1.15 |
| Ben asks in a new session: first answer token | 1.89 |
| Ben asks in a new session: full answer (server recall + answer) | 2.62 (1.15 + 1.46) |
| Omar asks after remembered: evidence cards on screen | 0.85 |
| Omar asks after remembered: first answer token | 1.56 |
| Omar asks after remembered: full answer (server recall + answer) | 2.76 (0.85 + 1.91) |
| **Maya approve -> remembered -> Omar's answer** | **11.93** |
| Whole run | 50.85 |

Times are wall-clock from the client: request sent until the event arrived. A full
answer also shows the server's own `recall_s` and `answer_s` from the `done` event.

| Check | Result |
|---|---|
| 0 health | PASS |
| 1 reset | PASS |
| 2 maya before | PASS |
| 3 approve | PASS |
| 4 retry | PASS |
| 5 ben after | PASS |
| 6 omar after | PASS |
