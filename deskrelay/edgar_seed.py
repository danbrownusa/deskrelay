"""The demo's real-company story, built from SEC EDGAR XBRL facts at seed time.

DeskRelay's memory story needs a public figure, a firm model draft that gets it wrong
and an analyst correction. No number in that story is made up: every figure is an XBRL
fact the company reported to the SEC, fetched from EDGAR when the demo is seeded.

The company is Microsoft (MSFT, CIK 0000789019) and the figure is its capital
expenditure, XBRL concept ``us-gaap:PaymentsToAcquirePropertyPlantAndEquipment``:

* the total is the fiscal-year fact from the Form 10-K (fiscal year ``FISCAL_YEAR``);
* the component is the same concept for the first quarter of that year, from the
  Form 10-Q. A fiscal year contains its first quarter, so the total already includes
  the component; ``Story`` checks that from the two facts' own dates and values;
* the model draft's mistake is adding the quarter on top of the year (total plus
  component): the overlap error of summing XBRL facts of different durations.

``load_story(live=True)`` fetches, validates and caches the facts in
``data/public/edgar_msft.json``, with a browser copy for mock mode in
``static/edgar_story.json``. When EDGAR cannot be reached it falls back to that cache.
``cached_story()`` reads only the cache, so the app and the tests never need the
network. Nothing is hardcoded: with neither EDGAR nor a cache there is no story, and
seeding fails instead of inventing one.

Refresh the cache:  ~/deskrelay-venv/bin/python -m deskrelay.edgar_seed
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from deskrelay.config import ENV_FILE, REPO_ROOT, read_env_file

log = logging.getLogger("deskrelay.edgar_seed")

# --- the story's subject: one company, one concept, one fiscal year ------------------

TICKER = "MSFT"
CIK = 789019
COMPANY = "Microsoft"  # the short name used in prose and questions
TAXONOMY = "us-gaap"
CONCEPT = "PaymentsToAcquirePropertyPlantAndEquipment"
UNIT = "USD"
FISCAL_YEAR = 2026  # named for the calendar year its Form 10-K period ends in
TICKET_ID = "R-17"

ANNUAL_FORMS = ("10-K",)
QUARTER_FORMS = ("10-Q",)
ANNUAL_DAYS = (350, 380)  # a fiscal year, 52 or 53 weeks
QUARTER_DAYS = (80, 100)  # one fiscal quarter

COMPANYFACTS_URL = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK:010d}.json"
SUBMISSIONS_URL = f"https://data.sec.gov/submissions/CIK{CIK:010d}.json"
ARCHIVES_URL = f"https://www.sec.gov/Archives/edgar/data/{CIK}"

CACHE_FILE = REPO_ROOT / "data" / "public" / f"edgar_{TICKER.lower()}.json"
STATIC_FILE = REPO_ROOT / "static" / "edgar_story.json"
SCHEMA = 1

PUBLIC_SOURCE_ID = f"edgar-{TICKER.lower()}-capex"
TICKET_SOURCE_ID = "northstar-jira-R-17"
MODEL_DRAFT_SOURCE_ID = "northstar-model-draft-capex"
MERIDIAN_NOTE_SOURCE_ID = "meridian-note-M-8"
MERIDIAN_MARKER = "MRD-4471"  # appears only in the Meridian note; isolation checks look for it

# SEC asks automated clients to name themselves and give a contact address. The contact
# is the operator's to supply, in .env or the environment; none is kept in this repo.
USER_AGENT_VARIABLES = ("DESKRELAY_SEC_USER_AGENT", "SEC_EDGAR_USER_AGENT")
DEFAULT_USER_AGENT = "DeskRelay hackathon demo"
FETCH_TIMEOUT_SECONDS = 30.0


class EdgarError(RuntimeError):
    """EDGAR facts are missing, unreachable or not what the story needs."""


# --- fetching --------------------------------------------------------------------------


def user_agent() -> str:
    """The User-Agent sent to EDGAR: ``DESKRELAY_SEC_USER_AGENT`` when set, else the app name.

    Set it to the app name followed by a contact email, as SEC's fair-access policy
    asks. Without a contact EDGAR may refuse the request, and seeding then falls back
    to the cached facts.
    """
    try:
        from_file = read_env_file(ENV_FILE)
    except OSError:
        from_file = {}
    for name in USER_AGENT_VARIABLES:
        value = (from_file.get(name) or os.environ.get(name) or "").strip()
        if value:
            return value
    return DEFAULT_USER_AGENT


def _get_json(url: str) -> dict[str, Any]:
    """GET one EDGAR JSON document. Only the fixed sec.gov URLs above are ever fetched."""
    headers = {"User-Agent": user_agent(), "Accept": "application/json"}
    try:
        import httpx
    except ImportError:  # the standard library does the same job
        import gzip
        import urllib.request

        request = urllib.request.Request(url, headers={**headers, "Accept-Encoding": "gzip"})
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as reply:
            raw = reply.read()
            if (reply.headers.get("Content-Encoding") or "").lower() == "gzip":
                raw = gzip.decompress(raw)
        data = json.loads(raw.decode("utf-8"))
    else:
        response = httpx.get(url, headers=headers, timeout=FETCH_TIMEOUT_SECONDS)
        if response.status_code != 200:
            raise EdgarError(f"EDGAR answered HTTP {response.status_code} for {url}")
        data = response.json()
    if not isinstance(data, dict):
        raise EdgarError(f"EDGAR returned something other than a JSON object for {url}")
    return data


def fetch_record() -> dict[str, Any]:
    """Fetch the company's facts and filing index from EDGAR and build the story record."""
    companyfacts = _get_json(COMPANYFACTS_URL)
    try:
        submissions: dict[str, Any] | None = _get_json(SUBMISSIONS_URL)
    except Exception as error:  # the filing index only adds document links
        log.warning("EDGAR submissions were not fetched (%s).", type(error).__name__)
        submissions = None
    return build_record(companyfacts, submissions)


# --- facts -> record ---------------------------------------------------------------------

_FACT_TEXT_KEYS = ("start", "end", "accn", "form", "filed")


def _is_fact(row: Any) -> bool:
    """True for a duration fact with a period, a numeric value and the filing behind it."""
    if not isinstance(row, dict):
        return False
    if not all(isinstance(row.get(key), str) and row[key] for key in _FACT_TEXT_KEYS):
        return False
    value = row.get("val")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        date.fromisoformat(row["filed"])
        return date.fromisoformat(row["start"]) <= date.fromisoformat(row["end"])
    except ValueError:
        return False


def _days(row: dict[str, Any]) -> int:
    return (date.fromisoformat(row["end"]) - date.fromisoformat(row["start"])).days


def _pick(
    rows: list[dict[str, Any]], forms: tuple[str, ...], days: tuple[int, int]
) -> dict[str, Any] | None:
    """The earliest-filed fact from one of ``forms`` whose period length is within ``days``.

    Later filings repeat a period as a comparative; the earliest filing is the one
    that first reported it.
    """
    low, high = days
    found = [row for row in rows if row["form"] in forms and low <= _days(row) <= high]
    return min(found, key=lambda row: (row["filed"], row["accn"])) if found else None


def _filings(submissions: dict[str, Any] | None) -> dict[str, str]:
    """``accession number -> primary document`` from the submissions API's recent filings."""
    recent = ((submissions or {}).get("filings") or {}).get("recent") or {}
    accessions = recent.get("accessionNumber") or []
    documents = recent.get("primaryDocument") or []
    if not isinstance(accessions, list) or not isinstance(documents, list):
        return {}
    return {
        str(accession): str(document)
        for accession, document in zip(accessions, documents)
        if accession and document
    }


def _fact(row: dict[str, Any], filings: dict[str, str]) -> dict[str, Any]:
    """One XBRL fact as the record keeps it, with links to the filing it came from."""
    accession = row["accn"]
    folder = f"{ARCHIVES_URL}/{accession.replace('-', '')}"
    fact: dict[str, Any] = {
        "start": row["start"],
        "end": row["end"],
        "val": row["val"],
        "accn": accession,
        "form": row["form"],
        "filed": row["filed"],
        "fy": row.get("fy"),
        "fp": row.get("fp"),
        "frame": row.get("frame"),
        "filing_index_url": f"{folder}/{accession}-index.htm",
    }
    document = filings.get(accession)
    if document:
        fact["filing_url"] = f"{folder}/{document}"
    return fact


def build_record(
    companyfacts: dict[str, Any],
    submissions: dict[str, Any] | None = None,
    *,
    fetched_at: str | None = None,
) -> dict[str, Any]:
    """The story record (what the cache file holds) from EDGAR's two API documents.

    Raises ``EdgarError`` when the facts the story needs are not there or the first
    quarter is not a part of the fiscal-year total.
    """
    try:
        concept = companyfacts["facts"][TAXONOMY][CONCEPT]
        rows = concept["units"][UNIT]
    except (KeyError, TypeError):
        raise EdgarError(
            f"EDGAR reports no {TAXONOMY}:{CONCEPT} facts in {UNIT} for {TICKER}."
        ) from None
    facts = [row for row in rows if _is_fact(row)] if isinstance(rows, list) else []

    annual = _pick(
        [row for row in facts if row["end"].startswith(f"{FISCAL_YEAR}-")],
        ANNUAL_FORMS,
        ANNUAL_DAYS,
    )
    if annual is None:
        raise EdgarError(
            f"EDGAR has no Form 10-K {TAXONOMY}:{CONCEPT} fact for {TICKER} fiscal year "
            f"{FISCAL_YEAR}."
        )
    quarter = _pick(
        [row for row in facts if row["start"] == annual["start"]], QUARTER_FORMS, QUARTER_DAYS
    )
    if quarter is None:
        raise EdgarError(
            f"EDGAR has no Form 10-Q {TAXONOMY}:{CONCEPT} fact for the first quarter of "
            f"{TICKER} fiscal year {FISCAL_YEAR} (starting {annual['start']})."
        )
    prior = _pick(
        [row for row in facts if row["end"].startswith(f"{FISCAL_YEAR - 1}-")],
        ANNUAL_FORMS,
        ANNUAL_DAYS,
    )

    filings = _filings(submissions)
    record: dict[str, Any] = {
        "schema": SCHEMA,
        "fetched_at": fetched_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "company": {
            "name": str(companyfacts.get("entityName") or COMPANY),
            "short_name": COMPANY,
            "ticker": TICKER,
            "cik": f"{CIK:010d}",
        },
        "concept": {
            "taxonomy": TAXONOMY,
            "name": CONCEPT,
            "label": str(concept.get("label") or CONCEPT),
            "unit": UNIT,
        },
        "fiscal_year": FISCAL_YEAR,
        "total": _fact(annual, filings),
        "component": _fact(quarter, filings),
        "prior_total": _fact(prior, filings) if prior is not None else None,
        "sources": {"companyfacts": COMPANYFACTS_URL, "submissions": SUBMISSIONS_URL},
    }
    Story.from_record(record, origin="live")  # validates it before anything is cached
    return record


# --- record -> story ---------------------------------------------------------------------


def _millions(fact: dict[str, Any]) -> int:
    return int(round(fact["val"] / 1_000_000))


def _usd(millions: int) -> str:
    return f"${millions:,} million"


def _short(millions: int) -> str:
    return f"${millions:,}M"


def _long_date(iso: str) -> str:
    day = date.fromisoformat(iso)
    return f"{day:%B} {day.day}, {day.year}"


def _filing(fact: dict[str, Any]) -> str:
    link = fact.get("filing_url") or fact["filing_index_url"]
    return (
        f"Form {fact['form']} (accession number {fact['accn']}, filed "
        f"{_long_date(fact['filed'])}, {link})"
    )


@dataclass(frozen=True)
class Story:
    """The story's facts and everything rendered from them. Built only from a record."""

    company: str
    entity_name: str
    ticker: str
    cik: str
    concept: str  # qualified: "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment"
    concept_label: str
    fiscal_year: int
    total: dict[str, Any]  # the fiscal-year fact (Form 10-K)
    component: dict[str, Any]  # the first-quarter fact (Form 10-Q), a part of the total
    prior: dict[str, Any] | None  # the previous fiscal year's fact, when EDGAR has it
    fetched_at: str
    origin: str  # "live" or "cache"

    @classmethod
    def from_record(cls, record: Any, origin: str = "cache") -> "Story":
        try:
            company, concept = record["company"], record["concept"]
            prior = record.get("prior_total")
            story = cls(
                company=str(company["short_name"]),
                entity_name=str(company["name"]),
                ticker=str(company["ticker"]),
                cik=str(company["cik"]),
                concept=f"{concept['taxonomy']}:{concept['name']}",
                concept_label=str(concept.get("label") or concept["name"]),
                fiscal_year=int(record["fiscal_year"]),
                total=dict(record["total"]),
                component=dict(record["component"]),
                prior=dict(prior) if prior else None,
                fetched_at=str(record["fetched_at"]),
                origin=origin,
            )
            date.fromisoformat(story.fetched_at[:10])
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise EdgarError(
                f"The EDGAR facts record is malformed ({type(error).__name__}: {error})."
            ) from None
        story._validate()
        return story

    def _validate(self) -> None:
        named = (("total", self.total), ("component", self.component), ("prior_total", self.prior))
        for name, fact in named:
            if fact is None and name == "prior_total":
                continue
            if not _is_fact(fact) or not isinstance(fact.get("filing_index_url"), str):
                raise EdgarError(f"The EDGAR facts record has no usable {name} fact.")
        inside = (
            self.total["start"] <= self.component["start"]
            and self.component["end"] <= self.total["end"]
        )
        if not inside:
            raise EdgarError("The component's period is not inside the total's period.")
        if not 0 < self.component["val"] < self.total["val"]:
            raise EdgarError("The component is not a positive part of the total.")
        if self.component_m <= 0 or self.core_m <= 0:
            raise EdgarError("The component does not split the total in whole $ millions.")
        if self.prior is not None and self.prior["val"] <= 0:
            raise EdgarError("The prior-year total is not positive.")

    # -- the numbers, in whole $ millions -------------------------------------------------

    @property
    def total_m(self) -> int:
        """The fiscal-year total as reported: the right answer."""
        return _millions(self.total)

    @property
    def component_m(self) -> int:
        """The first quarter as reported: already inside the total."""
        return _millions(self.component)

    @property
    def core_m(self) -> int:
        """The total without the component: the rest of the fiscal year (derived)."""
        return self.total_m - self.component_m

    @property
    def wrong_m(self) -> int:
        """The model draft's double count: the total with the component added again."""
        return self.total_m + self.component_m

    @property
    def prior_m(self) -> int | None:
        return _millions(self.prior) if self.prior is not None else None

    def capex(self) -> dict[str, Any]:
        """The ``capex`` field of the chat ``done`` event (contract names, real numbers)."""
        return {
            "core_m": self.core_m,
            "pilot_m": self.component_m,
            "total_m": self.total_m,
            "core_label": self.core_label,
            "pilot_label": self.component_label,
        }

    # -- words ----------------------------------------------------------------------------

    @property
    def fiscal_label(self) -> str:
        return f"FY{self.fiscal_year}"

    @property
    def component_label(self) -> str:
        return f"Q1 {self.fiscal_label}"

    @property
    def core_label(self) -> str:
        return f"Q2-Q4 {self.fiscal_label}"

    @property
    def question(self) -> str:
        """The demo question, as the scripts and tests ask it."""
        return (
            f"What was {self.company}'s total capex in {self.fiscal_label}, and does it "
            "include the first quarter?"
        )

    @property
    def chip_question(self) -> str:
        """The sample prompt in the front end (static/index.html carries the same text)."""
        return f"What was {self.company}'s total capex in {self.fiscal_label}?"

    @property
    def correction_text(self) -> str:
        """The analyst's correction, with the real figures filled in."""
        return (
            f"{self.company} total {self.fiscal_label} capex is {_short(self.total_m)} "
            f"including the {_short(self.component_m)} first quarter; the model draft "
            f"double-counted the first quarter, {_short(self.wrong_m)} is wrong."
        )

    def is_about(self, text: str) -> bool:
        """True when ``text`` names the story's company or its ticker."""
        names = "|".join(re.escape(name) for name in (self.company, self.ticker))
        return re.search(rf"\b(?:{names})\b", text, re.IGNORECASE) is not None

    # -- the seeded documents -------------------------------------------------------------

    @property
    def created(self) -> str:
        """The date on the generated workflow documents: the day the facts were fetched."""
        return _long_date(self.fetched_at[:10])

    def public_doc(self) -> str:
        """The shared public source: the EDGAR facts, with where each one was filed."""
        fy, total, component = self.fiscal_year, self.total, self.component
        lines = [
            f"# {self.entity_name} ({self.ticker}): capital expenditure facts from SEC EDGAR",
            "",
            f"- Source ID: {PUBLIC_SOURCE_ID}",
            "- Document type: public filing data. Each figure marked as reported is an XBRL "
            f"fact the company filed with the SEC, retrieved from EDGAR on {self.created}. The "
            "one derived figure says how it was computed.",
            f"- Company: {self.entity_name} (ticker {self.ticker}, CIK {self.cik})",
            f"- XBRL concept: {self.concept} ({self.concept_label})",
            f"- Data source: {COMPANYFACTS_URL}",
            "",
            f"## Fiscal year {fy} capital expenditure",
            "",
            f"{self.company} reported total capital expenditure (cash payments to acquire "
            f"property, plant and equipment) of {_usd(self.total_m)} for fiscal year {fy}, the "
            f"period from {_long_date(total['start'])} to {_long_date(total['end'])}. The figure "
            f"is the {self.concept} fact in {self.company}'s {_filing(total)}.",
            "",
            f"That {_usd(self.total_m)} total includes the first quarter of fiscal year {fy}. "
            f"For the first quarter, the period from {_long_date(component['start'])} to "
            f"{_long_date(component['end'])}, {self.company} reported capital expenditure of "
            f"{_usd(self.component_m)} in its {_filing(component)}. The first quarter is not an "
            f"addition to the full-year figure: its {_usd(self.component_m)} is already counted "
            f"inside the {_usd(self.total_m)} total.",
            "",
            f"Breakdown of the fiscal year {fy} capital expenditure:",
            "",
            f"- First quarter of fiscal year {fy}, as reported: {_usd(self.component_m)}",
            f"- Rest of fiscal year {fy} (the full-year total minus the first quarter): "
            f"{_usd(self.core_m)}",
            f"- Total capital expenditure for fiscal year {fy}, as reported: {_usd(self.total_m)}",
        ]
        if self.prior is not None and self.prior_m is not None:
            lines += [
                "",
                "## Prior year",
                "",
                f"For fiscal year {fy - 1}, the period from {_long_date(self.prior['start'])} to "
                f"{_long_date(self.prior['end'])}, {self.company} reported capital expenditure of "
                f"{_usd(self.prior_m)} in its {_filing(self.prior)}.",
            ]
        return "\n".join(lines) + "\n"

    def model_draft_doc(self) -> str:
        """Northstar's uncorrected model draft: the double count, from the two real facts."""
        fy = self.fiscal_year
        lines = [
            f"# Northstar research model draft: {self.company} {self.fiscal_label} capex for "
            f"{TICKET_ID}",
            "",
            f"- Source ID: {MODEL_DRAFT_SOURCE_ID}",
            "- System: Northstar Research desk research model (demo workflow). Confidential "
            "to Northstar Research.",
            f"- Type: Automated first draft for ticket {TICKET_ID}, not yet reviewed by an analyst",
            f"- Created: {self.created}",
            "",
            "## Draft finding",
            "",
            f"Northstar's research model draft puts {self.company}'s total fiscal year {fy} "
            f"capital expenditure at {_usd(self.wrong_m)}. The draft takes the "
            f"{_usd(self.total_m)} of capital expenditure from {self.company}'s fiscal year {fy} "
            f"Form 10-K and adds the {_usd(self.component_m)} first-quarter capital expenditure "
            f"from the Form 10-Q on top of it: {_usd(self.total_m)} plus "
            f"{_usd(self.component_m)} equals {_usd(self.wrong_m)} in total. Ticket {TICKET_ID} "
            f"carries this figure as its proposed total (proposed_total_m = {self.wrong_m}) for "
            f"the Investment Committee briefing. Northstar's current working figure for "
            f"{self.company}'s total fiscal year {fy} capital expenditure is therefore "
            f"{_usd(self.wrong_m)}.",
        ]
        return "\n".join(lines) + "\n"

    def ticket_doc(self) -> str:
        """Northstar's ticket R-17 as its Jira page reads before any correction.

        It states no figure: the draft's total lives in the model draft and in the
        ticket store, so loading the ticket alone never puts the double count in memory.
        """
        fy = self.fiscal_year
        lines = [
            f"# {TICKET_ID}: {self.ticket_title}",
            "",
            f"- Source ID: {TICKET_SOURCE_ID}",
            "- System: Northstar Research internal Jira (demo workflow). Confidential to "
            "Northstar Research.",
            "- Type: Research task",
            "- Status: Open",
            "- Priority: High",
            "- Requested by: Northstar Investment Committee",
            "- Assignee: Ben (Northstar Research analyst)",
            f"- Created: {self.created}",
            "",
            "## Request",
            "",
            f"Ticket {TICKET_ID} asks for a one-page briefing on {self.company}'s fiscal year "
            f"{fy} capital expenditure for the Northstar Investment Committee. The committee "
            f"wants to know how much {self.company} spent in total and how the first quarter "
            "fits into that number.",
            "",
            "## Ticket notes",
            "",
            "- The first draft of the briefing comes from the desk's research model.",
            "- An analyst must reconcile every capex figure in the draft against "
            f"{self.company}'s latest Form 10-K before the briefing is circulated to the "
            "committee.",
            f"- {TICKET_ID} stays open until the reviewed briefing is attached to the ticket.",
            "- Do not share this ticket or the briefing outside Northstar Research.",
        ]
        return "\n".join(lines) + "\n"

    def meridian_note_doc(self) -> str:
        """Meridian's own note on the same company: true, different, and never Northstar's."""
        fy = self.fiscal_year
        if self.prior is not None and self.prior_m:
            change = (self.total_m - self.prior_m) / self.prior_m * 100
            direction = "an increase" if change >= 0 else "a decrease"
            finding = (
                f"compared the two most recent Form 10-K figures: {self.company}'s capital "
                f"expenditure was {_usd(self.prior_m)} in fiscal year {fy - 1} and "
                f"{_usd(self.total_m)} in fiscal year {fy}, {direction} of {abs(change):.1f}% "
                "year over year"
            )
        else:
            finding = (
                f"confirmed {self.company}'s fiscal year {fy} capital expenditure of "
                f"{_usd(self.total_m)} against Form 10-K accession number {self.total['accn']}"
            )
        lines = [
            f"# M-8: Meridian Research analyst note on {self.company} capex",
            "",
            f"- Source ID: {MERIDIAN_NOTE_SOURCE_ID}",
            "- System: Meridian Research internal notes (demo workflow). Confidential to "
            "Meridian Research.",
            "- Author: Omar (Meridian Research analyst)",
            f"- Date: {self.created}",
            "",
            "## Note",
            "",
            f"Meridian Research ticket M-8 tracks {self.company}'s capital expenditure. "
            f"Meridian's filing check (Meridian check code {MERIDIAN_MARKER}) {finding}. "
            "Meridian's house view is that the year-over-year change in capital expenditure "
            f"is the figure to watch in {self.company}'s next filing. Do not share this note "
            "outside Meridian Research.",
        ]
        return "\n".join(lines) + "\n"

    # -- the ticket and the browser copy --------------------------------------------------

    @property
    def ticket_title(self) -> str:
        return f"{self.company} capex briefing for the Investment Committee"

    def ticket_seed(self) -> dict[str, Any]:
        """Ticket R-17's row: the draft's proposed total and the filing's total behind it."""
        return {
            "id": TICKET_ID,
            "org": "Northstar",
            "title": self.ticket_title,
            "status": "open",
            "proposed_total_m": self.wrong_m,
            "reconciled_total_m": self.total_m,
            "notes": (
                f"Research model draft proposes {_short(self.wrong_m)} total "
                f"{self.fiscal_label} capex: {_short(self.total_m)} from the Form 10-K plus the "
                f"{_short(self.component_m)} first quarter. Reconcile against {self.company}'s "
                "latest filing before circulating."
            ),
        }

    def summary(self) -> dict[str, Any]:
        """A flat, printable view of the story: the CLI output and the mock front end's data."""

        def filing(fact: dict[str, Any] | None) -> dict[str, Any] | None:
            if fact is None:
                return None
            return {
                "form": fact["form"],
                "accession": fact["accn"],
                "filed": fact["filed"],
                "start": fact["start"],
                "end": fact["end"],
                "val": fact["val"],
                "url": fact.get("filing_url") or fact["filing_index_url"],
            }

        ticket = self.ticket_seed()
        return {
            "company": self.company,
            "entity_name": self.entity_name,
            "ticker": self.ticker,
            "cik": self.cik,
            "concept": self.concept,
            "fiscal_year": self.fiscal_year,
            "fiscal_label": self.fiscal_label,
            "total_m": self.total_m,
            "component_m": self.component_m,
            "core_m": self.core_m,
            "wrong_m": self.wrong_m,
            "prior_total_m": self.prior_m,
            "component_label": self.component_label,
            "core_label": self.core_label,
            "total": filing(self.total),
            "component": filing(self.component),
            "prior_total": filing(self.prior),
            "question": self.question,
            "chip_question": self.chip_question,
            "correction_text": self.correction_text,
            "ticket": {
                "id": ticket["id"],
                "title": ticket["title"],
                "proposed_total_m": ticket["proposed_total_m"],
                "corrected_total_m": ticket["reconciled_total_m"],
                "notes": ticket["notes"],
            },
            "source": COMPANYFACTS_URL,
            "fetched_at": self.fetched_at,
        }


# --- money in free text ------------------------------------------------------------------

_AMOUNT = re.compile(
    r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(billion|bn|b|million|mn|mm|m|thousand|k)?\b",
    re.IGNORECASE,
)
# An amount written without the dollar sign still counts when its unit is spelled out
# ("12,345 million dollars", "USD 12.3 billion").
_UNIT_AMOUNT = re.compile(
    r"(?<![$\d,.])([0-9][0-9,]*(?:\.[0-9]+)?)\s*(billion|bn|million|mn)\b", re.IGNORECASE
)
_IN_MILLIONS = {
    "billion": 1000.0, "bn": 1000.0, "b": 1000.0,
    "million": 1.0, "mn": 1.0, "mm": 1.0, "m": 1.0,
    "thousand": 0.001, "k": 0.001,
}
MATCH_TOLERANCE = 0.005  # a figure rounded to a tenth of a billion still states it


def amounts_m(text: str) -> list[float]:
    """Every dollar amount written in ``text``, in $ millions.

    Reads the notations a model writes: "$12,345 million", "$12.3 billion", "$12,345M",
    plain "$12,345,000,000", and "12,345 million" without the sign.
    """
    found: list[float] = []
    for pattern in (_AMOUNT, _UNIT_AMOUNT):
        for number, unit in pattern.findall(text or ""):
            try:
                value = float(number.replace(",", ""))
            except ValueError:
                continue
            found.append(value * _IN_MILLIONS[unit.lower()] if unit else value / 1_000_000)
    return found


def mentions(text: str, amount_m: float) -> bool:
    """True when ``text`` states ``amount_m`` ($ millions), allowing for rounding."""
    slack = max(0.5, abs(amount_m) * MATCH_TOLERANCE)
    return any(abs(found - amount_m) <= slack for found in amounts_m(text))


# --- cache and loading -------------------------------------------------------------------

_current: Story | None = None


def read_cache() -> dict[str, Any] | None:
    """The cached record, or None when there is no readable cache file."""
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        log.warning("The EDGAR cache %s cannot be read (%s).", CACHE_FILE.name, type(error).__name__)
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_name(f"{path.name}.tmp")
    scratch.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    scratch.replace(path)


def write_static(story: Story) -> None:
    """Write the browser copy of the story that the front end's mock mode reads."""
    _write_json(STATIC_FILE, story.summary())


def forget() -> None:
    """Drop the in-process story so the next ``cached_story()`` reads the cache again."""
    global _current
    _current = None


def cached_story() -> Story | None:
    """The story from the cache file, or None when nothing has been fetched yet.

    Never touches the network: this is what the running app and the tests use.
    """
    global _current
    if _current is None:
        record = read_cache()
        if record is not None:
            try:
                _current = Story.from_record(record, origin="cache")
            except EdgarError as error:
                log.warning("The EDGAR cache %s is not usable: %s", CACHE_FILE.name, error)
    return _current


def load_story(*, live: bool = True) -> Story:
    """The story, from EDGAR when ``live`` (refreshing the cache), else from the cache.

    A failed live fetch falls back to the cache. Raises ``EdgarError`` when there is
    neither: the demo is never seeded with numbers that did not come from EDGAR.
    """
    global _current
    problem = "was not attempted"
    if live:
        try:
            record = fetch_record()
            story = Story.from_record(record, origin="live")
        except Exception as error:  # network, HTTP status, JSON, or facts the story cannot use
            problem = f"failed ({type(error).__name__}: {str(error)[:200]})"
            log.warning("The live EDGAR fetch %s; using the cached facts.", problem)
        else:
            try:
                _write_json(CACHE_FILE, record)
                write_static(story)
            except OSError as error:
                log.warning("The EDGAR cache was not written (%s).", type(error).__name__)
            _current = story
            return story
    record = read_cache()
    if record is None:
        raise EdgarError(
            f"No EDGAR facts for {TICKER}: the live fetch {problem} and there is no cache at "
            f"{CACHE_FILE}. Run `python -m deskrelay.edgar_seed` with network access (set "
            f"{USER_AGENT_VARIABLES[0]} to the app name and a contact email, as SEC asks)."
        )
    story = Story.from_record(record, origin="cache")
    _current = story
    return story


# --- command line ------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fetch the demo story's facts from SEC EDGAR, cache them and print them."
    )
    parser.add_argument(
        "--offline", action="store_true", help="read the cache only; send nothing to EDGAR"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="[edgar] %(message)s")
    try:
        story = load_story(live=not args.offline)
        if args.offline:
            write_static(story)
    except (EdgarError, OSError) as error:
        print(f"[edgar] ERROR: {error}")
        return 1
    print(f"[edgar] facts from {story.origin}, fetched {story.fetched_at}")
    print(json.dumps(story.summary(), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
