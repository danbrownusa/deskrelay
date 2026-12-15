# DeskRelay decision log

One entry per decision that changed the build: what we tried, what we learned, what we
changed, and the Entire checkpoint that records the session. Newest last.

A checkpoint ID is filled in once the commit carrying the change exists
(`entire checkpoint list`); until then it reads TBD.

Prior checkpoint, G1 scaffolding (MemoryGateway, Voltara sources, load/ask scripts):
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
