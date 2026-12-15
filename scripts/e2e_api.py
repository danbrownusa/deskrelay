#!/usr/bin/env python
"""End-to-end demo run against the live server, over HTTP only.

The server owns the Cognee store; this script never opens it. Steps:

0. Health: memory must be ok.
1. Reset: ``scripts/seed.py --url <server>`` wipes and reseeds; R-17 must be open.
2. Maya asks about the company's total capex for the fiscal year: the answer carries the
   model draft's double count (the Form 10-K total with the first quarter added on top),
   with no correction card.
3. Maya approves the correction (shared with the firm). While it is indexing, Omar asks
   the same question from Meridian. Poll until the correction is remembered.
4. Retry on the remembered correction changes nothing: one ticket action, still remembered.
5. Ben asks in a new session: the Form 10-K total, which already includes the first
   quarter, the capex breakdown, and the correction card (its record_id) as evidence.
6. Omar asks in a new session: no correction, no Northstar card, and Meridian data.

The company, the question and every figure checked here come from the demo story's
cached SEC EDGAR facts (``deskrelay.edgar_seed``); none is written in this script. With
no cache yet, run ``~/deskrelay-venv/bin/python -m deskrelay.edgar_seed`` first.

Timings go to ``logs/e2e_<stamp>.json`` and ``docs/demo_timings.md`` (latest run).

Usage: e2e_api.py                    (server at DESKRELAY_URL, default 127.0.0.1:8000)
Prints ``E2E: PASS`` or ``E2E: FAIL``; exits 1 on FAIL.
"""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import httpx  # noqa: E402

# MERIDIAN_MARKER exists only in the seeded Meridian note M-8.
from deskrelay.edgar_seed import (  # noqa: E402
    MERIDIAN_MARKER,
    EdgarError,
    load_story,
    mentions,
)

BASE_URL = (os.environ.get("DESKRELAY_URL") or "http://127.0.0.1:8000").rstrip("/")
START_HINT = "start it with: ~/deskrelay-venv/bin/uvicorn deskrelay.app:app --port 8000"
EDGAR_HINT = "run ~/deskrelay-venv/bin/python -m deskrelay.edgar_seed first"
SEED_SCRIPT = REPO_ROOT / "scripts" / "seed.py"
LOG_DIR = REPO_ROOT / "logs"
TIMINGS_DOC = REPO_ROOT / "docs" / "demo_timings.md"


def demo_story() -> Any:
    """The demo story from the cached SEC EDGAR facts (the cache only, no network)."""
    try:
        return load_story(live=False)
    except EdgarError:
        print(f"[e2e] no usable cached EDGAR facts for the demo story: {EDGAR_HINT}")
        print("E2E: FAIL")
        sys.exit(1)


def usd_m(amount_m: int) -> str:
    """``$1,234M``: a figure in $ millions, as the check lines print it."""
    return f"${amount_m:,}M"


# The question, the correction and every expected figure are the company's reported
# facts: the Form 10-K total (which includes the first quarter), the first quarter from
# the Form 10-Q, and the model draft's double count of the two.
STORY = demo_story()
CAPEX_QUESTION = STORY.question
CORRECTION_TEXT = STORY.correction_text
OMAR_LABELS = {"public_filings", "meridian_brain", "omar_private"}
# The three capex keys of the API contract, with the story's figures ($ millions).
EXPECTED_CAPEX = {key: STORY.capex()[key] for key in ("core_m", "pilot_m", "total_m")}
FIRST_QUARTER = re.compile(r"first[\s-]quarter|\bQ1\b", re.IGNORECASE)

SEED_TIMEOUT_SECONDS = 900
REMEMBER_TIMEOUT_SECONDS = 240
POLL_SECONDS = 0.5


class Abort(Exception):
    """The run cannot continue; the message says why."""


class Report:
    """Prints one line per check and keeps the failures."""

    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.failures: list[str] = []

    def step(self, title: str) -> None:
        print(f"\n[{self.tag}] {title}", flush=True)

    def ok(self, message: str) -> None:
        print(f"  ok    {message}", flush=True)

    def note(self, message: str) -> None:
        print(f"  note  {message}", flush=True)

    def fail(self, message: str) -> None:
        self.failures.append(message)
        print(f"  FAIL  {message}", flush=True)

    def check(self, condition: Any, expectation: str, observed: str = "") -> bool:
        if condition:
            self.ok(expectation)
            return True
        self.fail(f"{expectation} -- {observed}" if observed else expectation)
        return False


@dataclass
class Chat:
    """One ``POST /api/chat`` turn, as the browser would see it arrive."""

    user: str
    status: int = 0
    http_error: str = ""
    evidence: dict[str, Any] | None = None
    done: dict[str, Any] | None = None
    errors: list[str] = field(default_factory=list)
    tokens: list[str] = field(default_factory=list)
    evidence_s: float | None = None  # request sent -> evidence event
    first_token_s: float | None = None  # request sent -> first token event
    wall_s: float = 0.0  # request sent -> stream closed

    @property
    def answer(self) -> str:
        if self.done and isinstance(self.done.get("answer"), str):
            return self.done["answer"]
        return "".join(self.tokens)

    @property
    def cards(self) -> list[dict[str, Any]]:
        cards = (self.evidence or {}).get("cards") or []
        return [card for card in cards if isinstance(card, dict)]

    @property
    def card_text(self) -> str:
        return " ".join(str(value) for card in self.cards for value in card.values())

    @property
    def timing(self) -> dict[str, Any]:
        timing = (self.done or {}).get("timing")
        return timing if isinstance(timing, dict) else {}


def base_label() -> str:
    """``scheme://host:port`` of the server, without any credentials in the URL."""
    try:
        url = httpx.URL(BASE_URL)
        port = f":{url.port}" if url.port else ""
        return f"{url.scheme}://{url.host}{port}"
    except Exception:
        return "the configured DESKRELAY_URL"


def as_user(user: str) -> dict[str, str]:
    return {"X-User": user}


def safe_json(response: httpx.Response) -> dict[str, Any]:
    """The response body when it is a JSON object, else ``{}``."""
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def describe(response: httpx.Response) -> str:
    """``HTTP <code>: <detail>`` for a response, never its raw body."""
    detail = safe_json(response).get("detail")
    if isinstance(detail, str):
        return f"HTTP {response.status_code}: {detail}"
    return f"HTTP {response.status_code}"


def normalize(text: Any) -> str:
    """Lowercase with every run of whitespace collapsed, so line wraps do not hide a match."""
    return " ".join(str(text).split()).lower()


def seconds(value: Any) -> float | None:
    return round(float(value), 2) if isinstance(value, (int, float)) else None


def _take_event(chat: Chat, name: str, data_lines: list[str], started: float) -> None:
    if not data_lines:
        return
    raw = "\n".join(data_lines)
    try:
        data: Any = json.loads(raw)
    except ValueError:
        data = {"raw": raw}
    elapsed = time.perf_counter() - started
    if name == "evidence":
        if chat.evidence is None:
            chat.evidence_s = elapsed
        chat.evidence = data if isinstance(data, dict) else {}
    elif name == "token":
        if chat.first_token_s is None:
            chat.first_token_s = elapsed
        chat.tokens.append(str(data.get("t", "")) if isinstance(data, dict) else "")
    elif name == "done":
        chat.done = data if isinstance(data, dict) else {}
    elif name == "error":
        message = data.get("message", data) if isinstance(data, dict) else data
        chat.errors.append(str(message))


def ask(client: httpx.Client, user: str, message: str, session_id: str) -> Chat:
    """Send one chat turn and read its event stream as it arrives."""
    chat = Chat(user=user)
    started = time.perf_counter()
    try:
        with client.stream(
            "POST",
            "/api/chat",
            json={"message": message, "session_id": session_id},
            headers={**as_user(user), "Accept": "text/event-stream"},
        ) as response:
            chat.status = response.status_code
            if response.status_code != 200:
                response.read()
                chat.http_error = describe(response)
            else:
                name, data_lines = "message", []
                for line in response.iter_lines():
                    if line == "":  # a blank line ends the frame
                        _take_event(chat, name, data_lines, started)
                        name, data_lines = "message", []
                        continue
                    if line.startswith(":"):
                        continue
                    field_name, _, value = line.partition(":")
                    if value.startswith(" "):
                        value = value[1:]
                    if field_name == "event":
                        name = value.strip()
                    elif field_name == "data":
                        data_lines.append(value)
                _take_event(chat, name, data_lines, started)
    except httpx.HTTPError as error:
        chat.http_error = f"{type(error).__name__}: {error}"
    chat.wall_s = time.perf_counter() - started
    return chat


def recall_contexts(client: httpx.Client, user: str, query: str) -> str:
    """The user's raw scoped recall for ``query``: every dataset's context, joined."""
    response = client.post("/api/recall", json={"query": query}, headers=as_user(user))
    if response.status_code != 200:
        raise Abort(f"POST /api/recall as {user} -> {describe(response)}")
    datasets = safe_json(response).get("datasets") or []
    return "\n\n".join(str(d.get("context") or "") for d in datasets if isinstance(d, dict))


def chat_timings(chat: Chat) -> dict[str, Any]:
    return {
        "evidence_s": seconds(chat.evidence_s),
        "first_token_s": seconds(chat.first_token_s),
        "wall_s": seconds(chat.wall_s),
        "recall_s": seconds(chat.timing.get("recall_s")),
        "answer_s": seconds(chat.timing.get("answer_s")),
    }


def show_chat(t: Report, who: str, chat: Chat) -> bool:
    """Print the answer and check the stream was complete. True when it can be judged."""
    if chat.http_error:
        t.fail(f"{who}: POST /api/chat -> {chat.http_error}")
        return False
    answer = " ".join(chat.answer.split())
    print(f"  answer ({who}): {answer[:300]}", flush=True)
    timing = chat_timings(chat)
    print(
        f"  timing ({who}): evidence {timing['evidence_s']}s, first token "
        f"{timing['first_token_s']}s, wall {timing['wall_s']}s "
        f"(server recall {timing['recall_s']}s + answer {timing['answer_s']}s); "
        f"{len(chat.cards)} cards",
        flush=True,
    )
    complete = t.check(chat.evidence is not None, f"{who}: an evidence event arrived")
    complete &= t.check(chat.done is not None, f"{who}: a done event arrived")
    t.check(not chat.errors, f"{who}: no error event", "; ".join(chat.errors)[:200])
    if chat.evidence_s is not None and chat.first_token_s is not None:
        t.check(
            chat.evidence_s <= chat.first_token_s,
            f"{who}: evidence arrived before the first token",
            f"evidence at {chat.evidence_s:.2f}s, first token at {chat.first_token_s:.2f}s",
        )
    return bool(complete)


def get_ticket(client: httpx.Client, user: str = "maya") -> dict[str, Any]:
    response = client.get("/api/tickets/R-17", headers=as_user(user))
    if response.status_code != 200:
        raise Abort(f"GET /api/tickets/R-17 as {user} -> {describe(response)}")
    return safe_json(response)


def capex_matches(capex: Any) -> bool:
    if not isinstance(capex, dict):
        return False
    try:
        return all(float(capex.get(key)) == float(value) for key, value in EXPECTED_CAPEX.items())
    except (TypeError, ValueError):
        return False


def check_no_northstar(
    t: Report, who: str, chat: Chat, raw_recall: str | None, record_id: str, review_code: str
) -> None:
    """Nothing of the Northstar correction reached Omar: cards, answer or raw recall."""
    carried = sorted({str(card["record_id"]) for card in chat.cards if card.get("record_id")})
    t.check(not carried, f"{who}: no card carries a record_id", f"record_ids={carried}")
    foreign = sorted({str(card.get("dataset")) for card in chat.cards} - OMAR_LABELS)
    t.check(
        "northstar_brain" not in foreign and not foreign,
        f"{who}: no northstar_brain card (every card is from Omar's datasets)",
        f"cards from {foreign}",
    )
    seen = normalize("\n".join([chat.answer, chat.card_text, raw_recall or ""]))
    where = "answer, cards or raw recall" if raw_recall is not None else "answer or cards"
    t.check(
        normalize(record_id) not in seen,
        f"{who}: {record_id} is not in the {where}",
        "the record_id reached Omar",
    )
    if review_code:
        t.check(
            normalize(review_code) not in seen,
            f"{who}: review code {review_code} is not in the {where}",
            "the review code reached Omar",
        )


def run(
    client: httpx.Client,
    t: Report,
    timings: dict[str, Any],
    steps: dict[str, str],
    state: dict[str, Any],
) -> None:
    def close_step(key: str, failures_before: int) -> bool:
        passed = len(t.failures) == failures_before
        steps[key] = "PASS" if passed else "FAIL"
        return passed

    # -- 0. health -------------------------------------------------------------------
    t.step(f"0. Health ({base_label()})")
    before = len(t.failures)
    health = client.get("/api/health")
    t.check(
        health.status_code == 200 and safe_json(health).get("status") == "ok",
        "GET /api/health status is ok",
        describe(health),
    )
    t.check(
        safe_json(health).get("memory") == "ok",
        "memory is ok",
        f"memory={safe_json(health).get('memory')!r}",
    )
    models = client.get("/api/models")
    state["model"] = safe_json(models).get("default")
    t.check(state["model"], f"default chat model: {state['model']}", describe(models))
    if not close_step("0_health", before):
        raise Abort("the server is not healthy; nothing else was run")

    # -- 1. reset --------------------------------------------------------------------
    t.step("1. Reset and reseed (scripts/seed.py --url)")
    before = len(t.failures)
    started = time.perf_counter()
    sys.stdout.flush()
    try:
        exit_code: Any = subprocess.run(
            [sys.executable, str(SEED_SCRIPT), "--url", BASE_URL],
            cwd=str(REPO_ROOT),
            timeout=SEED_TIMEOUT_SECONDS,
            check=False,
        ).returncode
    except subprocess.TimeoutExpired:
        exit_code = f"no exit after {SEED_TIMEOUT_SECONDS}s"
    except OSError as error:
        exit_code = f"could not start ({type(error).__name__})"
    timings["reset_s"] = seconds(time.perf_counter() - started)
    t.check(
        exit_code == 0,
        f"scripts/seed.py exited 0 in {timings['reset_s']}s",
        f"exit: {exit_code}",
    )
    if exit_code == 0:
        ticket = get_ticket(client)
        t.check(
            ticket.get("status") == "open",
            "R-17 is open",
            f"status={ticket.get('status')!r}",
        )
        t.check(
            ticket.get("proposed_total_m") == STORY.wrong_m,
            f"R-17 proposed_total_m is {STORY.wrong_m} (the model draft's double count)",
            f"proposed_total_m={ticket.get('proposed_total_m')!r}",
        )
        t.check(
            ticket.get("corrected_total_m") is None,
            "R-17 has no corrected_total_m",
            f"corrected_total_m={ticket.get('corrected_total_m')!r}",
        )
    if not close_step("1_reset", before):
        raise Abort("reset failed, so the baseline is unknown; the rest was not run")

    # -- 2. Maya before the correction ---------------------------------------------------
    t.step(
        "2. Maya asks before the correction "
        f"(the model draft's {usd_m(STORY.wrong_m)} double count)"
    )
    before = len(t.failures)
    maya = ask(client, "maya", CAPEX_QUESTION, str(uuid.uuid4()))
    timings["maya_before"] = chat_timings(maya)
    state["answers"]["maya_before"] = maya.answer[:300]
    if show_chat(t, "maya", maya):
        t.check(
            (maya.evidence or {}).get("memory_state") == "ok",
            "evidence memory_state is ok",
            f"memory_state={(maya.evidence or {}).get('memory_state')!r}",
        )
        t.check(
            mentions(maya.answer, STORY.wrong_m),
            f"the answer states the model draft's {usd_m(STORY.wrong_m)}",
            f"no {usd_m(STORY.wrong_m)} in the answer",
        )
        t.check(
            (maya.done or {}).get("capex") is None,
            "done has no capex (nothing is reconciled yet)",
            f"capex={(maya.done or {}).get('capex')!r}",
        )
        carried = sorted({str(c["record_id"]) for c in maya.cards if c.get("record_id")})
        t.check(not carried, "no card carries a record_id", f"record_ids={carried}")
    close_step("2_maya_before", before)

    # -- 3. Maya approves; Omar asks meanwhile -------------------------------------------
    t.step("3. Maya approves the correction; Omar asks while it is indexing")
    before = len(t.failures)
    review_code = f"NS-{random.randint(0, 9999):04d}"
    approved_at = time.perf_counter()
    post = client.post(
        "/api/corrections",
        json={
            "ticket_id": "R-17",
            "text": CORRECTION_TEXT,
            "share": "org",
            "review_code": review_code,
        },
        headers=as_user("maya"),
    )
    timings["approve_post_s"] = round(time.perf_counter() - approved_at, 3)
    posted = safe_json(post)
    record_id = posted.get("record_id")
    t.check(post.status_code == 202, "POST /api/corrections -> 202", describe(post))
    t.check(
        posted.get("status") == "indexing",
        "its status is indexing",
        f"status={posted.get('status')!r}",
    )
    t.check(
        posted.get("visible_to") == "Northstar analysts",
        "visible_to is Northstar analysts",
        f"visible_to={posted.get('visible_to')!r}",
    )
    if not t.check(isinstance(record_id, str) and record_id, "it returned a record_id"):
        close_step("3_approve", before)
        raise Abort("no record_id came back, so the rest was not run")
    state["record_id"], state["review_code"] = record_id, review_code
    print(f"  record_id {record_id}, review code {review_code}", flush=True)

    during_box: dict[str, Any] = {}

    def omar_during_indexing() -> None:
        try:
            with httpx.Client(base_url=BASE_URL, timeout=300) as other:
                during_box["chat"] = ask(other, "omar", CAPEX_QUESTION, str(uuid.uuid4()))
        except Exception as error:  # reported from the main thread
            during_box["error"] = f"{type(error).__name__}: {error}"

    thread = threading.Thread(target=omar_during_indexing, name="omar-during", daemon=True)
    thread.start()

    status: Any = "indexing"
    error_text: Any = None
    while True:
        poll = client.get(f"/api/corrections/{record_id}", headers=as_user("maya"))
        if poll.status_code == 200:
            polled = safe_json(poll)
            status, error_text = polled.get("status"), polled.get("error")
            if polled.get("review_code"):
                review_code = state["review_code"] = str(polled["review_code"])
        if status in ("remembered", "failed"):
            break
        if time.perf_counter() - approved_at > REMEMBER_TIMEOUT_SECONDS:
            status = f"still {status} after {REMEMBER_TIMEOUT_SECONDS}s"
            break
        time.sleep(POLL_SECONDS)
    waited = seconds(time.perf_counter() - approved_at)
    remembered = status == "remembered"
    timings["approve_to_remembered_s"] = waited if remembered else None
    t.check(
        remembered,
        f"the correction is remembered {waited}s after Maya approved",
        f"status={status!r} after {waited}s, error={error_text!r}",
    )

    thread.join(timeout=300)
    during: Chat | None = during_box.get("chat")
    if during is None:
        t.fail(
            "omar's chat during indexing did not complete: "
            f"{during_box.get('error', 'still running')}"
        )
    else:
        timings["omar_during_indexing"] = chat_timings(during)
        state["answers"]["omar_during_indexing"] = during.answer[:300]
        if show_chat(t, "omar, during indexing", during):
            check_no_northstar(t, "omar, during indexing", during, None, record_id, review_code)
    close_step("3_approve", before)

    # -- 4. retry is idempotent ----------------------------------------------------------
    if not remembered:
        steps["4_retry"] = steps["5_ben_after"] = "SKIPPED"
        t.note("steps 4 and 5 skipped: the correction was never remembered")
    else:
        t.step("4. Retry on the remembered correction changes nothing")
        before = len(t.failures)
        started = time.perf_counter()
        for attempt in (1, 2):
            retry = client.post(f"/api/corrections/{record_id}/retry", headers=as_user("maya"))
            t.check(retry.status_code == 202, f"retry {attempt} -> 202", describe(retry))
        final: Any = None
        deadline = time.perf_counter() + 120
        while True:
            final = safe_json(
                client.get(f"/api/corrections/{record_id}", headers=as_user("maya"))
            ).get("status")
            if final != "indexing" or time.perf_counter() > deadline:
                break
            time.sleep(POLL_SECONDS)
        timings["retry_s"] = seconds(time.perf_counter() - started)
        t.check(final == "remembered", "status stays remembered", f"status={final!r}")
        ticket = get_ticket(client)
        count = str(ticket.get("notes") or "").count(record_id)
        t.check(count == 1, f"R-17 notes name {record_id} exactly once", f"count={count}")
        t.check(
            ticket.get("status") == "approved",
            "R-17 is approved",
            f"status={ticket.get('status')!r}",
        )
        t.check(
            ticket.get("corrected_total_m") == STORY.total_m,
            f"R-17 corrected_total_m is {STORY.total_m} (the Form 10-K total)",
            f"corrected_total_m={ticket.get('corrected_total_m')!r}",
        )
        close_step("4_retry", before)

        # -- 5. Ben, fresh session -------------------------------------------------------
        t.step(
            f"5. Ben asks in a new session ({usd_m(STORY.total_m)} including the first "
            "quarter, correction card)"
        )
        before = len(t.failures)
        ben = ask(client, "ben", CAPEX_QUESTION, str(uuid.uuid4()))
        timings["ben_after"] = chat_timings(ben)
        state["answers"]["ben_after"] = ben.answer[:300]
        if show_chat(t, "ben", ben):
            t.check(
                mentions(ben.answer, STORY.total_m),
                f"the answer states the Form 10-K total, {usd_m(STORY.total_m)}",
                f"no {usd_m(STORY.total_m)} in the answer",
            )
            t.check(
                FIRST_QUARTER.search(ben.answer),
                "the answer mentions the first quarter",
                "no mention of the first quarter",
            )
            t.check(
                mentions(ben.answer, STORY.component_m),
                f"the answer states the first quarter's {usd_m(STORY.component_m)}",
                f"no {usd_m(STORY.component_m)} in the answer",
            )
            capex = (ben.done or {}).get("capex")
            t.check(
                capex_matches(capex),
                "done.capex is "
                + ", ".join(f"{key} {value}" for key, value in EXPECTED_CAPEX.items()),
                f"capex={capex!r}",
            )
            t.check(
                any(
                    card.get("record_id") == record_id and card.get("dataset") == "northstar_brain"
                    for card in ben.cards
                ),
                f"a northstar_brain card carries {record_id}",
                "cards: "
                + str([(card.get("dataset"), card.get("record_id")) for card in ben.cards])[:300],
            )
            ben_recall = recall_contexts(client, "ben", CAPEX_QUESTION)
            places = normalize("\n".join([ben.answer, ben.card_text, ben_recall]))
            t.check(
                normalize(review_code) in places,
                f"review code {review_code} is in Ben's answer, cards or raw recall",
                "the review code is nowhere in what Ben received",
            )
        close_step("5_ben_after", before)

    # -- 6. Omar, fresh session ------------------------------------------------------------
    t.step("6. Omar asks in a new session (no correction; Meridian data)")
    before = len(t.failures)
    omar = ask(client, "omar", CAPEX_QUESTION, str(uuid.uuid4()))
    timings["omar_after"] = chat_timings(omar)
    state["answers"]["omar_after"] = omar.answer[:300]
    if show_chat(t, "omar", omar):
        omar_recall = recall_contexts(client, "omar", CAPEX_QUESTION)
        check_no_northstar(t, "omar", omar, omar_recall, record_id, review_code)
        t.check(
            any(card.get("dataset") == "meridian_brain" for card in omar.cards),
            "at least one meridian_brain card",
            f"cards from {sorted({str(card.get('dataset')) for card in omar.cards})}",
        )
        t.check(
            MERIDIAN_MARKER.lower() in normalize(omar_recall),
            f"Omar's raw recall contains {MERIDIAN_MARKER}",
            "the Meridian marker is not in Omar's raw recall",
        )
    if remembered and timings["omar_after"]["wall_s"] is not None:
        timings["approve_remembered_omar_s"] = round(
            timings["approve_to_remembered_s"] + timings["omar_after"]["wall_s"], 2
        )
        print(
            f"  Maya approve -> remembered {timings['approve_to_remembered_s']}s, then Omar's "
            f"answer {timings['omar_after']['wall_s']}s: {timings['approve_remembered_omar_s']}s",
            flush=True,
        )
    close_step("6_omar_after", before)


def run_stamp() -> tuple[str, str]:
    """``(file stamp in local time, readable Pacific time)`` for this run."""
    now = datetime.now().astimezone()
    readable = now.strftime("%Y-%m-%d %H:%M:%S %Z")
    try:
        from zoneinfo import ZoneInfo

        readable = now.astimezone(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d %H:%M:%S %Z")
    except Exception:
        pass
    return now.strftime("%Y%m%d-%H%M%S"), readable


def cell(value: Any) -> str:
    return f"{value:.2f}" if isinstance(value, (int, float)) else "n/a"


def chat_rows(label: str, timing: dict[str, Any] | None) -> list[tuple[str, str]]:
    timing = timing or {}
    return [
        (f"{label}: evidence cards on screen", cell(timing.get("evidence_s"))),
        (f"{label}: first answer token", cell(timing.get("first_token_s"))),
        (
            f"{label}: full answer (server recall + answer)",
            f"{cell(timing.get('wall_s'))} "
            f"({cell(timing.get('recall_s'))} + {cell(timing.get('answer_s'))})",
        ),
    ]


def write_markdown(
    readable: str,
    log_name: str,
    result: str,
    timings: dict[str, Any],
    steps: dict[str, str],
    state: dict[str, Any],
    failures: list[str],
) -> None:
    rows: list[tuple[str, str]] = [
        ("Reset and reseed (`scripts/seed.py --url`)", cell(timings.get("reset_s")))
    ]
    rows += chat_rows("Maya asks before the correction", timings.get("maya_before"))
    rows += [
        (
            "Maya approves: `POST /api/corrections` returns 202",
            cell(timings.get("approve_post_s")),
        ),
        (
            "Maya approve -> remembered (write, then a recall that finds the record)",
            cell(timings.get("approve_to_remembered_s")),
        ),
    ]
    rows += chat_rows(
        "Omar asks while the correction is indexing", timings.get("omar_during_indexing")
    )
    rows += chat_rows("Ben asks in a new session", timings.get("ben_after"))
    rows += chat_rows("Omar asks after remembered", timings.get("omar_after"))
    rows += [
        (
            "**Maya approve -> remembered -> Omar's answer**",
            f"**{cell(timings.get('approve_remembered_omar_s'))}**",
        ),
        ("Whole run", cell(timings.get("total_s"))),
    ]
    lines = [
        "# DeskRelay demo timings",
        "",
        "Latest `scripts/e2e_api.py` run against the live server over HTTP. This file is",
        f"overwritten by every run; the raw numbers are in `logs/{log_name}` (gitignored).",
        "",
        f"- Run: {readable}",
        f"- Server: {base_label()}",
        f"- Chat model: {state.get('model') or 'n/a'}",
        f"- Result: **{result}**",
        "",
        "| Step | Seconds |",
        "|---|---|",
    ]
    lines += [f"| {label} | {value} |" for label, value in rows]
    lines += [
        "",
        "Times are wall-clock from the client: request sent until the event arrived. A full",
        "answer also shows the server's own `recall_s` and `answer_s` from the `done` event.",
        "",
        "| Check | Result |",
        "|---|---|",
    ]
    lines += [f"| {key.replace('_', ' ')} | {value} |" for key, value in steps.items()]
    if failures:
        lines += ["", "Failures:", ""]
        lines += [f"- {failure}" for failure in failures]
    TIMINGS_DOC.parent.mkdir(parents=True, exist_ok=True)
    TIMINGS_DOC.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    t = Report("e2e")
    timings: dict[str, Any] = {}
    steps: dict[str, str] = {}
    state: dict[str, Any] = {"model": None, "record_id": None, "review_code": None, "answers": {}}
    stamp, readable = run_stamp()
    started = time.perf_counter()
    try:
        with httpx.Client(base_url=BASE_URL, timeout=300) as client:
            run(client, t, timings, steps, state)
    except Abort as error:
        t.fail(str(error))
    except httpx.HTTPError as error:
        t.fail(
            f"HTTP failure talking to {base_label()}: {type(error).__name__}: {error} "
            f"({START_HINT})"
        )
    timings["total_s"] = seconds(time.perf_counter() - started)
    result = "PASS" if not t.failures else "FAIL"

    log_name = f"e2e_{stamp}.json"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (LOG_DIR / log_name).write_text(
        json.dumps(
            {
                "run": readable,
                "server": base_label(),
                "model": state["model"],
                "result": result,
                "steps": steps,
                "failures": t.failures,
                "timings": timings,
                "record_id": state["record_id"],
                "review_code": state["review_code"],
                "answers": state["answers"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"\n[e2e] timings written to logs/{log_name}", flush=True)
    if "maya_before" in timings:
        write_markdown(readable, log_name, result, timings, steps, state, t.failures)
        print("[e2e] docs/demo_timings.md updated with this run", flush=True)
    else:
        print("[e2e] docs/demo_timings.md left as it was: the run stopped before any question")

    if t.failures:
        print(f"[e2e] {len(t.failures)} failure(s):")
        for failure in t.failures:
            print(f"  - {failure}")
    print(f"E2E: {result}")
    return 0 if result == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
