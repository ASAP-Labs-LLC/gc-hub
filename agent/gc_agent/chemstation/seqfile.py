"""Read-only parsers for ChemStation's on-disk sequence and method files.

Nothing here talks to ChemStation: no macros, no DDE, no window messages,
no writes. Every helper handles corrupt, truncated, or missing files by
returning ``[]`` or ``None``.

* ``parse_s_bytes`` / ``parse_s_file``: Agilent ChemStation ``.S``
  (``REGISTER FILE`` / ``CHPTable`` ``SeqTable1w``) binary sequence tables.
* ``read_acquiring``: ``ACQUIRING.TXT`` in an active sequence data folder.
* ``find_active_sequence``: locate the active sequence folder (checking
  ``recent_data_dir`` first, then ``data_roots`` up to depth 2) and return
  a compact sequence table with per-row ``ended`` / ``running`` / ``waiting``
  states.
* ``parse_injector_method``: read ``I7673.MTH`` and
  ``RapidControl.InstrumentConfig.xml`` inside a ``.M`` method folder to
  report ALS post-washes, slow-plunger, sample-overlap, and a recommended
  ``abort_wait_s``.

Stdlib only, Python 3.9 compatible."""
from __future__ import annotations

import os
import re
import struct
import xml.etree.ElementTree as ET

SEQ_TABLE_MARKER = b"S\x00e\x00q\x00T\x00a\x00b\x00l\x00e\x001\x00w\x00"
PARTIAL_SEQ_MARKER = (
    b"P\x00a\x00r\x00t\x00i\x00a\x00l\x00S\x00e\x00q\x00u\x00e\x00n\x00c\x00e\x00w\x00"
)
MAX_S_BYTES = 16 * 1024 * 1024
MAX_TEXT_BYTES = 1024 * 1024
MAX_ROWS = 500
MAX_COLS = 64
MAX_EXTRA = 32
MAX_STRIDE = 16384
MIN_STRIDE = 210
MAX_SEQ_TABLE_ROWS = 200
MAX_NAME_LEN = 80
MAX_SCAN_DIRS = 100

_CURR_DF_RE = re.compile(r"^\s*CURRDATAFILE\s*:\s*(.*?)\s*$", re.I | re.M)
_POST_A_RE = re.compile(r"SetSolventPostWashes\s+FRONT\s+A\s+(\d+)", re.I)
_POST_B_RE = re.compile(r"SetSolventPostWashes\s+FRONT\s+B\s+(\d+)", re.I)
_PRE_A_RE = re.compile(r"SetSolventPreWashes\s+FRONT\s+A\s+(\d+)", re.I)
_PRE_B_RE = re.compile(r"SetSolventPreWashes\s+FRONT\s+B\s+(\d+)", re.I)
_SAMPLE_WASHES_RE = re.compile(r"SetSampleWashes\s+FRONT\s+(\d+)", re.I)
_SAMPLE_PUMPS_RE = re.compile(r"SetSamplePumps\s+FRONT\s+(\d+)", re.I)
_VISC_DELAY_RE = re.compile(r"SetViscosityDelay\s+FRONT\s+(\d+)", re.I)
_SLOW_PLUNGER_RE = re.compile(r"SetSlowPlungerEnable\s+FRONT\s+(\d+)", re.I)
_OVTR_RE = re.compile(r"^\s*OVTR\s+([0-9eE.+,\-\s]+)$", re.M)
_GCPO_RE = re.compile(r"^\s*GCPO\s+([0-9eE.+,\-\s]+)$", re.M)
_OVSP_RE = re.compile(r"^\s*OVSP\s+([0-9eE.+,\-\s]+)$", re.M)
_XML_OVERLAP_TAG_RE = re.compile(
    r"<(?:\w+:)?SampleOverlap\b[^>]*>\s*(true|false|1|0)\s*</", re.I
)
_XML_OVERLAP_ATTR_RE = re.compile(r'\bSampleOverlap\s*=\s*["\'](true|false|1|0)["\']', re.I)


def _decode_text(data):
    """Decode UTF-16 LE/BE (with or without BOM), UTF-8, or cp1252 text bytes."""
    if data.startswith(b"\xff\xfe"):
        return data[2:].decode("utf-16-le", "replace")
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", "replace")
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    odd = data[1::2]
    if odd and odd.count(0) * 2 >= len(odd):
        return data.decode("utf-16-le", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def _u16z(buf):
    """Null-terminated UTF-16 LE string slice, stripped."""
    return buf.decode("utf-16-le", "ignore").split("\x00", 1)[0].strip()


def _strip_d(name):
    """Strip a trailing ``.D`` suffix (case-insensitive) and whitespace."""
    s = (name or "").strip()
    if s.upper().endswith(".D"):
        s = s[:-2]
    return s.strip()


def _find_child_ci(directory, target_lower):
    """Find a file named ``target_lower`` (case-insensitive) inside ``directory``."""
    try:
        with os.scandir(directory) as it:
            for entry in it:
                if entry.name.lower() == target_lower:
                    try:
                        if entry.is_file():
                            return entry.path
                    except OSError:
                        continue
    except OSError:
        return None
    return None


def _parse_methods(data, after_rows, nrows, cols):
    """Parse out-of-line UTF-16 LE method names from CHPTable's tail section.

    After the fixed-width row buffer, CHPTable serializes one header string (or
    ``0x8000 <id>`` backreference) per column, followed for every ``typ == 3``
    variable-string column by ``nrows + 1`` length-prefixed UTF-16 LE strings
    (``0`` = empty, ``n > 0`` = ``n - 1`` UTF-16 code units). Column 1 is
    ``Method``. Returns a list of ``nrows`` strings/None when exact count
    matches, else ``None``."""
    if after_rows >= len(data) or len(cols) < 2 or cols[1][3] != 3:
        return None
    tail = data[after_rows:]
    ps_pos = tail.find(PARTIAL_SEQ_MARKER)
    chunk = tail[:ps_pos] if ps_pos >= 0 else tail
    off = 0
    clen = len(chunk)
    for col_idx, (_ptr, _coff, _csize, ctyp) in enumerate(cols):
        if off + 2 > clen:
            return None
        tag = struct.unpack_from("<H", chunk, off)[0]
        off += 2
        if tag == 0x8000:
            if off + 2 > clen:
                return None
            off += 2
        elif tag > 0:
            skip = (tag - 1) * 2
            if off + skip > clen:
                return None
            off += skip
        if ctyp == 3:
            vals = []
            for _ in range(nrows + 1):
                if off + 2 > clen:
                    return None
                n = struct.unpack_from("<H", chunk, off)[0]
                off += 2
                if n == 0:
                    vals.append("")
                elif n == 0x8000:
                    if off + 2 > clen:
                        return None
                    off += 2
                    vals.append("")
                else:
                    nbytes = (n - 1) * 2
                    if off + nbytes > clen:
                        return None
                    s = chunk[off:off + nbytes].decode("utf-16-le", "ignore")
                    vals.append(s.split("\x00", 1)[0].strip())
                    off += nbytes
            if col_idx == 1:
                methods = vals[1:]
                return [m or None for m in methods] if len(methods) == nrows else None
    return None


def parse_s_bytes(data):
    """Parse an Agilent ChemStation ``.S`` binary sequence table.

    Returns ``[{"line", "vial", "name", "data_file", "method", "inj",
    "sample_type"}, ...]`` (1-based ``line``), or ``[]`` on empty/corrupt input."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return []
    raw = bytes(data)
    idx = raw.find(SEQ_TABLE_MARKER)
    if idx < 0:
        return []
    pos = idx + len(SEQ_TABLE_MARKER)
    if pos + 31 > len(raw):
        return []
    nrows, _ = struct.unpack_from("<II", raw, pos + 11)
    if not (0 <= nrows <= MAX_ROWS) or nrows == 0:
        return []
    ncols, extra = struct.unpack_from("<HH", raw, pos + 27)
    if not (1 <= ncols <= MAX_COLS) or not (0 <= extra <= MAX_EXTRA):
        return []
    desc_start = pos + 31
    row0 = desc_start + (ncols + extra) * 18 + 0x30
    if row0 > len(raw):
        return []
    cols = []
    for c in range(ncols):
        cols.append(struct.unpack_from("<IHHH", raw, desc_start + c * 18))
    stride = cols[-1][1] + cols[-1][2]
    if stride < MIN_STRIDE or stride > MAX_STRIDE:
        return []
    after_rows = row0 + (nrows + 1) * stride
    if after_rows > len(raw):
        return []

    methods = _parse_methods(raw, after_rows, nrows, cols)
    out = []
    for i in range(1, nrows + 1):
        r = raw[row0 + i * stride : row0 + (i + 1) * stride]
        vial_raw = struct.unpack_from("<i", r, 0)[0]
        vial = vial_raw if 1 <= vial_raw <= 9999 else None
        inj = struct.unpack_from("<h", r, 12)[0]
        stype = struct.unpack_from("<h", r, 36)[0]
        df = _u16z(r[46:46 + 82])
        name = _u16z(r[128:128 + 82])
        method = methods[i - 1] if methods is not None else None
        out.append({
            "line": i,
            "vial": vial,
            "name": name,
            "data_file": df or None,
            "method": method,
            "inj": inj,
            "sample_type": stype,
        })
    return out


def parse_s_file(path):
    """Read and parse a ChemStation ``.S`` file. Never raises; returns ``[]`` on error."""
    if not path:
        return []
    try:
        with open(path, "rb") as fh:
            data = fh.read(MAX_S_BYTES)
    except OSError:
        return []
    return parse_s_bytes(data)


def read_acquiring(seq_dir):
    """Read ``ACQUIRING.TXT`` inside ``seq_dir`` and return the ``CURRDATAFILE``
    basename without ``.D``, or ``None``."""
    if not seq_dir:
        return None
    acq_path = _find_child_ci(str(seq_dir), "acquiring.txt")
    if acq_path is None:
        return None
    try:
        with open(acq_path, "rb") as fh:
            text = _decode_text(fh.read(MAX_TEXT_BYTES))
    except OSError:
        return None
    m = _CURR_DF_RE.search(text)
    if not m:
        return None
    val = m.group(1).strip()
    if not val:
        return None
    # Handle either bare filename (GC2_R000101.D) or full path
    base = re.split(r"[\\/]", val)[-1]
    base = _strip_d(base)
    return base or None


def _acquiring_in_dir(directory):
    """Return ``(dir_path, mtime)`` when ``directory`` contains ``ACQUIRING.TXT``."""
    direct = os.path.join(directory, "ACQUIRING.TXT")
    try:
        st = os.stat(direct)
        if os.path.isfile(direct):
            return directory, st.st_mtime
    except OSError:
        pass
    if os.name == "nt":
        return None
    acq = _find_child_ci(directory, "acquiring.txt")
    if acq is None:
        return None
    try:
        return directory, os.stat(acq).st_mtime
    except OSError:
        return directory, 0.0


def _recent_subdirs(parent, limit=MAX_SCAN_DIRS):
    """Return up to ``limit`` newest non-.D subdirectory paths under ``parent``."""
    dirs = []
    try:
        with os.scandir(parent) as it:
            for e in it:
                if e.name.upper().endswith(".D"):
                    continue
                try:
                    if not e.is_dir():
                        continue
                    mtime = e.stat().st_mtime
                except OSError:
                    continue
                dirs.append((mtime, e.path))
    except OSError:
        return []
    if len(dirs) > limit:
        dirs.sort(key=lambda item: item[0], reverse=True)
        dirs = dirs[:limit]
    return [path for _m, path in dirs]


def _find_acquiring_dir(data_roots, recent_data_dir=None):
    """Check ``recent_data_dir`` first, then scan ``data_roots`` up to depth 2
    (newest ``MAX_SCAN_DIRS`` folders per level) for the newest ``ACQUIRING.TXT``."""
    if recent_data_dir:
        hit = _acquiring_in_dir(str(recent_data_dir))
        if hit is not None:
            return hit[0]

    if isinstance(data_roots, (str, os.PathLike)):
        roots = [str(data_roots)]
    else:
        roots = [str(r) for r in (data_roots or ()) if r]

    best_dir = None
    best_mtime = -1.0

    def _consider(d):
        nonlocal best_dir, best_mtime
        hit = _acquiring_in_dir(d)
        if hit is not None and hit[1] >= best_mtime:
            best_dir, best_mtime = hit[0], hit[1]

    for root in roots:
        _consider(root)
        for p1 in _recent_subdirs(root):
            _consider(p1)
            for p2 in _recent_subdirs(p1):
                _consider(p2)
    return best_dir


def _pick_s_file(seq_dir):
    """Find the ``.S`` file inside ``seq_dir`` (matching folder prefix first,
    else newest ``.S`` by mtime)."""
    candidates = []
    try:
        with os.scandir(seq_dir) as it:
            for e in it:
                if not e.name.lower().endswith(".s"):
                    continue
                try:
                    if not e.is_file():
                        continue
                    mtime = e.stat().st_mtime
                except OSError:
                    continue
                candidates.append((e.name, e.path, mtime))
    except OSError:
        return None
    if not candidates:
        return None
    folder = os.path.basename(os.path.normpath(seq_dir)).lower()
    prefixed = []
    for name, path, mtime in candidates:
        stem = name[:-2].lower()
        if stem and (folder == stem or folder.startswith(stem)):
            prefixed.append((len(stem), mtime, path))
    if prefixed:
        prefixed.sort(reverse=True)
        return prefixed[0][2]
    candidates.sort(key=lambda item: item[2], reverse=True)
    return candidates[0][1]


def find_active_sequence(data_roots, recent_data_dir=None, current_vial=None):
    """Locate the active sequence folder, parse its ``.S`` table, match the
    current row from ``ACQUIRING.TXT`` (or ``current_vial`` fallback when
    ``data_file`` is blank), and return a compact heartbeat ``seq_table`` dict."""
    seq_dir = _find_acquiring_dir(data_roots, recent_data_dir=recent_data_dir)
    if seq_dir is None:
        return None
    s_path = _pick_s_file(seq_dir)
    if s_path is None:
        return None
    rows = parse_s_file(s_path)
    if not rows:
        return None

    curr_df = read_acquiring(seq_dir)
    current_line = None
    if curr_df:
        target = _strip_d(curr_df).casefold()
        for r in rows:
            rdf = _strip_d(r["data_file"])
            if rdf and rdf.casefold() == target:
                current_line = r["line"]
                break
    if current_line is None and current_vial is not None:
        for r in rows:
            if not r["data_file"] and r["vial"] == current_vial:
                current_line = r["line"]
                break
        if current_line is None and not curr_df:
            for r in rows:
                if r["vial"] == current_vial:
                    current_line = r["line"]
                    break

    out_rows = []
    for r in rows[:MAX_SEQ_TABLE_ROWS]:
        line_no = r["line"]
        if current_line is None:
            state = "waiting"
        elif line_no < current_line:
            state = "ended"
        elif line_no == current_line:
            state = "running"
        else:
            state = "waiting"
        out_rows.append({
            "line": line_no,
            "vial": r["vial"],
            "name": (r["name"] or "")[:MAX_NAME_LEN],
            "data_file": r["data_file"],
            "state": state,
        })

    return {
        "name": os.path.basename(s_path),
        "current_line": current_line,
        "total": len(rows),
        "curr_data_file": curr_df,
        "rows": out_rows,
    }


def _parse_bool_text(val):
    if val is None:
        return None
    s = str(val).strip().lower()
    if s in ("true", "1", "yes"):
        return True
    if s in ("false", "0", "no"):
        return False
    return None


def _parse_sample_overlap(xml_path):
    """Extract the boolean value of ``SampleOverlap`` from
    ``RapidControl.InstrumentConfig.xml``, or ``None`` if absent/unreadable."""
    try:
        with open(xml_path, "rb") as fh:
            text = _decode_text(fh.read(MAX_TEXT_BYTES))
    except OSError:
        return None
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        m = _XML_OVERLAP_TAG_RE.search(text) or _XML_OVERLAP_ATTR_RE.search(text)
        return _parse_bool_text(m.group(1)) if m else None
    for el in root.iter():
        local = el.tag.rsplit("}", 1)[-1].lower()
        if local == "sampleoverlap":
            parsed = _parse_bool_text(el.text)
            if parsed is not None:
                return parsed
            for ak, av in el.attrib.items():
                if ak.lower() in ("value", "enabled"):
                    parsed = _parse_bool_text(av)
                    if parsed is not None:
                        return parsed
        for ak, av in el.attrib.items():
            if ak.lower() == "sampleoverlap":
                parsed = _parse_bool_text(av)
                if parsed is not None:
                    return parsed
        name_attr = el.attrib.get("Name") or el.attrib.get("name")
        if name_attr and name_attr.strip().lower() == "sampleoverlap":
            parsed = _parse_bool_text(el.attrib.get("Value") or el.attrib.get("value") or el.text)
            if parsed is not None:
                return parsed
    return None


def parse_injector_method(method_dir):
    """Parse ``I7673.MTH`` and ``RapidControl.InstrumentConfig.xml`` inside
    ``method_dir`` to estimate ALS post-injection timing. Returns ``None`` if
    neither file yields injector metadata."""
    if not method_dir:
        return None
    mdir = str(method_dir)
    if not os.path.isdir(mdir):
        return None

    mth_path = _find_child_ci(mdir, "i7673.mth")
    xml_path = _find_child_ci(mdir, "rapidcontrol.instrumentconfig.xml")

    has_mth = False
    post_a = 0
    post_b = 0
    slow_plunger = 0
    if mth_path is not None:
        try:
            with open(mth_path, "rb") as fh:
                text = _decode_text(fh.read(MAX_TEXT_BYTES))
            has_mth = True
            ma = _POST_A_RE.search(text)
            mb = _POST_B_RE.search(text)
            ms = _SLOW_PLUNGER_RE.search(text)
            if ma:
                post_a = int(ma.group(1))
            if mb:
                post_b = int(mb.group(1))
            if ms:
                slow_plunger = int(ms.group(1))
        except (OSError, ValueError):
            has_mth = False

    overlap = _parse_sample_overlap(xml_path) if xml_path is not None else None
    if not has_mth and overlap is None:
        return None

    rec = max(45, min(180, 25 + (post_a + post_b) * 6 + (15 if slow_plunger else 0)))
    return {
        "post_washes_a": post_a,
        "post_washes_b": post_b,
        "slow_plunger": bool(slow_plunger),
        "sample_overlap": overlap,
        "recommended_abort_wait_s": rec,
    }


def _floats(csv_line):
    out = []
    for tok in csv_line.split(","):
        tok = tok.strip()
        if not tok:
            continue
        try:
            out.append(float(tok))
        except ValueError:
            break
    return out


def parse_method_timings(method_dir):
    """Parse per-phase run durations (minutes) from a ChemStation ``.M`` folder's
    ``IQ1.MTH`` (``OVTR`` oven ramp, ``GCPO`` post-run, ``OVSP`` equilibration) and
    ``I7673.MTH`` (pre-washes/pumps -> injection estimate).

    Returns ``{"run_min", "postrun_min", "equil_min", "notready_min", "inject_min"}``
    (or ``None`` when neither file yields usable timing info). Never raises."""
    if not method_dir:
        return None
    mdir = str(method_dir)
    if not os.path.isdir(mdir):
        return None

    run_min = None
    postrun_min = None
    equil_min = None
    notready_min = None
    inject_min = None

    iq_path = _find_child_ci(mdir, "iq1.mth")
    if iq_path is not None:
        try:
            with open(iq_path, "rb") as fh:
                text = _decode_text(fh.read(MAX_TEXT_BYTES))
            init_temp = None
            max_temp = None
            mo = _OVTR_RE.search(text)
            if mo:
                nums = _floats(mo.group(1))
                if len(nums) >= 2:
                    cur_temp = nums[0]
                    init_temp = cur_temp
                    max_temp = cur_temp
                    total = max(0.0, nums[1])
                    idx = 2
                    while idx + 2 < len(nums):
                        rate = nums[idx]
                        target = nums[idx + 1]
                        hold = nums[idx + 2]
                        if rate <= 0:
                            break
                        total += abs(target - cur_temp) / rate + max(0.0, hold)
                        cur_temp = target
                        if target > max_temp:
                            max_temp = target
                        idx += 3
                    if total > 0:
                        run_min = round(total, 2)
            mp = _GCPO_RE.search(text)
            if mp:
                nums = _floats(mp.group(1))
                if nums:
                    postrun_min = round(max(0.0, nums[0]), 2)
                    if len(nums) >= 2 and max_temp is not None and nums[1] > max_temp:
                        max_temp = nums[1]
            me = _OVSP_RE.search(text)
            if me:
                nums = _floats(me.group(1))
                if nums:
                    equil_min = round(max(0.0, nums[0]), 2)
            if init_temp is not None and max_temp is not None:
                eq = equil_min if equil_min is not None else 0.5
                cool = max(0.0, max_temp - init_temp) / 100.0
                notready_min = round(max(eq, cool + eq), 2)
            elif equil_min is not None and equil_min > 0:
                notready_min = equil_min
        except OSError:
            pass

    mth_path = _find_child_ci(mdir, "i7673.mth")
    if mth_path is not None:
        try:
            with open(mth_path, "rb") as fh:
                text = _decode_text(fh.read(MAX_TEXT_BYTES))
            pre_a = int(_PRE_A_RE.search(text).group(1)) if _PRE_A_RE.search(text) else 0
            pre_b = int(_PRE_B_RE.search(text).group(1)) if _PRE_B_RE.search(text) else 0
            sw = int(_SAMPLE_WASHES_RE.search(text).group(1)) if _SAMPLE_WASHES_RE.search(text) else 0
            sp = int(_SAMPLE_PUMPS_RE.search(text).group(1)) if _SAMPLE_PUMPS_RE.search(text) else 0
            vd = int(_VISC_DELAY_RE.search(text).group(1)) if _VISC_DELAY_RE.search(text) else 0
            sl = int(_SLOW_PLUNGER_RE.search(text).group(1)) if _SLOW_PLUNGER_RE.search(text) else 0
            sec = max(15, (pre_a + pre_b) * 4 + sw * 4 + sp * 2 + vd * 2 + (12 if sl else 5))
            inject_min = round(min(300, sec) / 60.0, 2)
        except (OSError, ValueError):
            pass

    if all(v is None for v in (run_min, postrun_min, equil_min, notready_min, inject_min)):
        return None
    return {
        "run_min": run_min,
        "postrun_min": postrun_min,
        "equil_min": equil_min,
        "notready_min": notready_min,
        "inject_min": inject_min,
    }
