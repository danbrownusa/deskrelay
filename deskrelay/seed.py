"""The demo baseline: what every dataset and the ticket store hold before Maya's correction.

``reseed`` runs inside whichever process owns the Cognee stores: the API server (the
loopback-only reset endpoint) or ``scripts/seed.py`` when no server is running.

Private datasets are deliberately not seeded. A dataset that does not exist yet is an
ordinary outcome for recall ("empty"), and a private dataset is created by the first
note its owner keeps.
"""

from __future__ import annotations

import shutil
import time
from typing import Any

from deskrelay.config import REPO_ROOT, Settings
from deskrelay.memory import (
    MERIDIAN_BRAIN,
    NORTHSTAR_BRAIN,
    PUBLIC_FILINGS,
    MemoryGatewayError,
)
from deskrelay.policy import USERS

DATA = REPO_ROOT / "data"

# (file, dataset, source_id)
SOURCES = (
    (DATA / "public" / "voltara_10q_excerpt.md", PUBLIC_FILINGS, "voltara-10q-capex"),
    (DATA / "northstar" / "jira_R-17.md", NORTHSTAR_BRAIN, "northstar-jira-R-17"),
    (
        DATA / "northstar" / "model_draft_voltara_capex.md",
        NORTHSTAR_BRAIN,
        "northstar-model-draft-voltara-capex",
    ),
    (DATA / "meridian" / "note_M-8.md", MERIDIAN_BRAIN, "meridian-note-M-8"),
)
SEEDED_DATASETS = (PUBLIC_FILINGS, NORTHSTAR_BRAIN, MERIDIAN_BRAIN)


def all_datasets() -> list[str]:
    """Every dataset the app can write to: the seeded ones and each user's private one."""
    return [*SEEDED_DATASETS, *(user.private_dataset for user in USERS.values())]


def wipe_files(settings: Settings) -> None:
    """Delete Cognee's on-disk stores. Only safe when no process has them open."""
    for directory in (settings.system_root, settings.data_root, settings.cache_root):
        shutil.rmtree(directory, ignore_errors=True)


async def reseed(gateway: Any, store: Any) -> dict[str, Any]:
    """Wipe every dataset, load the baseline sources, rebuild memory, reset the ticket."""
    started = time.perf_counter()
    forgotten = [name for name in all_datasets() if await gateway.forget_dataset(name)]
    wiped = time.perf_counter()

    for path, dataset, source_id in SOURCES:
        await gateway.add_source(path, dataset, source_id)
    statuses = await gateway.cognify(list(SEEDED_DATASETS))
    failed = sorted(name for name, status in statuses.items() if "Errored" in status)
    unbuilt = sorted(set(SEEDED_DATASETS) - set(statuses))
    if failed or unbuilt:
        raise MemoryGatewayError(
            f"Seeding failed: cognify errored for {failed}, did not report {unbuilt}."
        )
    store.reset()
    done = time.perf_counter()
    return {
        "datasets": statuses,
        "forgotten": forgotten,
        "sources": [source_id for _, _, source_id in SOURCES],
        "wipe_s": round(wiped - started, 2),
        "seed_s": round(done - wiped, 2),
        "seconds": round(done - started, 2),
    }
