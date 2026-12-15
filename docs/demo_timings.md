# DeskRelay demo timings

Latest `scripts/e2e_api.py` run against the live server over HTTP. This file is
overwritten by every run; the raw numbers are in `logs/e2e_20261215-161837.json` (gitignored).

- Run: 2026-12-15 14:18:37 PST
- Server: http://127.0.0.1:8010
- Chat model: gpt-4o-mini
- Result: **PASS**

| Step | Seconds |
|---|---|
| Reset and reseed (`scripts/seed.py --url`) | 29.90 |
| Maya asks before the correction: evidence cards on screen | 0.66 |
| Maya asks before the correction: first answer token | 1.52 |
| Maya asks before the correction: full answer (server recall + answer) | 2.61 (0.66 + 1.95) |
| Maya approves: `POST /api/corrections` returns 202 | 0.00 |
| Maya approve -> remembered (write, then a recall that finds the record) | 8.16 |
| Omar asks while the correction is indexing: evidence cards on screen | 0.65 |
| Omar asks while the correction is indexing: first answer token | 1.36 |
| Omar asks while the correction is indexing: full answer (server recall + answer) | 2.27 (0.65 + 1.62) |
| Ben asks in a new session: evidence cards on screen | 0.84 |
| Ben asks in a new session: first answer token | 1.58 |
| Ben asks in a new session: full answer (server recall + answer) | 2.48 (0.84 + 1.64) |
| Omar asks after remembered: evidence cards on screen | 0.75 |
| Omar asks after remembered: first answer token | 1.31 |
| Omar asks after remembered: full answer (server recall + answer) | 2.33 (0.75 + 1.59) |
| **Maya approve -> remembered -> Omar's answer** | **10.49** |
| Whole run | 46.98 |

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
