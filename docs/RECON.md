# Reconnaissance on the live testbed (2026-10-14)

NIKA commit 6b4f58a (from the task brief; the logs do not record it), campus_lan -s s, session 20261014-151230-d319d0 (phase1.log:3). Each command runs inside the host named in its label (`nx <host>` is `nika exec <host>`), not from pc_1_1_1_1; the user checks run in pc_1_1_1_1. Outputs are verbatim excerpts.

Reading the labels:

- `[dig]`, `[curl]`, `[ping]` are the three user checks (phase2.sh:12-14). The text after each label is that check's logged output; the `[dig]` output is the `grep` result.
- `nx <host> "<cmd>"` runs `nika exec --session_id "$S" --timeout 40 <host> "<cmd>" 2>&1 | head -${LINES_MAX:-12}` (phase2.sh:8). The phase1.sh version has no `head` and uses `--timeout 25` (phase1.sh:7).
- `inj <args>` logs `$ nika failure inject <args>` and runs `nika failure inject <args> --session_id "$S" 2>&1 | tail -3` (phase2.sh:9). The log keeps the echo and only the last 3 lines of NIKA output; the `--session_id` flag is never logged.
- `px <args>` runs `~/nika/.venv/bin/python "$R/proxy_helper.py" "$S" <args> 2>&1 | tail -2` (phase2.sh:10). Nothing is echoed; its output lines appear in call order.
- `watch3` logs `-- t=<n>s <HH:MM:SS>` and runs the checks at t=0, 30 and 60 s (phase2.sh:16). The clock is the host's and no zone is stated.
- `[NIKA warning panel omitted]` replaces dropped pydantic warning lines or Rich-panel border lines. `(empty line in log)` marks a blank output. `file:N` gives 1-based line numbers in that file.
- **Caveat on command labels.** phase2.sh was last modified at 15:37. The first link_packet_corruption run (15:32:57 to 15:35:28) injected on router_core_1 eth2, which the current script does not do, so that run's fingerprint and repair commands are not recorded anywhere. All other p2_ injection lines match the current script. Their fingerprint and repair labels come from the current script, because the logs echo no commands except injections. The p2b runs (15:38 to 15:53) postdate the edit.
- **Health lines:** none exist. The folder has no run summary; env_run.log holds only the session line and one `nika env run` timing line (env_run.log:1-2).

## 1. Tools present in the images

Command (phase1.sh:14 and 16, looped over 8 hosts at phase1.sh:15); output at phase1.log:28-43. Present names print as `name`, missing ones as `[-name]`. The table is transposed: binaries are rows.

```sh
BINS="dig nslookup curl wget ping traceroute tracepath mtr ip tc ss nstat netstat vtysh nft iptables tcpdump arping iperf3 pgrep pkill systemctl dhclient ethtool conntrack python3 timeout date"
echo "== $h"; nx "$h" "for b in $BINS; do command -v \$b >/dev/null 2>&1 && printf '%s ' \$b || printf '[-%s] ' \$b; done; echo"
```

| Binary | pc_1_1_1_1 | router_dist_1_1 | router_core_1 | server_access_router | dns_server | web_server_0 | load_balancer | switch_access_1_1_1 |
|---|---|---|---|---|---|---|---|---|
| dig | present | present | present | present | present | present | present | present |
| nslookup | present | present | present | present | present | present | present | present |
| curl | present | present | present | present | present | present | present | present |
| wget | present | present | present | present | present | present | present | present |
| ping | present | present | present | present | present | present | present | present |
| traceroute | present | present | present | present | present | present | present | present |
| tracepath | present | present | present | present | present | present | present | present |
| mtr | present | present | present | present | present | present | present | present |
| ip | present | present | present | present | present | present | present | present |
| tc | present | present | present | present | present | present | present | present |
| ss | present | present | present | present | present | present | present | present |
| nstat | present | present | present | present | present | present | present | present |
| netstat | present | present | present | present | present | present | present | present |
| vtysh | missing | present | present | present | missing | missing | missing | missing |
| nft | present | present | present | present | present | present | present | present |
| iptables | present | present | present | present | present | present | present | present |
| tcpdump | present | present | present | present | present | present | present | present |
| arping | present | present | present | present | present | present | present | present |
| iperf3 | present | present | present | present | present | present | present | present |
| pgrep | present | present | present | present | present | present | present | present |
| pkill | present | present | present | present | present | present | present | present |
| systemctl | present | present | present | present | present | present | present | present |
| dhclient | present | present | present | present | present | present | present | present |
| ethtool | present | present | present | present | present | present | present | present |
| conntrack | present | present | present | present | present | present | missing | present |
| python3 | present | present | present | present | present | present | present | present |
| timeout | present | present | present | present | present | present | present | present |
| date | present | present | present | present | present | present | present | present |

Missing: vtysh on pc_1_1_1_1, dns_server, web_server_0, load_balancer and switch_access_1_1_1; conntrack on load_balancer. No other listed name is missing on any host.

## 2. Healthy baseline

### 2.1 containers

Command: `nika session containers --session_id "$S"` (phase1.sh:11). Output (phase1.log:3-25):

```text
session_id=20261014-151230-d319d0  lab=campus_lan__1014151230-d319d0
CONTAINER ID  NAME                  IMAGE              STATUS   NAMES                                                                        
------------  --------------------  -----------------  -------  -----------------------------------------------------------------------------
ddff20258b60  backend_web_0         nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_backend_web_0_m87N0rw3bErCdYV9UBqA       
4eb7e7fbd277  backend_web_1         nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_backend_web_1_m87N0rw3bErCdYV9UBqA       
66437efa2cd4  backend_web_2         nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_backend_web_2_m87N0rw3bErCdYV9UBqA       
b7b107efd508  dhcp_server           nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_dhcp_server_m87N0rw3bErCdYV9UBqA         
23bb33a914f4  dns_server            nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_dns_server_m87N0rw3bErCdYV9UBqA          
d99fff904323  load_balancer         nika/nginx:latest  running  kathara_grid-icldkejlivvzx6l7kmyrtg_load_balancer_m87N0rw3bErCdYV9UBqA       
74951040b4e4  pc_1_1_1_1            nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_pc_1_1_1_1_m87N0rw3bErCdYV9UBqA          
ef5376992962  pc_2_1_1_1            nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_pc_2_1_1_1_m87N0rw3bErCdYV9UBqA          
5b2dde487e42  router_core_1         nika/frr:latest    running  kathara_grid-icldkejlivvzx6l7kmyrtg_router_core_1_m87N0rw3bErCdYV9UBqA       
5e175f2bc9dc  router_core_2         nika/frr:latest    running  kathara_grid-icldkejlivvzx6l7kmyrtg_router_core_2_m87N0rw3bErCdYV9UBqA       
58d6f8894ffd  router_core_3         nika/frr:latest    running  kathara_grid-icldkejlivvzx6l7kmyrtg_router_core_3_m87N0rw3bErCdYV9UBqA       
52c33524ef7d  router_dist_1_1       nika/frr:latest    running  kathara_grid-icldkejlivvzx6l7kmyrtg_router_dist_1_1_m87N0rw3bErCdYV9UBqA     
088e2afe9113  router_dist_2_1       nika/frr:latest    running  kathara_grid-icldkejlivvzx6l7kmyrtg_router_dist_2_1_m87N0rw3bErCdYV9UBqA     
d912cef90d47  server_access_router  nika/frr:latest    running  kathara_grid-icldkejlivvzx6l7kmyrtg_server_access_router_m87N0rw3bErCdYV9UBqA
c24b9cac8e8d  switch_access_1_1_1   nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_switch_access_1_1_1_m87N0rw3bErCdYV9UBqA 
1e8490754194  switch_access_2_1_1   nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_switch_access_2_1_1_m87N0rw3bErCdYV9UBqA 
df9733757728  web_server_0          nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_web_server_0_m87N0rw3bErCdYV9UBqA        
c9a7c4d3d401  web_server_1          nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_web_server_1_m87N0rw3bErCdYV9UBqA        
0e6e74d4c4c8  web_server_2          nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_web_server_2_m87N0rw3bErCdYV9UBqA        
505a5cf66834  web_server_3          nika/base:latest   running  kathara_grid-icldkejlivvzx6l7kmyrtg_web_server_3_m87N0rw3bErCdYV9UBqA        
```

### 2.2 pc_1_1_1_1 (phase1.sh:20-24)

Command: `nx pc_1_1_1_1 "cat /etc/resolv.conf; echo ---; ip -4 addr show dev eth0 | grep inet; ip route; echo ---; pgrep -a dhclient; echo ---; cat /etc/hosts"`. Output (phase1.log:46-56):

```text
nameserver 10.200.0.2
---
    inet 10.1.1.10/24 brd 10.1.1.255 scope global dynamic eth0
default via 10.1.1.1 dev eth0 
10.1.1.0/24 dev eth0 proto kernel scope link src 10.1.1.10 
---
26 dhclient -d eth0
---
127.0.0.1 localhost
::1 localhost
127.0.1.1 pc_1_1_1_1
```

Command: `nx pc_1_1_1_1 "dig +tries=1 +time=3 web99.local | grep -E 'status|^web99|Query time|SERVER'"`. Output (phase1.log:57-60):

```text
;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 19340
web99.local.		3600	IN	A	10.200.0.7
;; Query time: 8 msec
;; SERVER: 10.200.0.2#53(10.200.0.2) (UDP)
```

Command: `nx pc_1_1_1_1 "curl -s -o /dev/null -w 'code=%{http_code} dns=%{time_namelookup} conn=%{time_connect} total=%{time_total} size=%{size_download}\n' --max-time 10 http://web99.local/"`. Output (phase1.log:61):

```text
code=200 dns=0.007895 conn=0.013776 total=0.877184 size=262794
```

Command: `nx pc_1_1_1_1 "ping -c 5 -i 0.2 -W 1 10.200.0.7 | tail -2"`. Output (phase1.log:62-63):

```text
5 packets transmitted, 5 received, 0% packet loss, time 804ms
rtt min/avg/max/mdev = 3.864/4.430/4.978/0.384 ms
```

Command: `nx pc_1_1_1_1 "traceroute -n -w 1 -q 1 10.200.0.7 2>&1 || tracepath -n 10.200.0.7 2>&1 | tail -5"`. Output (phase1.log:64-69):

```text
traceroute to 10.200.0.7 (10.200.0.7), 30 hops max, 60 byte packets
 1  10.1.1.1  3.123 ms
 2  172.16.0.6  5.004 ms
 3  172.16.0.3  6.814 ms
 4  172.16.0.11  10.704 ms
 5  10.200.0.7  12.428 ms
```

### 2.3 web content sizes (phase1.sh:27-28)

Command: `nx load_balancer "ls -la /usr/share/nginx/html /var/www 2>/dev/null | head -20; cat /etc/nginx/conf.d/*.conf 2>/dev/null | head -30"`. Output (phase1.log:72-82; the conf.d part printed no lines):

```text
/usr/share/nginx/html:
total 12
drwxr-xr-x 2 root root 4096 Sep 28 10:42 .
drwxr-xr-x 3 root root 4096 Sep 28 10:42 ..
-rw-r--r-- 1 root root  615 Oct 19  2022 index.html

/var/www:
total 24
drwxr-xr-x 1 root root 4096 Mar 22  2026 .
drwxr-xr-x 1 root root 4096 Mar 22  2026 ..
drwxrwxrwx 1 root root 4096 Sep 28 10:42 html
```

Command: `nx web_server_0 "systemctl cat web_server 2>/dev/null | head -20; ls -la / | head -5"`. Output (phase1.log:83-107; the `systemctl cat` part is exactly 20 lines, which is the `head -20` limit):

```text
[Unit]
Description=Web Server
After=network.target
StartLimitIntervalSec=0
StartLimitBurst=0

[Service]
Type=simple
WorkingDirectory=/
ExecStart=/usr/bin/python3 /web_server.py

Restart=always
RestartSec=1


StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
total 84
drwxr-xr-x   1 root root 4096 Oct 14 13:12 .
drwxr-xr-x   1 root root 4096 Oct 14 13:12 ..
-rwxr-xr-x   1 root root    0 Oct 14 13:12 .dockerenv
lrwxrwxrwx   1 root root    7 Mar 16  2026 bin -> usr/bin
```

### 2.4 routers (phase1.sh:31-33)

Command: `nx router_dist_1_1 "vtysh -c 'show ip ospf neighbor'; tc -s qdisc show; ip -s link show eth0 | head -8"`. Output (phase1.log:110-134):

```text
Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.0        1 Full/Backup     5m11s             34.037s 172.16.0.6      eth0:172.16.0.7                      0     0     0

qdisc noqueue 0: dev lo root refcnt 2 
 Sent 0 bytes 0 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
qdisc fq_codel 0: dev eth0 root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 
 Sent 30777 bytes 276 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
  maxpacket 0 drop_overlimit 0 new_flow_count 0 ecn_mark 0
  new_flows_len 0 old_flows_len 0
qdisc fq_codel 0: dev eth1 root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 
 Sent 290278 bytes 307 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
  maxpacket 0 drop_overlimit 0 new_flow_count 0 ecn_mark 0
  new_flows_len 0 old_flows_len 0
qdisc noqueue 0: dev br0 root refcnt 2 
 Sent 0 bytes 0 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
39: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether a2:71:fb:ff:1a:a6 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
        294812     321      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         30777     276      0       0       0       0
```

Command: `nx router_core_1 "vtysh -c 'show ip ospf neighbor'; vtysh -c 'show ip route' | head -30"`. Output (phase1.log:135-163):

```text
Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.1        1 Full/DR         5m12s             32.727s 172.16.0.1      eth0:172.16.0.0                      0     0     0
172.16.0.3        1 Full/DR         5m12s             32.726s 172.16.0.3      eth1:172.16.0.2                      0     0     0
172.16.0.7        1 Full/DR         5m12s             32.747s 172.16.0.7      eth2:172.16.0.6                      0     0     0

Codes: K - kernel route, C - connected, L - local, S - static,
       R - RIP, O - OSPF, I - IS-IS, B - BGP, E - EIGRP, N - NHRP,
       T - Table, v - VNC, V - VNC-Direct, A - Babel, F - PBR,
       f - OpenFabric, t - Table-Direct,
       > - selected route, * - FIB route, q - queued, r - rejected, b - backup
       t - trapped, o - offload failure

IPv4 unicast VRF default:
O>* 10.1.1.0/24 [110/20] via 172.16.0.7, eth2, weight 1, 00:05:08
O>* 10.2.1.0/24 [110/30] via 172.16.0.1, eth0, weight 1, 00:05:08
O>* 10.200.0.0/24 [110/30] via 172.16.0.3, eth1, weight 1, 00:05:08
O   172.16.0.0/31 [110/10] is directly connected, eth0, weight 1, 00:05:58
C>* 172.16.0.0/31 is directly connected, eth0, weight 1, 00:05:58
L>* 172.16.0.0/32 is directly connected, eth0, weight 1, 00:05:58
O   172.16.0.2/31 [110/10] is directly connected, eth1, weight 1, 00:05:58
C>* 172.16.0.2/31 is directly connected, eth1, weight 1, 00:05:58
L>* 172.16.0.2/32 is directly connected, eth1, weight 1, 00:05:58
O>* 172.16.0.4/31 [110/20] via 172.16.0.1, eth0, weight 1, 00:05:08
  *                        via 172.16.0.3, eth1, weight 1, 00:05:08
O   172.16.0.6/31 [110/10] is directly connected, eth2, weight 1, 00:05:13
C>* 172.16.0.6/31 is directly connected, eth2, weight 1, 00:05:58
L>* 172.16.0.6/32 is directly connected, eth2, weight 1, 00:05:58
O>* 172.16.0.8/31 [110/20] via 172.16.0.1, eth0, weight 1, 00:05:08
O>* 172.16.0.10/31 [110/20] via 172.16.0.3, eth1, weight 1, 00:05:08
```

Command: `nx dns_server "pgrep -a named; tc qdisc show dev eth0; ss -lunp 2>/dev/null | grep ':53' | head -3"`. Output (phase1.log:164-168):

```text
29 /usr/sbin/named -f -u bind
qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 
UNCONN 0      0         10.200.0.2:53         0.0.0.0:*          
UNCONN 0      0         10.200.0.2:53         0.0.0.0:*          
UNCONN 0      0         10.200.0.2:53         0.0.0.0:*
```

## 3. Command transport overhead (phase1.sh:36-40)

Commands (phase1.sh:36 to 40, with the pc_1 container name taken from `nika session containers`):

```sh
for i in 1 2 3 4 5; do /usr/bin/time -f "nika_exec %e s" nika exec --session_id "$S" --timeout 10 pc_1_1_1_1 true >/dev/null; done 2>&1
for i in 1 2 3 4 5; do /usr/bin/time -f "docker_exec %e s" docker exec "$C" true; done 2>&1
for i in 1 2 3; do /usr/bin/time -f "docker_exec_dig %e s" docker exec "$C" sh -c "dig +tries=1 +time=3 web99.local >/dev/null"; done 2>&1
```

Verbatim output (phase1.log:171-184):

```text
pc_1 container: kathara_grid-icldkejlivvzx6l7kmyrtg_pc_1_1_1_1_m87N0rw3bErCdYV9UBqA
nika_exec 1.24 s
nika_exec 1.24 s
nika_exec 1.30 s
nika_exec 1.16 s
nika_exec 1.20 s
docker_exec 0.17 s
docker_exec 0.14 s
docker_exec 0.15 s
docker_exec 0.14 s
docker_exec 0.13 s
docker_exec_dig 0.16 s
docker_exec_dig 0.17 s
docker_exec_dig 0.18 s
```

| Timing | n | min | median | max |
|---|---|---|---|---|
| nika_exec | 5 | 1.16 s | 1.24 s | 1.30 s |
| docker_exec | 5 | 0.13 s | 0.14 s | 0.17 s |
| docker_exec_dig | 3 | 0.16 s | 0.17 s | 0.18 s |

## 4. DHCP rewrites resolv.conf (phase1.sh:43-45)

The section header (phase1.sh:42) names the default route, but none of these commands prints the route.

Edit: `nx pc_1_1_1_1 "cp /etc/resolv.conf /tmp/resolv.orig; echo 'nameserver 192.0.2.1' > /etc/resolv.conf; date +%T; cat /etc/resolv.conf"`. Output (phase1.log:187-188):

```text
13:18:48
nameserver 192.0.2.1
```

Poll loop (phase1.sh:44): `for t in 20 40 70; do sleep 20; [ $t = 70 ] && sleep 10; echo "t=${t}s:"; nx pc_1_1_1_1 "cat /etc/resolv.conf | tr '\n' ' '; echo"; done`. Output (phase1.log:189-194):

```text
t=20s:
nameserver 10.200.0.2
t=40s:
nameserver 10.200.0.2
t=70s:
nameserver 10.200.0.2
```

Restore: `nx pc_1_1_1_1 "cp /tmp/resolv.orig /etc/resolv.conf; cat /etc/resolv.conf"`. Output (phase1.log:195), then the script's final line (phase1.log:196):

```text
nameserver 10.200.0.2
phase1 done 15:20:04
```

## 5. Faults

### 5.1 dns_service_down (p2_dns_service_down.log)

(a) Injection. Echoed line (log:3); the log has no other inject output:

```text
$ nika failure inject dns_service_down --set host_name=dns_server
```

(b) User checks (log:4-15):

```text
-- t=0s 15:26:30
[dig] ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=0.008149
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1921ms rtt min/avg/max/mdev = 3.072/4.700/5.625/0.603 ms
-- t=30s 15:26:58
[dig] ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=0.011314
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1917ms rtt min/avg/max/mdev = 1.937/4.181/6.017/0.935 ms
-- t=60s 15:27:26
[dig] ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=0.056309
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1915ms rtt min/avg/max/mdev = 3.840/4.637/6.083/0.567 ms
```

(c) Fingerprint. `nx dns_server "pgrep -a named || echo NONE"` (log:18):

```text
NONE
```

`nx pc_1_1_1_1 "ping -c 3 -W 1 10.200.0.2 | tail -2"` (log:19-20):

```text
3 packets transmitted, 3 received, 0% packet loss, time 2010ms
rtt min/avg/max/mdev = 4.679/5.199/6.078/0.625 ms
```

(d) Repair: `nx dns_server "systemctl start named; sleep 1; systemctl is-active named"` (log:23):

```text
active
```

Post-repair checks (log:24-27):

```text
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 4661 ;; Query time: 3 msec
[curl] curl code=200 dns=0.003626 conn=0.005527 total=0.851374
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1929ms rtt min/avg/max/mdev = 3.463/4.477/5.843/0.652 ms
== done dns_service_down 15:27:50
```

(e) Health line: not in the logs.

### 5.2 host_incorrect_dns (p2_host_incorrect_dns.log)

(a) Injection. Echoed line (log:3); no other inject output:

```text
$ nika failure inject host_incorrect_dns --set host_name=pc_1_1_1_1
```

(b) User checks (log:4-15):

```text
-- t=0s 15:23:01
[dig] ;; communications error to 192.0.2.1#53: timed out ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=4.845996
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1927ms rtt min/avg/max/mdev = 3.655/4.630/6.849/0.757 ms
-- t=30s 15:23:36
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 44391 ;; Query time: 3 msec
[curl] curl code=200 dns=0.006183 conn=0.009009 total=0.837060
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1926ms rtt min/avg/max/mdev = 2.014/4.248/6.147/1.024 ms
-- t=60s 15:24:05
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 23653 ;; Query time: 3 msec
[curl] curl code=200 dns=0.006280 conn=0.009577 total=0.878371
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1927ms rtt min/avg/max/mdev = 3.693/4.781/6.647/0.759 ms
```

(c) Fingerprint: `nx pc_1_1_1_1 "cat /etc/resolv.conf; dig +tries=1 +time=2 @10.200.0.2 web99.local | grep -E 'status:|Query time'"` (log:18-20):

```text
nameserver 10.200.0.2
;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 60440
;; Query time: 0 msec
```

(d) Repair: `nx pc_1_1_1_1 "printf 'nameserver 10.200.0.2\n' > /etc/resolv.conf; cat /etc/resolv.conf"` (log:23):

```text
nameserver 10.200.0.2
```

Post-repair checks (log:24-27):

```text
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 64710 ;; Query time: 3 msec
[curl] curl code=200 dns=0.006415 conn=0.009552 total=0.926587
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1921ms rtt min/avg/max/mdev = 3.867/4.728/5.782/0.539 ms
== done host_incorrect_dns 15:24:22
```

(e) Health line: not in the logs.

### 5.3 dns_lookup_latency (p2_dns_lookup_latency.log)

(a) Injection. Echoed line (log:3); the pydantic warning that follows (log:4-5) is dropped:

```text
$ nika failure inject dns_lookup_latency --set host_name=dns_server
[NIKA warning panel omitted]
```

(b) User checks (log:6-17):

```text
-- t=0s 15:28:00
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 7333 ;; Query time: 1002 msec
[curl] curl code=200 dns=1.006709 conn=1.011064 total=1.877782
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1923ms rtt min/avg/max/mdev = 3.897/4.537/6.141/0.559 ms
-- t=30s 15:28:31
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 48044 ;; Query time: 1005 msec
[curl] curl code=200 dns=1.007110 conn=1.011615 total=1.872847
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1923ms rtt min/avg/max/mdev = 2.191/4.660/5.727/0.819 ms
-- t=60s 15:29:01
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 34293 ;; Query time: 1005 msec
[curl] curl code=200 dns=1.007070 conn=1.011806 total=1.885296
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1921ms rtt min/avg/max/mdev = 3.585/4.622/5.961/0.794 ms
```

(c) Fingerprint. `nx dns_server "tc qdisc show dev eth0"` (log:20):

```text
qdisc netem 8001: root refcnt 2 limit 1000 delay 1s seed 14350721943812737366
```

`nx pc_1_1_1_1 "ping -c 3 -W 3 10.200.0.2 | tail -2; cat /etc/resolv.conf"` (log:21-23):

```text
3 packets transmitted, 3 received, 0% packet loss, time 2017ms
rtt min/avg/max/mdev = 1004.097/1005.016/1006.477/1.044 ms, pipe 2
nameserver 10.200.0.2
```

(d) Repair: `nx dns_server "tc qdisc del dev eth0 root; tc qdisc show dev eth0"` (log:26):

```text
qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64
```

`nx pc_1_1_1_1 "if [ -f /etc/resolv.conf.nika_bak ]; then cp -a /etc/resolv.conf.nika_bak /etc/resolv.conf; rm -f /etc/resolv.conf.nika_bak; fi; cat /etc/resolv.conf"` (log:27):

```text
nameserver 10.200.0.2
```

Post-repair checks (log:28-31):

```text
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 15630 ;; Query time: 3 msec
[curl] curl code=200 dns=0.003225 conn=0.004852 total=0.862699
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1907ms rtt min/avg/max/mdev = 2.244/4.680/5.933/0.754 ms
== done dns_lookup_latency 15:29:27
```

(e) Health line: not in the logs.

### 5.4 netem_random_loss (p2b_netem_random_loss.log)

(a) Injection: `px loss router_core_3 eth0 8` (phase2.sh:51). The log has no echo; the output is (log:3):

```text
inserted a8e76f2401fb
```

(b) User checks (log:4-15):

```text
-- t=0s 15:43:29
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 27850 ;; Query time: 4 msec
[curl] curl code=200 dns=0.008004 conn=0.011382 total=0.894555
[ping] 20 packets transmitted, 19 received, 5% packet loss, time 1920ms rtt min/avg/max/mdev = 4.264/5.265/6.417/0.618 ms
-- t=30s 15:43:59
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 37967 ;; Query time: 4 msec
[curl] curl code=200 dns=0.007676 conn=0.011978 total=0.876522
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1918ms rtt min/avg/max/mdev = 3.234/5.190/6.932/0.778 ms
-- t=60s 15:44:29
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 30644 ;; Query time: 4 msec
[curl] curl code=200 dns=0.007410 conn=0.011508 total=0.872516
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1916ms rtt min/avg/max/mdev = 2.981/5.040/7.273/0.754 ms
```

(c) Fingerprint. `nx router_core_3 "tc -s qdisc show dev eth0 | head -3; ip -s link show eth0 | sed -n 3,6p"` (log:18-24) and `nx router_core_1 "nstat -az | grep -iE 'csum|InErrors' | head -4"` (log:25-28):

```text
qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 
 Sent 916662 bytes 759 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
    RX:  bytes packets errors dropped  missed   mcast           
         45799     561      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        916662     759      0       0       0       0
IcmpInErrors                    0                  0.0
IcmpInCsumErrors                0                  0.0
TcpInCsumErrors                 0                  0.0
UdpInErrors                     0                  0.0
```

`LINES_MAX=14 nx pc_1_1_1_1 "mtr -n -r -c 20 -i 0.2 10.200.0.7"` (log:29-35):

```text
Start: 2026-10-14T13:44:42+0000
HOST: pc_1_1_1_1                  Loss%   Snt   Last   Avg  Best  Wrst StDev
  1.|-- 10.1.1.1                   0.0%    20    1.8   2.0   0.8   2.4   0.4
  2.|-- 172.16.0.6                 0.0%    20    2.5   2.9   1.5   4.5   0.7
  3.|-- 172.16.0.3                 0.0%    20    4.6   4.0   1.9   6.0   0.9
  4.|-- 172.16.0.11                5.0%    20    4.8   4.5   1.7   6.5   1.0
  5.|-- 10.200.0.7                 5.0%    20    4.4   4.9   3.4   6.7   0.9
```

(d) Repair: `px remove router_core_3 eth0; sleep 3; px discover router_core_3 eth0; user` (phase2.sh:54). Output in call order (log:38-39):

```text
removed
none
```

Post-repair checks (log:40-43):

```text
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 43770 ;; Query time: 0 msec
[curl] curl code=200 dns=0.006564 conn=0.010046 total=0.873299
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1928ms rtt min/avg/max/mdev = 3.620/4.562/6.854/0.727 ms
== done netem_random_loss 15:46:20
```

(e) Health line: not in the logs.

### 5.5 link_packet_corruption — FAILED ATTEMPT — on a distribution router's uplink (p2_link_packet_corruption.log)

> **Command attribution (added by the orchestrator).** `phase2.sh` was edited at 15:37 to move the
> link faults to `router_core_3 eth0`, so the script on disk no longer shows this attempt's commands.
> Before that edit the fingerprint step ran, in order: on `router_core_1`,
> `tc -s qdisc show dev eth2 | head -3; ip -s link show eth2 | sed -n 3,6p`; on `router_dist_1_1`,
> `ip -s link show eth0 | sed -n 3,6p; nstat -az | grep -iE 'csum|InErrors|InHdrErrors' | head -6`;
> on `pc_1_1_1_1`, `nstat -az | grep -iE 'csum|Retrans|InErrors' | head -6` and
> `mtr -n -r -c 20 -i 0.2 10.200.0.7`; the repair was `proxy_helper.py remove router_core_1 eth2`.
> **Diagnosis, checked live at 15:38:** after the proxy was removed, OSPF had re-formed but `pc_1`
> held no IPv4 address; restarting `dhcrelay` on `router_dist_1_1` gave it back its lease within 5 s
> and the page loaded (HTTP 200, 0.93 s). The proxy splice had re-created the router's `eth0`, which
> the running relay was bound to. This is deviation 3 in `docs/DEVIATIONS.md`.

(a) Injection. Echoed line (log:3). `inj` keeps only the last 3 NIKA lines, so the start of the panel is not in the log; log:4-5 are kept and log:6 is the border line, dropped:

```text
$ nika failure inject link_packet_corruption --set host_name=router_core_1 --set intf_name=eth2 --set corruption_percentage=8
│ 'pc_1_1_1_1', 'dst_ip': '10.200.0.3', 'loss_percent': 100.0, 'received': 0,  │
│ 'not_total_outage': False}}}.                                                │
[NIKA warning panel omitted]
```

(b) User checks (log:7-17):

```text
-- t=0s 15:32:57
[dig] ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=0.000123
[ping] (empty line in log)
-- t=30s 15:33:24
[dig] ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=0.000157
[ping] (empty line in log)
-- t=60s 15:33:51
[dig] ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=0.000169
[ping] (empty line in log)
```

(c) Fingerprint. Command labels are not recorded for this run (see the caveat above). Output in log order (log:21-44):

```text
qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 
 Sent 14664 bytes 76 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
    RX:  bytes packets errors dropped  missed   mcast           
         18734      90      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         14664      76      0       0       0       0
RX:  bytes packets errors dropped  missed   mcast           
         15346      78      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         18468      86      0       0       0       0 
IpInHdrErrors                   2                  0.0
IcmpInErrors                    0                  0.0
IcmpInCsumErrors                0                  0.0
TcpInCsumErrors                 0                  0.0
UdpInErrors                     3                  0.0
UdpInCsumErrors                 3                  0.0
IcmpInErrors                    23                 0.0
IcmpInCsumErrors                0                  0.0
TcpRetransSegs                  0                  0.0
TcpInCsumErrors                 0                  0.0
UdpInErrors                     0                  0.0
UdpInCsumErrors                 0                  0.0
mtr: udp socket connect failed: Network is unreachable
```

(d) Repair, in call order (log:47-48). The `px` arguments are not recorded for this run:

```text
removed
none
```

Post-repair checks (log:49-51):

```text
[dig] ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=0.000226
[ping] (empty line in log)
== done link_packet_corruption 15:35:28
```

(e) Health line: not in the logs.

### 5.6 link_packet_corruption, second attempt (router_core_3 eth0) (p2b_link_packet_corruption.log)

(a) Injection. Echoed line (log:3). The two pydantic warning lines (log:4-5) are dropped:

```text
$ nika failure inject link_packet_corruption --set host_name=router_core_3 --set intf_name=eth0 --set corruption_percentage=8
[NIKA warning panel omitted]
```

(b) User checks (log:6-17):

```text
-- t=0s 15:38:55
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 6369 ;; Query time: 4 msec
[curl] curl code=200 dns=0.007555 conn=0.011189 total=0.880502
[ping] 20 packets transmitted, 19 received, 5% packet loss, time 1917ms rtt min/avg/max/mdev = 4.261/5.133/6.020/0.540 ms
-- t=30s 15:39:25
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 18113 ;; Query time: 4 msec
[curl] curl code=200 dns=5.016916 conn=6.035604 total=6.942997
[ping] 20 packets transmitted, 19 received, 5% packet loss, time 1922ms rtt min/avg/max/mdev = 3.975/5.045/6.551/0.708 ms
-- t=60s 15:40:01
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 23997 ;; Query time: 3 msec
[curl] curl code=200 dns=0.008270 conn=0.012075 total=0.939415
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1920ms rtt min/avg/max/mdev = 3.068/5.100/8.310/1.005 ms
```

(c) Fingerprint. Commands (phase2.sh:46-48): `LINES_MAX=20 nx router_core_3 "tc -s qdisc show dev eth0 | head -3; ip -s link show eth0 | sed -n 3,6p"`; `nx router_core_1 "ip -s link show eth1 | sed -n 3,6p; nstat -az | grep -iE 'csum|InErrors|InHdrErrors' | head -6"`; `nx pc_1_1_1_1 "nstat -az | grep -iE 'csum|Retrans|InErrors' | head -6"`; `LINES_MAX=14 nx pc_1_1_1_1 "mtr -n -r -c 20 -i 0.2 10.200.0.7"`. The output runs in that order (log:20-49): router_core_3 at log:20-26, router_core_1 at log:27-36, pc_1_1_1_1 nstat at log:37-42, pc_1_1_1_1 mtr at log:43-49.

```text
qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 
 Sent 923499 bytes 792 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
    RX:  bytes packets errors dropped  missed   mcast           
         51773     625      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        923499     792      0       0       0       0
RX:  bytes packets errors dropped  missed   mcast           
        923849     794      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         51319     621      0       0       0       0 
IpInHdrErrors                   5                  0.0
IcmpInErrors                    0                  0.0
IcmpInCsumErrors                0                  0.0
TcpInCsumErrors                 0                  0.0
UdpInErrors                     0                  0.0
UdpInCsumErrors                 0                  0.0
SctpT3Retransmits               0                  0.0
SctpPmtudRetransmits            0                  0.0
SctpFastRetransmits             0                  0.0
IcmpInErrors                    26                 0.0
IcmpInCsumErrors                3                  0.0
TcpRetransSegs                  1                  0.0
Start: 2026-10-14T13:40:15+0000
HOST: pc_1_1_1_1                  Loss%   Snt   Last   Avg  Best  Wrst StDev
  1.|-- 10.1.1.1                   0.0%    20    2.0   2.1   1.7   2.6   0.3
  2.|-- 172.16.0.6                 0.0%    20    2.8   2.8   2.3   3.9   0.4
  3.|-- 172.16.0.3                 0.0%    20    4.0   4.0   3.4   5.2   0.4
  4.|-- 172.16.0.11                0.0%    20    4.4   4.6   3.8   6.8   0.7
  5.|-- 10.200.0.7                10.0%    20    4.7   5.1   4.3   6.2   0.6
```

(d) Repair: `px remove router_core_3 eth0; sleep 3; px discover router_core_3 eth0; user` (phase2.sh:49). Output in call order (log:52-53):

```text
removed
none
```

Post-repair checks (log:54-57):

```text
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 35537 ;; Query time: 7 msec
[curl] curl code=200 dns=0.006576 conn=0.009791 total=0.848335
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1928ms rtt min/avg/max/mdev = 1.976/4.786/6.481/1.063 ms
== done link_packet_corruption 15:41:53
```

(e) Health line: not in the logs.

### 5.7 ospf_neighbor_missing (p2_ospf_neighbor_missing.log)

(a) Injection. Echoed line (log:3); no other inject output:

```text
$ nika failure inject ospf_neighbor_missing --set host_name=router_dist_1_1
```

(b) User checks (log:4-15):

```text
-- t=0s 15:29:34
[dig] ;; communications error to 10.200.0.2#53: timed out ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=4.883743
[ping] 20 packets transmitted, 0 received, +2 errors, 100% packet loss, time 1981ms
-- t=30s 15:30:11
[dig] ;; communications error to 10.200.0.2#53: timed out ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=4.942009
[ping] 20 packets transmitted, 0 received, +2 errors, 100% packet loss, time 1949ms
-- t=60s 15:30:47
[dig] ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=0.000199
[ping] (empty line in log)
```

(c) Fingerprint. `nx router_dist_1_1 "vtysh -c 'show ip ospf neighbor'; vtysh -c 'show ip route ospf' | tail -4"` produced no lines in the log. `nx router_core_1 "vtysh -c 'show ip ospf neighbor' | tail -3"` (log:18-20):

```text
Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.1        1 Full/DR         17m27s            37.796s 172.16.0.1      eth0:172.16.0.0                      0     0     0
172.16.0.3        1 Full/DR         17m27s            37.795s 172.16.0.3      eth1:172.16.0.2                      0     0     0
```

`nx pc_1_1_1_1 "traceroute -n -w 1 -q 1 -m 6 10.200.0.7"` (log:21):

```text
traceroute to 10.200.0.7 (10.200.0.7), 6 hops max, 60 byte packets
```

(d) Repair: `nx router_dist_1_1 "cp /etc/frr/frr.conf.bak /etc/frr/frr.conf && service frr restart >/dev/null 2>&1; echo restarted"` (log:24):

```text
restarted
```

Then up to 12 pings from pc_1_1_1_1 at 5 s intervals (phase2.sh:42), then `echo "service back after ~$(( $(date +%s) - t0 )) s ($out)"` (log:25):

```text
service back after ~16 s (up)
```

Post-repair checks (log:26-29):

```text
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 15663 ;; Query time: 3 msec
[curl] curl code=200 dns=0.005711 conn=0.009507 total=0.870347
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1927ms rtt min/avg/max/mdev = 3.490/4.639/6.247/0.656 ms
== done ospf_neighbor_missing 15:31:17
```

(e) Health line: not in the logs.

### 5.8 host_incorrect_gateway (p2_host_incorrect_gateway.log)

(a) Injection. Pre-check `nx pc_1_1_1_1 "ip route"` (log:3-4):

```text
default via 10.1.1.1 dev eth0 
10.1.1.0/24 dev eth0 proto kernel scope link src 10.1.1.10
```

Echoed line (log:7); no other inject output:

```text
$ nika failure inject host_incorrect_gateway --set host_name=pc_1_1_1_1
```

Post-injection check `nx pc_1_1_1_1 "ip route; ip -4 addr show dev eth0 | grep inet"` (log:8-10):

```text
default via 10.1.1.254 dev eth0 
10.1.1.0/24 dev eth0 proto kernel scope link src 10.1.1.10 
    inet 10.1.1.10/24 scope global eth0
```

(b) User checks (log:11-22):

```text
-- t=0s 15:24:29
[dig] ;; communications error to 10.200.0.2#53: timed out ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=6.100598
[ping] 20 packets transmitted, 0 received, +12 errors, 100% packet loss, time 6734ms pipe 6
-- t=30s 15:25:12
[dig] ;; communications error to 10.200.0.2#53: timed out ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=6.130577
[ping] 20 packets transmitted, 0 received, +12 errors, 100% packet loss, time 6665ms pipe 6
-- t=60s 15:25:54
[dig] ;; communications error to 10.200.0.2#53: timed out ;; no servers could be reached
[curl] curl code=000 dns=0.000000 conn=0.000000 total=6.128631
[ping] 20 packets transmitted, 0 received, +12 errors, 100% packet loss, time 6725ms pipe 6
```

(c) Fingerprint: `nx pc_1_1_1_1 "ip route show default; ping -c 2 -W 1 10.1.1.1 | tail -2; ip neigh"` (log:25-29):

```text
default via 10.1.1.254 dev eth0 
2 packets transmitted, 2 received, 0% packet loss, time 1008ms
rtt min/avg/max/mdev = 1.856/2.863/3.870/1.007 ms
10.1.1.254 dev eth0 FAILED 
10.1.1.1 dev eth0 lladdr 7e:7a:5f:90:c1:25 REACHABLE
```

(d) Repair: `nx pc_1_1_1_1 "ip route del default; ip route add default via 10.1.1.1; ip route"` (log:32-33):

```text
default via 10.1.1.1 dev eth0 
10.1.1.0/24 dev eth0 proto kernel scope link src 10.1.1.10
```

Post-repair checks (log:34-37):

```text
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 36599 ;; Query time: 3 msec
[curl] curl code=200 dns=0.007187 conn=0.010269 total=0.868562
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1906ms rtt min/avg/max/mdev = 3.929/4.968/6.042/0.631 ms
== done host_incorrect_gateway 15:26:27
```

(e) Health line: not in the logs.

### 5.9 link_capacity_bottleneck (p2b_link_capacity_bottleneck.log)

(a) Injection. Echoed line (log:3); no other inject output:

```text
$ nika failure inject link_capacity_bottleneck --set host_name=router_core_3 --set intf_name=eth0
```

(b) User checks (log:4-15):

```text
-- t=0s 15:47:55
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 50475 ;; Query time: 4 msec
[curl] curl code=200 dns=0.007635 conn=0.011289 total=8.482332
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1923ms rtt min/avg/max/mdev = 3.681/5.223/7.221/0.838 ms
-- t=30s 15:48:33
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 56296 ;; Query time: 3 msec
[curl] curl code=200 dns=0.006779 conn=0.010376 total=8.478501
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1927ms rtt min/avg/max/mdev = 4.121/5.109/6.535/0.592 ms
-- t=60s 15:49:10
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 44883 ;; Query time: 3 msec
[curl] curl code=200 dns=0.021994 conn=0.025889 total=8.559029
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1928ms rtt min/avg/max/mdev = 3.528/5.164/6.715/0.841 ms
```

(c) Fingerprint. `nx router_core_3 "tc -s qdisc show dev eth0 | head -3"` (log:18-20):

```text
qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 
 Sent 842156 bytes 692 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
```

`LINES_MAX=14 nx pc_1_1_1_1 "mtr -n -r -c 10 -i 0.2 10.200.0.7"` (log:21-27):

```text
Start: 2026-10-14T13:49:29+0000
HOST: pc_1_1_1_1                  Loss%   Snt   Last   Avg  Best  Wrst StDev
  1.|-- 10.1.1.1                   0.0%    10    2.4   2.1   1.5   2.5   0.3
  2.|-- 172.16.0.6                 0.0%    10    3.1   3.0   2.1   3.7   0.5
  3.|-- 172.16.0.3                 0.0%    10    3.8   3.8   3.3   4.6   0.4
  4.|-- 172.16.0.11                0.0%    10    4.4   4.5   4.0   5.7   0.5
  5.|-- 10.200.0.7                 0.0%    10    5.4   5.4   4.6   6.4   0.6
```

`nx pc_1_1_1_1 "ping -c 10 -i 0.2 -s 1400 10.200.0.7 | tail -2"` (log:28-29):

```text
10 packets transmitted, 10 received, 0% packet loss, time 1815ms
rtt min/avg/max/mdev = 3.536/4.839/5.457/0.542 ms
```

(d) Repair: `px remove router_core_3 eth0; sleep 3; px discover router_core_3 eth0; user` (phase2.sh:59). Output in call order (log:32-33):

```text
removed
none
```

Post-repair checks (log:34-37):

```text
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 43898 ;; Query time: 4 msec
[curl] curl code=200 dns=0.003607 conn=0.005954 total=0.860922
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1917ms rtt min/avg/max/mdev = 3.298/4.479/5.722/0.538 ms
== done link_capacity_bottleneck 15:51:09
```

(e) Health line: not in the logs.

### 5.10 incast_traffic_network_limitation (p2b_incast_traffic_network_limitation.log)

(a) Injection. Echoed line (log:3). The next two lines (log:4-5) are the output of the check that follows the injection, `nx load_balancer "tc qdisc show dev eth0"` (phase2.sh:61), not of the inject itself:

```text
$ nika failure inject incast_traffic_network_limitation --set host_name=load_balancer
qdisc netem 1: root refcnt 2 limit 1000 delay 300ms seed 2843775029282543658
qdisc tbf 10: parent 1:1 rate 256Kbit burst 128Kb lat 0us
```

(b) User checks (log:6-17):

```text
-- t=0s 15:51:30
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 32318 ;; Query time: 4 msec
[curl] curl code=200 dns=0.006104 conn=0.311210 total=5.180527
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 2000ms rtt min/avg/max/mdev = 303.592/304.221/305.412/0.534 ms, pipe 3
-- t=30s 15:52:03
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 15819 ;; Query time: 3 msec
[curl] curl code=200 dns=0.006141 conn=0.310839 total=5.183436
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1972ms rtt min/avg/max/mdev = 302.767/304.337/306.123/0.781 ms, pipe 4
-- t=60s 15:52:37
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 61587 ;; Query time: 3 msec
[curl] curl code=200 dns=0.008196 conn=0.312082 total=5.189644
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 2006ms rtt min/avg/max/mdev = 303.237/304.074/305.028/0.525 ms, pipe 3
```

(c) Fingerprint. `nx load_balancer "tc -s qdisc show dev eth0 | head -6; ss -uan | wc -l; nstat -az | grep -E 'UdpInDatagrams|UdpRcvbufErrors' "` (log:20-28):

```text
qdisc netem 1: root refcnt 2 limit 1000 delay 300ms seed 2843775029282543658
 Sent 831596 bytes 617 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
qdisc tbf 10: parent 1:1 rate 256Kbit burst 128Kb lat 0us 
 Sent 831596 bytes 617 pkt (dropped 0, overlimits 399 requeues 0) 
 backlog 0b 0p requeues 0
2
UdpInDatagrams                  0                  0.0
UdpRcvbufErrors                 0                  0.0
```

`nx pc_1_1_1_1 "pgrep -a iperf3 | head -2"` (log:29): (empty line in log)

(d) Repair: `for h in pc_1_1_1_1 pc_2_1_1_1 load_balancer; do nx $h "pkill -f iperf3; echo killed"; done` (log:32-34). The three calls printed three empty lines; "killed" does not appear in the log. Then `nx load_balancer "tc qdisc del dev eth0 root; tc qdisc show dev eth0"` (log:35):

```text
qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64
```

Post-repair checks (log:36-39):

```text
[dig] ;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 18566 ;; Query time: 0 msec
[curl] curl code=200 dns=0.006177 conn=0.009417 total=0.874583
[ping] 20 packets transmitted, 20 received, 0% packet loss, time 1911ms rtt min/avg/max/mdev = 2.080/4.463/5.311/0.697 ms
== done incast_traffic_network_limitation 15:53:04
```

(e) Health line: not in the logs.

## 6. Observations

Each item cites the source lines it rests on. Nothing here explains causes.

1. Binary inventory (phase1.log:28-43): vtysh is missing on pc_1_1_1_1, dns_server, web_server_0, load_balancer and switch_access_1_1_1; conntrack is missing on load_balancer. No other listed name is missing on any host.
2. Baseline from pc_1_1_1_1 (phase1.log:57-63): dig Query time 8 msec; curl code=200, total 0.877184 s, size_download 262794; ping 5 of 5 received, rtt avg 4.430 ms.
3. load_balancer's nginx html directory lists only index.html, 615 bytes (phase1.log:72-76). The baseline curl to web99.local downloaded 262794 bytes (phase1.log:61).
4. OSPF baseline: router_dist_1_1 had one neighbour, 172.16.0.0 (Full/Backup, eth0:172.16.0.7) (phase1.log:110-111). router_core_1 had three Full/DR neighbours, including 172.16.0.7 on eth2 (phase1.log:135-138).
5. Command overhead medians: nika exec 1.24 s (range 1.16-1.30), docker exec 0.14 s (0.13-0.17), docker exec dig 0.17 s (0.16-0.18) (phase1.log:172-184).
6. DHCP test: after the manual edit, resolv.conf read `nameserver 192.0.2.1` (phase1.log:188). At the t=20 s read it was `nameserver 10.200.0.2` (phase1.log:190). No command in that test prints the default route (phase1.sh:42-45).
7. Timestamps: the container clock read 13:18:48 (phase1.log:187) and the host printed "phase1 done 15:20:04" (phase1.log:196). The only zone in any log is +0000 on the mtr Start lines (p2b_netem_random_loss.log:29, p2b_link_packet_corruption.log:43, p2b_link_capacity_bottleneck.log:21).
8. dns_service_down (p2_dns_service_down.log:5-15): at all three checks dig returned "no servers could be reached" and curl returned code=000, while ping to 10.200.0.7 received 20 of 20. `pgrep -a named` printed NONE (log:18). The ping to 10.200.0.2 received 3 of 3 (log:19). After `systemctl start named` the output was "active" (log:23), and the post-repair curl was code=200 (log:25).
9. host_incorrect_dns (p2_host_incorrect_dns.log:5-6, 9-10, 13-14): at t=0 dig reported a timeout to 192.0.2.1 and curl returned code=000 (total 4.845996 s). At t=30 and t=60 dig Query time was 3 msec and curl returned code=200. The fingerprint, taken before the repair command, already read `nameserver 10.200.0.2` (log:18).
10. host_incorrect_gateway (p2_host_incorrect_gateway.log:8, 12-22): after injection the default route was via 10.1.1.254 (log:8). At all three checks dig timed out to 10.200.0.2, curl returned code=000 (total 6.10 to 6.13 s), and ping received 0 of 20 with "+12 errors, 100% packet loss". The fingerprint showed 10.1.1.254 FAILED and 10.1.1.1 REACHABLE in `ip neigh`, and ping to 10.1.1.1 received 2 of 2 (log:26-29).
11. host_incorrect_gateway: the post-injection address line is `    inet 10.1.1.10/24 scope global eth0` (p2_host_incorrect_gateway.log:10). The baseline line is `    inet 10.1.1.10/24 brd 10.1.1.255 scope global dynamic eth0` (phase1.log:48).
12. dns_lookup_latency (p2_dns_lookup_latency.log:7-17): dig Query time 1002, 1005 and 1005 msec. curl returned code=200 at all three, dns 1.006709, 1.007110 and 1.007070 s. ping to web99.local averaged 4.537, 4.660 and 4.622 ms. Fingerprint: dns_server qdisc netem 8001 with delay 1s (log:20). ping to 10.200.0.2 rtt avg 1005.016 ms (log:22).
13. netem_random_loss (p2b_netem_random_loss.log:5-15): ping to 10.200.0.7 received 19 of 20 at t=0 (5% loss) and 20 of 20 at t=30 and t=60. curl returned code=200 and dig Query time was 4 msec at all three. Fingerprint: the first root qdisc line on router_core_3 eth0 is fq_codel, with no netem line in those lines (log:18). mtr shows 5.0% loss at hops 4 and 5 (log:34-35).
14. link_packet_corruption FAILED ATTEMPT (p2_link_packet_corruption.log:8-18): at all three checks dig returned "no servers could be reached", curl returned code=000 (total 0.000123, 0.000157 and 0.000169 s), and the ping line was empty. The post-repair checks gave the same results (log:49-51). The surviving inject lines include 'pc_1_1_1_1', 'dst_ip': '10.200.0.3', 'loss_percent': 100.0, 'received': 0 (log:4-5).
15. link_packet_corruption second attempt (p2b_link_packet_corruption.log:7-17): ping received 19 of 20 at t=0 and t=30 and 20 of 20 at t=60. curl returned code=200 at all three, with dns 0.007555, 5.016916 and 0.008270 s. The fingerprint mtr shows 10.0% loss at hop 5, 10.200.0.7 (log:49). The post-repair checks returned code=200 and 0% loss (log:54-56).
16. ospf_neighbor_missing (p2_ospf_neighbor_missing.log:5-15): at t=0 and t=30 dig reported "communications error to 10.200.0.2#53: timed out" and curl returned code=000 (total 4.883743 and 4.942009 s). ping received 0 of 20. At t=60 dig gave only "no servers could be reached", curl total was 0.000199 s, and the ping line was empty. Fingerprint: the router_core_1 OSPF table shows rows 172.16.0.1 and 172.16.0.3 only (log:18-20). The router_dist_1_1 command produced no lines (between log:17 and log:18).
17. ospf_neighbor_missing repair (log:24-28): "restarted", then "service back after ~16 s (up)". The post-repair checks returned code=200 and 0% loss.
18. link_capacity_bottleneck (p2b_link_capacity_bottleneck.log:5-15): curl returned code=200 at all three, total 8.482332, 8.478501 and 8.559029 s. ping had 0% loss at all three, averaging 5.223, 5.109 and 5.164 ms. dig Query time was 4, 3 and 3 msec. Fingerprint: the first root qdisc line on router_core_3 eth0 is fq_codel (log:18). mtr shows 0.0% loss on all five hops (log:23-27). ping -s 1400 received 10 of 10 (log:28). Post-repair curl total was 0.860922 s (log:35).
19. incast_traffic_network_limitation (p2b_incast_traffic_network_limitation.log:4-17): after injection, load_balancer eth0 shows netem 1 with delay 300ms and tbf 10 with rate 256Kbit (log:4-5). curl returned code=200 at all three, total 5.180527, 5.183436 and 5.189644 s. ping averaged 304.221, 304.337 and 304.074 ms.
20. incast fingerprint (log:20-29): the tbf line shows overlimits 399 (log:24). `ss -uan | wc -l` printed 2 (log:26). UdpInDatagrams 0 and UdpRcvbufErrors 0 (log:27-28). `pgrep -a iperf3` printed an empty line (log:29). Repair (log:32-34): the three `pkill -f iperf3; echo killed` calls printed empty lines, and "killed" appears nowhere in the log. Post-repair curl was code=200, total 0.874583 s, with 0% ping loss (log:36-38).
21. Changes over the three checks: host_incorrect_dns went from timeout at t=0 to OK at t=30 and t=60, before any repair command ran (p2_host_incorrect_dns.log:5-14). netem_random_loss had loss at t=0 only (p2b_netem_random_loss.log:7, 11, 15). link_packet_corruption second attempt had loss at t=0 and t=30, and dns 5.016916 s at t=30 only (p2b_link_packet_corruption.log:9, 12-13, 17). ospf_neighbor_missing at t=60 differs from t=0 and t=30 (p2_ospf_neighbor_missing.log:5-15). dns_service_down, host_incorrect_gateway, dns_lookup_latency, link_capacity_bottleneck, incast and the FAILED ATTEMPT showed the same curl code and ping result at t=0, 30 and 60.
22. Faults where curl returned code=200 at all three checks, so curl did not report failure: netem_random_loss, link_packet_corruption second attempt, dns_lookup_latency, link_capacity_bottleneck and incast. Their curl totals were 0.87 to 0.89 s (netem), 0.88, 6.94 and 0.94 s (link second attempt), 1.87 to 1.89 s (dns_lookup_latency), 8.48 to 8.56 s (link_capacity_bottleneck) and 5.18 to 5.19 s (incast).
23. Repairs followed by code=200 and 0% ping loss: systemctl start named (dns_service_down); the resolv.conf rewrite (host_incorrect_dns, where the value was already 10.200.0.2 before the repair); tc qdisc del on dns_server (dns_lookup_latency); px remove on router_core_3 eth0 (netem_random_loss, link second attempt, link_capacity_bottleneck); restoring frr.conf.bak and restarting frr (ospf_neighbor_missing); ip route del and add of the default route (host_incorrect_gateway); tc qdisc del on load_balancer (incast). The FAILED ATTEMPT's post-repair checks did not return to success (log:49-51).
24. Health lines: none. The folder has no run summary. env_run.log holds the session line and one `nika env run` timing line (env_run.log:1-2).
25. Sessions: phase1.log:3 and env_run.log:1 show session 20261014-151230-d319d0. agent_sessions.txt (written 15:55) lists 20261014-155416-7f94b1. No phase2 log records the session id it used.
