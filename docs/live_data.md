# Live SEC EDGAR data

Chat questions that name a real public company ("What was NVIDIA's capex last fiscal
year?", "Compare Apple's revenue and cash", "TSLA net income") are answered with figures
fetched live from SEC EDGAR. The code is `deskrelay/live.py`; the chat wiring is the
`/api/chat` handler in `deskrelay/app.py`.

**No figure is made up.** Every number comes from EDGAR's XBRL company facts. A metric
EDGAR does not report is stated as `not reported in EDGAR XBRL`, and the model is told
never to fill a gap from its own knowledge. The research firms in the demo (Northstar,
Meridian) and their analysts are fictional; the public-company data is real.

## What is fetched

| Source | URL | Cached |
| --- | --- | --- |
| Ticker list (ticker, CIK, title) | `https://www.sec.gov/files/company_tickers.json` | 24 h |
| XBRL company facts | `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json` | 1 h |
| Filing list | `https://data.sec.gov/submissions/CIK##########.json` | 1 h |

One company costs two requests, plus the ticker list once a day. Each request has a
5 s limit, the whole lookup 8 s, and it runs beside recall. A failure is cached for
60 s, so an unreachable EDGAR does not slow every chat. Requests are spaced to stay
under the SEC's ten a second.

Per company (us-gaap, USD), with the concept names used and fallbacks in this order:

- Revenue: `Revenues`, `RevenueFromContractWithCustomerExcludingAssessedTax`, `SalesRevenueNet`
- Net income: `NetIncomeLoss`
- Capex: `PaymentsToAcquirePropertyPlantAndEquipment`, `PaymentsToAcquireProductiveAssets`
- Cash: `CashAndCashEquivalentsAtCarryingValue`,
  `CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents`

For each: the latest **annual** value (form 10-K, `fp` FY, a period of about a year; the
latest fiscal year end, and for that end the value filed last) and the latest **10-Q**
value (the three-month value for the latest period end; when a 10-Q reports only a
year-to-date value, as cash-flow items usually do, that value is given and labelled as
such). Cash is the latest balance sheet value. Each figure carries its period dates,
fiscal year, form, filing date and accession number. The latest 10-K and 10-Q link to
`https://www.sec.gov/Archives/edgar/data/<CIK>/<accession>/<document>`.

A 10-Q value must be current. A registrant that stops tagging a concept in its 10-Qs
leaves its last quarter in EDGAR for good (JPM's latest 10-Q `Revenues` fact is a 2014
quarter), so a 10-Q period that ends before the latest fiscal year in the 10-K facts
begins is discarded, and that metric's 10-Q line reads `not reported in EDGAR XBRL`.
The cut is the start of that fiscal year, not its end: between a 10-K and the next
first-quarter 10-Q, a company's latest 10-Q is the third quarter of the year the 10-K
has just closed, and it is kept.

## SEC User-Agent requirement

The SEC asks every automated client to declare a `User-Agent` with a name and a contact
address, and may refuse clients that do not. Set it yourself; no address is kept in
this repository:

```
DESKRELAY_SEC_USER_AGENT="DeskRelay hackathon demo <your contact email>"
```

Put the line in `.env` (it is loaded into the environment with the other settings) or
export it. Without it the client sends the generic name `DeskRelay hackathon demo`.
`DESKRELAY_LIVE_DATA=0` turns live data off.

## Which questions use it

A company is detected from, in reading order and at most two per question:

- an upper-case ticker token (`NVDA`, `BRK-B`; a one-letter ticker needs its cashtag,
  `$F`) that is in the SEC ticker list and is not a common word or acronym
  (`CAPEX`, `IT`, `ALL`, `ARE`, `ON`, `CEO`, `GAAP`, `SEC`, `USD`, ...);
- a hand alias in any letter case (apple, nvidia, tesla, microsoft, amazon,
  google/alphabet, meta/facebook, netflix, amd, intel and other large companies);
- a capitalised word that is the first word of a large registrant's SEC title
  ("Gartner"), unless it is an everyday or finance word.

A plain lower-case word that happens to be a ticker never matches, and "Northstar",
"Meridian" and ticket ids such as `R-17` never match. When nothing is detected the chat
flow is exactly what it was: same events, same canned answers, no request to the SEC.

## A picked company (the chat body's `ticker`)

`POST /api/chat` takes an optional `ticker`: the company chosen in the front end's
picker. It counts as named even when the question names no company ("What was its capex
last year?") and ranks first of the two companies looked up.

Everything seeded for the demo story, and every correction, is about one company
(Microsoft: its filing facts, ticket R-17, the model draft, Meridian's note M-8). The
ticker scopes the answer:

- **No ticker, or `MSFT`:** nothing changes. Memory cards come first, live cards after.
- **Another listed company (`AAPL`):** memory about the story is put aside for the
  answer, the evidence and the follow-ups, whatever the question says. A recalled
  dataset goes whole when its context or one of its cards names the story (the company,
  its ticker, `R-17`, a seeded source id) or holds a correction the ledger files under
  R-17. The picked company's live cards lead, `memory_state` describes what is left
  (`empty` when nothing is), no `capex` field is sent, and no follow-up is about the
  story unless the question itself named it. A question that names Microsoft is then
  answered from Microsoft's live EDGAR card, not from the firm's ticket or correction.
- **A ticker EDGAR does not list (`ZZZZZ`):** the answer is a fixed sentence saying it is
  an unknown ticker, not found in SEC EDGAR. No company is fetched in its place, no
  model is asked and no memory is shown: the one evidence card has `live: true,
  error: true, unknown: true`, and `done.live` carries `unknown: ["ZZZZZ"]`. When the
  ticker list itself cannot be read the ticker is reported as unavailable, never unknown.

`GET /api/company?ticker=NVDA` resolves a ticker for the picker
(`{"ticker", "name", "cik", "found"}`). It needs the `X-User` header like every route
except health, users and models, and trims spaces around the ticker.

## API additions (all optional)

- `evidence.cards[]`: live cards are appended after the memory cards (they come first
  when a company other than the story's is picked, see above) with
  `dataset: "public_filings"`, `source: "Live · SEC EDGAR · NVDA"`, `snippet`, and the
  new fields `live: true`, `url`, `links: [{label, url}]`, and `text` (every figure
  and filing, which the evidence dialog shows in full). When EDGAR fails or times
  out there is one card with `live: true, error: true` and the snippet
  `Live SEC data unavailable right now (timeout/unreachable); answering from memory only.`
- `evidence.memory_state` still describes memory only.
- `done.live`: `{"companies": ["NVDA"], "source": "sec_edgar"}` when live figures were
  used (plus `unavailable: [...]` when one of two companies failed, or `unknown: [...]`
  for a picked ticker EDGAR does not list).

Live facts are the shared public layer: the same for every analyst at every firm, with
nothing private in them, and never written to a Cognee dataset. They reach the model
as extra memory cards through `wrap_memories_as_data`, so they are fenced as data and
stripped of injection markers like any recalled memory, and the system prompt gets a
short addendum only when live cards are present. When memory is empty or offline but
live facts exist, the answer comes from the live facts alone.

## Checks

```
~/deskrelay-venv/bin/python -m pytest -q tests/test_live.py   # offline, synthetic fixtures
~/deskrelay-venv/bin/python scripts/live_smoke.py             # real EDGAR: NVDA and AAPL
```
