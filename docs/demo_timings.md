# DeskRelay demo timings

Latest `scripts/e2e_api.py` run against the live server over HTTP. This file is
overwritten by every run; the raw numbers are in `logs/e2e_20261215-163437.json` (gitignored).

- Run: 2026-12-15 14:34:37 PST
- Server: http://127.0.0.1:8010
- Chat model: gpt-4o-mini
- Result: **PASS**

| Step | Seconds |
|---|---|
| Reset and reseed (`scripts/seed.py --url`) | 29.80 |
| Maya asks before the correction: evidence cards on screen | 0.88 |
| Maya asks before the correction: first answer token | 2.99 |
| Maya asks before the correction: full answer (server recall + answer) | 3.91 (0.88 + 3.03) |
| Maya approves: `POST /api/corrections` returns 202 | 0.00 |
| Maya approve -> remembered (write, then a recall that finds the record) | 9.17 |
| Omar asks while the correction is indexing: evidence cards on screen | 0.69 |
| Omar asks while the correction is indexing: first answer token | 1.48 |
| Omar asks while the correction is indexing: full answer (server recall + answer) | 2.21 (0.69 + 1.52) |
| Ben asks in a new session: evidence cards on screen | 0.73 |
| Ben asks in a new session: first answer token | 1.39 |
| Ben asks in a new session: full answer (server recall + answer) | 2.22 (0.73 + 1.49) |
| Omar asks after remembered: evidence cards on screen | 0.94 |
| Omar asks after remembered: first answer token | 1.78 |
| Omar asks after remembered: full answer (server recall + answer) | 2.50 (0.94 + 1.56) |
| **Maya approve -> remembered -> Omar's answer** | **11.67** |
| Whole run | 49.23 |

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
