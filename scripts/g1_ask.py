#!/usr/bin/env python
"""G1 step 2: a FRESH process that only asks.

Nothing is added or cognified here. The context comes from the memory that
``scripts/g1_load.py`` left on disk before it exited: Cognee recalls it without
writing an answer, and the app's chat model answers from that context alone.

Usage: g1_ask.py ["another question"]
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from pathlib import Path

PROCESS_STARTED = time.perf_counter()
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from deskrelay.answer import AnswerError, answer_from_memory  # noqa: E402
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


def missing_facts(text: str) -> list[str]:
    return [
        fact
        for fact, pattern in EXPECTED_FACTS.items()
        if not re.search(pattern, text, flags=re.IGNORECASE)
    ]


async def main() -> int:
    question = " ".join(sys.argv[1:]).strip() or QUESTION
    try:
        gateway = MemoryGateway()
        print(f"[g1_ask] pid={os.getpid()} store={gateway.settings.data_dir}")
        print("[g1_ask] fresh process: no add, no cognify. Recall context, then answer from it.")
        result = await gateway.recall(question, DATASETS)
        answer = await answer_from_memory(question, result, gateway.settings)
        await gateway.close()
    except (ConfigError, MemoryGatewayError, AnswerError) as error:
        print(f"[g1_ask] ERROR: {error}")
        return 2

    print(f"\nQUESTION: {result.query}")
    print(f"DATASETS: {', '.join(result.datasets)}")
    print("\nANSWER:")
    print(answer.text)
    print("\nMEMORY RECALLED:")
    for item in result.contexts:
        note = f" ({item.detail})" if item.detail else ""
        print(
            f"- dataset={item.dataset} status={item.status} "
            f"context_chars={len(item.context)} recall={item.seconds:.1f}s{note}"
        )
    print("\nSOURCES:")
    if not result.sources:
        print("- (Cognee reported no evidence references)")
    for source in result.sources:
        print(
            f"- dataset={source.dataset} source_id={source.source_id} "
            f"document={source.document} data_id={source.data_id} "
            f"evidence={'+'.join(source.kinds) or 'n/a'} x{source.references}"
        )
    total = time.perf_counter() - PROCESS_STARTED
    print(
        f"\n[g1_ask] timing recall={result.seconds:.1f}s answer={answer.seconds:.1f}s "
        f"({answer.model or 'no model call'}) process={total:.1f}s"
    )

    if question != QUESTION:
        return 0
    not_recalled = missing_facts(result.context)
    if not_recalled:
        print(f"[g1_ask] G1 CHECK: FAIL - recalled memory is missing: {', '.join(not_recalled)}")
        return 1
    not_answered = missing_facts(answer.text)
    if not_answered:
        print(f"[g1_ask] G1 CHECK: FAIL - answer is missing: {', '.join(not_answered)}")
        return 1
    print(
        "[g1_ask] G1 CHECK: PASS - recalled from memory and answered: "
        f"{' and '.join(EXPECTED_FACTS)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
