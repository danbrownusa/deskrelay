# Security score: where DeskRelay stands

Checked on 2026-12-15 against
[`javiergarza-snyk/app-security-score`](https://github.com/javiergarza-snyk/app-security-score)
v1.5.0, the tool behind the hackathon's Snyk criterion (5 points).

## What the tool checks

It is not a checklist of repo files. It runs two Snyk scans inside a Docker sandbox
and turns the findings into a number:

1. **Install stage** (no credentials). Clones the repo. For every `requirements.txt`
   within four directory levels it creates `.snyk-venv` next to it and runs
   `pip install -r requirements.txt`, with a 180 s limit, on Alpine Linux with the
   system Python. It also installs npm, uv and Poetry projects when it finds them.
2. **Scan stage** (needs `SNYK_TOKEN`). Runs `snyk test --all-projects --json`
   (dependencies) and `snyk code test --json` (first-party code).
3. **Score** = `10 - (critical x 3 + high x 1 + medium x 0.3 + low x 0.1)`, floored at
   0, over both scans. More than 10 findings above low severity scores 0 outright. A
   scan that could not run is listed under `Notes`, not counted as clean.

## Could we run it?

**No.** `cli.mjs` stops at once without `SNYK_TOKEN`, which needs a Snyk account, and
nobody was signed up for this pass. Docker is installed and running here, so the only
missing piece is the token. To get the real number:

```bash
export SNYK_TOKEN=<personal access token>      # free account at app.snyk.io
node /tmp/app-security-score/cli.mjs https://github.com/<owner>/<repo>
```

What follows is the same two questions answered with tools that need no account.

## Check by check

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | Tool prerequisites: Docker and `SNYK_TOKEN` | N-A | Docker is up; no token, so the tool was not run |
| 2 | A Python manifest the tool can find (`requirements.txt` at the root) | PASS | Present, six direct dependencies, all pinned with `==` |
| 3 | `pip install -r requirements.txt` succeeds in the sandbox (Alpine, 180 s) | NOT VERIFIED | Installs on macOS and Python 3.11. cognee brings 169 packages, some with native code; an Alpine (musl) install inside 180 s is untested. If it fails the tool reports "Dependency scan did not run" |
| 4 | npm, uv or Poetry projects | N-A | None in the repo |
| 5 | Dependency scan (`snyk test`): no known-vulnerable packages | FAIL by proxy | `pip-audit 2.10.1` over the 169 installed packages: 4 advisories, all in `orjson 3.13.0` (PYSEC-2026-4403 to 4406), no fixed release listed. Snyk's database may count and rate them differently |
| 6 | Code scan (`snyk code test`): no findings in first-party code | PASS by proxy | `bandit 1.9.4` over `deskrelay/` and `scripts/`: nothing in `deskrelay/`; 3 low findings in `scripts/secret_check.py` (it runs `git` with an argument list, no shell). Snyk Code uses different rules and also scans `tests/` and `static/` |
| 7 | Third-party code kept out of the first-party scan | PASS (expected) | The tool builds `.snyk-venv/` inside the repo before the code scan. `.gitignore` and `.dcignore` exclude it, with virtualenvs and data directories. No first-party source is excluded |
| 8 | No secrets in the repo | PASS | `scripts/secret_check.py` prints `CLEAN` (exit 0) for this worktree with the new files, all history and the Entire refs; `.env` is gitignored. The worktree has no `.env`, so the first run exited 2 ("nothing was checked"); the passing run used a temporary symlink to the main checkout's `.env`, removed afterwards |
| 9 | Tests cover the security controls | PASS | `tests/test_security.py`, 30 tests, offline |

One bandit finding was fixed during this pass: the first draft of
`deskrelay/security.py` held literal bidirectional control characters inside a regex
(high severity, "Trojan Source"). They are written as `\u` escapes now.

## Supporting files added in this pass

None of these are scored by the tool directly. They lower the findings it counts or
keep them from coming back.

| File | Purpose |
|---|---|
| `deskrelay/security.py`, `tests/test_security.py` | Security headers, 64 KB body limit, generic 500 handler, `X-User` allowlist, prompt guard |
| `requirements.txt`, `constraints.txt`, `requirements-dev.txt` | Exact pins of the direct dependencies, of all 169 installed packages, and of the dev tools |
| `.github/workflows/ci.yml` | pytest, `scripts/secret_check.py` and `pip-audit` (over the installed, pinned environment) on every push and pull request, read-only token |
| `.github/dependabot.yml` | Weekly update PRs for pip and GitHub Actions |
| `SECURITY.md` | Reporting route and threat model |
| `.gitignore`, `.dcignore` | Keys, certificates, virtualenvs, coverage, editor and Cognee data directories stay out of git and out of the code scan |

## Remaining gaps

Fixable only in backend or UI code (other branches own them):

1. **Call `install_security(app)`** right after creating the FastAPI app. Until then
   none of the headers, the body limit or the error handler is active.
2. **Put `Depends(require_user)` on every `/api` route** except the unauthenticated
   bootstrap endpoints the UI loads before a persona is chosen (`GET /api/health`,
   `GET /api/users`, `GET /api/models`; see SECURITY.md), and derive the datasets from
   the returned persona, never from the request.
3. **Pass recalled memory through `wrap_memories_as_data`** before the chat model
   sees it. `deskrelay/answer.py` still places the context in the prompt as is.
4. **SQLite mock Jira: parameterised queries only.** String-built SQL is a high
   finding in Snyk Code.
5. **Static UI: `textContent`, never `innerHTML`**, for model, memory and user text;
   no inline scripts, styles or CDN assets, or the CSP will block them. Images may be
   same-origin files or `data:` URIs (inline SVG icons, favicons).
6. **Run uvicorn on `127.0.0.1`** with no `--reload` and no `debug=True` in the demo.
7. **Disable `/docs`, `/redoc` and `/openapi.json`**, or accept that the CSP blocks the
   Swagger page.

Needing a Snyk account:

8. **The real score.** Run the tool with a token and paste the output here.
9. **Snyk's view of `orjson 3.13.0`** and of anything else in cognee's tree. If Snyk
   rates items high, the only fixes are an upstream release or a different cognee
   version, neither of which fits the hackathon window. Re-test before changing pins:
   the G1 proof ran on exactly these versions.
10. **Snyk Code on `tests/`.** `tests/test_secret_check.py` and
    `tests/test_security.py` hold made-up key strings on purpose. If Snyk Code reports
    them as hardcoded secrets they cost 0.1 each; mark them as test fixtures in Snyk
    instead of deleting the tests.

Not verified here:

11. **CI has not run.** Nothing was pushed in this pass. The action versions
    (`actions/checkout@v5`, `actions/setup-python@v6`) and the Linux install with
    `constraints.txt` get their first test on the first push.
