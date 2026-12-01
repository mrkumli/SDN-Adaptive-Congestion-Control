# PROJECT_CONTEXT.md — SDN Adaptive Congestion Control

Main context document for future work sessions. It describes the **actual code and data** as audited on 2026-11-30, at commit `1f0bfdf`. Where README.md disagrees with the code or data, this document says so.

---

## 1. Overview

This is a Data Communication & Networking (DCN) undergraduate project at Habib University (Fall 2026). An external SDN controller (ONOS 2.7.0, OpenFlow 1.3) watches a 10 Mbps bottleneck in a Mininet/OVS network. A Python application polls ONOS statistics, detects **persistent** congestion and installs **OpenFlow meters** that limit two predesignated bulk senders (h1, h3) to 3 Mbps each. This protects latency-sensitive traffic from h2. When demand subsides, the application removes the meters.

What the project is **not**: load balancing, CSMA/CD or CSMA/CA, or ML/RL. The React dashboard is optional and secondary.

## 2. Problem

h1 and h3 run bulk TCP and fill the s1→s2 bottleneck. With deep emulated queues (bufferbloat), h2's ping and 1 Mbps UDP stream suffer large delay, loss and jitter. The goal is to use the controller's central view to detect this and restrict the bulk traffic, and to measure the trade-off with real experiments.

## 3. Objectives

**Primary:** a controller-driven SDN system that detects persistent bottleneck congestion and dynamically restricts selected bulk traffic to protect latency-sensitive traffic. The experiments must show the effect.

**Technical objectives:**
1. Mininet topology
2. OVS↔ONOS over OF1.3
3. Statistics through ONOS
4. Utilization calculation
5. Congestion detection
6. Meter-based restriction
7. Stable recovery
8. Controlled experiments
9. B-vs-C comparison
10. Analysis of the trade-offs

**Supporting objective:** a simple dashboard that explains the system and replays recorded data. It must never be a dependency of the control loop.

## 4. Topology (`topology/network.py`)

```
h1 10.0.0.1 (bulk)    ─┐                                          ┌─ h4 10.0.0.4 (rx)
h2 10.0.0.2 (latency) ─┼─ s1 ══[10 Mbps, 5 ms]══ s2 ──[100]── s3 ─┤
h3 10.0.0.3 (bulk)    ─┘   port4                                  └─ h5 10.0.0.5 (rx)
```

- TCLink, all other links 100 Mbps, no `max_queue_size` set, which gives deep queues and is the source of the ~1.4 s RTT in scenario B.
- Fixed MACs `00:..:0N`. Switches are `protocols='OpenFlow13'`. RemoteController is 127.0.0.1:6653.
- s1 port numbering follows link-creation order: h1=1, h2=2, h3=3, **s2=4**. Port 4 is hard-coded in `monitor.py` and `onos_ctl.py`.
- Flows: h1→h4:5201, h3→h5:5201 (TCP), h2→h4:5202 (UDP 1 Mbps) plus ping every 0.2 s.

## 5. Architecture

| Plane | Component | Role |
|---|---|---|
| Data | Mininet hosts, OVS s1–s3 | Forward packets and enforce meters (s1) |
| Control | ONOS 2.7.0 (`fwd`, `openflow`, `hostprovider`, `lldpprovider` apps) | Reactive L2 forwarding, stats polling, flow and meter installation |
| Monitoring | ONOS port and flow stats → `app/monitor.py`, `onos_ctl.flow_bytes()` | Counter deltas → Mbps |
| Decision | `app/controller_app.py` | State machine NORMAL ⇄ RESTRICTED |
| Enforcement | `app/onos_ctl.py` → ONOS REST → OF meter-mod and flow-mod | DROP meters + priority-50000 flows on s1 |
| Presentation | `dashboard/` (optional) | Static replay and JS simulation; **no live ONOS link** |

REST base is `http://127.0.0.1:8181/onos/v1` with auth `onos/rocks`. The app id is `org.onosproject.dcnproject`.

**Required ONOS setting (documented in README since step 1):**
- `OpenFlowDeviceProvider portStatsPollFrequency=2`
- `OpenFlowRuleProvider flowPollFrequency=2`
- `adaptiveFlowSampling=false`

These persist only in ONOS's local `data/` directory, which is outside Git. ONOS's default is 5 s. A fresh ONOS install would sample every ~5 s, and detection would take much longer than the reported ~7.5 s.

## 6. Congestion detection (verified against the code)

- `Monitor.sample()` does `GET /statistics/ports/of:0000000000000001`, port 4, `bytesSent`. It computes the rate from the byte delta and the switch-side `durationSec+durationNano` delta. It returns `None` for the first sample, a stale sample (same duration) or a counter reset (bytes decrease). It polls every 0.5 s, and the effective rate is one new sample per ~2 s (ONOS poll). The log shows a median of 2.02 s, a minimum of 1.5 s and a maximum of 6.1 s.
- Utilization = TX rate / 10 Mbps. This is the **carried** load after tc shaping, so it saturates near 98%. It cannot exceed ~100% and does not measure offered load or queue depth.
- In NORMAL, `hi` counts consecutive readings above 80% (>8 Mbps). It restricts when `hi ≥ 3` **and** at least 15 s have passed since the last transition.
- REST exceptions while sampling are swallowed: the sample is skipped and the loop retries.

## 7. Restriction and recovery (verified against the code)

**Restrict (`onos_ctl.restrict`):**
1. POSTs one meter per bulk host on s1: `KB_PER_SEC` (kbit/s), rate 3000, burst 300, band DROP. The meter id comes from the `Location` header.
2. **Sleeps a fixed 0.5 s.** A wait-until-ADDED check is commented out.
3. POSTs 4 flows (src h1/h3 × dst h4/h5, IPv4) with priority 50000, instructions `METER` + `OUTPUT:4`, under app `org.onosproject.dcnproject`.

h2 matches no metered flow, so the `fwd` app keeps forwarding it unmetered.

**Recovery, in the RESTRICTED state:**
- Reads `flow_bytes()`, the matched bytes of our flows. These are counted **before** the meter drops packets, so they approximate offered load. Offered Mbps is computed per host from new samples only, using the flow `life`.
- `pinned` is true when any host offers more than 0.8 × 3 = 2.4 Mbps, or when the offered load is still unknown.
- `lo` counts readings where util < 50%, not pinned, and the 15 s cooldown has elapsed. Any failing reading resets it to 0. The app restores when `lo ≥ 5`.
- `restore()` deletes our flows, sleeps 0.5 s, then deletes every s1 meter whose appId is `org.onosproject.rest`.

**Stability:** the design has hysteresis (80/50), consecutive-reading counters (3/5), a 15 s minimum dwell in each state (cooldown applies in **both** directions) and the offered-load guard.

In practice, the restricted link sits at ~70% (2×3 + 1 Mbps). Util < 50% therefore only happens after bulk traffic stops, so **the guard was never decisive in recorded runs**. It is only demonstrated in the dashboard's "Guard demo" simulation.

**Failure handling (step 2, 2026-11-30):**
- Every `onos_ctl` REST call goes through `_req()`, which has a 3 s timeout and raises on non-2xx replies.
- `restrict()` is all-or-nothing: on failure it calls `restore()` (best effort) and re-raises. The app then logs `RESTRICT_FAILED`, stays NORMAL, and retries on the next reading.
- `restore()` raises on any failed step. The app then logs `RESTORE_FAILED`, stays RESTRICTED, and retries on the next reading.
- At startup the app retries the cleanup `restore()` every 2 s until ONOS answers.
- On Ctrl-C it restores if RESTRICTED. If that fails, it prints a warning to run `python3 app/onos_ctl.py off`.
- analyze.py uses only the `*_APPLIED` events.

Tested with mocked REST responses (scratchpad `t2/test_step2.py`, 12 checks); not yet tested against a live ONOS.

**Log:** `results/controller_log.csv`. Since step 1 it is **appended to** and never truncated. Before step 1 it was overwritten on each start, which is how C_run1's log was lost.

## 8. Experimental methodology

`sudo python3 topology/experiment.py NAME --duration 60` starts its own Mininet, so `network.py` must not be running. It does a pingAll warm-up, then runs:

- iperf3 one-shot servers with JSON output
- h2 ping every 0.2 s for 60 s, plus 1 Mbps UDP h2→h4 for 60 s
- bulk TCP h1→h4 and h3→h5 from t=10 s to t=40 s

It writes `ping.txt`, `srv_h{1,2,3}.json`, `meta.json` (t0) and `summary.json`. The summary uses these windows: pre 0–10, during_early 10–22, during_steady 22–40, post 40–60.

| Scenario | How it is produced | Data present |
|---|---|---|
| A baseline | `--no-bulk` | `A_baseline/` (1 run, older script version, 'all' window only, not used by analyze.py) |
| B no control | controller_app **not** running | `B_run1..3` (analyzed) |
| C control | controller_app running | `C_run1..3` (analyzed) |
| D recovery | **Not a separate experiment.** It is the `post` window of the B/C runs plus restore timing from the controller log | — |

`app/analyze.py` globs `B_run[0-9]` and `C_run[0-9]` and writes `summary_table.csv` (mean ± sd per window) and the figures. Timings are aligned to `meta.json` t0 from `C_controller_log.csv`:
- detection = restrict applied − (t0+10)
- recovery = restore applied − (t0+40)

Hard-coded constants are BS=10, BE=40, DUR=60. experiment.py's default `--duration` is now 60, matching analyze.py (it was 50 before step 1).

Since step 1:
- experiment.py refuses to overwrite `results/NAME` unless `--force`.
- `meta.json` records the run parameters and `controller_log_rows` / `controller_events`, so B (0 rows) and C (>0 rows) can be checked.
- The controller-log slice for each run is saved as `NAME/controller_log.csv`.
- analyze.py merges the per-run slices, `controller_log.csv` and the legacy `C_controller_log.csv`, and plots the first C run that has events. This fixes the empty fig3 once it is regenerated.

The step-by-step run procedure is in README "Running experiments".

Metrics produced: ping avg/max/loss, UDP throughput/loss/jitter, bulk h1/h3 throughput (receiver side), utilization (controller log), detection, restrict-action and recovery times.

Metric **not** produced: utilization for B runs. The controller is not running in B, so there is no utilization log for them.

## 9. Repository map

```
app/controller_app.py   state machine + CSV log (imports monitor, onos_ctl; run from repo root: python3 app/controller_app.py)
app/monitor.py          ONOS port stats → Mbps (standalone: prints utilization)
app/onos_ctl.py         restrict / restore / flow_bytes via REST (CLI: on | off | status)
app/analyze.py          B vs C aggregation, timings, fig1–3 (OVERWRITES results/summary_table.csv + PNGs)
topology/network.py     interactive topology (CLI)
topology/experiment.py  one scripted run → results/NAME/ (OVERWRITES an existing NAME)
results/{B,C}_run{1..3} analyzed dataset (current files = Nov 8 rerun, see §12)
results/B_congestion, B_nocontrol, C_control, A_baseline   early exploratory runs (Oct 31, old 3-window format)
results/C_demo          controlled run Nov 7, not analyzed
results/demo_C          Nov 1 run that is actually UNCONTROLLED (steady ping 1265 ms), despite its name
results/controller_log.csv   appended live log (currently == C_controller_log.csv, legacy copy; covers only C_run2/C_run3)
dashboard/frontend      Vite + React 19 + Tailwind 4 + Recharts; pages: Overview, Topology, Task1, Task2 (sim), Results (replay)
dashboard/frontend/src/sim/controllerSim.js   JS re-implementation of controller logic (duplicated constants)
dashboard/tools/build_data.py   results/ → frontend/public/data/results.json ; verify_data.py cross-checks (passes)
dashboard/backend/      empty, untracked
controller/onos-2.7.0   local ONOS install (gitignored); persisted cfg in apache-karaf-4.2.9/data
```

There is no requirements.txt. The Python dependencies are `requests` and `matplotlib`, plus Mininet's Python package.

## 10. Technology stack (local machine, checked 2026-11-30)

| Component | Version / state |
|---|---|
| OS | Ubuntu 24.04.3 |
| Python | 3.12.3 (requests 2.31, matplotlib 3.6.3) |
| Java | OpenJDK 11.0.32 |
| OVS | 3.3.9 |
| Other tools | Mininet, iperf3 present; Node 22 (dashboard only) |
| ONOS 2.7.0 | Installed at `controller/onos-2.7.0`; `onos-core-dist` and `onos-core-net` present in `system/`. **Not running at audit time.** |

ONOS needs `JAVA_TOOL_OPTIONS="-Djdk.util.zip.disableZip64ExtraFieldValidation=true"`.

**Live check (2026-11-30):**
- 3 devices on OF_13, 2 inter-switch links (4 unidirectional), and all 5 hosts discovered. The earlier empty-host-list issue is **not present**.
- The apps `openflow`, `hostprovider`, `lldpprovider` and `fwd` are ACTIVE.
- Live cfg confirms `portStatsPollFrequency=2`, `flowPollFrequency=2` and `adaptiveFlowSampling=false`.

Earlier note on the empty host list: The control loop does not depend on the ONOS host list (it uses fixed IPs and ports), but `fwd` does need hosts to be learned, which the pingAll warm-up handles.

## 11. Implementation status

| Component | Status |
|---|---|
| Topology, ONOS connection, OF1.3 | Implemented. Verified historically; the logs show the switches working. Not re-run in this audit. |
| Monitoring / utilization | Implemented and verified by the logs (~70% restricted ≈ 2×3 + 1 Mbps; ~98% congested) |
| Detection (80% × 3) | Implemented and verified (logs) |
| Meter restriction | Verified. Live 2026-11-30: `restrict()` returns in ~574 ms; both meters and all 4 flows reach ONOS state ADDED within 1.28 s (an upper bound, since ONOS confirms ADDED on its 2 s stats poll); `restore()` returns to 0 flows / 0 meters. Effect seen in the data: bulk ≈ 2.9 Mbps, utilization ~70%. |
| Recovery (50% × 5, cooldown) | Implemented and verified (logs) |
| Offered-load guard | Implemented and verified: G runs in `results/final/` (2026-11-30) |
| ONOS/REST failure handling | Implemented in step 2 (timeouts, rollback, retry). The failure paths are verified with mocks. The normal path is verified live: startup cleanup, 2.03 s sampling, clean Ctrl-C exit. |
| Experiments B/C ×3 | Done. Raw data present. |
| Scenario A | 1 old-format run only |
| Scenario D | Only as the post window plus recovery timing |
| Analysis / figures | Script works, but the **committed fig2/fig3 are broken** (§12) |
| Dashboard | Functional as an explainer and replay. The data matches the current raw files (verify_data passes). |
| Report / presentation | Claimed complete in README; **not in the repo** (unknown) |

## 12. Existing results — what the data actually supports

**FINAL DATASET (2026-11-30): `results/final/`. Use this for the README and report.**

- **Runs:** A×3, B×5, C×5 (interleaved), G×2. All 15 valid per `suite_log.json`.
- **Steady window, B → C:**
  - ping 1481 ± 38 → 10.58 ± 0.07 ms;
  - ping loss 17.8 → 0%;
  - UDP loss 17.5 → 0%;
  - jitter 4.26 → 0.60 ms;
  - bulk 4.18 / 4.19 → 2.91 / 2.89 Mbps.
- **Early window, C:** RTT 209 ± 43 ms (B: 505 ms).
- **Timing:** detect 6.8–8.5 s (mean 7.3), restrict action 521–552 ms, recover 10.4–11.2 s.
- **G:** the guard held RESTRICTED for 11 readings per run at about 40% utilization, with h1 offering about 3.3 Mbps. Restore came 11.1–11.7 s after bulk stop. This is the **first experimental evidence for the guard.**
- The README was updated to these numbers.
- The dashboard reads `results/final/` since 2026-12-01 (`build_data.py [SET]`, default `final`; per-run controller-log slices; `verify_data.py` passes).

The text below describes the earlier datasets (history).

There are two datasets with the same directory names:
- **Oct 31 dataset** (commit `1d6b64f`): the source of every README number. Reproduced exactly from git history: B ping 1388 ms, loss 18.89%, UDP 0.813 Mbps, UDP loss 18.7%, jitter 4.68 ms, bulk 4.21. Detect 7.54 / 7.52 / 7.59 s, restrict action 529 / 525 / 532 ms, recover 11.46 / 11.42 / 11.45 s.
- **Nov 8 rerun** (commit `1f0bfdf`, the current files): it **overwrote** B_run1-3 and C_run1-3.

Current `summary_table.csv` (during_steady window):

| Metric | B (n=3) | C (n=3) |
|---|---|---|
| Ping avg | 1474.8 ± 35.6 ms | 10.59 ± 0.15 ms |
| Ping loss | 19.26 ± 0.64 % | 0 |
| UDP throughput | 0.826 Mbps | 1.000 Mbps |
| UDP loss | 17.69 ± 2.53 % | 0 |
| UDP jitter | 4.80 ± 1.82 ms | 0.59 ± 0.04 ms |
| Bulk h1 / h3 | 4.14 / 4.41 Mbps | 2.91 / 2.89 Mbps |

Timings in the current data, **2 runs only**:
- detect 7.4 s and 6.9 s
- restrict action 525 ms and 523 ms
- recover 11.3 s and 10.8 s

C_run1 has no controller log: the log was overwritten when the app restarted.

**Conclusions:**
- The B-vs-C conclusion is robust in both datasets.
- README's B numbers and timing ranges come from data that is no longer in the working tree (it is still in git history).
- The committed **fig3 is empty** and **fig2 lacks the event lines**: `analyze.py` aligns to C_run1, which has no log rows.
- The "restriction installation time" of ~525 ms is the REST round-trips **plus a hard-coded 0.5 s sleep**. It is not a measured switch-side installation time.
- The early window (10–22 s) matters: in C, h2 still sees ~200 ms average RTT before the meters take effect. Steady-window-only reporting hides this.

## 13. Known limitations and technical risks (ordered by impact on validity)

1. **Reproducibility of results:** *(addressed in step 1, pending a real run).* experiment.py used to overwrite directories, the controller log was overwritten on each start, and C_controller_log.csv was a manual copy. This caused data loss (C_run1 log) and the README/data mismatch. The README numbers are still not reconciled (step 4).
2. **ONOS poll interval (2 s).** Detection time depends on it. Now documented in the README; the app does not check it at runtime.
3. **"Installation time" is not measured** (fixed sleep; ADDED check commented out). Meter installation on the switch is never confirmed.
4. ~~Error handling in actuation~~ — fixed in step 2 (§7). It still needs one live check against ONOS.
5. **Static target selection:** h1/h3, their IPs and s1 port 4 are hard-coded. There is no dynamic heavy-hitter identification, and the rate is a fixed 3 Mbps, which leaves ~3 Mbps unused while restricted.
6. **Utilization = carried TX on one port.** It cannot see offered demand or queueing delay. That is adequate for this topology, but it is a design limitation.
7. **The offered-load guard is untested** experimentally.
8. **Small n and deterministic emulation:** 3 runs each, very low sd, one topology, and deep default queues that amplify B's latency.
9. Scenario A and D are weakly represented. There is no B utilization trace.
10. `monitor.py` divides by the integer `durationSec` delta (ONOS REST has no `durationNano`). A delta read as 1 or 3 s (true 2 s) distorts a sample ×2 or ×0.67. Found 2026-11-30; not changed (Part 1 data are final). Fabric telemetry corrects for it.
11. Minor issues:
    - `--duration` default 50 vs the 60 s analyze.py expects
    - `restore()` deletes *all* REST-created meters on s1
    - result dirs are root-owned (sudo)
    - mislabeled `demo_C`
    - the dashboard sim duplicates the controller constants, so they can drift

## 14. Remaining work (proposed, needs approval)

1. ~~Preserve and document the run procedure~~ — **done in code and docs (2026-11-30), not yet exercised in a live Mininet/ONOS run.** The committed fig2/fig3 are still the broken ones until analyze.py is re-run.
2. ~~Harden actuation~~ — done (mock-tested). Still open: confirm meters are ADDED on the switch and measure the real installation time (the fixed 0.5 s sleeps are unchanged).
3. Re-run B/C as a clean, fully logged set (≥3, ideally 5 each), plus A. Optionally add a guard-exercising run (e.g. one bulk host). Regenerate the table and figures.
4. Reconcile README numbers with the dataset that is actually kept, and state the early-window effect and the action-time caveat.
5. Report and presentation material (not in the repo).
6. Dashboard: refresh its data only (`build_data.py`, `verify_data.py`). No new features.

## 15. Scope and priorities

**Priority order:** (1) core SDN loop, (2) experiments and validation, (3) documentation and report, (4) dashboard.

The dashboard is a static explainer and replay. It shows a simulated controller (labelled SIMULATED) and recorded data. It never drives or reads the live network. Do not add dashboard features while items 1–4 in §14 are open.

**Working rules for sessions:**
- Understand the code before changing it, and make no cosmetic rewrites.
- Add no new frameworks. No ML/RL.
- Never fabricate or "tidy" results.
- Never run `sudo mn -c`, restart ONOS or delete results without the user's approval.

## 16. Planned direction: Parts 2–3 (PLANNED, NOT IMPLEMENTED, awaiting approval)

Sources: [docs/PARTS_2_3_ANALYSIS.md](docs/PARTS_2_3_ANALYSIS.md) (assessment of the 2026-11-30 planning PDF) and [docs/REFERENCES.md](docs/REFERENCES.md) (verified bibliography and traceability matrix).

**Proposed fabric:** rail-optimized leaf-spine.
- sp1, sp2 and lf1–lf4, where each leaf = (pod, rail).
- h1–h8; same-rail cross-pod traffic has two equal-cost paths.
- 10 Mbps uplinks.

It is **rail-optimized, not Rail-only**: the spines are kept.

**Key decisions proposed:**
- The app owns forwarding proactively: ONOS `fwd` off, Mininet static ARP. Leaves: per-destination-leaf SELECT groups. Spines: route by destination.
  - Reason: `fwd` has no ECMP and always uses the first shortest path (onos-2.7 source).
- Telemetry is discovered from ONOS `/links` and `/statistics/ports` (16 directed links). Capacities come from a shared config file.
- Elephants: Hedera-*inspired* first-fit over 2 paths.
  - Predefined traffic classes, because the REST-only Python app gets no packet-in.
  - Path inference from per-class counting rules on the spines.
- Policy: reroute first, meter second.
- Protected traffic is identified by class (DSCP or port), not by hard-coded IPs.

**Phase 0a tooling (implemented 2026-11-30; not yet run live):**
- `topology/run_suite.py SET`: A×3, B/C×5 interleaved, G×2 (h1-only bulk).
- It manages the controller itself and validity-checks each run.
- `experiment.py --bulk-hosts`.
- `analyze.py [SET]`: per-dataset outputs, A summary, G guard report written to `extra_summary.json`.
- Tested on scratch copies only: the root `summary_table` output is unchanged, and the pre-flight check works.

**Phase order:**
- 0a: clean Part 1 re-run. **DONE 2026-11-30: `results/final/`, 15/15 valid.**
- 0b: REST spike covering SELECT groups, METER+GROUP, OVS `watch_port` liveness, and state after an ONOS restart. **DONE 2026-11-30:** `results/spike0b/`, details in `docs/PARTS_2_3_ANALYSIS.md` §7.1.
  - SELECT ECMP works: 16 flows split 9/7.
  - METER+GROUP works: 2.93 vs 9.45 Mbps.
  - REST SELECT buckets get **no `watch_port`**, so the controller must prune dead buckets.
  - After an ONOS restart, our flows are **purged** while the group and meter stay orphaned, so the app must clean up and re-install at startup.
  - The FAILOVER-group test is untested (REST also needs `watchGroup`).
- 1: fabric.
- 2: ECMP + telemetry.
- 3: elephant reroute.
- 4: link failure.
- 5: meters on the fabric.
- 6: 8 scenarios (S1–S3, B4–B8).
- 7: docs and dashboard.

**Research corrections recorded:**
- HPN was deployed "more than eight months", not "a year".
- Rail-only's HotI venue is unverified.
- Goteti's multipath was a custom Intent app.
- The planning PDF's "9,000 satellites" claim and its LEO survey are unverified. LEO is excluded.

**Decisions (user, 2026-11-30):**
- Keep the old topology as Part 1; the fabric is added as new files.
- Access links 10 Mbps (1:1).
- `max_queue_size=100`.
- Our app owns forwarding from Phase 2: `fwd` off, static ARP.
- Deadline **< 1 week**, so a reduced roadmap:
  1 → 2 (5 collision trials) → 4 (controller bucket pruning only) → 5 → 3 (S1 only, if time) → 6 (S2, S3, B7b, + S1; 3 runs each) → 7 (docs; dashboard only if time).

## 17. Session handoff (updated 2026-12-01): start here

**Current state (2026-12-01):**
- **Parts 2–3 are complete and documented.**
  - Results write-up: [docs/RESULTS_PARTS_2_3.md](docs/RESULTS_PARTS_2_3.md).
  - README: section "Parts 2–3".
  - Dataset: `results/fabric/final/` (15/15 valid) + `b7b_reanalysis.json`.
- **Part 1 is unchanged:** `results/final/`.
- **Phase 7b (2026-12-01), `results/fabric/final7b/`:** both weaknesses fixed and re-measured.
  - Link-up: 5 s hold-down + FREEZE → 0 stalls in 3/3 runs (before 1–5 s); trade-off, no rebalancing of existing flows (17.5 → 9.4 Mbps).
  - 10 s link settle after ONOS returns.
  - ONOS restart: flows-only re-install + 2 s check → outage 0.13 / 0.79 s (before 20–61 s).
  - One flow had a 3 s outage after link-down in final7b run 1: variation in TCP recovery; the link-down path is unchanged.
- **Open items, none blocking:**
  1. **Rebalancing after link-up:** frozen elephants stay put. Optional: release the freeze after a delay, or rely on reroute.
  2. **Which part of the link-up fix matters** (hold-down or freeze) is not isolated.
  3. **Telemetry accuracy** checked on a saturated link only; B6 has n=1.
  4. **Part 1 `monitor.py`** has the whole-second duration issue (§13 item 10). Documented, not changed.
  5. **Dashboard:** Part 1 data now come from `results/final/` (refreshed 2026-12-01). There is no Parts 2–3 page (optional).
- **ONOS state needed:** Parts 2–3 need `fwd` **off**; Part 1 needs it **on**.

**History below (per phase, oldest first).**


**Done and verified:**
- Audit.
- Step 1: append-only logs, no-overwrite runs, per-run log slices.
- Step 2: REST timeouts, rollback and retry. Mock-tested, plus a live normal-path check.
- Live ONOS check: meters reach ADDED ≤ 1.28 s; 2 s polling confirmed.
- Parts 2–3 analysis: `docs/`.
- Phase 0a: `results/final/`, 15/15 valid.

- Phase 0b spike (2026-11-30): `results/spike0b/`, `docs/PARTS_2_3_ANALYSIS.md` §7.1, REFERENCES D3/D6.
  - (1) SELECT: PASS.
  - (2) METER+GROUP: PASS.
  - (3) No `watch_port` via REST, so failover is controller-driven.
  - (4) Flows purged after an ONOS restart; group and meter orphaned.

- Phase 1 fabric (2026-11-30): `topology/fabric_config.py` (single source of truth) and `topology/fabric.py` (CLI, or `--check`, or `--static-arp`). **PASS**, `results/phase1/check_20261130_230125.json`:
  - 6/6 devices; exactly the 16 expected directed links (3.1 s after start);
  - `pingall` 0% loss; 56/56 pairs 3/3; **0 duplicate replies** under `fwd`;
  - 8/8 hosts at the right leaf/port;
  - RTT 4.2–17.8 ms; `fwd` installed 138 flows.
  - The leftover spike group 4097 is gone (ONOS lists no groups).

- Phase 2 ECMP + telemetry (2026-11-30): `app/fabric_ctl.py` (`install | remove | status`; app `org.onosproject.dcnfabric`, priority 41000) and `app/telemetry.py`; check script `topology/phase2_check.py`. **PASS**, `results/phase2/check_20261130_231630.json`, with `fwd` OFF and static ARP:
  - 12 SELECT groups + 48 flows ADDED; groups took 7.1 s to confirm, flows 1.7 s; clean install 9.1 s in total;
  - `pingall` 0% loss;
  - telemetry 9.798 Mbps = OVS wire rate 9.798 (0.0%; 3 samples; iperf3 goodput 9.54, +2.7% headers). The other uplink read 0.001. **Caveat:** only tested on a saturated link;
  - collisions **4/5** trials: colliding flows got 4.5–5.8 Mbps each (sum ≈ 9.5); the non-colliding pair got 9.53 + 9.53. P(≥4/5 | p=0.5) = 19%, so this is not evidence of bias.
  - `fwd` was re-activated after the run (needed for Part 1). **Phase 2+ runs need it OFF.**
- Telemetry fix: ONOS 2.7 REST port stats carry only an integer `durationSec` (no `durationNano`). Telemetry derives each interval as k × poll period, with k from the wall-clock gap between samples. Part 1's `monitor.py` divides by the integer second delta, so a single sample can be off by ×0.67–×2 when the delta reads 1 or 3 s. Part 1 code was not changed.

- Phase 4 link failure (2026-11-30):
  - Code:
    - `fabric_ctl.reconcile()` changes only the buckets that differ (ONOS REST bucket add/remove); it adds before removing and never removes a group's last bucket (NO_PATH);
    - `app/fabric_app.py` is the controller loop (0.25 s; log `results/fabric_log.csv`, appended);
    - the check script is `topology/phase4_check.py`.
  - **Valid run: `results/phase4/check_20261130_232952.json` + `reanalysis_20261130_232952.json` (receiver-side, 1 s resolution):**
    - S2 controller: lf1–sp1 down detected in 0.23 s, repair applied at 0.30 s (6 buckets); link-up detected 0.22 s, buckets re-added 0.34 s;
    - S2 flows that crossed sp1 (2 of 4): **1–2 s** zero delivery, then recovered; flows on sp2: no failover outage. One 1 s congestion stall came 4 s later, with 4 flows on one 10 Mbps uplink;
    - S2 after link-up: no zero seconds;
    - S2 pings (20 ms): max gap 75 / 55 ms;
    - B6: NO_PATH logged 0.32 s after the partition; 0 replies during it; replies resumed **0.06 s** after link-up; controller alive; 0 REPAIR_FAILED.
  - The check JSON's own flow fields and `S2_some_flow_unaffected=false` are invalid: they used sender-side iperf3 intervals.
  - Run `20261130_232429` is superseded for flow and ping outages: a never-read ping pipe blocked ping. Its controller timings and B6 are consistent with the valid run.
  - Both measurement bugs are fixed in the check script (servers `-i 0.2`, receiver text parsed, ping output to files, raw output kept), so Phase 6 S2 runs get 0.2 s resolution.

- Phase 5 meter protection on the fabric (2026-11-30):
  - Code:
    - `app/protect.py`: Part 1's state machine per leaf→host port; restriction = 6 Mbps DROP meter + an EF-exempt rule (prio 43000) + a metered non-EF rule (prio 42000, METER + GROUP) on the same-rail source leaf;
    - telemetry now monitors 24 ports (16 uplinks + 8 host ports);
    - `fabric_app --no-protect` switch;
    - check script `topology/phase5_check.py`.
  - **Why host ports:** the 1:1 fabric cannot overload uplinks except by ECMP collision (Phase 3's job), so incast on a host port is the case meters must fix. B4 is recast as incast.
  - **Run `results/phase5/check_20261130_234152.json`, all 7 checks PASS (n=1 each):**
    - C: detect 5.87 s after bulk start; restrict REST 25 ms (no fixed sleep); recover 10.45 s after bulk stop; 1 restrict / 1 restore; rules + meter present on lf1;
    - steady window C: ping 12.7 ms (idle 12.2), 0% loss, UDP loss 0%, jitter 0.32 ms, lf3→h5 at 70.3%, elephants 3.09 + 2.80 Mbps;
    - steady window B: ping 21.2 ms, UDP loss 0.39%, jitter 1.07 ms, lf3→h5 at 98.2%.
  - **Caveat: ECMP placement confounds B vs C.**
    - In B, both elephants and the protected flow hashed onto sp2; in C they split across sp1/sp2.
    - With that split, C's protected ping rose to **130–219 ms** in the 6 s before the restriction (B: ≤ 19 ms), then dropped to 12 ms about 0.7 s after RESTRICT_APPLIED.
    - The cause of the placement-dependent queueing is not established.
    - Phase 6 must record the spine placement per run (and ideally control it).
  - `RESTRICT_UNCONFIRMED`: ONOS did not report rules + meter ADDED within 4 s, although OVS had them and the effect was visible within 0.7 s. Confirmation is still open.

- Phase 3 elephant reroute, S1 only (2026-12-01):
  - Code:
    - `app/elephants.py`: 16 host-pair TCP classes on the same-rail cross-pod pairs; 32 counting rules on the spines (prio 41500) give each class's rate and spine;
    - elephant = > 1 Mbps with ≥ 80% on one spine;
    - collision = uplink > 80% × 3 readings with ≥ 2 elephants and the other path < 50%;
    - first fit pins the lowest class at its source leaf (prio 41800);
    - 15 s cooldown per uplink, never move a pinned class, unpin on flow end or path failure;
    - `fabric_app --no-reroute`; check script `topology/phase3_check.py`.
  - **Run `results/phase3/check_20261201_090902.json`, all 5 checks PASS (n=1 each; both runs collided naturally on the first try):**
    - C: collision from t=0 on sp2 (6.1 + 3.7 Mbps); `REROUTE_APPLIED` at **7.9 s** (REST 11 ms), h1→h5 moved sp2→sp1;
    - C after the move: **9.55 + 9.55 Mbps**, both uplinks at 9.80;
    - B (no reroute): stayed collided on sp2 for 40 s (5.9 + 3.7 Mbps after 10 s; sum 9.6);
    - exactly 1 move, no flapping.
  - Not Hedera: no demand estimation, 2 paths, predefined host-pair classes. A pin is bypassed if Phase 5 protection is active for the same destination.
  - ONOS poll settings survived the 2026-12-01 reboot (`portStatsPollFrequency=2`).

- Phase 6 campaign (2026-12-01), **`results/fabric/final/`**:
  - Tooling:
    - `topology/run_fabric_suite.py` (unattended, validity-checked, retries kept), `topology/b7b_check.py` (interactive) and `app/analyze_fabric.py` (`summary_fabric.csv`, `runs_fabric.csv`, figures);
    - `fabric_app` now re-installs after ONOS loses our flows (5 s integrity check: FLOWS_MISSING → REINSTALLED).
  - Suite: **15/15 runs valid, 0 retries, 18.3 min** (S1, S2, S3 × 3). Mean ± sd, n=3:
    - **S1:**
      - B stays collided at 4.77 ± 0.01 Mbps per flow;
      - C reroutes at 7.60 ± 0.11 s after flow start (REST 7.7 ms), then **9.57 ± 0.02** Mbps per flow;
      - collision found in 1–2 attempts.
    - **S2:**
      - link-down detected 0.19 ± 0.05 s; repair applied 0.26 ± 0.06 s; link-up detected 0.12 s; bucket re-added 0.21 s;
      - at 1 s bins: ≤ 1 s zero delivery after link-down (0–3 flows per run lose one 1 s bin); pings max gap 0.12 s;
      - **new finding:** in every run one flow **stalled for 1, 2 and 5 s after link-up**. Re-adding the bucket re-hashes running flows onto the other spine; cause of the multi-second stall not established (TCP RTO back-off after losses at the move is the leading hypothesis). Possible mitigation (not implemented): hold-down before re-adding a bucket, or re-add it only for new flows.
      - The 0.2 s receiver intervals alias TCP bursts into false zero intervals: use the 1 s numbers.
    - **S3:**
      - steady window B ping 188 ± 9 ms / p95 212 ms, UDP loss 0.52%, jitter 1.10 ms, lf3→h5 at 98.3%;
      - steady window **C ping 12.58 ± 0.07 ms** (idle 12.2) / p95 13.9 ms, 0% loss, UDP loss 0%, jitter 0.31 ms, 70.8%;
      - C detect 7.1 ± 1.0 s, restrict REST 15 ms, recover 10.9 ± 1.1 s.
  - **S3 placement explained:**
    - pairing the elephants' client ports did not pair the protected UDP's path (its port was random);
    - when the protected traffic **shares** lf1's uplink with the elephants, the uplink caps the arrival at h5's port and RTT stays low (C1 early 14 ms; Phase 5 B 21 ms);
    - when it takes the **other** spine, or the elephants split, traffic converges on h5's port and RTT reaches 100–200 ms (all 3 B runs, C2/C3 early).
    - This reconciles Phase 5's mild B (shared path) with the suite's B (separate/split).
  - **B7b (ONOS stop/start), 3 attempts:** `final/B7b_run1` (no result.json; `result_posthoc.json`), `final_b7b/B7b_run1..2` (`b7b_check.py` now detects the stop/start itself, because Enter presses did not reach `input()` under sudo).
    - Their derived fields disagree, so the authoritative numbers are **`results/fabric/final/b7b_reanalysis.json`**, computed from the raw ping and controller logs.
    - **ONOS down 38–50 s:** forwarding and metering continue with our rules; longest ping gap ≤ 0.07 s in 3/3 runs.
    - **After ONOS returns:** our flows are purged **as soon as the switches reconnect** (not about 25 s later as in spike T4), causing an outage of **20.9 / 20.4 / 60.9 s**.
      - Each outage ends with the app's re-install (FLOWS_MISSING → REINSTALLED; traffic back about 1.5 s before REINSTALLED is logged).
      - The 61 s run needed 3 re-install attempts.
      - The re-install takes about 18 s because `install()` first waits for ONOS to delete and then confirm our groups (6–8 s + 10 s).
      - Improvement left for later: keep the surviving groups and re-post only the flows.
  - `final/B7b_run1_incomplete` = the first interrupted attempt (first half only).

- Phase 7 docs (2026-12-01):
  - `docs/RESULTS_PARTS_2_3.md` (report-ready: method, tables, figures, caveats, measurement lessons, translation limits, how to reproduce);
  - README Parts 2–3 section (design, results table, figures, limitations, run instructions, repository structure, status);
  - REFERENCES traceability matrix marked implemented/validated.

- Phase 7b (2026-12-01): hold-down + freeze + link settle (`fabric_app.py`, `elephants.freeze`), flows-only re-install (`fabric_ctl.repair_flows`), raw-log B7b analysis (`analyze_fabric.py`); validated in `results/fabric/final7b/` (D13).

**Next (optional):** a dashboard refresh, or isolating the link-up fix's components. The reduced roadmap is complete.

**User rules:**
- Never run git or GitHub write operations; give the user the commands instead.
- No `sudo`: the user runs Mininet and sudo commands.
- Don't start or stop ONOS without asking.
- Be concise. End each phase with: done / files / verified / unresolved / next.
