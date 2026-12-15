# DeskRelay decision log

One entry per decision that changed the build: what we tried, what we learned, what we
changed, and the Entire checkpoint that records the session. Newest last.

A checkpoint ID is filled in once the commit carrying the change exists
(`entire checkpoint list`); until then it reads TBD.

Prior checkpoint, G1 scaffolding (MemoryGateway, the first sample sources, load/ask scripts):
`01M9XRZVHBJ2CJ2K66BEHCZYC4`.

## D1. Provider: Gemini to OpenAI (2026-12-15)

- **Tried:** Running Cognee on Gemini for the G1 load: gemini-2.5-flash for graph
  extraction and gemini-embedding-001 (768 dimensions) for embeddings, with one
  `GEMINI_API_KEY` mapped onto Cognee's LLM and embedding key variables.
- **Learned:** The Gemini key's project had run out of prepaid credits. The first `add`
  failed with HTTP 402 ("prepayment credits are depleted"), which no retry or backoff
  can fix, so G1 could not pass on that key.
- **Changed:** Cognee and the app now use OpenAI: gpt-4o-mini for graph extraction and
  for answers, text-embedding-3-small (1536 dimensions) for embeddings. `.env` is the
  source of truth, loaded with override, and the `GEMINI_API_KEY` mapping is gone, so
  the provider is switched by editing `.env` alone. The embedding model is locked:
  stores are built at its dimensions, and changing it means wiping and reloading them.
  The stores built under the Gemini configuration were wiped.
- **Checkpoint:** TBD

## D2. Cognee lock: one global lock to one lock per dataset (2026-12-15)

- **Tried:** One global `asyncio.Lock` around every Cognee call (consensus plan v1.1,
  tweak 2), because the embedded graph and vector stores can lock-error when a recall
  overlaps a write.
- **Learned:** Under one lock every call waits for whichever call is in flight, so a
  remember or cognify on one firm's dataset holds up every other tenant's query for
  its whole duration. The stores that can conflict are per dataset: with backend
  access control on, each dataset has its own graph and vector store. Measured after
  the change: a remember on `northstar_brain` took 7.2 s, and a `meridian_brain`
  recall issued during it returned in 0.6 s, while a `northstar_brain` recall waited
  for the write to finish.
- **Changed:** `MemoryGateway` holds one lock per dataset name. A call takes only the
  locks of the datasets it touches. Recall makes one Cognee call per dataset, in
  parallel, each under that dataset's lock, so it never holds two locks at once. A
  multi-dataset cognify takes its locks in sorted name order so overlapping calls
  cannot deadlock. Backoff after a provider rate limit happens with the locks released.
- **Checkpoint:** TBD

## D3. Recall returns context; the chat model answers (2026-12-15)

- **Tried:** Letting Cognee write the answer inside `recall`, with one call across all
  of a user's datasets.
- **Learned:** In cognee 1.6.13, `recall(datasets=[...])` is strict: one dataset name
  that does not exist fails the whole call (reproduced). A Cognee-written answer also
  reads and writes Cognee's session history, using the dataset's default session when
  no `session_id` is given. Every DeskRelay persona is the same Cognee user, so turns
  on a shared dataset such as `public_filings` would become history for another
  tenant's answer (read in the 1.6.13 source, not reproduced). `only_context=True`
  makes no LLM call and no session write, and a warm recall of two datasets took
  about 0.6 s.
- **Changed:** `MemoryGateway.recall` pins `SearchType.GRAPH_COMPLETION`, passes
  `datasets=` explicitly and `only_context=True`, never passes `session_id`, and
  returns context per dataset instead of an answer. A missing or empty dataset is an
  empty result for that dataset; a Cognee failure raises `MemoryOffline`.
  `deskrelay/answer.py` has the chat model (first entry of `CHAT_MODELS`) answer from
  that context, and makes no model call when memory returned nothing. Live writes use
  `remember(self_improvement=False)`.
- **Checkpoint:** TBD

## D4. Identity and scope are decided on the server; private datasets start missing (2026-12-15)

- **Tried:** G1 seeded a placeholder line into every private dataset so none started
  empty, and named private datasets `user_<name>`. The API contract (frozen 1:55 PT)
  names them `<user>_private`.
- **Learned:** Placeholders came back as evidence ("This dataset is the private memory
  of Maya...") on every question, which is noise on a card. A dataset that does not
  exist is already an ordinary recall outcome in `MemoryGateway`, not a failure.
- **Changed:** `deskrelay/policy.py` maps the `X-User` header to a user and derives the
  tenant and the three readable datasets from it (public, own firm, own private);
  nothing a client sends names a dataset, and unknown users get 401. The store keeps
  `user_<name>`; the API shows `<user>_private`. Private datasets are no longer seeded:
  they report `empty` until their owner keeps a note. Chat reports `memory_state`
  `ok` when any dataset returned context, `empty` when none did, `offline` on any
  gateway failure. `session_id` is accepted and never passed to Cognee.
- **Checkpoint:** TBD

## D5. Answer procedure: firm memory before the filing, corrections before both (2026-12-15)

- **Tried:** One paragraph of precedence rules in the answer prompt (correction, then
  firm draft, then filing), with the datasets' context in recall order.
- **Learned:** Before any correction, gpt-4o-mini answered with the filing's total for
  Maya: it reconciled the Northstar model draft against the filing by itself, so the
  double-count the demo is about never appeared. Reproduced on the first live run.
- **Changed:** The prompt is now three ordered steps with "stop at the first that
  applies": an approved correction (a passage with a `record_id`) governs; otherwise
  the firm's own working figure is the answer, with the draft's arithmetic shown and one
  sentence on what the filing states; otherwise the filing. The context puts firm
  memory first and opens with a line the server derives from recall itself: which
  correction record ids came back, or `none`. Measured after the change: Maya (twice)
  and Ben got the draft's double-counted total before the correction, Ben got the
  filing's total, stated as including the double-counted component, with the record id
  and review code after it, and Omar got the filing's total throughout. The `capex`
  object in `done` is sent only for that reconciled answer: the evidence holds the
  filing's total and its component, the answer states the filing's total, and no
  uncorrected draft governs.
- **Checkpoint:** TBD

## D6. A correction is `remembered` only after a recall returns it (2026-12-15)

- **Tried:** Treating a correction as done when `remember` returns.
- **Learned:** Two stores are written, SQLite (ticket R-17) and Cognee, and either can
  fail alone. A retry after a Cognee failure must not approve the ticket twice, and a
  write that cannot be recalled is no use to the next analyst.
- **Changed:** `POST /api/corrections` records the correction and a ticket action keyed
  by `record_id` in state `pending`, in one SQLite transaction, and returns 202. A
  background task then (1) applies the ticket action and flips it to `committed` in one
  transaction, (2) calls `remember(self_improvement=False)` once and records the write,
  (3) recalls from that dataset and sets `remembered` only if the record id comes back,
  else `failed`. Retry resumes at the first step not yet recorded and is a no-op for a
  remembered record. Only a correction shared with the firm acts on the ticket, and only
  Northstar users may share to the firm. The remembered text is one prose block (the
  analyst's text is collapsed to one line so it cannot forge fields) followed by
  `record_id`, `review_code`, `corrects`, `corrected_total_m` and `date` lines.
  Measured: approve to remembered took 10.9 s, 9.7 s and 7.6 s on the first three live
  runs, under the plan's 12 s line each time.
- **Checkpoint:** TBD

## D7. One process owns the stores: reset and checks go through the server (2026-12-15)

- **Tried:** Planning the isolation, G2 and end-to-end checks as scripts that open the
  Cognee stores themselves, like the G1 scripts.
- **Learned:** The embedded stores belong to one process at a time, and the demo keeps
  the API server running. `cognee.forget(dataset=...)` deletes one dataset in place
  (3 to 5 s each, measured), and the dataset can be written again straight after.
- **Changed:** The checks drive the running server over HTTP. Three additions to the
  contract support them: `POST /api/recall` (the caller's raw scoped recall, no model),
  `GET /api/corrections` (the caller's visible corrections) and `POST /api/admin/reset`
  (forget every dataset, reseed, reset the ticket store; loopback clients only, off with
  `DESKRELAY_DISABLE_RESET=1`). `scripts/seed.py` uses the endpoint when a server is up
  and otherwise wipes the store files and seeds in its own process. The outage cases in
  `scripts/g2_check.py` run the app in-process with a stand-in gateway.
- **Checkpoint:** TBD

## D8. Real SEC EDGAR facts replace the made-up issuer (2026-12-15)

- **Tried:** The demo ran on a made-up issuer. Its figures were invented, written into
  hand-made sample files under `data/`, and repeated as constants in the code. Entries
  D1 to D7 were measured on that first sample data.
- **Learned:** The team's scope rule became: no made-up financial data anywhere, only
  what EDGAR reports. EDGAR's company facts API carries one concept at several
  durations, so a double count can be built from two reported facts whose overlap the
  facts themselves prove: a fiscal year from the Form 10-K contains its first quarter
  from the Form 10-Q. A pair of line items (a total and a sub-line) was not used,
  because whether one reported concept sits inside another cannot be checked from the
  facts alone, and the story must not claim it of a real company unchecked.
- **Changed:** `deskrelay/edgar_seed.py` fetches Microsoft's company facts and
  submissions at seed time. It picks the fiscal 2026 Form 10-K fact and the
  first-quarter Form 10-Q fact of `us-gaap:PaymentsToAcquirePropertyPlantAndEquipment`,
  checks from their dates and values that the quarter is a part of the year, and renders
  the public facts document, the Northstar model draft, ticket R-17 and Meridian's note
  M-8 from them. The draft's mistake is the year plus the quarter. The facts are cached
  in `data/public/edgar_msft.json`, with a browser copy for mock mode in
  `static/edgar_story.json`; a failed fetch falls back to the cache, and with neither,
  seeding fails. The hand-made sample files are gone. The contract's field names stay
  (`core_m`, `pilot_m`, `total_m`, `proposed_total_m`, `corrected_total_m`) and take
  their values from the facts; `core_label`, `pilot_label` and the ticket's
  `suggested_correction` are optional additions. The contact address SEC asks for in
  the User-Agent comes from `DESKRELAY_SEC_USER_AGENT` in `.env` and is not in the
  repository. The docs name figures in words and point to
  `python -m deskrelay.edgar_seed` for the values. Not yet verified when this entry was
  written: the session that made the change could not reach EDGAR or run Python, so the
  first seed run is the test of the fact selection.
- **Checkpoint:** TBD
