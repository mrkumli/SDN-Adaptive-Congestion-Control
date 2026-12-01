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
| S2-down | `lf1–sp1` down with 4 TCP flows (n=3) | Controller removes dead buckets quickly | Repair 0.26 ± 0.06 s; ping gap 0.12 s; flows on the failed spine lose ≤ 1 s | PASS |
| S2-down var. | Same, `final7b` run 1 | — | One flow lost 3 s (≤ 1 s for all flows in 5 of 6 runs) | LIMIT (TCP recovery varies) |
| S2-up | Link restored, bucket re-added (n=3) | Traffic continues | **One flow stalled 1, 2 and 5 s** in every run (re-hash of running flows) | **FAIL → FIXED** |
| S2-up 7b | Same, with 5 s hold-down + elephant freeze (n=3) | No stall | 0, 0, 0 stalls | PASS; **cost:** 4-flow total after link-up 17.5 → 9.4 Mbps (no rebalancing) |
| B6 | Both lf1 uplinks down for 10 s (leaf partition), n=1 [D8] | Traffic lost (no path exists); controller must not crash and must recover | `NO_PATH` logged 0.32 s after the partition for 6 leaf pairs; 0 ping replies during it; 0 repair failures; recovered 0.06 s after link-up | LIMIT handled correctly (**n=1**) |

### 3.4 S3: meter protection under incast

| # | Scenario | Expected | Measured | Outcome |
|---|---|---|---|---|
| S3B | 2 TCP elephants + protected EF traffic to h5, protection **off** (n=3) | Protected traffic suffers | Ping 188 ± 9 ms, UDP loss 0.52% | PROBLEM SHOWN |
| S3C | Same, protection **on** (n=3) | EF exempt, other traffic metered at 6 Mbps | Ping 12.58 ± 0.07 ms (idle 12.2), UDP loss 0%; detect 7.1 s, restore 10.9 s | PASS |
| S3-cost | Elephants under protection | Lower bulk throughput | 8.56 → 5.79 Mbps total | LIMIT (trade-off) |
| S3-place | Unprotected latency across runs [D9, D11] | — | 14–21 ms if the protected traffic shares the elephants' uplink, about 100–200 ms if not | LIMIT (baseline depends on ECMP placement) |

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

## 4. Not tested (boundaries of the results)

The code handles some of these cases; none has measured evidence.

| Case | What the code does | Why it matters |
|---|---|---|
| Both spines busy, so a reroute has no headroom | Logs `NO_HEADROOM` and does not move (`app/elephants.py`) | Not triggered in any run |
| A pinned elephant whose destination is also under meter protection | Protect rules (priority 42000/43000) outrank the pin (41800) | Known by design; not measured |
| More than 2 elephants on one uplink, or more than 2 paths | One move per uplink per decision; 2 spines only | Scale is not tested |
| Whole-spine failure | Same bucket repair as for one link | Only one link and one leaf partition were failed |
| A link failure **while ONOS is down** | No repair until ONOS returns | Not run |
| Traffic outside the same-rail matrix (e.g. lf1→lf2) | Forwarded by ECMP; no elephant classes for it | Reroute covers same-rail cross-pod pairs only |
| Per-flow (5-tuple) elephants | Not possible: REST only, no packet-in | Elephants are host-pair classes |
| Real hardware, RoCE, PFC, ECN, high speeds | — | Emulation at 10 Mbps with OVS software hashing |
| Statistical spread | n = 3 (fabric), n = 5 (Part 1), n = 1–2 for B6, F2 and B7b after the fix | Nearly deterministic emulation; the small sd understates real variability |

---

## 5. Summary

| | PASS | PROBLEM SHOWN | FAIL → FIXED | LIMIT | Platform FAIL |
|---|---:|---:|---:|---:|---:|
| Part 1 | 3 | 1 | 0 | 2 | — |
| Parts 2–3 | 10 | 3 | 3 | 5 | 4 |

The table counts the rows in sections 1–3.5. The measurement failures in 3.6 and the cases not tested in section 4 are not counted.
