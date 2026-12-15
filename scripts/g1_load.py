#!/usr/bin/env python
"""G1 step 1: load two distinct sources into Cognee, build memory, then exit.

The two sources are rendered from SEC EDGAR facts fetched live here (the cached facts
when EDGAR cannot be reached; see ``deskrelay.edgar_seed``): the company's public capex
facts and Northstar's ticket R-17. With neither EDGAR nor a cache the run stops; no
figure is made up.

Also seeds one placeholder line into every private dataset so none starts empty.
Nothing is asked here. ``scripts/g1_ask.py`` asks from a separate, fresh process.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from deskrelay.config import ConfigError  # noqa: E402
from deskrelay.edgar_seed import (  # noqa: E402
    PUBLIC_SOURCE_ID,
    TICKET_SOURCE_ID,
    EdgarError,
    Story,
    load_story,
)
from deskrelay.memory import (  # noqa: E402
    MERIDIAN_BRAIN,
    NORTHSTAR_BRAIN,
    PUBLIC_FILINGS,
    MemoryGateway,
    MemoryGatewayError,
    user_dataset,
)


def sources(story: Story) -> list[tuple[str, str, str]]:
    """(text, dataset, source_id): the two sources, rendered from the story's EDGAR facts."""
    return [
        (story.public_doc(), PUBLIC_FILINGS, PUBLIC_SOURCE_ID),
        (story.ticket_doc(), NORTHSTAR_BRAIN, TICKET_SOURCE_ID),
    ]


# (dataset, source_id, text): one line for every private dataset. A dataset with no
# memory has nothing to search, so each gets a line saying whose memory it is. The
# lines claim nothing about what the dataset holds and name no other tenant.
PLACEHOLDERS = [
    (
        NORTHSTAR_BRAIN,
        "placeholder-northstar-brain",
        "This dataset is the private company brain of Northstar Research: research drafts, "
        "tickets, approved insights and corrections that only Northstar analysts may read.",
    ),
    (
        MERIDIAN_BRAIN,
        "placeholder-meridian-brain",
        "This dataset is the private company brain of Meridian Research: analyst notes, "
        "tickets and approved insights that only Meridian analysts may read.",
    ),
    (
        user_dataset("maya"),
        "placeholder-user-maya",
        "This dataset is the private memory of Maya, an analyst at Northstar Research: "
        "research notes Maya chose to keep private.",
    ),
    (
        user_dataset("ben"),
        "placeholder-user-ben",
        "This dataset is the private memory of Ben, an analyst at Northstar Research: "
        "research notes Ben chose to keep private.",
    ),
    (
        user_dataset("omar"),
        "placeholder-user-omar",
        "This dataset is the private memory of Omar, an analyst at Meridian Research: "
        "research notes Omar chose to keep private.",
    ),
]


async def main() -> int:
    try:
        return await load()
    except (ConfigError, MemoryGatewayError, EdgarError) as error:
        print(f"[g1_load] ERROR: {error}")
        return 2


async def load() -> int:
    gateway = MemoryGateway()
    print(f"[g1_load] pid={os.getpid()} store={gateway.settings.data_dir}")
    print(f"[g1_load] config={gateway.settings.describe()}")
    # Live SEC EDGAR facts, or the cached ones when EDGAR cannot be reached. With
    # neither, EdgarError ends the run before anything is loaded.
    story = await asyncio.to_thread(load_story, live=True)
    print(
        f"[g1_load] EDGAR facts: {story.ticker} {story.fiscal_label} from {story.origin}, "
        f"fetched {story.fetched_at}"
    )

    started = time.perf_counter()
    datasets: list[str] = []
    for text, dataset, source_id in sources(story):
        # A str is stored as literal text; it is never read as a path or URL.
        receipt = await gateway.add_source(text, dataset, source_id)
        datasets.append(dataset)
        print(
            f"[g1_load] added {source_id} ({len(text)} chars) -> dataset={receipt.dataset} "
            f"source_id={receipt.source_id} data_ids={receipt.data_ids} status={receipt.status}"
        )
    for dataset, source_id, text in PLACEHOLDERS:
        receipt = await gateway.add_source(text, dataset, source_id)
        datasets.append(dataset)
        print(
            f"[g1_load] seeded placeholder -> dataset={receipt.dataset} "
            f"source_id={receipt.source_id} data_ids={receipt.data_ids} status={receipt.status}"
        )
    added = time.perf_counter()

    statuses = await gateway.cognify(datasets)
    for dataset, status in statuses.items():
        print(f"[g1_load] cognify dataset={dataset} status={status}")
    done = time.perf_counter()

    await gateway.close()
    print(
        f"[g1_load] timing add={added - started:.1f}s cognify={done - added:.1f}s "
        f"total={done - started:.1f}s"
    )
    print("[g1_load] done. Memory is on disk; this process now exits.")
    expected = set(datasets)
    failed = [name for name, status in statuses.items() if "Errored" in status]
    unbuilt = sorted(expected - set(statuses))
    if failed or unbuilt:
        print(f"[g1_load] ERROR: cognify failed={failed} not_reported={unbuilt}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
