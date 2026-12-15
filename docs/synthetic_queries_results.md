# DeskRelay synthetic query results

`scripts/synthetic_queries.py` asked the running app analyst questions and checked each
answer against values it computed itself from SEC EDGAR (companyfacts and submissions).

- Run: 2026-12-15 17:32:29 CST
- Server: http://127.0.0.1:8010 as `maya`, 4 chats in parallel
- Questions: 30 across 14 tickers
- Result: **30 PASS, 0 FAIL, 0 ERROR (pass rate 100%)**
- Figure tolerance: 1.0%

PASS needs all three: a live SEC EDGAR evidence card, an sec.gov URL, and the expected
figure(s) or filing date in the answer text. ERROR means no answer could be judged.

## Summary by category

| Category | Questions | PASS | FAIL | ERROR | Pass rate | Median latency (s) |
|---|---|---|---|---|---|---|
| annual_revenue | 6 | 6 | 0 | 0 | 100% | 2.9 |
| quarterly_revenue | 6 | 6 | 0 | 0 | 100% | 3.6 |
| net_income | 6 | 6 | 0 | 0 | 100% | 2.7 |
| capex | 6 | 6 | 0 | 0 | 100% | 2.6 |
| cash | 6 | 6 | 0 | 0 | 100% | 2.5 |
| **all** | 30 | 30 | 0 | 0 | 100% | |

## Timings

- Whole run: 43.0s (EDGAR expected values 8.7s, 29 EDGAR requests, 0 from cache; chats 34.3s)
- Full answer latency: min 2.0s, median 2.8s, p90 14.4s, max 16.1s
- Evidence cards: min 0.7s, median 1.4s, p90 13.3s, max 14.3s
- First token: min 1.5s, median 2.0s, p90 13.8s, max 15.0s

## Every question

| # | Category | Question | Result | Latency (s) | Expected (EDGAR) | Found in answer | Live card | sec.gov URL |
|---|---|---|---|---|---|---|---|---|
| 1 | annual_revenue | What was Apple's annual revenue in its latest fiscal year? | PASS | 3.3 | AAPL $478.83B | AAPL $478.83 billion = $478.83B | yes | yes |
| 2 | annual_revenue | What was NVDA's total revenue last fiscal year? | PASS | 2.6 | NVDA $215.94B | NVDA $215.94B = $215.94B | yes | yes |
| 3 | annual_revenue | How much revenue did Walmart report for its most recent fiscal year? | PASS | 2.9 | WMT $713.16B | WMT $713.16 billion = $713.16B | yes | yes |
| 4 | annual_revenue | What is Coca-Cola's latest annual revenue? | PASS | 4.1 | KO $47.94B | KO $47.94 billion = $47.94B | yes | yes |
| 5 | annual_revenue | What was ORCL's revenue for the last full fiscal year? | PASS | 2.9 | ORCL $67.36B | ORCL $67.36B = $67.36B | yes | yes |
| 6 | annual_revenue | How much annual revenue did Netflix generate in its most recent fiscal year? | PASS | 3.0 | NFLX $45.18B | NFLX $45.18B = $45.18B | yes | yes |
| 7 | quarterly_revenue | What was Microsoft's revenue in the quarter covered by its most recent 10-Q? | PASS | 3.7 | MSFT $92.28B | MSFT $92.28B = $92.28B | yes | yes |
| 8 | quarterly_revenue | What was AMD's quarterly revenue in its latest 10-Q? | PASS | 3.3 | AMD $13.38B | AMD $13.38 billion = $13.38B | yes | yes |
| 9 | quarterly_revenue | How much revenue did Meta report for the quarter in its latest 10-Q filing? | PASS | 2.5 | META $64.60B | META $64.60 billion = $64.60B | yes | yes |
| 10 | quarterly_revenue | What was Alphabet's quarterly revenue in its most recent 10-Q? | PASS | 3.6 | GOOGL $127.58B | GOOGL $127.58 billion = $127.58B | yes | yes |
| 11 | quarterly_revenue | What was TSLA's revenue for the three months reported in its last 10-Q? | PASS | 16.1 | TSLA $28.05B | TSLA $28.05 billion = $28.05B | yes | yes |
| 12 | quarterly_revenue | How much revenue did Intel bring in during the quarter of its latest 10-Q? | PASS | 15.5 | INTC $16.51B | INTC $16.51 billion = $16.51B | yes | yes |
| 13 | net_income | What was AAPL's net income last fiscal year? | PASS | 15.4 | AAPL $132.18B | AAPL $132.18B = $132.18B | yes | yes |
| 14 | net_income | What was JPMorgan Chase's net income for its latest fiscal year? | PASS | 14.4 | JPM $57.05B | JPM $57.05B = $57.05B | yes | yes |
| 15 | net_income | How much net income did Alphabet earn in its most recent fiscal year? | PASS | 2.3 | GOOGL $132.17B | GOOGL $132.17B = $132.17B | yes | yes |
| 16 | net_income | What was Meta's annual net income in the latest fiscal year? | PASS | 2.6 | META $60.46B | META $60.46B = $60.46B | yes | yes |
| 17 | net_income | What was KO's net income for the most recent full fiscal year? | PASS | 2.7 | KO $13.11B | KO $13.11B = $13.11B | yes | yes |
| 18 | net_income | What was Intel's net income or loss last fiscal year? | PASS | 2.8 | INTC -$267.00M | INTC $267.00 million = $267.00M | yes | yes |
| 19 | capex | What was NVIDIA's capex last fiscal year? | PASS | 2.7 | NVDA $6.04B | NVDA $6.04B = $6.04B | yes | yes |
| 20 | capex | How much did Amazon spend on capital expenditures in its latest fiscal year? | PASS | 2.5 | AMZN $131.82B | AMZN $131.82 billion = $131.82B | yes | yes |
| 21 | capex | What was MSFT's capital expenditure in the most recent fiscal year? | PASS | 2.6 | MSFT $115.95B | MSFT $115,948 million = $115.95B | yes | yes |
| 22 | capex | What was Tesla's capex for its last full fiscal year? | PASS | 2.7 | TSLA $8.53B | TSLA $8.53B = $8.53B | yes | yes |
| 23 | capex | How much capex did Walmart report in its latest fiscal year? | PASS | 2.2 | WMT $26.64B | WMT $26.64B = $26.64B | yes | yes |
| 24 | capex | What were Oracle's capital expenditures last fiscal year? | PASS | 2.8 | ORCL $55.66B | ORCL $55.66B = $55.66B | yes | yes |
| 25 | cash | How much cash does Apple hold? | PASS | 2.4 | AAPL $36.30B | AAPL $36.30B = $36.30B | yes | yes |
| 26 | cash | How much cash and cash equivalents does GOOGL have on its balance sheet? | PASS | 2.9 | GOOGL $56.33B | GOOGL $56.33B = $56.33B | yes | yes |
| 27 | cash | What is NVIDIA's cash and cash equivalents balance? | PASS | 2.7 | NVDA $29.09B | NVDA $29.09B = $29.09B | yes | yes |
| 28 | cash | How much cash does Netflix have? | PASS | 2.0 | NFLX $8.19B | NFLX $8.19B = $8.19B | yes | yes |
| 29 | cash | What is AMD's latest cash and cash equivalents figure? | PASS | 2.7 | AMD $7.40B | AMD $7.40B = $7.40B | yes | yes |
| 30 | cash | How much cash and cash equivalents does Coca-Cola hold? | PASS | 2.1 | KO $13.45B | KO $13.45 billion = $13.45B | yes | yes |

## Failures and errors

None.

## Expected values and where they came from

Latest annual is the latest ~1 year period in a 10-K, latest quarterly the latest
~3 month period in a 10-Q, cash the latest balance in a 10-K or 10-Q. Across fallback
concepts the latest period end wins.

| Ticker | Metric | Value | Source fact or filing |
|---|---|---|---|
| AAPL | annual revenue | $478.83B | RevenueFromContractWithCustomerExcludingAssessedTax, 2025-09-28 to 2026-09-26, 10-K 0000320193-26-000026 filed 2026-11-03 |
| AAPL | quarterly revenue | $109.42B | RevenueFromContractWithCustomerExcludingAssessedTax, 2026-03-29 to 2026-06-27, 10-Q 0000320193-26-000020 filed 2026-07-31 |
| AAPL | annual net income | $132.18B | NetIncomeLoss, 2025-09-28 to 2026-09-26, 10-K 0000320193-26-000026 filed 2026-11-03 |
| AAPL | annual capex | $9.04B | PaymentsToAcquirePropertyPlantAndEquipment, 2025-09-28 to 2026-09-26, 10-K 0000320193-26-000026 filed 2026-11-03 |
| AAPL | cash and cash equivalents | $36.30B | CashAndCashEquivalentsAtCarryingValue, as of 2026-09-26, 10-K 0000320193-26-000026 filed 2026-11-03 |
| AAPL | latest 10-K filing date | 2026-11-03 | 10-K 0000320193-26-000026 filed 2026-11-03 (submissions.recent) |
| AAPL | latest 10-Q filing date | 2026-07-31 | 10-Q 0000320193-26-000020 filed 2026-07-31 (submissions.recent) |
| AMD | annual revenue | $34.64B | RevenueFromContractWithCustomerExcludingAssessedTax, 2024-12-29 to 2025-12-27, 10-K 0000002488-26-000018 filed 2026-02-04 |
| AMD | quarterly revenue | $13.38B | RevenueFromContractWithCustomerExcludingAssessedTax, 2026-06-28 to 2026-09-26, 10-Q 0000002488-26-000191 filed 2026-11-04 |
| AMD | annual net income | $4.33B | NetIncomeLoss, 2024-12-29 to 2025-12-27, 10-K 0000002488-26-000018 filed 2026-02-04 |
| AMD | annual capex | $974.00M | PaymentsToAcquirePropertyPlantAndEquipment, 2024-12-29 to 2025-12-27, 10-K 0000002488-26-000018 filed 2026-02-04 |
| AMD | cash and cash equivalents | $7.40B | CashAndCashEquivalentsAtCarryingValue, as of 2026-09-26, 10-Q 0000002488-26-000191 filed 2026-11-04 |
| AMD | latest 10-K filing date | 2026-02-04 | 10-K 0000002488-26-000018 filed 2026-02-04 (submissions.recent) |
| AMD | latest 10-Q filing date | 2026-11-04 | 10-Q 0000002488-26-000191 filed 2026-11-04 (submissions.recent) |
| AMZN | annual revenue | $716.92B | RevenueFromContractWithCustomerExcludingAssessedTax, 2025-01-01 to 2025-12-31, 10-K 0001018724-26-000004 filed 2026-02-06 |
| AMZN | quarterly revenue | $201.94B | RevenueFromContractWithCustomerExcludingAssessedTax, 2026-07-01 to 2026-09-30, 10-Q 0001018724-26-000040 filed 2026-10-30 |
| AMZN | annual net income | $77.67B | NetIncomeLoss, 2025-01-01 to 2025-12-31, 10-K 0001018724-26-000004 filed 2026-02-06 |
| AMZN | annual capex | $131.82B | PaymentsToAcquireProductiveAssets, 2025-01-01 to 2025-12-31, 10-K 0001018724-26-000004 filed 2026-02-06 |
| AMZN | cash and cash equivalents | $55.78B | CashAndCashEquivalentsAtCarryingValue, as of 2026-09-30, 10-Q 0001018724-26-000040 filed 2026-10-30 |
| AMZN | latest 10-K filing date | 2026-02-06 | 10-K 0001018724-26-000004 filed 2026-02-06 (submissions.recent) |
| AMZN | latest 10-Q filing date | 2026-10-30 | 10-Q 0001018724-26-000040 filed 2026-10-30 (submissions.recent) |
| GOOGL | annual revenue | $402.84B | Revenues, 2025-01-01 to 2025-12-31, 10-K 0001652044-26-000018 filed 2026-02-05 |
| GOOGL | quarterly revenue | $127.58B | Revenues, 2026-07-01 to 2026-09-30, 10-Q 0001652044-26-000084 filed 2026-10-29 |
| GOOGL | annual net income | $132.17B | NetIncomeLoss, 2025-01-01 to 2025-12-31, 10-K 0001652044-26-000018 filed 2026-02-05 |
| GOOGL | annual capex | $91.45B | PaymentsToAcquirePropertyPlantAndEquipment, 2025-01-01 to 2025-12-31, 10-K 0001652044-26-000018 filed 2026-02-05 |
| GOOGL | cash and cash equivalents | $56.33B | CashAndCashEquivalentsAtCarryingValue, as of 2026-09-30, 10-Q 0001652044-26-000084 filed 2026-10-29 |
| GOOGL | latest 10-K filing date | 2026-02-05 | 10-K 0001652044-26-000018 filed 2026-02-05 (submissions.recent) |
| GOOGL | latest 10-Q filing date | 2026-10-29 | 10-Q 0001652044-26-000084 filed 2026-10-29 (submissions.recent) |
| INTC | annual revenue | $52.85B | RevenueFromContractWithCustomerExcludingAssessedTax, 2024-12-29 to 2025-12-27, 10-K 0000050863-26-000011 filed 2026-01-23 |
| INTC | quarterly revenue | $16.51B | RevenueFromContractWithCustomerExcludingAssessedTax, 2026-06-28 to 2026-09-26, 10-Q 0000050863-26-000191 filed 2026-10-30 |
| INTC | annual net income | -$267.00M | NetIncomeLoss, 2024-12-29 to 2025-12-27, 10-K 0000050863-26-000011 filed 2026-01-23 |
| INTC | annual capex | $14.65B | PaymentsToAcquirePropertyPlantAndEquipment, 2024-12-29 to 2025-12-27, 10-K 0000050863-26-000011 filed 2026-01-23 |
| INTC | cash and cash equivalents | $21.85B | CashAndCashEquivalentsAtCarryingValue, as of 2026-09-26, 10-Q 0000050863-26-000191 filed 2026-10-30 |
| INTC | latest 10-K filing date | 2026-01-23 | 10-K 0000050863-26-000011 filed 2026-01-23 (submissions.recent) |
| INTC | latest 10-Q filing date | 2026-10-30 | 10-Q 0000050863-26-000191 filed 2026-10-30 (submissions.recent) |
| JPM | annual revenue | $182.45B | Revenues, 2025-01-01 to 2025-12-31, 10-K 0001628280-26-008131 filed 2026-02-13 |
| JPM | quarterly revenue | $24.25B | Revenues, 2014-07-01 to 2014-09-30, 10-Q 0000019617-14-000451 filed 2014-11-03 |
| JPM | annual net income | $57.05B | NetIncomeLoss, 2025-01-01 to 2025-12-31, 10-K 0001628280-26-008131 filed 2026-02-13 |
| JPM | annual capex | not reported | |
| JPM | cash and cash equivalents | $278.79B | CashAndCashEquivalentsAtCarryingValue, as of 2018-12-31, 10-K 0000019617-19-000054 filed 2019-02-26 |
| JPM | latest 10-K filing date | 2026-02-13 | 10-K 0001628280-26-008131 filed 2026-02-13 (submissions.recent) |
| JPM | latest 10-Q filing date | 2026-11-03 | 10-Q 0001628280-26-069523 filed 2026-11-03 (submissions.recent) |
| KO | annual revenue | $47.94B | Revenues, 2025-01-01 to 2025-12-31, 10-K 0001628280-26-010047 filed 2026-02-20 |
| KO | quarterly revenue | $13.38B | Revenues, 2026-07-04 to 2026-10-02, 10-Q 0001628280-26-067844 filed 2026-10-28 |
| KO | annual net income | $13.11B | NetIncomeLoss, 2025-01-01 to 2025-12-31, 10-K 0001628280-26-010047 filed 2026-02-20 |
| KO | annual capex | $2.11B | PaymentsToAcquirePropertyPlantAndEquipment, 2025-01-01 to 2025-12-31, 10-K 0001628280-26-010047 filed 2026-02-20 |
| KO | cash and cash equivalents | $13.45B | CashAndCashEquivalentsAtCarryingValue, as of 2026-10-02, 10-Q 0001628280-26-067844 filed 2026-10-28 |
| KO | latest 10-K filing date | 2026-02-20 | 10-K 0001628280-26-010047 filed 2026-02-20 (submissions.recent) |
| KO | latest 10-Q filing date | 2026-10-28 | 10-Q 0001628280-26-067844 filed 2026-10-28 (submissions.recent) |
| META | annual revenue | $200.97B | RevenueFromContractWithCustomerExcludingAssessedTax, 2025-01-01 to 2025-12-31, 10-K 0001628280-26-003942 filed 2026-01-29 |
| META | quarterly revenue | $64.60B | RevenueFromContractWithCustomerExcludingAssessedTax, 2026-07-01 to 2026-09-30, 10-Q 0001628280-26-066773 filed 2026-10-22 |
| META | annual net income | $60.46B | NetIncomeLoss, 2025-01-01 to 2025-12-31, 10-K 0001628280-26-003942 filed 2026-01-29 |
| META | annual capex | $69.69B | PaymentsToAcquirePropertyPlantAndEquipment, 2025-01-01 to 2025-12-31, 10-K 0001628280-26-003942 filed 2026-01-29 |
| META | cash and cash equivalents | $11.22B | CashAndCashEquivalentsAtCarryingValue, as of 2026-09-30, 10-Q 0001628280-26-066773 filed 2026-10-22 |
| META | latest 10-K filing date | 2026-01-29 | 10-K 0001628280-26-003942 filed 2026-01-29 (submissions.recent) |
| META | latest 10-Q filing date | 2026-10-22 | 10-Q 0001628280-26-066773 filed 2026-10-22 (submissions.recent) |
| MSFT | annual revenue | $331.84B | RevenueFromContractWithCustomerExcludingAssessedTax, 2025-07-01 to 2026-06-30, 10-K 0001193125-26-323660 filed 2026-07-29 |
| MSFT | quarterly revenue | $92.28B | RevenueFromContractWithCustomerExcludingAssessedTax, 2026-07-01 to 2026-09-30, 10-Q 0001193125-26-436133 filed 2026-10-28 |
| MSFT | annual net income | $133.75B | NetIncomeLoss, 2025-07-01 to 2026-06-30, 10-K 0001193125-26-323660 filed 2026-07-29 |
| MSFT | annual capex | $115.95B | PaymentsToAcquirePropertyPlantAndEquipment, 2025-07-01 to 2026-06-30, 10-K 0001193125-26-323660 filed 2026-07-29 |
| MSFT | cash and cash equivalents | $20.28B | CashAndCashEquivalentsAtCarryingValue, as of 2026-09-30, 10-Q 0001193125-26-436133 filed 2026-10-28 |
| MSFT | latest 10-K filing date | 2026-07-29 | 10-K 0001193125-26-323660 filed 2026-07-29 (submissions.recent) |
| MSFT | latest 10-Q filing date | 2026-10-28 | 10-Q 0001193125-26-436133 filed 2026-10-28 (submissions.recent) |
| NFLX | annual revenue | $45.18B | Revenues, 2025-01-01 to 2025-12-31, 10-K 0001065280-26-000034 filed 2026-01-23 |
| NFLX | quarterly revenue | $12.87B | Revenues, 2026-07-01 to 2026-09-30, 10-Q 0001065280-26-000291 filed 2026-10-21 |
| NFLX | annual net income | $10.98B | NetIncomeLoss, 2025-01-01 to 2025-12-31, 10-K 0001065280-26-000034 filed 2026-01-23 |
| NFLX | annual capex | $688.22M | PaymentsToAcquirePropertyPlantAndEquipment, 2025-01-01 to 2025-12-31, 10-K 0001065280-26-000034 filed 2026-01-23 |
| NFLX | cash and cash equivalents | $8.19B | CashAndCashEquivalentsAtCarryingValue, as of 2026-09-30, 10-Q 0001065280-26-000291 filed 2026-10-21 |
| NFLX | latest 10-K filing date | 2026-01-23 | 10-K 0001065280-26-000034 filed 2026-01-23 (submissions.recent) |
| NFLX | latest 10-Q filing date | 2026-10-21 | 10-Q 0001065280-26-000291 filed 2026-10-21 (submissions.recent) |
| NVDA | annual revenue | $215.94B | Revenues, 2025-01-27 to 2026-01-25, 10-K 0001045810-26-000021 filed 2026-02-25 |
| NVDA | quarterly revenue | $115.84B | Revenues, 2026-07-27 to 2026-10-25, 10-Q 0001045810-26-000101 filed 2026-12-09 |
| NVDA | annual net income | $120.07B | NetIncomeLoss, 2025-01-27 to 2026-01-25, 10-K 0001045810-26-000021 filed 2026-02-25 |
| NVDA | annual capex | $6.04B | PaymentsToAcquireProductiveAssets, 2025-01-27 to 2026-01-25, 10-K 0001045810-26-000021 filed 2026-02-25 |
| NVDA | cash and cash equivalents | $29.09B | CashAndCashEquivalentsAtCarryingValue, as of 2026-10-25, 10-Q 0001045810-26-000101 filed 2026-12-09 |
| NVDA | latest 10-K filing date | 2026-02-25 | 10-K 0001045810-26-000021 filed 2026-02-25 (submissions.recent) |
| NVDA | latest 10-Q filing date | 2026-12-09 | 10-Q 0001045810-26-000101 filed 2026-12-09 (submissions.recent) |
| ORCL | annual revenue | $67.36B | Revenues, 2025-06-01 to 2026-05-31, 10-K 0001193125-26-277521 filed 2026-06-22 |
| ORCL | quarterly revenue | $22.09B | RevenueFromContractWithCustomerExcludingAssessedTax, 2026-09-01 to 2026-11-30, 10-Q 0001193125-26-497485 filed 2026-12-15 |
| ORCL | annual net income | $17.09B | NetIncomeLoss, 2025-06-01 to 2026-05-31, 10-K 0001193125-26-277521 filed 2026-06-22 |
| ORCL | annual capex | $55.66B | PaymentsToAcquirePropertyPlantAndEquipment, 2025-06-01 to 2026-05-31, 10-K 0001193125-26-277521 filed 2026-06-22 |
| ORCL | cash and cash equivalents | $33.88B | CashAndCashEquivalentsAtCarryingValue, as of 2026-11-30, 10-Q 0001193125-26-497485 filed 2026-12-15 |
| ORCL | latest 10-K filing date | 2026-06-22 | 10-K 0001193125-26-277521 filed 2026-06-22 (submissions.recent) |
| ORCL | latest 10-Q filing date | 2026-12-15 | 10-Q 0001193125-26-497485 filed 2026-12-15 (submissions.recent) |
| TSLA | annual revenue | $94.83B | Revenues, 2025-01-01 to 2025-12-31, 10-K 0001628280-26-003952 filed 2026-01-29 |
| TSLA | quarterly revenue | $28.05B | Revenues, 2026-07-01 to 2026-09-30, 10-Q 0001628280-26-066775 filed 2026-10-22 |
| TSLA | annual net income | $3.79B | NetIncomeLoss, 2025-01-01 to 2025-12-31, 10-K 0001628280-26-003952 filed 2026-01-29 |
| TSLA | annual capex | $8.53B | PaymentsToAcquirePropertyPlantAndEquipment, 2025-01-01 to 2025-12-31, 10-K 0001628280-26-003952 filed 2026-01-29 |
| TSLA | cash and cash equivalents | $17.85B | CashAndCashEquivalentsAtCarryingValue, as of 2026-09-30, 10-Q 0001628280-26-066775 filed 2026-10-22 |
| TSLA | latest 10-K filing date | 2026-01-29 | 10-K 0001628280-26-003952 filed 2026-01-29 (submissions.recent) |
| TSLA | latest 10-Q filing date | 2026-10-22 | 10-Q 0001628280-26-066775 filed 2026-10-22 (submissions.recent) |
| WMT | annual revenue | $713.16B | Revenues, 2025-02-01 to 2026-01-31, 10-K 0000104169-26-000055 filed 2026-03-13 |
| WMT | quarterly revenue | $188.84B | Revenues, 2026-08-01 to 2026-10-31, 10-Q 0000104169-26-000174 filed 2026-11-30 |
| WMT | annual net income | $21.89B | NetIncomeLoss, 2025-02-01 to 2026-01-31, 10-K 0000104169-26-000055 filed 2026-03-13 |
| WMT | annual capex | $26.64B | PaymentsToAcquirePropertyPlantAndEquipment, 2025-02-01 to 2026-01-31, 10-K 0000104169-26-000055 filed 2026-03-13 |
| WMT | cash and cash equivalents | $13.43B | CashAndCashEquivalentsAtCarryingValue, as of 2026-10-31, 10-Q 0000104169-26-000174 filed 2026-11-30 |
| WMT | latest 10-K filing date | 2026-03-13 | 10-K 0000104169-26-000055 filed 2026-03-13 (submissions.recent) |
| WMT | latest 10-Q filing date | 2026-11-30 | 10-Q 0000104169-26-000174 filed 2026-11-30 (submissions.recent) |
