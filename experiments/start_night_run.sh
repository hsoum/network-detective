#!/usr/bin/env bash
# Start the whole live measurement chain on a fresh lab and leave it running in the background.
# Usage (Docker Desktop must be running):  ~/network-detective/experiments/start_night_run.sh
cd "$(dirname "$0")/.." || exit 1                                   # work from the repository root
if pgrep -f '[r]un_live_chain.sh' > /dev/null; then                 # a chain is already running
  echo "already running; progress: tail -f results/raw/chain.log"; exit 0  # do not start a second one on the same lab
fi
echo "starting a fresh campus_lan lab (about one minute)..."        # tell the user why nothing prints for a while
S=$(.venv/bin/python -c "from faults.reset import fresh_session; print(fresh_session(None))" | tail -1)  # new hardened session id
case "$S" in                                                        # a session id starts with the date
  20*) ;;                                                           # looks like an id: go on
  *) echo "the lab did not start: $S"; exit 1 ;;                    # anything else is an error message
esac
setsid nohup experiments/run_live_chain.sh "$S" >> results/raw/chain.log 2>&1 < /dev/null &  # detached: survives closing the terminal
echo "chain started on session $S"                                  # confirmation
echo "progress:  tail -f ~/network-detective/results/raw/chain.log" # how to watch it
