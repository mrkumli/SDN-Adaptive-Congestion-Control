# Live demonstration runbook

This is a script for the Task 2 live demo. It shows the controller **observing** the network, **deciding** and **acting**, live, in both parts of the project. Every segment uses the same settings as the validated runs, so what the audience sees should match the recorded results in [`TEST_SCENARIOS.md`](TEST_SCENARIOS.md).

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
- **T3:** REST checks (`curl`), to show what the controller changed in the switches.

**What to say at each decision:** *observe* (the reading or event), *decide* (the rule), *act* (the OpenFlow change), *effect* (the measurement).

**If a live step misbehaves:** say so, then show the recorded figure named in that segment. All of them are in `results/`.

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

## 1. Part 1: congestion detection and meter restriction (3 min)

**T1:**

```bash
cd ~/dcn-project/topology && sudo python3 network.py
```

At `mininet>`, start the servers:

```text
pingall
h4 iperf3 -s -D -p 5201
h5 iperf3 -s -D -p 5201
```

**B: no control (controller not running).** Start the bulk traffic, then ping from the protected host:

```text
h1 iperf3 -c 10.0.0.4 -p 5201 -t 25 > /dev/null &
h3 iperf3 -c 10.0.0.5 -p 5201 -t 25 > /dev/null &
h2 ping -c 75 -i 0.2 10.0.0.4
```

- **Expected:** RTT climbs from about 10 ms to several hundred ms or more, with losses. The recorded average over the steady window (22–40 s) is 1,481 ms with 17.8% loss; this shorter demo may not reach that.

**C: with control.** In **T2**:

```bash
cd ~/dcn-project && python3 app/controller_app.py
```

- It prints one line per reading: rate, utilization and state.
- Wait about 30 s after B's bulk traffic has ended, then repeat the three traffic commands in T1.

**Expected in T2:**
- utilization above 80% for 3 readings → `RESTRICTED ... RESTRICT_APPLIED` about 7 s after the bulk traffic starts;
- after the bulk traffic ends → `RESTORE_APPLIED` about 11 s later.

**Expected in T1:** RTT is high for the first seconds, then drops back to about 10 ms once the meters are applied. The recorded average is 10.6 ms with 0% loss.

**Say:**
- *Observe:* ONOS port counters every 2 s.
- *Decide:* above 80% for 3 readings; recovery only below 50% for 5 readings, after a cooldown, and only if the restricted hosts no longer offer too much traffic.
- *Act:* a 3 Mbps OpenFlow meter on each bulk sender.

**Show in T3** (while the restriction is on):

```bash
curl -s -u onos:rocks http://127.0.0.1:8181/onos/v1/meters | python3 -m json.tool | grep -E '"deviceId"|"rate"|"unit"'
```

**Close Part 1:**
- Ctrl-C in T2; it removes any restriction.
- `exit` in T1.
- Then:

  ```bash
  sudo mn -c
  ```

  ```bash
  curl -s -u onos:rocks -X DELETE http://127.0.0.1:8181/onos/v1/applications/org.onosproject.fwd/active > /dev/null
  ```

**Fallback:** `results/fig2_rtt_timeline.png`.

---

## 2. Fabric up (1 min)

**T1:**

```bash
cd ~/dcn-project && sudo python3 topology/fabric.py --static-arp
```

At `mininet>`, start the iperf3 servers used in segments 3–5:

```text
h5 iperf3 -s -D -p 5201
h5 iperf3 -s -D -p 5202
h6 iperf3 -s -D -p 5201
```

**T2:** start the app with rerouting on and protection off, the validated S1 configuration:

```bash
cd ~/dcn-project && python3 app/fabric_app.py --no-protect
```

**Expected in T2:** an `INSTALLED` line with `groups: 12`, `flows: 48` and the counting rules. Then in T1:

```text
pingall
```

**Expected in T1:** 0% loss. ONOS `fwd` is off, so every packet follows the rules our app installed.

**Show in T3:** lf1's ECMP groups and the uplink ports they spread traffic over. Port 3 goes to sp1 and port 4 to sp2.

```bash
curl -s -u onos:rocks http://127.0.0.1:8181/onos/v1/groups/of:0000000000000201 | python3 -c "import json,sys; [print(hex(g['id']), g['state'], 'ports', [b['treatment']['instructions'][0]['port'] for b in g['buckets']]) for g in json.load(sys.stdin)['groups'] if g['id'] >= 0x2000]"
```

**Say:**
- The topology: 2 spines, 4 leaves, 8 hosts.
- Same-rail traffic from lf1 to lf3 has 2 equal-cost paths.
- The app learns the links from ONOS and spreads flows over both spines with SELECT groups.

---

## 3. S1: ECMP collision → elephant reroute (2 min)

The two client ports below are from a validated run (`S1C_run3`) where both flows hashed onto the **same** spine. The same 5-tuple normally gives the same hash.

**T1:** start the first flow in the background, then the second in the foreground:

```text
h1 iperf3 -c 10.0.0.5 -p 5201 -t 30 --cport 41597 > /tmp/s1_h1.txt &
h2 iperf3 -c 10.0.0.6 -p 5201 -t 30 -i 2 --cport 46872
```

**Expected in T2:**
1. `ELEPHANT` for `h1->h5` and `h2->h6` with the **same** `spine`. That is the collision.
2. `REROUTE_APPLIED` about 7–8 s after the start, with `frm` / `to` and the uplink utilization.

**Expected in T1:** the h2 flow reports about 4.7 Mbps per 2 s interval at first, and about 9.5 Mbps after the reroute.

**Say:**
- *Observe:* per-host-pair counting rules on both spines show which spine each flow uses, and the uplink is above 80% for 3 readings.
- *Decide:* first fit: move one elephant to a spine with headroom; 15 s cooldown; never move a pinned flow again.
- *Act:* one higher-priority flow rule at lf1 pins that flow to the other uplink.
- *Effect:* both flows run near 10 Mbps.

**If the two `ELEPHANT` lines show different spines,** there is no collision this time. Say so: ECMP placement is random, which is why the suite discards such attempts. Repeat after the flow ends with another pair:

```text
h1 iperf3 -c 10.0.0.5 -p 5201 -t 30 --cport 52965 > /tmp/s1_h1.txt &
h2 iperf3 -c 10.0.0.6 -p 5201 -t 30 -i 2 --cport 45306
```

This pair is from `S1C_run1`. The client throughput is measured at the **sender**: it's fine for steady rates, but the recorded results use the receiver.

**Optional B (without reroute):**
- Restart T2 with `--no-protect --no-reroute` and repeat. The collision then stays at about 4.7 Mbps per flow for the whole run.
- Wait about a minute before reusing a client port. If iperf3 reports "Address already in use", wait and retry.

**Fallback:** `results/fabric/final/fig_s1_reroute.png`.

---

## 4. S3: incast → class-based meter protection (3 min)

Two TCP elephants h1→h5 fill h5's port. The protected traffic h2→h5 is marked **DSCP EF** (`-Q 0xb8`). The client ports are from validated run `S3B/C_run2`, where the elephants split across both spines. That placement produced high unprotected latency.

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

**Expected:** the EF ping RTT climbs from about 12 ms to roughly 100–200 ms and stays there while the elephants run. The recorded steady average is 188 ms.

**C: protection on.** Wait about a minute, then restart T2 with everything on:

```bash
cd ~/dcn-project && python3 app/fabric_app.py
```

Repeat the same three T1 commands.

**Expected in T2:**
1. `RESTRICT_APPLIED` about 7 s after the elephants start. It is usually followed by `RESTRICT_UNCONFIRMED`: ONOS takes more than 4 s to mark the rules ADDED, but the switch enforces them already, which is why the RTT drops (all recorded C runs show this);
2. after the elephants end, `RESTORE_APPLIED` about 11 s later.

**Expected in T1:** the RTT is high before the restriction, then back to about 12–13 ms. The recorded value is 12.58 ms with 0% UDP loss.

**Show in T3** (while restricted): the meter on lf1 and the two protect rules, EF exempt at priority 43000 and everything else metered at 42000.

```bash
curl -s -u onos:rocks http://127.0.0.1:8181/onos/v1/meters/of:0000000000000201 | python3 -m json.tool | grep -E '"id"|"rate"|"unit"|"state"'
```

```bash
curl -s -u onos:rocks http://127.0.0.1:8181/onos/v1/flows/application/org.onosproject.dcnprotect | python3 -c "import json,sys; [print(f['deviceId'], f['priority'], [c.get('ipDscp', c.get('ip', '')) for c in f['selector']['criteria']], [i['type'] for i in f['treatment']['instructions']]) for f in json.load(sys.stdin)['flows']]"
```

**Say:**
- *Observe:* the host port lf3→h5 is above 80% for 3 readings.
- *Decide:* Part 1's state machine, now per port and per traffic class.
- *Act:* at the source leaf, non-EF traffic toward h5 goes through a 6 Mbps meter, and EF traffic is exempt.
- *Effect:* latency for the protected class recovers.
- *Cost:* the elephants drop from 8.6 to 5.8 Mbps in total.

**Be honest about the limit:** if the elephants and the ping happen to share one uplink, the unprotected RTT is only about 20 ms. That case is the S3 limit in [`TEST_SCENARIOS.md`](TEST_SCENARIOS.md).

**Fallback:** `results/fabric/final/fig_s3_protect.png`.

---

## 5. S2: link failure → controller repairs the ECMP groups (2 min)

**T2:** restart with protection and reroute off, the validated S2 configuration:

```bash
cd ~/dcn-project && python3 app/fabric_app.py --no-protect --no-reroute
```

**T1:** two flows plus a fast ping, all in the background:

```text
h1 iperf3 -c 10.0.0.5 -p 5201 -t 40 > /tmp/s2_h1.txt &
h2 iperf3 -c 10.0.0.6 -p 5201 -t 40 > /tmp/s2_h2.txt &
h1 ping -i 0.05 -c 700 10.0.0.5 > /tmp/s2_ping.txt &
```

- T2 prints `ELEPHANT` lines that name each flow's spine.
- Fail an uplink that carries traffic: below we use sp1. If both flows are on sp2, use `lf1 sp2` instead.

```text
link lf1 sp1 down
```

**Expected in T2:**
- `LINK_DOWN lf1>sp1`;
- `REPAIR_APPLIED` about 200–300 ms later, with `changes` listing the removed buckets.

Run the **T3** group command from segment 2 again: lf1's groups now list only port 4.

About 10 s later:

```text
link lf1 sp1 up
```

**Expected in T2:**
- `LINK_UP_SEEN` (5 s hold-down);
- `FREEZE`: running flows stay on their spine;
- `LINK_UP`, `REPAIR_APPLIED` with the buckets added back.

The T3 command shows ports 3 and 4 again. After the ping ends (35 s), in T1:

```text
sh tail -2 /tmp/s2_ping.txt
```

**Expected:** a handful of lost pings out of 700 (the recorded longest gap is 0.12 s), or none if the ping used the other spine.

**Say:**
- REST SELECT groups have no data-plane failover (the spike showed ONOS drops `watchPort`). Our controller does it: the dead path is removed in about 0.25 s.
- *Unsuccessful case that was fixed:* re-adding the link used to re-hash running flows and stall one for 1–5 s. The 5 s hold-down and the freeze removed this, at the cost of no rebalancing after recovery.

**Fallback:** `results/fabric/final/fig_s2_failover.png`.

---

## 6. Boundary: leaf partition, an unsuccessful case (1 min, optional)

With the T2 app still running from segment 5:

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

**Say:** no controller can route around a partition. The right behaviour is to report it, stay up and recover, and that is what happens. This was measured once (B6).

---

## 7. Boundary: the controller goes down (3 min, optional)

This needs an ONOS stop and start during the talk, so allow time for ONOS to come back (about a minute or more).

With the app running and a ping in the background:

```text
h1 ping -i 0.2 -c 900 10.0.0.5 > /tmp/b7_ping.txt &
```

Stop ONOS in its own terminal:

```bash
cd ~/dcn-project/controller/onos-2.7.0 && ./bin/onos-service stop
```

**Expected:**
- T2 logs `SAMPLE_FAILED` repeatedly;
- the background ping keeps getting replies, because the switches keep forwarding with our rules (secure fail mode). Check in T1 with `sh tail -3 /tmp/b7_ping.txt`.

Start ONOS again:

```bash
cd ~/dcn-project/controller/onos-2.7.0 && ./bin/onos-service start
```

**Expected in T2:**
- `LINK_SETTLE`;
- `FLOWS_MISSING`: the restarted ONOS deleted our flows;
- `REINSTALLED` with `mode: flows_only`, then `REINSTALL_CONFIRMED`.

**Say:** this was a real weakness, a 20–61 s outage, fixed by re-posting only the flows when the groups survive. The recorded outage is now 0.13 / 0.79 s.

---

## Cleanup

1. Ctrl-C in T2: it removes our flows, groups, meters and protect rules.
2. `exit` in T1.
3. Then:

   ```bash
   sudo mn -c
   ```

4. Turn `fwd` back on so Part 1 works next time:

   ```bash
   curl -s -u onos:rocks -X POST http://127.0.0.1:8181/onos/v1/applications/org.onosproject.fwd/active > /dev/null
   ```

The app **appends** every event to `results/fabric_log.csv`, and `controller_app.py` appends to `results/controller_log.csv`. Demo events end up there too. They are not part of the validated datasets in `results/final/` and `results/fabric/final/`.
