"""Follow-up question suggestions for a chat answer.

The chat model ends its answer with one machine-read line: ``@@FOLLOWUPS@@`` and a JSON
array of three questions. ``FollowupSplitter`` keeps that line out of the visible token
stream, ``parse_followups`` checks it against the evidence the model was given, and
``fallback_followups`` builds deterministic questions when the model's are missing or
rejected. A suggestion never carries a number that the evidence does not hold.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Iterable, Sequence

from deskrelay.security import strip_injection_markers

MARKER = "@@FOLLOWUPS@@"
COUNT = 3
MAX_CHARS = 110
ASKED_LIMIT = 12
ASKED_CHARS = 200
EVIDENCE_CARD_CHARS = 20_000  # the cut-off the chat model's memory cards get

# An ISO date is one token, so its month and day never count as figures of their own.
_NUMBER = re.compile(r"\d{4}-\d{2}-\d{2}(?!\d)|\d+(?:[.,]\d+)*")
# Identifiers in the evidence that are not figures: links, accession numbers, CIKs.
_IDENTIFIERS = re.compile(r"https?://\S+|\b\d{10}-\d{2}-\d{6}\b|\bCIK \d+")
_URL = re.compile(
    r"https?:|://|www\.|\b[\w-]+\.(?:com|gov|org|net|io|ai|co|edu|html?)\b", re.IGNORECASE
)
_SPACE = re.compile(r"\s+")
_NOT_WORD = re.compile(r"[^a-z0-9]+")


class FollowupSplitter:
    """Split a streamed answer into the visible text and the trailing follow-up line.

    ``feed`` returns the text that may be shown now. Trailing whitespace and anything
    that could be the start of the marker are held back until the next delta settles
    them, so no part of the marker line ever reaches the client.
    """

    def __init__(self) -> None:
        self._held = ""
        self._tail: list[str] | None = None  # the text after the marker, once seen

    @property
    def tail(self) -> str | None:
        return None if self._tail is None else "".join(self._tail)

    def feed(self, delta: str) -> str:
        if self._tail is not None:
            self._tail.append(delta)
            return ""
        text = self._held + delta
        at = text.find(MARKER)
        if at != -1:
            self._held = ""
            self._tail = [text[at + len(MARKER):]]
            return text[:at].rstrip()
        shown = text[: len(text) - _marker_start(text)].rstrip()
        self._held = text[len(shown):]
        return shown

    def finish(self) -> str:
        """The visible text still held when the stream ends; a cut-off marker is dropped."""
        held, self._held = self._held, ""
        if self._tail is not None:
            return ""
        start = _marker_start(held)
        if start >= 2:
            held = held[: len(held) - start]
        return held.rstrip()


def _marker_start(text: str) -> int:
    """Length of the longest end of ``text`` that could still grow into the marker."""
    for size in range(min(len(MARKER) - 1, len(text)), 0, -1):
        if text.endswith(MARKER[:size]):
            return size
    return 0


def clean_asked(asked: Any) -> list[str]:
    """The client's recent questions as short single-line strings (newest kept)."""
    if not isinstance(asked, (list, tuple)):
        return []
    recent = [item for item in asked if isinstance(item, str)][-2 * ASKED_LIMIT:]
    lines = [
        _SPACE.sub(" ", strip_injection_markers(item[:4 * ASKED_CHARS])).strip()[:ASKED_CHARS]
        for item in recent
    ]
    return [line for line in lines if line][-ASKED_LIMIT:]


def evidence_text(memories: Any) -> str:
    """The evidence the chat model was given: every memory card's context."""
    cards = memories if isinstance(memories, (list, tuple)) else []
    return "\n".join(
        str(card.get("context") or "")[:EVIDENCE_CARD_CHARS]
        for card in cards if isinstance(card, dict)
    )


def _number_keys(text: str) -> list[tuple[str, str]]:
    """Each number in ``text`` as (key as written, plain key).

    The key keeps a leading ``$`` and a trailing ``%`` so a dollar or percent figure in a
    suggestion has to be one in the evidence too. ``3.2`` and ``3.20`` are one number.
    """
    keys = []
    for match in _NUMBER.finditer(text):
        token = match.group()
        if "-" in token:  # an ISO date
            keys.append((token, token))
            continue
        plain = token.replace(",", "")
        if "." in plain:
            plain = plain.rstrip("0").rstrip(".")
        plain = plain.lstrip("0") or "0"
        before = text[match.start() - 1] if match.start() else ""
        after = text[match.end():match.end() + 9].lower()
        key = plain
        if before == "$":
            key = "$" + key
        if after.startswith("%") or after.lstrip().startswith("percent"):
            key += "%"
        keys.append((key, plain))
    return keys


def evidence_numbers(evidence: str) -> set[str]:
    """Every number a suggestion may repeat: the evidence's figures, dates and years."""
    allowed: set[str] = set()
    for key, plain in _number_keys(_IDENTIFIERS.sub(" ", evidence)):
        allowed.update((key, plain))
        if "-" in plain:
            allowed.add(plain[:4])  # the year of a date
    return allowed


def _same(text: str) -> str:
    return _NOT_WORD.sub(" ", text.lower()).strip()


Avoid = Callable[[str], bool]  # True for a suggestion that must not be made


def _acceptable(text: str, allowed: set[str], taken: set[str], avoid: Avoid | None = None) -> bool:
    if not text or len(text) > MAX_CHARS or "@@" in text:
        return False
    if _URL.search(text) or strip_injection_markers(text).strip() != text:
        return False
    if _same(text) in taken or not _same(text):
        return False
    if avoid is not None and avoid(text):
        return False
    return all(key in allowed for key, _ in _number_keys(text))


def parse_followups(
    tail: str | None, evidence: str, asked: Iterable[str] = (), *, avoid: Avoid | None = None,
) -> list[str] | None:
    """The model's three follow-ups, or None when the line is missing or breaks a rule.

    The rules: a JSON array of exactly three strings, each at most ``MAX_CHARS`` long,
    with no URL, no number that ``evidence`` does not hold, no repeat of a question
    in ``asked`` or of another suggestion, and nothing ``avoid`` says to leave out.
    """
    if not tail:
        return None
    start, end = tail.find("["), tail.rfind("]")
    if start == -1 or end < start:
        return None
    try:
        items = json.loads(tail[start:end + 1])
    except ValueError:
        return None
    if not isinstance(items, list) or len(items) != COUNT:
        return None
    allowed = evidence_numbers(evidence)
    taken = {_same(question) for question in asked}
    found: list[str] = []
    for item in items:
        if not isinstance(item, str):
            return None
        text = _SPACE.sub(" ", item).strip()
        if not _acceptable(text, allowed, taken, avoid):
            return None
        taken.add(_same(text))
        found.append(text)
    return found


_TOPICS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("finance leases", ("finance lease",)),
    ("capex", ("capex", "capital expenditure", "capital spending")),
    ("revenue", ("revenue", "sales")),
    ("net income", ("net income", "earnings", "profit")),
    ("cash", ("cash",)),
    ("guidance", ("guidance", "outlook")),
    ("margins", ("margin",)),
)


def _topic(question: str) -> str | None:
    lowered = question.lower()
    return next((name for name, words in _TOPICS if any(w in lowered for w in words)), None)


def _live_candidates(live: Any) -> list[str]:
    """Questions about the line items EDGAR reports for the first company looked up."""
    facts = list(getattr(live, "facts", None) or ())
    if not facts:
        return []

    def profile(item: Any) -> tuple[str, set[str]]:
        have: set[str] = set()
        for metric in item.metrics:
            if metric.annual or metric.interim or metric.latest:
                have.add(metric.key)
            if metric.interim:
                have.add("10-Q")
        return item.company.ticker, have

    ticker, have = profile(facts[0])
    pool: list[tuple[set[str], str]] = [
        ({"capex"}, f"How did {ticker} capex trend over the last three fiscal years?"),
        ({"net_income", "revenue"},
         f"How does {ticker} net income compare with revenue for the latest fiscal year?"),
        ({"10-Q"}, f"How does the latest {ticker} 10-Q period compare with a year earlier?"),
        ({"capex", "revenue"},
         f"What share of {ticker} revenue went to capex in the latest fiscal year?"),
        ({"cash", "capex"}, f"How much cash does {ticker} hold against its latest annual capex?"),
        (set(), f"Which {ticker} filing and fiscal period do these figures come from?"),
    ]
    if len(facts) > 1:
        other, other_have = profile(facts[1])
        if "capex" in have and "capex" in other_have:
            pool.insert(2, (set(), f"How does {ticker} capex compare with {other} "
                                   "for the latest fiscal year?"))
    return [text for needs, text in pool if needs <= have]


def _memory_candidates(question: str, corrections: bool) -> list[str]:
    """Questions about what the firm's memory holds on the topic of ``question``."""
    topic = _topic(question)
    figure = f"the {topic} figure" if topic else "this figure"
    about = topic or "this"
    pool = [
        f"How does the firm's working figure compare with the public filing on {about}?",
        f"Which filing and fiscal period does {figure} come from?",
        f"What caveats should I flag before using {figure}?",
        f"What do my private notes say about {about}?",
        f"What would change {figure} in the research model?",
    ]
    if corrections:
        pool.insert(0, f"What does the approved correction on file change about {figure}?")
    return pool


def fallback_followups(
    *, question: str, evidence: str, asked: Iterable[str] = (), live: Any = None,
    corrections: bool = False, firm_memory: bool = True, avoid: Avoid | None = None,
) -> list[str]:
    """Up to three deterministic follow-ups, built without a model.

    With live EDGAR facts they name the ticker and the line items EDGAR reports for it;
    otherwise they follow the topic of the question. Each one passes the same rules as a
    model suggestion, so none repeats an asked question or carries an unseen number.
    ``firm_memory`` is False when the answer had no memory of the firm's to draw on (a
    picked company the firm holds nothing about): the questions about the firm's working
    figure, its notes and its corrections are then left out.
    """
    allowed = evidence_numbers(evidence)
    taken = {_same(item) for item in asked}
    found: list[str] = []
    candidates = _live_candidates(live)
    if firm_memory:
        candidates += _memory_candidates(question, corrections)
    for text in candidates:
        if len(found) == COUNT:
            break
        if _acceptable(text, allowed, taken, avoid):
            taken.add(_same(text))
            found.append(text)
    return found


def pick_followups(
    tail: str | None, *, question: str, memories: Any, asked: Sequence[str] = (),
    live: Any = None, corrections: Sequence[str] | None = None, firm_memory: bool = True,
    avoid: Avoid | None = None,
) -> list[str]:
    """The model's follow-ups when they pass every rule, else the deterministic ones.

    ``avoid`` is an extra rule for both: a suggestion it returns True for is not made
    (the chat passes one when another company than the demo story's is picked, so no
    suggestion is about the story's company). ``firm_memory``: see ``fallback_followups``.
    """
    evidence = evidence_text(memories)
    already = [question, *asked]
    return parse_followups(tail, evidence, already, avoid=avoid) or fallback_followups(
        question=question, evidence=evidence, asked=already, live=live,
        corrections=bool(corrections), firm_memory=firm_memory, avoid=avoid,
    )
