#!/usr/bin/env bash
# G1 proof: Cognee memory survives a process restart.
#   Process A (g1_load.py) adds two sources, cognifies them and exits.
#   Process B (g1_ask.py) starts fresh and only recalls.
# Output of both is saved under logs/ (gitignored).
#
# Needs GEMINI_API_KEY (or LLM_API_KEY + EMBEDDING_API_KEY) in the environment or .env.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${DESKRELAY_PYTHON:-$HOME/deskrelay-venv/bin/python}"
LOG_DIR="$REPO_ROOT/logs"
STAMP="$(date +%Y%m%d-%H%M%S)"
LOAD_LOG="$LOG_DIR/g1_load_$STAMP.log"
ASK_LOG="$LOG_DIR/g1_ask_$STAMP.log"

mkdir -p "$LOG_DIR"
cd "$REPO_ROOT"

echo "== G1 1/2: load two sources (process A) -> $LOAD_LOG"
if ! "$PYTHON" scripts/g1_load.py 2>&1 | tee "$LOAD_LOG"; then
  echo
  echo "G1 PROOF: FAIL at load, nothing was asked (log: $LOAD_LOG)"
  exit 1
fi

echo
echo "== G1 2/2: ask from a fresh process (process B) -> $ASK_LOG"
if ! "$PYTHON" scripts/g1_ask.py 2>&1 | tee "$ASK_LOG"; then
  echo
  echo "G1 PROOF: FAIL at ask (logs: $LOAD_LOG $ASK_LOG)"
  exit 1
fi

echo
echo "G1 PROOF: PASS (logs: $LOAD_LOG $ASK_LOG)"
