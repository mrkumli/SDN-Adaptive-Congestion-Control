# Live demonstration runbook

This is a script for the Task 2 live demo. It shows the controller **observing** the network, **deciding** and **acting**, live, in both parts of the project.

## Two kinds of commands

| Label | Meaning |
|---|---|
| **DEMO (shortened)** | Typed by hand in the Mininet CLI for the audience. Shorter traffic, fewer streams and no automatic measurement. It shows the behaviour, but its numbers are **not** results. |
| **REPRODUCE (validated)** | The scripts that produced the recorded results, with their exact timing, traffic and acceptance checks. Run them before or after the talk, not live. |

Each DEMO segment states how it differs from the validated experiment and which REPRODUCE command produced the recorded numbers. Expected values quoted below come from the recorded runs; a shortened demo can differ.

| Segment | What it shows | Time | Required? |
|---|---|---:|---|
| 0. Preparation | ONOS ready, 2 s polling | before the talk | yes |
| 1. Part 1: congestion → meter | Before/after on the 3-switch bottleneck | 3 min | yes |
| 2. Fabric up | Topology, ECMP groups installed by our app | 1 min | yes |
| 3. S1: ECMP collision → reroute | Throughput doubles after one decision | 2 min | yes |
| 4. S3: incast → class-based meter | Protected (EF) latency recovers | 3 min | yes |
| 5. S2: link failure → group repair | Group buckets change live | 2 min | yes |
| 6. Boundary: leaf partition | An unsuccessful case handled correctly | 1 min | optional |
| 7. Boundary: ONOS restart | Data plane survives; flows re-installed | 3 min | optional |

**Terminals**
- **T1:** Mininet.
- **T2:** the controller app. It prints every decision with a time stamp, so keep it large on the projector.
- **T3:** REST and OVS checks, to show what the controller changed in the switches.

**Three different times for one restriction.** Keep these apart when you describe a restriction:

| Event (T2) | What its time measures |
|---|---|
| `RESTRICT_APPLIED ... ms` | Duration of the **REST calls** only: the meters and rules were POSTed to ONOS. Not activation. |
| `RESTRICT_CONFIRMED ... ms` | Time until **ONOS reports** every meter and rule ADDED. `RESTRICT_UNCONFIRMED` means not within 15 s. |
| `RESTRICT_DATAPLANE ... ms` | Time until the meters and metered rules are **present in OVS**. Only checked when the app runs as root. In a normal-user demo you see `RESTRICT_DATAPLANE_UNVERIFIED`; show presence by hand with `ovs-ofctl` (T3). |

The **effect** on traffic (the latency drop) is what the audience sees, and it is measured from the traffic itself in the validated runs.

**What to say at each decision:** *observe* (the reading or event), *decide* (the rule), *act* (the OpenFlow change), *effect* (the measurement).

**If a live step misbehaves:** say so, then show the recorded figure named in that segment.

---

## 0. Preparation (before the audience arrives)

1. Start ONOS (README, "Terminal 1"). Check the 2 s polling (README, "Required statistics polling"). Detection times depend on it.
2. Clean any old Mininet:

   ```bash
   sudo mn -c
   ```

3. Part 1 needs ONOS `fwd` **on**; Parts 2–3 need it **off**. Start with it on:

   ```bash
   curl -s -u onos:rocks -X POST http://127.0.0.1:8181/onos/v1/applications/org.onosproject.fwd/active > /dev/null
   ```

4. Do a full dry run once on the presentation machine.

---

## 1. Part 1: congestion detection and meter restriction (3 min) — DEMO (shortened)

**How this differs from the validated experiment** (`topology/experiment.py`, 60 s per run):

| | Validated run | This demo |
|---|---|---|
| Protected traffic | h2 ping (0.2 s) **and** 1 Mbps UDP, for 60 s | ping only, 15 s, starting with the bulk traffic |
| Bulk traffic | h1 and h3, from 10 to 40 s | h1 and h3, 25 s |
| Reported numbers | steady window 22–40 s, 5 runs | none; you watch the RTT |

The early RTT you see is the *pre-detection* phase. The recorded value for 10–22 s is 505 ms without control and 209 ms with control. The recorded steady-window value without control (1,481 ms) needs the longer run.

**REPRODUCE (validated):** `cd ~/dcn-project/topology && sudo python3 run_suite.py NEWSET` (README, "Running experiments").

**T1:**

```bash
cd ~/dcn-project/topology && sudo python3 network.py
```

At `mininet>`:

```text
pingall
h4 iperf3 -s -D -p 5201
h5 iperf3 -s -D -p 5201
```

**B: no control (controller not running).**

```text
h1 iperf3 -c 10.0.0.4 -p 5201 -t 25 > /dev/null &
h3 iperf3 -c 10.0.0.5 -p 5201 -t 25 > /dev/null &
h2 ping -c 75 -i 0.2 10.0.0.4
```

**Expected:** RTT climbs from about 10 ms to several hundred ms within the 15 s, with some losses.

**C: with control.** In **T2**:

```bash
cd ~/dcn-project && python3 app/controller_app.py
```

It prints one line per reading: rate, utilization, state and event. Wait about 30 s after B's bulk traffic has ended, then repeat the three traffic commands in T1.

**Expected in T2:**
- three readings above 80% → `RESTRICTED ... RESTRICT_APPLIED <ms>` about 7 s after the bulk traffic starts. The ms (recorded 521–552) is the REST call time, including a fixed 0.5 s wait; it is **not** the activation time.
- after the bulk traffic ends → `RESTORE_APPLIED` about 11 s later.

**Expected in T1:** RTT high for the first seconds, then back to about 10 ms once the meters act.

**Show in T3** (while restricted). First ONOS's view, then the switch itself:

```bash
curl -s -u onos:rocks http://127.0.0.1:8181/onos/v1/meters/of:0000000000000001 | python3 -m json.tool | grep -E '"id"|"state"|"rate"'
```

```bash
sudo ovs-ofctl -O OpenFlow13 dump-meters s1
```

**Say:**
- *Observe:* ONOS port counters every 2 s.
- *Decide:* above 80% for 3 readings; recovery only below 50% for 5 readings, after a cooldown, and only if the restricted hosts no longer offer too much traffic.
- *Act:* a 3 Mbps OpenFlow meter on each bulk sender.

**Close Part 1:**
- Ctrl-C in T2; it removes its restriction (only its own meters).
- `exit` in T1.
- Then:

  ```bash
  sudo mn -c
  ```

  ```bash
  curl -s -u onos:rocks -X DELETE http://127.0.0.1:8181/onos/v1/applications/org.onosproject.fwd/active > /dev/null
  ```

**Fallback:** `results/final/fig2_rtt_timeline.png`.

---

## 2. Fabric up (1 min) — DEMO

**T1:**

```bash
cd ~/dcn-project && sudo python3 topology/fabric.py --static-arp
```

At `mininet>`, start the iperf3 servers used in segments 3–5:

```text
h5 iperf3 -s -D -p 5201
h5 iperf3 -s -D -p 5202
h6 iperf3 -s -D -p 5201
h6 iperf3 -s -D -p 5202
```

**T2:** rerouting on, protection off (the validated S1 setting):

```bash
cd ~/dcn-project && python3 app/fabric_app.py --no-protect
```

**Expected in T2:** an `INSTALLED` line with `groups: 12` and `flows: 48`. Then, in T1:

```text
pingall
```

**Expected:** 0% loss. ONOS `fwd` is off, so every packet follows the rules our app installed.

**Show in T3:** lf1's ECMP groups and the uplink ports they spread traffic over. Port 3 goes to sp1 and port 4 to sp2. ONOS returns ports as strings.

```bash
curl -s -u onos:rocks http://127.0.0.1:8181/onos/v1/groups/of:0000000000000201 | python3 -c "import json,sys; [print(hex(g['id']), g['state'], 'ports', [b['treatment']['instructions'][0]['port'] for b in g['buckets']]) for g in json.load(sys.stdin)['groups'] if g['id'] >= 0x2000]"
```

**Expected:** 3 groups (lf1 → lf2, lf3, lf4), each `ADDED ports ['3', '4']`.

---

## 3. S1: ECMP collision → elephant reroute (2 min) — DEMO (shortened)

**How this differs from the validated experiment** (`phase3_check.run`, inside `run_fabric_suite.py`):
- 30 s instead of 40 s;
- throughput is read at the **sender**, every 2 s. That's fine for steady rates, but the recorded results use the receiver;
- the validated run restarts automatically when the flows do not collide; here you do it by hand.

**REPRODUCE (validated):** `sudo python3 topology/run_fabric_suite.py NEWSET --only S1`.

The client ports come from validated run `S1C_run3`, where both flows hashed onto the **same** spine. The same 5-tuple normally gives the same hash.

**T1:**

```text
h1 iperf3 -c 10.0.0.5 -p 5201 -t 30 --cport 41597 > /tmp/s1_h1.txt &
h2 iperf3 -c 10.0.0.6 -p 5201 -t 30 -i 2 --cport 46872
```

**Expected in T2:**
1. `ELEPHANT` for `h1->h5` and `h2->h6` with the **same** `spine`: the collision;
2. `REROUTE_APPLIED <ms>` about 7–8 s after the start, with `frm`, `to` and the uplink utilization. The ms is the REST call.

**Expected in T1:** h2's flow at about 4.7 Mbps per interval at first, then about 9.5 Mbps.

**If the two `ELEPHANT` lines show different spines,** there is no collision. Say so: ECMP placement is random, which is why the validated suite discards such attempts. After the flow ends, wait about a minute, then use the backup pair from `S1C_run1`:

```text
h1 iperf3 -c 10.0.0.5 -p 5201 -t 30 --cport 52965 > /tmp/s1_h1.txt &
h2 iperf3 -c 10.0.0.6 -p 5201 -t 30 -i 2 --cport 45306
```

If iperf3 reports "Address already in use", the port was reused too soon: wait and retry.

**Say:**
- *Observe:* per-host-pair counting rules on both spines show each flow's spine, and the uplink is above 80% for 3 readings.
- *Decide:* first fit: move one elephant to a spine with headroom; 15 s cooldown; never move a pinned class again.
- *Act:* one higher-priority rule at lf1 pins that host pair to the other uplink.

**Optional B:** restart T2 with `--no-protect --no-reroute` and repeat. The collision stays for the whole run.

**Fallback:** `results/fabric/final/fig_s1_reroute.png`.

---

## 4. S3: incast → class-based meter protection (3 min) — DEMO (shortened, ping only)

**How this differs from the validated experiment** (`phase5_check.run`, 60 s):

| | Validated run | This demo |
|---|---|---|
| Protected (EF) traffic | ping every 0.2 s **and** 1 Mbps UDP (`--tos 0xb8`, port 5301), 0–60 s | **ping only**, 25 s, starting with the elephants |
| Elephants | 2 TCP flows h1→h5, 10–40 s | the same 2 flows, 30 s |
| Measured | latency, UDP loss and jitter, utilization, enforcement effect | the RTT you watch |

So the demo shows latency, not UDP loss or jitter. The client ports come from validated run `S3B/C_run2`, where the elephants split across both spines. That placement produced high unprotected latency.

**REPRODUCE (validated):** `sudo python3 topology/run_fabric_suite.py NEWSET --only S3`.

**B: protection off.** Restart T2:

```bash
cd ~/dcn-project && python3 app/fabric_app.py --no-protect
```

After `INSTALLED`, in T1:

```text
h1 iperf3 -c 10.0.0.5 -p 5201 -t 30 --cport 52420 > /tmp/s3_e1.txt &
h1 iperf3 -c 10.0.0.5 -p 5202 -t 30 --cport 52339 > /tmp/s3_e2.txt &
h2 ping -Q 0xb8 -i 0.2 -c 125 10.0.0.5
```

**Expected:** the EF ping RTT climbs from about 12 ms to roughly 100–200 ms and stays there. The recorded steady average is 188 ms.

**C: protection on.** Wait about a minute, restart T2 with everything on, then repeat the same three T1 commands:

```bash
cd ~/dcn-project && python3 app/fabric_app.py
```

**Expected in T2:**
1. `RESTRICT_APPLIED <ms>` about 7 s after the elephants start. The ms is the REST calls only (recorded 10–24 ms).
2. `RESTRICT_CONFIRMED <ms>` when ONOS reports the meters and rules ADDED, or `RESTRICT_UNCONFIRMED` after 15 s. In the one live run with this check (`audit1/S3C_run1`) ONOS confirmed after 8.7 s, while OVS already had the rules after 2.0 s and the elephants were at the limit after 2.2 s.
3. `RESTRICT_DATAPLANE_UNVERIFIED reason: needs root`: the app runs as a normal user here, so check OVS by hand (T3).
4. After the elephants end, `RESTORE_APPLIED` about 11 s later.

**Expected in T1:** RTT high before the restriction, then back to about 12–13 ms. In the recorded runs the elephants' receiver rate was at the limit 0.3–1.1 s after `RESTRICT_APPLIED` (1 s bins), from `results/fabric/audit_reanalysis.json`.

**Show in T3** (while restricted): the meter and the rules in OVS itself, then ONOS's view of the two protect rules.

```bash
sudo ovs-ofctl -O OpenFlow13 dump-meters lf1
```

```bash
sudo ovs-ofctl -O OpenFlow13 dump-flows lf1 | grep -E "priority=4[23]000"
```

```bash
curl -s -u onos:rocks http://127.0.0.1:8181/onos/v1/flows/application/org.onosproject.dcnprotect | python3 -c "import json,sys; [print(f['deviceId'], f['priority'], f['state'], [c.get('ipDscp', c.get('ip', '')) for c in f['selector']['criteria']], [i['type'] for i in f['treatment']['instructions']]) for f in json.load(sys.stdin)['flows']]"
```

**Expected:** priority 43000 (DSCP 46, EF) → group only; priority 42000 → `meter:N,group:...`; a drop band at rate 6000 kbps.

**Say:**
- *Observe:* host port lf3→h5 above 80% for 3 readings.
- *Decide:* Part 1's state machine, per port and per traffic class.
- *Act:* at the source leaf, non-EF traffic toward h5 goes through a 6 Mbps meter, and EF traffic is exempt.
- *Cost:* the elephants drop from 8.6 to 5.8 Mbps in total.

**Limit to mention:** if the elephants and the ping share one uplink, the unprotected RTT is only about 20 ms. That case is listed as a LIMIT in [`TEST_SCENARIOS.md`](TEST_SCENARIOS.md).

**Fallback:** `results/fabric/final/fig_s3_protect.png`.

---

## 5. S2: link failure → controller repairs the ECMP groups (2 min) — DEMO (shortened)

**How this differs from the validated experiment** (`phase4_check.run_s2`):
- the same 4 flows, but without receiver-side measurement or the automatic placement check;
- you fail and restore the link by hand.

**REPRODUCE (validated):** `sudo python3 topology/run_fabric_suite.py NEWSET --only S2`, or `sudo python3 topology/phase4_check.py --cports 53290,32483,54778,35123`.

**T2:** protection and reroute off (the validated S2 setting):

```bash
cd ~/dcn-project && python3 app/fabric_app.py --no-protect --no-reroute
```

**T1:** four flows (one per host pair, client ports from `final/S2_run1`) plus a fast ping, all in the background:

```text
h1 iperf3 -c 10.0.0.5 -p 5201 -t 40 --cport 53290 > /tmp/s2_1.txt &
h1 iperf3 -c 10.0.0.6 -p 5201 -t 40 --cport 32483 > /tmp/s2_2.txt &
h2 iperf3 -c 10.0.0.5 -p 5202 -t 40 --cport 54778 > /tmp/s2_3.txt &
h2 iperf3 -c 10.0.0.6 -p 5202 -t 40 --cport 35123 > /tmp/s2_4.txt &
h1 ping -i 0.05 -c 700 10.0.0.5 > /tmp/s2_ping.txt &
```

**Check the placement first.** Within about 6 s, T2 prints one `ELEPHANT` line per host pair with its `spine`. In the recorded run this was `h1->h6` and `h2->h5` on sp1, and `h1->h5` and `h2->h6` on sp2.

- **Both spines used (the normal case):** fail **sp1**, the uplink below. The flows on sp2 are the control group: they must keep going.
- **All four on one spine X:** no control flow exists. Fail spine X anyway to show the repair, but say that this run cannot show "the other path is undisturbed". The validated script would have restarted the flows.

```text
link lf1 sp1 down
```

(Use `link lf1 sp2 down` if you are failing sp2.)

**Expected in T2:**
- `LINK_DOWN lf1>sp1`;
- `REPAIR_APPLIED <ms>` about 200–300 ms later, with `changes` listing the removed buckets. Recorded: 6 buckets on 6 groups: lf1's 3 groups, plus the groups of lf2, lf3 and lf4 toward lf1.

**T3:** run the group command from segment 2 again.

**Expected:** each of lf1's 3 groups now shows `ports ['4']`. After failing sp2 instead, they show `['3']`.

About 10 s later:

```text
link lf1 sp1 up
```

**Expected in T2:**
- `LINK_UP_SEEN` (5 s hold-down);
- `FREEZE`: running flows stay on their current spine;
- `LINK_UP`, then `REPAIR_APPLIED` with the buckets added back.

T3 shows `['3', '4']` again. After the ping ends (35 s):

```text
sh tail -2 /tmp/s2_ping.txt
```

**Expected:** a handful of lost pings out of 700, or none if the ping's own hash used the other spine.

**Say:**
- REST SELECT groups have no data-plane failover (ONOS drops `watchPort`). Our controller does it: the dead path is removed in about 0.25 s.
- *An unsuccessful case that was fixed:* re-adding the link used to re-hash running flows and stall one for 1–5 s. The 5 s hold-down and the freeze removed this, at the cost of no rebalancing after recovery.

**Fallback:** `results/fabric/final/fig_s2_failover.png`.

---

## 6. Boundary: leaf partition, an unsuccessful case (1 min, optional) — DEMO

**REPRODUCE (validated, n=1):** `sudo python3 topology/phase4_check.py` (its B6 part).

With the T2 app from segment 5 still running:

```text
link lf1 sp1 down
link lf1 sp2 down
h1 ping -c 3 10.0.0.5
h1 ping -c 3 10.0.0.2
```

**Expected:**
- T2 logs `NO_PATH` for the 6 leaf pairs that involve lf1;
- the ping to h5 (another pod) fails 100%;
- the ping to h2 (same leaf) still works;
- the app keeps running.

Then:

```text
link lf1 sp1 up
link lf1 sp2 up
h1 ping -c 3 10.0.0.5
```

**Expected:** replies again within a few seconds.

**Say:** no controller can route around a partition. The right behaviour is to report it, stay up and recover.

---

## 7. Boundary: the controller goes down (3 min, optional) — DEMO

**REPRODUCE (validated):** `sudo python3 topology/b7b_check.py NEWSET --runs 1` (you stop and start ONOS when asked).

This needs an ONOS stop and start during the talk, so allow about a minute or more for ONOS to come back.

With the app running:

```text
h1 ping -i 0.2 -c 900 10.0.0.5 > /tmp/b7_ping.txt &
```

Stop ONOS in its own terminal:

```bash
cd ~/dcn-project/controller/onos-2.7.0 && ./bin/onos-service stop
```

**Expected:**
- T2 logs `SAMPLE_FAILED` repeatedly;
- the background ping keeps getting replies, because the switches keep forwarding with our rules (secure fail mode). Check with `sh tail -3 /tmp/b7_ping.txt`.

Start ONOS again:

```bash
cd ~/dcn-project/controller/onos-2.7.0 && ./bin/onos-service start
```

**Expected in T2:**
- `LINK_SETTLE`;
- `FLOWS_MISSING`: the restarted ONOS deleted our flows;
- `REINSTALLED` with `mode: flows_only`;
- possibly `STATE_PENDING` while ONOS confirms;
- then `REINSTALL_CONFIRMED`.

**Say:** this was a real weakness, a 20–61 s outage, fixed by re-posting only the flows when the groups survive. Recorded outage now 0.13 / 0.79 s (n=2).

---

## Cleanup

1. Ctrl-C in T2: it removes our flows, groups, protect rules and **our** meters only.
2. `exit` in T1.
3. Then:

   ```bash
   sudo mn -c
   ```

4. Turn `fwd` back on so Part 1 works next time:

   ```bash
   curl -s -u onos:rocks -X POST http://127.0.0.1:8181/onos/v1/applications/org.onosproject.fwd/active > /dev/null
   ```

The app **appends** every event to `results/fabric_log.csv`, and `controller_app.py` appends to `results/controller_log.csv`. Demo events end up there too. They are not part of the validated datasets.
