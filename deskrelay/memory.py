"""MemoryGateway: DeskRelay's single doorway to Cognee.

This is the ONLY module that imports cognee. Agents, API routes and scripts go
through ``MemoryGateway`` so that:

* provider and storage configuration is applied before Cognee loads;
* every Cognee call is serialized behind one ``asyncio.Lock`` (the embedded graph,
  vector and SQLite stores can lock-error when a recall overlaps a write);
* dataset names for each tenant are built in one place.

Written against cognee 1.6.13 (signatures checked in the installed package):
``add(data, dataset_name=...)``, ``cognify(datasets=...)`` and
``recall(query_text, datasets=..., include_references=...)``.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence

from deskrelay.config import ConfigError, Settings, load_settings

log = logging.getLogger("deskrelay.memory")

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
    """A Cognee call failed. The message is redacted and safe to show."""


class MemoryUnavailableError(MemoryGatewayError):
    """Cognee could not be loaded or configured, so there is no memory to use."""


@dataclass(frozen=True)
class SourceReceipt:
    """What ``add_source`` stored."""

    dataset: str
    source_id: str
    data_ids: list[str]
    status: str


@dataclass(frozen=True)
class RecallSource:
    """One piece of evidence behind an answer, as far as Cognee reports it."""

    dataset: str | None
    source_id: str | None  # the id given to add_source, when the document is known
    document: str | None  # Cognee's stored document name
    data_id: str | None  # Cognee's id for the ingested document
    kinds: list[str]  # evidence kinds seen: "segment", "graph_node", "graph_edge", ...
    references: int  # how many evidence references pointed at this document


@dataclass(frozen=True)
class DatasetAnswer:
    """The answer Cognee wrote from one dataset's own graph and vector store."""

    dataset: str | None
    text: str
    search_type: str | None
    evidence: list[str] = field(default_factory=list)  # Cognee's quoted evidence lines


@dataclass(frozen=True)
class RecallResult:
    query: str
    datasets: list[str]
    answer: str
    answers: list[DatasetAnswer] = field(default_factory=list)
    sources: list[RecallSource] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # memory-state markers from Cognee
    seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --- Gateway -----------------------------------------------------------------------

# How recall answers: grounded in the retrieved context, with the figures spelled out.
ANSWER_PROMPT = (
    "You answer questions for equity research analysts using only the provided context. "
    "State the specific figures, names and dates the context gives, and say what each "
    "figure includes or excludes when the context says so. If the context does not "
    "contain the answer, say that this source does not state it; never guess. "
    "Answer in one or two sentences."
)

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
# Billing problems also arrive as RESOURCE_EXHAUSTED, but no retry can fix them.
# "billing" alone is not a marker: Gemini's recoverable 429 mentions it too.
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

_lock: asyncio.Lock | None = None
_lock_loop: asyncio.AbstractEventLoop | None = None


def _cognee_lock() -> asyncio.Lock:
    """The one process-wide lock every Cognee call takes.

    Shared by all ``MemoryGateway`` instances. Rebuilt only if the running event
    loop changed (sequential ``asyncio.run`` calls, tests).
    """
    global _lock, _lock_loop
    loop = asyncio.get_running_loop()
    if _lock is None or _lock_loop is not loop:
        _lock, _lock_loop = asyncio.Lock(), loop
    return _lock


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

    Instances are cheap and share one lock and one Cognee configuration, so the
    Research Agent and the Review Agent can each hold their own.
    """

    PUBLIC_FILINGS = PUBLIC_FILINGS
    NORTHSTAR_BRAIN = NORTHSTAR_BRAIN
    MERIDIAN_BRAIN = MERIDIAN_BRAIN
    firm_dataset = staticmethod(firm_dataset)
    user_dataset = staticmethod(user_dataset)

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings
        self._cognee: Any = None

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
        to turn staged sources into searchable memory.
        """
        if not source_id or not str(source_id).strip():
            raise ValueError("source_id is required.")
        if isinstance(text_or_path, Path):
            path = text_or_path.expanduser().resolve()
            if not path.is_file():
                raise FileNotFoundError(f"Source file not found: {path}")
            payload: str = str(path)
            literal_text = False
        elif isinstance(text_or_path, str) and text_or_path.strip():
            payload, literal_text = text_or_path, True
        else:
            raise ValueError("text_or_path must be non-empty text or a pathlib.Path.")

        async def call(cognee: Any) -> Any:
            from cognee.tasks.ingestion.data_item import DataItem

            item = DataItem(
                data=payload,
                label=source_id,
                external_metadata={"source_id": source_id},
                literal_text=literal_text,
            )
            return await cognee.add(item, dataset_name=dataset)

        info = await self._call(f"add_source({source_id!r} -> {dataset!r})", call)
        return SourceReceipt(
            dataset=dataset,
            source_id=source_id,
            data_ids=[str(data_id) for data_id in (getattr(info, "data_ids", None) or [])],
            status=str(getattr(info, "status", type(info).__name__)),
        )

    async def cognify(self, datasets: str | Sequence[str]) -> dict[str, str]:
        """Build graph and vector memory for ``datasets``; returns each one's run status.

        Incremental: sources already processed are skipped, so re-running is cheap.
        """
        names = _as_names(datasets)

        async def call(cognee: Any) -> Any:
            return await cognee.cognify(datasets=names)

        runs = await self._call(f"cognify({names})", call)
        statuses: dict[str, str] = {}
        if isinstance(runs, dict):  # {dataset_id: PipelineRunInfo}
            for dataset_id, run in runs.items():
                name = getattr(run, "dataset_name", None) or str(dataset_id)
                statuses[name] = str(getattr(run, "status", type(run).__name__))
        return statuses

    async def recall(self, query: str, datasets: str | Sequence[str]) -> RecallResult:
        """Answer ``query`` from the memory of ``datasets`` only.

        Each dataset is searched in its own store, so there is one answer per
        dataset, labelled with the dataset it came from. ``sources`` lists the
        documents Cognee cites as evidence, mapped back to their ``source_id``.
        """
        if not query or not query.strip():
            raise ValueError("query is required.")
        names = _as_names(datasets)
        started = time.perf_counter()

        async def call(cognee: Any) -> tuple[list[Any], dict[str, dict[str, Any]]]:
            entries = await cognee.recall(
                query, datasets=names, system_prompt=ANSWER_PROMPT, include_references=True
            )
            return list(entries or []), await self._document_index(cognee, names)

        entries, documents = await self._call(f"recall({names})", call)

        answers: list[DatasetAnswer] = []
        notes: list[str] = []
        evidence: dict[tuple[str | None, str | None], dict[str, Any]] = {}
        for entry in entries:
            source = getattr(entry, "source", None)
            text = (getattr(entry, "text", None) or "").strip()
            if source == "system":
                notes.append(text)
                continue
            if source != "graph":
                continue
            dataset = getattr(entry, "dataset_name", None)
            text, quoted = _split_evidence(text)
            if text:
                answers.append(
                    DatasetAnswer(
                        dataset=dataset,
                        text=text,
                        search_type=_enum_value(getattr(entry, "search_type", None)),
                        evidence=quoted,
                    )
                )
            for reference in (getattr(entry, "metadata", None) or {}).get("evidence") or []:
                data_id = reference.get("data_id")
                document = reference.get("document_name")
                slot = evidence.setdefault(
                    (dataset, data_id or document),
                    {"data_id": data_id, "document": document, "kinds": [], "references": 0},
                )
                slot["document"] = slot["document"] or document
                slot["references"] += 1
                kind = reference.get("kind")
                if kind and kind not in slot["kinds"]:
                    slot["kinds"].append(kind)

        sources = [
            RecallSource(
                dataset=dataset,
                source_id=documents.get(slot["data_id"] or "", {}).get("source_id"),
                document=slot["document"] or documents.get(slot["data_id"] or "", {}).get("name"),
                data_id=slot["data_id"],
                kinds=slot["kinds"],
                references=slot["references"],
            )
            for (dataset, _), slot in evidence.items()
        ]
        order = {name: position for position, name in enumerate(names)}
        answers.sort(key=lambda answer: order.get(answer.dataset or "", len(order)))
        sources.sort(key=lambda item: (order.get(item.dataset or "", len(order)), -item.references))

        if len(answers) == 1:
            answer = answers[0].text
        else:
            answer = "\n".join(f"[{item.dataset or 'memory'}] {item.text}" for item in answers)
        return RecallResult(
            query=query,
            datasets=names,
            answer=answer,
            answers=answers,
            sources=sources,
            notes=notes,
            seconds=round(time.perf_counter() - started, 2),
        )

    async def close(self) -> None:
        """Let Cognee finish background work before the process exits."""
        if self._cognee is None:
            return
        async with _cognee_lock():
            try:
                await self._cognee.wait_for_background_tasks(timeout=30)
            except Exception as error:  # best effort on the way out
                log.warning("Cognee background tasks did not finish cleanly: %s", self._safe(error))

    # -- internals -------------------------------------------------------------

    def _safe(self, error: BaseException) -> str:
        text = f"{type(error).__name__}: {error}"
        return self._settings.redact(text) if self._settings is not None else text

    def _load_cognee(self) -> Any:
        """Import and configure Cognee once. Environment first: Cognee reads it at import."""
        if self._cognee is not None:
            return self._cognee
        try:
            settings = self.settings
            settings.apply_to_environ()
            import cognee

            # Cognee re-reads .env with override at import; put our values back.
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
            raise MemoryUnavailableError(str(error)) from error
        except Exception as error:
            raise MemoryUnavailableError(
                f"Cognee could not be loaded: {self._safe(error)}"
            ) from error
        self._cognee = cognee
        return cognee

    async def _call(self, label: str, call: Callable[[Any], Awaitable[Any]]) -> Any:
        """Run one Cognee operation under the lock, backing off on provider rate limits."""
        async with _cognee_lock():
            cognee = self._load_cognee()
            delay = _RETRY_BASE_SECONDS
            attempt = 1
            while True:
                try:
                    return await call(cognee)
                except Exception as error:
                    if _is_billing_error(error):
                        reason = _provider_message(error) or self._safe(error)
                        raise MemoryUnavailableError(
                            f"{label} failed: the model provider refused the request for "
                            f"billing reasons ({self.settings.redact(reason)}) Retrying will "
                            "not help: add credits or switch to a funded API key."
                        ) from error
                    if attempt >= _RETRY_ATTEMPTS or not _is_rate_limited(error):
                        raise MemoryGatewayError(f"{label} failed: {self._safe(error)}") from error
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
    async def _document_index(cognee: Any, names: list[str]) -> dict[str, dict[str, Any]]:
        """``data_id -> {source_id, name, dataset}`` for the documents in ``names``."""
        index: dict[str, dict[str, Any]] = {}
        try:
            for dataset in await cognee.datasets.list_datasets():
                if dataset.name not in names:
                    continue
                for row in await cognee.datasets.list_data(dataset.id):
                    metadata = getattr(row, "external_metadata", None) or {}
                    index[str(row.id)] = {
                        "source_id": metadata.get("source_id") or getattr(row, "label", None),
                        "name": getattr(row, "name", None),
                        "dataset": dataset.name,
                    }
        except Exception as error:  # provenance is best effort; the answer still stands
            log.warning("Could not map evidence to source ids: %s", type(error).__name__)
        return index


def _enum_value(value: Any) -> str | None:
    if value is None:
        return None
    return str(getattr(value, "value", value))


def _split_evidence(text: str) -> tuple[str, list[str]]:
    """Split Cognee's completion into the answer and its ``Evidence:`` bullet lines.

    With ``include_references=True`` Cognee appends an ``Evidence:`` header and one
    ``- ...`` bullet per cited chunk to the answer text.
    """
    parts = re.split(r"(?m)^Evidence:[ \t]*$", text, maxsplit=1)
    if len(parts) == 1:
        return text.strip(), []
    answer, block = parts
    bullets = [line.strip().removeprefix("- ").strip() for line in block.splitlines()]
    return answer.strip(), [bullet for bullet in bullets if bullet]
