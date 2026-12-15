# deskrelay
DeskRelay: multi-tenant company brain on Cognee memory (Agentic AI Hackathon 2.0)

## Run G1 proof

G1 proves that Cognee memory survives a process restart: one process loads two sources
and exits, then a second, fresh process only asks.

```bash
python3.11 -m venv ~/deskrelay-venv
~/deskrelay-venv/bin/pip install -r requirements.txt
export GEMINI_API_KEY=...   # or: cp .env.example .env and fill it in
scripts/g1_proof.sh
```

1. `scripts/g1_load.py` (process A) adds `data/public/voltara_10q_excerpt.md` to the
   `public_filings` dataset and `data/northstar/jira_R-17.md` to `northstar_brain`,
   runs `cognify`, and exits.
2. `scripts/g1_ask.py` (process B) adds nothing. It recalls "What is Voltara's total
   capex and does it include the pilot?" from those datasets and prints the answer,
   the sources behind it and the evidence Cognee quotes.

The script prints `G1 PROOF: PASS` when the fresh-process answer states the $80 million
total and the $20 million pilot, which appear only in the loaded filing. Output is saved
to `logs/g1_load_<timestamp>.log` and `logs/g1_ask_<timestamp>.log`.

- Memory is stored in `DESKRELAY_DATA_DIR` (default `./data_store`, gitignored). Delete
  that directory to start from empty; re-running the load is incremental.
- Gemini serves both the LLM (`LLM_MODEL`, default `gemini/gemini-2.5-flash`) and the
  embeddings (`gemini/gemini-embedding-001`, 768 dimensions). `LLM_API_KEY` and
  `EMBEDDING_API_KEY` default to `GEMINI_API_KEY`.
- Ask anything else of the same memory:
  `~/deskrelay-venv/bin/python scripts/g1_ask.py "What does R-17 request?"`
- An HTTP 402 "prepayment credits are depleted" error means the Gemini key's project is
  out of credit; no retry fixes that. Rate limits are retried with backoff.
- Cognee's usage telemetry and per-turn auto-feedback are off by default; set
  `DESKRELAY_COGNEE_TELEMETRY=1` or `AUTO_FEEDBACK=true` to turn them on.
