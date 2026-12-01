# Test scenarios: what works, what failed, and where the project stops

This page shows the project's scope and boundaries in one place, for both parts. It lists:
- every scenario we ran;
- what we expected;
- what we measured;
- whether it worked;
- the cases we did **not** test.

It adds no new data. Every row points to the dataset or document it comes from. Method details are in the [README](../README.md) for Part 1, and in [`RESULTS_PARTS_2_3.md`](RESULTS_PARTS_2_3.md) and [`REFERENCES.md`](REFERENCES.md) for Parts 2–3, where the evidence entries [Dn] are defined.

**Outcome labels**

| Label | Meaning |
|---|---|
| **PASS** | Worked as designed. |
| **PROBLEM SHOWN** | A run without the feature, used on purpose to show the problem the feature solves. |
| **FAIL → FIXED** | Failed or showed a weakness; changed and re-measured. The cost of the fix is noted. |
| **LIMIT** | Behaves as designed, but the result shows where the design stops (traffic lost, slow, or depends on chance). |
| **NOT TESTED** | Outside what we measured. Stated so that the results are not read more widely than they go. |

---

## 1. Part 1: 3-switch bottleneck (`results/final/`, 15/15 runs valid)

| # | Scenario | Expected | Measured | Outcome |
|---|---|---|---|---|
| P1-A | Baseline, no bulk traffic (n=3) | Low latency, no loss | Ping 10.05 ms, 0% loss | PASS (reference) |
| P1-B | Bulk h1 + h3 over the 10 Mbps bottleneck, **no control** (n=5) | Protected traffic suffers | Ping 1,481 ± 38 ms, ping loss 17.8%, UDP loss 17.5% | PROBLEM SHOWN |
| P1-C | Same load, **ONOS control** (n=5) | Detect, meter bulk to 3 Mbps, protect h2 | Ping 10.58 ms, 0% loss; detect 6.8–8.5 s, restrict 521–552 ms, restore 10.4–11.2 s | PASS |
| P1-C cost | Bulk senders under control | Lower bulk throughput | About 4.2 → 2.9 Mbps per sender (−31%) | LIMIT (trade-off) |
| P1-C early | Protected traffic **before detection** (10–22 s) | Control cannot help yet | RTT 209 ± 43 ms (vs 505 ms in B) | LIMIT (detection delay of about 3 polls) |
| P1-G | Only h1 sends bulk; link drops to about 40% while h1 still offers about 3.3 Mbps (n=2) | Must **not** restore while the restricted sender still has excess demand | Stayed RESTRICTED for 11 readings; restored 11.1–11.7 s after h1 stopped | PASS (negative case: no premature release) |

---

## 2. Parts 2–3: what the platform can and cannot do (Phase 0b spike, `results/spike0b/`, [D6])

We tested these ONOS REST + OVS facts before building, because the design depends on them.

| # | Test | Measured | Outcome | Consequence for the design |
|---|---|---|---|---|
| T-a | SELECT group through REST | Installs; 16 TCP flows hashed 9/7 over 2 buckets | PASS | ECMP via SELECT groups |
| T-b | METER + GROUP on one flow | Installs; meter enforced (2.93 vs 9.45 Mbps) | PASS | Meter protection on the fabric |
| T-c | Data-plane failover with SELECT `watchPort` | REST drops `watchPort`; a dead bucket is **not** skipped and ONOS does not change the group | **FAIL** (platform) | The controller must repair groups itself (S2) |
| T-d | ONOS stop/start | Our REST flows are **purged** on reconnect; groups and meters survive | **FAIL** (platform) | Integrity check and re-install (B7b) |
| T-e | Flow pointing at a missing group | Accepted (200) but stays PENDING_ADD forever | **FAIL** (platform) | Install waits for groups to show ADDED first |
| T-f | Body-less request with `Content-Type: application/json` | HTTP 415 | **FAIL** (platform) | Header sent only with a body |

---

## 3. Parts 2–3: fabric scenarios (`results/fabric/final/` 15/15 valid; `final7b/`; Phases 2–7b)

### 3.1 Forwarding and telemetry

| # | Scenario | Expected | Measured | Outcome |
|---|---|---|---|---|
| F1 | Install 12 SELECT groups + 48 flows, `fwd` off [D7] | All ADDED, full reachability | `pingall` 0% loss; groups ADDED in about 7 s, flows in about 1.7 s | PASS |
| F2 | Telemetry on a saturated uplink [D7] | Matches the switch counter | 9.798 vs 9.798 Mbps (OVS) | PASS, **n=1, saturated link only** |
| F3 | 2 TCP flows lf1→lf3 under plain ECMP [D7] | Sometimes collide on one spine | Collided in 4/5 trials (Phase 2) and 6/9 start attempts (Phase 6); about 4.7 vs 9.5 Mbps per flow | PROBLEM SHOWN (motivates S1) |

### 3.2 S1: elephant reroute

| # | Scenario | Expected | Measured | Outcome |
|---|---|---|---|---|
| S1B | Collision, reroute **off** (n=3) | Collision persists | 4.77 ± 0.01 Mbps per flow for the whole 40 s | PROBLEM SHOWN |
| S1C | Collision, reroute **on** (n=3) | One elephant moved, both near line rate | One move at 7.60 ± 0.11 s; 9.57 ± 0.02 Mbps per flow; no flapping | PASS |
| S1-start | Starting attempts where the flows landed on different spines | No collision to fix | Attempt discarded and restarted (1–2 attempts per run) | LIMIT (the scenario depends on ECMP chance) |

### 3.3 S2: link failure

| # | Scenario | Expected | Measured | Outcome |
|---|---|---|---|---|
| S2-down | `lf1–sp1` down with 4 TCP flows (n=3) | Controller removes dead buckets quickly; flows on the surviving spine are not disturbed | Repair 0.26 ± 0.06 s; ping gap 0.12 s; flows on the failed spine lose ≤ 1 s. **Re-checked with the Phase 7 criteria** (§5): `final` 3/3 had flows on both spines, and no sp2 flow lost a 1 s bin | PASS |
| S2-down var. | Same, `final7b` run 1 | — | One flow lost 3 s (≤ 1 s for all flows in 5 of 6 runs) | LIMIT (TCP recovery varies) |
| S2-up | Link restored, bucket re-added (n=3) | Traffic continues | **One flow stalled 1, 2 and 5 s** in every run (re-hash of running flows) | **FAIL → FIXED** |
| S2-up 7b | Same, with 5 s hold-down + elephant freeze (n=3) | No stall | 0, 0, 0 stalls | PASS; **cost:** 4-flow total after link-up 17.5 → 9.4 Mbps (no rebalancing). **Caveat (§5):** `final7b/S2_run2` had all 4 flows on sp1, so it fails the stricter acceptance (no unaffected control flow); its no-stall result after link-up is still a valid observation, but under the new rule the three counted runs are `S2_run1_retry1` and `S2_run3` (pass) and `S2_run2` (fails). The first attempt `S2_run1`, rejected by the old rule, passes the new one |
| B6 | Both lf1 uplinks down for 10 s (leaf partition), n=1 [D8] | Traffic lost (no path exists); controller must not crash and must recover | `NO_PATH` logged 0.32 s after the partition for 6 leaf pairs; 0 ping replies during it; 0 repair failures; recovered 0.06 s after link-up | LIMIT handled correctly (**n=1**) |

### 3.4 S3: meter protection under incast

| # | Scenario | Expected | Measured | Outcome |
|---|---|---|---|---|
| S3B | 2 TCP elephants + protected EF traffic to h5, protection **off** (n=3) | Protected traffic suffers | Ping 188 ± 9 ms, UDP loss 0.52% | PROBLEM SHOWN |
| S3C | Same, protection **on** (n=3) | EF exempt, other traffic metered at 6 Mbps | Ping 12.58 ± 0.07 ms (idle 12.2), UDP loss 0%; detect 7.1 s, restore 10.9 s | PASS |
| S3C timing | When does the restriction take effect? [D14] | Separate the REST call, ONOS confirmation and the effect on traffic | REST calls 10–24 ms; ONOS confirmation **not observed** within the 4 s window used then; elephants at the 6 Mbps limit 0.3–1.1 s after RESTRICT_APPLIED (1 s bins) | PASS (effect measured); ONOS-confirmation and OVS-presence times **NOT MEASURED** in these runs |
| S3C timing, live | Same, with the new verification [D15] (n=1) | — | REST calls 25.6 ms → present in OVS 1.99 s → elephants at the limit 2.2 s (1 s bins) → ONOS reports ADDED 8.70 s | PASS (all three times measured separately). The cause of the about 2 s before OVS has the rules is not established |
| S3-cost | Elephants under protection | Lower bulk throughput | 8.56 → 5.79 Mbps total | LIMIT (trade-off) |
| S3-place | Unprotected latency across runs [D9, D11, D15] | — | 14–21 ms if the protected traffic shares the elephants' uplink, about 100–200 ms if not. In `audit1` the elephants took the same spine in B and C, yet B's protected RTT was 179 ms and C's was low before the restriction: the protected flows' own path was not paired | LIMIT (baseline depends on ECMP placement) |

### 3.5 Controller failure (B7b)

| # | Scenario | Expected | Measured | Outcome |
|---|---|---|---|---|
| B7b-down | ONOS stopped for 38–50 s during traffic (3 runs) | Data plane keeps forwarding | Longest ping gap ≤ 0.07 s (3/3); ≤ 0.08 s in `final7b` | PASS |
| B7b-up | ONOS restarted; switches reconnect | Fast recovery | ONOS purged our flows; **outage 20.9 / 20.4 / 60.9 s**; 0–2 failed re-install attempts | **FAIL → FIXED** |
| B7b-links | Right after the restart | — | Incomplete `/links` caused wrong bucket removals | **FAIL → FIXED** (10 s link settle) |
| B7b 7b | Re-post only flows when groups survived, 2 s integrity check (2 runs) | Outage under 1 s | 0.13 / 0.79 s; 0 failed attempts | PASS (**n=2**) |

### 3.6 Measurement failures we found and corrected

These are failures of our **measurement**, not of the network. They were caught because the numbers did not make sense, and fixed before the final runs ([`RESULTS_PARTS_2_3.md`](RESULTS_PARTS_2_3.md) §7).

| Failure | Symptom | Fix |
|---|---|---|
| Sender-side iperf3 intervals | Fake multi-second outages | Measure at the receiver |
| Unread ping pipe | Ping blocks after about 64 KB, which looks like a 26 s outage | Ping output to files |
| 0.2 s receiver bins | False zero intervals (aliasing) | Report outages in 1 s bins |
| Whole-second ONOS port durations | Rates off by ×0.67–×2 (Part 1 `monitor.py`) | Fabric telemetry uses k × poll period; Part 1 limitation recorded |
| B7b scripts | Exited without `result.json`; detected stop/start times unreliable | Re-analysed from raw logs (`b7b_reanalysis.json`) |

---

## 4. Boundary cases (B4, B5, B7a, B8 run once) and cases not tested

The code handles some of these cases; none has measured evidence. B4, B5, B8 and B7a were run once on 2026-12-01 (Phase 7 audit; B7a with the corrected v2 script); their rows give the results. The other rows have no evidence.

| Case | What the code does | Test script / data | Status |
|---|---|---|---|
| B4: 3 elephants on 2 uplinks; reroute with no headroom | One move per uplink per decision, never move a pinned class, `NO_HEADROOM` when the other path is busy | `boundary_check.py --only B4` → `results/fabric/boundary/audit1/B4/` | **PASS (n=1)**: h1→h5 and h1→h6 shared sp2, h2→h5 on sp1 (7.7 Mbps, above the 50% headroom limit) → `NO_HEADROOM` 18 times, 0 moves; total 16.9 Mbps. **Limit found:** both flows on sp2 came from h1, whose 10 Mbps NIC was the real bottleneck, so a move could not have helped; the controller cannot tell an uplink collision from a NIC limit, and it logs `NO_HEADROOM` at every reading |
| B5: bursts shorter than the detection period | Needs 3 readings > 80% at 2 s polling | `--only B5` → `boundary/audit1/B5/` | **PASS (n=1)**: 2 s and 4 s bursts → 1 reading above 80% each, no restriction. 6 s and 8 s bursts → 3 readings, restricted 5.8 s and 6.4 s after the burst started, restored about 30 s after. The detection boundary is about 6 s. EF ping: no loss |
| B8: many small flows (16 × 0.4 Mbps) | Host-pair classes: each pair's 1.6 Mbps counts as an "elephant" | `--only B8` → `boundary/audit1/B8/` | **FAIL on the planned imbalance criterion (n=1)**: 0 reroutes (pass), but the uplinks carried 4.4 vs 2.0 Mbps, imbalance 0.375 > 0.2. 3 of 4 host pairs were announced as `ELEPHANT` (1.0–2.2 Mbps) although every stream was 0.4 Mbps, confirming the host-pair class limitation. ECMP over 16 flows and 2 paths does not even out the load, and the reroute does not act below 80% utilization |
| B7a: ONOS REST unreachable, ONOS still running; a link fails meanwhile | No decisions while blocked; 10 s link settle, then repair | `--only B7a` (you add and remove a firewall rule) → `boundary/audit2/B7a/` (v2); `audit1b` (v1) | **PASS on all 5 checks (v2, n=1)**: REST blocked 49.2 s; no decisions while blocked; no flow lost a 1 s bin while blocked with links intact; no re-install (ONOS kept our state); the 2 flows on sp2 were undisturbed by the link failure. **Limit measured:** the link that failed during the block was repaired 10.2 s after REST returned, **44.4 s after the failure**; the 2 flows on sp1 delivered nothing for those 44 s (REST SELECT groups have no data-plane failover). v1 (`audit1b`) had two script defects, described in §5 |
| A pinned elephant whose destination is also under meter protection | Protect rules (priority 42000/43000) outrank the pin (41800) | — | NOT TESTED (by design) |
| More than 2 paths | 2 spines only | — | NOT TESTED |
| Whole-spine failure | Same bucket repair as for one link | — | NOT TESTED |
| Traffic outside the same-rail matrix (e.g. lf1→lf2) | Forwarded by ECMP; no elephant classes for it | — | NOT TESTED |
| Per-flow (5-tuple) elephants | Not possible: REST only, no packet-in | — | out of scope |
| Real hardware, RoCE, PFC, ECN, high speeds | — | — | out of scope |
| Statistical spread | n = 3 (fabric), n = 5 (Part 1), n = 1–2 for B6, F2 and B7b after the fix | — | LIMIT |

**Note on B4:** each lf1 host has a 10 Mbps NIC, so lf1 can never offer more than its 20 Mbps of uplink capacity. In this 1:1 fabric, "insufficient capacity" can only happen on one uplink (a collision), not on both. B4 therefore tests stability and `NO_HEADROOM`, not over-subscription. The original plan ("30 Mbps demand") was not achievable with this topology.

---

## 5. Phase 7 audit (2026-12-01): what changed in the code and how it was checked

| Item | Status | Evidence |
|---|---|---|
| `phase4_check.py` used undefined `flows` / `affected` in its pass dictionary, so it would crash at the end | FIXED | Pass dictionary built by `s2_pass()`. **Ran live twice** (`results/phase4/check_20261201_135053.json`, `_143418.json`): all checks PASS, including B6 |
| S2 acceptance inferred "affected" flows from 0.2 s outages (which also flagged flows on the surviving spine) | FIXED | Placement now measured from the controller's counting rules; flows restarted until both spines carry traffic; sp2 flows must not lose a 1 s bin. Applied to the recorded runs [D14]: 6 of 7 pass, `final7b/S2_run2` fails. **Live** [D15]: 3/3 pass; `--cports` reproduced the recorded placement (2 flows per spine) in both `phase4_check` runs |
| Integrity check counted flows and groups but treated any non-ADDED state as "wait" | FIXED | States classified as healthy / pending / failed / missing; pending allowed 20 s, then repaired; FAILED repaired at once. Unit-tested. **Live:** `STATE_PENDING` appeared after every bucket change and cleared within the grace period; no `PENDING_TIMEOUT`, `STATE_FAILED` or spurious re-install in any run. The FAILED and timeout paths were not triggered live |
| Meter cleanup deleted every REST-created meter on the leaves (fabric) and on s1 (Part 1) | FIXED | Only meters referenced by our rules or recorded at creation with the same band are deleted (`app/meter_registry.py`). Unit-tested. **Live:** restrict/restore cycles in S3C and B5 ran with the registry; no other REST meters existed, so not deleting foreign meters was shown only in the unit tests |
| `ELEPHANT_TCP_PORTS` defined but never used | FIXED (removed) | Classes match all TCP of a host pair; documented in `fabric_config.py` and `elephants.py` |
| Restriction time reported as one number | FIXED in code | `RESTRICT_APPLIED` = REST only; background `RESTRICT_CONFIRMED` (ONOS, 15 s window) and `RESTRICT_DATAPLANE` (OVS, root only); effect measured from traffic. Recorded runs re-analysed [D14]. **Live** (`audit1/S3C_run1`) [D15]: REST 25.6 ms; meter and rules present in OVS at 1.99 s; ONOS confirmed at 8.70 s; elephants under the limit at 2.2 s (1 s bins) |
| B7a v1 test script: "no decisions" check counted the unblock marker; its pings did not cross the failed spine | FIXED | v2 uses TCP flows with measured placement and a fixed list of decision events; run live (`boundary/audit2`): all checks pass |
| Logged restriction events lost their meter ids (the log kept a reference to a dict that `restore()` emptied) | FIXED | The event now stores a copy |

## 6. Summary

| | PASS | PROBLEM SHOWN | FAIL → FIXED | LIMIT | Platform FAIL |
|---|---:|---:|---:|---:|---:|
| Part 1 | 3 | 1 | 0 | 2 | — |
| Parts 2–3 | 12 | 3 | 3 | 5 | 4 |

The table counts the rows in sections 1–3.5. The measurement failures in 3.6, the cases not tested in section 4 and the audit items in section 5 are not counted. The S2 rows stay PASS: with the stricter rule, `final` has 3/3 valid runs, and in `final7b` 3 of its 4 attempts pass (`S2_run2` fails).
