#!/usr/bin/env python
"""Synthetic analyst-question harness for DeskRelay's live SEC EDGAR answers.

Asks the running app a set of realistic analyst questions and checks every answer
against values this script computes from SEC EDGAR itself (its own small reader of
``companyfacts`` and ``submissions``; nothing is imported from the app, and no figure is
hard-coded anywhere).

For each question it checks that

* an evidence card is live (``live`` true, or ``source`` containing "Live · SEC EDGAR"),
* an sec.gov URL came with the evidence, and
* the final answer text contains the expected figure(s) within 1 percent after unit
  normalisation, or the expected filing date.

Usage::

    python scripts/synthetic_queries.py --base http://127.0.0.1:8020 --user maya \
        --concurrency 8 --out ~/deskrelay-shared/synthetic_queries_results.md
    python scripts/synthetic_queries.py --selftest        # parsers + EDGAR, no app needed
    python scripts/synthetic_queries.py --expected-only   # print EDGAR expected values

SEC asks automated clients to identify themselves. Set ``DESKRELAY_SEC_USER_AGENT`` (the
variable the app itself reads) to the project's EDGAR User-Agent, client name plus contact
address, before running; without it a generic client name is sent, which SEC may refuse
with HTTP 403.

Standard library only. Exit code 0 when every question passes, 1 otherwise, 2 when the
run could not start.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import json
import os
import re
import ssl
import statistics
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from synthetic_queries_data import COMPANIES, QUESTIONS  # noqa: E402

SEC_USER_AGENT_VARS = ("DESKRELAY_SEC_USER_AGENT", "SEC_USER_AGENT")  # first: the app's own
GENERIC_USER_AGENT = "DeskRelay hackathon demo"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"

CONCEPTS = {
    "revenue": (
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "SalesRevenueNet",
    ),
    "net_income": ("NetIncomeLoss",),
    "capex": (
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
    ),
    "cash": ("CashAndCashEquivalentsAtCarryingValue",),
}
ANNUAL_DAYS = (350, 380)  # a 52/53-week or calendar fiscal year
QUARTER_DAYS = (80, 100)  # a 12-14 week or calendar quarter
METRIC_LABELS = {
    "revenue_annual": "annual revenue",
    "revenue_quarterly": "quarterly revenue",
    "net_income_annual": "annual net income",
    "capex_annual": "annual capex",
    "cash": "cash and cash equivalents",
    "filing_10k": "latest 10-K filing date",
    "filing_10q": "latest 10-Q filing date",
}
EDGAR_MIN_INTERVAL_S = 0.25  # at most 4 requests a second, under SEC's limit
EDGAR_WORKERS = 4
MAX_PARALLEL_CHATS = 8
LIVE_SOURCE = "Live · SEC EDGAR"
SEC_URL_RE = re.compile(r"https?://[^\s\"'<>\\)\]]*\bsec\.gov[^\s\"'<>\\)\]]*", re.IGNORECASE)


# -- SEC EDGAR: the independent source of expected values ------------------------------


class EdgarError(Exception):
    """EDGAR could not be read; the message says which URL and why."""


def sec_user_agent() -> tuple[str, str]:
    """``(User-Agent, where it came from)``. The value itself is never printed."""
    for name in SEC_USER_AGENT_VARS:
        value = " ".join((os.environ.get(name) or "").split())
        if value and value.isascii():
            return value[:200], f"from ${name}"
    return GENERIC_USER_AGENT, f"generic client name (set ${SEC_USER_AGENT_VARS[0]} to identify)"


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # present wherever httpx is installed

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


class Edgar:
    """Rate-limited EDGAR reader with a short-lived gzip cache on disk."""

    def __init__(self, cache_dir: Optional[Path], ttl_s: float) -> None:
        self.cache_dir = cache_dir
        self.ttl_s = ttl_s
        self.requests = 0
        self.cache_hits = 0
        self.user_agent, self.user_agent_origin = sec_user_agent()
        self._gate = threading.Lock()
        self._next_at = 0.0
        self._context = _ssl_context()

    def _throttle(self) -> None:
        with self._gate:
            now = time.monotonic()
            start = max(now, self._next_at)
            self._next_at = start + EDGAR_MIN_INTERVAL_S
        if start > now:
            time.sleep(start - now)

    def _cache_path(self, key: str) -> Optional[Path]:
        return self.cache_dir / f"{key}.json.gz" if self.cache_dir else None

    def get_json(self, url: str, key: str) -> Any:
        path = self._cache_path(key)
        if path is not None:
            try:
                if time.time() - path.stat().st_mtime < self.ttl_s:
                    with gzip.open(path, "rt", encoding="utf-8") as handle:
                        data = json.load(handle)
                    self.cache_hits += 1
                    return data
            except (OSError, ValueError, EOFError):
                pass
        data = self._fetch(url)
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
                with gzip.open(tmp, "wt", encoding="utf-8") as handle:
                    json.dump(data, handle)
                tmp.replace(path)
            except OSError:
                pass
        return data

    def _fetch(self, url: str) -> Any:
        waits = (2.0, 5.0, 10.0)
        for attempt in range(len(waits) + 1):
            self._throttle()
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": self.user_agent,
                    "Accept": "application/json",
                    "Accept-Encoding": "gzip",
                },
            )
            last_attempt = attempt == len(waits)
            try:
                with urllib.request.urlopen(request, timeout=90, context=self._context) as resp:
                    raw = resp.read()
                    encoding = (resp.headers.get("Content-Encoding") or "").lower()
                self.requests += 1
                if encoding == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8"))
            except urllib.error.HTTPError as error:
                reason = f"HTTP {error.code}"
                retry = error.code in (403, 429, 500, 502, 503, 504)
                if error.code == 403:
                    reason += (" (SEC refused the client; it asks for a User-Agent with a "
                               f"contact address: set ${SEC_USER_AGENT_VARS[0]} and rerun)")
                    last_attempt = last_attempt or attempt >= 1
            except (urllib.error.URLError, OSError, ValueError) as error:
                reason = f"{type(error).__name__}: {error}"
                retry = True
            if not retry or last_attempt:
                raise EdgarError(f"{url} -> {reason}")
            time.sleep(waits[attempt])
        raise EdgarError(f"{url} -> no response")


@dataclass
class Fact:
    """One XBRL value picked from companyfacts."""

    concept: str
    value: float
    end: str
    start: Optional[str]
    form: str
    filed: str
    accn: str

    @property
    def period(self) -> str:
        return f"{self.start} to {self.end}" if self.start else f"as of {self.end}"

    @property
    def provenance(self) -> str:
        return f"{self.concept}, {self.period}, {self.form} {self.accn} filed {self.filed}"


@dataclass
class Filing:
    form: str
    filed: str
    accn: str
    origin: str  # "submissions.recent" or "companyfacts"

    @property
    def provenance(self) -> str:
        return f"{self.form} {self.accn} filed {self.filed} ({self.origin})"


@dataclass
class Company:
    ticker: str
    cik: int = 0
    title: str = ""
    facts: dict[str, Optional[Fact]] = field(default_factory=dict)
    filings: dict[str, Optional[Filing]] = field(default_factory=dict)
    error: str = ""


def _usd_rows(facts: Any, concept: str) -> list[dict[str, Any]]:
    try:
        rows = facts["facts"]["us-gaap"][concept]["units"]["USD"]
    except (KeyError, TypeError):
        return []
    return rows if isinstance(rows, list) else []


def _span_days(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days + 1


def _as_fact(concept: str, row: dict[str, Any]) -> Fact:
    return Fact(
        concept=concept,
        value=float(row["val"]),
        end=str(row["end"]),
        start=str(row["start"]) if row.get("start") else None,
        form=str(row.get("form") or ""),
        filed=str(row.get("filed") or ""),
        accn=str(row.get("accn") or ""),
    )


def pick_duration(
    facts: Any, concepts: tuple[str, ...], form: str, days: tuple[int, int]
) -> Optional[Fact]:
    """The value for the latest period of about ``days`` length reported in ``form``.

    Across the fallback concepts the latest period end wins; on a tie the earlier concept
    in the list wins, then the later filing.
    """
    best: Optional[tuple[tuple[str, int, str], Fact]] = None
    for rank, concept in enumerate(concepts):
        for row in _usd_rows(facts, concept):
            if row.get("form") != form or not row.get("start") or not row.get("end"):
                continue
            if not isinstance(row.get("val"), (int, float)):
                continue
            try:
                span = _span_days(str(row["start"]), str(row["end"]))
            except ValueError:
                continue
            if not days[0] <= span <= days[1]:
                continue
            key = (str(row["end"]), -rank, str(row.get("filed") or ""))
            if best is None or key > best[0]:
                best = (key, _as_fact(concept, row))
    return best[1] if best else None


def pick_instant(facts: Any, concepts: tuple[str, ...], forms: tuple[str, ...]) -> Optional[Fact]:
    """The latest balance-sheet value reported in any of ``forms``."""
    best: Optional[tuple[tuple[str, int, str], Fact]] = None
    for rank, concept in enumerate(concepts):
        for row in _usd_rows(facts, concept):
            if row.get("form") not in forms or row.get("start") or not row.get("end"):
                continue
            if not isinstance(row.get("val"), (int, float)):
                continue
            key = (str(row["end"]), -rank, str(row.get("filed") or ""))
            if best is None or key > best[0]:
                best = (key, _as_fact(concept, row))
    return best[1] if best else None


def filing_from_submissions(submissions: Any, form: str) -> Optional[Filing]:
    """The most recently filed ``form`` in the submissions ``recent`` block."""
    try:
        recent = submissions["filings"]["recent"]
        rows = list(zip(recent["form"], recent["filingDate"], recent["accessionNumber"]))
    except (KeyError, TypeError):
        return None
    best: Optional[Filing] = None
    for row_form, filed, accn in rows:
        if row_form == form and (best is None or str(filed) > best.filed):
            best = Filing(form, str(filed), str(accn), "submissions.recent")
    return best


def filing_from_facts(facts: Any, form: str) -> Optional[Filing]:
    """The most recently filed ``form`` among the filings that carry XBRL facts.

    Used when a heavy filer's ``recent`` block (the last 1000 filings) no longer reaches
    back to its latest 10-K or 10-Q.
    """
    best: Optional[Filing] = None
    try:
        taxonomies = list(facts["facts"].values())
    except (KeyError, TypeError, AttributeError):
        return None
    for taxonomy in taxonomies:
        if not isinstance(taxonomy, dict):
            continue
        for concept in taxonomy.values():
            units = concept.get("units") if isinstance(concept, dict) else None
            for rows in (units or {}).values():
                for row in rows:
                    filed = str(row.get("filed") or "")
                    if row.get("form") == form and filed and (best is None or filed > best.filed):
                        best = Filing(form, filed, str(row.get("accn") or ""), "companyfacts")
    return best


def load_ciks(edgar: Edgar) -> dict[str, tuple[int, str]]:
    table = edgar.get_json(TICKERS_URL, "company_tickers")
    out: dict[str, tuple[int, str]] = {}
    for row in table.values() if isinstance(table, dict) else []:
        try:
            out[str(row["ticker"]).upper()] = (int(row["cik_str"]), str(row.get("title") or ""))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return out


def load_company(edgar: Edgar, ticker: str, ciks: dict[str, tuple[int, str]]) -> Company:
    company = Company(ticker=ticker)
    if ticker not in ciks:
        company.error = f"{ticker} is not in SEC company_tickers.json"
        return company
    company.cik, company.title = ciks[ticker]
    try:
        facts = edgar.get_json(FACTS_URL.format(cik=company.cik), f"facts_{company.cik:010d}")
        subs = edgar.get_json(SUBMISSIONS_URL.format(cik=company.cik), f"subs_{company.cik:010d}")
        company.facts = {
            "revenue_annual": pick_duration(facts, CONCEPTS["revenue"], "10-K", ANNUAL_DAYS),
            "revenue_quarterly": pick_duration(facts, CONCEPTS["revenue"], "10-Q", QUARTER_DAYS),
            "net_income_annual": pick_duration(facts, CONCEPTS["net_income"], "10-K", ANNUAL_DAYS),
            "capex_annual": pick_duration(facts, CONCEPTS["capex"], "10-K", ANNUAL_DAYS),
            "cash": pick_instant(facts, CONCEPTS["cash"], ("10-K", "10-Q")),
            "cash_fy": pick_instant(facts, CONCEPTS["cash"], ("10-K",)),
        }
        for metric, form in (("filing_10k", "10-K"), ("filing_10q", "10-Q")):
            from_facts = filing_from_facts(facts, form)
            company.filings[metric] = filing_from_submissions(subs, form) or from_facts
            company.filings[f"{metric}_facts"] = from_facts
    except EdgarError as error:
        company.error = str(error)
    except Exception as error:  # an unexpected document shape must not sink the other tickers
        company.error = f"could not read EDGAR data for {ticker}: {type(error).__name__}: {error}"
    return company


def load_companies(edgar: Edgar, tickers: list[str]) -> dict[str, Company]:
    ciks = load_ciks(edgar)
    with concurrent.futures.ThreadPoolExecutor(max_workers=EDGAR_WORKERS) as pool:
        loaded = list(pool.map(lambda ticker: load_company(edgar, ticker, ciks), tickers))
    return {company.ticker: company for company in loaded}


# -- expectations ---------------------------------------------------------------------


@dataclass
class Expect:
    """One thing the answer must contain: a dollar figure or a filing date."""

    ticker: str
    metric: str
    kind: str  # "money" or "date"
    value: float = 0.0
    day: str = ""
    provenance: str = ""
    alternates: list[tuple[str, float]] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.ticker} {METRIC_LABELS[self.metric]}"

    @property
    def shown(self) -> str:
        return self.day if self.kind == "date" else fmt_usd(self.value)


@dataclass
class Question:
    number: int
    category: str
    metric: str
    tickers: tuple[str, ...]
    text: str


def fmt_usd(value: float) -> str:
    sign = "-" if value < 0 else ""
    size = abs(value)
    for limit, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if size >= limit:
            return f"{sign}${size / limit:,.2f}{suffix}"
    return f"{sign}${size:,.0f}"


def expectations(question: Question, companies: dict[str, Company]) -> tuple[list[Expect], str]:
    """The expected values for a question, or the reason EDGAR could not supply them."""
    out: list[Expect] = []
    for ticker in question.tickers:
        company = companies.get(ticker)
        if company is None or company.error:
            return [], f"{ticker}: {company.error if company else 'not loaded'}"
        if question.metric.startswith("filing_"):
            filing = company.filings.get(question.metric)
            if filing is None:
                return [], f"{ticker}: no {METRIC_LABELS[question.metric]} in EDGAR"
            out.append(Expect(ticker, question.metric, "date", day=filing.filed,
                              provenance=filing.provenance))
            continue
        fact = company.facts.get(question.metric)
        if fact is None:
            return [], f"{ticker}: no {METRIC_LABELS[question.metric]} in EDGAR companyfacts"
        expect = Expect(ticker, question.metric, "money", value=fact.value,
                        provenance=fact.provenance)
        fy_cash = company.facts.get("cash_fy")
        if question.metric == "cash" and fy_cash is not None and fy_cash.end != fact.end:
            expect.alternates.append((f"fiscal year-end balance, {fy_cash.provenance}",
                                      fy_cash.value))
        out.append(expect)
    return out, ""


# -- reading numbers and dates out of an answer ------------------------------------------

# Typographic spaces (no-break, narrow no-break, thin) and the minus sign, as ASCII.
_TYPOGRAPHIC = {0x00A0: " ", 0x202F: " ", 0x2009: " ", 0x2212: "-"}

_NUMBER_RE = re.compile(
    r"(?<![\w.,])(?P<cur>US\$|USD|\$)?[ \t]?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
)
_WORD_UNIT_RE = re.compile(
    r"[ \t-]?(trillion|billion|million|thousand|trn|tn|bn|mn|mm)s?(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_LETTER_UNIT_RE = re.compile(r"([TBMKtbmk])(?![A-Za-z0-9])")
_SPACED_LETTER_UNIT_RE = re.compile(r"[ \t]([TBMK])(?![A-Za-z0-9])")
_SCALE_HINT_RE = re.compile(
    r"(?:\bin\b|\bUSD|US\$|\$)\s*(?:of\s+)?(?:US\$|USD|\$)?\s*(thousands|millions|billions)\b",
    re.IGNORECASE,
)
_UNITS = {
    "trillion": 1e12, "trn": 1e12, "tn": 1e12, "t": 1e12,
    "billion": 1e9, "bn": 1e9, "b": 1e9,
    "million": 1e6, "mn": 1e6, "mm": 1e6, "m": 1e6,
    "thousand": 1e3, "k": 1e3,
}
_HINT_SCALES = {"thousands": 1e3, "millions": 1e6, "billions": 1e9}


def _plain(text: str) -> str:
    return str(text).translate(_TYPOGRAPHIC)


@dataclass
class Amount:
    """A number found in text, normalised to plain dollars (sign dropped)."""

    value: float
    text: str
    step: float  # one unit in the last written digit, in dollars
    explicit: bool  # had a currency sign or a unit
    hinted: bool = False  # scaled by an "in millions" style note elsewhere in the text


def parse_amounts(text: str) -> list[Amount]:
    """Every number in ``text`` as dollars: ``$1.5B``, ``1.5 billion``, ``1,500 million``,
    ``US$1.5bn``, ``1,500,000,000`` and bare digits. Percentages are skipped."""
    text = _plain(text)
    hints = sorted({_HINT_SCALES[m.group(1).lower()] for m in _SCALE_HINT_RE.finditer(text)})
    out: list[Amount] = []
    for match in _NUMBER_RE.finditer(text):
        number = match.group("num")
        tail = text[match.end(): match.end() + 16]
        if tail.lstrip().startswith("%"):
            continue
        scale, unit_text = 1.0, ""
        word = _WORD_UNIT_RE.match(tail)
        letter = _LETTER_UNIT_RE.match(tail)
        if not word and not letter and match.group("cur"):
            letter = _SPACED_LETTER_UNIT_RE.match(tail)
        if word:
            scale, unit_text = _UNITS[word.group(1).lower()], word.group(0)
        elif letter:
            scale, unit_text = _UNITS[letter.group(1).lower()], letter.group(0)
        try:
            base = float(number.replace(",", ""))
        except ValueError:
            continue
        decimals = len(number.partition(".")[2])
        unit_step = 10.0 ** (-decimals)
        shown = (match.group(0) + unit_text).strip()
        explicit = bool(match.group("cur") or unit_text)
        out.append(Amount(base * scale, shown, unit_step * scale, explicit))
        if not unit_text:
            for hint in hints:
                out.append(Amount(base * hint, f"{shown} (x{hint:,.0f})", unit_step * hint,
                                  True, hinted=True))
    return out


_MONTH_RE = (
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
    r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_MONTHS = {name: i for i, name in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_MDY_DATE_RE = re.compile(
    r"(?<![A-Za-z])" + _MONTH_RE + r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)",
    re.IGNORECASE)
_DMY_DATE_RE = re.compile(
    r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH_RE + r"\.?,?\s+(\d{4})(?!\d)",
    re.IGNORECASE)
_SLASH_DATE_RE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])")


def parse_dates(text: str) -> set[str]:
    """Dates in ``text`` as ISO strings: ``2026-01-30``, ``January 30, 2026``,
    ``Jan. 30th, 2026``, ``30 January 2026`` and US ``1/30/2026``."""
    text = _plain(text)
    found: set[str] = set()

    def add(year: Any, month: Any, day: Any) -> None:
        try:
            found.add(date(int(year), int(month), int(day)).isoformat())
        except (TypeError, ValueError):
            pass

    for y, m, d in _ISO_DATE_RE.findall(text):
        add(y, m, d)
    for name, d, y in _MDY_DATE_RE.findall(text):
        add(y, _MONTHS[name[:3].lower()], d)
    for d, name, y in _DMY_DATE_RE.findall(text):
        add(y, _MONTHS[name[:3].lower()], d)
    for m, d, y in _SLASH_DATE_RE.findall(text):
        add(int(y) + 2000 if len(y) == 2 else y, m, d)
    return found


@dataclass
class Check:
    expect: Expect
    ok: bool
    how: str
    found: str = ""
    deviation: Optional[float] = None
    rounded: bool = False  # misses the tolerance but equals the value at the written precision


def _nearest(target: float, amounts: list[Amount]) -> tuple[Optional[Amount], float]:
    best, best_rel = None, float("inf")
    for amount in amounts:
        rel = abs(amount.value - abs(target)) / max(abs(target), 1e-9)
        if rel < best_rel:
            best, best_rel = amount, rel
    return best, best_rel


def check_money(expect: Expect, amounts: list[Amount], tolerance: float) -> Check:
    best, rel = _nearest(expect.value, amounts)
    if best is None:
        return Check(expect, False, "no number in the answer")
    found = f"{best.text} = {fmt_usd(best.value)}"
    if rel <= tolerance:
        return Check(expect, True, f"within {tolerance:.0%}", found, rel)
    for label, value in expect.alternates:
        alt, alt_rel = _nearest(value, amounts)
        if alt is not None and alt_rel <= tolerance:
            return Check(expect, True, f"matched {fmt_usd(value)} ({label})",
                         f"{alt.text} = {fmt_usd(alt.value)}", alt_rel)
    target = abs(expect.value)
    for amount in amounts:
        half = amount.step / 2
        if amount.explicit and half <= 0.05 * target and abs(amount.value - target) <= half * 1.0001:
            return Check(expect, False, "equals the expected value only as rounded in the answer",
                         f"{amount.text} = {fmt_usd(amount.value)}",
                         abs(amount.value - target) / max(target, 1e-9), rounded=True)
    return Check(expect, False, "not in the answer", found, rel)


def check_date(expect: Expect, days: set[str]) -> Check:
    if expect.day in days:
        return Check(expect, True, "date found", expect.day)
    return Check(expect, False, "date not in the answer", ", ".join(sorted(days)) or "no date")


# -- talking to the app -----------------------------------------------------------------


@dataclass
class Chat:
    """One ``POST /api/chat`` turn as its event stream arrived."""

    status: int = 0
    http_error: str = ""
    cards: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[Any] = field(default_factory=list)
    done: Optional[dict[str, Any]] = None
    errors: list[str] = field(default_factory=list)
    tokens: list[str] = field(default_factory=list)
    evidence_s: Optional[float] = None
    first_token_s: Optional[float] = None
    wall_s: float = 0.0
    retries: int = 0

    @property
    def answer(self) -> str:
        if self.done and isinstance(self.done.get("answer"), str) and self.done["answer"]:
            return self.done["answer"]
        return "".join(self.tokens)


class SSEReader:
    """Feeds lines of a ``text/event-stream`` body into a :class:`Chat`."""

    def __init__(self, chat: Chat, started: float) -> None:
        self.chat = chat
        self.started = started
        self.name = "message"
        self.data: list[str] = []

    def feed(self, line: str) -> None:
        line = line.rstrip("\r\n")
        if line == "":
            self.flush()
            return
        if line.startswith(":"):
            return
        name, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if name == "event":
            self.name = value.strip()
        elif name == "data":
            self.data.append(value)

    def flush(self) -> None:
        name, lines = self.name, self.data
        self.name, self.data = "message", []
        if not lines:
            return
        raw = "\n".join(lines)
        try:
            data: Any = json.loads(raw)
        except ValueError:
            data = raw
        chat, elapsed = self.chat, time.perf_counter() - self.started
        if name == "evidence":
            if chat.evidence_s is None:
                chat.evidence_s = elapsed
            chat.evidence.append(data)
            cards = data.get("cards") if isinstance(data, dict) else data
            if isinstance(cards, list):
                chat.cards = [card for card in cards if isinstance(card, dict)]
        elif name == "token":
            if chat.first_token_s is None:
                chat.first_token_s = elapsed
            if isinstance(data, dict):
                piece = next((data[key] for key in ("t", "token", "text", "delta", "content")
                              if isinstance(data.get(key), str)), "")
            else:
                piece = str(data)
            chat.tokens.append(piece)
        elif name == "done":
            chat.done = data if isinstance(data, dict) else {"answer": str(data)}
        elif name == "error":
            message = data.get("message", data) if isinstance(data, dict) else data
            chat.errors.append(str(message))


def app_opener(base: str) -> urllib.request.OpenerDirector:
    handlers: list[Any] = [urllib.request.HTTPSHandler(context=_ssl_context())]
    host = (urllib.parse.urlsplit(base).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        handlers.append(urllib.request.ProxyHandler({}))  # never proxy a local server
    return urllib.request.build_opener(*handlers)


def ask(opener: urllib.request.OpenerDirector, base: str, user: str, message: str,
        session_id: str, timeout: float) -> Chat:
    chat = Chat()
    body = json.dumps({"message": message, "session_id": session_id}).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream", "X-User": user}
    first_started = time.perf_counter()
    for attempt in range(3):
        started = time.perf_counter()
        try:
            request = urllib.request.Request(f"{base}/api/chat", data=body, headers=headers,
                                             method="POST")
            with opener.open(request, timeout=timeout) as response:
                chat.status = response.status
                reader = SSEReader(chat, started)
                for raw in response:
                    reader.feed(raw.decode("utf-8", "replace"))
                reader.flush()
        except urllib.error.HTTPError as error:
            chat.status = error.code
            try:
                detail = error.read(400).decode("utf-8", "replace")
            except Exception:
                detail = ""
            if error.code == 429 and attempt < 2:
                try:
                    wait = float(error.headers.get("Retry-After") or 0)
                except (TypeError, ValueError):
                    wait = 0.0
                chat.retries += 1
                time.sleep(min(max(wait, 2.0 * (attempt + 1)), 20.0))
                continue
            chat.http_error = f"HTTP {error.code}: {' '.join(detail.split())[:200]}"
        except Exception as error:  # a refused connection, a timeout, a broken stream
            chat.http_error = f"{type(error).__name__}: {error}"
        break
    chat.wall_s = time.perf_counter() - first_started
    return chat


# -- judging one answer -----------------------------------------------------------------


@dataclass
class Result:
    question: Question
    expects: list[Expect]
    status: str = "ERROR"
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    live_card: bool = False
    sec_url: str = ""
    sec_url_where: str = ""
    card_count: int = 0
    answer: str = ""
    wall_s: float = 0.0
    evidence_s: Optional[float] = None
    first_token_s: Optional[float] = None
    retries: int = 0


def is_live_card(card: dict[str, Any]) -> bool:
    if card.get("live") is True or str(card.get("live")).lower() == "true":
        return True
    source = " ".join(str(card.get("source") or "").split()).lower()
    return LIVE_SOURCE.lower() in source or ("live" in source and "sec edgar" in source)


def find_sec_url(chat: Chat) -> tuple[str, str]:
    for where, payload in (("evidence card", chat.cards), ("evidence event", chat.evidence),
                           ("done event", chat.done), ("answer text", chat.answer)):
        text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
        match = SEC_URL_RE.search(text)
        if match:
            return match.group(0), where
    return "", ""


def judge(question: Question, expects: list[Expect], chat: Chat, tolerance: float,
          accept_rounded: bool) -> Result:
    result = Result(question, expects, answer=chat.answer, wall_s=chat.wall_s,
                    evidence_s=chat.evidence_s, first_token_s=chat.first_token_s,
                    retries=chat.retries, card_count=len(chat.cards))
    result.live_card = any(is_live_card(card) for card in chat.cards)
    result.sec_url, result.sec_url_where = find_sec_url(chat)
    if chat.http_error:
        result.reasons.append(f"request failed: {chat.http_error}")
    if chat.errors:
        result.reasons.append("error event: " + "; ".join(chat.errors)[:300])
    if not chat.http_error and not chat.errors and not chat.answer.strip():
        result.reasons.append("the stream ended with no answer text")
    if result.reasons:
        return result  # ERROR
    if chat.done is None:
        result.notes.append("no done event; judged on the streamed tokens")
    amounts = parse_amounts(chat.answer)
    days = parse_dates(chat.answer)
    for expect in expects:
        if expect.kind == "date":
            check = check_date(expect, days)
        else:
            check = check_money(expect, amounts, tolerance)
            if check.rounded and accept_rounded:
                check.ok, check.how = True, "matched as rounded in the answer"
        result.checks.append(check)
        if check.ok and not check.how.startswith("within") and check.how != "date found":
            result.notes.append(f"{expect.label}: {check.how}")
        if not check.ok:
            off = f", {check.deviation:.1%} off" if check.deviation is not None else ""
            result.reasons.append(
                f"{expect.label}: expected {expect.shown}, {check.how}"
                f" (nearest: {check.found or 'none'}{off})")
    if not result.live_card:
        result.reasons.append(f"no evidence card with live=true or source '{LIVE_SOURCE}'")
    if not result.sec_url:
        result.reasons.append("no sec.gov URL in the evidence, done event or answer")
    elif result.sec_url_where != "evidence card":
        result.notes.append(f"sec.gov URL found in the {result.sec_url_where}, not on a card")
    result.status = "FAIL" if result.reasons else "PASS"
    return result


# -- the report -------------------------------------------------------------------------


def _cell(text: Any) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _secs(value: Optional[float]) -> str:
    return f"{value:.1f}" if isinstance(value, (int, float)) else "n/a"


def _spread(values: list[float]) -> str:
    if not values:
        return "n/a"
    ordered = sorted(values)
    p90 = ordered[min(len(ordered) - 1, int(round(0.9 * (len(ordered) - 1))))]
    return (f"min {ordered[0]:.1f}s, median {statistics.median(ordered):.1f}s, "
            f"p90 {p90:.1f}s, max {ordered[-1]:.1f}s")


def build_report(results: list[Result], companies: dict[str, Company], meta: dict[str, Any]) -> str:
    total = len(results)
    counts = {s: sum(r.status == s for r in results) for s in ("PASS", "FAIL", "ERROR")}
    rate = f"{counts['PASS'] / total:.0%}" if total else "n/a"
    lines = [
        "# DeskRelay synthetic query results",
        "",
        "`scripts/synthetic_queries.py` asked the running app analyst questions and checked each",
        "answer against values it computed itself from SEC EDGAR (companyfacts and submissions).",
        "",
        f"- Run: {meta['when']}",
        f"- Server: {meta['base']} as `{meta['user']}`, {meta['concurrency']} chats in parallel",
        f"- Questions: {total} across {len(companies)} tickers",
        f"- Result: **{counts['PASS']} PASS, {counts['FAIL']} FAIL, {counts['ERROR']} ERROR"
        f" (pass rate {rate})**",
        f"- Figure tolerance: {meta['tolerance']:.1%}"
        + (" (answers rounded to their written precision also accepted)"
           if meta["accept_rounded"] else ""),
        "",
        "PASS needs all three: a live SEC EDGAR evidence card, an sec.gov URL, and the expected",
        "figure(s) or filing date in the answer text. ERROR means no answer could be judged.",
        "",
        "## Summary by category",
        "",
        "| Category | Questions | PASS | FAIL | ERROR | Pass rate | Median latency (s) |",
        "|---|---|---|---|---|---|---|",
    ]
    categories = list(dict.fromkeys(r.question.category for r in results))
    for category in categories:
        rows = [r for r in results if r.question.category == category]
        passed = sum(r.status == "PASS" for r in rows)
        walls = [r.wall_s for r in rows if r.status != "ERROR"]
        lines.append(
            f"| {category} | {len(rows)} | {passed} | {sum(r.status == 'FAIL' for r in rows)} | "
            f"{sum(r.status == 'ERROR' for r in rows)} | {passed / len(rows):.0%} | "
            f"{_secs(statistics.median(walls) if walls else None)} |")
    lines.append(f"| **all** | {total} | {counts['PASS']} | {counts['FAIL']} | {counts['ERROR']} | "
                 f"{rate} | |")

    answered = [r for r in results if r.status != "ERROR"]
    lines += [
        "",
        "## Timings",
        "",
        f"- Whole run: {_secs(meta.get('total_s'))}s (EDGAR expected values"
        f" {_secs(meta.get('edgar_s'))}s, {meta.get('edgar_requests', 0)} EDGAR requests,"
        f" {meta.get('edgar_cache_hits', 0)} from cache; chats {_secs(meta.get('chat_s'))}s)",
        f"- Full answer latency: {_spread([r.wall_s for r in answered])}",
        "- Evidence cards: "
        + _spread([r.evidence_s for r in answered if r.evidence_s is not None]),
        "- First token: "
        + _spread([r.first_token_s for r in answered if r.first_token_s is not None]),
        "",
        "## Every question",
        "",
        "| # | Category | Question | Result | Latency (s) | Expected (EDGAR) | Found in answer |"
        " Live card | sec.gov URL |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        expected = "; ".join(f"{e.ticker} {e.shown}" for e in r.expects) or "unavailable"
        found = "; ".join(
            f"{c.expect.ticker} {c.found or 'none'}" + ("" if c.ok else " (no match)")
            for c in r.checks) or "n/a"
        lines.append(
            f"| {r.question.number} | {r.question.category} | {_cell(r.question.text)} | "
            f"{r.status} | {_secs(r.wall_s)} | {_cell(expected)} | {_cell(found)} | "
            f"{'yes' if r.live_card else 'no'} | {'yes' if r.sec_url else 'no'} |")

    bad = [r for r in results if r.status != "PASS"]
    lines += ["", "## Failures and errors", ""]
    if not bad:
        lines += ["None.", ""]
    for r in bad:
        lines += [f"### {r.question.number}. {r.status}: {_cell(r.question.text)}", ""]
        lines += [f"- {_cell(reason)}" for reason in r.reasons]
        for e in r.expects:
            exact = f" ({e.value:,.0f})" if e.kind == "money" else ""
            lines.append(f"- Expected {e.label}: {e.shown}{exact}; {_cell(e.provenance)}")
        lines.append(f"- Cards: {r.card_count}, live card: {'yes' if r.live_card else 'no'}, "
                     f"sec.gov URL: {r.sec_url or 'none'}; latency {_secs(r.wall_s)}s"
                     + (f", {r.retries} retries after HTTP 429" if r.retries else ""))
        excerpt = " ".join(r.answer.split())
        lines += [f"- Answer: {_cell(excerpt[:600]) or '(none)'}"
                  + (" ..." if len(excerpt) > 600 else ""), ""]

    noted = [r for r in results if r.status == "PASS" and r.notes]
    if noted:
        lines += ["## Passes worth a look", ""]
        lines += [f"- {r.question.number}. {_cell(r.question.text)}: {_cell('; '.join(r.notes))}"
                  for r in noted]
        lines.append("")

    lines += [
        "## Expected values and where they came from",
        "",
        "Latest annual is the latest ~1 year period in a 10-K, latest quarterly the latest",
        "~3 month period in a 10-Q, cash the latest balance in a 10-K or 10-Q. Across fallback",
        "concepts the latest period end wins.",
        "",
        "| Ticker | Metric | Value | Source fact or filing |",
        "|---|---|---|---|",
    ]
    for ticker in sorted(companies):
        company = companies[ticker]
        if company.error:
            lines.append(f"| {ticker} | all | unavailable | {_cell(company.error)} |")
            continue
        for metric, label in METRIC_LABELS.items():
            fact, filing = company.facts.get(metric), company.filings.get(metric)
            if fact is not None:
                lines.append(
                    f"| {ticker} | {label} | {fmt_usd(fact.value)} | {_cell(fact.provenance)} |")
            elif filing is not None:
                lines.append(
                    f"| {ticker} | {label} | {filing.filed} | {_cell(filing.provenance)} |")
            else:
                lines.append(f"| {ticker} | {label} | not reported | |")
    return "\n".join(lines) + "\n"


# -- modes ------------------------------------------------------------------------------


def all_questions() -> list[Question]:
    return [Question(number, category, metric, tuple(tickers), text)
            for number, (category, metric, tickers, text) in enumerate(QUESTIONS, 1)]


def make_edgar(args: argparse.Namespace) -> Edgar:
    if args.no_cache:
        edgar = Edgar(None, 0)
    else:
        cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else (
            Path(tempfile.gettempdir()) / "deskrelay_synthetic_edgar_cache")
        edgar = Edgar(cache_dir, args.cache_ttl)
    print(f"SEC User-Agent: {edgar.user_agent_origin}", flush=True)
    return edgar


def print_expected(questions: list[Question], companies: dict[str, Company]) -> int:
    missing = 0
    for question in questions:
        expects, problem = expectations(question, companies)
        if problem:
            missing += 1
            print(f"{question.number:>2}. UNAVAILABLE {question.text}")
            print(f"      {problem}")
            continue
        print(f"{question.number:>2}. {question.text}")
        for expect in expects:
            print(f"      {expect.label}: {expect.shown}  [{expect.provenance}]")
            for label, value in expect.alternates:
                print(f"        also accepted: {fmt_usd(value)} ({label})")
    print()
    print(f"{len(questions) - missing}/{len(questions)} questions have EDGAR expected values")
    return 0 if missing == 0 else 1


def run(args: argparse.Namespace) -> int:
    base = args.base.rstrip("/")
    questions = all_questions()
    if args.only:
        wanted = {part.strip().lower() for part in args.only.split(",") if part.strip()}
        questions = [q for q in questions
                     if q.category.lower() in wanted or wanted & {t.lower() for t in q.tickers}]
    if args.limit:
        questions = questions[: args.limit]
    if not questions:
        print("no questions selected")
        return 2
    tickers = sorted({ticker for q in questions for ticker in q.tickers})
    unknown = [ticker for ticker in tickers if ticker not in COMPANIES]
    if unknown:
        print(f"tickers missing from COMPANIES: {unknown}")
        return 2
    concurrency = max(1, min(args.concurrency, MAX_PARALLEL_CHATS))
    if concurrency != args.concurrency:
        print(f"concurrency {args.concurrency} adjusted to {concurrency} "
              f"(cap {MAX_PARALLEL_CHATS} parallel LLM calls)")

    run_started = time.perf_counter()
    edgar = make_edgar(args)
    print(f"Computing expected values from SEC EDGAR for {len(tickers)} tickers ...", flush=True)
    try:
        companies = load_companies(edgar, tickers)
    except EdgarError as error:
        print(f"EDGAR is unreachable: {error}")
        return 2
    edgar_s = time.perf_counter() - run_started
    for company in companies.values():
        if company.error:
            print(f"  {company.ticker}: {company.error}")
    if args.expected_only:
        return print_expected(questions, companies)

    opener = app_opener(base)
    try:
        opener.open(f"{base}/api/health", timeout=10).close()
    except urllib.error.HTTPError:
        pass  # the server answered; the chat endpoint decides
    except Exception as error:
        print(f"cannot reach {base}: {type(error).__name__}: {error}")
        return 2

    run_id = uuid.uuid4().hex[:8]
    print(f"Asking {len(questions)} questions at {base} as {args.user}, "
          f"{concurrency} in parallel ...", flush=True)

    def one(question: Question) -> Result:
        expects, problem = expectations(question, companies)
        if problem:
            return Result(question, [], reasons=[f"expected value unavailable: {problem}"])
        session_id = f"synthetic-{run_id}-{question.number:02d}-{uuid.uuid4().hex[:8]}"
        chat = ask(opener, base, args.user, question.text, session_id, args.timeout)
        return judge(question, expects, chat, args.tolerance, args.accept_rounded)

    chat_started = time.perf_counter()
    results: list[Result] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = {pool.submit(one, question): question for question in questions}
        for future in concurrent.futures.as_completed(futures):
            question = futures[future]
            try:
                result = future.result()
            except Exception as error:  # a bug here must not lose the other answers
                result = Result(question, [],
                                reasons=[f"harness error: {type(error).__name__}: {error}"])
            results.append(result)
            print(f"  [{len(results):>2}/{len(questions)}] {result.status:<5} "
                  f"{result.wall_s:6.1f}s  {question.text}", flush=True)
            for reason in result.reasons:
                print(f"           {reason[:240]}", flush=True)
    results.sort(key=lambda r: r.question.number)

    meta = {
        "when": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
        "base": base, "user": args.user, "concurrency": concurrency,
        "tolerance": args.tolerance, "accept_rounded": args.accept_rounded,
        "edgar_s": edgar_s, "edgar_requests": edgar.requests,
        "edgar_cache_hits": edgar.cache_hits,
        "chat_s": time.perf_counter() - chat_started,
        "total_s": time.perf_counter() - run_started,
    }
    out = Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_report(results, companies, meta), encoding="utf-8")
    passed = sum(r.status == "PASS" for r in results)
    failed = sum(r.status == "FAIL" for r in results)
    print()
    print(f"report written to {out}")
    print(f"SYNTHETIC: {passed} PASS, {failed} FAIL, {len(results) - passed - failed} ERROR "
          f"of {len(results)}")
    return 0 if passed == len(results) else 1


def selftest(args: argparse.Namespace) -> int:
    """Check the parsers offline, then the EDGAR reader on three real tickers."""
    failures: list[str] = []

    def check(condition: Any, what: str, observed: Any = "") -> None:
        if condition:
            print(f"  ok    {what}")
        else:
            failures.append(what)
            print(f"  FAIL  {what}" + (f" -- {observed}" if observed != "" else ""))

    def has(text: str, value: float) -> bool:
        return any(abs(a.value - value) <= 1e-6 * value for a in parse_amounts(text))

    print("[selftest] number parser (format fixtures, not company data)")
    nbsp = chr(0x00A0)
    for text, value in [
        ("total of $1.5B.", 1.5e9), ("was $ 1.5 billion", 1.5e9), ("**$1.50B**", 1.5e9),
        ("1,500 million in", 1.5e9), ("US$1.5bn", 1.5e9), ("USD 1.5 billion", 1.5e9),
        ("1500000000", 1.5e9), ("$1,500,000,000", 1.5e9), ("$2.25 trillion", 2.25e12),
        ("$2.25T", 2.25e12), ("$750M", 7.5e8), ("$750 million", 7.5e8), ("$750mm", 7.5e8),
        ("750.0 millions", 7.5e8), ("($1.5B)", 1.5e9), ("-$1.5B", 1.5e9), ("$1.5 B", 1.5e9),
        ("$1.5-billion", 1.5e9), ("(in millions) total 1,500", 1.5e9),
        ("USD millions: 1,500.0", 1.5e9), ("$12.5K", 12500.0),
        ("$1.5" + nbsp + "billion", 1.5e9),
    ]:
        check(has(text, value), f"{text!r} -> {value:,.0f}",
              [a.value for a in parse_amounts(text)])
    for text, value in [("the 10-K and 10-Q", 1e4), ("FY2025 results", 2.025e9),
                        ("grew 15% to", 15.0), ("4th quarter", 4e12), ("2025 Media", 2.025e9)]:
        check(not has(text, value), f"{text!r} does not yield {value:,.0f}",
              [a.value for a in parse_amounts(text)])

    print("[selftest] date parser")
    for text in ["filed 2026-01-30.", "on January 30, 2026", "Jan. 30th, 2026", "Jan 30 2026",
                 "30 January 2026", "the 30th of January, 2026", "1/30/2026", "01/30/26"]:
        check(parse_dates(text) == {"2026-01-30"}, f"{text!r} -> 2026-01-30", parse_dates(text))
    check(parse_dates("Sept. 5, 2026 and 2026-13-40") == {"2026-09-05"}, "invalid dates dropped",
          parse_dates("Sept. 5, 2026 and 2026-13-40"))

    print("[selftest] matching")
    probe = Expect("TEST", "revenue_annual", "money", value=1.07e9)
    check(check_money(probe, parse_amounts("$1.07 billion"), 0.01).ok, "exact figure matches")
    check(check_money(probe, parse_amounts("about $1,065 million"), 0.01).ok,
          "half a percent off matches")
    check(not check_money(probe, parse_amounts("$1.10 billion"), 0.01).ok,
          "nearly three percent off does not match")
    rounded = check_money(probe, parse_amounts("roughly $1.1 billion"), 0.01)
    check(not rounded.ok and rounded.rounded,
          "a rounded figure is a flagged near miss, not a pass")
    check(not check_money(probe, parse_amounts("in 2025"), 0.01).rounded,
          "a year is not a near miss")
    loss = Expect("TEST", "net_income_annual", "money", value=-1.07e9)
    check(check_money(loss, parse_amounts("a net loss of $1.07 billion"), 0.01).ok,
          "a loss matches on magnitude")

    print("[selftest] event stream and judging")
    chat = Chat()
    reader = SSEReader(chat, time.perf_counter())
    card = {"source": LIVE_SOURCE, "live": True,
            "url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000000.json"}
    for line in [": ping", "event: evidence", "data: " + json.dumps({"cards": [card]}), "",
                 "event: token", 'data: {"t": "It was "}', "", "event: token",
                 'data: {"t": "$1.07 billion."}', "", "event: done",
                 'data: {"answer": "It was $1.07 billion."}', ""]:
        reader.feed(line + "\n")
    question = Question(0, "annual_revenue", "revenue_annual", ("TEST",), "parser probe")
    judged = judge(question, [probe], chat, 0.01, False)
    check(judged.status == "PASS", "a live card, an sec.gov URL and the figure -> PASS",
          judged.reasons)
    check(judged.sec_url_where == "evidence card", "the sec.gov URL is read from the card",
          judged.sec_url_where)
    check("".join(chat.tokens) == "It was $1.07 billion.", "tokens are joined in order")
    check(is_live_card({"source": LIVE_SOURCE}) and not is_live_card({"source": "10-K excerpt"}),
          "a card is live by its source label alone")
    bare = Chat(cards=[{"source": "northstar_brain"}], tokens=["It was $1.07 billion."])
    check(judge(question, [probe], bare, 0.01, False).status == "FAIL",
          "the right figure without live evidence -> FAIL")
    broken = Chat(errors=["boom"])
    check(judge(question, [probe], broken, 0.01, False).status == "ERROR",
          "an error event -> ERROR")
    check(len(all_questions()) >= 36, f"{len(all_questions())} questions defined (36 or more)")
    used = {ticker for q in all_questions() for ticker in q.tickers}
    check(len(used) >= 12 and used <= set(COMPANIES), f"{len(used)} tickers used (12 or more)")

    print("[selftest] SEC EDGAR expected values (AAPL, NVDA, MSFT)")
    edgar = make_edgar(args)
    try:
        companies = load_companies(edgar, ["AAPL", "NVDA", "MSFT"])
    except EdgarError as error:
        companies = {}
        check(False, "EDGAR reachable", error)
    today = date.today().isoformat()
    for ticker, company in companies.items():
        if company.error:
            check(False, f"{ticker}: loaded from EDGAR", company.error)
            continue
        print(f"  {ticker} (CIK {company.cik:010d}, {company.title})")
        for metric in ("revenue_annual", "revenue_quarterly", "net_income_annual",
                       "capex_annual", "cash"):
            fact = company.facts.get(metric)
            check(fact is not None and fact.value > 0, f"{ticker} {METRIC_LABELS[metric]}: "
                  + (f"{fmt_usd(fact.value)} [{fact.provenance}]" if fact else "missing"))
        annual = company.facts.get("revenue_annual")
        quarter = company.facts.get("revenue_quarterly")
        k, q = company.filings.get("filing_10k"), company.filings.get("filing_10q")
        if annual and quarter:
            check(annual.value > quarter.value, f"{ticker}: annual revenue exceeds one quarter's")
            check(annual.start and ANNUAL_DAYS[0] <= _span_days(annual.start, annual.end)
                  <= ANNUAL_DAYS[1], f"{ticker}: annual period is about a year")
            check(quarter.start and QUARTER_DAYS[0] <= _span_days(quarter.start, quarter.end)
                  <= QUARTER_DAYS[1], f"{ticker}: quarterly period is about three months")
        for filing, label in ((k, "10-K"), (q, "10-Q")):
            check(filing is not None and re.fullmatch(r"\d{4}-\d{2}-\d{2}", filing.filed)
                  and filing.filed <= today,
                  f"{ticker} latest {label}: " + (filing.provenance if filing else "missing"))
        if annual and k:
            check(annual.filed == k.filed and annual.accn == k.accn,
                  f"{ticker}: the latest annual revenue comes from the latest 10-K in submissions",
                  f"fact {annual.accn} filed {annual.filed} vs 10-K {k.accn} filed {k.filed}")
        if quarter and q:
            check(quarter.filed == q.filed and quarter.accn == q.accn,
                  f"{ticker}: the latest quarterly revenue comes from the latest 10-Q in "
                  "submissions",
                  f"fact {quarter.accn} filed {quarter.filed} vs 10-Q {q.accn} filed {q.filed}")
        for metric, filing in (("filing_10k", k), ("filing_10q", q)):
            from_facts = company.filings.get(f"{metric}_facts")
            check(filing is not None and from_facts is not None
                  and from_facts.filed == filing.filed,
                  f"{ticker}: {METRIC_LABELS[metric]} agrees between submissions and companyfacts",
                  f"{filing.filed if filing else None} vs "
                  f"{from_facts.filed if from_facts else None}")
        if annual:
            real = Expect(ticker, "revenue_annual", "money", value=annual.value)
            styles = [fmt_usd(annual.value), f"${annual.value / 1e9:.1f} billion",
                      f"{annual.value / 1e6:,.0f} million", f"{annual.value:,.0f}"]
            check(all(check_money(real, parse_amounts(f"Revenue was {s}."), 0.01).ok
                      for s in styles),
                  f"{ticker}: its real annual revenue is recognised in four written styles", styles)
            off = fmt_usd(annual.value * 1.03)
            check(not check_money(real, parse_amounts(f"Revenue was {off}."), 0.01).ok,
                  f"{ticker}: a figure three percent away is rejected")
    print(f"  EDGAR requests: {edgar.requests}, from cache: {edgar.cache_hits}")

    print(f"SELFTEST: {'PASS' if not failures else 'FAIL'}"
          + (f" ({len(failures)} failed)" if failures else ""))
    for failure in failures:
        print(f"  - {failure}")
    return 0 if not failures else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--base", default="http://127.0.0.1:8020", help="app base URL")
    parser.add_argument("--user", default="maya", help="value of the X-User header")
    parser.add_argument("--concurrency", type=int, default=8,
                        help=f"parallel chats (capped at {MAX_PARALLEL_CHATS})")
    parser.add_argument("--out", default="~/deskrelay-shared/synthetic_queries_results.md",
                        help="markdown report path")
    parser.add_argument("--timeout", type=float, default=180.0, help="seconds per chat")
    parser.add_argument("--tolerance", type=float, default=0.01,
                        help="relative tolerance on figures (default 0.01)")
    parser.add_argument("--accept-rounded", action="store_true",
                        help="also pass a figure that equals the expected one at its written "
                             "precision, e.g. 1.1 billion for 1.07 billion")
    parser.add_argument("--only", default="",
                        help="comma-separated categories or tickers to run")
    parser.add_argument("--limit", type=int, default=0, help="run only the first N questions")
    parser.add_argument("--cache-dir", default="", help="EDGAR cache directory (default: tmp)")
    parser.add_argument("--cache-ttl", type=float, default=3600.0,
                        help="seconds an EDGAR response is reused (default 3600)")
    parser.add_argument("--no-cache", action="store_true", help="always refetch from EDGAR")
    parser.add_argument("--selftest", action="store_true",
                        help="check the parsers and the EDGAR reader; needs no app")
    parser.add_argument("--expected-only", action="store_true",
                        help="print the EDGAR expected value for every question and stop")
    args = parser.parse_args(argv)
    return selftest(args) if args.selftest else run(args)


if __name__ == "__main__":
    sys.exit(main())
