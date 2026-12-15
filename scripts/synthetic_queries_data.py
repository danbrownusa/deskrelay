"""Question set for ``scripts/synthetic_queries.py``.

There are no financial figures in this file. Every expected value is computed at run
time from SEC EDGAR (companyfacts + submissions) by the harness itself.

Each question is ``(category, metric, tickers, text)``:

* ``category`` groups the report (annual_revenue, quarterly_revenue, net_income, capex,
  cash, filing_date, compare).
* ``metric`` is what the harness computes from EDGAR for every ticker listed:
  revenue_annual, revenue_quarterly, net_income_annual, capex_annual, cash,
  filing_10k, filing_10q.
* ``tickers`` are the real companies the answer must cover (two for a comparison).
"""

from __future__ import annotations

COMPANIES = {
    "AAPL": "Apple",
    "NVDA": "NVIDIA",
    "MSFT": "Microsoft",
    "TSLA": "Tesla",
    "AMZN": "Amazon",
    "GOOGL": "Alphabet",
    "META": "Meta Platforms",
    "NFLX": "Netflix",
    "AMD": "Advanced Micro Devices",
    "INTC": "Intel",
    "ORCL": "Oracle",
    "JPM": "JPMorgan Chase",
    "KO": "Coca-Cola",
    "WMT": "Walmart",
}

QUESTIONS = [
    # -- annual revenue: latest 10-K, ~1 year duration ---------------------------------
    ("annual_revenue", "revenue_annual", ("AAPL",),
     "What was Apple's annual revenue in its latest fiscal year?"),
    ("annual_revenue", "revenue_annual", ("NVDA",),
     "What was NVDA's total revenue last fiscal year?"),
    ("annual_revenue", "revenue_annual", ("WMT",),
     "How much revenue did Walmart report for its most recent fiscal year?"),
    ("annual_revenue", "revenue_annual", ("KO",),
     "What is Coca-Cola's latest annual revenue?"),
    ("annual_revenue", "revenue_annual", ("ORCL",),
     "What was ORCL's revenue for the last full fiscal year?"),
    ("annual_revenue", "revenue_annual", ("NFLX",),
     "How much annual revenue did Netflix generate in its most recent fiscal year?"),
    # -- quarterly revenue: latest 10-Q, ~3 month duration -----------------------------
    ("quarterly_revenue", "revenue_quarterly", ("MSFT",),
     "What was Microsoft's revenue in the quarter covered by its most recent 10-Q?"),
    ("quarterly_revenue", "revenue_quarterly", ("AMD",),
     "What was AMD's quarterly revenue in its latest 10-Q?"),
    ("quarterly_revenue", "revenue_quarterly", ("META",),
     "How much revenue did Meta report for the quarter in its latest 10-Q filing?"),
    ("quarterly_revenue", "revenue_quarterly", ("GOOGL",),
     "What was Alphabet's quarterly revenue in its most recent 10-Q?"),
    ("quarterly_revenue", "revenue_quarterly", ("TSLA",),
     "What was TSLA's revenue for the three months reported in its last 10-Q?"),
    ("quarterly_revenue", "revenue_quarterly", ("INTC",),
     "How much revenue did Intel bring in during the quarter of its latest 10-Q?"),
    # -- net income: latest 10-K -------------------------------------------------------
    ("net_income", "net_income_annual", ("AAPL",),
     "What was AAPL's net income last fiscal year?"),
    ("net_income", "net_income_annual", ("JPM",),
     "What was JPMorgan Chase's net income for its latest fiscal year?"),
    ("net_income", "net_income_annual", ("GOOGL",),
     "How much net income did Alphabet earn in its most recent fiscal year?"),
    ("net_income", "net_income_annual", ("META",),
     "What was Meta's annual net income in the latest fiscal year?"),
    ("net_income", "net_income_annual", ("KO",),
     "What was KO's net income for the most recent full fiscal year?"),
    ("net_income", "net_income_annual", ("INTC",),
     "What was Intel's net income or loss last fiscal year?"),
    # -- capex: latest 10-K ------------------------------------------------------------
    ("capex", "capex_annual", ("NVDA",),
     "What was NVIDIA's capex last fiscal year?"),
    ("capex", "capex_annual", ("AMZN",),
     "How much did Amazon spend on capital expenditures in its latest fiscal year?"),
    ("capex", "capex_annual", ("MSFT",),
     "What was MSFT's capital expenditure in the most recent fiscal year?"),
    ("capex", "capex_annual", ("TSLA",),
     "What was Tesla's capex for its last full fiscal year?"),
    ("capex", "capex_annual", ("WMT",),
     "How much capex did Walmart report in its latest fiscal year?"),
    ("capex", "capex_annual", ("ORCL",),
     "What were Oracle's capital expenditures last fiscal year?"),
    # -- cash: latest balance sheet value ----------------------------------------------
    ("cash", "cash", ("AAPL",),
     "How much cash does Apple hold?"),
    ("cash", "cash", ("GOOGL",),
     "How much cash and cash equivalents does GOOGL have on its balance sheet?"),
    ("cash", "cash", ("NVDA",),
     "What is NVIDIA's cash and cash equivalents balance?"),
    ("cash", "cash", ("NFLX",),
     "How much cash does Netflix have?"),
    ("cash", "cash", ("AMD",),
     "What is AMD's latest cash and cash equivalents figure?"),
    ("cash", "cash", ("KO",),
     "How much cash and cash equivalents does Coca-Cola hold?"),
    # -- filing dates: submissions -----------------------------------------------------
    ("filing_date", "filing_10q", ("TSLA",),
     "When did Tesla last file a 10-Q?"),
    ("filing_date", "filing_10k", ("AAPL",),
     "When did Apple file its most recent 10-K?"),
    ("filing_date", "filing_10q", ("MSFT",),
     "What is the filing date of MSFT's latest 10-Q?"),
    ("filing_date", "filing_10k", ("JPM",),
     "When was JPMorgan's latest 10-K filed?"),
    ("filing_date", "filing_10q", ("NFLX",),
     "When did NFLX last file a 10-Q with the SEC?"),
    ("filing_date", "filing_10k", ("AMZN",),
     "On what date did Amazon file its latest annual report (10-K)?"),
    ("filing_date", "filing_10q", ("ORCL",),
     "When did Oracle file its most recent 10-Q?"),
    ("filing_date", "filing_10k", ("WMT",),
     "What date did WMT file its last 10-K?"),
    # -- comparisons: both companies' values must be in the answer ----------------------
    ("compare", "revenue_annual", ("MSFT", "AMZN"),
     "Compare Microsoft's and Amazon's annual revenue"),
    ("compare", "cash", ("AAPL", "GOOGL"),
     "Compare Apple's and Alphabet's cash and cash equivalents"),
    ("compare", "capex_annual", ("META", "AMZN"),
     "Compare META and AMZN capex for the last fiscal year"),
    ("compare", "revenue_annual", ("AMD", "INTC"),
     "Compare AMD and Intel annual revenue for their latest fiscal years"),
    ("compare", "capex_annual", ("NVDA", "AMD"),
     "Compare NVIDIA's and AMD's capital expenditures last fiscal year"),
    ("compare", "revenue_annual", ("KO", "WMT"),
     "Compare Coca-Cola and Walmart annual revenue"),
    ("compare", "cash", ("TSLA", "NFLX"),
     "Compare the cash and cash equivalents of Tesla and Netflix"),
    ("compare", "capex_annual", ("ORCL", "MSFT"),
     "Compare ORCL and MSFT capex in their most recent fiscal years"),
]
