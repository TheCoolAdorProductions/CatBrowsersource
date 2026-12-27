#!/usr/bin/env bash
# Local incremental build helper for Cat Browser.
#
# Reuses librewolf-162.0.1-1/obj-x86_64-pc-linux-gnu, so subsequent rebuilds
# only recompile what changed. JOBS can be overridden explicitly.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SOURCE="$ROOT/librewolf-162.0.1-1"

if [[ ! -d "$SOURCE" || ! -f "$ROOT/catbrowser/.state/active/manifest.json" ]]; then
  echo "Prepared source or applied overlay is missing." >&2
  echo "Run 'make bootstrap' and 'python3 catbrowser/scripts/apply_overlay.py apply' first." >&2
  exit 1
fi

if [[ -z "${JOBS:-}" ]]; then
  cpus="$(nproc)"
  read -r mem_kb swap_kb < <(
    awk '/^MemTotal:/ {m=$2} /^SwapTotal:/ {s=$2} END {print m+0, s+0}' /proc/meminfo
  )
  # Reserve memory for the OS/browser; allow a little swap to smooth spikes.
  budget_kb=$((mem_kb + swap_kb / 4 - 2097152))
  if ((budget_kb < 0)); then
    budget_kb=0
  fi
  mem_jobs=$((budget_kb / 1835008)) # ~1.75 GiB per compile job
  if ((mem_jobs < 1)); then
    mem_jobs=1
  fi
  JOBS="$cpus"
  if ((JOBS > mem_jobs)); then
    JOBS="$mem_jobs"
  fi
fi

if ! [[ "$JOBS" =~ ^[0-9]+$ ]] || ((JOBS < 1)); then
  echo "JOBS must be a positive integer" >&2
  exit 1
fi

# Rust/Cargo is more memory-hungry per job than clang; cap it separately.
if [[ -z "${CARGO_BUILD_JOBS:-}" ]]; then
  if ((JOBS > 2)); then
    export CARGO_BUILD_JOBS=2
  else
    export CARGO_BUILD_JOBS="$JOBS"
  fi
fi

echo "Building Cat Browser with --jobs $JOBS (CARGO_BUILD_JOBS=$CARGO_BUILD_JOBS)"
cd "$SOURCE"
exec ./mach build --jobs "$JOBS"
