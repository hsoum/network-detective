#!/usr/bin/env bash
# Replay arms C and D on local models (no API key): first a chat model, then a Jev-compatible server.
# Usage: setsid nohup experiments/run_local_chain.sh >> results/raw/local_chain.log 2>&1 < /dev/null &
# Needs: the llama.cpp container nd-llama (chat model on port 8081) and the Kev checkout in ~/nd-local/kev.
cd "$(dirname "$0")/.." || exit 1                                   # work from the repository root
PY=.venv/bin/python                                                 # the project's interpreter
TAUS=0.7,0.8,0.9,0.95,schedule                                      # the same thresholds as the main replay
CHAT=qwen2.5-7b-instruct-q4km                                       # name written in the results for the chat model
KEV=kev-0.8b-v1.0                                                   # name written in the results for the Jev-compatible model
step() { echo "$(date '+%F %T') $*"; }                              # one timestamped progress line
wait_for() { for _ in $(seq 1 90); do curl -s -m 3 "$1" | grep -q "$2" && return 0; sleep 10; done; return 1; }  # poll a URL until it answers (15 minutes at most)
mkdir -p results/local_chat results/local_kev                       # one output folder per model, away from the main results
docker start nd-llama > /dev/null                                   # make sure the chat server is up
wait_for http://127.0.0.1:8081/health ok || { step "chat server not ready"; exit 1; }  # stop if it never answers
step "chat start (C verbal, D log-probability)"                     # arm C states its top three; arm D reads the same model's token probabilities
$PY -m experiments.e4_replay --arms C,D --taus $TAUS --local-model $CHAT --local-base-url http://127.0.0.1:8081/v1 \
    --belief-cache results/local_chat/belief_cache.jsonl --out-dir results/local_chat > results/raw/local_chat.out 2>&1  # replay, answers cached
step "chat exit=$? rows=$(wc -l < results/local_chat/incidents_replay.csv)"  # how it ended
docker stop nd-llama > /dev/null                                    # free the GPU for the second model
(cd ~/nd-local/kev && setsid nohup uv run --extra serve python -m kev.serve --run jaredpalmer/kev-0.8b@v1.0 --port 8009 > ~/nd-local/kev_serve.log 2>&1 < /dev/null &)  # start the Jev-compatible server
wait_for http://127.0.0.1:8009/v1/models kev || { step "kev server not ready"; exit 1; }  # stop if it never answers
step "kev start (D on the Jev-compatible server)"                   # arm D through the project's Jev code
$PY -m experiments.e4_replay --arms D --taus $TAUS --jev-base-url http://127.0.0.1:8009 --jev-model $KEV \
    --belief-cache results/local_kev/belief_cache.jsonl --out-dir results/local_kev > results/raw/local_kev.out 2>&1  # replay, answers cached
step "kev exit=$? rows=$(wc -l < results/local_kev/incidents_replay.csv)"  # how it ended
pkill -f '[k]ev.serve'                                              # stop the server, free the GPU
step "LOCAL DONE"                                                   # marker the orchestrator waits for
