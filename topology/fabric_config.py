r"""fabric_config.py - single source of truth for the Part 2-3 rail-optimized leaf-spine fabric.

Everything that describes the fabric lives here: switches, hosts, pinned ports, bandwidths,
traffic classes. topology/fabric.py builds Mininet from it; the controller (Phase 2+) must
read capacities and classes from here and DISCOVER ports/links from ONOS (never hard-code them).

  sp1 (0101)  sp2 (0102)          spines: port i -> lf<i>
     |  \  /  |                   leaves: p1,p2 -> hosts, p3 -> sp1, p4 -> sp2
  lf1  lf2  lf3  lf4              leaf = (pod, rail)
  h1h2 h3h4 h5h6 h7h8             each host = one GPU/NIC; server p<pod>-<A|B> = the two NICs of one server

Design decisions (user, 2026-11-30): 10 Mbps access + uplinks (1:1 non-blocking), max_queue_size 100,
our app owns forwarding from Phase 2 (fwd off, static ARP). See docs/PARTS_2_3_ANALYSIS.md §4.2.
"""

ACCESS_BW = 10          # Mbps, host <-> leaf
UPLINK_BW = 10          # Mbps, leaf <-> spine
ACCESS_DELAY = '1ms'
UPLINK_DELAY = '2ms'    # RTT across the fabric (4 links each way) ~ 12 ms incl. access links
QUEUE_PKTS = 100        # explicit max_queue_size on every link (Part 1 used Mininet's deep default)

CONTROLLER_IP, CONTROLLER_PORT = '127.0.0.1', 6653

SPINES = {'sp1': '0000000000000101', 'sp2': '0000000000000102'}
LEAVES = {  # name: (dpid, pod, rail)
    'lf1': ('0000000000000201', 1, 1),
    'lf2': ('0000000000000202', 1, 2),
    'lf3': ('0000000000000203', 2, 1),
    'lf4': ('0000000000000204', 2, 2),
}
LEAF_UPLINK_PORT = {'sp1': 3, 'sp2': 4}              # leaf port toward each spine
SPINE_DOWN_PORT = {'lf1': 1, 'lf2': 2, 'lf3': 3, 'lf4': 4}  # spine port toward each leaf

# name: (ip, mac, leaf, leaf_port, server)
HOSTS = {
    'h1': ('10.0.0.1', '00:00:00:00:00:01', 'lf1', 1, 'p1-A'),
    'h2': ('10.0.0.2', '00:00:00:00:00:02', 'lf1', 2, 'p1-B'),
    'h3': ('10.0.0.3', '00:00:00:00:00:03', 'lf2', 1, 'p1-A'),
    'h4': ('10.0.0.4', '00:00:00:00:00:04', 'lf2', 2, 'p1-B'),
    'h5': ('10.0.0.5', '00:00:00:00:00:05', 'lf3', 1, 'p2-A'),
    'h6': ('10.0.0.6', '00:00:00:00:00:06', 'lf3', 2, 'p2-B'),
    'h7': ('10.0.0.7', '00:00:00:00:00:07', 'lf4', 1, 'p2-A'),
    'h8': ('10.0.0.8', '00:00:00:00:00:08', 'lf4', 2, 'p2-B'),
}
PREFIX_LEN = 24

# Traffic classes (used from Phase 2 on). The controller never sees packets (REST only),
# so flows are identified by predefined classes, not learned.
# Elephant class = ALL TCP traffic of one host pair in the same-rail traffic matrix (app/elephants.py matches
# ipv4 src/dst + IP_PROTO 6, no TCP ports). Several TCP connections of one pair are counted as one class.
# (Phase 7 audit: an unused ELEPHANT_TCP_PORTS = 5201-5210 was removed; it suggested port matching that never existed.)
ELEPHANT_THRESHOLD_MBPS = 0.1 * ACCESS_BW   # 10% of the NIC (Hedera-inspired)
PROTECTED_DSCP = 46                     # EF: ping -Q 0xb8 / iperf3 --tos 0xb8. Protection classifies by DSCP ONLY.
PROTECTED_UDP_PORT = 5301               # port of the protected UDP TEST stream (traffic generation only, not matched)

# Phase 5 meter protection: when a monitored port is congested, non-EF traffic toward it is limited at its
# source leaf to RESTRICT_FRACTION x that port's capacity (Part 1 equivalent: 2 x 3 Mbps = 0.6 x 10 Mbps).
RESTRICT_FRACTION = 0.6

# OpenFlow group ids owned by our app start here (the Phase 0b spike left group 4097 = 0x1001
# PENDING_DELETE in ONOS on of:0000000000000201; stay clear of it).
GROUP_ID_BASE = 0x2000


def dev(name):
    """ONOS device id of a switch name."""
    dpid = SPINES.get(name) or LEAVES[name][0]
    return 'of:' + dpid


def switch_links():
    """Expected inter-switch links as (leaf, leaf_port, spine, spine_port); 8 physical = 16 directed."""
    return [(lf, LEAF_UPLINK_PORT[sp], sp, SPINE_DOWN_PORT[lf]) for lf in LEAVES for sp in SPINES]


def host_links():
    """Leaf -> host (downlink) ports as (leaf, host, leaf_port). Taken from this file: with fwd off and static
    ARP, ONOS does not learn hosts, so these ports cannot be discovered."""
    return [(lf, h, port) for h, (_, _, lf, port, _) in HOSTS.items()]


def same_rail_leaves(leaf):
    """Other leaves on the same rail (the only cross-leaf traffic in our matrix; cross-rail is excluded, §4.1)."""
    return [l for l, (_, _, r) in LEAVES.items() if r == LEAVES[leaf][2] and l != leaf]
