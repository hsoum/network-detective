#!/usr/bin/env bash
# Offline chain, run after the live chain has written the bank, the tables, the repair matrix and the calibration:
# leakage check + E4 replay -> E6 sensitivity -> analysis (tables, figures, summary.json). No lab needed.
# Usage: experiments/run_offline_chain.sh        (log: results/raw/offline.log)
cd "$(dirname "$0")/.." || exit 1                                   # work from the repository root
PY=.venv/bin/python                                                 # the project's interpreter
step() { echo "$(date '+%F %T') $*"; }                              # one timestamped progress line
step "E4 start";       $PY -m experiments.e4_replay --taus 0.7,0.8,0.9,0.95,schedule 2>/dev/null || { step "E4 FAILED"; exit 1; }  # all arms, four thresholds and the schedule
step "analysis start"; $PY -m analysis --results results --out results/analysis             || { step "analysis FAILED"; exit 1; }  # first results as soon as E4 exists
step "E6 start";       $PY -m experiments.e6_sensitivity                                    || { step "E6 FAILED"; exit 1; }  # six sensitivity analyses (item 4 is the long one)
step "OFFLINE DONE"                                                 # marker
