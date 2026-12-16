"""Live public-company facts from SEC EDGAR, for chat questions that name a real company.

This is the shared public layer: the figures are the same for every analyst at every
firm, hold nothing private, and are never written to a Cognee dataset. Nothing here is
made up. Every number comes from EDGAR's XBRL company facts, and a metric EDGAR does
not report is stated as ``not reported in EDGAR XBRL``.

Flow: ``LiveData.lookup(question)`` finds at most two companies in the question
(upper-case ticker tokens, the hand alias map, or the first word of an SEC company
title) and fetches, per company, the XBRL company facts and the filing list (two
requests; the ticker list is fetched once a day). It returns ``None`` when no company
is named, so the chat flow is untouched for every other question, and it never raises:
a company whose fetch failed or timed out is listed in ``LiveResult.failed``, and a
picked ticker that EDGAR does not list comes back as ``LiveResult.unknown``, with
nothing looked up in its place.

SEC fair use: the SEC asks every automated client to declare a ``User-Agent`` with a
name and a contact address. The operator sets it in ``DESKRELAY_SEC_USER_AGENT``; no
address is kept in this repository. Requests are spaced to stay under ten a second,
results are cached (tickers 24 h, a company's facts 1 h) and a failure is cached for
60 s so an unreachable EDGAR does not slow every chat.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import date
from typing import Any, Awaitable, Callable

log = logging.getLogger("deskrelay.live")

USER_AGENT_ENV = "DESKRELAY_SEC_USER_AGENT"
DEFAULT_USER_AGENT = "DeskRelay hackathon demo"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
BROWSE_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type=10-K"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
ALLOWED_PREFIXES = ("https://www.sec.gov/", "https://data.sec.gov/")

HTTP_TIMEOUT_SECONDS = 5.0
LOOKUP_TIMEOUT_SECONDS = 8.0
TICKERS_TTL_SECONDS = 24 * 3600.0
FACTS_TTL_SECONDS = 3600.0
FAILURE_TTL_SECONDS = 60.0
MIN_REQUEST_INTERVAL_SECONDS = 0.12  # under the SEC's ten requests a second
MAX_COMPANIES = 2
NAME_RANK_LIMIT = 3000  # company_tickers.json is ordered by size; names of the largest only

DATASET = "public_filings"
SOURCE = "Live · SEC EDGAR"
NOT_REPORTED = "not reported in EDGAR XBRL"
UNAVAILABLE = (
    "Live SEC data unavailable right now (timeout/unreachable); answering from memory only."
)
# A picked ticker that EDGAR's ticker list does not hold. {ticker} is ticker-shaped text.
UNKNOWN_TICKER = (
    "Unknown ticker {ticker}: not found in SEC EDGAR. EDGAR's company list has no "
    "registrant under this ticker, so no company data was looked up."
)
UNKNOWN_TICKER_ANSWER = (
    "{ticker} is an unknown ticker: it was not found in SEC EDGAR, so there is no "
    "company to answer about. Check the ticker or pick another company."
)
ANNUAL_FORMS = ("10-K", "10-K/A")
QUARTERLY_FORMS = ("10-Q", "10-Q/A")

# key, label, short label, us-gaap concepts in order of preference, kind
METRICS: tuple[tuple[str, str, str, tuple[str, ...], str], ...] = (
    ("revenue", "Revenue", "revenue",
     ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"),
     "duration"),
    ("net_income", "Net income", "net income", ("NetIncomeLoss",), "duration"),
    ("capex", "Capital expenditures (capex)", "capex",
     ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
     "duration"),
    ("cash", "Cash and cash equivalents", "cash",
     ("CashAndCashEquivalentsAtCarryingValue",
      "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"),
     "instant"),
)


class LiveDataError(RuntimeError):
    """EDGAR could not be read. The message is an exception class name, nothing more."""


def live_enabled() -> bool:
    """False when ``DESKRELAY_LIVE_DATA`` is set to 0/false/no/off."""
    return os.environ.get("DESKRELAY_LIVE_DATA", "").strip().lower() not in {
        "0", "false", "no", "off",
    }


def user_agent() -> str:
    """The declared User-Agent: ``DESKRELAY_SEC_USER_AGENT``, else a generic client name."""
    value = " ".join(os.environ.get(USER_AGENT_ENV, "").split())
    return value[:200] if value and value.isascii() else DEFAULT_USER_AGENT


# --- entity detection ------------------------------------------------------------------

# Lower-case name or phrase -> ticker. Matched on word boundaries, any letter case.
ALIASES: dict[str, str] = {
    "apple": "AAPL", "nvidia": "NVDA", "tesla": "TSLA", "microsoft": "MSFT",
    "amazon": "AMZN", "google": "GOOGL", "alphabet": "GOOGL", "meta": "META",
    "facebook": "META", "netflix": "NFLX", "amd": "AMD", "intel": "INTC", "ibm": "IBM",
    "oracle": "ORCL", "adobe": "ADBE", "salesforce": "CRM", "cisco": "CSCO",
    "qualcomm": "QCOM", "broadcom": "AVGO", "micron": "MU", "palantir": "PLTR",
    "snowflake": "SNOW", "coinbase": "COIN", "airbnb": "ABNB", "paypal": "PYPL",
    "uber": "UBER", "visa": "V", "mastercard": "MA", "berkshire": "BRK-B",
    "jpmorgan": "JPM", "jp morgan": "JPM", "goldman": "GS", "goldman sachs": "GS",
    "morgan stanley": "MS", "wells fargo": "WFC", "citigroup": "C", "citi": "C",
    "bank of america": "BAC", "blackrock": "BLK", "walmart": "WMT", "costco": "COST",
    "home depot": "HD", "nike": "NKE", "starbucks": "SBUX", "mcdonald's": "MCD",
    "mcdonalds": "MCD", "disney": "DIS", "comcast": "CMCSA", "verizon": "VZ",
    "at&t": "T", "t-mobile": "TMUS", "coca-cola": "KO", "coca cola": "KO", "coke": "KO",
    "pepsi": "PEP", "pepsico": "PEP", "procter & gamble": "PG", "procter": "PG",
    "johnson & johnson": "JNJ", "pfizer": "PFE", "merck": "MRK", "moderna": "MRNA",
    "eli lilly": "LLY", "lilly": "LLY", "abbvie": "ABBV", "amgen": "AMGN",
    "unitedhealth": "UNH", "exxon": "XOM", "chevron": "CVX", "boeing": "BA",
    "lockheed": "LMT", "caterpillar": "CAT", "honeywell": "HON", "ford": "F",
    "general motors": "GM", "general electric": "GE", "rivian": "RIVN", "dell": "DELL",
    "crowdstrike": "CRWD", "servicenow": "NOW", "workday": "WDAY", "intuit": "INTU",
    "supermicro": "SMCI", "super micro": "SMCI", "applied materials": "AMAT",
    "lam research": "LRCX", "texas instruments": "TXN", "robinhood": "HOOD",
    "doordash": "DASH",
}
_ALIAS = re.compile(
    r"(?<![a-z0-9&\-])(?:"
    + "|".join(re.escape(name) for name in sorted(ALIASES, key=len, reverse=True))
    + r")(?![a-z0-9&]|-[a-z0-9])"
)

# Upper-case tokens that are words or acronyms here, whatever the ticker list says.
TICKER_STOPLIST = frozenset(
    """
    A I AN AM AS AT BE BY DO GO HE IF IN IS IT ME MY NO OF OK ON OR SO TO UP US WE
    ALL AND ANY ARE BUT CAN DID FOR GET HAD HAS HER HIM HIS HOW ITS MAY NEW NOT NOW OLD
    ONE OUR OUT OWN SEE SHE THE TOO TWO USE WAS WAY WHO WHY YES YET YOU
    ALSO BEEN BOTH EACH FROM HAVE HERE INTO JUST LAST LIKE MORE MOST MUCH MUST NEXT ONLY
    OVER SAME SOME SUCH THAN THAT THEM THEN THEY THIS VERY WELL WERE WHAT WHEN WILL WITH
    YEAR YOUR
    AI API CC CEO CFO CIO COO CPI CSV CTO DCF EBIT EPS ESG EST ET ETF EU EUR EV FAQ FCF
    FED FOMC FY FYI GAAP GBP GDP HR IFRS IPO IR LLM LTM MA MTD NB NYSE OPEX CAPEX PDF PE
    PM PR PS PST PT QA QOQ QTD RD RE ROE ROI ROIC SEC SSE TBD TTM UK URL USA USD UTC VS
    YOY YTD EDGAR XBRL FORM NOTE COR RC R K Q
    """.split()
)

# First words of an SEC title that are never read as a company name on their own:
# everyday words, finance vocabulary, generic corporate words, places, and this demo's
# own firms and people (Northstar and Meridian are fictional research firms).
NAME_STOPLIST = frozenset(
    """
    northstar meridian deskrelay maya omar chen research agent analyst analysts brain
    what when where which while whose why who how does did do is are was were will would
    could should can may might must have has had tell show give list compare explain
    summarize summarise find get make take look check please thanks hello help the this
    that these those there their them they then than with without from into over under
    about after before between during since until above below again also only just very
    more most less least much many some any each every both other another such same
    figure figures number numbers total totals amount value values price target targets
    block match snap live trade open progress insight focus unity root toast compass
    affirm core prime summit premier vision model models draft ticket review code note
    notes memory public private filing filings form annual quarter quarterly fiscal year
    years last latest next current recent revenue revenues income cash capex capital
    expenditure expenditures margin growth cost costs profit loss debt equity asset
    assets stock stocks share shares market markets fund funds trust bank banks group
    holdings company companies corp corporation inc first second third new old big
    great good best better real true well high low long short north south east west
    northern southern eastern western central national international global world
    american america united states state texas california york china canada europe
    pacific atlantic general advanced applied digital energy power service services
    systems solutions technologies technology financial street wall nasdaq dow fed
    treasury sec edgar gaap plan plans pilot line lines data report reports reported
    monday tuesday wednesday thursday friday saturday sunday january february march
    april june july august september october november december
    """.split()
)

_TICKER_TOKEN = re.compile(
    r"(?<![A-Za-z0-9&.\-])(\$?)([A-Z]{1,5})(?:[.\-]([A-Z]))?(?![A-Za-z0-9&]|-[A-Za-z0-9])"
)
_NAME_TOKEN = re.compile(r"(?<![A-Za-z0-9&'’\-])[A-Z][A-Za-z0-9&]{3,}")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9&]*")
_TICKER_SHAPE = re.compile(r"[A-Z]{1,5}(?:-[A-Z])?")
# What the API accepts as a picked ticker (the front end's company picker), any case.
TICKER_PARAM = re.compile(r"[A-Za-z.\-]{1,6}")


def normalize_ticker(value: Any) -> str | None:
    """A picked ticker as EDGAR lists it (``brk.b`` -> ``BRK-B``); None when it is not one."""
    text = str(value or "").strip()
    if not TICKER_PARAM.fullmatch(text):
        return None
    ticker = text.upper().replace(".", "-")
    return ticker if _TICKER_SHAPE.fullmatch(ticker) else None


def shown_ticker(value: Any) -> str:
    """A picked ticker as it may be said back: upper case, ticker characters only."""
    return re.sub(r"[^A-Z.\-]", "", str(value or "").upper())[:6]


@dataclass(frozen=True)
class Company:
    ticker: str
    cik: int
    title: str


class TickerIndex:
    """``company_tickers.json`` as two maps: by ticker, and by first word of the title."""

    def __init__(self, payload: Any) -> None:
        self.by_ticker: dict[str, Company] = {}
        self.by_name: dict[str, Company] = {}
        if isinstance(payload, dict):
            rows = list(payload.values())  # in file order: the largest company first
        elif isinstance(payload, list):
            rows = payload
        else:
            raise LiveDataError("BadTickerList")
        for rank, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            ticker = str(row.get("ticker") or "").strip().upper()
            title = " ".join(str(row.get("title") or "").split())[:120]
            try:
                cik = int(row.get("cik_str"))
            except (TypeError, ValueError):
                continue
            if not _TICKER_SHAPE.fullmatch(ticker) or cik <= 0:
                continue
            company = Company(ticker, cik, title or ticker)
            self.by_ticker.setdefault(ticker, company)
            if rank < NAME_RANK_LIMIT:
                first = _WORD.match(title)
                key = first.group(0).lower() if first else ""
                if len(key) >= 4 and key not in NAME_STOPLIST:
                    self.by_name.setdefault(key, company)  # the largest company wins
        if not self.by_ticker:
            raise LiveDataError("BadTickerList")


def _shouting(question: str) -> bool:
    """An all-capitals message of more than three words: its capitals mean nothing."""
    return not any(char.islower() for char in question) and len(_WORD.findall(question)) > 3


def alias_tickers(question: str) -> list[tuple[int, str]]:
    """``(position, ticker)`` for every hand alias named in ``question`` (offline)."""
    lowered = question.lower().replace("’", "'")
    return [(found.start(), ALIASES[found.group(0)]) for found in _ALIAS.finditer(lowered)]


def candidates(question: str) -> list[tuple[int, str, str]]:
    """What might name a company, in reading order: ``(position, kind, key)``.

    ``kind`` is ``ticker`` (an alias's ticker, a cashtag or an upper-case token; the key
    is the ticker) or ``name`` (a capitalised word; the key is lower-case). No network.
    A lower-case word is never a ticker, and only the hand aliases match in lower case.
    A one-letter ticker needs its cashtag (``$F``).
    """
    found = [(position, "ticker", ticker) for position, ticker in alias_tickers(question)]
    shouting = _shouting(question)
    for token in _TICKER_TOKEN.finditer(question):
        cashtag, letters, share_class = token.group(1), token.group(2), token.group(3)
        if not cashtag and (shouting or len(letters) == 1 or letters in TICKER_STOPLIST):
            continue
        ticker = f"{letters}-{share_class}" if share_class else letters
        found.append((token.start(), "ticker", ticker))
    if not shouting:
        for token in _NAME_TOKEN.finditer(question):
            key = token.group(0).lower()
            if key not in NAME_STOPLIST:
                found.append((token.start(), "name", key))
    return sorted(found, key=lambda item: item[0])


def detect_companies(question: str, index: TickerIndex) -> list[Company]:
    """The companies ``question`` names, in reading order, at most ``MAX_COMPANIES``."""
    companies: list[Company] = []
    for _, kind, key in candidates(question):
        company = index.by_name.get(key) if kind == "name" else index.by_ticker.get(key)
        if company is None or any(company.cik == seen.cik for seen in companies):
            continue
        companies.append(company)
        if len(companies) == MAX_COMPANIES:
            break
    return companies


# --- XBRL facts ------------------------------------------------------------------------


@dataclass(frozen=True)
class Fact:
    """One reported value. ``days`` is None for an instant (balance sheet) value."""

    concept: str
    value: float
    end: str
    start: str | None
    fiscal_year: int | None
    fiscal_period: str | None
    form: str
    filed: str
    accession: str
    days: int | None = None


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    short: str
    kind: str  # "duration" or "instant"
    annual: Fact | None = None  # latest fiscal year (10-K)
    interim: Fact | None = None  # latest 10-Q period: the quarter, else year to date
    latest: Fact | None = None  # latest balance sheet date (instant metrics)


@dataclass(frozen=True)
class Filing:
    form: str
    filed: str
    report_date: str
    accession: str
    url: str

    @property
    def label(self) -> str:
        return f"{self.form} filed {self.filed}"


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def fmt_usd(value: float) -> str:
    """Dollars, readable: ``$44.48B``, ``$812.50M``, ``-$1.20B``."""
    sign = "-" if value < 0 else ""
    amount = abs(value)
    for size, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if amount >= size:
            return f"{sign}${amount / size:.2f}{suffix}"
    return f"{sign}${amount:,.0f}"


def _facts_for(payload: dict[str, Any], concept: str) -> list[Fact]:
    """Every well-formed USD value EDGAR holds for one us-gaap concept."""
    node = _dict(_dict(_dict(payload.get("facts")).get("us-gaap")).get(concept))
    rows = _dict(node.get("units")).get("USD")
    facts: list[Fact] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        end, value = _day(row.get("end")), row.get("val")
        if end is None or isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        start = _day(row.get("start")) if row.get("start") else None
        year = row.get("fy")
        facts.append(Fact(
            concept=concept, value=value, end=end.isoformat(),
            start=start.isoformat() if start else None,
            fiscal_year=year if isinstance(year, int) and not isinstance(year, bool) else None,
            fiscal_period=str(row.get("fp") or "") or None,
            form=str(row.get("form") or ""), filed=str(row.get("filed") or ""),
            accession=str(row.get("accn") or ""),
            days=(end - start).days if start else None,
        ))
    return facts


def _is_annual(fact: Fact) -> bool:
    return (fact.form in ANNUAL_FORMS and fact.fiscal_period == "FY"
            and fact.days is not None and 350 <= fact.days <= 380)


def _is_interim(fact: Fact) -> bool:
    return fact.form in QUARTERLY_FORMS and fact.days is not None and 0 < fact.days <= 290


def _is_instant(fact: Fact) -> bool:
    return fact.days is None and fact.form in ANNUAL_FORMS + QUARTERLY_FORMS


def _latest(facts: list[Fact]) -> Fact | None:
    """The latest period end; of the values for that end, the one filed last."""
    return max(facts, key=lambda fact: (fact.end, fact.filed), default=None)


def _latest_interim(facts: list[Fact]) -> Fact | None:
    """The latest 10-Q period end: its three-month value, else the year-to-date one."""
    if not facts:
        return None
    end = max(fact.end for fact in facts)
    at_end = [fact for fact in facts if fact.end == end]
    shortest = min(fact.days or 0 for fact in at_end)
    return _latest([fact for fact in at_end if fact.days == shortest])


def _pick(per_concept: list[Fact | None]) -> Fact | None:
    """Across fallback concepts: the latest period end; on a tie the preferred concept."""
    best: Fact | None = None
    for fact in per_concept:
        if fact is not None and (best is None or fact.end > best.end):
            best = fact
    return best


def extract_metrics(payload: Any) -> tuple[Metric, ...]:
    """Revenue, net income, capex and cash from a ``companyfacts`` payload.

    A 10-Q value is kept only when it is current. A registrant that stops tagging a
    concept in its 10-Qs leaves its last quarter in EDGAR for good (JPM's latest 10-Q
    ``Revenues`` fact is a 2014 quarter, beside a 10-K for fiscal 2025), so a 10-Q
    period that ends before the latest fiscal year in any of the 10-K facts begins is
    discarded and that metric has no 10-Q value. The cut is the start of that fiscal
    year, not its end: between a 10-K and the next first-quarter 10-Q, a company's
    latest 10-Q is the third quarter of the year the 10-K has just closed, and it is
    still the latest.
    """
    data = _dict(payload)
    series = {
        key: [_facts_for(data, concept) for concept in concepts]
        for key, _, _, concepts, _ in METRICS
    }
    annual = {
        key: _pick([_latest([f for f in facts if _is_annual(f)]) for facts in series[key]])
        for key, _, _, _, kind in METRICS if kind == "duration"
    }
    latest_year = max((fact for fact in annual.values() if fact is not None),
                      key=lambda fact: fact.end, default=None)
    year_start = (latest_year.start or "") if latest_year is not None else ""

    def current(fact: Fact) -> bool:
        return _is_interim(fact) and fact.end >= year_start

    metrics: list[Metric] = []
    for key, label, short, _, kind in METRICS:
        if kind == "instant":
            metrics.append(Metric(key, label, short, kind, latest=_pick(
                [_latest([fact for fact in facts if _is_instant(fact)]) for facts in series[key]]
            )))
            continue
        metrics.append(Metric(
            key, label, short, kind,
            annual=annual[key],
            interim=_pick(
                [_latest_interim([f for f in facts if current(f)]) for facts in series[key]]
            ),
        ))
    return tuple(metrics)


_ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
_DOCUMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]{0,120}")


def latest_filings(payload: Any, cik: int) -> tuple[Filing, ...]:
    """The latest 10-K and the latest 10-Q in a ``submissions`` payload, with their URLs."""
    recent = _dict(_dict(_dict(payload).get("filings")).get("recent"))

    def column(name: str) -> list[Any]:
        values = recent.get(name)
        return values if isinstance(values, list) else []

    forms, filed, accessions = column("form"), column("filingDate"), column("accessionNumber")
    documents, reports = column("primaryDocument"), column("reportDate")
    found: list[Filing] = []
    for wanted in ("10-K", "10-Q"):
        best: Filing | None = None
        for position, form in enumerate(forms):
            if form != wanted or position >= len(filed) or position >= len(accessions):
                continue
            accession, on = str(accessions[position]), _day(filed[position])
            if on is None or not _ACCESSION.fullmatch(accession):
                continue
            document = str(documents[position]) if position < len(documents) else ""
            report = _day(reports[position]) if position < len(reports) else None
            filing = Filing(
                form=wanted, filed=on.isoformat(),
                report_date=report.isoformat() if report else "", accession=accession,
                url=ARCHIVE_URL.format(
                    cik=cik, accession=accession.replace("-", ""),
                    document=document if _DOCUMENT.fullmatch(document) else "",
                ),
            )
            if best is None or filing.filed > best.filed:
                best = filing
        if best is not None:
            found.append(best)
    return tuple(found)


def _source_note(fact: Fact) -> str:
    parts = [f"us-gaap:{fact.concept}", f"{fact.form} filed {fact.filed}"]
    if fact.accession:
        parts.append(f"accession {fact.accession}")
    return "; ".join(parts)


def _annual_line(fact: Fact) -> str:
    year = f"fiscal year {fact.fiscal_year}" if fact.fiscal_year else "the fiscal year"
    return (f"{fmt_usd(fact.value)} for {year} ended {fact.end} "
            f"(period {fact.start} to {fact.end}; {_source_note(fact)})")


def _interim_line(fact: Fact) -> str:
    days = fact.days or 0
    if 80 <= days <= 100:
        span = "the quarter (3 months)"
    else:
        span = f"the {max(1, round(days / 30.4))} months year to date (no 3-month value reported)"
    period = " ".join(
        part for part in (
            f"fiscal {fact.fiscal_year}" if fact.fiscal_year else "", fact.fiscal_period or "",
        ) if part
    )
    return (f"{fmt_usd(fact.value)} for {span} ended {fact.end} "
            f"({period + '; ' if period else ''}period {fact.start} to {fact.end}; "
            f"{_source_note(fact)})")


def _instant_line(fact: Fact) -> str:
    return f"{fmt_usd(fact.value)} as of {fact.end} ({_source_note(fact)})"


@dataclass(frozen=True)
class CompanyFacts:
    """What EDGAR reports for one company, with the text the chat shows and cites."""

    company: Company
    name: str
    fetched: str  # ISO date of the fetch
    metrics: tuple[Metric, ...]
    filings: tuple[Filing, ...]

    @property
    def browse_url(self) -> str:
        return BROWSE_URL.format(cik=self.company.cik)

    @property
    def url(self) -> str:
        return self.filings[0].url if self.filings else self.browse_url

    def links(self) -> list[dict[str, str]]:
        links = [{"label": filing.label, "url": filing.url} for filing in self.filings]
        links.append({"label": "All 10-K filings on EDGAR", "url": self.browse_url})
        return links

    def text(self) -> str:
        """The compact card the chat model reads: figures, exact dates, concepts, links."""
        company = self.company
        lines = [
            f"Live SEC EDGAR data fetched {self.fetched} "
            "(XBRL company facts as filed with the SEC; us-gaap, USD)",
            f"Company: {self.name} (ticker {company.ticker}, CIK {company.cik:010d})",
        ]
        for metric in self.metrics:
            if metric.kind == "instant":
                value = _instant_line(metric.latest) if metric.latest else NOT_REPORTED
                lines.append(f"{metric.label}: {value}")
                continue
            lines.append(f"{metric.label}:")
            annual = _annual_line(metric.annual) if metric.annual else NOT_REPORTED
            interim = _interim_line(metric.interim) if metric.interim else NOT_REPORTED
            lines.append(f"  latest fiscal year (10-K): {annual}")
            lines.append(f"  latest 10-Q period: {interim}")
        lines.append("Filings:")
        for filing in self.filings:
            period = f" (period ended {filing.report_date})" if filing.report_date else ""
            lines.append(f"  {filing.label}{period}: {filing.url}")
        if len(self.filings) < 2:
            lines.append("  A latest 10-K or 10-Q was not found in the recent EDGAR filing list.")
        lines.append(f"  All 10-K filings: {self.browse_url}")
        return "\n".join(lines)

    def summary(self) -> str:
        """One or two lines for the evidence card."""
        annual = next((m.annual for m in self.metrics if m.kind == "duration" and m.annual), None)
        parts: list[str] = []
        for metric in self.metrics:
            if metric.kind == "instant":
                continue
            if metric.annual is None:
                parts.append(f"{metric.short} {NOT_REPORTED}")
            elif annual is not None and metric.annual.end != annual.end:
                parts.append(f"{metric.short} {fmt_usd(metric.annual.value)} "
                             f"(year ended {metric.annual.end})")
            else:
                parts.append(f"{metric.short} {fmt_usd(metric.annual.value)}")
        head = f"{self.name} ({self.company.ticker})"
        if annual is not None:
            year = f"FY{annual.fiscal_year} " if annual.fiscal_year else "fiscal year "
            head += f", {year}ended {annual.end}"
        cash = next((m for m in self.metrics if m.kind == "instant"), None)
        tail = ""
        if cash is not None:
            tail = (f" Cash {fmt_usd(cash.latest.value)} as of {cash.latest.end}."
                    if cash.latest else f" Cash {NOT_REPORTED}.")
        return f"{head}: {', '.join(parts)}.{tail} Source: SEC EDGAR XBRL, fetched {self.fetched}."

    def evidence_card(self) -> dict[str, Any]:
        return {
            "dataset": DATASET, "source": f"{SOURCE} · {self.company.ticker}",
            "snippet": self.summary(), "live": True, "url": self.url, "links": self.links(),
            "text": self.text(),  # every figure and filing, for the evidence dialog
        }

    def memory_card(self) -> dict[str, str]:
        """The card for the chat model; it goes through ``wrap_memories_as_data``."""
        return {
            "dataset": DATASET, "source": f"Live SEC EDGAR {self.company.ticker}",
            "context": self.text(),
        }


def build_company_facts(company: Company, facts: Any, submissions: Any, fetched: str) -> CompanyFacts:
    if not isinstance(facts, dict) or not isinstance(facts.get("facts"), dict):
        raise LiveDataError("BadCompanyFacts")
    name = " ".join(str(facts.get("entityName") or company.title).split())[:120]
    return CompanyFacts(
        company=company, name=name or company.ticker, fetched=fetched,
        metrics=extract_metrics(facts), filings=latest_filings(submissions, company.cik),
    )


@dataclass(frozen=True)
class LiveResult:
    """Live facts for one question. ``failed`` holds the tickers EDGAR did not answer for.

    ``picked`` is the ticker chosen in the company picker when it is one of the
    companies here (fetched or failed), so the answer can treat it as the subject.
    ``unknown`` is the picked ticker when EDGAR's ticker list was read and does not hold
    it: there are then no facts and nothing failed, because nothing was looked up.
    """

    facts: tuple[CompanyFacts, ...] = ()
    failed: tuple[str, ...] = ()
    picked: str | None = None
    unknown: str | None = None

    @property
    def companies(self) -> list[str]:
        return [item.company.ticker for item in self.facts]

    def evidence_cards(self) -> list[dict[str, Any]]:
        if self.unknown:
            return [{"dataset": DATASET, "source": SOURCE,
                     "snippet": UNKNOWN_TICKER.format(ticker=self.unknown),
                     "live": True, "error": True, "unknown": True}]
        cards = [item.evidence_card() for item in self.facts]
        if self.failed:
            snippet = UNAVAILABLE if not self.facts else (
                f"Live SEC data for {', '.join(self.failed)} unavailable right now "
                "(timeout/unreachable)."
            )
            cards.append({"dataset": DATASET, "source": SOURCE, "snippet": snippet,
                          "live": True, "error": True})
        return cards

    def memory_cards(self) -> list[dict[str, str]]:
        return [item.memory_card() for item in self.facts]

    def done_field(self) -> dict[str, Any]:
        field: dict[str, Any] = {"companies": self.companies, "source": "sec_edgar"}
        if self.failed:
            field["unavailable"] = list(self.failed)
        if self.unknown:
            field["unknown"] = [self.unknown]
        return field


# --- fetching --------------------------------------------------------------------------

Fetch = Callable[[str], Awaitable[Any]]
_next_request = 0.0


async def _throttle() -> None:
    """Space requests out so that no burst passes the SEC's ten a second."""
    global _next_request
    now = time.monotonic()
    slot = max(now, _next_request)
    _next_request = slot + MIN_REQUEST_INTERVAL_SECONDS
    if slot > now:
        await asyncio.sleep(slot - now)


async def fetch_json(url: str) -> Any:
    """GET one EDGAR JSON document with the declared User-Agent and a 5 s limit."""
    if not url.startswith(ALLOWED_PREFIXES):
        raise LiveDataError("UrlNotAllowed")
    import httpx

    await _throttle()
    headers = {"User-Agent": user_agent(), "Accept": "application/json",
               "Accept-Encoding": "gzip, deflate"}
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS, headers=headers) as client:
        response = await asyncio.wait_for(client.get(url), HTTP_TIMEOUT_SECONDS)
    if response.status_code != 200:
        raise LiveDataError(f"Http{response.status_code}")
    return response.json()


def _reason(error: BaseException) -> str:
    """What is logged and cached for a failure: a class name or an HTTP status."""
    return str(error) if isinstance(error, LiveDataError) else type(error).__name__


PREWARM_TICKERS = ("MSFT", "NVDA", "AAPL", "AMZN", "GOOGL", "TSLA", "META")


class LiveData:
    """EDGAR reader with in-memory TTL caches. One per app."""

    def __init__(self, fetch: Fetch | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 today: Callable[[], date] = date.today) -> None:
        self._fetch = fetch
        self._clock = clock
        self._today = today
        self._cache: dict[str, tuple[float, bool, Any]] = {}  # key -> (expires, ok, value)

    async def _get(self, url: str) -> Any:
        return await (self._fetch or fetch_json)(url)

    def _fail(self, key: str, reason: str) -> None:
        self._cache[key] = (self._clock() + FAILURE_TTL_SECONDS, False, reason)

    async def _cached(self, key: str, ttl: float, load: Callable[[], Awaitable[Any]]) -> Any:
        hit = self._cache.get(key)
        if hit is not None and hit[0] > self._clock():
            if hit[1]:
                return hit[2]
            raise LiveDataError(hit[2])
        try:
            value = await load()
        except Exception as error:
            reason = _reason(error)
            self._fail(key, reason)
            raise LiveDataError(reason) from None  # the class name only, never the detail
        self._cache[key] = (self._clock() + ttl, True, value)
        return value

    async def tickers(self) -> TickerIndex:
        async def load() -> TickerIndex:
            return TickerIndex(await self._get(TICKERS_URL))

        return await self._cached("tickers", TICKERS_TTL_SECONDS, load)

    async def prewarm(self, tickers) -> int:
        """Fill the caches for tickers so the first chat after a start is not the slow one.

        Never raises; returns how many companies were cached.
        """
        warmed = 0
        try:
            index = await self.tickers()
        except Exception as error:
            log.warning("Live SEC EDGAR prewarm: ticker list failed: %s", _reason(error))
            return 0
        for symbol in tickers:
            company = index.by_ticker.get(symbol)
            if company is None:
                continue
            try:
                await self.company_facts(company)
                warmed += 1
            except asyncio.CancelledError:
                raise
            except Exception as error:
                log.warning("Live SEC EDGAR prewarm for %s failed: %s", symbol, _reason(error))
        return warmed

    async def company_facts(self, company: Company) -> CompanyFacts:
        async def load() -> CompanyFacts:
            facts, submissions = await asyncio.gather(
                self._get(FACTS_URL.format(cik=company.cik)),
                self._get(SUBMISSIONS_URL.format(cik=company.cik)),
            )
            return build_company_facts(company, facts, submissions, self._today().isoformat())

        return await self._cached(f"facts:{company.cik}", FACTS_TTL_SECONDS, load)

    async def _facts_or_none(self, company: Company, timeout: float) -> CompanyFacts | None:
        try:
            return await asyncio.wait_for(self.company_facts(company), timeout)
        except asyncio.TimeoutError:
            self._fail(f"facts:{company.cik}", "TimeoutError")
            log.warning("Live SEC EDGAR fetch for %s failed: TimeoutError", company.ticker)
        except Exception as error:
            log.warning("Live SEC EDGAR fetch for %s failed: %s", company.ticker, _reason(error))
        return None

    async def company(self, ticker: str, *,
                      timeout: float = LOOKUP_TIMEOUT_SECONDS) -> Company | None:
        """The listed company for a picked ticker; None when EDGAR lists no such ticker.

        Raises ``LiveDataError`` when the ticker list itself cannot be read, so a caller
        can tell "not found" from "could not look".
        """
        chosen = normalize_ticker(ticker)
        if chosen is None:
            return None
        try:
            index = await asyncio.wait_for(self.tickers(), timeout)
        except asyncio.TimeoutError:
            self._fail("tickers", "TimeoutError")
            raise LiveDataError("TimeoutError") from None
        return index.by_ticker.get(chosen)

    async def lookup(self, question: str, *, ticker: str | None = None,
                     timeout: float = LOOKUP_TIMEOUT_SECONDS) -> LiveResult | None:
        """Live facts for the companies ``question`` names; None when it names none.

        ``ticker`` is the company chosen in the front end's picker. It counts as named
        even when the question does not name it ("What was its capex?") and ranks first;
        the question's own companies follow, ``MAX_COMPANIES`` in all. A ticker EDGAR
        does not list is ``unknown`` in the result, and nothing is fetched in its place:
        the question's own companies are not a substitute for the one picked.

        Never raises. A question with no candidate at all costs no request. When the
        ticker list itself cannot be read, only the picked ticker and a hand alias count
        as a named company, and they are reported as failed.
        """
        try:
            wanted = str(ticker or "").strip()
            chosen = normalize_ticker(wanted) if wanted else None
            if wanted and chosen is None:
                # Not the shape of a ticker, so EDGAR cannot list it: no request needed.
                return LiveResult(unknown=shown_ticker(wanted) or "?")
            if chosen is None and not candidates(question):
                return None
            started = self._clock()
            try:
                index = await asyncio.wait_for(self.tickers(), timeout)
            except Exception as error:
                log.warning("Live SEC EDGAR ticker list failed: %s", _reason(error))
                if isinstance(error, asyncio.TimeoutError):
                    self._fail("tickers", "TimeoutError")
                named = list(dict.fromkeys(
                    ([chosen] if chosen else [])
                    + [alias for _, alias in alias_tickers(question)]
                ))
                if not named:
                    return None
                return LiveResult(failed=tuple(named[:MAX_COMPANIES]), picked=chosen)
            picked = index.by_ticker.get(chosen) if chosen else None
            if chosen and picked is None:
                return LiveResult(unknown=chosen)  # the list was read and does not hold it
            companies = detect_companies(question, index)
            if picked is not None:
                companies = [picked] + [c for c in companies if c.cik != picked.cik]
                companies = companies[:MAX_COMPANIES]
            if not companies:
                return None
            left = max(0.5, timeout - (self._clock() - started))
            results = await asyncio.gather(
                *(self._facts_or_none(company, left) for company in companies)
            )
            return LiveResult(
                facts=tuple(item for item in results if item is not None),
                failed=tuple(company.ticker for company, item in zip(companies, results)
                             if item is None),
                picked=picked.ticker if picked is not None else None,
            )
        except Exception as error:  # a fault here must never break the chat
            log.warning("Live SEC EDGAR lookup failed: %s", type(error).__name__)
            return None
