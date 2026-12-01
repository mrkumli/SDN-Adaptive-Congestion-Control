# SDN Adaptive Congestion Control

**Adaptive Congestion Detection and Traffic Control Using Software-Defined Networking**  
Data Communication and Networking (DCN) · Fall 2026 · Habib University

A working, controller-driven congestion-management system built with **Mininet, Open vSwitch, ONOS 2.7.0, OpenFlow 1.3, and Python**. It monitors a constrained link, detects persistent congestion, selectively limits bulk traffic, and restores normal forwarding when demand subsides. A companion **React SDN Control Center** helps explain the architecture, inspect the topology, explore the control algorithm, and replay recorded experiments.

> **Two parts.** **Part 1** (below): a 3-switch bottleneck with meter-based protection, dataset `results/final/`. **Parts 2–3** ([jump](#parts-23--rail-optimized-leaf-spine-fabric)): the same SDN ideas on a 2-spine / 4-leaf rail-optimized fabric, adding ECMP, link-failure repair, class-based meter protection, elephant rerouting and ONOS-restart recovery; dataset `results/fabric/final/`, full write-up in [`docs/RESULTS_PARTS_2_3.md`](docs/RESULTS_PARTS_2_3.md).

> **Scope and boundaries:** every test scenario of both parts, including the ones that failed (and how they were fixed), the limits found and the cases not tested, is listed in [`docs/TEST_SCENARIOS.md`](docs/TEST_SCENARIOS.md).

> **Live demo:** step-by-step runbook for both parts (commands, expected controller output, fallbacks) in [`docs/DEMO.md`](docs/DEMO.md).

> **Online dashboard:** https://mrkumli.github.io/SDN-Adaptive-Congestion-Control/ (GitHub Pages; it replays the recorded results of both parts and needs no ONOS or Mininet).

> **Dashboard modes:** The React dashboard currently offers *illustrative interactive simulations* and *replays of saved experimental measurements*. It **does not** connect live to ONOS or control the network. The working SDN control loop is implemented in `app/`.

## Project at a glance

| Item | Configuration |
| --- | --- |
| Network emulator | Mininet with `TCLink` |
| Switches | 3 Open vSwitch switches (`s1`, `s2`, `s3`) |
| Hosts | 5 (`h1`–`h5`) |
| Bottleneck | `s1` ↔ `s2`, 10 Mbps, 5 ms configured delay |
| Other links | 100 Mbps |
| External controller | ONOS 2.7.0 on `127.0.0.1:6653` |
| Southbound protocol | OpenFlow 1.3 |
| Monitoring | ONOS REST port statistics, approximately every 2 seconds |
| Congestion trigger | >80% bottleneck utilization for 3 consecutive readings |
| Congestion action | 3 Mbps OpenFlow meters on bulk senders `h1` and `h3` |
| Recovery | <50% for 5 readings, 15-second cooldown, and offered-load guard |

### Topology

```text
 h1 ──┐
 h2 ──┼── s1 ══ 10 Mbps / 5 ms ══ s2 ── s3 ── h4
 h3 ──┘                                  │
                                        h5
```

- **h1 and h3:** bulk TCP senders.
- **h2:** latency-sensitive traffic (UDP stream and periodic ping).
- **h4 and h5:** receiving hosts.
- The other host-to-switch and switch-to-switch links are configured for 100 Mbps.

## How the SDN solution works

1. **Monitor:** `app/monitor.py` retrieves ONOS port counters for the `s1 → s2` interface and calculates link utilization.
2. **Detect:** `app/controller_app.py` identifies congestion after three consecutive readings above **80%** of the 10 Mbps bottleneck (above 8 Mbps).
3. **Restrict:** `app/onos_ctl.py` asks ONOS to install metered OpenFlow rules limiting `h1` and `h3` to **3 Mbps each** while leaving protected `h2` traffic unrestricted.
4. **Recover:** The controller restores normal forwarding only after five readings below **50%**, the cooldown requirement, and a guard checking whether restricted senders still have excess offered load. This helps avoid oscillation between restricted and unrestricted states.
5. **Evaluate:** Repeated controlled/uncontrolled experiments compare throughput, latency, loss, jitter, utilization, and controller-response timing.

**Control plane:** ONOS supplies statistics and installs/removes rules and meters using OpenFlow.  
**Decision logic:** Python implements detection, action, and recovery.  
**Data plane:** Open vSwitch forwards packets and enforces the meters.  

The thresholds, cooldown, and rate limit are **experimental design choices**, not universal optimal values.

## Experimental results

All numbers come from the validated dataset in [`results/final/`](results/final/), recorded on 2026-11-30 with `topology/run_suite.py`:
- 3 baseline runs (A);
- 5 runs without adaptive control (B) and 5 with ONOS control (C), alternated;
- 2 guard runs (G: bulk from h1 only).

All 15 runs passed the validity checks (`suite_log.json`). Values are means ± sd over the 5 runs in the steady congestion window (22–40 s), from `results/final/summary_table.csv`.

| Metric | A: baseline (n=3) | B: no adaptive control | C: ONOS control |
| --- | ---: | ---: | ---: |
| Protected ping latency | 10.05 ms | 1,481 ± 38 ms | 10.58 ± 0.07 ms |
| Protected ping loss | 0% | 17.8 ± 3.9% | 0% |
| Protected UDP throughput | 1.00 Mbps | 0.82 Mbps | 1.00 Mbps |
| Protected UDP loss | 0% | 17.5 ± 2.1% | 0% |
| UDP jitter | 0.009 ms | 4.26 ± 1.06 ms | 0.60 ± 0.04 ms |
| Bulk throughput, h1 | — | 4.18 ± 0.14 Mbps | 2.91 Mbps |
| Bulk throughput, h3 | — | 4.19 ± 0.27 Mbps | 2.89 ± 0.03 Mbps |

**Observed trade-off:** protected ping latency fell by about **99%** and protected UDP loss dropped to **0%**, while bulk throughput fell by about **31% per sender**.

Before detection takes effect (10–22 s), the protected flow still suffers in C: average RTT is 209 ± 43 ms, compared with 505 ms in B.

**Controller timing (C runs, n=5):**
- Congestion was detected **6.8–8.5 s** after bulk traffic began (mean 7.3 s). That is three readings at ONOS's 2 s statistics interval.
- The restrict action took **521–552 ms**. This is the REST call time, including a fixed 0.5 s wait. A separate live check found that both meters reached ONOS state ADDED within 1.28 s.
- Restoration came **10.4–11.2 s** after bulk traffic stopped (mean 10.8 s).

**Offered-load guard (G runs, n=2):**
- With only h1 sending bulk traffic, the restricted link sat at about 40%, below the 50% recovery threshold.
- The controller stayed RESTRICTED for 11 readings per run, because h1 still offered about 3.3 Mbps.
- It restored 11.1–11.7 s after h1 stopped, so there was no premature release.

These measurements describe this testbed, not guarantees for real-world networks. Earlier exploratory runs remain in `results/` for history: an Oct 31 dataset in git history and a Nov 8 rerun. They are superseded by `results/final/`.

### Limitations

- Five runs per comparison scenario (three for A, two for G) and one emulated topology limit generalizability. The emulation is nearly deterministic, so the small standard deviations understate real-world variability.
- Deep emulated queues amplify uncontrolled latency (bufferbloat).
- Fixed 3 Mbps meters improve protected traffic at the expense of bulk throughput and may leave link capacity unused.
- The selected thresholds and timing parameters were not exhaustively optimized.
- The dashboard's simulation is **not** an emulation of TCP dynamics or an ONOS connection; use saved results for measured evidence.

## Parts 2–3 — rail-optimized leaf-spine fabric

Full write-up, with per-scenario method, figures and caveats: [`docs/RESULTS_PARTS_2_3.md`](docs/RESULTS_PARTS_2_3.md). Design analysis and verified references: [`docs/PARTS_2_3_ANALYSIS.md`](docs/PARTS_2_3_ANALYSIS.md), [`docs/REFERENCES.md`](docs/REFERENCES.md). All test scenarios of both parts (worked, failed and fixed, limits, not tested): [`docs/TEST_SCENARIOS.md`](docs/TEST_SCENARIOS.md).

```text
        sp1           sp2            2 spines, 4 leaves (leaf = pod x rail), 8 hosts
       / | | \       / | | \         all links 10 Mbps (1:1 non-blocking), 100-packet queues
     lf1 lf2 lf3 lf4                 same-rail cross-pod traffic (lf1<->lf3) has 2 equal-cost paths
    h1h2 h3h4 h5h6 h7h8
```

The design is **rail-optimized** (the spines are kept), inspired by Alibaba HPN, Meta's RoCE fabric and Rail-only. It is not Rail-only itself. The Python app drives ONOS **through REST only**, and ONOS `fwd` is switched **off** because the app owns forwarding:

| Feature | How it works | Code |
| --- | --- | --- |
| ECMP | One SELECT group per (leaf, destination leaf), 12 in all; OVS hashes each flow to a spine | `app/fabric_ctl.py` |
| Telemetry | Rates on 24 ports: uplinks discovered from ONOS `/links`, host ports from the config | `app/telemetry.py` |
| Link failure | On link loss, the controller removes the dead uplink's bucket from the affected groups, and adds it back on recovery | `fabric_ctl.reconcile()` |
| Meter protection | Part 1's loop per host port; **DSCP EF** traffic exempt, other traffic toward a congested host metered at its source leaf | `app/protect.py` |
| Elephant reroute | Spine counters per host-pair TCP class find colliding elephants; one is pinned to the free spine (Hedera-*inspired*) | `app/elephants.py` |
| ONOS restart | Every 2 s, an integrity check re-installs our state if ONOS has lost it, reports it FAILED, or leaves it PENDING for more than 20 s | `app/fabric_app.py` |

### Results

Source: [`results/fabric/final/`](results/fabric/final/), 15/15 runs valid with 0 retries. Values are mean ± sd over n = 3 runs (`summary_fabric.csv`); B7b comes from `b7b_reanalysis.json`.

| Scenario | Without the feature | With the feature |
| --- | ---: | ---: |
| **S1** ECMP collision (2 TCP flows on one spine): per-flow throughput | 4.77 ± 0.01 Mbps | **9.57 ± 0.02 Mbps**, one reroute at 7.60 ± 0.11 s |
| **S2** uplink failure: repair applied after link down | — (no data-plane failover via REST) | **0.26 ± 0.06 s**; flows on the failed spine lose ≤ 1 s |
| **S3** incast on a host port: protected (EF) ping RTT, steady window | 188 ± 9 ms, UDP loss 0.52% | **12.58 ± 0.07 ms** (idle 12.2), UDP loss 0% |
| **B7b** ONOS stopped for 38–50 s | — | forwarding continues (ping gap ≤ 0.07 s, 3/3) |
| **B7b** after ONOS restarts (Phase 7b fix) | 20.9 / 20.4 / 60.9 s outage | **0.13 / 0.79 s** |

**Controller timing:**
- S3: protection detected 7.1 ± 1.0 s after bulk traffic started, and restored 10.9 ± 1.1 s after it stopped.
- S2: link-down noticed 0.19 s after it happened.

**Two weaknesses found and fixed** (Phase 7b, [`results/fabric/final7b/`](results/fabric/final7b/), details in `docs/RESULTS_PARTS_2_3.md` §6a):
- **S2 stall after link-up:** re-adding the bucket re-hashed running flows, and one flow per run stalled for 1, 2 and 5 s. A 5 s hold-down plus freezing running elephants brought this to **0 stalls in 3/3 runs**. The trade-off: existing flows are not rebalanced after recovery (4-flow total 17.5 → 9.4 Mbps).
- **Outage after an ONOS restart:** ONOS purges our REST flows when the switches reconnect. The outage was 20.9 / 20.4 / 60.9 s; re-posting only the flows when the groups survived cut it to **0.13 / 0.79 s**.

| | |
| --- | --- |
| ![S1 reroute](results/fabric/final/fig_s1_reroute.png) | ![S3 protection](results/fabric/final/fig_s3_protect.png) |

### Limitations (Parts 2–3)

- **REST only, no packet-in:** the app cannot learn flows, so elephants are predefined **host-pair TCP classes**. This is not Hedera: there's no demand estimation and only 2 paths.
- **Emulation, not production hardware:** 10 Mbps links, OVS software hashing over 2 paths, TCP iperf3 instead of RoCE. There is no PFC, ECN or NVLink.
- **Small samples:** n = 3 per scenario in a nearly deterministic emulation. Leaf partition (B6) and the telemetry accuracy check (one saturated link) are single runs.
- **S3 baseline depends on ECMP placement:** unprotected RTT ranges from about 20 to 200 ms depending on whether the protected traffic shares the elephants' uplink.
- **A pin is bypassed** while meter protection is active for the same destination.
- **After link-up, existing flows stay where they are** (the Phase 7b freeze). The fabric rebalances only as flows end, or through deliberate one-at-a-time elephant moves.
- **Link-down outage varies:** ≤ 1 s in 5 of 6 S2 runs, one flow at 3 s.
- **Stricter S2 acceptance (Phase 7 audit):** with each flow's spine measured, `final7b/S2_run2` had no flow on the surviving spine and no longer counts as a valid S2 run (`results/fabric/audit_reanalysis.json`).
- **Restriction timing:** the reported restrict times are REST-call durations. Measured separately in one live run: present in OVS after 1.99 s, effect on traffic after 2.2 s, ONOS confirmation after 8.7 s.
- **Boundary scenarios (n=1 each):** B4 and B5 pass; B8 fails its planned uplink-balance criterion (0.375 > 0.2); B7a: a link failing while the app cannot reach ONOS stays unrepaired until 10 s after REST returns, and flows on it deliver nothing meanwhile (44 s in the run). See `docs/RESULTS_PARTS_2_3.md` §6b.

## Repository structure

```text
SDN-Adaptive-Congestion-Control/
├── app/
│   ├── controller_app.py    # Closed-loop decision logic and event logging
│   ├── monitor.py           # ONOS statistics and utilization
│   ├── onos_ctl.py          # ONOS REST flow/meter actions
│   ├── analyze.py           # Experimental aggregation and figures (Part 1)
│   ├── fabric_app.py        # Parts 2-3 controller loop (repair, protection, reroute, integrity)
│   ├── fabric_ctl.py        # Proactive ECMP forwarding (SELECT groups) and bucket repair
│   ├── telemetry.py         # Per-port rates from ONOS (24 fabric ports)
│   ├── protect.py           # Class-based meter protection (DSCP EF exempt)
│   ├── elephants.py         # Hedera-inspired elephant reroute
│   ├── analyze_fabric.py    # Parts 2-3 aggregation and figures
│   ├── meter_registry.py    # Which REST meters are ours (cleanup never deletes others)
│   └── reanalyze_audit.py   # Phase 7 audit: stricter S2 check and S3 enforcement timing on recorded data
├── topology/
│   ├── network.py           # Three-switch/five-host Mininet topology
│   ├── experiment.py        # Repeatable traffic experiments (Part 1)
│   ├── run_suite.py         # Part 1 validated suite
│   ├── fabric_config.py     # Fabric single source of truth (switches, hosts, ports, rates, classes)
│   ├── fabric.py            # Fabric topology (+ --check)
│   ├── phase{2,3,4,5}_check.py  # Per-feature acceptance checks
│   ├── run_fabric_suite.py  # Parts 2-3 validated suite (S1, S2, S3)
│   ├── b7b_check.py         # ONOS stop/start boundary test
│   └── boundary_check.py    # Boundary tests B4, B5, B8, B7a (each run once)
├── tests/                  # Offline unit tests (no ONOS or Mininet needed)
├── docs/
│   ├── RESULTS_PARTS_2_3.md # Parts 2-3 results write-up
│   ├── TEST_SCENARIOS.md    # All test scenarios: pass, fail -> fixed, limits, not tested
│   ├── DEMO.md              # Live-demonstration runbook
│   ├── PARTS_2_3_ANALYSIS.md  # Parts 2-3 design analysis
│   └── REFERENCES.md        # Verified references and evidence entries
├── results/                # Recorded experimental outputs and summaries
├── dashboard/              # Optional React visualization companion
│   ├── frontend/           # Vite + React + Tailwind CSS
│   └── tools/              # Recorded-data preparation and verification
├── .gitignore
└── README.md
```

`dashboard/` is included in this layout **only when committed to the repository**. The locally installed ONOS distribution and `node_modules/` are not part of the source repository. There may be additional files in the working tree. Local AI-assistant files (`.claude/`, `CLAUDE.md`, `AGENTS.md`, editor-assistant configs and the session handoff `PROJECT_CONTEXT.md`) are excluded by `.gitignore` and are not part of the project.

## Requirements

- Ubuntu 24.04 (project development environment)
- Python 3, Mininet, Open vSwitch, `iperf3`
- ONOS 2.7.0 with OpenFlow, host provider, LLDP provider, and reactive-forwarding applications
- OpenJDK 11 for the existing ONOS installation
- Node.js and npm **only** for the optional dashboard

ONOS is expected to be installed separately at `~/dcn-project/controller/onos-2.7.0`. The repository does not bundle the controller.

## Running the SDN testbed

The commands below reflect the project's established Ubuntu setup. Execute each set in the terminal indicated.

**Terminal 1 — Start ONOS**

```bash
export JAVA_HOME=/usr/lib/jvm/java-11-openjdk-amd64
export JAVA_TOOL_OPTIONS="-Djdk.util.zip.disableZip64ExtraFieldValidation=true"
cd ~/dcn-project/controller/onos-2.7.0
./bin/onos-service start
```

**Terminal 2 — ONOS CLI**

```bash
ssh -o HostKeyAlgorithms=+ssh-rsa -p 8101 onos@localhost
```

At the `onos@root >` prompt, check or activate the required apps:

```text
apps -s -a
app activate org.onosproject.openflow
app activate org.onosproject.hostprovider
app activate org.onosproject.lldpprovider
app activate org.onosproject.fwd
app activate org.onosproject.gui
```

**Required statistics polling (2 s).** ONOS polls port and flow statistics every 5 s by default. All recorded results used **2 s**, and detection time depends on it. Set it once; ONOS persists it in its local `data/` directory, so redo it after a fresh install or a wiped `data/`:

```text
cfg set org.onosproject.provider.of.device.impl.OpenFlowDeviceProvider portStatsPollFrequency 2
cfg set org.onosproject.provider.of.flow.impl.OpenFlowRuleProvider flowPollFrequency 2
cfg get org.onosproject.provider.of.device.impl.OpenFlowDeviceProvider
cfg get org.onosproject.provider.of.flow.impl.OpenFlowRuleProvider
```

(The recorded setup also had `adaptiveFlowSampling=false`, the ONOS default.) The controller log's `t_epoch` spacing should be about 2 s; spacing of about 5 s means the setting is missing.

Use the ONOS CLI only for the above ONOS commands, **not** for Linux commands. If applications are already active, leave them active. On the original testbed, the host, LLDP, and forwarding providers occasionally required reactivation after the Mininet topology started.

**Terminal 3 — Launch the Mininet topology**

```bash
cd ~/dcn-project/topology
sudo mn -c
sudo python3 network.py
```

At `mininet>`, check connectivity:

```text
nodes
net
links
pingall
```

The ONOS topology GUI (when enabled) is at `http://localhost:8181/onos/ui/`. You can also inspect `devices`, `hosts`, `links`, and `flows` in the ONOS CLI.

**Separate Linux terminal — Start the congestion-control application**

```bash
cd ~/dcn-project
python3 app/controller_app.py
```

The application communicates with the already-running ONOS controller through its REST API. Do not run competing instances of the control loop or the experiment topology simultaneously unless the experiment instructions explicitly require it.

### Running experiments

Experiments are managed by `topology/experiment.py`. Each run starts its own Mininet network, so **do not run `network.py` at the same time**. A run lasts 60 s: h2 ping (0.2 s) and 1 Mbps UDP throughout, with bulk TCP from h1 and h3 between 10 s and 40 s.

**Procedure (one run):**

1. ONOS is running with the apps above and 2 s statistics polling.
2. No other Mininet is running. If a previous run crashed, clean up with `sudo mn -c`.
3. **B (no control):** make sure `controller_app.py` is **not** running. **C (control):** start it in its own terminal (`python3 app/controller_app.py`) and wait until it prints readings.
4. Run the experiment with a **new** name:

   ```bash
   cd ~/dcn-project/topology
   sudo python3 experiment.py C_run4
   ```

5. Check the last line it prints: `controller log rows during run: N`. N must be **0 for B** and **> 0 for C**, and C should list `RESTRICT_APPLIED` and `RESTORE_APPLIED` in `results/NAME/meta.json`. Otherwise the run is mislabeled and should be discarded.
6. Wait about 15 s between runs so the controller's cooldown has expired and its state is NORMAL.

**What is recorded:**

- `experiment.py` refuses to overwrite an existing `results/NAME`. Pass `--force` only to deliberately replace a run.
- `meta.json` stores the run parameters plus the controller events seen during the run.
- If the controller was running, the run's slice of the controller log is saved as `results/NAME/controller_log.csv`.
- `controller_app.py` **appends** to `results/controller_log.csv` and never truncates it, so restarting it cannot erase earlier runs. `analyze.py` uses the per-run slices, the appended log and the older `C_controller_log.csv`.
- `analyze.py` aggregates directories named `B_runN` and `C_runN`, and summarizes `A_runN` (baseline) and `G_runN` (offered-load guard) runs.

**Full set, unattended (about 23 min):**

```bash
cd ~/dcn-project/topology && sudo python3 run_suite.py final
```

Then, as your normal user:

```bash
cd ~/dcn-project && python3 app/analyze.py final
```

`run_suite.py` does the following:
- runs A×3, then B×5 and C×5 interleaved (B1, C1, B2, …), then G×2 (bulk from h1 only, with `--bulk-hosts h1`);
- starts and stops the controller itself for C and G runs;
- checks each run's `meta.json` and lists invalid runs in `results/final/suite_log.json`;
- gives the files back to your user account at the end.

It refuses to start if ONOS is unreachable, if Mininet or the controller is already running, or if any run directory already exists.

Aggregate outputs using:

```bash
cd ~/dcn-project
python3 app/analyze.py
```

Run commands and scenario timing may need to be adapted to your local file layout and installed versions. Review console output and generated files before citing measurements.

### Running the Parts 2–3 fabric

The fabric needs ONOS with 2 s polling, as above, but **with `org.onosproject.fwd` deactivated**, because our app installs all forwarding. Part 1 needs `fwd` **active**, so switch it back afterwards.

```bash
curl -s -u onos:rocks -X DELETE http://127.0.0.1:8181/onos/v1/applications/org.onosproject.fwd/active
```

Interactive fabric, with the controller loop in a second terminal:

```bash
cd ~/dcn-project && sudo python3 topology/fabric.py --static-arp
```

```bash
cd ~/dcn-project && python3 app/fabric_app.py
```

Validated experiment suite (about 20 min, unattended), the ONOS-restart test (you stop and start ONOS in another terminal), then the analysis:

```bash
cd ~/dcn-project && sudo python3 topology/run_fabric_suite.py NEWSET
```

```bash
cd ~/dcn-project && sudo python3 topology/b7b_check.py NEWSET --runs 1
```

```bash
cd ~/dcn-project && python3 app/analyze_fabric.py NEWSET
```

Turn `fwd` back on before any Part 1 run:

```bash
curl -s -u onos:rocks -X POST http://127.0.0.1:8181/onos/v1/applications/org.onosproject.fwd/active
```

## SDN Control Center — React dashboard

The optional React dashboard is a local interactive companion for **understanding and demonstrating** this project. It has two sections:

| Section | Page | Purpose |
| --- | --- | --- |
| **Fabric · Parts 2–3** | **Fabric Overview** | The six controller functions (ECMP, telemetry, link repair, meter protection, elephant reroute, restart recovery), specifications, headline results |
| | **Leaf-Spine Topology** | Clickable 2-spine / 4-leaf diagram with illustrative ECMP, collision, reroute, link-failure and incast scenarios |
| | **Fabric Results** | Recorded S1, S2 (before/after the Phase 7b fix), S3, B7b and boundary-test results with per-run charts |
| **Part 1 · Baseline** | **Overview**, **Network Topology**, **Task 1**, **Task 2**, **Experiments & Results** | The original 3-switch project: architecture, guided setup, simulated controller, replay of `results/final/` |

**Important:** It has **no Live Lab backend**. The topology diagrams and the Part 1 Task 2 controller are educational illustrations; the results pages use snapshots derived from the recorded experiments.

### Online version (GitHub Pages)

The dashboard is published at **https://mrkumli.github.io/SDN-Adaptive-Congestion-Control/**. The workflow `.github/workflows/deploy-dashboard.yml` builds `dashboard/frontend` and deploys it on every push to `main` that changes the dashboard (or by hand from the Actions tab). One-time setup: in the repository's **Settings → Pages**, set **Source** to **GitHub Actions**. After new experiments, rebuild the data files (below), commit them, and push; the site updates itself.

### Start the dashboard

```bash
cd ~/dcn-project/dashboard/frontend
npm install
npm run dev
```

Open the local address Vite prints, normally `http://localhost:5173/`.

The dashboard can be explored **without starting ONOS or Mininet**. The Part 1 results page replays `results/final/`; the fabric pages use `results/fabric/final/`, `results/fabric/final7b/` and the boundary logs. To rebuild the data snapshots from the recorded results (read-only) and cross-check them against the raw files:

```bash
cd ~/dcn-project
python3 dashboard/tools/build_data.py
python3 dashboard/tools/verify_data.py
python3 dashboard/tools/build_fabric_data.py
python3 dashboard/tools/verify_fabric_data.py
```

Then refresh the browser. Keep `node_modules/`, `dist/`, credentials, and machine-specific environment files out of Git.

## Academic context

The work was developed for the **Data Communication and Networking course, Fall 2026**, as a two-stage SDN assignment: (1) environment/controller integration and topology discovery, followed by (2) controller-driven application, experiments, and evaluation.

### References

1. N. McKeown et al., “OpenFlow: Enabling Innovation in Campus Networks,” *ACM SIGCOMM CCR*, 2008. DOI: `10.1145/1355734.1355746`.
2. P. Berde et al., “ONOS: Towards an Open, Distributed SDN OS,” *ACM HotSDN*, 2014. DOI: `10.1145/2620728.2620744`.
3. M. Al-Fares et al., “Hedera: Dynamic Flow Scheduling for Data Center Networks,” *USENIX NSDI*, 2010.
4. J. Gettys and K. Nichols, “Bufferbloat: Dark Buffers in the Internet,” *ACM Queue*, 2011. DOI: `10.1145/2063166.2071893`.

Parts 2–3 references (Alibaba HPN, Meta RoCE, Rail-only, Ethereal, STrack, Goteti et al.), with what each can and cannot support, are in [`docs/REFERENCES.md`](docs/REFERENCES.md).

## Status

**Part 1:** SDN implementation, controlled experiments, final report, presentation and local interactive dashboard completed.

**Parts 2–3 (2026-12-01):** fabric, ECMP, telemetry, link-failure repair, meter protection, elephant reroute and ONOS-restart recovery are implemented and validated (S1, S2, S3 × 3, and B7b). See [`docs/RESULTS_PARTS_2_3.md`](docs/RESULTS_PARTS_2_3.md); scope and boundaries in [`docs/TEST_SCENARIOS.md`](docs/TEST_SCENARIOS.md). The dashboard covers both parts: the fabric section replays `results/fabric/final/` and `final7b/`, and the Part 1 section replays `results/final/`.

**Not complete (Phase 7 audit, 2026-12-01):** the audit's code fixes were exercised live once (phase4_check ×2, suite `audit1`, boundary runs; all n=1). Still open: the FAILED and pending-timeout repair paths and foreign-meter protection are shown only in unit tests; no presentation slides. See [`docs/TEST_SCENARIOS.md`](docs/TEST_SCENARIOS.md) §4–5.

The dashboard is optional and is not required to operate the SDN controller.
