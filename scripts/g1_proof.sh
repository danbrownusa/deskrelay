#!/usr/bin/env bash
# G1 proof: Cognee memory survives a process restart.
#   Process A (g1_load.py) adds two sources, seeds every private dataset with one
#   placeholder line, cognifies them and exits.
#   Process B (g1_ask.py) starts fresh, recalls context from that memory and has the
#   chat model answer from it.
# Output of both, with wall-clock timings, is saved under logs/ (gitignored).
#
# Provider settings and keys come from .env at the repo root (see .env.example);
# the app loads that file itself. Run it as:
#   unset OPENAI_API_KEY ANTHROPIC_API_KEY; scripts/g1_proof.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${DESKRELAY_PYTHON:-$HOME/deskrelay-venv/bin/python}"
LOG_DIR="$REPO_ROOT/logs"
STAMP="$(date +%Y%m%d-%H%M%S)"
LOAD_LOG="$LOG_DIR/g1_load_$STAMP.log"
ASK_LOG="$LOG_DIR/g1_ask_$STAMP.log"

# Cognee logs every pipeline step at INFO. Keep the proof readable; its own log
# under ~/.cognee/logs follows the same level, so set LOG_LEVEL=INFO for detail.
export LOG_LEVEL="${LOG_LEVEL:-WARNING}"

now() { "$PYTHON" -c 'import time; print(f"{time.time():.3f}")'; }
elapsed() { "$PYTHON" -c "print(f'{$2 - $1:.1f}')"; }

mkdir -p "$LOG_DIR"
cd "$REPO_ROOT"

echo "== G1 1/2: load two sources and seed private datasets (process A) -> $LOAD_LOG"
load_started="$(now)"
if ! "$PYTHON" scripts/g1_load.py 2>&1 | tee "$LOAD_LOG"; then
  echo
  echo "G1 PROOF: FAIL at load, nothing was asked (log: $LOAD_LOG)"
  exit 1
fi
load_seconds="$(elapsed "$load_started" "$(now)")"
echo "[g1_proof] load process wall-clock: ${load_seconds}s" | tee -a "$LOAD_LOG"

echo
echo "== G1 2/2: ask from a fresh process (process B) -> $ASK_LOG"
ask_started="$(now)"
if ! "$PYTHON" scripts/g1_ask.py 2>&1 | tee "$ASK_LOG"; then
  echo
  echo "G1 PROOF: FAIL at ask (logs: $LOAD_LOG $ASK_LOG)"
  exit 1
fi
ask_seconds="$(elapsed "$ask_started" "$(now)")"
echo "[g1_proof] ask process wall-clock: ${ask_seconds}s" | tee -a "$ASK_LOG"

echo
echo "G1 TIMINGS: load ${load_seconds}s, ask ${ask_seconds}s (process wall-clock, start to exit)"
echo "G1 PROOF: PASS (logs: $LOAD_LOG $ASK_LOG)"
