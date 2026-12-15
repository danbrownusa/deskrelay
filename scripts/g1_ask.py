#!/usr/bin/env python
"""G1 step 2: a FRESH process that only asks Cognee a question.

Nothing is added or cognified here. Whatever the answer knows comes from the
memory that ``scripts/g1_load.py`` left on disk before it exited.

Usage: g1_ask.py ["another question"]
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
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

QUESTION = "What is Voltara's total capex and does it include the pilot?"
DATASETS = [PUBLIC_FILINGS, NORTHSTAR_BRAIN]

# Facts that exist only in the loaded filing; the question itself contains neither.
EXPECTED_FACTS = {
    "$80 million total capex": r"\$?\s*80(?:\.0+)?\s*(?:million|mn|m)\b",
    "$20 million pilot": r"\$?\s*20(?:\.0+)?\s*(?:million|mn|m)\b",
}


async def main() -> int:
    question = " ".join(sys.argv[1:]).strip() or QUESTION
    try:
        gateway = MemoryGateway()
        print(f"[g1_ask] pid={os.getpid()} store={gateway.settings.data_dir}")
        print("[g1_ask] fresh process: no add, no cognify, recall only.")
        result = await gateway.recall(question, DATASETS)
        await gateway.close()
    except (ConfigError, MemoryGatewayError) as error:
        print(f"[g1_ask] ERROR: {error}")
        return 2

    print(f"\nQUESTION: {result.query}")
    print(f"DATASETS: {', '.join(result.datasets)}")
    print("\nANSWER:")
    print(result.answer or "(no answer)")
    print("\nSOURCES:")
    if not result.sources:
        print("- (Cognee reported no evidence references)")
    for source in result.sources:
        print(
            f"- dataset={source.dataset} source_id={source.source_id} "
            f"document={source.document} data_id={source.data_id} "
            f"evidence={'+'.join(source.kinds) or 'n/a'} x{source.references}"
        )
    quotes = [(item.dataset, quote) for item in result.answers for quote in item.evidence]
    if quotes:
        print("\nEVIDENCE QUOTED BY COGNEE:")
        for dataset, quote in quotes:
            print(f"- [{dataset}] {quote}")
    for note in result.notes:
        print(f"NOTE: {note}")
    print(f"\n[g1_ask] recall took {result.seconds:.1f}s")

    if question != QUESTION:
        return 0
    missing = [
        fact
        for fact, pattern in EXPECTED_FACTS.items()
        if not re.search(pattern, result.answer, flags=re.IGNORECASE)
    ]
    if missing:
        print(f"[g1_ask] G1 CHECK: FAIL - answer is missing: {', '.join(missing)}")
        return 1
    print(f"[g1_ask] G1 CHECK: PASS - answer from memory states {' and '.join(EXPECTED_FACTS)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
