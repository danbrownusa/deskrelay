"""MemoryGateway: DeskRelay's single doorway to Cognee.

This is the ONLY module that imports cognee. Agents, API routes and scripts go
through ``MemoryGateway`` so that:

* provider and storage configuration is applied before Cognee loads;
* Cognee calls are serialized per dataset, not globally. Each dataset has its own
  graph and vector store, and those embedded stores can lock-error when a recall
  overlaps a write to the same store. One lock per dataset keeps that safe while a
  query on ``meridian_brain`` never waits behind a slow remember or cognify on
  ``northstar_brain``;
* dataset names for each tenant are built in one place.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Sequence

from deskrelay.config import ConfigError, Settings, load_settings

log = logging.getLogger("deskrelay.memory")

# --- Cognee 1.6.13 signatures --------------------------------------------------------
#
# Confirmed with inspect.signature against the installed package
# (site-packages/cognee/api/v1/{recall,search,remember,add,cognify}) on 2026-12-15.
#
#   recall(query_text, query_type: SearchType | None = None, *,
#          datasets: list[str] | None = None, dataset_ids=None, top_k=15, auto_route=True,
#          scope=None, system_prompt=None, system_prompt_path="answer_simple_question.txt",
#          node_type=NodeSet, node_name=None, node_name_filter_operator="OR",
#          only_context=False, session_id=None, context_profile="qa",
#          record_context_usage=False, wide_search_top_k=None,
#          triplet_distance_penalty=None, feedback_influence=0.0, verbose=False,
#          retriever_specific_config=None, response_model=None, neighborhood_depth=None,
#          neighborhood_seed_top_k=None, include_references=False, tool_connections=None,
#          tools_trigger="always", code_query=None, user=None, llm_config=None,
#          embedding_config=None, max_routed_datasets=None) -> list[RecallResponse]
#
#   search(query_text, query_type=SearchType.HYBRID_COMPLETION, user=None, datasets=None,
#          dataset_ids=None, system_prompt_path="answer_simple_question.txt",
#          system_prompt=None, top_k=15, node_type=NodeSet, node_name=None,
#          node_name_filter_operator="OR", only_context=False, session_id=None,
#          wide_search_top_k=None, triplet_distance_penalty=None, feedback_influence=0.0,
#          verbose=False, retriever_specific_config=None, neighborhood_depth=None,
#          neighborhood_seed_top_k=None, skills=None, tools=None, max_iter=None,
#          include_references=False, llm_config=None, embedding_config=None,
#          code_query=None, max_routed_datasets=None) -> list[SearchResult]
#
#   remember(data, dataset_name="main_dataset", *, dataset_id=None, session_id=None,
#            chunk_size=None, chunker=None, custom_prompt=None, run_in_background=False,
#            self_improvement=True, session_ids=None, dry_run=False, raise_on_error=True,
#            **kwargs) -> RememberResult
#
#   add(data, dataset_name="main_dataset", user=None, node_set=None, ...,
#       incremental_loading=True, ..., skip_connection_test=False, ...)
#
#   cognify(datasets=None, user=None, graph_model=KnowledgeGraph, ...,
#           run_in_background=False, incremental_loading=True, custom_prompt=None, ...,
#           raise_on_error=True, ...)
#
# What DeskRelay relies on:
#
# * ``datasets=`` takes dataset names and is strict: one name that does not resolve
#   raises DatasetNotFoundError for the whole call. Recall therefore makes one call
#   per dataset, which is also what lets each call hold a single dataset lock.
# * ``query_type`` pinned to SearchType.GRAPH_COMPLETION bypasses Cognee's query
#   router; a pinned type is never rerouted or retried as another type.
# * ``only_context=True`` returns what the completion would have been given and makes
#   no LLM call and no session write. Each entry's ``text`` is the user prompt (the
#   question and the retrieved graph context). A dataset whose graph is empty raises
#   NoDataError.
# * ``session_id`` is never passed, so recall searches no session lane; and because
#   only_context writes no turn, there is no session history that could carry one
#   tenant's questions into another tenant's context.
# * ``include_references=True`` puts evidence references in ``metadata["evidence"]``.
# * ``remember(self_improvement=False)`` skips the improve() pass that otherwise
#   follows cognify, keeping a live write to add + cognify on one dataset.

# --- Dataset names: one Cognee dataset per memory tenant -------------------------

PUBLIC_FILINGS = "public_filings"  # shared base, readable by every firm
NORTHSTAR_BRAIN = "northstar_brain"  # Northstar Research's private company brain
MERIDIAN_BRAIN = "meridian_brain"  # Meridian Research's private company brain


def _slug(value: str) -> str:
    """Lowercase ``[a-z0-9_]`` form of a name (Cognee rejects spaces and dots)."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")
    if not slug:
        raise ValueError(f"Cannot build a dataset name from {value!r}.")
    return slug


def firm_dataset(firm: str) -> str:
    """A firm's private brain: ``firm_dataset("Northstar") == "northstar_brain"``."""
    return f"{_slug(firm)}_brain"


def user_dataset(name: str) -> str:
    """One analyst's private memory: ``user_dataset("Maya") == "user_maya"``."""
    return f"user_{_slug(name)}"


# --- Results -----------------------------------------------------------------------


class MemoryGatewayError(RuntimeError):
    """Base class for gateway errors. Messages are redacted and safe to show."""


class MemoryOffline(MemoryGatewayError):
    """Cognee could not serve the call, so there is no memory to use right now.

    Raised when Cognee cannot be loaded or configured, when its provider refuses the
    request, and when a Cognee call fails. A dataset that is merely missing or empty
    is not a failure: recall reports it as an empty result. The UI shows
    "Memory offline" for this error.
    """


# The name this error had before the per-dataset rework; kept for existing imports.
MemoryUnavailableError = MemoryOffline

# DatasetContext.status values.
FOUND = "found"  # memory returned context for the query
EMPTY = "empty"  # the dataset exists but has nothing to search or nothing came back
MISSING = "missing"  # no dataset of that name exists


@dataclass(frozen=True)
class SourceReceipt:
    """What ``add_source`` or ``remember`` stored."""

    dataset: str
    source_id: str
    data_ids: list[str]
    status: str


@dataclass(frozen=True)
class RecallSource:
    """One document behind the recalled context, as far as Cognee reports it."""

    dataset: str | None
    source_id: str | None  # the id given to add_source/remember, when the document is known
    document: str | None  # Cognee's stored document name
    data_id: str | None  # Cognee's id for the ingested document
    kinds: list[str]  # evidence kinds seen: "segment", "graph_node", "graph_edge", ...
    references: int  # how many evidence references pointed at this document


@dataclass(frozen=True)
class DatasetContext:
    """What one dataset's memory holds for a query."""

    dataset: str
    status: str  # FOUND, EMPTY or MISSING
    context: str = ""  # the retrieved graph context; "" unless status is FOUND
    detail: str | None = None  # why there is no context, when Cognee says
    seconds: float = 0.0


@dataclass(frozen=True)
class RecallResult:
    """Context recalled from memory. Cognee writes no answer; see ``deskrelay.answer``."""

    query: str
    datasets: list[str]
    contexts: list[DatasetContext] = field(default_factory=list)  # one per dataset, in order
    sources: list[RecallSource] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def context(self) -> str:
        """Every dataset's context, each under a ``[dataset]`` label; "" when none."""
        return "\n\n".join(
            f"[{item.dataset}]\n{item.context}" for item in self.contexts if item.context
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --- Gateway -----------------------------------------------------------------------

# Matched against "ExceptionClassName message", lowercased, along the cause chain.
_RATE_LIMIT_MARKERS = (
    "ratelimit",
    "rate limit",
    "resource_exhausted",
    "resource exhausted",
    "too many requests",
    "overloaded",
    "serviceunavailable",
    "service unavailable",
    '"code": 429',
    '"code": 503',
)
# Billing problems can arrive with a rate-limit status, but no retry can fix them.
# "billing" alone is not a marker: recoverable rate-limit messages mention it too.
_BILLING_MARKERS = (
    "paymentrequired",
    "payment required",
    "prepayment",
    "credits are depleted",
    "insufficient_quota",
    "credit balance is too low",
)
_RETRY_ATTEMPTS = 5
_RETRY_BASE_SECONDS = 10.0
_RETRY_MAX_SECONDS = 120.0

# Cognee's own template for the graph-completion user prompt (the question plus the
# retrieved context). Used only to cut the context back out of an only_context result.
_GRAPH_PROMPT_TEMPLATE = "graph_context_for_question.txt"
_CONTEXT_MARK = "\x00deskrelay-context\x00"


@dataclass
class _Locks:
    """The locks of one event loop: one per dataset, plus one for first-use setup."""

    loop: asyncio.AbstractEventLoop
    setup: asyncio.Lock = field(default_factory=asyncio.Lock)
    datasets: dict[str, asyncio.Lock] = field(default_factory=dict)


_locks: _Locks | None = None
_cognee: Any = None  # the configured cognee module; one per process
_ready = False  # Cognee's relational database and default user exist


def _current_locks() -> _Locks:
    """The process-wide lock table, shared by every ``MemoryGateway``.

    Rebuilt only if the running event loop changed (sequential ``asyncio.run``
    calls, tests): a lock belongs to the loop it was first awaited on.
    """
    global _locks
    loop = asyncio.get_running_loop()
    if _locks is None or _locks.loop is not loop:
        _locks = _Locks(loop)
    return _locks


def _dataset_lock(dataset: str) -> asyncio.Lock:
    locks = _current_locks().datasets
    if dataset not in locks:
        locks[dataset] = asyncio.Lock()
    return locks[dataset]


@contextlib.asynccontextmanager
async def _holding(datasets: Sequence[str]) -> AsyncIterator[None]:
    """Hold the lock of every dataset in ``datasets`` for one Cognee call.

    Locks are always taken in sorted name order, so two calls that need overlapping
    sets of datasets cannot deadlock each other. A call that needs one dataset waits
    only for that dataset.
    """
    async with contextlib.AsyncExitStack() as stack:
        for name in sorted(set(datasets)):
            await stack.enter_async_context(_dataset_lock(name))
        yield


def _error_chain(error: BaseException) -> list[BaseException]:
    """The error followed by its causes, outermost first."""
    chain: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and current not in chain:
        chain.append(current)
        current = current.__cause__ or current.__context__
    return chain


def _chain_mentions(error: BaseException, markers: tuple[str, ...]) -> bool:
    return any(
        marker in f"{type(link).__name__} {link}".lower()
        for link in _error_chain(error)
        for marker in markers
    )


def _is_billing_error(error: BaseException) -> bool:
    """True when the provider refused the call for payment or credit reasons."""
    return _chain_mentions(error, _BILLING_MARKERS)


def _is_rate_limited(error: BaseException) -> bool:
    """True for a transient provider rate limit, which is worth retrying."""
    return not _is_billing_error(error) and _chain_mentions(error, _RATE_LIMIT_MARKERS)


def _provider_message(error: BaseException) -> str | None:
    """The provider's own explanation, when its JSON error body is in the chain."""
    for link in _error_chain(error):
        match = re.search(r'"message":\s*"([^"]+)"', str(link))
        if match:
            return " ".join(match.group(1).split())
    return None


def _as_names(datasets: str | Sequence[str]) -> list[str]:
    names = [datasets] if isinstance(datasets, str) else list(datasets)
    if not names or not all(isinstance(name, str) and name.strip() for name in names):
        raise ValueError("Pass at least one dataset name.")
    return list(dict.fromkeys(names))


class MemoryGateway:
    """Add sources to Cognee, build memory from them, and recall it.

    Instances are cheap and share the per-dataset locks and one Cognee
    configuration (the first gateway to make a call configures Cognee for the
    process), so the Research Agent and the Review Agent can each hold their own.
    """

    PUBLIC_FILINGS = PUBLIC_FILINGS
    NORTHSTAR_BRAIN = NORTHSTAR_BRAIN
    MERIDIAN_BRAIN = MERIDIAN_BRAIN
    firm_dataset = staticmethod(firm_dataset)
    user_dataset = staticmethod(user_dataset)

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    @property
    def settings(self) -> Settings:
        if self._settings is None:
            self._settings = load_settings()
        return self._settings

    # -- public API ------------------------------------------------------------

    async def add_source(
        self, text_or_path: str | Path, dataset: str, source_id: str
    ) -> SourceReceipt:
        """Stage one source in ``dataset``, tagged with ``source_id``.

        A ``pathlib.Path`` is read as a file. A ``str`` is always stored as literal
        text and never interpreted as a path or URL, so text that came from a user
        or a model cannot make the server read a file. Call ``cognify`` afterwards
        to turn staged sources into searchable memory; ``remember`` does both.
        """
        payload, literal_text = _source_payload(text_or_path, source_id)

        async def call(cognee: Any) -> Any:
            item = _data_item(payload, source_id, literal_text)
            return await cognee.add(item, dataset_name=dataset)

        info = await self._call(f"add_source({source_id!r} -> {dataset!r})", [dataset], call)
        return SourceReceipt(
            dataset=dataset,
            source_id=source_id,
            data_ids=[str(data_id) for data_id in (getattr(info, "data_ids", None) or [])],
            status=str(getattr(info, "status", type(info).__name__)),
        )

    async def cognify(self, datasets: str | Sequence[str]) -> dict[str, str]:
        """Build graph and vector memory for ``datasets``; returns each one's run status.

        One Cognee call over all of them, holding every named dataset's lock.
        Incremental: sources already processed are skipped, so re-running is cheap.
        """
        names = _as_names(datasets)

        async def call(cognee: Any) -> Any:
            return await cognee.cognify(datasets=names)

        runs = await self._call(f"cognify({names})", names, call)
        statuses: dict[str, str] = {}
        if isinstance(runs, dict):  # {dataset_id: PipelineRunInfo}
            for dataset_id, run in runs.items():
                name = getattr(run, "dataset_name", None) or str(dataset_id)
                statuses[name] = str(getattr(run, "status", type(run).__name__))
        return statuses

    async def remember(self, text: str, dataset: str, source_id: str) -> SourceReceipt:
        """Store ``text`` in ``dataset`` and build its memory, in one call.

        The live write path: an analyst approving a correction or keeping a note.
        Only ``dataset``'s lock is held, so other tenants keep reading while this
        runs. The text is stored as literal text, never read as a path or URL, and
        goes to permanent memory: no session is involved and Cognee's follow-up
        improve() pass is skipped.
        """
        payload, literal_text = _source_payload(text, source_id)
        if not literal_text:
            raise ValueError("remember takes text; use add_source for files.")

        async def call(cognee: Any) -> Any:
            item = _data_item(payload, source_id, literal_text)
            return await cognee.remember(item, dataset_name=dataset, self_improvement=False)

        result = await self._call(f"remember({source_id!r} -> {dataset!r})", [dataset], call)
        items = [item for item in getattr(result, "items", None) or [] if isinstance(item, dict)]
        return SourceReceipt(
            dataset=dataset,
            source_id=source_id,
            data_ids=[str(item["id"]) for item in items if item.get("id")],
            status=str(getattr(result, "status", type(result).__name__)),
        )

    async def recall(self, query: str, datasets: str | Sequence[str]) -> RecallResult:
        """Recall what the memory of ``datasets``, and only those, holds for ``query``.

        Returns context, not an answer: Cognee makes no LLM call here. Each dataset is
        searched in its own store by its own Cognee call, concurrently, so every
        dataset gets its own ``DatasetContext`` and waits only for its own lock. A
        dataset that does not exist or has nothing to search comes back with an empty
        context. A Cognee failure on any dataset raises ``MemoryOffline``.
        """
        if not query or not query.strip():
            raise ValueError("query is required.")
        names = _as_names(datasets)
        started = time.perf_counter()

        outcomes = await asyncio.gather(
            *(self._recall_dataset(query, name) for name in names), return_exceptions=True
        )
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                raise outcome

        return RecallResult(
            query=query,
            datasets=names,
            contexts=[context for context, _ in outcomes],
            sources=[source for _, sources in outcomes for source in sources],
            seconds=round(time.perf_counter() - started, 2),
        )

    async def forget_dataset(self, dataset: str) -> bool:
        """Delete ``dataset`` and everything stored in it; False when there was none.

        Used to reseed the demo baseline from inside the process that owns the stores.
        Holds only that dataset's lock.
        """

        async def call(cognee: Any) -> bool:
            if await self._dataset_id(cognee, dataset) is None:
                return False
            await cognee.forget(dataset=dataset)
            return True

        return bool(await self._call(f"forget_dataset({dataset!r})", [dataset], call))

    async def ping(self) -> None:
        """Cheap health check: Cognee loads and its relational store answers.

        No provider call and no dataset lock, so it stays fast while a write is in
        flight. Raises ``MemoryOffline`` when Cognee cannot serve.
        """

        async def call(cognee: Any) -> None:
            await cognee.datasets.list_datasets()

        await self._call("ping", [], call)

    async def close(self) -> None:
        """Let Cognee finish background work before the process exits."""
        if _cognee is None:
            return
        try:
            await _cognee.wait_for_background_tasks(timeout=30)
        except Exception as error:  # best effort on the way out
            log.warning("Cognee background tasks did not finish cleanly: %s", self._safe(error))

    # -- internals -------------------------------------------------------------

    def _safe(self, error: BaseException) -> str:
        text = f"{type(error).__name__}: {error}"
        return self._settings.redact(text) if self._settings is not None else text

    async def _recall_dataset(
        self, query: str, dataset: str
    ) -> tuple[DatasetContext, list[RecallSource]]:
        """One dataset's context and sources, from one Cognee call under its lock."""
        started = time.perf_counter()

        async def call(cognee: Any) -> tuple[str, Any, dict[str, dict[str, Any]]]:
            from cognee.modules.data.exceptions import DatasetNotFoundError
            from cognee.modules.retrieval.exceptions.exceptions import NoDataError

            missing = MISSING, "No dataset of this name exists.", {}
            # Looked up first so an unknown name is an ordinary outcome, not an
            # exception that Cognee logs as an error.
            dataset_id = await self._dataset_id(cognee, dataset)
            if dataset_id is None:
                return missing
            try:
                entries = await cognee.recall(
                    query,
                    cognee.SearchType.GRAPH_COMPLETION,
                    datasets=[dataset],
                    only_context=True,
                    include_references=True,
                )
            except DatasetNotFoundError:  # deleted between the lookup and the search
                return missing
            except NoDataError as error:
                reason = getattr(error, "message", None) or str(error)
                return EMPTY, self.settings.redact(reason), {}
            return FOUND, list(entries or []), await self._document_index(cognee, dataset_id)

        status, payload, documents = await self._call(f"recall({dataset!r})", [dataset], call)
        seconds = round(time.perf_counter() - started, 2)
        if status != FOUND:
            return DatasetContext(dataset, status, detail=payload, seconds=seconds), []

        blocks: list[str] = []
        notes: list[str] = []
        evidence: dict[str, dict[str, Any]] = {}
        for entry in payload:
            source = getattr(entry, "source", None)
            text = (getattr(entry, "text", None) or "").strip()
            if source == "system":  # a memory-state marker, not data
                notes.append(text)
                continue
            if source != "graph" or not text:
                continue
            blocks.append(_context_from_prompt(text, query))
            for reference in (getattr(entry, "metadata", None) or {}).get("evidence") or []:
                data_id = reference.get("data_id")
                document = reference.get("document_name")
                if not (data_id or document):
                    continue  # a graph node or edge with no document behind it
                slot = evidence.setdefault(
                    data_id or document,
                    {"data_id": data_id, "document": document, "kinds": [], "references": 0},
                )
                slot["document"] = slot["document"] or document
                slot["references"] += 1
                kind = reference.get("kind")
                if kind and kind not in slot["kinds"]:
                    slot["kinds"].append(kind)

        context = "\n\n".join(block for block in blocks if block)
        sources = [
            RecallSource(
                dataset=dataset,
                source_id=documents.get(slot["data_id"] or "", {}).get("source_id"),
                document=slot["document"] or documents.get(slot["data_id"] or "", {}).get("name"),
                data_id=slot["data_id"],
                kinds=slot["kinds"],
                references=slot["references"],
            )
            for slot in sorted(evidence.values(), key=lambda slot: -slot["references"])
        ]
        if not context:
            detail = " ".join(notes) or "Nothing in this dataset matched the query."
            return DatasetContext(dataset, EMPTY, detail=detail, seconds=seconds), []
        return DatasetContext(dataset, FOUND, context=context, seconds=seconds), sources

    def _load_cognee(self) -> Any:
        """Import and configure Cognee once per process.

        Environment first: Cognee reads it at import. Nothing here awaits, so two
        concurrent first calls cannot both configure it.
        """
        global _cognee
        if _cognee is not None:
            return _cognee
        try:
            settings = self.settings
            settings.apply_to_environ()
            import cognee

            # Cognee loads .env with override at import; put the storage paths back.
            settings.apply_to_environ()
            cognee.config.system_root_directory(str(settings.system_root))
            cognee.config.data_root_directory(str(settings.data_root))
            cognee.config.set_llm_config(
                {
                    "llm_provider": settings.llm_provider,
                    "llm_model": settings.llm_model,
                    "llm_api_key": settings.llm_api_key,
                }
            )
            cognee.config.set_embedding_config(
                {
                    "embedding_provider": settings.embedding_provider,
                    "embedding_model": settings.embedding_model,
                    "embedding_dimensions": settings.embedding_dimensions,
                    "embedding_api_key": settings.embedding_api_key,
                }
            )
        except ConfigError as error:
            raise MemoryOffline(str(error)) from error
        except Exception as error:
            raise MemoryOffline(f"Cognee could not be loaded: {self._safe(error)}") from error
        _cognee = cognee
        return cognee

    async def _ensure_ready(self) -> None:
        """Create Cognee's relational database and default user, once per process.

        Cognee does both lazily on first use. With calls serialized per dataset, two
        first calls on different datasets could race there, so this one step runs
        under a process-wide lock before any dataset lock is taken.
        """
        global _ready
        if _ready:
            return
        async with _current_locks().setup:
            if _ready:
                return
            try:
                from cognee.modules.engine.operations.setup import setup
                from cognee.modules.users.methods import get_default_user

                await setup()
                await get_default_user()
            except Exception as error:
                raise MemoryOffline(
                    f"Cognee's store could not be opened: {self._safe(error)}"
                ) from error
            _ready = True

    async def _call(
        self, label: str, datasets: Sequence[str], call: Callable[[Any], Awaitable[Any]]
    ) -> Any:
        """Run one Cognee operation while holding the locks of ``datasets``.

        Provider rate limits are retried with backoff. The locks are released
        between attempts, so a backoff never blocks other callers of the dataset.
        Any other failure raises ``MemoryOffline``.
        """
        cognee = self._load_cognee()
        await self._ensure_ready()
        attempt, delay = 1, _RETRY_BASE_SECONDS
        while True:
            try:
                async with _holding(datasets):
                    return await call(cognee)
            except Exception as error:
                if _is_billing_error(error):
                    reason = _provider_message(error) or self._safe(error)
                    raise MemoryOffline(
                        f"{label} failed: the model provider refused the request for "
                        f"billing reasons ({self.settings.redact(reason)}) Retrying will "
                        "not help: add credits or switch to a funded API key."
                    ) from error
                if attempt >= _RETRY_ATTEMPTS or not _is_rate_limited(error):
                    raise MemoryOffline(f"{label} failed: {self._safe(error)}") from error
                log.warning(
                    "%s hit a provider rate limit (attempt %d of %d); retrying in %.0fs.",
                    label,
                    attempt,
                    _RETRY_ATTEMPTS,
                    delay,
                )
            await asyncio.sleep(delay)
            delay = min(delay * 2, _RETRY_MAX_SECONDS)
            attempt += 1

    @staticmethod
    async def _dataset_id(cognee: Any, dataset: str) -> Any:
        """Cognee's id for the dataset named ``dataset``, or None when there is none."""
        for candidate in await cognee.datasets.list_datasets():
            if candidate.name == dataset:
                return candidate.id
        return None

    @staticmethod
    async def _document_index(cognee: Any, dataset_id: Any) -> dict[str, dict[str, Any]]:
        """``data_id -> {source_id, name}`` for the documents stored in the dataset."""
        index: dict[str, dict[str, Any]] = {}
        try:
            for row in await cognee.datasets.list_data(dataset_id):
                metadata = getattr(row, "external_metadata", None) or {}
                index[str(row.id)] = {
                    "source_id": metadata.get("source_id") or getattr(row, "label", None),
                    "name": getattr(row, "name", None),
                }
        except Exception as error:  # provenance is best effort; the context still stands
            log.warning("Could not map evidence to source ids: %s", type(error).__name__)
        return index


def _source_payload(text_or_path: str | Path, source_id: str) -> tuple[str, bool]:
    """``(payload, literal_text)`` for a source, after validating it and its id."""
    if not source_id or not str(source_id).strip():
        raise ValueError("source_id is required.")
    if isinstance(text_or_path, Path):
        path = text_or_path.expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Source file not found: {path}")
        return str(path), False
    if isinstance(text_or_path, str) and text_or_path.strip():
        return text_or_path, True
    raise ValueError("text_or_path must be non-empty text or a pathlib.Path.")


def _data_item(payload: str, source_id: str, literal_text: bool) -> Any:
    from cognee.tasks.ingestion.data_item import DataItem

    return DataItem(
        data=payload,
        label=source_id,
        external_metadata={"source_id": source_id},
        literal_text=literal_text,
    )


def _context_from_prompt(prompt: str, query: str) -> str:
    """The retrieved context inside the user prompt an only_context recall returns.

    Cognee renders the question and the context through its graph prompt template.
    Rendering the same template around a marker gives the exact text before and
    after the context, so the context is cut out without copying the template's
    wording here. If the wrapper is not found the whole prompt is returned: it still
    holds the context.
    """
    try:
        from cognee.infrastructure.llm.prompts import render_prompt

        wrapper = render_prompt(
            _GRAPH_PROMPT_TEMPLATE, {"question": query, "context": _CONTEXT_MARK}
        )
    except Exception:
        return prompt
    before, mark, after = wrapper.partition(_CONTEXT_MARK)
    start = prompt.find(before)
    if not mark or not before or start < 0:
        return prompt
    context = prompt[start + len(before) :]
    after = after.strip()
    if after and context.rstrip().endswith(after):
        context = context.rstrip()[: -len(after)]
    return context.strip()
