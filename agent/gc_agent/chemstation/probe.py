"""``python -m gc_agent.chemstation.probe``: phase 0's read-only check of
ChemStation's DDE server (spec §4, §20 step 2).

It reads the service name from win.ini ``[PCS,<n>]`` ``_DDEOnline`` (never
hard-coded): ``%LOCALAPPDATA%\\VirtualStore\\Windows\\win.ini`` when it exists
(Windows redirects a non-admin program's writes to win.ini there), else
``%WINDIR%\\win.ini``. It connects, reads SYSTEM's Topics,
SysItems and Status and every status variable the poller reads, prints one
line each and exits: 0 connected, 1 no answer, 2 no service name. It never
executes a command.

win.ini is read with a tolerant line reader rather than configparser:
win.ini can have lines before the first section, duplicate sections and
``%`` signs, which configparser refuses or interpolates."""
from __future__ import annotations

import argparse
import os
import sys

from . import rules
from .poller import STATUS_ITEMS
from .transport import TOPIC_CPNOWAIT, TOPIC_SYSTEM, DdeError

SYSTEM_ITEMS = ("Topics", "SysItems", "Status")
MAX_INI_BYTES = 1024 * 1024


def win_ini_path(env=None):
    """The VirtualStore copy of win.ini when it exists, else %WINDIR%'s."""
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA")
    if local:
        virtual = os.path.join(local, "VirtualStore", "Windows", "win.ini")
        if os.path.isfile(virtual):
            return virtual
    base = env.get("WINDIR") or env.get("SystemRoot") or "C:\\Windows"
    return os.path.join(base, "win.ini")


def _decode(data):
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    return data.decode("cp1252", "replace")


def read_sections(text):
    """{section (spaces removed, casefolded): {key (casefolded): value}}.
    Lines outside a section, comments and lines without '=' are skipped;
    for a duplicate section or key the first value wins."""
    out = {}
    cur = None
    for line in text.splitlines():
        s = line.strip()
        if not s or s[0] in ";#":
            continue
        if s.startswith("[") and s.endswith("]"):
            cur = out.setdefault(s[1:-1].replace(" ", "").casefold(), {})
            continue
        if cur is None or "=" not in s:
            continue
        k, v = s.split("=", 1)
        cur.setdefault(k.strip().casefold(), v.strip())
    return out


def dde_services(path=None, env=None):
    """{instrument number: _DDEOnline value} for every [PCS,n] in win.ini."""
    p = path or win_ini_path(env)
    try:
        with open(p, "rb") as fh:
            data = fh.read(MAX_INI_BYTES)
    except OSError:
        return {}
    out = {}
    for name, keys in read_sections(_decode(data)).items():
        if not name.startswith("pcs,"):
            continue
        try:
            n = int(name[4:])
        except ValueError:
            continue
        v = keys.get("_ddeonline")
        if v:
            out[n] = v
    return out


def dde_service_from_win_ini(instrument, path=None, env=None):
    """The DDE service for ChemStation instrument *instrument*, or None
    (absent, or not a valid service name)."""
    v = dde_services(path, env).get(instrument)
    return v if v is not None and rules.valid_dde_service(v) else None


def _read(t, topic, item, label, out):
    try:
        v = t.request(topic, item)
    except DdeError as exc:
        out.write("%-22s ERROR %s: %s\n" % (label, type(exc).__name__, exc))
        return None
    out.write("%-22s %s\n" % (label, v))
    return v


def run(t, out):
    """Read SYSTEM's items and the status variables, one line each.
    Returns {label: value or None}. Never executes."""
    got = {}
    for item in SYSTEM_ITEMS:
        label = "SYSTEM " + item
        got[label] = _read(t, TOPIC_SYSTEM, item, label, out)
    for _key, item in STATUS_ITEMS:
        got[item] = _read(t, TOPIC_CPNOWAIT, item, item, out)
    return got


def main(argv=None, transport_factory=None, env=None, out=None):
    ap = argparse.ArgumentParser(prog="python -m gc_agent.chemstation.probe",
                                 description="Read-only check of ChemStation's DDE server.")
    ap.add_argument("--instrument", type=int, default=1, help="ChemStation instrument (1-8)")
    ap.add_argument("--service", default=None, help="DDE service name (default: win.ini)")
    ap.add_argument("--win-ini", default=None, help="path to win.ini (default %%WINDIR%%)")
    a = ap.parse_args(argv)
    out = out or sys.stdout
    if not rules.valid_instrument_number(a.instrument):
        out.write("--instrument must be 1-8\n")
        return 2
    path = a.win_ini or win_ini_path(env)
    services = dde_services(path)
    out.write("win.ini: %s\n" % path)
    if services:
        for n in sorted(services):
            out.write("  [PCS,%d] _DDEOnline=%s\n" % (n, services[n]))
    else:
        out.write("  no [PCS,n] section with _DDEOnline\n")
    service = a.service if a.service is not None else services.get(a.instrument)
    if not service or not rules.valid_dde_service(service):
        out.write("no usable DDE service name for instrument %d\n" % a.instrument)
        return 2
    out.write("service: %s\n" % service)
    if transport_factory is None:
        from .dde import DdeTransport
        transport_factory = DdeTransport
    try:
        t = transport_factory(service)
    except DdeError as exc:
        out.write("cannot start DDE: %s\n" % exc)
        return 1
    try:
        got = run(t, out)
    finally:
        t.close()
    ok = got.get("SYSTEM Status") is not None
    out.write("result: %s\n" % ("connected" if ok else "no answer from ChemStation"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
