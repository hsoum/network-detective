# Demo platform

One page that shows the system working, for the defense and for anyone who opens the repository afterwards.

## Open it

- **Without anything installed:** open `demo/index.html` in a browser (double-click). It is a single file with
  its style, script and data inside. It loads nothing from the internet.
- **With live replay:** from the repository root run

  ```
  uv run python -m demo.serve
  ```

  and open the address it prints (`http://127.0.0.1:8765/`). The badge at the top right turns to
  "Live replay". The seed box is then free: type any number, or press "Random seed", and the project's own
  code (`agent/runner.py`, the same call as `experiments/e4_replay.py`) runs that replay incident on the spot.
  Use `--port 0` if the port is taken.

## Live mode: a real fault in the running lab

```bash
uv run python -m demo.serve --live-session <NIKA session id>   # the lab must be running and healthy
```

With `--live-session`, the Network view shows a red button, INJECT LIVE. It injects the fault chosen in the
FAULT list into the running lab (`faults.inject`, the same call as `experiments/e5_live.py`), waits for the
user check to fail, and lets the chosen arm (A, B or E) work on the real network. Every step reaches the page
when it is recorded: the command that is running, its result, the belief of the arm, the repair, the user
check. When the incident ends, the lab is reset (`faults.reset`) and the page says whether it is healthy again.

- The code is `demo/live.py`; the endpoints are `POST /api/live/start`, `GET /api/live/events` and
  `GET /api/live/status`, on 127.0.0.1 only. A link cannot start an incident (POST only, same origin only).
- One incident at a time. The choices are locked while a fault is in the lab.
- A link fault can take up to about two minutes to become effective before the ticket; a DNS fault a few seconds.
- If the user check stays normal, the page says that nobody would open a ticket and the agent is not called.
- If the reset does not heal the lab, the button stays disabled and the page says so. Nothing starts a new lab
  by itself.
- A live demo run is not a result: it is written to `demo/live_runs/` (not in git), never to `results/`, and
  the analysis never reads it. The page labels it "Live on the lab, not a recorded result".
- The only change outside `demo/` is an optional `on_step` argument of `agent.runner.run_incident`: a function
  that receives each step record when it is made. Without it the runner behaves as before.

## The four tabs

1. **Network view.** The lab drawn in 3D: the 20 hosts of `campus_lan -s s` and their cables, on a dark table.
   It opens first when the browser can draw it (WebGL), and it follows the same incident and the same step
   as the incident player. On the right, the **agent terminal** prints each recorded step: the host and the
   command the tool runs (from `D.model.commands`, the commands of the tool bank), the recorded result of the
   test with its time, then the answer of the agent (its leading cause, its belief, and what it does next,
   which is the next recorded step). The terminal shows the recorded classified result (`named_status: down`),
   not the raw output of the command, which is not embedded in the page. Under it, two small charts: the
   belief in the leading cause step by step against the repair threshold, and the cost step by step with a
   bar that splits it into its terms.

   **Time.** PLAY follows the recorded clock of the trace (`elapsed_s` of each step, seconds since the fault
   was put in): the wait before a step is the time that step took, with a floor of 0.9 s so that every step
   can be read. The clock at the top left runs with it, and the speed button switches between real time, 4
   times and 16 times faster. The clock and the cost are two different numbers: an incident restored at
   T+ 16.4 s can be charged 54.0 s, because the cost adds the tests, the repair and the outage counted once
   per affected user. What the colours mean:
   - red: the user without service, and the injected fault (the agent does not know it; the button at the
     bottom right hides it);
   - amber: where the causes the agent currently suspects would sit. A host or cable glows with the belief
     of the causes that could be there, so the amber area shrinks as the tests come in;
   - white rings and dots: a test. Rings mark the hosts the command runs on; dots travel the path of the
     packets it sends (only for tools that send packets);
   - green: a repair, then the user's service when the check passes.
   The panels show the ticket, the belief with the repair threshold, the list of actions with their cost,
   and the cost so far. Drag turns the map, the wheel zooms, arrows step, space plays.
   Open another tab directly with `index.html#player`, `#results` or `#evidence`.
2. **Incident player.** Choose a fault, a recorded instance, an agent (arm) and a repair threshold. Step
   through the incident: the ticket, each test with its expected information per second and the best other
   test, the belief over the nine possible causes, the repair when the belief reaches the threshold, the
   check of the user's service, and the cost split into its six terms. The real cause is shown at the end.
   "Compare with" puts a second arm next to the first on the same incident.
   Keys: left and right arrows step, space plays or pauses, Home and End jump.
   Under the cost columns two small charts follow the steps: the confidence in the leading cause against
   the repair threshold, and the cost so far. They are left out in "Compare with".
3. **Results.** A dashboard of charts, two side by side on a wide screen:
   - read-outs on top: mean cost of arm E, the differences E vs A and E vs B with their registered interval,
     wrong repairs per 100, replay and live incidents;
   - cost by arm at threshold 0.9 with both intervals (the registered one over replays and the
     instance-clustered one);
   - planned comparisons: the mean difference and its two intervals around a zero line, one row each. A
     comparison much wider than the others is drawn on its own scale, marked "wider scale";
   - the hypothesis verdicts H0 to H4 as written in `summary.json`, one card each with the number behind it,
     and the exploratory H3 with the model arms as a tagged card;
   - safety against cost; wrong repairs of each arm against what the threshold promises (H1);
   - stated confidence against observed accuracy of the repair decisions, with the calibration error (ECE);
   - the exploratory model arms next to arm E; cost by fault as a grid; replay against the live network.
4. **Evidence.** Count tiles (incidents, instances, tests), the source files with their hash, the known
   limits, the commands to reproduce, and the deviation log as numbered marks grouped by date: point at a
   number for its title, click it to read the entry.

## Notes on or off

The page opens in glance mode: charts, read-outs and short captions only. The **Notes** button in the top
bar (or the key `n`, or `&notes=1` in the address, for example `index.html#results&notes=1`) shows the
explanations, the longer captions and the full tables, among them the full deviation table. The choice stays
when you change tab. Some things are shown in both modes: the "exploratory" tags, which interval is which,
the word "estimated" on a clean-up charge, the known limits, and the "Recorded traces / Live replay" badge.

The whole page has one dark theme, the one of the network view: amber is what the agent suspects, red is the
fault and the repair threshold, green is a repair that worked and the user's service back.

## What the network view does not show

- The map places a cause where the design says it would sit. For a cause on "a cable of the path" it lights
  the three router-to-router cables of the user's path, because the belief does not say which one.
- The moving dots are an illustration of a step, not a packet capture: their colour follows the recorded
  label of the step, and their route is the designed path.
- The positions of the hosts are a drawing choice. Only the hosts and the cables come from the lab.

## How to read the player

- The bars show the belief **after** the step on screen. The thin grey mark on each bar is the belief
  before that step, and the red line is the repair threshold.
- The cost columns grow step by step. At the last step they are exactly the row recorded in
  `results/incidents_replay.csv`. The agent's own cost is only known at the end.
- "Estimated clean-up charge" is a cost the model adds when a repair broke something else. It is an
  estimate from the repair measurements; no clean-up action is executed.
- Model arms (C and D) are tagged "Exploratory" with the model name. They always show their recorded trace,
  also when the server runs, because the server never calls a model.

## Where the numbers come from

`demo/build.py` reads only recorded files and never recomputes a statistic:

| Shown | Read from |
|---|---|
| Incident traces | `results/raw/steps/replay/*.jsonl` (and the same folder under `results/local_chat`, `local_kev`, `claude_cli*`) |
| Incident costs and outcomes | `results/incidents_replay.csv` (one replay per instance, arm and threshold: the first seed) |
| Results tab | `results/analysis/summary.json`, `results/analysis/tables/hypotheses.csv`, `per_fault_summary.csv`, `reliability.csv` |
| Read-outs, cost by arm, safety against cost, model arms | `arm_summary` and `clustered.arm_summary` of `summary.json` |
| Planned comparisons | `planned_comparisons` and `clustered.planned_comparisons` of `summary.json` |
| Hypothesis cards, wrong repairs against the promise | `hypotheses` (H1: its `rows`) and `h3_exploratory` of `summary.json`, `hypotheses.csv` |
| Stated confidence against observed accuracy | `reliability.csv` (the bins that hold repair decisions) and `calibration` of `summary.json` |
| Live incidents | `results/incidents_live.csv` |
| Instances and tickets | `results/bank/instances.jsonl` |
| Deviations | `docs/DEVIATIONS.md` |
| Size of the test suite | `demo/evidence.json` (optional, see below) |
| Hosts and cables of the map | `demo/topology.json`: the Kathará collision domains of the running lab, read with `docker inspect` on 2026-12-05 (session `20261205-192210-2bdfbc`) |
| Where a tool runs, where its packets go | `tools/catalog.py` (`vantage_hosts`, the command itself) and `lab.py` (`path_routers`) |
| Where a cause sits on the map | `lab.py` (`PATH_LINKS`, `path_routers`) and the instance record (`host`, `intf`) |

For every embedded incident the build checks that the step costs add up to the cost terms of its CSV row.
An incident that fails this check is flagged in the player and counted on the Evidence tab.

### `demo/evidence.json`

The build does not run the tests. If this file exists, the Evidence tab shows its content:

```json
{"tests_collected": 1194, "tests_passed": 1173, "date": "2026-12-06", "command": "uv run pytest tests -q", "note": ""}
```

Only `tests_collected` is needed; the other keys are optional. Without the file the tab says that the count
was not recorded.

## Rebuild the page

```
uv run python -m demo.build
```

The build is deterministic: the same result files give the same `index.html`, byte for byte.

**The step traces under `results/raw/` are not in git** (they are too large). On a fresh clone the build
therefore stops with a message and leaves the committed `demo/index.html` as it is: that committed file is
what a fresh clone opens. To rebuild, run `experiments.e4_replay` first so that the traces exist.
The server does not need the traces: the bank, the repair matrix and the tables are in git, so
`uv run python -m demo.serve` works on a fresh clone.

## The server

`demo/serve.py` uses only the Python standard library (`http.server`). It

- listens on `127.0.0.1` only;
- serves the page (`/`), a probe (`/api/health`) and one endpoint
  (`/api/replay?instance=...&arm=...&tau=...&seed=...`);
- checks every parameter against the known instances, the arms A, B, E, Ex0.5, Ex2, Ex3, the thresholds
  0.7, 0.8, 0.9, 0.95 and schedule, and a seed between 0 and 2147483647; anything else gets a 400 answer;
- reads `results/` and never writes there; it never touches the lab, Docker or the network.

For a recorded seed the endpoint gives the same decisions and the same cost terms as the recorded row.
Only the agent's own cost differs slightly, because it is CPU time measured during the run.

## Tests

```
uv run pytest tests/test_demo_build.py tests/test_demo_serve.py -q
```

The build tests use a small invented results folder, so they run on a fresh clone. The two checks that
need the real step traces are skipped when `results/raw/` is absent.

## Files

- `build.py`: reads the results and writes `index.html`.
- `template.html`: the page without its data (style and script).
- `ops.js`: the script of the network view, put into the page by the build.
- `topology.json`: the recorded hosts and collision domains of the lab.
- `vendor/three.min.js`: the three.js library (r160, MIT licence in `vendor/three.LICENSE`), put into the page
  by the build so that nothing is fetched.
- `serve.py`: the local server with the replay endpoint.
- `index.html`: the built page.
- `nika_demo.sh`: the separate live-lab demo script (not used by this page).
