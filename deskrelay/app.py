"""DeskRelay HTTP API. The contract is docs/api_contract.md (frozen; additions only).

Run: ``~/deskrelay-venv/bin/uvicorn deskrelay.app:app --port 8000``

The ``X-User`` header names the demo user. ``deskrelay.security.require_user`` checks it
on every ``/api`` route except the bootstrap ones (health, users, models). Tenant and
datasets are derived from that user in ``deskrelay.policy``; nothing the client sends
selects a dataset. ``session_id``
is a client conversation id and is never passed to Cognee. All memory access goes
through ``MemoryGateway``; this module never imports cognee.

The chat's optional ``ticker`` is the company picked in the front end. The demo story
(ticket R-17, the model draft, the corrections) is about one company, Microsoft. While
another company is picked, memory about that story is put aside for the answer, its
evidence and its follow-ups (``without_story``), and the picked company's live SEC
EDGAR cards lead. With no ticker, or the story's own, nothing is put aside.

Additions to the contract: ``POST /api/recall`` (the caller's raw scoped recall),
``GET /api/corrections`` (the caller's visible corrections) and the loopback-only
``POST /api/admin/reset`` (wipe and reseed the demo baseline; it needs the
``X-Confirm-Reset: yes`` header and refuses a request that a proxy relayed). An evidence
card also carries ``text``, the whole recalled text its ``snippet`` is cut from.

A failure reaches a client as a fixed message. The exception text goes to the server
log, redacted, and nowhere else.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, AsyncIterator, Collection, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from deskrelay.answer import NO_MEMORY_ANSWER, AnswerError, stream_answer
from deskrelay.config import DEFAULT_DATA_DIR, REPO_ROOT, ConfigError, Settings, load_settings
from deskrelay.followups import ASKED_CHARS, FollowupSplitter, clean_asked, pick_followups
from deskrelay.live import UNKNOWN_TICKER_ANSWER, normalize_ticker, shown_ticker
from deskrelay.memory import FOUND, MemoryGateway, MemoryGatewayError
from deskrelay.policy import SHARING_ORG, USERS, User, dataset_label, visible_to
from deskrelay.security import DemoUser, install_security, redact_secrets, require_user
from deskrelay.seed import SEEDED_DATASETS, reseed
from deskrelay.store import FAILED, INDEXING, MEMORY_WRITTEN, REMEMBERED, Store

log = logging.getLogger("deskrelay.app")

STATIC_DIR = REPO_ROOT / "static"
STORE_FILE = "deskrelay.sqlite"
# The front end is revalidated on every load (a 304 when unchanged), so a browser never
# runs an old index.html or asset against a new server. index.html also stamps its
# assets with ?v=<build>.
STATIC_CACHE_CONTROL = "no-cache"

OFFLINE_ANSWER = (
    "Memory is offline, so I cannot answer from the firm's memory right now. "
    "No guidance, review code or ticket action is available until it is back."
)
# A company other than the story's is picked, memory holds nothing about it and there
# are no live facts for it either (EDGAR unreachable, or live data switched off).
NO_COMPANY_ANSWER = (
    "Memory holds nothing about {ticker}, and live SEC EDGAR data for it is not "
    "available right now."
)
MEMORY_OK, MEMORY_EMPTY, MEMORY_OFFLINE = "ok", "empty", "offline"
HEALTH_TTL_SECONDS = 3.0
HEALTH_TIMEOUT_SECONDS = 20.0
VERIFY_ATTEMPTS = 3
MAX_CARDS = 8
WARM_STOP_TIMEOUT_SECONDS = 10.0

# What a client is told when something fails. Exception text is logged (redacted) on
# the server; only these fixed messages are stored on a correction or sent out.
ANSWER_UNAVAILABLE = "Answer model unavailable."
MEMORY_WRITE_FAILED = "Memory write failed."
NOT_VERIFIED = (
    "The correction was written, but a verification recall did not return it. "
    "Retry to verify again."
)
NOT_REMEMBERED = "The correction could not be remembered."
RESET_FAILED = "Reset failed."
RESET_IN_PROGRESS = "A reset is in progress. Try again when it has finished."
_PUBLIC_ERRORS = frozenset({MEMORY_WRITE_FAILED, NOT_VERIFIED, NOT_REMEMBERED})

CONFIRM_RESET_HEADER = "X-Confirm-Reset"
# A request carrying one of these was relayed by a proxy.
_PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip")

_RECORD_ID = re.compile(r"\bCOR-[0-9A-F]{8}\b")
_NODE_BLOCK = re.compile(r"__node_content_start__\n(.*?)\n__node_content_end__", re.S)
_METADATA_LINE = re.compile(r"^(?:- [A-Za-z ]+: |[A-Za-z_]+: )")
_CAPEX_TOPIC = re.compile(r"\bcap(?:ital)?[\s-]*ex(?:penditures?)?\b", re.I)
_REVIEW_CODE_IN_TEXT = re.compile(r"\b(?:review\s+)?code[:\s]+([A-Z0-9][A-Z0-9-]{2,23})\b")
_CORRECTION_SOURCE = "correction-"
# The figures a correction replaced and set, as its remembered document records them.
# Line-anchored: the analyst's text is one line, so it cannot forge either line.
_DOCUMENT_OLD_M = re.compile(r"^corrects: ticket \S+ proposed_total_m=(\d+)$", re.M)
_DOCUMENT_NEW_M = re.compile(r"^corrected_total_m: (\d+)$", re.M)


def _story() -> Any:
    """The demo story's EDGAR facts as last cached, or None before the first seed."""
    from deskrelay.edgar_seed import cached_story

    return cached_story()


def _suggested_correction(ticket_id: str) -> str | None:
    """The correction an analyst would write on the story's ticket, with its real figures."""
    from deskrelay.edgar_seed import TICKET_ID

    story = _story()
    return story.correction_text if story is not None and ticket_id == TICKET_ID else None


# --- request bodies -------------------------------------------------------------------


# The bounds of the chat body's ``asked`` list. The front end sends its last 8 questions,
# each cut to 300 characters (static/app.js), so a longer item is cut, never refused.
ASKED_MAX_ITEMS = 20
ASKED_MAX_CHARS = ASKED_CHARS


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    model: str | None = Field(default=None, max_length=100)
    session_id: str | None = Field(default=None, max_length=128)
    # Optional: the session's recent user questions, so follow-ups do not repeat them.
    # Advisory and bounded: more than ASKED_MAX_ITEMS items is a 422. Of the rest only
    # strings count; each is put on one line, stripped of injection markers and cut to
    # ASKED_MAX_CHARS characters, and the newest dozen are kept (``clean_asked``).
    asked: list[Any] | None = Field(default=None, max_length=ASKED_MAX_ITEMS)
    # Optional: the ticker chosen in the front end's company picker (live SEC data).
    ticker: str | None = Field(default=None, max_length=16)

    @field_validator("asked")
    @classmethod
    def _bounded_asked(cls, value: list[Any] | None) -> list[str] | None:
        return None if value is None else clean_asked(value)


class RecallBody(BaseModel):
    query: str = Field(min_length=1, max_length=4000)


class CorrectionBody(BaseModel):
    ticket_id: str = Field(min_length=1, max_length=32)
    text: str = Field(min_length=1, max_length=2000)
    share: Literal["org", "private"]
    review_code: str | None = Field(
        default=None, max_length=24, pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*$"
    )


# --- recall -> evidence ----------------------------------------------------------------


@dataclass
class Recalled:
    """One user's scoped recall, shaped for the API."""

    memory_state: str
    datasets: list[dict[str, Any]]
    cards: list[dict[str, Any]]
    context: str  # the recalled text, labelled by dataset; "" unless memory_state is ok
    recall_s: float
    # What the chat model is given: one memory card per recalled dataset (firm first),
    # and the record ids of the corrections recall returned.
    memories: list[dict[str, str]] = field(default_factory=list)
    corrections: list[str] = field(default_factory=list)


def _blocks(context: str) -> list[str]:
    """The node texts inside a graph context (passages and entity summaries)."""
    blocks = [block.strip() for block in _NODE_BLOCK.findall(context)]
    return [block for block in blocks if block and block != "None"]


def _snippet(block: str, limit: int = 280) -> str:
    """A readable excerpt: headings and ``key: value`` metadata lines dropped."""
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    body = [
        line for line in lines if not line.startswith("#") and not _METADATA_LINE.match(line)
    ]
    text = " ".join(" ".join(body or lines).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def build_cards(contexts: list[Any], sources: list[Any]) -> list[dict[str, Any]]:
    """Evidence cards from what recall returned: one per source document per dataset.

    A correction's card carries its ``record_id``. It is found two ways: the source id
    the correction was remembered under, and the ``record_id:`` line of its text.
    """
    cards: list[dict[str, Any]] = []
    for item in contexts:
        if item.status != FOUND or not item.context:
            continue
        label = dataset_label(item.dataset)
        blocks = _blocks(item.context)
        fallback = max(blocks, key=len) if blocks else item.context
        seen: set[str] = set()

        def add(source: str, block: str | None, record_id: str | None) -> None:
            if source in seen:
                return
            seen.add(source)
            whole = (block or fallback).strip()
            card: dict[str, Any] = {
                "dataset": label,
                "source": source,
                "snippet": _snippet(whole),
                "text": whole,  # nothing cut: what the evidence dialog shows
            }
            if record_id:
                card["record_id"] = record_id
            cards.append(card)

        for source in sources:
            if source.dataset != item.dataset:
                continue
            name = source.source_id or source.document or label
            record_id = None
            if name.startswith(_CORRECTION_SOURCE):
                found = _RECORD_ID.search(name)
                record_id = found.group(0) if found else None
            needle = f"record_id: {record_id}" if record_id else f"Source ID: {name}"
            block = next((b for b in blocks if needle in b), None)
            if block is None and record_id:
                block = next((b for b in blocks if record_id in b), None)
            add(name, block, record_id)

        for record_id in dict.fromkeys(_RECORD_ID.findall(item.context)):
            block = next((b for b in blocks if f"record_id: {record_id}" in b), None)
            block = block or next((b for b in blocks if record_id in b), None)
            add(f"{_CORRECTION_SOURCE}{record_id}", block, record_id)

        if not seen:
            add(label, None, None)
    cards.sort(key=lambda card: "record_id" not in card)  # corrections first; stable
    return cards[:MAX_CARDS]


# --- the picked company and the demo story ------------------------------------------------
#
# Everything seeded for the demo and every correction is about one company: the story's
# (Microsoft). A chat that carries another company's ticker is about that company, so
# what memory holds on the story is put aside for it.


def story_ticker() -> str:
    """The ticker of the demo story's company (``MSFT``), as EDGAR writes it."""
    from deskrelay.edgar_seed import TICKER

    story = _story()
    return (story.ticker if story is not None else TICKER).upper()


def picks_another_company(ticker: str | None) -> bool:
    """True when ``ticker`` names a company other than the story's.

    False for no ticker and for the story's own in any letter case. A value that cannot
    be a ticker at all is "another company" too: it certainly is not the story's.
    """
    text = (ticker or "").strip()
    return bool(text) and normalize_ticker(text) != story_ticker()


@lru_cache(maxsize=8)
def _story_pattern(terms: tuple[str, ...]) -> re.Pattern[str]:
    words = "|".join(re.escape(term) for term in sorted(set(terms), key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9])(?:{words})(?![A-Za-z0-9])", re.IGNORECASE)


def about_story(text: Any) -> bool:
    """True when ``text`` names the demo story.

    The story's company or ticker (Microsoft, MSFT), its ticket (R-17) or the id of a
    source seeded for it (``edgar-msft-capex``, the ticket, the model draft, Meridian's
    note). A correction's document names the company and the ticket, so it matches too.
    """
    from deskrelay.edgar_seed import (
        COMPANY, MERIDIAN_NOTE_SOURCE_ID, MODEL_DRAFT_SOURCE_ID, PUBLIC_SOURCE_ID, TICKER,
        TICKET_ID, TICKET_SOURCE_ID,
    )

    terms = (COMPANY, TICKER, TICKET_ID, PUBLIC_SOURCE_ID, TICKET_SOURCE_ID,
             MODEL_DRAFT_SOURCE_ID, MERIDIAN_NOTE_SOURCE_ID)
    story = _story()
    if story is not None:
        terms += (story.company, story.ticker)
    return _story_pattern(terms).search(str(text or "")) is not None


def without_story(recalled: Recalled, story_records: Collection[str] = ()) -> Recalled:
    """``recalled`` with the memory about the demo story put aside.

    For a chat about another company. The unit is a dataset's whole recalled context,
    not a passage inside it: a graph context mixes a document's passages with entity
    nodes and relationship lines taken from it, and those often carry a figure without
    naming the company, so dropping only the passages that say "Microsoft" would leave
    its numbers behind, unattributed. A dataset is put aside when its context or one of
    its evidence cards names the story (``about_story``) or when one of its cards is a
    correction in ``story_records`` (the corrections the ledger files under the story's
    ticket). Its memory card, its evidence cards and its corrections go together.

    What is left describes memory for this chat: ``empty`` when nothing is. An offline
    or already empty recall is returned as it is.
    """
    if recalled.memory_state != MEMORY_OK:
        return recalled
    records = set(story_records)
    aside = {card["dataset"] for card in recalled.memories if about_story(card["context"])}
    for card in recalled.cards:
        named = " ".join(str(card.get(key) or "") for key in ("source", "snippet", "text"))
        if card.get("record_id") in records or about_story(named):
            aside.add(card["dataset"])
    if not aside:
        return recalled
    memories = [card for card in recalled.memories if card["dataset"] not in aside]
    cards = [card for card in recalled.cards if card["dataset"] not in aside]
    return replace(
        recalled,
        memory_state=MEMORY_OK if memories else MEMORY_EMPTY,
        datasets=[
            {**item, "state": MEMORY_EMPTY, "context": ""} if item["dataset"] in aside else item
            for item in recalled.datasets
        ],
        cards=cards,
        context="\n\n".join(f"[{card['dataset']}]\n{card['context']}" for card in memories),
        memories=memories,
        corrections=[card["record_id"] for card in cards if card.get("record_id")],
    )


def capex_summary(question: str, answer: str, recalled: Recalled,
                  ticker: str | None = None) -> dict[str, Any] | None:
    """The reconciled capex breakdown, when the answer is that reconciliation.

    Every number is one of the story's EDGAR facts (``deskrelay.edgar_seed``): the
    fiscal-year total, the first quarter inside it (``pilot_m``, the contract's name for
    the component) and the rest of the year (``core_m``). Present only when the question
    or answer concerns the story company's capex, the recalled evidence holds the
    filing's total and its first-quarter component, the answer itself states the total,
    and no uncorrected firm draft governs (a draft claiming the double-counted sum with
    no approved correction in evidence means the answer is the draft's figure).

    ``ticker`` is the company picked in the front end, if any. The breakdown is the
    story company's, so it is never given while another company is picked.
    """
    from deskrelay.edgar_seed import mentions

    story = _story()
    if story is None or picks_another_company(ticker):
        return None
    text = f"{question}\n{answer}"
    if not _CAPEX_TOPIC.search(text):
        return None
    context = recalled.context
    if not story.is_about(f"{text}\n{context}"):
        return None
    if not (mentions(context, story.total_m) and mentions(context, story.component_m)):
        return None
    corrected = any(card.get("record_id") for card in recalled.cards)
    if mentions(context, story.wrong_m) and not corrected:
        return None
    if not mentions(answer, story.total_m):
        return None
    return story.capex()


def correction_document(
    *, record_id: str, user: User, share: str, ticket: dict[str, Any], text: str,
    review_code: str, corrected_total_m: int, on: str,
) -> str:
    """What is remembered: one prose sentence block, then ``key: value`` lines."""
    scope = (
        f"shared with {user.org} analysts" if share == "org" else f"kept private by {user.name}"
    )
    ticket_id, proposed = ticket["id"], ticket["proposed_total_m"]
    story = _story()
    subject = f"{story.company} fiscal year {story.fiscal_year}" if story is not None else "the"
    return (
        f"Approved analyst correction {record_id} on {subject} capital expenditure "
        f"(capex) for ticket {ticket_id}, approved by {user.name} of {user.org} Research on "
        f"{on} and {scope}: {text} This correction supersedes the research model draft's "
        f"${proposed:,} million total on ticket {ticket_id}: the corrected total capital "
        f"expenditure is ${corrected_total_m:,} million. The review code for this correction "
        f"is {review_code}.\n"
        f"record_id: {record_id}\n"
        f"review_code: {review_code}\n"
        f"corrects: ticket {ticket_id} proposed_total_m={proposed}\n"
        f"corrected_total_m: {corrected_total_m}\n"
        f"date: {on}\n"
    )


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class RevalidatedStaticFiles(StaticFiles):
    """``StaticFiles`` whose files (and their 304s) say ``Cache-Control: no-cache``."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = STATIC_CACHE_CONTROL
        return response


# --- runtime ---------------------------------------------------------------------------


class Runtime:
    """The app's long-lived pieces: gateway, settings, ticket store, background work."""

    def __init__(self, gateway: Any = None, store: Store | None = None,
                 settings: Settings | None = None) -> None:
        self.gateway = gateway if gateway is not None else MemoryGateway(settings)
        self._settings = settings
        self._store = store
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._health: tuple[float, str] | None = None
        self.reset_lock = asyncio.Lock()

    @property
    def settings(self) -> Settings | None:
        """Resolved settings, or None when .env is missing or incomplete."""
        if self._settings is None:
            try:
                self._settings = getattr(self.gateway, "settings", None) or load_settings()
            except ConfigError as error:
                log.warning("Configuration is incomplete: %s", error)
        return self._settings

    @property
    def store(self) -> Store:
        if self._store is None:
            settings = self.settings
            data_dir = settings.data_dir if settings else (REPO_ROOT / DEFAULT_DATA_DIR).resolve()
            self._store = Store(Path(data_dir) / STORE_FILE)
        return self._store

    @property
    def chat_models(self) -> tuple[str, ...]:
        settings = self.settings
        return tuple(settings.chat_models) if settings else ()

    def redact(self, text: str) -> str:
        """``text`` with key values masked, whether or not the settings could be loaded.

        The configured key values go first, when there are settings to name them. Then
        ``redact_secrets``, which needs no settings: it masks secret-named environment
        values, anything shaped like a provider key and bearer tokens.
        """
        cleaned = str(text)
        try:
            settings = self.settings
        except Exception:  # redaction must never depend on configuration loading
            settings = None
        if settings is not None:
            cleaned = settings.redact(cleaned)
        return redact_secrets(cleaned)

    # -- memory ------------------------------------------------------------------

    async def memory_status(self) -> str:
        now = time.monotonic()
        if self._health and now - self._health[0] < HEALTH_TTL_SECONDS:
            return self._health[1]
        try:
            await asyncio.wait_for(self.gateway.ping(), timeout=HEALTH_TIMEOUT_SECONDS)
            status = MEMORY_OK
        except Exception as error:  # offline is an answer here, never a 500
            log.warning("Memory health check failed: %s", self.redact(type(error).__name__))
            status = MEMORY_OFFLINE
        self._health = (time.monotonic(), status)
        return status

    async def warm_up(self) -> None:
        """Load Cognee and open the seeded stores before the first request needs them.

        The first recall after a start is several times slower than the next one. Only
        the real gateway is warmed; a failure here is logged and changes nothing.
        """
        await self.memory_status()
        if not isinstance(self.gateway, MemoryGateway):
            return
        story = _story()
        subject = story.company if story is not None else "Total"
        try:
            await self.gateway.recall(f"{subject} capital expenditure", list(SEEDED_DATASETS))
        except Exception as error:
            log.warning("Warm-up recall failed: %s", self.redact(type(error).__name__))

    async def recall_for(self, user: User, query: str) -> Recalled:
        """Recall from exactly ``user``'s datasets. A failure is ``offline``, never ``ok``."""
        started = time.perf_counter()
        allowed = user.datasets
        try:
            result = await self.gateway.recall(query, allowed)
        except Exception as error:
            log.warning(
                "Recall failed for %s: %s", user.id, self.redact(f"{type(error).__name__}: {error}")
            )
            self._health = None  # the next health check must look again, not reuse "ok"
            return Recalled(MEMORY_OFFLINE, [], [], "", round(time.perf_counter() - started, 2))

        contexts = [item for item in result.contexts if item.dataset in allowed]
        sources = [source for source in result.sources if source.dataset in allowed]
        found = [item for item in contexts if item.status == FOUND and item.context]
        datasets = [
            {
                "dataset": dataset_label(item.dataset),
                "state": MEMORY_OK if item in found else MEMORY_EMPTY,
                "context": item.context if item in found else "",
                "seconds": item.seconds,
            }
            for item in contexts
        ]
        cards = build_cards(found, sources)
        # Firm memory first, then private notes, then the public record: one memory
        # card per dataset, which deskrelay.answer fences as data before the model.
        tier = {user.firm_dataset: 0, user.private_dataset: 1}
        memories = [
            {"dataset": dataset_label(item.dataset), "context": item.context}
            for item in sorted(found, key=lambda item: tier.get(item.dataset, 2))
        ]
        return Recalled(
            memory_state=MEMORY_OK if found else MEMORY_EMPTY,
            datasets=datasets,
            cards=cards,
            context="\n\n".join(f"[{card['dataset']}]\n{card['context']}" for card in memories),
            recall_s=round(time.perf_counter() - started, 2),
            memories=memories,
            # What recall itself established: which approved corrections came back.
            corrections=[card["record_id"] for card in cards if card.get("record_id")],
        )

    def story_records(self, record_ids: Collection[str]) -> set[str]:
        """Which of the recalled corrections the ledger files under the story's ticket.

        The ledger is the record of what a correction corrects. A failed read is logged
        and leaves the answer to what the correction's own text says (``about_story``).
        """
        from deskrelay.edgar_seed import TICKET_ID

        found: set[str] = set()
        try:
            for record_id in record_ids:
                row = self.store.get_correction(record_id)
                if row is not None and row["ticket_id"] == TICKET_ID:
                    found.add(record_id)
        except Exception as error:
            log.warning("Correction ledger read failed: %s", type(error).__name__)
        return found

    # -- corrections ---------------------------------------------------------------

    def start_indexing(self, record_id: str) -> None:
        """Run the correction's pipeline in the background; a no-op while one is in flight."""
        task = self._tasks.get(record_id)
        if task is not None and not task.done():
            return
        task = asyncio.get_running_loop().create_task(self._index(record_id))
        self._tasks[record_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(record_id, None))

    def indexing_now(self, record_id: str) -> bool:
        task = self._tasks.get(record_id)
        return task is not None and not task.done()

    async def drain(self) -> None:
        tasks = [task for task in self._tasks.values() if not task.done()]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _index(self, record_id: str) -> None:
        """Memory write (once), a verifying recall, then the ticket action (once).

        The ticket is acted on only after memory holds the correction and a recall has
        returned its record id, immediately before ``remembered`` is set: a correction
        that fails never approves R-17. Each step records that it happened (the write as
        ``memory_state``, the ticket action as pending -> committed in one transaction),
        so a retry resumes where the last run stopped and repeats nothing.
        """
        store = self.store
        failure = MEMORY_WRITE_FAILED
        try:
            correction = store.get_correction(record_id)
            if correction is None:
                return
            if correction["memory_state"] != MEMORY_WRITTEN:
                await self.gateway.remember(
                    correction["document"], correction["dataset"],
                    f"{_CORRECTION_SOURCE}{record_id}",
                )
                store.set_memory_written(record_id)
            failure = NOT_VERIFIED
            if not await self._verify(correction):
                store.set_status(record_id, FAILED, NOT_VERIFIED)
                return
            failure = NOT_REMEMBERED
            # Applies the note and the approval only while the action is pending, so
            # reaching this line again on a retry changes nothing.
            store.commit_ticket_action(record_id)
            store.set_status(record_id, REMEMBERED)
        except Exception as error:
            # The exception text stays in the server log. The ledger, which the API
            # serves, gets the fixed message for the step that failed.
            log.error(
                "Indexing %s failed: %s", record_id,
                self.redact(f"{type(error).__name__}: {error}"),
            )
            store.set_status(record_id, FAILED, failure)

    async def _verify(self, correction: dict[str, Any]) -> bool:
        """True once a recall on the correction's dataset returns its record id."""
        record_id, dataset = correction["record_id"], correction["dataset"]
        story = _story()
        whose = f"{story.company}'s" if story is not None else "the"
        queries = (
            f"What is {whose} total capex? Approved analyst correction {record_id}",
            correction["text"],
            f"Approved analyst correction {record_id} review code {correction['review_code']}",
        )
        for attempt in range(VERIFY_ATTEMPTS):
            result = await self.gateway.recall(queries[attempt % len(queries)], [dataset])
            in_sources = any(
                (source.source_id or "") == f"{_CORRECTION_SOURCE}{record_id}"
                for source in result.sources
            )
            if in_sources or record_id in result.context:
                return True
            if attempt + 1 < VERIFY_ATTEMPTS:
                await asyncio.sleep(1.0)
        return False


def _correction_view(user: User, correction: dict[str, Any], *, full: bool = False) -> dict[str, Any]:
    author = USERS.get(correction["user_id"], user)
    view: dict[str, Any] = {
        "record_id": correction["record_id"],
        "status": correction["status"],
        "visible_to": visible_to(author, correction["share"]),
        "review_code": correction["review_code"],
    }
    if correction["error"]:
        # Fixed messages only. Anything else in the ledger (a build that stored exception
        # text there) is served as the generic one.
        stored = correction["error"]
        view["error"] = stored if stored in _PUBLIC_ERRORS else MEMORY_WRITE_FAILED
    if correction["remembered_at"]:
        view["seconds"] = round(correction["remembered_at"] - correction["created_at"], 2)
    if full:
        view.update(
            share=correction["share"], text=correction["text"],
            ticket_id=correction["ticket_id"], created_by=correction["user_id"],
            dataset=dataset_label(correction["dataset"]),
            # For the inline "corrected figure" tooltip: who, when and why. The rows are
            # already only the caller's visible corrections, so nothing here crosses firms.
            author=(
                USERS[correction["user_id"]].name
                if correction["user_id"] in USERS else correction["user_id"]
            ),
            reason=correction["text"],
            created_at=datetime.fromtimestamp(
                correction["created_at"], tz=timezone.utc
            ).isoformat(timespec="seconds"),
        )
        # The old and new figures ($ millions) exactly as stored with the correction.
        document = correction["document"] or ""
        for key, pattern in (("old_value_m", _DOCUMENT_OLD_M), ("new_value_m", _DOCUMENT_NEW_M)):
            found = pattern.search(document)
            if found:
                view[key] = int(found.group(1))
    return view


def _is_loopback(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host in {"127.0.0.1", "::1", "localhost", "testclient"}


def _is_proxied(request: Request) -> bool:
    """True when a proxy relayed the request, so its peer address is the proxy's.

    Behind a reverse proxy on the same host every caller looks like 127.0.0.1.
    """
    return any(name in request.headers for name in _PROXY_HEADERS)


# --- app -------------------------------------------------------------------------------


def create_app(gateway: Any = None, store: Store | None = None,
               settings: Settings | None = None) -> FastAPI:
    runtime = Runtime(gateway, store, settings)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        # Load Cognee before the first request so the first chat is not the slow one.
        warm = asyncio.get_running_loop().create_task(runtime.warm_up())
        # Likewise fill the EDGAR cache for the picker presets (never blocks start-up).
        live_data = getattr(application.state, "live", None)
        edgar_warm = None
        if live_data is not None:
            from deskrelay.live import PREWARM_TICKERS
            edgar_warm = asyncio.get_running_loop().create_task(live_data.prewarm(PREWARM_TICKERS))
        try:
            yield
        finally:
            if edgar_warm is not None:
                edgar_warm.cancel()
            # Stop the warm-up and wait until it has stopped before the gateway closes,
            # so nothing is still recalling through a gateway that is being closed.
            warm.cancel()
            await asyncio.wait({warm}, timeout=WARM_STOP_TIMEOUT_SECONDS)
            await runtime.drain()
            with_close = getattr(runtime.gateway, "close", None)
            if with_close is not None:
                try:
                    await with_close()
                except Exception:
                    pass

    # /docs and /redoc load from a CDN, which the self-only CSP blocks, so they are off.
    app = FastAPI(title="DeskRelay", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    # Security headers, the request body limit and the generic 500 handler: installed
    # before any route or mount, as deskrelay.security asks.
    install_security(app)
    app.state.runtime = runtime

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, error: StarletteHTTPException) -> JSONResponse:
        return JSONResponse({"detail": str(error.detail)}, status_code=error.status_code,
                            headers=getattr(error, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
        problems = []
        for item in error.errors():
            where = ".".join(str(part) for part in item.get("loc", ())[1:]) or "body"
            problems.append(f"{where}: {item.get('msg', 'invalid')}")
        return JSONResponse({"detail": "; ".join(problems) or "Invalid request."}, status_code=422)

    # Any other exception: install_security's handler answers 500 with a fixed body.

    def policy_user(demo: DemoUser) -> User:
        """The policy user behind the persona ``require_user`` let in.

        The ``DemoUser`` is the identity. The firm and the datasets it may read or write
        come from ``deskrelay.policy`` for that id, never from the request.
        """
        user = USERS.get(demo.id)
        if user is None or user.org != demo.org:
            raise HTTPException(status_code=403, detail="Unknown user.")
        return user

    def visible_correction(record_id: str, user: User) -> dict[str, Any]:
        correction = runtime.store.get_correction(record_id)
        if correction is not None:
            shared = correction["share"] == "org" and correction["org"] == user.org
            if shared or correction["user_id"] == user.id:
                return correction
        raise HTTPException(status_code=404, detail="Correction not found.")

    def refuse_during_reset() -> None:
        """409 while a reset holds the lock: it is about to wipe what a write would add."""
        if runtime.reset_lock.locked():
            raise HTTPException(status_code=409, detail=RESET_IN_PROGRESS)

    # -- read-only -----------------------------------------------------------------

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "memory": await runtime.memory_status()}

    @app.get("/api/users")
    async def users() -> list[dict[str, str]]:
        return [user.public() for user in USERS.values()]

    @app.get("/api/models")
    async def models() -> dict[str, Any]:
        names = runtime.chat_models
        if not names:
            raise HTTPException(status_code=503, detail="No chat model is configured.")
        return {"default": names[0], "models": list(names)}

    @app.get("/api/tickets/{ticket_id}")
    async def ticket(ticket_id: str,
                     demo: DemoUser = Depends(require_user)) -> dict[str, Any]:
        user = policy_user(demo)
        found = runtime.store.get_ticket(ticket_id, user.org)
        if found is None:
            raise HTTPException(status_code=404, detail="Ticket not found.")
        # Optional addition to the contract: the correction text with the real figures,
        # which the front end offers as the analyst's draft.
        suggested = _suggested_correction(found["id"])
        if suggested:
            found["suggested_correction"] = suggested
        return found

    # -- chat ------------------------------------------------------------------------

    @app.post("/api/recall")
    async def recall(body: RecallBody,
                     demo: DemoUser = Depends(require_user)) -> dict[str, Any]:
        user = policy_user(demo)
        if not body.query.strip():
            raise HTTPException(status_code=422, detail="query: must not be blank")
        recalled = await runtime.recall_for(user, body.query.strip())
        return {
            "memory_state": recalled.memory_state,
            "datasets": recalled.datasets,
            "cards": recalled.cards,
            "recall_s": recalled.recall_s,
        }

    # Live SEC EDGAR facts for real public companies named in a question
    # (deskrelay.live): the shared public layer, the same for every analyst and never
    # written to a dataset. On for the real app; an app built around an injected
    # gateway (tests, scripts) has none unless it sets app.state.live itself. Imported
    # here so the feature stays in this one hunk.
    from deskrelay.answer import live_addendum
    from deskrelay.live import TICKER_PARAM, LiveData, live_enabled

    app.state.live = LiveData() if gateway is None and live_enabled() else None
    bad_ticker = "ticker: must be 1 to 6 letters, '.' or '-'"

    @app.get("/api/company")
    async def company(ticker: str = "",
                      demo: DemoUser = Depends(require_user)) -> dict[str, Any]:
        """Resolve a picked ticker to its SEC registrant, for the company picker.

        Public data, the same for every firm, read from EDGAR's ticker list (cached a
        day). It still needs a persona, like every route that is not a bootstrap one:
        a lookup makes this server call the SEC. ``found`` is false for a ticker EDGAR
        does not list; ``unavailable`` is added when the list could not be read at all,
        which is not the same as "no such company".
        """
        policy_user(demo)
        ticker = ticker.strip()
        if not TICKER_PARAM.fullmatch(ticker):
            raise HTTPException(status_code=422, detail=bad_ticker)
        shown = ticker.upper()
        source = getattr(app.state, "live", None)
        if source is None:
            return {"ticker": shown, "found": False, "unavailable": True}
        try:
            found = await source.company(ticker)
        except Exception as error:  # the reason is a class name; it stays in the log
            log.warning("Company lookup failed: %s", type(error).__name__)
            return {"ticker": shown, "found": False, "unavailable": True}
        if found is None:
            return {"ticker": shown, "found": False}
        return {"ticker": found.ticker, "name": found.title, "cik": f"{found.cik:010d}",
                "found": True}

    @app.post("/api/chat")
    async def chat(body: ChatBody,
                   demo: DemoUser = Depends(require_user)) -> StreamingResponse:
        user = policy_user(demo)
        message = body.message.strip()
        if not message:
            raise HTTPException(status_code=422, detail="message: must not be blank")
        ticker = (body.ticker or "").strip() or None  # blank means no company is picked
        if ticker is not None and not TICKER_PARAM.fullmatch(ticker):
            raise HTTPException(status_code=422, detail=bad_ticker)
        # A picked company other than the story's: the chat is about that company.
        other_company = picks_another_company(ticker)
        picked_name = (normalize_ticker(ticker) or shown_ticker(ticker)) if ticker else ""
        names = runtime.chat_models
        requested = (body.model or "").strip() or None  # blank means the default model
        model = requested or (names[0] if names else None)
        if requested is not None and requested not in names:
            raise HTTPException(status_code=400, detail="Unknown model. See GET /api/models.")
        # body.session_id is a client conversation id only. It is not used for recall
        # and is never passed to Cognee, so no memory lane is shared between sessions.

        live_source = getattr(app.state, "live", None)
        asked = body.asked or []  # cleaned and bounded by ChatBody

        async def events() -> AsyncIterator[str]:
            # Live SEC EDGAR facts are looked up beside recall. When the question names
            # no real public company and no ticker is picked, the lookup returns None,
            # and every event below is exactly what it was before live data existed.
            # A picked ticker counts as named, first, whatever the question says.
            picked = {"ticker": ticker} if ticker is not None else {}
            live_task = (
                asyncio.ensure_future(live_source.lookup(message, **picked))
                if live_source is not None else None
            )
            try:
                recalled = await runtime.recall_for(user, message)
                live = None
                if live_task is not None:
                    try:
                        live = await live_task
                    except Exception as error:  # live data is an extra, never fatal
                        log.warning("Live lookup failed: %s", type(error).__name__)
                live_cards = live.evidence_cards() if live is not None else []
                live_memories = live.memory_cards() if live is not None else []
                # The picked ticker, when EDGAR's list was read and does not hold it.
                unknown = getattr(live, "unknown", None) if live is not None else None
                followup_scope: dict[str, Any] = {}
                if other_company:
                    # Another company than the story's is picked. What memory holds on
                    # the story (its filing facts, ticket R-17, the draft, corrections)
                    # is put aside, and the picked company's live cards lead.
                    recalled = without_story(
                        recalled, runtime.story_records(recalled.corrections))
                    cards = live_cards + recalled.cards
                    memories = live_memories + recalled.memories
                    # No firm-memory suggestion when the firm holds nothing on this
                    # company, and none about the story unless the question named it.
                    followup_scope["firm_memory"] = bool(recalled.memories)
                    if not about_story(message):
                        followup_scope["avoid"] = about_story
                else:
                    # Live cards follow the memory cards.
                    cards = recalled.cards + live_cards
                    memories = recalled.memories + live_memories
                if unknown:
                    cards = live_cards  # the answer rests on nothing but that finding
                # memory_state describes memory only.
                yield sse("evidence", {"memory_state": recalled.memory_state, "cards": cards})
                answer_s, used_model = 0.0, None
                followups: list[str] = []
                if unknown:
                    # No company to answer about: said plainly, and no model is asked.
                    answer = UNKNOWN_TICKER_ANSWER.format(ticker=unknown)
                    yield sse("token", {"t": answer})
                elif recalled.memory_state == MEMORY_OFFLINE:
                    answer = OFFLINE_ANSWER
                    yield sse("token", {"t": answer})
                elif recalled.memory_state == MEMORY_EMPTY and not live_memories:
                    answer = (NO_COMPANY_ANSWER.format(ticker=picked_name)
                              if other_company else NO_MEMORY_ANSWER)
                    yield sse("token", {"t": answer})
                else:
                    settings = runtime.settings
                    if settings is None or model is None:
                        yield sse("error", {"message": "No chat model is configured."})
                        return
                    started = time.perf_counter()
                    parts: list[str] = []
                    # Only a question that named a public company (in its text or by
                    # the picked ticker) adds the live note, and only a body that listed
                    # earlier questions passes them on.
                    live_args: dict[str, Any] = {}
                    if live is not None:
                        live_args["live_note"] = live_addendum(
                            live.companies, live.failed, getattr(live, "picked", None))
                    if asked:
                        live_args["asked"] = asked
                    # The model ends its answer with a machine-read follow-ups line.
                    # The splitter holds that line back, so only the answer is streamed.
                    splitter = FollowupSplitter()
                    async for delta in stream_answer(
                        message, memories, settings, model,
                        corrections=recalled.corrections, **live_args,
                    ):
                        shown = splitter.feed(delta)
                        if shown:
                            parts.append(shown)
                            yield sse("token", {"t": shown})
                    shown = splitter.finish()
                    if shown:
                        parts.append(shown)
                        yield sse("token", {"t": shown})
                    answer = "".join(parts).strip()
                    if not answer:
                        raise AnswerError(f"{model} returned no answer before the follow-ups line.")
                    answer_s, used_model = round(time.perf_counter() - started, 2), model
                    # Model suggestions that pass every rule, else deterministic ones.
                    try:
                        followups = pick_followups(
                            splitter.tail, question=message, memories=memories, asked=asked,
                            live=live, corrections=recalled.corrections, **followup_scope,
                        )
                    except Exception as error:  # suggestions are an extra, never fatal
                        log.warning("Follow-ups failed: %s", type(error).__name__)
                done: dict[str, Any] = {
                    "answer": answer,
                    "timing": {"recall_s": recalled.recall_s, "answer_s": answer_s},
                    "memory_state": recalled.memory_state,
                    "model": used_model,
                }
                capex = capex_summary(message, answer, recalled, ticker)
                if capex and recalled.memory_state == MEMORY_OK:
                    done["capex"] = capex
                if live is not None and (live.companies or unknown):
                    done["live"] = live.done_field()
                if followups:
                    done["followups"] = followups
                    yield sse("followups", {"items": followups})
                yield sse("done", done)
            except AnswerError as error:
                # The provider's error text stays in the server log.
                log.warning("Answer failed for %s: %s", user.id, runtime.redact(str(error)))
                yield sse("error", {"message": ANSWER_UNAVAILABLE})
            except Exception as error:
                log.error(
                    "Chat failed for %s: %s", user.id,
                    runtime.redact(f"{type(error).__name__}: {error}"),
                )
                yield sse("error", {"message": "The answer could not be completed."})
            finally:
                if live_task is not None and not live_task.done():
                    live_task.cancel()

        return StreamingResponse(
            events(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # -- corrections -----------------------------------------------------------------

    @app.get("/api/corrections")
    async def corrections(demo: DemoUser = Depends(require_user)) -> list[dict[str, Any]]:
        user = policy_user(demo)
        return [
            _correction_view(user, row, full=True)
            for row in runtime.store.list_corrections(user.id, user.org)
        ]

    @app.post("/api/corrections", status_code=202)
    async def create_correction(body: CorrectionBody,
                                demo: DemoUser = Depends(require_user)) -> dict[str, Any]:
        user = policy_user(demo)
        refuse_during_reset()
        if body.share == "org" and user.org != SHARING_ORG:
            raise HTTPException(
                status_code=403,
                detail=f"Only {SHARING_ORG} analysts can share a correction with the "
                       f"{SHARING_ORG} brain.",
            )
        ticket_row = runtime.store.ticket_row(body.ticket_id, user.org)
        if ticket_row is None:
            raise HTTPException(status_code=404, detail="Ticket not found.")
        # One line: the analyst's text cannot forge the key: value lines that follow it.
        text = " ".join(body.text.split())
        if not text:
            raise HTTPException(status_code=422, detail="text: must not be blank")
        if _RECORD_ID.search(text):
            raise HTTPException(status_code=422, detail="text: must not contain a record id")
        record_id = f"COR-{uuid.uuid4().hex[:8].upper()}"
        parsed = _REVIEW_CODE_IN_TEXT.search(text)
        review_code = (
            body.review_code or (parsed.group(1) if parsed else None)
            or f"RC-{uuid.uuid4().hex[:6].upper()}"
        )
        corrected = ticket_row["reconciled_total_m"]
        org_share = body.share == "org"
        runtime.store.create_correction(
            record_id=record_id, user_id=user.id, org=user.org, ticket_id=ticket_row["id"],
            text=text, share=body.share,
            dataset=user.firm_dataset if org_share else user.private_dataset,
            review_code=review_code,
            document=correction_document(
                record_id=record_id, user=user, share=body.share, ticket=ticket_row, text=text,
                review_code=review_code, corrected_total_m=corrected,
                on=date.today().isoformat(),
            ),
            # Only a correction shared with the firm acts on the firm's ticket.
            ticket_note=(
                f"[{record_id}] Approved by {user.name}: corrected total ${corrected:,}M "
                f"(draft proposed ${ticket_row['proposed_total_m']:,}M). {text} "
                f"Review code {review_code}."
            ) if org_share else None,
            corrected_total_m=corrected,
        )
        runtime.start_indexing(record_id)
        return {"record_id": record_id, "status": INDEXING,
                "visible_to": visible_to(user, body.share), "review_code": review_code}

    @app.get("/api/corrections/{record_id}")
    async def correction(record_id: str,
                         demo: DemoUser = Depends(require_user)) -> dict[str, Any]:
        user = policy_user(demo)
        return _correction_view(user, visible_correction(record_id, user))

    @app.post("/api/corrections/{record_id}/retry", status_code=202)
    async def retry_correction(record_id: str,
                               demo: DemoUser = Depends(require_user)) -> dict[str, Any]:
        user = policy_user(demo)
        refuse_during_reset()
        found = visible_correction(record_id, user)
        if found["status"] != REMEMBERED and not runtime.indexing_now(record_id):
            runtime.store.set_status(record_id, INDEXING)
            runtime.start_indexing(record_id)
            found = visible_correction(record_id, user)
        return _correction_view(user, found)

    # -- demo baseline ---------------------------------------------------------------

    @app.post("/api/admin/reset")
    async def admin_reset(request: Request,
                          demo: DemoUser = Depends(require_user)) -> dict[str, Any]:
        """Wipe and reseed every dataset and the ticket store.

        Only for a direct loopback client that sends ``X-Confirm-Reset: yes``. A request
        with a forwarding header came through a proxy, so its loopback address is the
        proxy's and says nothing about the caller: it is refused.
        """
        policy_user(demo)
        disabled = os.environ.get("DESKRELAY_DISABLE_RESET", "").strip().lower()
        if (disabled in {"1", "true", "yes", "on"} or _is_proxied(request)
                or not _is_loopback(request)):
            raise HTTPException(status_code=403, detail="Reset is only available locally.")
        if request.headers.get(CONFIRM_RESET_HEADER, "").strip() != "yes":
            raise HTTPException(
                status_code=403, detail=f"Reset needs the {CONFIRM_RESET_HEADER}: yes header."
            )
        async with runtime.reset_lock:
            await runtime.drain()
            try:
                summary = await reseed(runtime.gateway, runtime.store)
            except MemoryGatewayError as error:
                log.error("Reset failed: %s", runtime.redact(f"{type(error).__name__}: {error}"))
                raise HTTPException(status_code=503, detail=RESET_FAILED)
            finally:
                runtime._health = None  # whatever happened, look at memory again
        # Datasets go out under their contract labels: user_maya is maya_private.
        summary["forgotten"] = [dataset_label(name) for name in summary.get("forgotten", [])]
        return {"status": "ok", **summary}

    # -- static front end --------------------------------------------------------------

    if STATIC_DIR.is_dir():
        # Assets are served under /static and index.html at / only. Nothing is mounted
        # at "/", so an unknown /api path or method gets the router's JSON 404 or 405,
        # never a static-file response.
        app.mount("/static", RevalidatedStaticFiles(directory=STATIC_DIR), name="static")
        index_file = STATIC_DIR / "index.html"

        @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False,
                       response_class=FileResponse)
        async def index() -> FileResponse:
            if not index_file.is_file():
                raise HTTPException(status_code=404, detail="Not Found")
            return FileResponse(index_file, headers={"Cache-Control": STATIC_CACHE_CONTROL})

    return app


app = create_app()
