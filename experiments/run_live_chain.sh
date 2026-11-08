#!/usr/bin/env bash
# Live measurement chain: E1 bank -> likelihood tables -> E2 repair matrix -> calibration -> E5 live validation.
# Usage: setsid nohup experiments/run_live_chain.sh SESSION_ID > results/raw/chain.log 2>&1 &
# Every step resumes from its own output file, so the script can be restarted at any time.
cd "$(dirname "$0")/.." || exit 1                                   # work from the repository root
PY=.venv/bin/python                                                 # the project's interpreter
S="$1"                                                              # NIKA session id of the running lab
current_session() {                                                 # the bank may have moved to a fresh session after a failed reset
  local s2                                                          # last "fresh session" id written in the campaign log, if any
  s2=$(grep -o 'fresh session [0-9a-f-]*' results/bank/campaign.log | tail -1 | awk '{print $3}')  # read it
  [ -n "$s2" ] && [[ "$s2" > "$S" ]] && S="$s2"                     # ids start with a timestamp, so the larger one is the newer one
}
step() { echo "$(date '+%F %T') $*"; }                              # one timestamped progress line
step "E1 start on $S";            $PY -m tools.bank --session "$S" >> results/raw/bank_e1.log 2>&1;     step "E1 exit=$? instances=$(wc -l < results/bank/instances.jsonl)"  # observation bank
step "tables start";              $PY -m tools.likelihood                                               || { step "tables FAILED"; exit 1; }  # P(label | fault) from the tuning split
current_session                                                     # follow the bank if it changed session
step "E2 start on $S";            $PY -m repair.matrix --session "$S" >> results/raw/matrix_e2.log 2>&1; step "E2 exit=$? rows=$(wc -l < results/repair_matrix.csv)"  # repair matrix
step "calibration start";         $PY -m cost.calibrate                                                 || { step "calibration FAILED"; exit 1; }  # settling waits and wrong-repair costs
step "E5 start on $S";            $PY -m experiments.e5_live --session "$S" >> results/raw/e5_live.out 2>&1; step "E5 exit=$?"  # live validation, arms A, B, E
step "CHAIN DONE"                                                   # marker the orchestrator waits for
