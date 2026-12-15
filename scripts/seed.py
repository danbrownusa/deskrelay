#!/usr/bin/env python
"""Wipe and reseed the demo baseline: every Cognee dataset and the R-17 ticket store.

Two ways, because only one process may own the Cognee stores:

* a DeskRelay server is running: ask it to reset itself (POST /api/admin/reset);
* no server: wipe the store files and reseed in this process.

The baseline holds no made-up figure. The process that reseeds starts by fetching the
company's XBRL facts live from SEC EDGAR (``deskrelay.edgar_seed``) and renders the
public source, Northstar's model draft and ticket R-17, and Meridian's note from them.
When EDGAR cannot be reached, the facts last fetched (``data/public/edgar_<ticker>.json``)
are used instead; with no cache either, seeding fails. SEC asks automated clients to
identify themselves: set ``DESKRELAY_SEC_USER_AGENT`` in ``.env`` to the app name plus a
contact email.

Usage:
  unset OPENAI_API_KEY ANTHROPIC_API_KEY; scripts/seed.py              # auto-detect
  scripts/seed.py --url http://127.0.0.1:8000                           # require the server
  scripts/seed.py --in-process                                          # server must be stopped

Prints SEED: PASS or SEED: FAIL and exits nonzero on FAIL.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

DEFAULT_URL = os.environ.get("DESKRELAY_URL", "http://127.0.0.1:8000")
RESET_TIMEOUT_SECONDS = 600
# Every /api route but health, users and models needs an allowlisted X-User persona.
RESET_USER = os.environ.get("DESKRELAY_RESET_USER", "maya")


def server_is_up(url: str) -> bool:
    import httpx

    try:
        return httpx.get(f"{url}/api/health", timeout=30).status_code == 200
    except httpx.HTTPError:
        return False


def reset_via_server(url: str) -> int:
    import httpx

    started = time.perf_counter()
    try:
        response = httpx.post(
            f"{url}/api/admin/reset",
            # The server refuses a reset that does not confirm itself with this header.
            headers={"X-User": RESET_USER, "X-Confirm-Reset": "yes"},
            timeout=RESET_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as error:
        print(f"[seed] reset request failed: {type(error).__name__}")
        return 1
    if response.status_code != 200:
        print(f"[seed] server refused the reset: HTTP {response.status_code} {response.text[:300]}")
        return 1
    print(f"[seed] server reseeded in {time.perf_counter() - started:.1f}s:")
    print(json.dumps(response.json(), indent=2))
    return 0


async def reset_in_process() -> int:
    from deskrelay.app import STORE_FILE
    from deskrelay.config import ConfigError, load_settings
    from deskrelay.memory import MemoryGateway, MemoryGatewayError
    from deskrelay.seed import reseed, wipe_files
    from deskrelay.store import Store

    try:
        settings = load_settings()
        print(f"[seed] pid={os.getpid()} store={settings.data_dir}")
        wipe_files(settings)  # before Cognee loads: nothing has the stores open
        gateway = MemoryGateway(settings)
        summary = await reseed(gateway, Store(settings.data_dir / STORE_FILE))
        await gateway.close()
    except (ConfigError, MemoryGatewayError) as error:
        print(f"[seed] ERROR: {error}")
        return 1
    print(json.dumps(summary, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", help="reset through the server at this base URL (required up)")
    parser.add_argument("--in-process", action="store_true", help="wipe files and seed here")
    args = parser.parse_args()

    if args.in_process:
        if server_is_up(args.url or DEFAULT_URL):
            print("[seed] a server is running on the store; stop it or drop --in-process.")
            code = 1
        else:
            code = asyncio.run(reset_in_process())
    elif args.url:
        code = reset_via_server(args.url.rstrip("/")) if server_is_up(args.url) else 1
        if code and not server_is_up(args.url):
            print(f"[seed] no server at {args.url}")
    elif server_is_up(DEFAULT_URL):
        code = reset_via_server(DEFAULT_URL)
    else:
        code = asyncio.run(reset_in_process())
    print(f"SEED: {'PASS' if code == 0 else 'FAIL'}")
    return code


if __name__ == "__main__":
    sys.exit(main())
