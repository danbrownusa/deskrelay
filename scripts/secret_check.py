#!/usr/bin/env python3
"""Check that no secret from .env has leaked into the repo.

Every secret value in .env is searched for in three places:

1. the working tree: every file under the repo, ignored files included, except
   .git/ and the .env file itself;
2. all git history: ``git log -p --all`` (every ref, merges and binary files too);
3. Entire checkpoint refs: every file in the tree of each ``refs/entire`` commit.

stdout is exactly one word: CLEAN (exit 0) or LEAK (exit 1). On a leak, the names
of the files that matched go to stderr, one per line, and nothing more: never the
value, the line or the position. Exit 2 with a reason on stderr means the check
could not run, so nothing was verified.

A secret is any .env value of 12 characters or more, except the values of the
settings that are names, sizes and paths rather than credentials
(``deskrelay.config.NON_SECRET_VARIABLES``, such as the model ids). Those appear in
docs, logs and session transcripts by design. A variable that list does not name
is treated as a secret.

Runs on the standard library alone:  scripts/secret_check.py
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from deskrelay.config import ENV_FILE, secret_values  # noqa: E402

CHUNK_BYTES = 1 << 20
WORKING_TREE = "working tree"
HISTORY = "git history"
ENTIRE = "entire checkpoint"


class CheckError(RuntimeError):
    """The check could not run. Messages never contain file content."""


def contains_secret(chunks, secrets: list[bytes]) -> bool:
    """True when any secret occurs in the byte stream, chunk boundaries included."""
    keep = max(len(secret) for secret in secrets) - 1
    tail = b""
    for chunk in chunks:
        window = tail + chunk
        if any(secret in window for secret in secrets):
            return True
        tail = window[-keep:] if keep else b""
    return False


def git(*args: str) -> subprocess.Popen:
    try:
        return subprocess.Popen(
            ["git", "-C", str(REPO_ROOT), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        raise CheckError("git could not be run") from None


def git_output(*args: str) -> bytes:
    process = git(*args)
    output = process.stdout.read()
    if process.wait() != 0:
        raise CheckError(f"git {args[0]} failed")
    return output


def scan_working_tree(secrets: list[bytes]) -> set[str]:
    env_file = ENV_FILE.resolve()
    leaks: set[str] = set()
    for directory, subdirectories, filenames in os.walk(REPO_ROOT):
        if Path(directory) == REPO_ROOT and ".git" in subdirectories:
            subdirectories.remove(".git")
        for filename in filenames:
            path = Path(directory) / filename
            try:
                if path.resolve() == env_file or not stat.S_ISREG(path.stat().st_mode):
                    continue
                with open(path, "rb") as handle:
                    if contains_secret(iter(lambda: handle.read(CHUNK_BYTES), b""), secrets):
                        leaks.add(str(path.relative_to(REPO_ROOT)))
            except OSError:
                continue  # vanished or unreadable: not something this process can leak
    return leaks


def scan_history(secrets: list[bytes]) -> set[str]:
    """Every diff and commit message reachable from any ref, including refs/entire."""
    process = git(
        "log", "-p", "-m", "--all", "--text", "--no-color", "--no-ext-diff", "--no-textconv"
    )
    leaks: set[str] = set()
    current = "(commit message)"
    for line in process.stdout:
        if line.startswith(b"commit "):
            current = "(commit message)"
        elif line.startswith(b"diff --git "):
            current = line.rstrip(b"\n").rpartition(b" b/")[2].decode("utf-8", "replace")
        if any(secret in line for secret in secrets):
            leaks.add(current)
    if process.wait() != 0:
        raise CheckError("git log failed")
    return leaks


def scan_entire_refs(secrets: list[bytes]) -> set[str]:
    """Every file in the tree of each Entire checkpoint commit."""
    leaks: set[str] = set()
    clean_blobs: set[bytes] = set()
    for ref in git_output("for-each-ref", "--format=%(refname)", "refs/entire").split():
        refname = ref.decode("utf-8", "replace")
        for entry in git_output("ls-tree", "-r", "-z", refname).split(b"\0"):
            meta, _, path = entry.partition(b"\t")
            fields = meta.split()
            if len(fields) != 3 or fields[1] != b"blob" or fields[2] in clean_blobs:
                continue
            process = git("cat-file", "blob", fields[2].decode("ascii"))
            leaked = contains_secret(iter(lambda: process.stdout.read(CHUNK_BYTES), b""), secrets)
            process.stdout.read()  # drain, so git exits when a match stopped the scan early
            if process.wait() != 0:
                raise CheckError("git cat-file failed")
            if leaked:
                leaks.add(f"{refname}:{path.decode('utf-8', 'replace')}")
            else:
                clean_blobs.add(fields[2])
    return leaks


def main() -> int:
    try:
        secrets = [value.encode("utf-8") for value in secret_values(ENV_FILE)]
        if not secrets:
            raise CheckError(f"no secret values found in {ENV_FILE.name}; nothing was checked")
        git_output("rev-parse", "--git-dir")
        leaks = {
            WORKING_TREE: scan_working_tree(secrets),
            HISTORY: scan_history(secrets),
            ENTIRE: scan_entire_refs(secrets),
        }
    except CheckError as error:
        print(f"secret_check: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # never echo an unexpected error's text
        print(f"secret_check: failed ({type(error).__name__})", file=sys.stderr)
        return 2

    if not any(leaks.values()):
        print("CLEAN")
        return 0
    print("LEAK")
    for place, names in leaks.items():
        for name in sorted(names):
            print(f"{place}: {name}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
