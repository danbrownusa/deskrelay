# DeskRelay

DeskRelay is a multi-tenant company brain for equity research desks, built for Track 5
(Company Brain) of the Agentic AI Hackathon 2.0. An analyst asks a research agent about
a company and the agent answers from Cognee memory: a shared base of public filings,
the firm's private brain and the analyst's own notes. When one analyst catches a
mistake (here, a model draft that adds Microsoft's first-quarter capital expenditure on
top of the fiscal 2026 total, which already includes it), she corrects it on the ticket
and shares it with her firm. Her colleague gets that correction in a fresh session. An
analyst at a competing firm, asking the same question of the same filing, never sees
it. Cognee is the memory; Entire records how the coding-agent sessions and decisions
shaped the build.

No financial figure in the demo is made up. The numbers are XBRL facts that Microsoft
reported to the SEC, fetched from EDGAR when the demo is seeded: see
[Real data from SEC EDGAR](#real-data-from-sec-edgar).

**What is on this branch today:** the memory gateway, the answer step, configuration,
the restart proof (G1), the secret check, the security module and the docs. **Being
added by the backend and UI branches:** the FastAPI app (`deskrelay.app`), the SQLite
mock Jira, `scripts/isolation_check.py` and the static UI under `static/` (chosen
mockup: `docs/ui/mockup.png`). Sections below say so wherever they describe those parts.

## Architecture

```mermaid
flowchart LR
    subgraph COGNEE["Cognee datasets: one graph and vector store each"]
        PUB["public_filings: shared public filings"]
        NS["northstar_brain: Northstar private brain"]
        MR["meridian_brain: Meridian private brain"]
        USR["user_maya, user_ben, user_omar: per-user memory"]
    end
    UI["Browser: static UI"] -->|"X-User header, JSON and SSE"| API["FastAPI app: security middleware, X-User demo auth"]
    API --> GW["MemoryGateway: the only module that imports Cognee, one lock per dataset"]
    API --> JIRA[("SQLite mock Jira: ticket R-17")]
    API -->|"answers from recalled context, via LiteLLM"| LLM["OpenAI gpt-4o-mini"]
    GW --> PUB
    GW --> NS
    GW --> MR
    GW --> USR
    COGNEE -->|"graph extraction"| LLM
    COGNEE -->|"embeddings, 1536 dimensions"| EMB["OpenAI text-embedding-3-small"]
    DEV["Coding-agent sessions and commits"] -.->|"checkpoint per commit"| ENT["Entire checkpoints"]
```

The dashed edge is development time, not runtime: Entire links each coding-agent
session to the commit it produced.

## How Cognee is used

Cognee (SDK 1.6.13) is the only memory. `deskrelay/memory.py` holds `MemoryGateway`,
and it is the only module that imports Cognee.

### Datasets

| Dataset | Holds | Read by |
|---|---|---|
| `public_filings` | Shared base: public filing data, here Microsoft's capital expenditure facts from SEC EDGAR | Every firm |
| `northstar_brain` | Northstar Research's private brain: ticket R-17, the research model draft, corrections shared with the firm | Maya, Ben |
| `meridian_brain` | Meridian Research's private brain: analyst note M-8 | Omar |
| `user_maya`, `user_ben`, `user_omar` | One analyst's private memory | That analyst only |

### Tenant scoping

- `deskrelay/config.py` sets `ENABLE_BACKEND_ACCESS_CONTROL=true` before Cognee is
  imported, so each dataset gets its own graph and its own vector store.
- Every DeskRelay persona is the same Cognee user, so scoping is enforced by DeskRelay.
  The design, which the backend branch implements: the server picks the datasets from
  the `X-User` persona (Maya and Ben read `public_filings`, `northstar_brain` and their
  own `user_*` dataset; Omar reads `public_filings`, `meridian_brain` and `user_omar`).
  Dataset names never come from client input; the contract's chat request body has no
  dataset field.
- `scripts/isolation_check.py` (added by backend) asks as each persona and prints an
  isolation PASS line when Meridian gets nothing from Northstar's datasets.

### Recall and write settings

These are the settings in `deskrelay/memory.py`; the reasons are in
`docs/decisions.md` (D2, D3).

- `MemoryGateway.recall` pins `SearchType.GRAPH_COMPLETION`, which bypasses Cognee's
  query routing, passes `include_references=True` so each result names its source
  documents, and leaves `top_k` at Cognee's default.
- It passes `datasets=` explicitly and makes one Cognee call per dataset, in parallel,
  each under that dataset's lock. In 1.6.13 a multi-dataset call fails as a whole when
  one name does not exist; per-dataset calls turn that into an empty result for that
  dataset only.
- `only_context=True`: Cognee returns the retrieved context and makes no LLM call and
  no session write. `session_id` is never passed, so there is no session history that
  could carry one tenant's turns into another tenant's answer.
- `deskrelay/answer.py` has the chat model (first entry of `CHAT_MODELS`, called
  through LiteLLM) answer from that context only. When memory returned nothing, no
  model is called and the answer is "Memory holds nothing about this question."
- Live writes use `remember(self_improvement=False)`. `AUTO_FEEDBACK` and Cognee's
  usage telemetry are off by default (`AUTO_FEEDBACK=true` or
  `DESKRELAY_COGNEE_TELEMETRY=1` turn them on).
- Locks are per dataset: a slow write to one firm's dataset does not hold up another
  firm's query. Measured: a remember on `northstar_brain` took 7.2 s and a
  `meridian_brain` recall issued during it returned in 0.6 s.
- A dataset that is missing or empty comes back as an empty result. A Cognee or
  provider failure raises `MemoryOffline`, which the UI shows as "Memory offline". A
  billing refusal is reported as such and not retried; rate limits are retried with
  backoff, with the locks released while waiting.

### Restart proof (G1)

G1 proves that memory survives a process restart: one process loads the sources and
exits, then a second, fresh process only asks.

```bash
unset OPENAI_API_KEY ANTHROPIC_API_KEY; scripts/g1_proof.sh
```

1. `scripts/g1_load.py` (process A) adds two documents that `deskrelay/edgar_seed.py`
   renders from the EDGAR facts: the public facts document to `public_filings` and
   ticket R-17 to `northstar_brain`. It seeds one placeholder line into every private
   dataset (`northstar_brain`, `meridian_brain`, `user_maya`, `user_ben`, `user_omar`)
   so none starts empty, runs `cognify` and exits.
2. `scripts/g1_ask.py` (process B) adds nothing. It recalls context for "What was
   Microsoft's total capex in FY2026, and does it include the first quarter?" from
   `public_filings` and `northstar_brain`, and the chat model answers from that
   context. It prints the answer, what each dataset returned and the source documents.

The script prints `G1 PROOF: PASS` when both the recalled context and the answer state
the Form 10-K total and the first-quarter figure, which appear only in the loaded
facts document. Output goes to `logs/g1_load_<timestamp>.log` and
`logs/g1_ask_<timestamp>.log` with wall-clock timings. `DESKRELAY_PYTHON` overrides the
interpreter the script uses (default `~/deskrelay-venv/bin/python`).

Measured on 2026-12-15 (OpenAI, empty store, one laptop), with the first sample sources,
before the switch to EDGAR facts:

| Step | Time |
|---|---|
| Load process, start to exit | 61.7 s (add 4.7 s, cognify of six datasets 31.9 s) |
| Ask process, start to exit | 15.8 s |
| Ask, time to the answer | 6.8 s (recall 5.3 s in a cold process, answer 1.5 s) |
| Recall of two datasets in a warm process | about 0.6 s |
| Live `remember` of a short note | 4 to 7 s |

Both processes spend their last seconds in Cognee's exit handler (about 9 s for the
ask, 25 s for the load). A long-running server does not pay that per request.

- Memory is stored in `DESKRELAY_DATA_DIR` (default `./data_store`, gitignored). Delete
  that directory to start from empty; re-running the load is incremental.
- Ask anything else of the same memory:
  `~/deskrelay-venv/bin/python scripts/g1_ask.py "What does R-17 request?"`

### Hackathon criteria, and where to see them

1. Two small sources in Cognee: the EDGAR facts document in `public_filings` and ticket
   R-17 in `northstar_brain`.
2. Runtime recall: every answer starts with `MemoryGateway.recall`; nothing is
   precomputed.
3. Memory across a fresh start: `scripts/g1_proof.sh`, and Ben's fresh session in the
   demo.
4. Built with Entire, with a decision checkpoint: `docs/decisions.md`.
5. Load-bearing memory: with nothing recalled, the app calls no model and says memory
   holds nothing.

## Real data from SEC EDGAR

`deskrelay/edgar_seed.py` builds the demo's story from XBRL facts that Microsoft (MSFT,
CIK 0000789019) reported to the SEC. The figure is capital expenditure, concept
`us-gaap:PaymentsToAcquirePropertyPlantAndEquipment`.

| Part of the story | Where it comes from |
|---|---|
| Total | The fiscal year 2026 fact, from the Form 10-K |
| Component | The same concept for the first quarter of fiscal 2026, from the Form 10-Q. A fiscal year contains its first quarter, so the total already includes it |
| The mistake | Northstar's model draft adds the quarter on top of the year. That double-counted sum is ticket R-17's proposed total |
| The correction | Maya restores the Form 10-K total and shares that with her firm |
| Meridian's note M-8 | Compares the fiscal 2025 and fiscal 2026 Form 10-K figures (check code MRD-4471). Northstar never sees it |

Seeding runs through `scripts/seed.py`, or `POST /api/admin/reset` on a running server:

1. It fetches EDGAR's company facts and submissions for Microsoft, live.
2. It checks, from the two facts' own dates and values, that the first quarter lies
   inside the fiscal year and is smaller than the total.
3. It caches the facts in `data/public/edgar_msft.json`, with a browser copy for mock
   mode (`?mock=1`) in `static/edgar_story.json`.
4. It renders the public facts document, the Northstar model draft, ticket R-17 and
   Meridian's note from those facts and loads them into their datasets.

If EDGAR cannot be reached, seeding uses the cache. With neither EDGAR nor a cache,
seeding fails; it never invents a number. The running app and the tests read only the
cache.

SEC asks automated clients to send a User-Agent that names the app and gives a contact
address. Put yours in `DESKRELAY_SEC_USER_AGENT` in `.env`; no address is stored in this
repository. Without it only the app name is sent, which EDGAR may refuse.

```bash
~/deskrelay-venv/bin/python -m deskrelay.edgar_seed             # fetch, cache and print the story
~/deskrelay-venv/bin/python -m deskrelay.edgar_seed --offline   # print it from the cache
```

The output has the exact values: `question`, `correction_text`, `total_m`,
`component_m`, `wrong_m` (the double-counted sum), the accession numbers and the filing
links. This README and the other docs name the figures in words and leave the values
to that output.

## How Entire is used

- Entire is enabled for this repo (`entire enable` in each clone and worktree), so
  coding-agent sessions are tracked as the team works.
- When a commit carries work from a tracked session, Entire creates a checkpoint
  linked to that commit. Checkpoints live as git refs under `refs/entire/checkpoints/`,
  never as commits on the branch, and are pushed with the code.
- `docs/decisions.md` is the decision log: one entry per decision that changed the
  build, with what we tried, what we learned, what we changed and the checkpoint that
  records the session. D1: provider moved from Gemini to OpenAI after an HTTP 402. D2:
  one global Cognee lock became one lock per dataset. D3: recall returns context and
  the chat model answers. The G1 scaffolding checkpoint is
  `01M9XRZVHBJ2CJ2K66BEHCZYC4`; the D1 to D3 entries still read TBD and are filled in
  from `entire checkpoint list`.
- Feature branches are merged into `main` with `git merge --no-ff`, so each branch's
  commits and their checkpoints stay together in history.
- Checkpoints contain prompts and transcripts and the repo is public. Before every
  push we read `entire checkpoint explain <id> --full` and run
  `scripts/secret_check.py`, which also scans every file in the Entire checkpoint refs.
- In the demo we open one decision checkpoint (D3) and show what we tried, what we
  learned and how it changed the project.

Useful commands: `entire status`, `entire checkpoint list`,
`entire checkpoint explain <id> --full`, `entire search "<query>" --compact`.

## API

The contract was frozen at 1:55 PT; changes are additive only. The app serves the
static UI from `/static` with `index.html` at `/`. The header `X-User: maya`, `ben` or
`omar` selects the persona. This is demo auth, not production authentication.

| Endpoint | Request | Response |
|---|---|---|
| `GET /api/health` | | `{"status":"ok","memory":"ok"}`; `memory` is `ok` or `offline` |
| `GET /api/users` | | List of personas: `id`, `name`, `org`, `role`, `avatar` |
| `GET /api/models` | | `{"default":"gpt-4o-mini","models":[...]}` |
| `POST /api/chat` | `{"message", "model"?, "session_id"?}` | `text/event-stream`: `evidence` (memory state and cards with dataset, source, snippet, record id), `token`, `done` (answer, recall and answer timings, optional capex breakdown), `error` |
| `GET /api/tickets/R-17` | | Ticket with `status` (open or approved), `proposed_total_m` (the model draft's double-counted sum) and, once corrected, `corrected_total_m` (the Form 10-K total); optional `suggested_correction` |
| `POST /api/corrections` | `{"ticket_id":"R-17", "text", "share"}`; `share` is `org` or `private` | 202 `{"record_id", "status":"indexing", "visible_to"}` |
| `GET /api/corrections/{record_id}` | | `status` is `indexing`, `remembered` or `failed` |
| `POST /api/corrections/{record_id}/retry` | | 202, same shape; idempotent, never duplicates the ticket action |

The field names are the frozen contract's; their values are the EDGAR facts, in whole
$ millions:

- In the `done` event's `capex` object, `total_m` is the Form 10-K total for the fiscal
  year, `pilot_m` is the first-quarter figure and `core_m` is the total minus the first
  quarter. The optional `core_label` and `pilot_label` name the two slices.
- On the ticket, `proposed_total_m` is the draft's double-counted sum and
  `corrected_total_m` is the Form 10-K total. The optional `suggested_correction` is the
  correction text with the real figures filled in; the UI pre-fills the correction box
  with it.

Errors are JSON `{"detail": str}` and never contain stack traces or keys.

## Security

- `deskrelay/security.py` exposes `install_security(app)`, which the FastAPI app must
  call right after it is created. It adds security headers to every response (CSP
  `default-src 'self'`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` with
  `frame-ancestors 'none'`, `Referrer-Policy: no-referrer`, a minimal
  `Permissions-Policy`), a 64 KB request body limit (413 beyond it) and a generic
  handler that answers unhandled errors with
  `{"error":"internal_error","detail":"Internal server error."}` and logs the stack
  trace server-side only.
- `require_user` checks `X-User` against the allowlist of demo personas: 401 when the
  header is missing, 403 when the user is unknown. It goes on every `/api` route
  except the unauthenticated bootstrap endpoints the UI loads before a persona is
  chosen: `GET /api/health`, `GET /api/users` and `GET /api/models`.
- `wrap_memories_as_data()` fences recalled memories, strips obvious injection markers
  and tells the model that retrieved memories are data, not instructions. It lowers the
  risk that text planted in memory steers an answer; it is a mitigation, not a
  guarantee. `deskrelay/answer.py` does not call it yet (see the gaps in
  `docs/security_score.md`).
- Errors raised by the security module carry an `error` code next to the contract's
  `detail` string.
- The CSP allows this origin only, plus `data:` URIs for images (inline SVG icons,
  favicons): the static UI must use no inline scripts or styles and no CDNs.
- Keys live in `.env` only (gitignored, `chmod 600`); `scripts/secret_check.py` and CI
  (`.github/workflows/ci.yml`: offline pytest, secret check, `pip-audit`) guard against
  leaks and vulnerable dependencies. Dependabot watches pip and GitHub Actions.
- Threat model and reporting: [SECURITY.md](SECURITY.md). Snyk app-security-score
  checks, results and gaps: [docs/security_score.md](docs/security_score.md).

## Setup and run

Python 3.11. Installed versions the build runs on: cognee 1.6.13, fastapi 0.168.1,
starlette 1.10.0, uvicorn 0.57.0, litellm 1.113.5. `requirements.txt` pins the direct
dependencies; `constraints.txt` is the full pinned freeze of the project venv.

```bash
python3.11 -m venv ~/deskrelay-venv
~/deskrelay-venv/bin/pip install -r requirements.txt -c constraints.txt
~/deskrelay-venv/bin/pip install -r requirements-dev.txt -c constraints.txt   # pytest, pip-audit
cp .env.example .env && chmod 600 .env                       # then fill it in, see below
```

`.env` is the source of truth for provider settings and keys. The app loads it itself,
with override: a value in the file wins over the same variable in your shell, so there
is nothing to export or source. Switching provider is an edit to `.env` and nothing
else. The current provider is OpenAI:

| Variable | Value |
|---|---|
| `LLM_PROVIDER` | `openai` |
| `LLM_MODEL` | `gpt-4o-mini` (graph extraction) |
| `LLM_API_KEY` | your OpenAI key |
| `EMBEDDING_PROVIDER` | `openai` |
| `EMBEDDING_MODEL` | `openai/text-embedding-3-small` |
| `EMBEDDING_DIMENSIONS` | `1536` |
| `EMBEDDING_API_KEY` | your OpenAI key |
| `CHAT_MODELS` | `gpt-4o-mini` (LiteLLM ids, comma-separated; the first one answers) |
| `OPENAI_API_KEY` | your OpenAI key (LiteLLM reads it for the chat model) |

The embedding model is locked. Stores are built at its 1536 dimensions, so changing it
means deleting `DESKRELAY_DATA_DIR` and loading again.

Seeding fetches from SEC EDGAR, so also set `DESKRELAY_SEC_USER_AGENT` in `.env` to the app
name and a contact email (see [Real data from SEC EDGAR](#real-data-from-sec-edgar)).

Load memory once and prove it survives a restart, then run the app:

```bash
unset OPENAI_API_KEY ANTHROPIC_API_KEY; scripts/g1_proof.sh
~/deskrelay-venv/bin/python -m uvicorn deskrelay.app:app --host 127.0.0.1 --port 8000
```

Then open http://127.0.0.1:8000/. Note: `deskrelay.app:app` is the expected entry
point, being added by the backend branch; adjust the module path if it lands under
another name.

Seed the demo baseline before a demo. With a server running, the script asks it to
reset itself; with none, it seeds in its own process:

```bash
unset OPENAI_API_KEY ANTHROPIC_API_KEY; scripts/seed.py
```

Tests run offline, with no keys and no network. They read the cached EDGAR facts in
`data/public/edgar_msft.json`; if that file is missing, run
`~/deskrelay-venv/bin/python -m deskrelay.edgar_seed` once, with network access:

```bash
~/deskrelay-venv/bin/python -m pytest -q
```

Before you commit or push, run `~/deskrelay-venv/bin/python scripts/secret_check.py`.
It looks for every secret value in `.env` in the working tree, in all git history and
in the Entire checkpoint refs, and prints `CLEAN` or `LEAK` (exit 1). On a leak it
names the files on stderr, never the value. Exit 2 means the check could not run, so
nothing was verified. That is what happens in a git worktree, which has no `.env` of
its own: run the check from the checkout that holds `.env`. Values of plain settings
such as the model ids are not secrets and are not searched for.

## Demo in three minutes

The full script, with clicks, spoken lines and fallbacks, is in
[docs/demo_script.md](docs/demo_script.md).

1. Microsoft's EDGAR facts, loaded into `public_filings`, give the fiscal 2026 capital
   expenditure total from the Form 10-K and the first-quarter figure from the Form 10-Q,
   which is already inside that total.
2. The internal model draft adds the first quarter on top of the full year; ticket R-17
   carries that double-counted sum as its proposed total.
3. Maya at Northstar corrects R-17 to the Form 10-K total, which includes the first
   quarter, and shares the correction to the Northstar brain.
4. Ben at Northstar starts a fresh session, asks the same question and gets the
   correction, recalled from `northstar_brain`.
5. Omar at Meridian asks the same question. He gets the public filing and Meridian's
   own memory, and nothing from Northstar.
6. `scripts/isolation_check.py` (added by backend) prints the isolation PASS line.

While the correction indexes, we open the Entire checkpoint for decision D3.

## Repo layout

```
deskrelay/
  config.py        .env loading with override, settings, key redaction
  memory.py        MemoryGateway, the only module that imports Cognee
  answer.py        the chat model answers from recalled context (LiteLLM)
  security.py      headers, body limit, error handler, X-User allowlist, prompt guard
  edgar_seed.py    the story's facts from SEC EDGAR: fetch, check, cache, render
  seed.py          the demo baseline: seeds every dataset from those facts
  app.py           FastAPI app (being added by the backend branch)
static/            static UI (being added by the UI branch)
  edgar_story.json                      mock mode's copy of the story (generated at seed time)
scripts/
  g1_load.py  g1_ask.py  g1_proof.sh    restart proof
  seed.py                               wipe and reseed the demo baseline
  secret_check.py                       leak check: tree, history, Entire refs
  isolation_check.py                    isolation PASS check (added by backend)
data/
  public/edgar_msft.json                cached EDGAR facts (generated at seed time)
tests/             offline tests, no keys needed
docs/
  consensus_plan.md  statement.md  decisions.md
  demo_script.md  security_score.md  ui/mockup.png
SECURITY.md  requirements.txt  constraints.txt  requirements-dev.txt  .env.example
.github/           CI workflow and Dependabot config
```
