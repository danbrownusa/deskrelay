#!/usr/bin/env python
"""G1 step 1: load two distinct sources into Cognee, build memory, then exit.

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
from deskrelay.memory import (  # noqa: E402
    MERIDIAN_BRAIN,
    NORTHSTAR_BRAIN,
    PUBLIC_FILINGS,
    MemoryGateway,
    MemoryGatewayError,
    user_dataset,
)

# (file, dataset, source_id)
SOURCES = [
    (REPO_ROOT / "data" / "public" / "voltara_10q_excerpt.md", PUBLIC_FILINGS, "voltara-10q-capex"),
    (REPO_ROOT / "data" / "northstar" / "jira_R-17.md", NORTHSTAR_BRAIN, "northstar-jira-R-17"),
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
    except (ConfigError, MemoryGatewayError) as error:
        print(f"[g1_load] ERROR: {error}")
        return 2


async def load() -> int:
    gateway = MemoryGateway()
    print(f"[g1_load] pid={os.getpid()} store={gateway.settings.data_dir}")
    print(f"[g1_load] config={gateway.settings.describe()}")

    started = time.perf_counter()
    datasets: list[str] = []
    for path, dataset, source_id in SOURCES:
        receipt = await gateway.add_source(path, dataset, source_id)
        datasets.append(dataset)
        print(
            f"[g1_load] added {path.relative_to(REPO_ROOT)} -> dataset={receipt.dataset} "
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
