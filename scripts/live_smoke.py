"""Real-network smoke test for deskrelay.live: what SEC EDGAR reports for NVDA and AAPL.

Run from the repo root:
    ~/deskrelay-venv/bin/python scripts/live_smoke.py [TICKER ...]

Not part of the test suite. It makes three requests for the first company and two for
each one after it. The SEC asks automated clients to declare a User-Agent with a name
and a contact address: set DESKRELAY_SEC_USER_AGENT (in .env or the environment)
before running; see docs/live_data.md. Nothing printed here is a secret, and the
User-Agent itself is never printed.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from deskrelay import live  # noqa: E402


async def main(tickers: list[str]) -> int:
    try:  # .env values (DESKRELAY_SEC_USER_AGENT among them) reach the environment
        from deskrelay.config import load_settings

        load_settings()
    except Exception as error:
        print(f"note: settings not loaded ({type(error).__name__}); using the environment")
    declared = "set" if os.environ.get(live.USER_AGENT_ENV, "").strip() else "NOT set (generic name)"
    print(f"{live.USER_AGENT_ENV}: {declared}")
    source = live.LiveData()
    try:
        index = await source.tickers()
    except live.LiveDataError as error:
        print(f"FAILED: ticker list: {error}")
        return 1
    print(f"ticker list: {len(index.by_ticker)} tickers")
    failures = 0
    for ticker in tickers:
        company = index.by_ticker.get(ticker.upper())
        if company is None:
            print(f"\n{ticker}: not in the SEC ticker list")
            failures += 1
            continue
        try:
            facts = await source.company_facts(company)
        except live.LiveDataError as error:
            print(f"\n{ticker}: FAILED: {error}")
            failures += 1
            continue
        print(f"\n{'=' * 78}\n{facts.text()}\n\nevidence card: {facts.summary()}")
        for link in facts.links():
            print(f"  link: {link['label']} -> {link['url']}")
    question = "Compare Apple's revenue and cash with NVDA"
    found = [company.ticker for company in live.detect_companies(question, index)]
    print(f"\ndetected in {question!r}: {found}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:] or ["NVDA", "AAPL"])))
