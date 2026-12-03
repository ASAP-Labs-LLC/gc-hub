"""``python -m gc_agent.chemstation.probe``: phase 0's check of a GC PC's
ChemStation settings. **v9.0.1: it only reads files.**

v9.0.0's probe connected to ChemStation's DDE server and read SYSTEM and
status items; on GC-2 (2026-12-03) its first request timed out and
ChemStation (ChemMain.exe) died with an access violation, twice (DEPLOY.md
"Phase 0"). So this probe never opens DDE, and no flag turns that back on.
Never run an older agent's probe.

It prints, for every ``[PCS,n]`` section of win.ini and of ChemStation.ini,
``_DDEOnLine`` (the DDE service name; on GC-2 it is in ChemStation.ini and
changes every time ChemStation starts), ``InstName``, ``_SEQPATH$``,
``_METHPATH$``, ``_DATAPATH$`` and ``REV``, then a line saying the DDE
requests are disabled. Exit 0 when either file has a ``[PCS,n]`` section,
else 2.

Both files are read with a tolerant line reader rather than configparser:
win.ini can have lines before the first section, duplicate sections and
``%`` signs, which configparser refuses or interpolates. ChemStation.ini is
UTF-16 LE with a BOM on GC-2; UTF-8 and ANSI are read too. Keys match
case-insensitively (GC-2's key is ``_DDEOnLine``).

The bridge's own service lookup (``dde_service_from_win_ini``) reads win.ini
only, on purpose: ChemStation.ini stays out of it until the crash is
understood."""
from __future__ import annotations

import argparse
import os
import sys

from . import rules

MAX_INI_BYTES = 1024 * 1024
REPORT_KEYS = ("_DDEOnLine", "InstName", "_SEQPATH$", "_METHPATH$", "_DATAPATH$", "REV")
DDE_DISABLED_LINE = ("DDE requests: disabled in this version. Reading ChemStation over DDE "
                     "crashed ChemStation on GC-2 during phase 0 (Dec 3); see DEPLOY.md. "
                     "This probe only reads files.")


def _ini_path(name, env=None):
    """The VirtualStore copy of %WINDIR%\\<name> when it exists (Windows
    redirects a non-admin program's writes there), else %WINDIR%'s."""
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA")
    if local:
        virtual = os.path.join(local, "VirtualStore", "Windows", name)
        if os.path.isfile(virtual):
            return virtual
    base = env.get("WINDIR") or env.get("SystemRoot") or "C:\\Windows"
    return os.path.join(base, name)


def win_ini_path(env=None):
    """The VirtualStore copy of win.ini when it exists, else %WINDIR%'s."""
    return _ini_path("win.ini", env)


def chemstation_ini_path(env=None):
    """ChemStation's own ini (GC-2: C:\\Windows\\ChemStation.ini)."""
    return _ini_path("ChemStation.ini", env)


def _decode(data):
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    if len(data) >= 2 and data[0] != 0 and data[1] == 0:        # UTF-16 LE without a BOM
        return data.decode("utf-16-le", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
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


def _read_text(path):
    """The file's text, or None when it can't be read."""
    try:
        with open(path, "rb") as fh:
            return _decode(fh.read(MAX_INI_BYTES))
    except OSError:
        return None


def _pcs(sections):
    out = {}
    for name, keys in sections.items():
        if not name.startswith("pcs,"):
            continue
        try:
            n = int(name[4:])
        except ValueError:
            continue
        out.setdefault(n, keys)
    return dict(sorted(out.items()))


def pcs_sections(path):
    """{instrument number: {key (casefolded): value}} for every [PCS,n] in the
    file at *path* ({} when it can't be read)."""
    text = _read_text(path)
    return {} if text is None else _pcs(read_sections(text))


def dde_services(path=None, env=None):
    """{instrument number: _DDEOnline value} for every [PCS,n] in win.ini."""
    out = {}
    for n, keys in pcs_sections(path or win_ini_path(env)).items():
        v = keys.get("_ddeonline")
        if v:
            out[n] = v
    return out


def dde_service_from_win_ini(instrument, path=None, env=None):
    """The DDE service for ChemStation instrument *instrument*, or None
    (absent, or not a valid service name). win.ini only (see the module)."""
    v = dde_services(path, env).get(instrument)
    return v if v is not None and rules.valid_dde_service(v) else None


def report(label, path, out):
    """Print one file's [PCS,n] sections; True when it has any."""
    text = _read_text(path)
    out.write("%s: %s\n" % (label, path))
    if text is None:
        out.write("  not found or can't be read\n")
        return False
    sections = _pcs(read_sections(text))
    if not sections:
        out.write("  no [PCS,n] section\n")
        return False
    for n, keys in sections.items():
        out.write("  [PCS,%d]\n" % n)
        for key in REPORT_KEYS:
            value = keys.get(key.casefold())
            out.write("    %s=%s\n" % (key, value if value is not None else "(not in this section)"))
    return True


def main(argv=None, env=None, out=None):
    ap = argparse.ArgumentParser(
        prog="python -m gc_agent.chemstation.probe",
        description="Read ChemStation's settings from win.ini and ChemStation.ini. "
                    "Files only: it never talks to ChemStation.")
    ap.add_argument("--win-ini", default=None, help="path to win.ini (default %%WINDIR%%)")
    ap.add_argument("--chemstation-ini", default=None,
                    help="path to ChemStation.ini (default %%WINDIR%%)")
    a = ap.parse_args(argv)
    out = out or sys.stdout
    found = report("win.ini", a.win_ini or win_ini_path(env), out)
    found = report("ChemStation.ini", a.chemstation_ini or chemstation_ini_path(env), out) or found
    out.write(DDE_DISABLED_LINE + "\n")
    return 0 if found else 2


if __name__ == "__main__":
    sys.exit(main())
