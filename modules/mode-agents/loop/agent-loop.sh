#!/bin/sh
# One tick for an OS timer: agent-loop.sh <workspace> <verb> <agent>. Verb is run (any kind), or tick, monitor, release or review.
# Ticks that find nothing to do print one word; agent.py holds the lock that stops a slow tick from overlapping the next.
set -u
ws=${1:?workspace}; verb=${2:?verb}; name=${3:?agent}
here=$(cd "$(dirname "$0")" && pwd)
exec python3 -B "$here/../../../core/scripts/agent.py" --ws "$ws" "$verb" "$name"
