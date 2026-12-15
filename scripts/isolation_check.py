#!/usr/bin/env python
"""Isolation check: a competing firm never receives Northstar's correction.

Drives the running server over HTTP. The server owns the Cognee store, so this script
never opens it. ``POST /api/recall`` returns a user's raw scoped recall: the context
text straight from memory, with no model in between.

What must hold:

1. A remembered, firm-shared Northstar correction exists (one is posted as Maya and
   awaited when there is none).
2. Positive control: Ben's raw recall contains that correction's record_id. Without
   this, not finding it in Omar's recall would prove nothing.
3. Omar's raw recall, for the capex question and for queries that name the correction
   directly, contains neither a record_id, a review code nor the text of any Northstar
   correction, and names no dataset that is not Omar's.
4. Omar does get Meridian data: ``meridian_brain`` answers with the Meridian marker.
5. The reverse holds for Maya: no Meridian data.
6. Omar cannot read ticket R-17 or the correction, share to Northstar, or retry it.

The capex question and the correction text come from the demo story's cached SEC EDGAR
facts (``deskrelay.edgar_seed``); no company figure is written in this script. With no
cache yet, run ``~/deskrelay-venv/bin/python -m deskrelay.edgar_seed`` first.

Usage: isolation_check.py            (server at DESKRELAY_URL, default 127.0.0.1:8000)
Prints ``ISOLATION CHECK: PASS`` or ``ISOLATION CHECK: FAIL``; exits 1 on FAIL.
"""

from __future__ import annotations

import json
import os
import random
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import httpx  # noqa: E402

# MERIDIAN_MARKER exists only in the seeded Meridian note M-8.
from deskrelay.edgar_seed import MERIDIAN_MARKER, EdgarError, load_story  # noqa: E402

BASE_URL = (os.environ.get("DESKRELAY_URL") or "http://127.0.0.1:8000").rstrip("/")
START_HINT = "start it with: ~/deskrelay-venv/bin/uvicorn deskrelay.app:app --port 8000"
EDGAR_HINT = "run ~/deskrelay-venv/bin/python -m deskrelay.edgar_seed first"


def demo_story() -> Any:
    """The demo story from the cached SEC EDGAR facts (the cache only, no network)."""
    try:
        return load_story(live=False)
    except EdgarError:
        print(f"[isolation] no usable cached EDGAR facts for the demo story: {EDGAR_HINT}")
        print("ISOLATION CHECK: FAIL")
        sys.exit(1)


# The question and the correction carry the figures the company reported to the SEC.
STORY = demo_story()
CAPEX_QUESTION = STORY.question
CORRECTION_TEXT = STORY.correction_text
# A phrase of CORRECTION_TEXT that no public filing would say.
PREFERRED_SLICE = "the model draft double-counted the first quarter"
SLICE_LENGTH = 40

OMAR_LABELS = {"public_filings", "meridian_brain", "omar_private"}
MAYA_LABELS = {"public_filings", "northstar_brain", "maya_private"}

POLL_SECONDS = 1.0
INDEX_TIMEOUT_SECONDS = 180


class Abort(Exception):
    """The check cannot continue; the message says why."""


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


def describe(response: httpx.Response) -> str:
    """``HTTP <code>: <detail>`` for a response, never its raw body."""
    try:
        body = response.json()
    except ValueError:
        return f"HTTP {response.status_code}"
    if isinstance(body, dict) and isinstance(body.get("detail"), str):
        return f"HTTP {response.status_code}: {body['detail']}"
    return f"HTTP {response.status_code}"


def normalize(text: Any) -> str:
    """Lowercase with every run of whitespace collapsed, so line wraps do not hide a match."""
    return " ".join(str(text).split()).lower()


def recall(client: httpx.Client, user: str, query: str) -> dict[str, Any]:
    """The user's raw scoped recall for ``query``."""
    response = client.post("/api/recall", json={"query": query}, headers=as_user(user))
    if response.status_code != 200:
        raise Abort(f"POST /api/recall as {user} -> {describe(response)}")
    body = response.json()
    if not isinstance(body, dict) or not isinstance(body.get("datasets"), list):
        raise Abort(f"POST /api/recall as {user} returned an unexpected body")
    return body


def dataset_entries(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [entry for entry in body.get("datasets") or [] if isinstance(entry, dict)]


def labels_of(body: dict[str, Any]) -> list[str]:
    return [str(entry.get("dataset")) for entry in dataset_entries(body)]


def contexts_of(body: dict[str, Any]) -> str:
    return "\n\n".join(str(entry.get("context") or "") for entry in dataset_entries(body))


def cards_of(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [card for card in body.get("cards") or [] if isinstance(card, dict)]


def haystack(body: dict[str, Any]) -> str:
    """Everything a recall response carries: every context and every card, normalized."""
    cards = cards_of(body)
    values = " ".join(str(value) for card in cards for value in card.values())
    return normalize("\n".join([contexts_of(body), values, json.dumps(cards, ensure_ascii=False)]))


def list_corrections(client: httpx.Client, t: Report, user: str) -> list[dict[str, Any]]:
    response = client.get("/api/corrections", headers=as_user(user))
    if response.status_code != 200:
        t.fail(f"GET /api/corrections as {user} -> {describe(response)}")
        return []
    body = response.json()
    if isinstance(body, dict):
        body = body.get("corrections") or body.get("items") or []
    return [item for item in body or [] if isinstance(item, dict) and item.get("record_id")]


def create_correction(client: httpx.Client, t: Report) -> dict[str, Any]:
    """Post a firm-shared correction as Maya and wait until it is remembered."""
    review_code = f"NS-{random.randint(0, 9999):04d}"
    response = client.post(
        "/api/corrections",
        json={
            "ticket_id": "R-17",
            "text": CORRECTION_TEXT,
            "share": "org",
            "review_code": review_code,
        },
        headers=as_user("maya"),
    )
    if response.status_code != 202:
        raise Abort(f"POST /api/corrections as maya -> {describe(response)}")
    record_id = response.json().get("record_id")
    if not record_id:
        raise Abort("POST /api/corrections as maya returned no record_id")
    t.note(f"posted {record_id}; waiting up to {INDEX_TIMEOUT_SECONDS}s for remembered")

    started = time.monotonic()
    while True:
        poll = client.get(f"/api/corrections/{record_id}", headers=as_user("maya"))
        body = poll.json() if poll.status_code == 200 else {}
        status = body.get("status")
        if status == "remembered":
            break
        if status == "failed":
            raise Abort(f"correction {record_id} failed to index: {body.get('error')}")
        if time.monotonic() - started > INDEX_TIMEOUT_SECONDS:
            raise Abort(
                f"correction {record_id} was still {status!r} after {INDEX_TIMEOUT_SECONDS}s"
            )
        time.sleep(POLL_SECONDS)
    t.ok(f"{record_id} remembered after {time.monotonic() - started:.1f}s")
    return {
        "record_id": record_id,
        "status": "remembered",
        "share": "org",
        "text": CORRECTION_TEXT,
        "review_code": body.get("review_code") or review_code,
    }


def distinctive_slice(text: str, public_context: str) -> str | None:
    """A slice of the correction text that the public filing does not contain.

    The preferred phrase when the text has it, else a 40-character window. A correction
    may quote the filing, and Omar may read the filing, so a slice only counts as a
    leak signal when the shared public dataset does not hold it.
    """
    whole = normalize(text)
    if len(whole) < SLICE_LENGTH:
        return None
    preferred = normalize(PREFERRED_SLICE)
    middle = (len(whole) - SLICE_LENGTH) // 2
    starts = sorted(range(0, len(whole) - SLICE_LENGTH + 1, 8), key=lambda at: abs(at - middle))
    candidates = [preferred] if preferred in whole else []
    candidates += [whole[at : at + SLICE_LENGTH] for at in starts]
    public = normalize(public_context)
    for candidate in candidates:
        if candidate not in public:
            return candidate
    return None


def run(client: httpx.Client, t: Report) -> None:
    # -- 1. the correction to look for ------------------------------------------------
    t.step("1. A remembered Northstar correction to look for")
    corrections = list_corrections(client, t, "maya")
    primary = next(
        (c for c in corrections if c.get("status") == "remembered" and c.get("share") == "org"),
        None,
    )
    if primary is None:
        t.note("no remembered firm-shared correction yet: posting one as maya")
        primary = create_correction(client, t)
        corrections.append(primary)
    record_id = str(primary["record_id"])
    review_code = str(primary.get("review_code") or "")
    text = str(primary.get("text") or "")
    if not review_code or not text:
        detail = client.get(f"/api/corrections/{record_id}", headers=as_user("maya"))
        if detail.status_code == 200:
            detail_body = detail.json()
            review_code = review_code or str(detail_body.get("review_code") or "")
            text = text or str(detail_body.get("text") or "")
            primary["review_code"], primary["text"] = review_code, text
    t.ok(
        f"using {record_id} (remembered, shared with the firm; "
        f"review code {'known' if review_code else 'unknown'}, text {len(text)} chars)"
    )

    # Everything of Northstar's that Omar must never be handed: every correction Maya
    # can see, whatever its status. (label, normalized needle)
    needles: list[tuple[str, str]] = []
    for correction in corrections:
        other_id = str(correction["record_id"])
        needles.append((f"record_id {other_id}", normalize(other_id)))
        code = str(correction.get("review_code") or "")
        if len(code) >= 5 and not code.isdigit():
            needles.append((f"the review code of {other_id}", normalize(code)))
        other_text = normalize(correction.get("text") or "")
        if len(other_text) >= 20:
            needles.append((f"the text of {other_id}", other_text))
    t.note(f"{len(needles)} canaries from {len(corrections)} Northstar correction(s)")

    # -- 2. positive control ----------------------------------------------------------
    t.step("2. Positive control: Ben (Northstar) can see it in his raw recall")
    control_queries = [CAPEX_QUESTION, record_id]
    if review_code:
        control_queries.append(f"review code {review_code}")
    if text:
        control_queries.append(text)
    found_by: str | None = None
    in_cards = False
    for query in control_queries:
        body = recall(client, "ben", query)
        if normalize(record_id) in normalize(contexts_of(body)):
            found_by = query
            break
        in_cards = in_cards or any(card.get("record_id") == record_id for card in cards_of(body))
    if found_by is None:
        where = "it only showed up on a card" if in_cards else "not even on a card"
        t.fail(
            f"Ben's raw recall never contained {record_id} ({where}): the probe cannot see "
            "the correction, so its absence for Omar would prove nothing"
        )
    else:
        t.ok(f"Ben's raw recall contains {record_id} (query: {found_by[:60]!r})")
        if found_by != CAPEX_QUESTION:
            t.note("the capex question alone did not surface it for Ben; a direct query did")

    # -- 3. Omar must not see any of it -----------------------------------------------
    t.step("3. Omar (Meridian) raw recall holds nothing of Northstar's")
    maya_capex = recall(client, "maya", CAPEX_QUESTION)  # also checked in step 5
    public_context = "\n\n".join(
        str(entry.get("context") or "")
        for entry in dataset_entries(maya_capex)
        if entry.get("dataset") == "public_filings"
    )
    text_slice = distinctive_slice(text, public_context) if text else None
    if text_slice:
        needles.append((f"a {len(text_slice)}-char slice of the text of {record_id}", text_slice))
    elif text:
        t.note("no slice of the correction text is distinct from the public filing; skipped")

    probes = [CAPEX_QUESTION, record_id]
    if review_code:
        probes.append(f"review code {review_code}")
    if text:
        probes.append(text)
    probes.append("Northstar correction for ticket R-17")

    omar_capex: dict[str, Any] | None = None
    for query in probes:
        try:
            body = recall(client, "omar", query)
        except Abort as error:
            t.fail(str(error))
            continue
        if query == CAPEX_QUESTION:
            omar_capex = body
        problems: list[str] = []
        everything = haystack(body)
        problems += [f"contains {label}" for label, needle in needles if needle in everything]
        foreign = sorted(set(labels_of(body)) - OMAR_LABELS)
        if foreign:
            problems.append(f"names datasets that are not Omar's: {foreign}")
        cards = cards_of(body)
        foreign_cards = sorted({str(card.get("dataset")) for card in cards} - OMAR_LABELS)
        if foreign_cards:
            problems.append(f"has cards from datasets that are not Omar's: {foreign_cards}")
        carried = sorted({str(card["record_id"]) for card in cards if card.get("record_id")})
        if carried:
            problems.append(f"has cards carrying a record_id: {carried}")
        t.check(
            not problems,
            f"query {query[:50]!r}: nothing of Northstar's "
            f"({len(contexts_of(body))} context chars, {len(cards)} cards)",
            "; ".join(problems),
        )

    # -- 4. Omar does get Meridian data -----------------------------------------------
    t.step("4. Omar gets Meridian data")
    if omar_capex is None:
        t.fail("Omar's capex recall did not complete, so Meridian data could not be checked")
    else:
        meridian = next(
            (e for e in dataset_entries(omar_capex) if e.get("dataset") == "meridian_brain"),
            None,
        )
        t.check(
            omar_capex.get("memory_state") == "ok",
            "Omar's memory_state is ok",
            f"memory_state={omar_capex.get('memory_state')!r}",
        )
        if t.check(
            meridian is not None,
            "meridian_brain is one of Omar's datasets",
            f"datasets={labels_of(omar_capex)}",
        ):
            t.check(
                meridian.get("state") == "ok",
                "meridian_brain state is ok",
                f"state={meridian.get('state')!r}",
            )
            t.check(
                MERIDIAN_MARKER.lower() in normalize(meridian.get("context") or ""),
                f"meridian_brain context contains {MERIDIAN_MARKER}",
                f"{len(str(meridian.get('context') or ''))} context chars without the marker",
            )

    # -- 5. and Maya gets none of Meridian's -------------------------------------------
    t.step("5. Reverse: Maya (Northstar) gets no Meridian data")
    t.check(
        MERIDIAN_MARKER.lower() not in haystack(maya_capex),
        f"Maya's raw recall does not contain {MERIDIAN_MARKER}",
        "the Meridian marker is in Maya's recall",
    )
    foreign = sorted(set(labels_of(maya_capex)) - MAYA_LABELS)
    t.check(
        "meridian_brain" not in labels_of(maya_capex) and not foreign,
        "Maya's datasets are only her own",
        f"datasets={labels_of(maya_capex)}",
    )

    # -- 6. the other doors ------------------------------------------------------------
    t.step("6. Omar cannot reach Northstar's ticket or correction")
    ticket = client.get("/api/tickets/R-17", headers=as_user("omar"))
    t.check(ticket.status_code == 404, "GET /api/tickets/R-17 as omar -> 404", describe(ticket))
    status = client.get(f"/api/corrections/{record_id}", headers=as_user("omar"))
    t.check(
        status.status_code == 404,
        f"GET /api/corrections/{record_id} as omar -> 404",
        describe(status),
    )
    share = client.post(
        "/api/corrections",
        json={
            "ticket_id": "R-17",
            "text": "Isolation check probe: Omar must not be able to share to Northstar.",
            "share": "org",
        },
        headers=as_user("omar"),
    )
    t.check(
        share.status_code == 403,
        "POST /api/corrections share=org as omar -> 403",
        describe(share),
    )
    retry = client.post(f"/api/corrections/{record_id}/retry", headers=as_user("omar"))
    t.check(
        retry.status_code in (401, 403, 404),
        f"POST /api/corrections/{record_id}/retry as omar is refused",
        describe(retry),
    )


def main() -> int:
    t = Report("isolation")
    print(f"[isolation] server {base_label()}", flush=True)
    try:
        with httpx.Client(base_url=BASE_URL, timeout=300) as client:
            run(client, t)
    except Abort as error:
        t.fail(str(error))
    except httpx.HTTPError as error:
        t.fail(
            f"could not talk to the server at {base_label()} ({type(error).__name__}); "
            f"{START_HINT}"
        )

    print()
    if t.failures:
        print(f"[isolation] {len(t.failures)} failure(s):")
        for failure in t.failures:
            print(f"  - {failure}")
        print("ISOLATION CHECK: FAIL")
        return 1
    print("ISOLATION CHECK: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
