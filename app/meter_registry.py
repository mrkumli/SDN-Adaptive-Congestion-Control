#!/usr/bin/env python3
"""meter_registry.py - which REST meters belong to this project.

ONOS gives every meter created through REST the same appId (org.onosproject.rest), so appId alone cannot tell our
meters from anyone else's. A meter is treated as OURS only if
  (a) it is referenced by a METER instruction of one of our own flow rules (our appId), or
  (b) we recorded its id when we created it (this registry), and its band still matches what we created.
Cleanup deletes only meters that pass one of these tests; any other REST meter is left alone.

The registry survives restarts of our app and of ONOS (after an ONOS restart our REST flows are purged but meters
remain, so (a) no longer finds them). File: app/.state/meters.json = {owner: {device: {meter_id: rate}}}.
"""
import json, os, pwd

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.state', 'meters.json')


def _load():
    try:
        return json.load(open(PATH))
    except (OSError, ValueError):
        return {}


def _save(d):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + '.tmp'
    json.dump(d, open(tmp, 'w'), indent=1)
    os.replace(tmp, PATH)
    user = os.environ.get('SUDO_USER')                  # suites run under sudo: keep the file usable by the user
    if user and os.geteuid() == 0:
        pw = pwd.getpwnam(user)
        for p in (os.path.dirname(PATH), PATH): os.chown(p, pw.pw_uid, pw.pw_gid)


def add(owner, device, meter_id, rate):
    d = _load()
    d.setdefault(owner, {}).setdefault(device, {})[str(int(meter_id))] = rate
    _save(d)


def remove(owner, device, meter_id):
    d = _load()
    if d.get(owner, {}).get(device, {}).pop(str(int(meter_id)), None) is not None:
        _save(d)


def recorded(owner, device):
    """{meter_id (int): rate} recorded for this owner and device."""
    return {int(k): v for k, v in _load().get(owner, {}).get(device, {}).items()}


def referenced(flows):
    """Meter ids used by METER instructions of the given ONOS flow rules (already filtered to our appId)."""
    return {int(i['meterId']) for f in flows for i in f.get('treatment', {}).get('instructions', [])
            if i.get('type') == 'METER'}


def band_rate(meter):
    b = meter.get('bands') or [{}]
    return b[0].get('rate')


def owned(meter, refs, rec):
    """True if this ONOS meter (REST JSON) is ours: referenced by our flows, or recorded with the same band rate."""
    if meter.get('appId') != 'org.onosproject.rest':
        return False
    mid = int(meter['id'])
    if mid in refs:
        return True
    return mid in rec and (rec[mid] is None or band_rate(meter) == rec[mid])
