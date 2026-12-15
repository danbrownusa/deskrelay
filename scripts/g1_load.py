#!/usr/bin/env python
"""G1 step 1: load two distinct sources into Cognee, build memory, then exit.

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
    NORTHSTAR_BRAIN,
    PUBLIC_FILINGS,
    MemoryGateway,
    MemoryGatewayError,
)

# (file, dataset, source_id)
SOURCES = [
    (REPO_ROOT / "data" / "public" / "voltara_10q_excerpt.md", PUBLIC_FILINGS, "voltara-10q-capex"),
    (REPO_ROOT / "data" / "northstar" / "jira_R-17.md", NORTHSTAR_BRAIN, "northstar-jira-R-17"),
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
    for path, dataset, source_id in SOURCES:
        receipt = await gateway.add_source(path, dataset, source_id)
        print(
            f"[g1_load] added {path.relative_to(REPO_ROOT)} -> dataset={receipt.dataset} "
            f"source_id={receipt.source_id} data_ids={receipt.data_ids} status={receipt.status}"
        )
    added = time.perf_counter()

    statuses = await gateway.cognify([dataset for _, dataset, _ in SOURCES])
    for dataset, status in statuses.items():
        print(f"[g1_load] cognify dataset={dataset} status={status}")
    done = time.perf_counter()

    await gateway.close()
    print(f"[g1_load] timing add={added - started:.1f}s cognify={done - added:.1f}s")
    print("[g1_load] done. Memory is on disk; this process now exits.")
    failed = [name for name, status in statuses.items() if "Errored" in status]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
