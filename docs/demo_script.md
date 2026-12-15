# DeskRelay demo script (3:00)

One presenter, one browser window, one terminal with two tabs. Control names follow the
chosen mockup (`docs/ui/mockup.png`); the real UI is still being built, so confirm each
name in rehearsal. Endpoints and statuses follow the frozen API contract.

## Text to paste

Load these into a text expander or a scratch file. Do not type them live.

- **Question** (Ben twice, Omar once):
  `What was Microsoft's total capex in FY2026, and does it include the first quarter?`
  The sample-prompt chip in the UI asks the short form:
  `What was Microsoft's total capex in FY2026?`
- **Maya's message** (per the mockup):
  `The Form 10-K total already includes the first quarter. Why does the model add the first quarter again?`
- **Correction text**: do not type it. The ticket's correction box comes pre-filled
  with it (the ticket's `suggested_correction`), real figures included. The same text
  is the `correction_text` field printed by the command below.

## Figures to say

Every figure is a real XBRL fact from SEC EDGAR, so this script names the figures in
words. Before rehearsal, print the story and copy three values onto your cue card:

```bash
~/deskrelay-venv/bin/python -m deskrelay.edgar_seed --offline
```

| Cue in the script | Field in the output | What it is |
|---|---|---|
| **[total]** | `total_m` | Microsoft's fiscal 2026 capital expenditure, from the Form 10-K |
| **[first quarter]** | `component_m` | The first-quarter figure from the Form 10-Q, already inside the total |
| **[double count]** | `wrong_m` | The model draft's sum: the total with the first quarter added again |

The values are in $ millions. Say them as the output gives them; never from memory.

## Before you start

1. Stop the server. Restore the baseline snapshot of the memory store
   (`DESKRELAY_DATA_DIR`, default `./data_store`) and of the mock Jira SQLite file,
   taken before any correction was shared. `scripts/seed.py` builds that baseline: it
   fetches Microsoft's facts from SEC EDGAR (set `DESKRELAY_SEC_USER_AGENT` in `.env`) and
   falls back to the cache in `data/public/edgar_msft.json` when EDGAR cannot be
   reached. Confirm that file exists, so a venue network failure cannot block a reseed.
2. `.env` is present at the repo root with mode 600. In the shell that starts the
   server, run `unset OPENAI_API_KEY ANTHROPIC_API_KEY`. Never open `.env` on screen.
3. Memory check, with the server still stopped:
   `~/deskrelay-venv/bin/python scripts/g1_ask.py 2>&1 | tee logs/g1_ask_predemo.log`.
   It adds nothing to memory. The answer must state the Form 10-K total and the
   first-quarter figure. Keep this log open for the fallback. Run the full
   `scripts/g1_proof.sh` instead only if the store was rebuilt.
4. Start the server:
   `~/deskrelay-venv/bin/python -m uvicorn deskrelay.app:app --host 127.0.0.1 --port 8000`
5. Health: `curl -s http://127.0.0.1:8000/api/health` returns
   `{"status":"ok","memory":"ok"}`.
6. Ticket is at baseline:
   `curl -s -H 'X-User: maya' http://127.0.0.1:8000/api/tickets/R-17` shows
   `"status":"open"`, a `proposed_total_m` equal to `wrong_m` (the double count) and no
   `corrected_total_m`.
7. Warm the process: ask the question once as Ben, then reload the page. A cold first
   recall measured 5.3 s, a warm one about 0.6 s. Recall writes nothing to memory.
8. Browser: zoom 125%, app at http://127.0.0.1:8000/, persona **Ben @ Northstar**,
   empty chat, other tabs closed, notifications off.
9. Terminal tab 1: the decision checkpoint is already printed and scrolled to the
   decision: `entire checkpoint explain <D3 checkpoint id> --full`. Take the ID from
   `docs/decisions.md`; if it still reads TBD, find it with `entire checkpoint list`
   or `entire search "only_context" --compact`.
10. Terminal tab 2: this command is typed and not yet run:
    `~/deskrelay-venv/bin/python scripts/isolation_check.py`.
    In rehearsal, save one run to `logs/isolation_check_rehearsal.log` and time it.
    If the script opens the memory store itself instead of calling the running app,
    run it with the server stopped and show the saved output in the demo, saying it
    was recorded earlier.

## Script

| Time | Persona / screen | Click or type | Say |
|---|---|---|---|
| 0:00 to 0:12 | App, Ben @ Northstar, empty chat | Nothing. Point at the persona switcher and the tenant badge (top right, per the mockup). | "Analysts at the same firm keep rediscovering the same mistake. DeskRelay is a company brain: one analyst's correction becomes firm memory, and a rival firm never sees it." |
| 0:12 to 0:38 | Ben @ Northstar | 1. Click "Ask Research Agent...". 2. Paste the question. 3. Click send. 4. Point at the Evidence cards, then at Ticket status R-17. Expect: evidence from `public_filings` and the R-17 ticket; no correction card; R-17 open with the double count as its proposed total. | "Ben at Northstar asks about Microsoft's fiscal 2026 capex. The answer comes from Cognee memory, and the figures are real: they come from SEC EDGAR. The Form 10-K says **[total]**, and that includes the first quarter's **[first quarter]**. But ticket R-17 still carries the model draft's **[double count]**, and the firm's brain holds no warning about it." |
| 0:38 to 1:10 | Maya @ Northstar | 1. Persona switcher, choose "Maya @ Northstar". 2. Paste Maya's message, send. 3. Wait for the Capex reconciliation card (the double count to the Form 10-K total) and the "New to Northstar: not in firm memory" badge. 4. Click "Share with firm". Expect: `POST /api/corrections` with `share=org` returns 202; status reads Indexing. | "Maya spots it: the draft counted the first quarter twice. The agent flags this as new to Northstar, not yet in firm memory. She corrects R-17 to **[total]** and shares it with the firm. That writes to Northstar's private dataset in Cognee. It is indexing now." |
| 1:10 to 1:42 | Terminal tab 1, Entire checkpoint | 1. Switch to terminal tab 1. 2. Point at the tried, learned and changed lines for decision D3. | "While Cognee indexes, here is how we built this. Entire links every coding-agent session to its commit. This checkpoint is one decision. We tried letting Cognee write the answer across all datasets. We learned that one missing dataset fails the whole call, and shared session history could cross tenants. So recall now returns context only, one call per dataset, and the chat model answers." |
| 1:42 to 2:12 | Ben @ Northstar, fresh session | 1. Back to the browser; the correction status reads Remembered. 2. Persona switcher, choose "Ben @ Northstar". 3. Start a new chat (reload the page if there is no new-chat control). 4. Paste the question, send. 5. Point at the evidence card from `northstar_brain`, then at Ticket status. Expect: the Form 10-K total, stated as including the first quarter; a card with Maya's correction; R-17's corrected total equal to the Form 10-K total. | "The correction is remembered. Now Ben, in a fresh conversation, asks the same question. **[total]**, including the first quarter, and this time the evidence includes Maya's correction from the Northstar brain, and R-17 shows the corrected total. Nothing from Maya's chat was in his context. It came from memory." |
| 2:12 to 2:38 | Omar @ Meridian | 1. Terminal tab 2: press Enter on the isolation command so it runs in the background of this segment. 2. Browser: persona switcher, choose "Omar @ Meridian". 3. New chat, paste the question, send. 4. Point at the tenant badge, then at the Evidence cards. Expect: cards from `public_filings` and `meridian_brain` only; no correction; no R-17. | "Omar works at Meridian, a competitor. Same question, same public filing. He gets the filing's numbers, but no Northstar correction and no R-17. His evidence comes only from public filings and Meridian's own brain." |
| 2:38 to 2:52 | Terminal tab 2, isolation check | Switch to terminal tab 2. Point at the PASS line printed by `scripts/isolation_check.py`. | "We don't just claim isolation. This script asks as each persona and checks what came back. Isolation: pass." |
| 2:52 to 3:00 | App, Ben's answer or the PASS line | Nothing. | "One analyst caught the mistake once. Her whole firm benefits. Their competitor never sees it. That's DeskRelay." |

Segment lengths: 12, 26, 32, 32, 30, 26, 14 and 8 seconds, 180 in total. The Entire
segment is the buffer: a short live `remember` measured 4 to 7 s, and that segment
gives it 32 s.

## If the network is slow

Decide before you start where you can. Say what is live and what is not; never fake an
answer.

- **Slow before the demo.** If the warm-up question takes more than about 5 s, or a
  rehearsal share takes more than 25 s to reach Remembered, start from the snapshot
  taken after Maya shared. In Maya's segment show the correction and its Remembered
  status without clicking "Share with firm", and say: "I approved this correction
  before we started, because the network here is slow. Everything Ben sees next is
  still recalled live from Cognee."
- **Still Indexing at 1:42.** Do Omar's segment first, then come back to Ben. Omar's
  query does not wait for Northstar's write: locks are per dataset, and a
  `meridian_brain` recall measured 0.6 s during a 7.2 s write to `northstar_brain`.
  Say: "While Northstar's memory finishes indexing, here is the competitor's view."
- **Status reads failed.** Click Retry. The retry endpoint is idempotent and never
  duplicates the ticket action. Keep talking through the Entire segment.
- **The answer streams slowly.** Evidence cards render from recall before the answer
  finishes. Talk through the cards while the tokens arrive.
- **"Memory offline" appears.** Say so: "Memory is offline, and the app says so
  instead of guessing." Then show `logs/g1_ask_predemo.log` (or the newest
  `logs/g1_ask_*.log` from the restart proof): the recalled context per dataset, the
  answer and the timings. Say: "This is the same question, answered from the same
  memory by a fresh process earlier today."
- **EDGAR cannot be reached during a reseed.** `scripts/seed.py` falls back to the
  cached facts in `data/public/edgar_msft.json`. They are the same EDGAR facts, fetched
  earlier; the public document states the day they were retrieved. Say so if asked.
- **No network at all.** Show the restart-proof log, the saved isolation output
  (`logs/isolation_check_rehearsal.log`, stated as recorded earlier) and the Entire
  checkpoint, which is already on screen in terminal tab 1.
- **Running long.** Cut in this order: the live isolation run (point at the saved PASS
  output), then the Entire segment down to two sentences. Never cut Ben's fresh
  session or Omar.

Rules that hold in every fallback: a pre-approved correction is called pre-approved; a
recorded log is called recorded; the "Memory offline" state is shown as it is; no
answer is ever typed by hand or shown from a screenshot as if it were live.

## Measured numbers to quote

From the G1 run on 2026-12-15 (OpenAI, one laptop):

- Recall of two datasets in a warm process: about 0.6 s. Cold process: 5.3 s.
- Answer from recalled context: 1.5 s.
- Live `remember` of a short note: 4 to 7 s.
- Fresh process, start to exit, for the restart proof ask: 15.8 s.

Replace these with the rehearsal numbers from the demo machine and venue network
before presenting.
