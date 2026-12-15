"""The demo baseline: what every dataset and the ticket store hold before Maya's correction.

``reseed`` runs inside whichever process owns the Cognee stores: the API server (the
loopback-only reset endpoint) or ``scripts/seed.py`` when no server is running.

Every figure in the baseline is a real SEC EDGAR fact. ``reseed`` first loads the story
from ``deskrelay.edgar_seed`` (a live fetch, or the cached facts when EDGAR cannot be
reached) and renders the sources and the ticket from it. Nothing is read from
hand-written files, and with no facts at all nothing is wiped and seeding fails.

Private datasets are deliberately not seeded. A dataset that does not exist yet is an
ordinary outcome for recall ("empty"), and a private dataset is created by the first
note its owner keeps.
"""

from __future__ import annotations

import asyncio
import shutil
import time
from typing import Any

from deskrelay.config import Settings
from deskrelay.edgar_seed import (
    MERIDIAN_NOTE_SOURCE_ID,
    MODEL_DRAFT_SOURCE_ID,
    PUBLIC_SOURCE_ID,
    TICKET_SOURCE_ID,
    EdgarError,
    Story,
    load_story,
)
from deskrelay.memory import (
    MERIDIAN_BRAIN,
    NORTHSTAR_BRAIN,
    PUBLIC_FILINGS,
    MemoryGatewayError,
)
from deskrelay.policy import USERS

SEEDED_DATASETS = (PUBLIC_FILINGS, NORTHSTAR_BRAIN, MERIDIAN_BRAIN)


def sources(story: Story) -> tuple[tuple[str, str, str], ...]:
    """``(text, dataset, source_id)`` for the baseline, rendered from the story's facts.

    The public facts go to the shared dataset; the ticket and the uncorrected model
    draft to Northstar's brain; Meridian's own note to Meridian's brain only.
    """
    return (
        (story.public_doc(), PUBLIC_FILINGS, PUBLIC_SOURCE_ID),
        (story.ticket_doc(), NORTHSTAR_BRAIN, TICKET_SOURCE_ID),
        (story.model_draft_doc(), NORTHSTAR_BRAIN, MODEL_DRAFT_SOURCE_ID),
        (story.meridian_note_doc(), MERIDIAN_BRAIN, MERIDIAN_NOTE_SOURCE_ID),
    )


def all_datasets() -> list[str]:
    """Every dataset the app can write to: the seeded ones and each user's private one."""
    return [*SEEDED_DATASETS, *(user.private_dataset for user in USERS.values())]


def wipe_files(settings: Settings) -> None:
    """Delete Cognee's on-disk stores. Only safe when no process has them open."""
    for directory in (settings.system_root, settings.data_root, settings.cache_root):
        shutil.rmtree(directory, ignore_errors=True)


async def reseed(gateway: Any, store: Any, *, live: bool = True) -> dict[str, Any]:
    """Load the EDGAR facts, wipe every dataset, load the baseline, reset the ticket.

    ``live`` fetches the facts from EDGAR (and refreshes the cache); a failed fetch
    falls back to the cached facts.
    """
    started = time.perf_counter()
    try:
        # Before anything is wiped: without facts, the memory already there is kept.
        story = await asyncio.to_thread(load_story, live=live)
    except EdgarError as error:
        raise MemoryGatewayError(f"Seeding failed: {error}") from error
    fetched = time.perf_counter()

    forgotten = [name for name in all_datasets() if await gateway.forget_dataset(name)]
    wiped = time.perf_counter()

    baseline = sources(story)
    for text, dataset, source_id in baseline:
        await gateway.add_source(text, dataset, source_id)
    statuses = await gateway.cognify(list(SEEDED_DATASETS))
    failed = sorted(name for name, status in statuses.items() if "Errored" in status)
    unbuilt = sorted(set(SEEDED_DATASETS) - set(statuses))
    if failed or unbuilt:
        raise MemoryGatewayError(
            f"Seeding failed: cognify errored for {failed}, did not report {unbuilt}."
        )
    store.reset([story.ticket_seed()])
    done = time.perf_counter()
    return {
        "datasets": statuses,
        "forgotten": forgotten,
        "sources": [source_id for _, _, source_id in baseline],
        "edgar": {
            "ticker": story.ticker,
            "fiscal_year": story.fiscal_year,
            "origin": story.origin,
            "fetched_at": story.fetched_at,
        },
        "edgar_s": round(fetched - started, 2),
        "wipe_s": round(wiped - fetched, 2),
        "seed_s": round(done - wiped, 2),
        "seconds": round(done - started, 2),
    }
