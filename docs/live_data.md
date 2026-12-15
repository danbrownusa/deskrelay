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

## API additions (all optional)

- `evidence.cards[]`: live cards are appended after the memory cards with
  `dataset: "public_filings"`, `source: "Live · SEC EDGAR · NVDA"`, `snippet`, and the
  new fields `live: true`, `url`, `links: [{label, url}]`, and `text` (every figure
  and filing, which the evidence dialog shows in full). When EDGAR fails or times
  out there is one card with `live: true, error: true` and the snippet
  `Live SEC data unavailable right now (timeout/unreachable); answering from memory only.`
- `evidence.memory_state` still describes memory only.
- `done.live`: `{"companies": ["NVDA"], "source": "sec_edgar"}` when live figures were
  used (plus `unavailable: [...]` when one of two companies failed).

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
