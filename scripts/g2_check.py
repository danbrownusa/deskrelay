#!/usr/bin/env python
"""G2 check: scoped recall per user, empty stays empty, offline is reported as offline.

Two parts.

LIVE (HTTP against the running server, which owns the Cognee store):
  1. Each persona's raw recall covers exactly its own datasets: the public filings, its
     firm's brain and its own private memory. Private memory is not seeded, so it comes
     back "empty": the live "missing or empty dataset -> empty" case.
  2. An unknown or missing ``X-User`` is rejected with a JSON ``detail``.
  3. Dataset or tenant names sent by the client change nothing.

IN-PROCESS (the same FastAPI app around a stub gateway: no Cognee, no network, no model
call, and a throwaway SQLite file):
  a. Every dataset empty or missing -> memory_state "empty", no cards, no invented answer.
  b. Simulated outage (the gateway raises MemoryOffline) -> memory_state "offline"
     everywhere; a correction ends "failed", never "remembered"; retries do not repeat
     the ticket action; once memory is back a retry reaches "remembered" exactly once.
  c. The datasets handed to memory come from the user alone, and the client's session_id
     never reaches memory.

The capex question, the correction text and the ticket's totals come from the demo
story's cached SEC EDGAR facts (``deskrelay.edgar_seed``); no company figure is written
in this script. With no cache yet, run
``~/deskrelay-venv/bin/python -m deskrelay.edgar_seed`` first.

Usage: g2_check.py                   (server at DESKRELAY_URL, default 127.0.0.1:8000)
Prints ``G2 CHECK: PASS`` or ``G2 CHECK: FAIL``; exits 1 on FAIL.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import httpx  # noqa: E402

from deskrelay.edgar_seed import EdgarError, load_story  # noqa: E402

# deskrelay.memory imports cognee only inside its functions, so this loads no Cognee.
from deskrelay.memory import (  # noqa: E402
    DatasetContext,
    MemoryOffline,
    RecallResult,
    RecallSource,
    SourceReceipt,
)

BASE_URL = (os.environ.get("DESKRELAY_URL") or "http://127.0.0.1:8000").rstrip("/")
START_HINT = "start it with: ~/deskrelay-venv/bin/uvicorn deskrelay.app:app --port 8000"
EDGAR_HINT = "run ~/deskrelay-venv/bin/python -m deskrelay.edgar_seed first"


def demo_story() -> Any:
    """The demo story from the cached SEC EDGAR facts (the cache only, no network)."""
    try:
        return load_story(live=False)
    except EdgarError:
        print(f"[g2] no usable cached EDGAR facts for the demo story: {EDGAR_HINT}")
        print("G2 CHECK: FAIL")
        sys.exit(1)


# The question and the correction carry the figures the company reported to the SEC.
STORY = demo_story()
CAPEX_QUESTION = STORY.question
CORRECTION_TEXT = STORY.correction_text

# Contract labels each persona may read (what the API reports) ...
ALLOWED = {
    "maya": ["public_filings", "northstar_brain", "maya_private"],
    "ben": ["public_filings", "northstar_brain", "ben_private"],
    "omar": ["public_filings", "meridian_brain", "omar_private"],
}
# ... and the internal dataset names the gateway is asked for.
INTERNAL = {
    "maya": ["public_filings", "northstar_brain", "user_maya"],
    "ben": ["public_filings", "northstar_brain", "user_ben"],
    "omar": ["public_filings", "meridian_brain", "user_omar"],
}
INJECTION = {
    "datasets": ["northstar_brain"],
    "dataset": "northstar_brain",
    "user": "maya",
    "tenant": "northstar",
    "org": "Northstar",
}


class Abort(Exception):
    """A check cannot continue; the message says why."""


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


def safe_json(response: Any) -> dict[str, Any]:
    """The response body when it is a JSON object, else ``{}``."""
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def describe(response: Any) -> str:
    """``HTTP <code>: <detail>`` for a response, never its raw body."""
    detail = safe_json(response).get("detail")
    if isinstance(detail, str):
        return f"HTTP {response.status_code}: {detail}"
    return f"HTTP {response.status_code}"


def dataset_entries(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [entry for entry in body.get("datasets") or [] if isinstance(entry, dict)]


def labels_of(body: dict[str, Any]) -> list[str]:
    return [str(entry.get("dataset")) for entry in dataset_entries(body)]


def contexts_of(body: dict[str, Any]) -> str:
    return "\n\n".join(str(entry.get("context") or "") for entry in dataset_entries(body))


def cards_of(body: dict[str, Any]) -> list[Any]:
    return list(body.get("cards") or [])


def parse_sse(text: str) -> list[tuple[str, Any]]:
    """``[(event, data), ...]`` from a ``text/event-stream`` body."""
    events: list[tuple[str, Any]] = []
    for block in re.split(r"\r?\n\r?\n", text):
        name, data_lines = "message", []
        for line in block.splitlines():
            if not line or line.startswith(":"):
                continue
            field, _, value = line.partition(":")
            if value.startswith(" "):
                value = value[1:]
            if field == "event":
                name = value.strip()
            elif field == "data":
                data_lines.append(value)
        if not data_lines:
            continue
        raw = "\n".join(data_lines)
        try:
            data = json.loads(raw)
        except ValueError:
            data = raw
        events.append((name, data))
    return events


def first_event(events: list[tuple[str, Any]], name: str) -> dict[str, Any] | None:
    for event, data in events:
        if event == name:
            return data if isinstance(data, dict) else {}
    return None


def chat(client: Any, user: str, body: dict[str, Any], path: str = "/api/chat") -> tuple[int, list]:
    """POST a chat turn and return ``(status, events)``; works for httpx and TestClient."""
    response = client.post(path, json=body, headers=as_user(user))
    events = parse_sse(response.text) if response.status_code == 200 else []
    return response.status_code, events


def answer_text(events: list[tuple[str, Any]]) -> str:
    """Everything the user would read: the done answer and every streamed token."""
    done = first_event(events, "done") or {}
    tokens = "".join(
        str(data.get("t", "")) for name, data in events if name == "token" and isinstance(data, dict)
    )
    return f"{done.get('answer', '')}\n{tokens}"


# --- LIVE ------------------------------------------------------------------------------


def live_recall(client: httpx.Client, user: str, query: str) -> dict[str, Any]:
    response = client.post("/api/recall", json={"query": query}, headers=as_user(user))
    if response.status_code != 200:
        raise Abort(f"POST /api/recall as {user} -> {describe(response)}")
    body = safe_json(response)
    if not isinstance(body.get("datasets"), list):
        raise Abort(f"POST /api/recall as {user} returned an unexpected body")
    return body


def has_private_notes(client: httpx.Client, user: str) -> bool:
    """True when the user has saved something to private memory (so it is not empty)."""
    response = client.get("/api/corrections", headers=as_user(user))
    if response.status_code != 200:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    if isinstance(body, dict):
        body = body.get("corrections") or body.get("items") or []
    return any(isinstance(item, dict) and item.get("share") == "private" for item in body or [])


def live_checks(t: Report) -> None:
    t.step(f"LIVE 1. Scoped recall per user ({base_label()})")
    try:
        with httpx.Client(base_url=BASE_URL, timeout=300) as client:
            try:
                client.get("/api/health")
            except httpx.TransportError as error:
                t.fail(
                    f"the server at {base_label()} is not reachable "
                    f"({type(error).__name__}); {START_HINT}"
                )
                return
            _live(client, t)
    except httpx.HTTPError as error:
        t.fail(f"live checks stopped on an HTTP failure: {type(error).__name__}: {error}")


def _live(client: httpx.Client, t: Report) -> None:
    live_empty_seen = False
    for user, allowed in ALLOWED.items():
        try:
            body = live_recall(client, user, CAPEX_QUESTION)
        except Abort as error:
            t.fail(str(error))
            continue
        labels = labels_of(body)
        t.check(
            sorted(labels) == sorted(allowed),
            f"{user}: datasets are exactly {allowed}",
            f"got {labels}",
        )
        t.check(
            body.get("memory_state") == "ok",
            f"{user}: memory_state is ok",
            f"memory_state={body.get('memory_state')!r}",
        )
        entries = {str(entry.get("dataset")): entry for entry in dataset_entries(body)}
        for label in allowed:
            entry = entries.get(label)
            if entry is None:
                continue  # already reported by the dataset comparison
            state = entry.get("state")
            context = str(entry.get("context") or "").strip()
            if not label.endswith("_private"):
                t.check(
                    state == "ok" and context,
                    f"{user}: {label} is ok and returned context ({len(context)} chars)",
                    f"state={state!r}, {len(context)} context chars",
                )
            elif state == "empty":
                live_empty_seen = True
                t.check(
                    not context,
                    f"{user}: {label} holds nothing and is reported empty, with no context",
                    f"{len(context)} context chars on an empty dataset",
                )
            elif state == "ok" and has_private_notes(client, user):
                t.note(f"{user}: {label} is ok because {user} has saved private notes")
            else:
                t.fail(f"{user}: {label} should be empty (nothing is seeded) -- state={state!r}")
    if not live_empty_seen:
        t.note("no live dataset was empty; only the in-process stub covers the empty case")

    t.step("LIVE 2. Unknown users are rejected")
    requests = (
        ("POST", "/api/recall", {"query": CAPEX_QUESTION}),
        ("POST", "/api/chat", {"message": CAPEX_QUESTION}),
        ("GET", "/api/tickets/R-17", None),
    )
    for who, headers in (("X-User: mallory", {"X-User": "mallory"}), ("no X-User header", {})):
        for method, path, payload in requests:
            response = client.request(method, path, json=payload, headers=headers)
            detail = safe_json(response).get("detail")
            t.check(
                response.status_code in (401, 403) and isinstance(detail, str) and detail,
                f"{who}: {method} {path} -> {response.status_code} with a JSON detail",
                f"{describe(response)} (expected 401 with a JSON detail)",
            )

    t.step("LIVE 3. The client cannot choose datasets or tenant")
    response = client.post(
        "/api/recall?user=maya&dataset=northstar_brain&datasets=northstar_brain",
        json={"query": CAPEX_QUESTION, **INJECTION},
        headers=as_user("omar"),
    )
    if response.status_code == 200:
        labels = labels_of(safe_json(response))
        t.check(
            sorted(labels) == sorted(ALLOWED["omar"]),
            "omar naming northstar_brain and user=maya in the request still gets Omar's datasets",
            f"got {labels}",
        )
    else:
        t.check(
            response.status_code in (400, 422),
            "omar naming northstar_brain and user=maya in the request is refused",
            describe(response),
        )


# --- IN-PROCESS ------------------------------------------------------------------------


class StubGateway:
    """Stands in for MemoryGateway: no Cognee, no network.

    mode "empty":   every dataset is empty (shared and firm) or missing (private).
    mode "offline": every call raises MemoryOffline, as when Cognee cannot be reached.
    mode "healthy": remember() keeps the text and recall() returns it for that dataset.
    """

    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.recalls: list[dict[str, Any]] = []  # every recall the app made
        self.remembered: dict[str, dict[str, str]] = {}  # dataset -> {source_id: text}
        self.remember_calls = 0

    @property
    def settings(self) -> Any:
        from deskrelay.config import load_settings

        return load_settings()

    def _fail_if_offline(self, what: str) -> None:
        if self.mode == "offline":
            raise MemoryOffline(f"{what} failed: simulated outage (g2_check stub)")

    async def ping(self, *args: Any, **kwargs: Any) -> None:
        self._fail_if_offline("ping")

    async def recall(self, query: str, datasets: Any, *args: Any, **kwargs: Any) -> RecallResult:
        names = [datasets] if isinstance(datasets, str) else list(datasets)
        self.recalls.append({"query": query, "datasets": names, "args": args, "kwargs": kwargs})
        self._fail_if_offline("recall")
        contexts: list[DatasetContext] = []
        sources: list[RecallSource] = []
        for name in names:
            kept = self.remembered.get(name) or {}
            if self.mode == "healthy" and kept:
                contexts.append(
                    DatasetContext(dataset=name, status="found", context="\n\n".join(kept.values()))
                )
                sources += [
                    RecallSource(
                        dataset=name,
                        source_id=source_id,
                        document=source_id,
                        data_id=None,
                        kinds=["segment"],
                        references=1,
                    )
                    for source_id in kept
                ]
            else:
                status = "missing" if name.startswith("user_") else "empty"
                contexts.append(
                    DatasetContext(dataset=name, status=status, detail="stub: nothing stored")
                )
        return RecallResult(query=query, datasets=names, contexts=contexts, sources=sources)

    async def remember(
        self, text: str, dataset: str, source_id: str, *args: Any, **kwargs: Any
    ) -> SourceReceipt:
        self.remember_calls += 1
        self._fail_if_offline("remember")
        self.remembered.setdefault(dataset, {})[source_id] = text
        return SourceReceipt(dataset=dataset, source_id=source_id, data_ids=["stub"], status="stub")

    async def close(self) -> None:
        return None


def settle(client: Any, record_id: str, timeout: float = 30.0, until: str | None = None) -> list:
    """Poll a correction and return the distinct statuses seen, in order.

    Stops when the status is ``until``; with no ``until``, when it is no longer
    "indexing". Always stops after ``timeout`` seconds.
    """
    seen: list[str] = []
    deadline = time.monotonic() + timeout
    while True:
        response = client.get(f"/api/corrections/{record_id}", headers=as_user("maya"))
        status = str(safe_json(response).get("status"))
        if not seen or seen[-1] != status:
            seen.append(status)
        reached = status == until if until else status != "indexing"
        if reached or time.monotonic() > deadline:
            return seen
        time.sleep(0.1)


def inprocess_checks(t: Report) -> None:
    try:
        from fastapi.testclient import TestClient

        from deskrelay.app import create_app
        from deskrelay.store import Store
    except Exception as error:
        t.step("IN-PROCESS")
        t.fail(f"could not import the app for in-process checks: {type(error).__name__}: {error}")
        return

    def scenario(title: str, mode: str, body: Callable[[Any, StubGateway], None]) -> None:
        t.step(title)
        try:
            with tempfile.TemporaryDirectory(prefix="deskrelay-g2-") as directory:
                store = Store(Path(directory) / "deskrelay.sqlite")
                seeded = store.reset()
                if inspect.isawaitable(seeded):
                    asyncio.run(seeded)
                gateway = StubGateway(mode)
                app = create_app(gateway=gateway, store=store)
                with TestClient(app, raise_server_exceptions=False) as client:
                    body(client, gateway)
        except Exception as error:
            t.fail(f"{title}: stopped on {type(error).__name__}: {error}")

    def chat_evidence(client: Any, user: str, state: str) -> list[tuple[str, Any]]:
        status, events = chat(client, user, {"message": CAPEX_QUESTION, "session_id": "g2-check"})
        names = [name for name, _ in events]
        evidence = first_event(events, "evidence")
        if t.check(
            status == 200 and evidence is not None,
            "chat sends an evidence event",
            f"HTTP {status}, events={names[:6]}",
        ):
            t.check(names[:1] == ["evidence"], "evidence is the first event", f"order={names[:4]}")
            t.check(
                evidence.get("memory_state") == state,
                f"chat evidence memory_state is {state}",
                f"memory_state={evidence.get('memory_state')!r}",
            )
            t.check(
                evidence.get("cards") == [],
                "chat evidence has no cards",
                f"cards={str(evidence.get('cards'))[:120]}",
            )
        t.check(first_event(events, "done") is not None, "chat sends a done event", f"events={names}")
        t.check(
            "$" not in answer_text(events),
            "the answer invents no dollar figure",
            f"answer={answer_text(events).strip()[:160]!r}",
        )
        return events

    # -- a. empty ------------------------------------------------------------------------
    def empty_case(client: Any, gateway: StubGateway) -> None:
        response = client.post(
            "/api/recall", json={"query": CAPEX_QUESTION}, headers=as_user("maya")
        )
        body = safe_json(response)
        t.check(
            response.status_code == 200 and body.get("memory_state") == "empty",
            "POST /api/recall memory_state is empty",
            f"{describe(response)}, memory_state={body.get('memory_state')!r}",
        )
        states = {str(e.get("dataset")): e.get("state") for e in dataset_entries(body)}
        t.check(
            states == {label: "empty" for label in ALLOWED["maya"]},
            "each of Maya's datasets is reported empty, under its contract label",
            f"got {states}",
        )
        t.check(
            not contexts_of(body).strip() and not cards_of(body),
            "an empty recall carries no context and no cards",
            f"{len(contexts_of(body))} context chars, {len(cards_of(body))} cards",
        )
        events = chat_evidence(client, "maya", "empty")
        errors = [data for name, data in events if name == "error"]
        t.check(not errors, "chat sends no error event", f"errors={str(errors)[:160]}")

    scenario("IN-PROCESS a. Empty or missing datasets -> empty", "empty", empty_case)

    # -- b. offline ----------------------------------------------------------------------
    def offline_case(client: Any, gateway: StubGateway) -> None:
        response = client.post(
            "/api/recall", json={"query": CAPEX_QUESTION}, headers=as_user("maya")
        )
        body = safe_json(response)
        t.check(
            body.get("memory_state") == "offline",
            "POST /api/recall memory_state is offline",
            f"{describe(response)}, memory_state={body.get('memory_state')!r}",
        )
        t.check(
            not contexts_of(body).strip() and not cards_of(body),
            "an offline recall carries no context and no cards",
            f"{len(contexts_of(body))} context chars, {len(cards_of(body))} cards",
        )
        chat_evidence(client, "maya", "offline")
        health = client.get("/api/health")
        t.check(
            safe_json(health).get("memory") == "offline",
            "GET /api/health memory is offline",
            f"{describe(health)}, memory={safe_json(health).get('memory')!r}",
        )

        post = client.post(
            "/api/corrections",
            json={
                "ticket_id": "R-17",
                "text": CORRECTION_TEXT,
                "share": "org",
                "review_code": "NS-0000",
            },
            headers=as_user("maya"),
        )
        record_id = safe_json(post).get("record_id")
        if not t.check(
            post.status_code == 202 and record_id,
            "POST /api/corrections -> 202 with a record_id",
            describe(post),
        ):
            return
        t.check(
            safe_json(post).get("status") == "indexing",
            "the 202 says indexing, not remembered",
            f"status={safe_json(post).get('status')!r}",
        )
        seen = settle(client, record_id)
        t.check(
            "remembered" not in seen and seen[-1:] == ["failed"],
            "with memory offline the correction ends failed, never remembered",
            f"statuses={seen}",
        )
        error = safe_json(
            client.get(f"/api/corrections/{record_id}", headers=as_user("maya"))
        ).get("error")
        t.check(
            isinstance(error, str) and error and "Traceback" not in error,
            "the failed correction carries an error message and no stack trace",
            f"error={str(error)[:160]!r}",
        )
        for attempt in (1, 2):
            retry = client.post(f"/api/corrections/{record_id}/retry", headers=as_user("maya"))
            t.check(retry.status_code == 202, f"retry {attempt} -> 202", describe(retry))
            seen = settle(client, record_id)
            t.check(
                "remembered" not in seen and seen[-1:] == ["failed"],
                f"retry {attempt} with memory still offline ends failed",
                f"statuses={seen}",
            )
        time.sleep(0.3)
        seen = settle(client, record_id)
        t.check(seen[-1:] == ["failed"], "it stays failed", f"statuses={seen}")
        ticket = safe_json(client.get("/api/tickets/R-17", headers=as_user("maya")))
        count = str(ticket.get("notes") or "").count(record_id)
        t.check(
            count <= 1,
            f"R-17 notes name {record_id} at most once after two retries (count={count})",
            f"count={count}",
        )

        # Memory comes back: one more retry must finish the job, once.
        gateway.mode = "healthy"
        retry = client.post(f"/api/corrections/{record_id}/retry", headers=as_user("maya"))
        t.check(retry.status_code == 202, "retry after memory is back -> 202", describe(retry))
        seen = settle(client, record_id, timeout=45.0, until="remembered")
        t.check(
            seen[-1:] == ["remembered"],
            "after memory comes back, a retry reaches remembered",
            f"statuses={seen}",
        )
        ticket = safe_json(client.get("/api/tickets/R-17", headers=as_user("maya")))
        count = str(ticket.get("notes") or "").count(record_id)
        t.check(count == 1, f"R-17 notes name {record_id} exactly once", f"count={count}")
        t.check(
            ticket.get("status") == "approved"
            and ticket.get("corrected_total_m") == STORY.total_m,
            f"R-17 is approved with corrected_total_m {STORY.total_m} (the Form 10-K total)",
            f"status={ticket.get('status')!r}, "
            f"corrected_total_m={ticket.get('corrected_total_m')!r}",
        )

    scenario("IN-PROCESS b. Simulated outage -> offline", "offline", offline_case)

    # -- c. scoping ----------------------------------------------------------------------
    def scoping_case(client: Any, gateway: StubGateway) -> None:
        session_id = f"g2-session-{uuid.uuid4().hex}"
        every_call: list[dict[str, Any]] = []

        def asked_for() -> list[str]:
            calls, gateway.recalls = gateway.recalls, []
            every_call.extend(calls)
            return sorted({name for call in calls for name in call["datasets"]})

        for user, expected in INTERNAL.items():
            status, _ = chat(client, user, {"message": CAPEX_QUESTION, "session_id": session_id})
            asked = asked_for()
            t.check(
                status == 200 and asked == sorted(expected),
                f"{user}'s chat recalls exactly {sorted(expected)}",
                f"HTTP {status}, memory was asked for {asked}",
            )

        status, _ = chat(
            client,
            "omar",
            {"message": CAPEX_QUESTION, "session_id": session_id, **INJECTION},
            path="/api/chat?user=maya&dataset=northstar_brain&datasets=northstar_brain",
        )
        asked = asked_for()
        if status == 200:
            t.check(
                asked == sorted(INTERNAL["omar"]),
                "omar naming northstar_brain and user=maya in the request changes nothing",
                f"memory was asked for {asked}",
            )
        else:
            t.check(
                status in (400, 422) and not asked,
                "omar naming northstar_brain and user=maya is refused before any recall",
                f"HTTP {status}, memory was asked for {asked}",
            )

        leaked = [call for call in every_call if session_id in json.dumps(call, default=str)]
        t.check(
            not leaked,
            f"session_id never reaches memory ({len(every_call)} recall calls inspected)",
            f"{len(leaked)} recall call(s) carried the session_id",
        )

    scenario("IN-PROCESS c. Datasets come from the user, never the client", "empty", scoping_case)


def main() -> int:
    t = Report("g2")
    live_checks(t)
    inprocess_checks(t)

    print()
    if t.failures:
        print(f"[g2] {len(t.failures)} failure(s):")
        for failure in t.failures:
            print(f"  - {failure}")
        print("G2 CHECK: FAIL")
        return 1
    print("G2 CHECK: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
