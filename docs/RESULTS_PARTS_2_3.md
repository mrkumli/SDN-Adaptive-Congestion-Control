# Parts 2–3 results: SDN control on a rail-optimized leaf-spine fabric

Report-ready write-up of the measured results (2026-11-30 to 2026-12-01).

**Where the numbers come from:**
- Every number cites a file under `results/`.
- Research citations [Pn]/[Rn] and our evidence entries [Dn] are defined in [`docs/REFERENCES.md`](REFERENCES.md).
- Part 1 (the 3-switch bottleneck) is reported in the [README](../README.md) from `results/final/`.

**Main dataset:** [`results/fabric/final/`](../results/fabric/final/):
- produced by `topology/run_fabric_suite.py`, `topology/b7b_check.py` and `app/analyze_fabric.py`;
- tables in `summary_fabric.csv` (mean ± sd, every run's value) and `runs_fabric.csv`;
- raw ping and iperf3 output plus a controller log for every run.

**Validity:** 15/15 suite runs passed their checks with **0 retries** (`suite_log.json`). Unless stated otherwise, values are **mean ± sd over n = 3 runs**.

---

## 1. System under test

**Fabric** (`topology/fabric_config.py`, `topology/fabric.py`):

```text
            sp1 (0101)          sp2 (0102)
            /  |   |  \        /  |   |  \
         lf1  lf2  lf3  lf4  (each leaf: p3 -> sp1, p4 -> sp2)
        h1 h2 h3 h4 h5 h6 h7 h8
leaf = (pod, rail): lf1 = pod1/rail1, lf2 = pod1/rail2, lf3 = pod2/rail1, lf4 = pod2/rail2
```

- **Shape:** 2 spines, 4 leaves, 8 hosts. Each host stands for one GPU/NIC.
- **Links:** 10 Mbps everywhere (access links and uplinks), so the fabric is 1:1 non-blocking. Uplinks 2 ms, access links 1 ms. `max_queue_size = 100` packets on every link.
- **Rail-optimized, not Rail-only [P3]:** the spines are kept. Experiments use same-rail, cross-pod traffic (lf1↔lf3), which has exactly two equal-cost paths.

**Control:** ONOS 2.7.0, OpenFlow 1.3, and a Python app driving ONOS through REST only (`app/fabric_app.py`, a 0.25 s loop). ONOS `fwd` is **off**, and the app owns forwarding:

| Function | Mechanism | File |
|---|---|---|
| ECMP forwarding | 12 SELECT groups (one per leaf/destination-leaf pair) + 48 IPv4 rules; static ARP | `app/fabric_ctl.py` |
| Telemetry | 24 directed ports (16 uplinks discovered from ONOS `/links`, 8 host ports from the config); 2 ONOS polls | `app/telemetry.py` |
| Link-failure repair | On a link change, remove or re-add only the affected SELECT buckets (ONOS REST bucket API) | `fabric_ctl.reconcile()` |
| Meter protection | Part 1's detect/restrict/recover loop per host port; DSCP EF exempt, non-EF traffic METER + GROUP at the source leaf | `app/protect.py` |
| Elephant reroute | Spine counting rules per host-pair TCP class; first-fit pin to the free spine; anti-flap | `app/elephants.py` |
| ONOS-restart recovery | Every 2 s (5 s before Phase 7b), compare ONOS's count **and states** of our flows/groups with what we installed; re-install if they are missing or FAILED, or still PENDING after 20 s (state checks added in the Phase 7 audit, not yet run live) | `fabric_app.check_integrity()` |

**Design facts measured before building (Phase 0b spike, [D6], `results/spike0b/`):**
- SELECT groups and METER + GROUP work through REST.
- REST SELECT buckets get **no `watch_port`**, so there is no data-plane failover; the controller has to do it.
- REST flows are **purged after an ONOS restart**.

## 2. ECMP and telemetry (Phase 2, [D7], `results/phase2/`)

**Install:**
- 12 groups and 48 flows reach ADDED; ONOS confirms groups in about 7 s and flows in about 1.7 s.
- `pingall` has 0% loss with `fwd` off.

**Telemetry accuracy:**
- On a saturated uplink, telemetry read **9.798 Mbps**, identical to the OVS port counter (9.798). iperf3 goodput was 9.54, about 2.7% lower because of headers.
- **Caveat:** only a saturated link was checked.
- **Timing method:** ONOS REST gives port durations in whole seconds only. Telemetry therefore takes each interval as k × the poll period, with k from the wall-clock gap between samples.
  - Part 1's `monitor.py` divides by the whole-second difference instead, so a single sample can be off by ×0.67–×2.
  - This is recorded as a Part 1 limitation; Part 1's data are not changed.

**Hash collisions:**
- Two TCP flows lf1→lf3 shared one spine in **4/5** trials in Phase 2. Colliding flows got about **4.7 Mbps each**, against 9.5 when they were apart.
- In the Phase 6 suite, 6 of 9 S1 start attempts collided.
- Expected for random placement: 1/2. These small samples illustrate the effect; they don't estimate the rate.
- This is the low-entropy ECMP problem reported at production scale [P1 abstract, P2, P5], here in miniature.

## 3. S1 — elephant reroute after an ECMP collision (Phases 3 and 6, [D10], [D11])

**Setup:**
- TCP h1→h5 and h2→h6 (both lf1→lf3), 40 s.
- Each run starts from a **natural** ECMP collision: if the flows land on different spines, the attempt is discarded and restarted on new client ports. It took 1–2 attempts per run.
- B = reroute off. C = reroute on.

| | B: no reroute | C: reroute |
|---|---:|---:|
| Per-flow throughput before the reroute (receiver) | 4.76 ± 0.08 Mbps | 5.04 ± 0.05 Mbps |
| Per-flow throughput after (+3 s to 40 s) | 4.77 ± 0.01 Mbps | **9.57 ± 0.02 Mbps** |
| Reroute time after flow start | — | **7.60 ± 0.11 s** (7.50, 7.58, 7.72) |
| Reroute REST action | — | 7.7 ± 0.4 ms |
| Moves per run | 0 | exactly 1 (no flapping) |

![S1](../results/fabric/final/fig_s1_reroute.png)

**Interpretation:**
- One controller decision roughly doubles both flows' throughput. Moving one elephant frees the shared uplink, and both flows then run near line rate on separate spines.
- The time is about 3 telemetry readings at ONOS's 2 s polling, plus 2 flow-statistics samples to learn each class's rate.

**Not Hedera [R3]:**
- the elephant threshold (10% of the NIC) and first-fit placement follow Hedera;
- but there is no demand estimation, there are only 2 paths, and elephants are **predefined host-pair classes**, because the REST app never sees packets;
- a pin is bypassed while meter protection (§5) is active for the same destination.

## 4. S2 — single uplink failure (Phases 4 and 6, [D8], [D11])

**Setup:**
- 4 TCP flows lf1→lf3 (h1/h2 → h5/h6), plus pings every 20 ms.
- `link lf1 sp1` goes down at t = 15 s and comes back up at t = 35 s.
- Protection and reroute are off, to isolate failover.

| Metric | Result (n = 3) |
|---|---:|
| Link-down seen by ONOS and the controller | 0.19 ± 0.05 s |
| Repair applied after link-down (6 buckets removed) | **0.26 ± 0.06 s** |
| Zero delivery after link-down (1 s bins) | ≤ 1 s (0–3 of 4 flows lose one 1 s bin); in `final7b` one flow lost 3 s (see §6a) |
| Longest ping gap (2 pings) | 0.12 ± 0.07 s |
| Link-up seen / bucket re-added | 0.12 ± 0.06 s / 0.21 ± 0.05 s |
| **Stall of one flow after link-up** | **1, 2, 5 s** (one flow in every run) |

![S2](../results/fabric/final/fig_s2_failover.png)

**Interpretation:**
- Controller-driven failover takes about a quarter of a second. TCP back-off turns that into at most about 1 s of lost delivery for flows on the failed spine. Flows on the other spine keep going, sharing the surviving uplink.
- **Re-adding the bucket after recovery re-hashes running flows onto the other spine.** In every run one flow stalled for 1–5 s. The cause isn't established; TCP retransmission back-off after packets lost at the moment of the move is the leading hypothesis.
- **Fixed in Phase 7b (§6a):** a 5 s hold-down, plus freezing running elephants before the re-add, removed the stalls.
- A failure of a whole leaf (B6, Phase 4, n=1) was handled cleanly: `NO_PATH` logged 0.32 s after the partition, no crash, and connectivity back 0.06 s after link-up.

**Measurement note:** 0.2 s receiver intervals alias TCP delivery bursts into false zero intervals. The table therefore uses 1 s bins; the 0.2 s values are kept in the CSV, labelled as aliasing-prone.

## 5. S3 — meter protection of latency-sensitive traffic (Phases 5 and 6, [D9], [D11])

**Setup:**
- **Protected traffic (DSCP EF):** h2→h5, a ping every 0.2 s plus 1 Mbps UDP, 0–60 s.
- **Elephants (not EF):** two TCP flows h1→h5, 10–40 s. This is **incast** on the port lf3→h5.
- B = protection off. C = protection on.
- B and C use the same elephant client ports.
- Steady window: 22–40 s.

| Metric (steady window) | B: no protection | C: protection | Idle (pre) |
|---|---:|---:|---:|
| Protected ping, average | 188 ± 9 ms | **12.58 ± 0.07 ms** | 12.2 ms |
| Protected ping, p95 | 212 ms | 13.9 ms | — |
| Ping loss | 1.1 ± 1.9% | 0% | 0% |
| UDP loss / jitter | 0.52% / 1.10 ms | **0% / 0.31 ms** | — |
| lf3→h5 utilization | 98.3% | 70.8% | — |
| Elephants, total | 8.56 Mbps | 5.79 Mbps (6 Mbps meter) | — |

**C timing:**
- detected 7.1 ± 1.0 s after bulk traffic started;
- restriction REST calls 15 ms (this is only the time to POST the meters and rules, not activation);
- ONOS did not report the rules ADDED within the 4 s window used in these runs (`RESTRICT_UNCONFIRMED`);
- the effect on traffic (Phase 7 re-analysis, [D14]): the elephants' 1 s receiver rate was at the 6 Mbps limit 0.3–1.1 s after the restriction;
- restored 10.9 ± 1.1 s after bulk traffic stopped;
- 1 restriction and 1 restore per run.

![S3](../results/fabric/final/fig_s3_protect.png)

**Why host ports and not uplinks:**
- In a 1:1 fabric, an uplink overloads only through an ECMP collision, which §3 fixes.
- Incast on a destination host's port is the congestion a meter has to handle.
- The restriction limits non-EF traffic toward that host at its source leaf, and leaves EF traffic unmetered. This is class-based, not tied to IPs as Part 1 was.

**What sets the unprotected latency:**
- The deciding factor is whether the protected traffic **shares lf1's uplink with the elephants**.
- **Shared:** the 10 Mbps uplink caps arrival at h5's port and RTT stays low (14 ms early in C run 1; 21 ms in Phase 5's single B run).
- **Not shared, or the elephants split across spines:** traffic converges on h5's port and RTT reaches about 100–200 ms (all 3 B runs; C runs 2–3 before the restriction).
- Pairing the elephants' ports did not pair the protected UDP flow's path, because its port was random.

## 6. B7b — ONOS stop and start during traffic ([D12], `results/fabric/final/b7b_reanalysis.json`)

There were 3 attempts, all analysed from raw logs.
- `final/B7b_run1`: the script exited before writing `result.json`; a post-hoc analysis exists.
- `final_b7b/B7b_run1..2`: the detected stop/start moments in their `result.json` are unreliable.

| Run | ONOS down | Longest ping gap while down | Outage after reconnect | Failed re-install attempts |
|---|---:|---:|---:|---:|
| final/B7b_run1 | 50.5 s | 0.07 s | **20.9 s** | 0 |
| final_b7b/B7b_run1 | 41.4 s | 0.05 s | **20.4 s** | 1 |
| final_b7b/B7b_run2 | 37.7 s | 0.05 s | **60.9 s** | 2 |

**Interpretation:**
- **While ONOS is down:** the data plane keeps forwarding (and metering) with our rules, because OVS is in secure fail mode and ONOS has `purgeOnDisconnection=false`.
- **When the switches reconnect:** the restarted ONOS deletes our REST flows **at once** (`allowExtraneousRules=false`). The outage lasts until the app's integrity check re-installs them.
- **Why it takes so long:** the re-install is slow (about 18 s), because it first waits for ONOS to delete and then confirm the groups.
- **Fixed in Phase 7b (§6a):** keep the surviving groups, re-post only the flows, and check every 2 s. The outage fell to below 1 s.

## 6a. Phase 7b — fixes for the two weaknesses ([D13], `results/fabric/final7b/`)

**Changes:**
1. **Link-up:** a restored uplink is used only after staying up for **5 s** (hold-down). Before its bucket is re-added, every running elephant is **frozen** (pinned) on its current spine, so only new or small flows move (`FREEZE`).
2. **Link settle:** after ONOS answers again, or after a re-install, link changes are ignored for **10 s**. While ONOS rediscovers links, its `/links` list is incomplete, and in the earlier B7b run this triggered wrong bucket removals.
3. **ONOS restart:** if our groups survived, the controller re-posts **only the flows** (`mode: flows_only`, no waiting). The integrity check runs every **2 s** instead of 5 s.

**Runs:** S2 × 3 (one extra attempt was retried because no flow crossed sp1) and B7b × 2.

**Phase 7 audit note [D14]:** S2 acceptance is now stricter: each flow's spine is read from the controller's counting rules, and a run needs at least one flow on the failed sp1 and one on sp2, with the sp2 flows undisturbed. Re-checked on the raw data: `final` S2 3/3 pass. In `final7b`, `S2_run2` fails because all 4 flows were on sp1, and the first attempt `S2_run1`, rejected by the old rule, passes. The no-stall result after link-up is unaffected, since it does not depend on a control flow. Code paths for S1 and S3 are unchanged, so they were not re-run.

| Metric | `final` (before) | `final7b` (after) |
|---|---:|---:|
| S2: flows stalled after link-up (per run) | 1, 1, 1 (1, 2, 5 s) | **0, 0, 0** |
| S2: repair applied after link-down | 0.26 ± 0.06 s | 0.22 ± 0.09 s |
| S2: bucket re-added after link-up | 0.21 s | 5.48 ± 0.04 s (hold-down) |
| S2: total throughput of the 4 flows, link-up +6 to +10 s | 17.5 ± 1.3 Mbps | **9.4 ± 0.3 Mbps** (trade-off) |
| B7b: outage after ONOS returned | 20.9 / 20.4 / 60.9 s | **0.13 / 0.79 s** |
| B7b: re-install | full, about 18 s, 0–2 failed attempts | `flows_only`, 0.2–0.4 s REST, 0 failures |
| B7b: longest ping gap while ONOS down | ≤ 0.07 s | ≤ 0.08 s |

![B7b after the fix](../results/fabric/final7b/fig_b7b_onos.png)

**Interpretation:**
- **Stalls removed:** the link-up stalls disappeared in 3/3 runs. That is consistent with the stall being caused by re-hashing running flows onto the just-restored link, but these runs don't establish which part of the fix did it.
- **The trade-off:** frozen elephants stay on the surviving spine until they end, so the fabric doesn't rebalance existing flows after recovery. With rerouting on, Phase 3 moves elephants one at a time instead.
- **ONOS restart:** ONOS still purges our flows when the switches reconnect (confirmed: `FLOWS_MISSING` with 0 flows in both runs). They are back within about 0.2–0.4 s of being detected.
- **Link-down outage varies:** one flow in `final7b` run 1 lost 3 s after link-down. The link-down path didn't change, so this is variation in TCP's recovery. Across both sets it is ≤ 1 s for all flows in 5 of 6 runs.

## 6b. Phase 7 audit runs (2026-12-01, n = 1 each, [D15])

These runs checked the audit's code fixes live and ran the boundary scenarios for the first time. They are single runs, so they show behaviour, not statistics.

| Run | Result |
|---|---|
| `phase4_check` × 2 (S2 + B6) | All checks pass, including the stricter S2 acceptance. Recorded client ports reproduced the placement both times. Repair 0.27 / 0.10 s; flows on sp2 lost no 1 s bin; no zero 1 s bin after link-up. B6: `NO_PATH` 0.16 / 0.28 s, recovery 0.04 s |
| Suite `audit1` (S1, S2, S3 × 1) | 5/5 valid. S1C reroute 7.16 s. S2: repair 0.24 s, 1 flow on sp1 and 3 on sp2 |
| S3C restriction timing | REST calls **25.6 ms** → meter and rules present in OVS **1.99 s** → elephants at the 6 Mbps limit **2.2 s** (1 s bins) → ONOS reports ADDED **8.70 s**. The REST time is not the activation time; the effect follows the presence in OVS |
| B4: 3 elephants, 2 uplinks | Pass: 0 moves, `NO_HEADROOM` while the other uplink was above 50%. The busy uplink carried two flows of the same host, h1, whose NIC was the real limit: the controller cannot tell the two cases apart |
| B5: short bursts | Pass: 2 s and 4 s bursts did not trigger protection; 6 s and 8 s did (detection boundary about 6 s at 2 s polling) |
| B8: 16 small flows | 0 reroutes (pass); uplink imbalance 0.375 (fails the planned 0.2). Host pairs carrying four 0.4 Mbps streams were announced as elephants |
| B7a: REST blocked 49 s (v2 script, `boundary/audit2`) | All checks pass: no decisions while blocked, forwarding unaffected while the links were intact, no re-install. A link that failed during the block was repaired 10.2 s after the unblock, **44.4 s after the failure**; the 2 flows on that spine delivered nothing until then, while the 2 flows on sp2 were undisturbed. (The v1 run, `audit1b`, did not observe the traffic impact.) |

## 7. Measurement lessons (they changed numbers, so the report should mention them)

1. **Sender-side iperf3 intervals are wrong for outages.** They count bytes written into the socket buffer, which stalls for seconds while the network is still delivering. All outages are measured **at the receiver** (`--get-server-output`).
2. **A never-read pipe blocks ping** after about 64 KB, which looks like a 26 s outage. Ping output now goes to files.
3. **0.2 s receiver bins alias** TCP delivery bursts, so outages are reported at 1 s resolution.
4. **ONOS's REST port counters give durations in whole seconds only.** See §2.
5. **ONOS confirms state slowly:** groups take 5–10 s and protect rules more than 4 s to show as ADDED, while OVS applies them in under 1 s. Timings report REST action time and the data-plane effect separately from ONOS confirmation.

## 8. Translation limits (what this does not show)

- Boundary scenarios B4, B5, B8 and B7a were run **once** (§6b).

- No RoCE, PFC, ECN, NVLink or 400G. Elephants are iperf3 TCP flows at 10 Mbps, and ECMP is OVS's software hash over 2 paths, not a switch ASIC over hundreds [P1–P5].
- The design is **rail-optimized**, inspired by [P1–P3]. It is not Rail-only, dual-ToR or dual-plane.
- Hedera-*inspired* rerouting [R3], with predefined classes and no demand estimation.
- n = 3 per scenario, in a nearly deterministic emulation, so the small standard deviations understate real-world variability.
- Single-run evidence: B6 (leaf partition, Phase 4) and the Phase 2 telemetry accuracy check.

## 9. Reproduce

```bash
# ONOS running with 2 s polling; then turn the fwd app off (turn it back on before any Part 1 run):
curl -s -u onos:rocks -X DELETE http://127.0.0.1:8181/onos/v1/applications/org.onosproject.fwd/active
cd ~/dcn-project && sudo python3 topology/run_fabric_suite.py NEWSET      # S1, S2, S3 x 3, about 20 min
sudo python3 topology/b7b_check.py NEWSET --runs 1                          # stop/start ONOS in another terminal
python3 app/analyze_fabric.py NEWSET
curl -s -u onos:rocks -X POST http://127.0.0.1:8181/onos/v1/applications/org.onosproject.fwd/active
```
