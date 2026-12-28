#!/usr/bin/env bash
# Runs shell tests at the same time and prints the output of each, with its
# exit status and time, in the order given. Each test keeps to a throwaway
# folder of its own, so they do not meet.
# usage: side-by-side.sh <test.sh>...
# Exit 1 when any of them fails, 2 when none is given or a file is missing.
set -uo pipefail

[ $# -gt 0 ] || { echo "usage: side-by-side.sh <test.sh>..." >&2; exit 2; }
for t in "$@"; do
  [ -f "$t" ] || { echo "side-by-side: no such test: $t" >&2; exit 2; }
done

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT

pids=() i=0
for t in "$@"; do
  (
    SECONDS=0 rc=0
    bash "$t" >"$T/$i.out" 2>&1 </dev/null || rc=$?
    echo "$SECONDS" >"$T/$i.seconds"
    exit "$rc"
  ) &
  pids+=("$!")
  i=$((i + 1))
done

failed=() i=0
for t in "$@"; do
  rc=0
  wait "${pids[$i]}" || rc=$?
  echo "=== $t: exit $rc, $(cat "$T/$i.seconds" 2>/dev/null || echo '?') s"
  cat "$T/$i.out"
  [ "$rc" -eq 0 ] || failed+=("$t")
  i=$((i + 1))
done

if [ "${#failed[@]}" -gt 0 ]; then
  echo "FAILED: ${failed[*]}" >&2
  exit 1
fi
echo "$i shell tests passed"
