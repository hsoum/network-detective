#!/usr/bin/env bash
# Live NIKA demo for the 2026-10-05 meeting: break DNS, read the fingerprint, repair, verify.
# Usage: ./nika_demo.sh [SESSION_ID]   (no argument = use the session rehearsed on 2026-10-04)

set -u                                                     # fail on unset variables, keep going on command errors
S="${1:-20261004-121724-07c5e5}"                           # NIKA session to drive; pass a new id after a fresh `nika env run`
PC=pc_1_1_1_1                                              # the user PC we ask questions from
DNS_IP=10.200.0.2                                          # address of dns_server in the campus LAN
cd ~/nika && source .venv/bin/activate                     # NIKA's CLI lives in its own virtualenv

pause() { read -r -p $'\n[Enter] next step ' _; echo; }   # wait for the presenter between steps
run()   { echo "\$ $*"; "$@"; }                            # echo the command so the professor sees it, then run it
nx()    { run nika exec --session_id "$S" --timeout 20 "$@"; }  # shorthand: run a command inside one lab container

echo "== 0. The network: 20 containers, routers run FRR/OSPF ==" # show it is a real emulated campus LAN
run nika session ps                                        # lists running sessions (an older stale one may also show)
pause                                                      # let the slide-6 explanation land

echo "== 1. Healthy: a user PC resolves web99.local ==" # baseline before any fault
nx $PC "dig web99.local | grep -E 'status|web99|Query time'" # NOERROR, 10.200.0.7, a few ms
nx $PC "curl -s -o /dev/null -w 'HTTP %{http_code} in %{time_total}s\n' http://web99.local" # web page loads (~0.84 s)
pause                                                      # baseline done

echo "== 2. NIKA injects a fault: dns_service_down ==" # NIKA kills the named process on dns_server
run nika failure inject dns_service_down --session_id "$S" --set host_name=dns_server # writes ground truth too
pause                                                      # the "user" now reports: web is broken

echo "== 3. Symptom: name resolution fails ==" # first test the agent would run (cheapest, most informative)
nx $PC "dig +tries=1 +time=3 web99.local"                  # expect: connection refused
pause                                                      # ask the room: is it the network or DNS?

echo "== 4. Fingerprint: the DNS server itself is reachable ==" # rules out loss and routing
nx $PC "ping -c 3 $DNS_IP"                                 # expect: 0% loss -> network fine, only DNS broken
pause                                                      # diagnosis: DNS service down

echo "== 5. Repair (what NIKA does not have) ==" # restart the service on the DNS server
nx dns_server "systemctl start named && systemctl is-active named" # expect: active
pause                                                      # repair applied, now verify the SERVICE, not the process

echo "== 6. Verify the service end to end ==" # name and web page, from the user's side
nx $PC "dig +short web99.local"                            # expect: 10.200.0.7
nx $PC "curl -s -o /dev/null -w 'HTTP %{http_code} in %{time_total}s\n' http://web99.local" # expect: HTTP 200
pause                                                      # service is back

echo "== 7. NIKA's own record after the repair ==" # the punchline of slide 7
run nika failure ps --session_id "$S"                      # still status=injected, end=None: NIKA stops at diagnosis
echo; echo "Repair, verification and cost are what this project adds." # closing line
