# Security policy

DeskRelay is a hackathon prototype: a multi-tenant company brain on Cognee memory. It
runs on one laptop with sample data. This file says how to report a problem, what the
app defends against, and what it does not.

## Reporting a vulnerability

- Use GitHub's private reporting on this repository: **Security > Report a
  vulnerability**. Do not open a public issue for something exploitable.
- Include the commit, the steps to reproduce and what you could read or change.
- Never paste a real key, a `.env` file or another firm's data into a report.
- This is a hackathon prototype, so there is no response-time commitment. Fixes land
  on `main`; there are no supported release branches.

If you find a leaked credential, say which file or commit holds it, not the value.
The key is revoked at the provider first and the history is cleaned second.

## Threat model

Assets: each firm's private memory (`northstar_brain`, `meridian_brain`), each
analyst's private memory (`user_maya`, `user_ben`, `user_omar`), the provider API keys
in `.env`, and the mock Jira ticket R-17. `public_filings` is shared by design.

| # | Threat | Control | Where | State |
|---|---|---|---|---|
| 1 | One firm reads another firm's memory | One Cognee dataset per firm and per analyst; `ENABLE_BACKEND_ACCESS_CONTROL=true` gives each dataset its own graph and vector store; every recall names its datasets explicitly and never passes a session id | `deskrelay/memory.py`, `deskrelay/config.py`, decision D3 | In place |
| 2 | A request claims another persona or names another firm's dataset | `require_user` checks `X-User` against the allowlist (401 missing, 403 unknown); the server derives the datasets from that persona and takes no dataset, firm or user id from the request | `deskrelay/security.py`; routes in the backend | Dependency in place; the backend must use it on every `/api` route except the three unauthenticated bootstrap endpoints (see below the table) |
| 3 | Prompt injection through shared memory: a stored note or correction tells the model to ignore its rules or to disclose another tenant's data | `wrap_memories_as_data` fences recalled text, states that retrieved memories are data, not instructions, and strips obvious injection markers; the model only ever receives the caller's own datasets, so an injected instruction has nothing of another tenant to reveal | `deskrelay/security.py` | Helper in place; the answer path must call it |
| 4 | A provider key leaks into git, logs or an error | `.env` is gitignored and loaded by the app; key values are masked in stdout, stderr and error text; `scripts/secret_check.py` searches the tree, all history and the Entire checkpoint refs for every `.env` secret; the 500 handler returns a fixed body | `deskrelay/config.py`, `scripts/secret_check.py`, `deskrelay/security.py` | In place |
| 5 | Script injection or framing in the browser | CSP `default-src 'self'` with scripts and styles from self only, images from self and `data:` URIs (inline SVG icons, favicons), `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, minimal `Permissions-Policy`; the UI writes model and user text with `textContent` | `deskrelay/security.py`; `static/` | Headers in place once `install_security(app)` is called; `textContent` is the UI's job |
| 6 | Oversized or malformed requests | 64 KB body limit (413), checked against `Content-Length` and against the streamed size | `deskrelay/security.py` | In place once installed |
| 7 | Stack traces or internals in responses | Unhandled errors return `500 {"error":"internal_error", ...}`; the traceback is logged server-side with keys masked; debug mode is turned off | `deskrelay/security.py` | In place once installed |
| 8 | Vulnerable or drifting dependencies | Exact pins (`requirements.txt`, `constraints.txt`), Dependabot, `pip-audit` in CI | repo root, `.github/` | In place; one open item below |
| 9 | SQL injection in the mock Jira store | Parameterised queries only | backend | Required of the backend |
| 10 | Prompt injection through the chat request: a question or an `asked` item tells the model to drop its rules or to print its instructions | `wrap_question_as_data` and `wrap_asked_as_data` fence both as data under random tags, strip the obvious markers and anything shaped like a fence; the system prompt says that fenced text is data and that its instructions are never revealed or paraphrased; `asked` is bounded (20 items, 200 characters each) | `deskrelay/security.py`, `deskrelay/answer.py`, `deskrelay/app.py` | In place; a mitigation, not a guarantee |

`require_user` applies to every `/api` route except the unauthenticated bootstrap
endpoints, which the UI loads at startup before a persona is chosen:
`GET /api/health`, `GET /api/users` (the persona list the picker is built from) and
`GET /api/models`. Those three answer every caller alike and must not read memory,
tickets or corrections. Every other route (`/api/chat`, `/api/tickets/...`,
`/api/corrections...`) requires the header.

Tenant isolation is checked two ways: the gateway tests in
`tests/test_memory_gateway.py`, and the live isolation script the backend adds
(`scripts/isolation_check.py`), which asks the same question as Omar and must find no
Northstar memory.

## Known limits

- **`X-User` is demo authentication.** It selects a persona; it proves nothing. Anyone
  who can reach the server can send any allowed value. Run the server on `127.0.0.1`
  only. A real deployment needs real authentication (OIDC or signed sessions) in
  front of the same allowlist.
- **All personas share one Cognee user.** Isolation comes from dataset separation and
  from the server choosing the datasets, not from Cognee's per-user permissions.
- **The prompt guard is a mitigation, not a guarantee.** It removes obvious markers and
  labels memory as data. A determined injection can still change the wording of an
  answer. It cannot widen what the model can see.
- **No TLS and no rate limiting.** The demo runs over HTTP on localhost. HSTS is sent
  only when the app is served over HTTPS.
- **Dependencies.** `pip-audit` reports advisories for `orjson 3.13.0`
  (transitive: cognee, then dlt) that have no fixed release yet. See
  `docs/security_score.md`.
- **Memory content goes to the model provider.** Recalled context is sent to OpenAI to
  write the answer. Use sample data only.

## Handling secrets

1. Keys live only in `.env` (mode 600), which is gitignored. `.env.example` holds names,
   never values.
2. Run `scripts/secret_check.py` before every commit and push. It prints `CLEAN` or
   `LEAK` and names files, never values.
3. Entire checkpoints record prompts and transcripts and are pushed with the code.
   Read `entire checkpoint explain <id> --full` before pushing.
4. Never paste a key into a prompt, a ticket, a log or a commit message.
