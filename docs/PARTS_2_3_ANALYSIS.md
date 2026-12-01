# Parts 2–3 proposal: technical assessment and plan

- **Reviewed document:** "SDN Project: Parts 2–3 Audit and Rail-Optimized Topology Plan" (2026-11-30, 4 pp.).
- **Status:** analysis only. Nothing in this document is implemented. Citations [Rn]/[Pn]/[Dn] refer to `docs/REFERENCES.md`.
- **Labels used:**
  - **[Pub]**: established by published research.
  - **[Doc]**: official documentation or source code.
  - **[Ours]**: our design decision.
  - **[Sim]**: simplification for Mininet.
  - **[Obs]**: measured in this project.
  - **[Hyp]**: expected, not yet tested.

---

## 1. Executive summary

The proposal is **sound in direction and appropriate in scope, but needs corrections and simplifications before it is built.**

**What is sound:**
- A 2-spine / 4-leaf fabric gives the controller real path choices.
- The test list adds the failure and boundary cases the project currently lacks.
- The research motivation is real. ECMP hash collisions on low-entropy AI-training traffic are documented by HPN [P1], Meta [P2] and STrack [P5].

**Corrections the proposal needs:**
- The design keeps spines, so it is **rail-optimized, not Rail-only** [P3]. Rail-only only justifies leaving cross-rail traffic out of the experiments.
- HPN was in production for "more than eight months", not "more than a year" [P1].
- Goteti's "ONOS multipath" was a custom Intent-based app on 1 Gbps links, not ONOS-native ECMP [P6].
- "Checkpoint" traffic is bulk traffic. It is not a good example of a latency-sensitive flow.
- Two of the "boundary tests that already work" do not work on the current code: there is no 4th sender host, and h2 sending bulk traffic is not caught.

**The most important design constraint (the PDF misses it):**
- Our controller is Python over REST. It **never sees packets** (no packet-in), so it cannot learn flows reactively.
- So every flow-level feature must rely on known traffic classes and counters, or we must write a Java ONOS app. That is out of scope.
- This shapes how elephant detection and path inference have to work (§5.3).

**The second most important point:** ONOS `fwd` gives **no ECMP**; it always takes the first shortest path [D1]. To have ECMP and controlled rerouting, our app must **own forwarding proactively**:
- static ARP;
- per-leaf SELECT groups;
- `fwd` deactivated.

**Biggest technical risk:** whether ONOS 2.7's REST API plus its OVS driver correctly install SELECT groups, and groups combined with meters [D3]. This is a short Phase 0 spike that must come first. **Resolved by the Phase 0b spike (2026-11-30, §7.1):** both work. Two design changes follow: there is no data-plane liveness for SELECT buckets, and our flows are purged after an ONOS restart.

**Recommendation in brief:**
- **Implement:**
  - the fabric;
  - proactive ECMP with SELECT groups;
  - dynamic telemetry;
  - meter protection carried over to the new fabric;
  - link-failure handling.
- **Simplify:** elephant rerouting, into a Hedera-*inspired* first-fit over 2 paths with predefined traffic classes.
- **Exclude:** LEO / Starlink.
- **Keep the existing 3-switch work** as Part 1 / baseline evidence. Finish its clean re-run (roadmap step 3) before migrating.

---

## 2. Existing project vs. proposal

Verified against the code and the 2026-11-30 live check.

| Capability | State | PDF claim correct? |
|---|---|---|
| Mininet 3-switch / 5-host topology, OF1.3 | Implemented and verified live | ✓ |
| ONOS integration, topology discovery | ONOS **does** discover devices, links and hosts. Verified live: 3 devices, 2 links, 5 hosts. **Our app does not use it.** | Partly: "no topology discovery" is true only of our app |
| Port-statistics monitoring | Implemented and verified. Hard-coded s1 port 4. | ✓ |
| Congestion detection / recovery state machine | Implemented and verified (logs). The offered-load guard has never been exercised. | ✓ |
| Meter install/remove | Implemented and verified live (ADDED ≤ 1.28 s). Hard-coded h1/h3 and s1. | ✓ |
| REST failure handling | Implemented in step 2. Failure paths verified with mocks only. | PDF predates step 2 |
| Routing / path control, groups, queues | **Missing** | ✓ |
| Link-failure handling | **Missing** in our app | ✓ |
| Experiments | 1 scenario (B vs C ×3). A has 1 old run. D is only the post window. | ✓ |
| Dev/demo result directories | `A_baseline`, `B_congestion`, `B_nocontrol`, `C_control` (old format), `C_demo` (not analyzed), `demo_C` (actually uncontrolled) | ✓ |
| Dashboard tied to the 5-host chain | ✓ `route()` in `Topology.jsx` hard-codes `[src,'s1','s2','s3',dst]` | ✓ |

**PDF's "boundary tests that already work", checked:**
- **Short burst: works by design.** Detection needs 3 readings of ~2 s each, about 6–7.5 s [Obs].
- **Stop ONOS mid-run:** handled since step 2. Only mock-tested.
- **4th bulk sender:** *does not work.* The topology has only 3 sender hosts, so it needs a topology change.
- **h2 sending bulk:** correctly identified as *not caught*. Detection fires, but metering h1 and h3 does not relieve h2's own load. This is a real limitation of hard-coded hosts, and a good boundary test.

---

## 3. Research validation (summary)

Full details, locations and the "do not claim" column are in `docs/REFERENCES.md`.

| Source | Verified | Supports | Caveat |
|---|---|---|---|
| Alibaba HPN [P1] | ✓ | Low-entropy, bursty LLM traffic gives ECMP hash polarization. Dual-ToR for ToR failures. Rail-optimized tier 1. +14.9% throughput. | "More than 8 months", not "a year". Dual-ToR/plane is not reproduced by us. |
| Meta RoCE [P2] | ✓ title/DOI; claims via Meta blog | ECMP poor on low entropy; path pinning fragile; E-ECMP/QP scaling up to +40% | Full author list and sections unverified |
| Rail-only [P3] | ✓ | Rail definition; sparse traffic; no spines; cross-rail via NVLink | Venue (HotI) unverified. Our design keeps spines. |
| Ethereal [P4] | ✓ | Per-flow (single-path) placement can near packet spraying | Simulation only; supports per-flow pinning in general, not OpenFlow |
| STrack [P5] | ✓ | The ECMP collision claim is in the paper text | — |
| Goteti [P6] | ✓ | ONOS + Mininet OF1.3 fat-tree multipath is workable | Custom app, 1 Gbps, no congestion control |
| Hedera [R3] | ✓ | Detect → estimate → place → install; 10% threshold; first fit | We implement a simplified subset |
| Starlink [P7] | ✓ | — | "9,000 satellites" unverified. Excluded. |
| LEO survey | ✗ (no link target) | — | Do not cite |

**Translation limits** (state these in the report):
- We have no RoCE, PFC, ECN, NVLink or 400G.
- Elephants are TCP iperf3 flows, and the scale is 10 Mbps.
- ECMP is OVS software hashing, not a switch ASIC.
- There are 2 paths, not hundreds.

**Correct wording:**
- "rail-optimized leaf-spine fabric inspired by [P1–P3]";
- "Hedera-inspired elephant rerouting [R3]".

---

## 4. Topology design review

### 4.1 Is the PDF's structure correct?

Mostly. Two clarifications:

1. **2 pods × 2 servers × 2 rails = 8 NIC endpoints. Each Mininet host is one GPU/NIC, not a server.**
   - With 4 leaves, the only consistent mapping is **leaf = (pod, rail)**. Each leaf connects the two servers of one pod on one rail.
   - The PDF's "hosts on the same rail attach to the same leaf" therefore holds *within a pod*.
2. **Spines remain**, so the design is rail-optimized [P3 §III].
   - The Rail-only idea is used **only** for the traffic matrix: cross-rail traffic is assumed to go over NVLink inside the server, which we do not model, so we don't generate it [Sim].
   - Cross-rail traffic is still routable through the spines.

### 4.2 Proposed specification [Ours]

| Switch | DPID | Role | Ports |
|---|---|---|---|
| sp1, sp2 | of:…0101, of:…0102 | spine | p1→lf1, p2→lf2, p3→lf3, p4→lf4 |
| lf1 | of:…0201 | pod1 / rail1 | p1→h1, p2→h2, p3→sp1, p4→sp2 |
| lf2 | of:…0202 | pod1 / rail2 | p1→h3, p2→h4, p3→sp1, p4→sp2 |
| lf3 | of:…0203 | pod2 / rail1 | p1→h5, p2→h6, p3→sp1, p4→sp2 |
| lf4 | of:…0204 | pod2 / rail2 | p1→h7, p2→h8, p3→sp1, p4→sp2 |

| Host | IP/MAC | Pod / server / rail | Leaf |
|---|---|---|---|
| h1 / h2 | 10.0.0.1 / .2 | p1 / A,B / r1 | lf1 |
| h3 / h4 | .3 / .4 | p1 / A,B / r2 | lf2 |
| h5 / h6 | .5 / .6 | p2 / A,B / r1 | lf3 |
| h7 / h8 | .7 / .8 | p2 / A,B / r2 | lf4 |

"Server p1-A" is {h1, h3}; NVLink between them is conceptual only.

- **Links:**
  - 8 host↔leaf access links and 8 leaf↔spine uplinks: 16 physical links.
  - ONOS sees **16 directed infrastructure links**, the 8 uplinks in both directions. Telemetry therefore watches 16 TX counters.
- **Ports:** pinned explicitly with `addLink(port1=, port2=)` so they are deterministic. The code must still **discover** them from ONOS `/links` and must not hard-code them.
- **Bandwidth (recommended):**
  - uplinks **10 Mbps / 2 ms** (RTT across the fabric ≈ 8 ms);
  - access links **10 Mbps**, which makes the fabric 1:1 non-blocking like production backends [P2: "non-blocking"].
  - Effect: two elephants that collide on one uplink get ~5 Mbps each; after a reroute, ~10 each. That is a clean, measurable 2× effect [Hyp].
  - Alternative: 100 Mbps access (10:1 oversubscribed). It is less faithful, and every elephant saturates any uplink.
- **Queues:** set `max_queue_size` explicitly (e.g. 100 packets) and document it. The old topology's deep default queue caused the 1.4 s bufferbloat RTT [R4]. *Decision needed* (§11).
- **Expected paths:**
  - same rail, same pod (h1↔h2): leaf-local, no spine;
  - same rail, cross pod (h1↔h5/h6, h3↔h7/h8): lf → {sp1 | sp2} → lf. These are the **two equal-cost paths** and the only traffic the experiments use;
  - cross rail: excluded from the traffic matrix.

### 4.3 Forwarding and discovery

ONOS `fwd` is loop-safe on a looped fabric:
- It floods only from broadcast points and blocks copies that arrive on non-tree infrastructure ports [D1]. The cost is extra packet-ins, not loops.
- **But it gives no ECMP:** it takes the first path in the set [D1].

**Recommended [Ours]:**
- Deactivate `org.onosproject.fwd`. Keep `openflow`, `lldpprovider` and `hostprovider`.
- Use `net.staticArp()` in Mininet so there is **no ARP flooding at all**.
- Install IPv4 rules proactively:
  - **Leaf:** destination = local host → host port. Destination = remote leaf → SELECT group G(leaf, destination leaf) with buckets {output uplink-sp1, output uplink-sp2}. That is 3 groups per leaf, 12 in total.
  - **Spine:** destination host /32 → down-port to that host's leaf.
- Leaves send up only and spines send down only, so the routing is **loop-free by construction**.

Phase 1 still tests `fwd` on the fabric first (pingall), as the PDF asks. That gives an early, independent check that ARP and flooding are safe.

### 4.4 Ambiguities to resolve

- Access bandwidth: 10 vs 100 Mbps.
- Queue size.
- Whether to keep `fwd` for a "no ECMP" baseline: yes, as baseline E0 — it is the single-path reference.
- Whether to keep the old topology: yes.

---

## 5. Part 2 feature analysis

### 5.1 ECMP with SELECT groups

- **How it works:** an OF1.3 SELECT group runs one bucket per packet. OVS ≥ 2.10 defaults to `dp_hash`, a symmetric L3/L4 5-tuple hash, so the choice is per flow and does not reorder packets within a TCP flow [D2]. ICMP has no ports, so a given host pair always pings over one path.
- **ONOS support:** the REST API has group endpoints [D3]. SELECT groups and a METER + GROUP instruction pair on one flow both install and work on our ONOS 2.7 / OVS 3.3.9 [Obs, §7.1 T1–T2].
- **Fallback if groups fail:** destination-based static split (e.g. h5 via sp1, h6 via sp2), installed as plain flows. It is deterministic, but it is "static multipath", not ECMP.
- **Approach:** REST from Python, extending `onos_ctl.py`. No Java app.
- **Loops:** none, given the up/down rules (§4.3).
- **Reproducibility problem:** a hash collision happens with probability 1/2 for two flows [Hyp].
  - Measure the collision frequency over ≥ 20 short trials with random source ports. This *demonstrates* the [P1/P2/P5] motivation in miniature [Obs, later].
  - For the reroute scenario, **induce** the collision: either pin both elephants to sp1, or pick iperf3 `--cport` values known to collide. Say so openly in the report.
- **Interaction with meters:** a flow's instructions become Meter → Apply(group or output). The meter runs before the path choice.

### 5.2 Per-uplink telemetry

- **Discovery:** `GET /links` → (src device, src port) → (dst device, dst port) for the 16 directed links. Refresh every cycle; a link missing from the list is treated as DOWN.
- **Statistics:** one `GET /statistics/ports` per cycle covers all devices. Reuse `Monitor`'s logic per (device, port): byte delta over the switch's own duration delta; skip on duration ≤ previous or on byte decrease (reset).
- **Capacity:** ONOS reports a veth's port speed, not the tc limit. Capacity must come from a shared config file, `topology/fabric_config.py`, which is the **single source of truth** for bandwidths, roles and traffic classes.
- **Rate:** 2 s, as already configured [D4]. That is 3 REST calls per cycle (`/links`, `/statistics/ports`, `/flows/application/<app>`). Negligible load.
- **Compatibility:** run the existing hi/lo/cooldown state machine **per directed uplink**, unchanged. The only change is that its input comes from a dict instead of one hard-coded port.

### 5.3 Elephant detection and Hedera-style rerouting

- **What counts as an elephant:** following Hedera's rule of 10% of NIC capacity, a flow above **1 Mbps** with 10 Mbps NICs [R3, Sim]. The protected 1 Mbps stream sits on that boundary, so it must be **excluded by its traffic class**, not by its rate.
- **Constraint:** without packet-in, the controller cannot discover new 5-tuples.
  - **Solution [Ours]:** proactive **per-flow-class counting rules** at the source leaf. They match (src IP, dst IP, TCP dst port) for the elephant port range, e.g. 5201–5210, and their action is the same SELECT group.
  - ONOS flow statistics then give per-class rates [D4: flowPollFrequency 2].
- **Path association:** group bucket counters are aggregated, so they can't say which flow took which bucket.
  - **Solution:** matching counting rules on **both spines**. Whichever spine's counter grows is the elephant's path.
  - This adds 2 rules per elephant class per spine. Trivial at this scale.
- **Collision detection:** an uplink over HIGH for N readings, carrying ≥ 2 elephants, while the sibling uplink has headroom.
- **Placement:** first fit, in miniature [R3]. Move one elephant (the newest, or the smallest ID) to the first uplink whose residual capacity ≥ its assumed demand.
  - **Demand = NIC rate** [Sim]. This replaces Hedera's natural-demand estimator.
- **Install:** one higher-priority rule for that flow class at the source leaf, with output = the chosen uplink. A single rule replacement, so only brief reordering. No loops, because spines route by destination.
- **Anti-flapping:**
  - reuse the cooldown, with a per-flow minimum dwell of 15 s;
  - never move a flow back while its pinned path is healthy;
  - remove the pin only when the flow's counter stops growing (flow ended).
- **Honest wording:** "Hedera-inspired: detect at the edge, threshold at 10% of NIC, first-fit placement, installed by the controller." **Not** Hedera: no demand estimation, no simulated annealing, no fat-tree scale, and elephants come from predefined classes.

### 5.4 Link failure

- **How failures show up:** `link lf1 sp1 down` in Mininet takes both veths down. OVS sends a port-status message, and ONOS removes the link quickly [Hyp: < 1 s; to measure].
- **What ONOS already does:**
  - link detection, the `/links` view, and `/paths`;
  - `fwd`'s `fixBlackhole` repairs only `fwd`'s own flows [D1], so it is irrelevant once `fwd` is off.
- **Data-plane fast path:** OVS supports `watch_port` liveness [D2]. ~~If our SELECT buckets carry `watch_port`, failover needs no controller.~~ **Not available via REST** [Obs, §7.1 T3]: the ONOS 2.7 REST codec drops `watchPort` on SELECT buckets, OVS holds the buckets without `watch_port`, and flows were lost while the link was down. Failover is therefore the controller path below. A FAILOVER group remains untested.
- **Controller path:** on DOWN in telemetry:
  1. remove the dead bucket from every G(·, destination) that uses it;
  2. re-pin any elephants on it.

  Expected recovery is 1–2 polling periods, about 2–4 s [Hyp].
- **Spine down-link failure** (e.g. sp1→lf3): only groups toward lf3 lose their sp1 bucket. This is why groups are **per destination leaf**.
- **Multiple failures:**
  - lf1 losing both uplinks is a true partition. The controller logs NO_PATH, traffic is lost, and nothing crashes.
  - lf1-sp1 plus sp2-lf3 is also a "no 2-hop path" case for lf1→lf3, even though a 4-hop valley path exists. We deliberately do not use valley paths [Ours], as is standard for leaf-spine.

### 5.5 Keeping and extending meter protection

**As implemented (Phase 5, 2026-11-30):** the protected port is the destination host's port, not an uplink. With 10 Mbps access links and uplinks the fabric is 1:1, so an uplink only overloads through an ECMP collision, which rerouting fixes. Incast toward one host is the congestion a meter must handle. The restriction runs on the same-rail source leaf: EF traffic is sent unmetered, and all other traffic toward that host goes through METER + GROUP. Results: [`RESULTS_PARTS_2_3.md`](RESULTS_PARTS_2_3.md) §5.

- **Protected class:** a small latency-sensitive "heartbeat / parameter-sync" stream: ping plus 1 Mbps UDP. **Not "checkpoint"**, which is bulk.
  - Identify it by **DSCP EF** (sender sets `--tos` / `ping -Q`) or by UDP port, instead of hard-coded IPs. This also fixes the "h2 sends bulk" gap.
- **Placement:** at the **source leaf ingress**, per elephant class. This is the same as today's s1 meters, generalized: instructions = METER + (GROUP | pinned OUTPUT).
- **Policy [Ours], reroute first, rate-limit second:**
  - if an uplink is congested and an elephant can move, move it;
  - if no path has headroom (e.g. 3 elephants on 2 uplinks), meter the elephants that share the protected flow's uplink.
- **Recovery:** the existing LOW × 5 rule, cooldown and offered-load guard, applied per uplink.

---

## 6. Part 3 experiment analysis

**Common setup:**
- `topology/experiment_fabric.py` (new; the old `experiment.py` stays) runs named scenario configs and saves per-run directories and `meta.json`.
- Every run applies the step 1 rules: no overwrite, controller-log slices, B/C validity checks.
- Pass/fail is judged **per run**. Results are reported as mean ± sd plus a table of all runs.
- **Runs:** success scenarios 5 each; boundary scenarios 3 each; ECMP collision frequency 20 short trials.

| # | Objective | Initial state / traffic | Controller behaviour | Expected [Hyp] | Metrics | Pass criteria | Failure modes |
|---|---|---|---|---|---|---|---|
| S1 | Collision → reroute | ECMP on. h1→h5 and h2→h6 TCP (lf1→lf3), **collision induced** on sp1, 60 s | Detects lf1-sp1 > 80% × 3 with 2 elephants; moves one to sp2 | Per-flow throughput ~5 → ~10 Mbps; both uplinks loaded | Per-flow iperf3, per-uplink utilization, event times | 1 REROUTE per run; post-reroute each flow ≥ 8 Mbps; no flow moved twice | Path inference wrong; no headroom detected; TCP not ramping up |
| S1b | Motivation: hash collisions | 2 flows, random `--cport`, 10 s × 20 | none (ECMP only) | ~50% collide | Spine counters | Report the observed fraction with its CI | dp_hash not used |
| S2 | Single link failure | 2 elephants + protected flow; at t=30 s `link lf1 sp1 down` | Prunes the bucket, re-pins | Traffic continues on sp2; brief loss | Outage duration (ping gap, iperf3 intervals), time to reroute | Outage ≤ 5 s (controller path) or ≤ 1 s (liveness); no permanent loss | ONOS slow to remove link; group mod fails |
| S3 | Protected flow during congestion | ECMP; elephants + protected flow sharing an uplink, no free path | Meters after LOW headroom | Protected RTT ≈ baseline; UDP loss ≈ 0 | RTT avg/p95, jitter, loss, elephant throughput | Protected RTT ≤ 2× idle RTT in steady window; compare with no-control run | Meter on wrong class |
| B4 | 3+ elephants on 2 uplinks | 3 elephants lf1→lf3 (planned: 30 Mbps demand, 20 capacity. **Phase 7 audit:** not achievable, since lf1's two 10 Mbps NICs cap its demand at its 20 Mbps uplink capacity; `boundary_check.py` B4 tests stability and NO_HEADROOM instead. Run once: pass, see RESULTS §6b) | Reroute cannot fix it; meters protect the protected flow | Aggregate ≈ 20 Mbps; congestion persists | Aggregate throughput, utilization, events | No oscillation (≤ 1 move per flow); utilization stays > 80% | Flapping |
| B5 | Short burst (script `boundary_check.py`; run once: pass) | Bursts of 2, 4, 6, 8 s | No reaction below about 6 s | 0 events for 2–4 s | Events vs burst length | 0 events for bursts < 2 polls × 2 s | Polling aliasing |
| B6 | Partition | `link lf1 sp1 down` + `link lf1 sp2 down` | Logs NO_PATH; no crash; restores on link-up | 100% loss lf1→remote; recovers after | Loss, controller log | No crash; correct NO_PATH; recovery ≤ 5 s after link-up | Exceptions; stale groups |
| B7a | REST outage (script `boundary_check.py`; v2 run once: pass; unrepaired link blackholes its flows until 10 s after REST returns) | Block TCP 8181 (iptables, user runs) mid-run | No new decisions; logs failures | Forwarding continues (permanent rules) | iperf3 continuity, log | Zero data-plane disruption; no decisions while blocked | Controller crash |
| B7b | ONOS stop | `onos-service stop` mid-run | Same as B7a | Flows persist (`purgeOnDisconnection=false`, OVS secure fail mode). **After an ONOS restart, our flows are purged** (`allowExtraneousRules=false`) [D4, Obs §7.1 T4], so the app must re-install them. | Continuity; post-restart state | Traffic continues while ONOS is down; state restored after restart | ONOS purges our flows |
| B8 | Many small flows (script `boundary_check.py`; run once: 0 reroutes, imbalance 0.375 fails) | 16–32 parallel low-rate flows (`-P`, `-b`) | No reroute (below the 1 Mbps elephant threshold) | Uplink imbalance small | Uplink imbalance \|u1−u2\|/(u1+u2) | Imbalance ≤ 0.2; 0 reroutes | Too few flows for hashing to average out |

---

## 7. Feasibility and risk

- **Host resources:** 12 cores and 23 GB RAM [Obs]. Not a constrained laptop VM. 6 OVS switches, 8 hosts and ~10–30 Mbps of iperf3 traffic are trivial. ONOS (JVM) is the largest consumer, and it ran fine at 2 s polling.
- **Scale:**
  - flows ≈ 8 host rules + 12 group rules + ~16 spine rules + a few per elephant class: under 100;
  - groups: 12;
  - meters: ≤ 4.
- **REST load:** about 3 requests per 2 s.
- **Experiment time:** about 25 min per 15-run batch.

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| ONOS 2.7 REST / OVS driver mishandles SELECT groups, or meter + group | ~~Medium~~ **Retired** (§7.1) | High | Phase 0b: both work |
| No data-plane liveness for SELECT buckets (REST drops `watchPort`) | **Certain** (§7.1 T3) | Medium | Controller prunes the dead bucket on LINK_REMOVED; measure the outage in S2 |
| Our flows purged after an ONOS restart; group + meter left orphaned | **Certain** (§7.1 T4) | Medium | On startup: delete our groups/meters, then re-install everything (idempotent) |
| Wrong path inference for elephants | Medium | High | Spine counters; verify against iperf3 rates |
| Flows purged after an ONOS restart | Medium | Medium | Re-install on startup (startup cleanup already exists) |
| ARP/flooding on loops (`fwd` test) | Low [D1] | Medium | Static ARP + proactive rules |
| TCP dynamics at 10 Mbps cloud results | Low | Medium | Tune queue size; 5 runs |
| Scope creep / time | High | High | Strict phase gates; dashboard last |
| The Python REST design rules out reactive per-flow features | Certain | Medium | Stated as a limitation; traffic classes |

---

### 7.1 Phase 0b spike results (2026-11-30)

**Setup:**
- 2-spine / 2-leaf Mininet fabric: sp1 and sp2; lf1 with h1 and h2; lf2 with h3 and h4.
- All links 10 Mbps / 1 ms, `max_queue_size=100`, static ARP, IPv6 off, OVS 3.3.9 with fail-mode `secure`.
- Every rule and group was installed via ONOS 2.7 REST under app `org.onosproject.dcnspike` at priority 40000. `fwd` stayed active but never matched our traffic.
- Return traffic (lf2→lf1) was pinned to sp2.
- The spine a flow took was read from the OVS TX counter of each spine's port toward lf2.

**Evidence:** `results/spike0b/`: `spike0b_log.txt`, `spike0b.json` and the scratch script `spike0b_script.py.txt`. Run `spike0b_run2`; three earlier attempts aborted on a script bug (HTTP 415) and installed nothing.

| # | Test | Result | Verdict |
|---|---|---|---|
| T1 | SELECT group, 2 buckets (`POST /groups/{dev}`); 16 TCP flows h1/h2→h3 with distinct `--cport` | Group created (201) and ADDED within ~1–2 s. OVS: `type=select,bucket=actions=output:3,bucket=actions=output:4`. **Flows split 9 to sp1 and 7 to sp2**, each flow on one spine only, each at ~9.13 Mbps. Bucket counters: 25.6 MB vs 20.3 MB. | **PASS**: per-flow hashing over both buckets |
| T2 | One flow with METER (3 Mbps DROP) + GROUP (SELECT), h2→h3 | Meter 201, flow 200; both ADDED. OVS: `actions=meter:1,group:4097`. Metered flow **2.93 Mbps** ×3 (on both spines); unmetered h1→h3 **9.45** Mbps. Meter band dropped 420 packets. | **PASS**: meter applied before the group |
| T3a | SELECT bucket sent with `watchPort`, lf1–sp1 down | The REST codec ignores `watchPort` for SELECT. The ONOS 2.7 `GroupBucketCodec` calls `createSelectGroupBucket(treatment, weight)` (read from the jar), and OVS shows **no `watch_port`**. With the link down, **8/8** iperf3 tests failed. ONOS removed the link from `/links` (6 directed links left) but **left the group unchanged**. After link-up, 4/4 tests passed again on both spines. | **NO data-plane failover**: the controller must prune the bucket |
| T3b | FAILOVER group with `watchPort` | **Not tested.** `POST` returned 400 "watchGroup member is required in Group": the codec requires both `watchPort` and `watchGroup` for FAILOVER. The flow that pointed at the missing group was **accepted (200) but stayed PENDING_ADD forever**, and that traffic fell back to `fwd`. The ping results for this test are therefore invalid (692 replies to 500 requests, i.e. duplicates under `fwd` on the looped fabric). | **Open** (optional retest) |
| T4 | ONOS stop → start with our rules, group and meter installed | **ONOS down:** OVS kept our flows, group and meter, and dropped ONOS's own ARP/LLDP/BDDP punt rules. Ping h1→h3 had 0% loss, and the metered flow was still **2.88 Mbps** (enforced). **ONOS start:** lf1 was available after 10.4 s. By +25 s, **all our flows were gone from ONOS and from OVS** (`allowExtraneousRules=false`). The **group and meter stayed on the switch and ONOS still listed them as ADDED**, with the original appCookie 0x1001 / appId `rest`. They are orphaned: the h2→h3 flow ran at **9.52 Mbps (unmetered)**. Ping still worked, via `fwd`. The state was unchanged at +77 s. | **Purge confirmed**: the app must re-install on startup |

**Caveats:**
- **T3a, 8/8 failures:** iperf3 opens a control connection and a data connection, and each is hashed separately. A test therefore succeeds only if both land on the live bucket (probability ≈ 1/4 per test). So 8/8 failures is the expected outcome with no liveness. It can't show *which* flows hit the dead bucket. The conclusion (no automatic failover) does not depend on this.
- **REST semantics:** a flow that references a group that doesn't exist is accepted by REST (200) and silently never installed. Our app must check the group state is ADDED before pointing flows at it.
- **Duplicates under `fwd`:** the duplicates seen in T3b (`fwd` on a looped fabric) contradict our [D1] reading that `fwd` is loop-safe. **Phase 1 re-check (normal ARP, hosts learned): 0 duplicate replies over 56 pairs × 3 pings.** So the T3b duplicates are specific to that run's conditions: static ARP, and a destination ONOS had not learned, so `fwd` flooded. They are not general `fwd` behaviour. If `fwd` is used as baseline E0, run it without static ARP.

**Design consequences:**
1. **SELECT-group ECMP is the plan of record.** The static-split fallback is not needed.
2. **METER + GROUP in one flow works**, so meters at the source leaf can coexist with ECMP (§5.5).
3. **Link failure** is handled by the controller only:
   - on LINK_REMOVED, modify the group to drop the bucket;
   - expect an outage of 1–2 poll periods plus REST time;
   - measure it in S2.
   - Optional: retest a FAILOVER group (with `watchGroup`) as a protection scheme; it gives up ECMP for that traffic.
4. **Startup must be idempotent:**
   - delete our app's flows, plus *our* groups and meters (by appCookie / appId);
   - then re-install the full forwarding state.
   - The current `restore()` already deletes the `rest` meters on s1. Generalize it to every device.
5. **While ONOS is down, the data plane keeps forwarding and metering** with our rules (B7b, first half). The second half of B7b (state after restart) is now known: purged, then re-installed by the app.

## 8. Dashboard impact (minimum)

**Files tied to the 5-host chain:**
- `data/topology.js`: NODES/LINKS;
- `Topology.jsx`: `route()` hard-codes s1-s2-s3;
- `sim/controllerSim.js`: s1, h1, h3 constants;
- `Task2.jsx`.

**Minimum change:**
1. A data-driven fabric diagram: 6 switches and 8 hosts, with per-path routes taken from the recorded run (which spine).
2. A results replay of the new scenarios: per-uplink utilization, event markers for REROUTE / LINK_DOWN / METER, per-flow throughput. All from `results.json` built by `build_data.py`.
3. Keep the old 3-switch pages as "Part 1".

**Do not do:**
- extend the JS simulator to multipath;
- connect the dashboard to ONOS live.

Any illustrative view stays labelled SIMULATED. Expected effort: medium. **Last phase only.**

---

## 9. Documentation and citation requirements

- `docs/REFERENCES.md` is the single bibliography and traceability matrix. Update the matrix row when a feature reaches *implemented* and then *validated*.
- **Report rules:**
  - every claim about research cites [Pn]/[Rn] with its location;
  - every claim about our system cites a results directory or log;
  - mark expected outcomes as hypotheses until they are measured.
- **To update later:**
  - README: results table, timings, topology, limitations;
  - dashboard data;
  - report.
- **The PDF's README corrections, checked:**
  - Its 6 "recorded" values match the **current** `summary_table.csv`, from the Nov 8 rerun (verified in the audit).
  - The README values are *not wrong data*. They are the exact means of the Oct 31 dataset, which the rerun overwrote (git `1d6b64f`).
  - **Recommendation:** don't patch the README to the Nov 8 numbers. Replace them with the clean final dataset from roadmap step 3, and cite its directory.

---

## 10. Prioritized roadmap

Difficulty ratings are relative. No hour estimates.

| Phase | Objective | Depends on | Files | Deliverable / acceptance criteria | Difficulty | Refs |
|---|---|---|---|---|---|---|
| **0a** | Finish Part 1: clean re-run (former step 3) | ONOS | `run_suite.py`, `experiment.py`, `analyze.py` | `results/final/` with valid B/C/A/G runs; fixed figures; README numbers replaced | Low | R4 |
| **0b** | De-risking spike — **DONE 2026-11-30 (§7.1)** | ONOS | scratch scripts only | Via REST on a 2-leaf test fabric: (1) SELECT group installs and splits flows; (2) METER + GROUP on one flow; (3) bucket `watch_port` liveness behaviour; (4) state after an ONOS restart. Each result recorded. | Medium (highest risk) | D2, D3, D4, D6 |
| 1 | Fabric topology — **DONE 2026-11-30, PASS** (`results/phase1/`) | 0b | `topology/fabric.py`, `fabric_config.py` | pingall 0% loss with `fwd`; ONOS sees 6 devices, 16 directed links, 8 hosts; flood/ARP behaviour logged | Low | P1–P3, D1 |
| 2 | Proactive ECMP + telemetry — **DONE 2026-11-30, PASS** (`results/phase2/`; collisions 4/5, telemetry 0.0% vs OVS) | 1 | `app/fabric_ctl.py`, `app/telemetry.py` | `fwd` off, static ARP, pingall OK; per-uplink rates within ±10% of iperf3; S1b collision trials | Medium | P1, P2, P5, D2 |
| 3 | Elephant reroute — **DONE 2026-12-01, S1 PASS** (`results/phase3/`; reroute 7.9 s, 4.7→9.55 Mbps per flow) | 2 | `app/elephants.py`, controller loop | S1 passes 5/5; path inference matches spine counters | High | R3, P4 |
| 4 | Link-failure recovery — **DONE 2026-11-30** (`results/phase4/`; repair 0.30 s, outage 1–2 s on the failed spine, B6 recovery 0.06 s) | 2 | `fabric_ctl.py` | S2 and B6 pass; measured outage times | Medium | P1 §4, D2 |
| 5 | Meter protection on the fabric — **DONE 2026-11-30, PASS** (`results/phase5/`; protection per host port, EF-exempt; placement caveat) | 2 (3 recommended) | `onos_ctl.py` generalized, controller | S3 and B4 pass; class-based (DSCP) matching | Medium | R4 |
| 6 | Full Part 3 campaign — **DONE (reduced) 2026-12-01** (`results/fabric/final/`: S1/S2/S3 × 3, 15/15 valid; B7b × 3 via `b7b_reanalysis.json`) | 3–5 | `experiment_fabric.py`, `analyze_fabric.py` | All 8 scenarios, the stated repetitions, figures, pass/fail table | High (time) | — |
| 7 | Docs, report, dashboard | 6 | README, `docs/`, dashboard | Updated documentation and minimal dashboard replay | Medium | all |

**Most time-consuming:** Phase 3 (path inference and anti-flapping) and Phase 6 (number of runs). **Most likely blocker:** Phase 0b.

---

## 11. Open decisions — **decided 2026-11-30**: keep (1); 10 Mbps (2); 100 packets (3); app owns forwarding (4); 0a done (5); deadline < 1 week, reduced roadmap (6)

1. **Keep the old topology** as Part 1 evidence and *add* the fabric, rather than replace it. Recommended: keep.
2. **Access link speed:** 10 Mbps (1:1, recommended) or 100 Mbps.
3. **Queue size:** set an explicit `max_queue_size` (recommended, e.g. 100 packets), or keep Mininet's default for consistency with Part 1.
4. **Forwarding ownership:** our app installs forwarding proactively with `fwd` off and static ARP (recommended), versus layering on top of `fwd`.
5. **Phase 0a first** (clean Part 1 re-run, about 25 min unattended): recommended yes.
6. **Deadline:** how much time is left decides whether Phase 3 stays full or is reduced to S1 only.

---

## 12. Recommendation

| Decision | Items |
|---|---|
| **Implement** | Fabric topology. Proactive forwarding with SELECT-group ECMP. ONOS-discovered per-uplink telemetry. Link-failure handling (bucket pruning, plus OVS liveness if verified). Meter protection on the fabric with class-based matching. The 8 scenarios. |
| **Simplify** | Elephant handling becomes a Hedera-*inspired* first-fit over 2 paths with predefined traffic classes, demand = NIC rate, and path inference from spine counters. Collision scenarios are *induced* for reproducibility, plus separate collision-frequency trials. |
| **Defer** | Dashboard multipath simulation. Any Java ONOS app. Valley (4-hop) routing. |
| **Exclude** | LEO / Starlink. Any claim of "Rail-only", "Hedera" or "dual-ToR" *implementation*. RoCE/PFC/ECN emulation. |

**Why:** each "implement" item is feasible with the current stack and builds on code that already works. Each "simplify" item avoids things the REST-only Python design cannot do (packet-in) and things Mininet cannot represent. The exclusions protect the report's credibility and the schedule.
