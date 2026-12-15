# deskrelay
DeskRelay: multi-tenant company brain on Cognee memory (Agentic AI Hackathon 2.0)

## Run G1 proof

G1 proves that Cognee memory survives a process restart: one process loads the sources
and exits, then a second, fresh process only asks.

```bash
python3.11 -m venv ~/deskrelay-venv
~/deskrelay-venv/bin/pip install -r requirements.txt
cp .env.example .env && chmod 600 .env     # then fill it in, see the table below
unset OPENAI_API_KEY ANTHROPIC_API_KEY; scripts/g1_proof.sh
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

What the proof runs:

1. `scripts/g1_load.py` (process A) adds `data/public/voltara_10q_excerpt.md` to the
   `public_filings` dataset and `data/northstar/jira_R-17.md` to `northstar_brain`. It
   also seeds one placeholder line into every private dataset (`northstar_brain`,
   `meridian_brain`, `user_maya`, `user_ben`, `user_omar`) so none starts empty. Then
   it runs `cognify` and exits.
2. `scripts/g1_ask.py` (process B) adds nothing. It recalls context for "What is
   Voltara's total capex and does it include the pilot?" from `public_filings` and
   `northstar_brain`. Cognee returns context only; the chat model then answers from
   that context. It prints the answer, what each dataset returned and the source
   documents.

The script prints `G1 PROOF: PASS` when both the recalled context and the answer state
the $80 million total and the $20 million pilot, which appear only in the loaded filing.
Output is saved to `logs/g1_load_<timestamp>.log` and `logs/g1_ask_<timestamp>.log`,
with wall-clock timings.

Measured on 2026-12-15 (OpenAI, empty store, one laptop):

| Step | Time |
|---|---|
| Load process, start to exit | 61.7 s (add 4.7 s, cognify of six datasets 31.9 s) |
| Ask process, start to exit | 15.8 s |
| Ask, time to the answer | 6.8 s (recall 5.3 s in a cold process, answer 1.5 s) |
| Recall of two datasets in a warm process | about 0.6 s |
| Live `remember` of a short note | 4 to 7 s |

Both processes spend their last seconds in Cognee's exit handler, which waits 2 s for
each database worker it started: about 9 s for the ask and 25 s for the load. A
long-running server does not pay that per request.

- Memory is stored in `DESKRELAY_DATA_DIR` (default `./data_store`, gitignored). Delete
  that directory to start from empty; re-running the load is incremental.
- Ask anything else of the same memory:
  `~/deskrelay-venv/bin/python scripts/g1_ask.py "What does R-17 request?"`
- Cognee calls are locked per dataset, so a slow write to one firm's dataset does not
  hold up another firm's query. A dataset that is missing or empty comes back as an
  empty result. A Cognee or provider failure raises `MemoryOffline`, which the UI shows
  as "Memory offline". A billing refusal (out of credit) is reported as such and not
  retried; rate limits are retried with backoff.
- Cognee's usage telemetry and per-turn auto-feedback are off by default; set
  `DESKRELAY_COGNEE_TELEMETRY=1` or `AUTO_FEEDBACK=true` to turn them on.
- Offline tests of the gateway and the secret check, no keys needed:
  `~/deskrelay-venv/bin/python -m unittest discover -s tests`

Before you commit or push, run `scripts/secret_check.py`. It looks for every secret
value in `.env` in the working tree, in all git history and in the Entire checkpoint
refs, and prints `CLEAN` or `LEAK` (exit 1). On a leak it names the files on stderr,
never the value. Values of plain settings such as the model ids are not secrets and
are not searched for.

Decisions and what led to them are logged in `docs/decisions.md`.
