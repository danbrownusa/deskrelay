"""DeskRelay HTTP API. The contract is docs/api_contract.md (frozen; additions only).

Run: ``~/deskrelay-venv/bin/uvicorn deskrelay.app:app --port 8000``

The ``X-User`` header names the demo user. ``deskrelay.security.require_user`` checks it
on every ``/api`` route except the bootstrap ones (health, users, models). Tenant and
datasets are derived from that user in ``deskrelay.policy``; nothing the client sends
selects a dataset. ``session_id``
is a client conversation id and is never passed to Cognee. All memory access goes
through ``MemoryGateway``; this module never imports cognee.

Additions to the contract: ``POST /api/recall`` (the caller's raw scoped recall),
``GET /api/corrections`` (the caller's visible corrections) and the loopback-only
``POST /api/admin/reset`` (wipe and reseed the demo baseline).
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
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, AsyncIterator, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from deskrelay.answer import NO_MEMORY_ANSWER, AnswerError, stream_answer
from deskrelay.config import DEFAULT_DATA_DIR, REPO_ROOT, ConfigError, Settings, load_settings
from deskrelay.memory import FOUND, MemoryGateway, MemoryGatewayError
from deskrelay.policy import SHARING_ORG, USERS, User, dataset_label, public_text, visible_to
from deskrelay.security import DemoUser, install_security, require_user
from deskrelay.seed import SEEDED_DATASETS, reseed
from deskrelay.store import COMMITTED, FAILED, INDEXING, MEMORY_WRITTEN, PENDING, REMEMBERED, Store

log = logging.getLogger("deskrelay.app")

STATIC_DIR = REPO_ROOT / "static"
STORE_FILE = "deskrelay.sqlite"

OFFLINE_ANSWER = (
    "Memory is offline, so I cannot answer from the firm's memory right now. "
    "No guidance, review code or ticket action is available until it is back."
)
MEMORY_OK, MEMORY_EMPTY, MEMORY_OFFLINE = "ok", "empty", "offline"
HEALTH_TTL_SECONDS = 3.0
HEALTH_TIMEOUT_SECONDS = 20.0
VERIFY_ATTEMPTS = 3
MAX_CARDS = 8

_RECORD_ID = re.compile(r"\bCOR-[0-9A-F]{8}\b")
_NODE_BLOCK = re.compile(r"__node_content_start__\n(.*?)\n__node_content_end__", re.S)
_METADATA_LINE = re.compile(r"^(?:- [A-Za-z ]+: |[A-Za-z_]+: )")
_CAPEX_TOPIC = re.compile(r"\bcap(?:ital)?[\s-]*ex(?:penditures?)?\b", re.I)
_REVIEW_CODE_IN_TEXT = re.compile(r"\b(?:review\s+)?code[:\s]+([A-Z0-9][A-Z0-9-]{2,23})\b")
_CORRECTION_SOURCE = "correction-"


def _money(amount: int) -> re.Pattern[str]:
    return re.compile(rf"\$\s*{amount}(?:\.0+)?\s*(?:million|mn|m)\b", re.I)


# --- request bodies -------------------------------------------------------------------


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    model: str | None = Field(default=None, max_length=100)
    session_id: str | None = Field(default=None, max_length=128)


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
            card: dict[str, Any] = {
                "dataset": label,
                "source": source,
                "snippet": _snippet(block or fallback),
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


def capex_summary(question: str, answer: str, recalled: Recalled) -> dict[str, int] | None:
    """The reconciled Voltara capex breakdown, when the answer is that reconciliation.

    Present only when the question or answer concerns Voltara capex, the recalled
    evidence holds the filing's $80M total and $20M pilot, the answer itself states the
    $80M total, and no uncorrected firm draft governs (a draft claiming $100M with no
    approved correction in evidence means the answer is the draft's figure).
    """
    text = f"{question}\n{answer}"
    if not _CAPEX_TOPIC.search(text):
        return None
    if "voltara" not in f"{text}\n{recalled.context}".lower():
        return None
    if not (_money(80).search(recalled.context) and _money(20).search(recalled.context)):
        return None
    corrected = any(card.get("record_id") for card in recalled.cards)
    if _money(100).search(recalled.context) and not corrected:
        return None
    if not _money(80).search(answer):
        return None
    total, pilot = 80, 20
    return {"core_m": total - pilot, "pilot_m": pilot, "total_m": total}


def correction_document(
    *, record_id: str, user: User, share: str, ticket: dict[str, Any], text: str,
    review_code: str, corrected_total_m: int, on: str,
) -> str:
    """What is remembered: one prose sentence block, then ``key: value`` lines."""
    scope = (
        f"shared with {user.org} analysts" if share == "org" else f"kept private by {user.name}"
    )
    ticket_id, proposed = ticket["id"], ticket["proposed_total_m"]
    return (
        f"Approved analyst correction {record_id} on Voltara Motors capital expenditure "
        f"(capex) for ticket {ticket_id}, approved by {user.name} of {user.org} Research on "
        f"{on} and {scope}: {text} This correction supersedes the research model draft's "
        f"${proposed} million total on ticket {ticket_id}: the corrected total capital "
        f"expenditure is ${corrected_total_m} million. The review code for this correction "
        f"is {review_code}.\n"
        f"record_id: {record_id}\n"
        f"review_code: {review_code}\n"
        f"corrects: ticket {ticket_id} proposed_total_m={proposed}\n"
        f"corrected_total_m: {corrected_total_m}\n"
        f"date: {on}\n"
    )


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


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
        settings = self.settings
        return settings.redact(text) if settings else text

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
        try:
            await self.gateway.recall("Voltara capital expenditure", list(SEEDED_DATASETS))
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
        """Ticket action (once), then memory write (once), then a verifying recall.

        ``remembered`` is set only after a recall returns the record id. Each step
        records that it happened, so a retry resumes where the last run stopped.
        """
        store = self.store
        try:
            correction = store.get_correction(record_id)
            if correction is None:
                return
            if store.ticket_action_state(record_id) == PENDING:
                store.commit_ticket_action(record_id)
            if correction["memory_state"] != MEMORY_WRITTEN:
                await self.gateway.remember(
                    correction["document"], correction["dataset"],
                    f"{_CORRECTION_SOURCE}{record_id}",
                )
                store.set_memory_written(record_id)
            if await self._verify(correction):
                store.set_status(record_id, REMEMBERED)
            else:
                store.set_status(
                    record_id, FAILED,
                    "The correction was written, but a verification recall did not return "
                    "it. Retry to verify again.",
                )
        except MemoryGatewayError as error:
            store.set_status(record_id, FAILED, self.redact(str(error))[:500])
        except Exception as error:
            log.error("Indexing %s failed: %s", record_id, self.redact(type(error).__name__))
            store.set_status(record_id, FAILED, "The correction could not be remembered.")

    async def _verify(self, correction: dict[str, Any]) -> bool:
        """True once a recall on the correction's dataset returns its record id."""
        record_id, dataset = correction["record_id"], correction["dataset"]
        queries = (
            f"What is Voltara's total capex? Approved analyst correction {record_id}",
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
        view["error"] = public_text(correction["error"])
    if correction["remembered_at"]:
        view["seconds"] = round(correction["remembered_at"] - correction["created_at"], 2)
    if full:
        view.update(
            share=correction["share"], text=correction["text"],
            ticket_id=correction["ticket_id"], created_by=correction["user_id"],
            dataset=dataset_label(correction["dataset"]),
        )
    return view


def _is_loopback(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host in {"127.0.0.1", "::1", "localhost", "testclient"}


# --- app -------------------------------------------------------------------------------


def create_app(gateway: Any = None, store: Store | None = None,
               settings: Settings | None = None) -> FastAPI:
    runtime = Runtime(gateway, store, settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Load Cognee before the first request so the first chat is not the slow one.
        warm = asyncio.get_running_loop().create_task(runtime.warm_up())
        try:
            yield
        finally:
            warm.cancel()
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
    from deskrelay.live import LiveData, live_enabled

    app.state.live = LiveData() if gateway is None and live_enabled() else None

    @app.post("/api/chat")
    async def chat(body: ChatBody,
                   demo: DemoUser = Depends(require_user)) -> StreamingResponse:
        user = policy_user(demo)
        message = body.message.strip()
        if not message:
            raise HTTPException(status_code=422, detail="message: must not be blank")
        names = runtime.chat_models
        requested = (body.model or "").strip() or None  # blank means the default model
        model = requested or (names[0] if names else None)
        if requested is not None and requested not in names:
            raise HTTPException(status_code=400, detail="Unknown model. See GET /api/models.")
        # body.session_id is a client conversation id only. It is not used for recall
        # and is never passed to Cognee, so no memory lane is shared between sessions.

        live_source = getattr(app.state, "live", None)

        async def events() -> AsyncIterator[str]:
            # Live SEC EDGAR facts are looked up beside recall. When the question names
            # no real public company the lookup returns None, and every event below is
            # exactly what it was before live data existed.
            live_task = (
                asyncio.ensure_future(live_source.lookup(message))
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
                # Live cards follow the memory cards; memory_state describes memory only.
                live_cards = live.evidence_cards() if live is not None else []
                live_memories = live.memory_cards() if live is not None else []
                yield sse("evidence", {"memory_state": recalled.memory_state,
                                       "cards": recalled.cards + live_cards})
                answer_s, used_model = 0.0, None
                if recalled.memory_state == MEMORY_OFFLINE and not live_memories:
                    answer = OFFLINE_ANSWER
                    yield sse("token", {"t": answer})
                elif recalled.memory_state == MEMORY_EMPTY and not live_memories:
                    answer = NO_MEMORY_ANSWER
                    yield sse("token", {"t": answer})
                else:
                    settings = runtime.settings
                    if settings is None or model is None:
                        yield sse("error", {"message": "No chat model is configured."})
                        return
                    started = time.perf_counter()
                    parts: list[str] = []
                    # Only a question that named a public company adds the live note.
                    live_args = (
                        {"live_note": live_addendum(live.companies, live.failed)}
                        if live is not None else {}
                    )
                    async for delta in stream_answer(
                        message, recalled.memories + live_memories, settings, model,
                        corrections=recalled.corrections, **live_args,
                    ):
                        parts.append(delta)
                        yield sse("token", {"t": delta})
                    answer = "".join(parts).strip()
                    answer_s, used_model = round(time.perf_counter() - started, 2), model
                done: dict[str, Any] = {
                    "answer": answer,
                    "timing": {"recall_s": recalled.recall_s, "answer_s": answer_s},
                    "memory_state": recalled.memory_state,
                    "model": used_model,
                }
                capex = capex_summary(message, answer, recalled)
                if capex and recalled.memory_state == MEMORY_OK:
                    done["capex"] = capex
                if live is not None and live.companies:
                    done["live"] = live.done_field()
                yield sse("done", done)
            except AnswerError as error:
                yield sse("error", {"message": runtime.redact(str(error))[:500]})
            except Exception as error:
                log.error("Chat failed: %s", runtime.redact(type(error).__name__))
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
                f"[{record_id}] Approved by {user.name}: corrected total ${corrected}M "
                f"(draft proposed ${ticket_row['proposed_total_m']}M). {text} "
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
        """Wipe and reseed every dataset and the ticket store. Loopback clients only."""
        policy_user(demo)
        disabled = os.environ.get("DESKRELAY_DISABLE_RESET", "").strip().lower()
        if disabled in {"1", "true", "yes", "on"} or not _is_loopback(request):
            raise HTTPException(status_code=403, detail="Reset is only available locally.")
        async with runtime.reset_lock:
            await runtime.drain()
            try:
                summary = await reseed(runtime.gateway, runtime.store)
            except MemoryGatewayError as error:
                raise HTTPException(
                    status_code=503, detail=public_text(runtime.redact(str(error)))[:500]
                )
            runtime._health = None
        # Datasets go out under their contract labels: user_maya is maya_private.
        summary["forgotten"] = [dataset_label(name) for name in summary.get("forgotten", [])]
        return {"status": "ok", **summary}

    # -- static front end --------------------------------------------------------------

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
        # Last: everything that is not an API route is the front end (index.html at /).
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="frontend")
    return app


app = create_app()
