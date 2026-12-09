"""Read-only ChemStation .S sequence file, ACQUIRING.TXT, and injector method
parsers (``gc_agent.chemstation.seqfile``)."""
from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

from gc_agent.chemstation import seqfile

SCRATCH = Path("/Users/rynatical/.gemini/antigravity-cli/brain/"
               "46b48df6-01aa-4611-a329-300183ffd9d7/scratch")
GC2_S = SCRATCH / "gc2_DEF_GC1.S"
GC1_S = SCRATCH / "gc1_sample.S"


def _make_s_bytes(rows, methods=None, ncols=22, extra=4, stride=572,
                  include_partial=True):
    """Build a synthetic ChemStation .S binary blob matching the verified
    SeqTable1w CHPTable layout."""
    header = b"REGISTER FILE\x00\x00" + b"\x00" * 32
    marker = b"S\x00e\x00q\x00T\x00a\x00b\x00l\x00e\x001\x00w\x00"
    nrows = len(rows)
    # 11 bytes padding after marker, then <II (nrows, unk), then 8 bytes padding, then <HH (ncols, extra)
    meta = b"\x00" * 11 + struct.pack("<II", nrows, 540) + b"\x00" * 8 + struct.pack("<HH", ncols, extra)
    # ncols + extra column descriptors (18 bytes each); col 1 is typ=3 (Method), last col ends at stride
    col_descs = bytearray()
    for c in range(ncols + extra):
        if c == 0:
            off, size, typ = 0, 4, 13
        elif c == 1:
            off, size, typ = 4, 4, 3
        elif c == 3:
            off, size, typ = 12, 2, 11
        elif c == 5:
            off, size, typ = 36, 2, 11
        elif c == 10:
            off, size, typ = 46, 82, 2
        elif c == 11:
            off, size, typ = 128, 82, 2
        elif c == ncols - 1:
            off, size, typ = stride - 4, 4, 13
        else:
            off, size, typ = 210, 4, 2
        col_descs += struct.pack("<IHHH", 0x1000 + c, off, size, typ) + b"\x00" * 8

    gap = b"\x00" * 0x30
    # Row 0 (header/template row) + rows 1..nrows
    row_buf = bytearray((nrows + 1) * stride)
    struct.pack_into("<i", row_buf, 0, -1)
    struct.pack_into("<h", row_buf, 12, -1)
    for idx, r in enumerate(rows, 1):
        base = idx * stride
        struct.pack_into("<i", row_buf, base + 0, r.get("vial", -1))
        struct.pack_into("<h", row_buf, base + 12, r.get("inj", 1))
        struct.pack_into("<h", row_buf, base + 36, r.get("sample_type", 1))
        df_b = (r.get("data_file") or "").encode("utf-16-le")[:80]
        row_buf[base + 46 : base + 46 + len(df_b)] = df_b
        nm_b = (r.get("name") or "").encode("utf-16-le")[:80]
        row_buf[base + 128 : base + 128 + len(nm_b)] = nm_b

    tail = bytearray()
    if methods is not None:
        # Col 0 backref
        tail += struct.pack("<HH", 0x8000, 0x21)
        # Col 1 (Method, typ=3) backref + (nrows + 1) length-prefixed UTF-16LE strings
        tail += struct.pack("<HH", 0x8000, 0x22)
        tail += struct.pack("<H", 0)  # row 0 empty
        for m in methods:
            if m:
                enc = m.encode("utf-16-le")
                tail += struct.pack("<H", len(m) + 1) + enc
            else:
                tail += struct.pack("<H", 0)
        for c in range(2, ncols):
            tail += struct.pack("<HH", 0x8000, 0x21 + c)
    if include_partial:
        tail += b"P\x00a\x00r\x00t\x00i\x00a\x00l\x00S\x00e\x00q\x00u\x00e\x00n\x00c\x00e\x00w\x00"
        tail += b"\x00" * 32

    return bytes(header + marker + meta + col_descs + gap + row_buf + tail)


# ── parse_s_bytes / parse_s_file ─────────────────────────────────────────────

def test_parse_synthetic_s_bytes():
    data = _make_s_bytes(
        [
            {"vial": 1, "name": "Blank", "data_file": "GC2_R000001", "inj": 1, "sample_type": 1},
            {"vial": 2, "name": "AF26", "data_file": "GC2_R000002", "inj": 2, "sample_type": 2},
            {"vial": 0, "name": "NoVial", "data_file": "", "inj": 1, "sample_type": 1},
        ],
        methods=["SIMDISTB", "D2887", ""],
    )
    rows = seqfile.parse_s_bytes(data)
    assert rows == [
        {"line": 1, "vial": 1, "name": "Blank", "data_file": "GC2_R000001",
         "method": "SIMDISTB", "inj": 1, "sample_type": 1},
        {"line": 2, "vial": 2, "name": "AF26", "data_file": "GC2_R000002",
         "method": "D2887", "inj": 2, "sample_type": 2},
        {"line": 3, "vial": None, "name": "NoVial", "data_file": None,
         "method": None, "inj": 1, "sample_type": 1},
    ]


def test_parse_s_bytes_without_method_tail_returns_none_methods():
    data = _make_s_bytes(
        [{"vial": 5, "name": "S5", "data_file": "R5"}],
        methods=None,
    )
    rows = seqfile.parse_s_bytes(data)
    assert len(rows) == 1
    assert rows[0]["vial"] == 5 and rows[0]["name"] == "S5"
    assert rows[0]["data_file"] == "R5" and rows[0]["method"] is None


@pytest.mark.parametrize("bad", [
    b"",
    b"not a sequence file at all",
    b"S\x00e\x00q\x00T\x00a\x00b\x00l\x00e\x001\x00w\x00",
    b"S\x00e\x00q\x00T\x00a\x00b\x00l\x00e\x001\x00w\x00" + b"\x00" * 50,
    _make_s_bytes([{"vial": 1, "name": "A"}])[:500],          # truncated mid-table
    _make_s_bytes([], methods=[]),                             # 0 rows
], ids=["empty", "garbage", "marker_only", "short_header", "truncated", "zero_rows"])
def test_parse_s_bytes_malformed_or_empty_returns_empty_list(bad):
    assert seqfile.parse_s_bytes(bad) == []


def test_parse_s_file_missing_and_valid(tmp_path):
    assert seqfile.parse_s_file(tmp_path / "missing.S") == []
    p = tmp_path / "TEST.S"
    p.write_bytes(_make_s_bytes([{"vial": 7, "name": "Sample7", "data_file": "S007"}],
                                methods=["SIMDISTB"]))
    rows = seqfile.parse_s_file(p)
    assert len(rows) == 1 and rows[0]["vial"] == 7 and rows[0]["method"] == "SIMDISTB"


@pytest.mark.skipif(not GC2_S.is_file(), reason="real GC-2 .S scratch fixture not present")
def test_parse_real_gc2_s_file():
    rows = seqfile.parse_s_file(GC2_S)
    assert len(rows) == 12
    assert rows[0] == {
        "line": 1, "vial": 39, "name": "44430", "data_file": "GC2_R000099",
        "method": "SIMDISTB", "inj": 1, "sample_type": 1,
    }
    assert rows[-1] == {
        "line": 12, "vial": 50, "name": "44441", "data_file": "GC2_R000110",
        "method": "SIMDISTB", "inj": 1, "sample_type": 1,
    }
    assert [r["vial"] for r in rows] == list(range(39, 51))
    assert all(r["method"] == "SIMDISTB" for r in rows)


@pytest.mark.skipif(not GC1_S.is_file(), reason="real GC-1 .S scratch fixture not present")
def test_parse_real_gc1_s_file():
    rows = seqfile.parse_s_file(GC1_S)
    assert len(rows) == 59
    assert rows[0] == {
        "line": 1, "vial": 1, "name": "Blank", "data_file": None,
        "method": "SIMDISTB", "inj": 1, "sample_type": 1,
    }
    assert rows[1] == {
        "line": 2, "vial": 2, "name": "ASTM", "data_file": None,
        "method": "SIMDISTB", "inj": 1, "sample_type": 1,
    }
    assert rows[-1] == {
        "line": 59, "vial": 59, "name": "24054", "data_file": None,
        "method": "SIMDISTB", "inj": 1, "sample_type": 1,
    }
    assert all(r["method"] == "SIMDISTB" for r in rows)


# ── read_acquiring ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("encoding,text,expected", [
    ("utf-16", "CURRDATAFILE:GC2_R000101.D\r\n", "GC2_R000101"),
    ("utf-16-le", "HEADER\r\nCURRDATAFILE: GC2_R000102.d \r\n", "GC2_R000102"),
    ("cp1252", "CURRDATAFILE:003F0301\r\n", "003F0301"),
    ("utf-8", "CURRDATAFILE:C:\\CHEM32\\1\\DATA\\SEQ\\MY_RUN.D\n", "MY_RUN"),
    ("utf-8", "OTHER:foo\n", None),
    ("utf-8", "CURRDATAFILE:   \n", None),
])
def test_read_acquiring(tmp_path, encoding, text, expected):
    (tmp_path / "ACQUIRING.TXT").write_bytes(text.encode(encoding))
    assert seqfile.read_acquiring(tmp_path) == expected


def test_read_acquiring_missing_or_lowercase(tmp_path):
    assert seqfile.read_acquiring(tmp_path) is None
    assert seqfile.read_acquiring(tmp_path / "nope") is None
    (tmp_path / "acquiring.txt").write_text("CURRDATAFILE:LOWER01.D\n", encoding="ascii")
    assert seqfile.read_acquiring(tmp_path) == "LOWER01"


# ── find_active_sequence ─────────────────────────────────────────────────────

def test_find_active_sequence_prefers_recent_data_dir_and_marks_states(tmp_path):
    root = tmp_path / "DATA"
    older = root / "OLD_SEQ"
    recent = root / "DEF_GC1 2026-12-09"
    older.mkdir(parents=True)
    recent.mkdir(parents=True)

    s_bytes = _make_s_bytes([
        {"vial": 39, "name": "44430", "data_file": "GC2_R000099"},
        {"vial": 40, "name": "44431", "data_file": "GC2_R000100"},
        {"vial": 41, "name": "44432", "data_file": "GC2_R000101"},
    ], methods=["SIMDISTB"] * 3)
    (older / "OLD.S").write_bytes(s_bytes)
    (older / "ACQUIRING.TXT").write_text("CURRDATAFILE:GC2_R000099.D\n", encoding="ascii")
    (recent / "DEF_GC1.S").write_bytes(s_bytes)
    (recent / "OTHER.S").write_bytes(_make_s_bytes([{"vial": 99, "name": "Wrong", "data_file": "X"}]))
    os.utime(recent / "OTHER.S", (2_000_000_000, 2_000_000_000))  # newer, but DEF_GC1 matches prefix
    (recent / "ACQUIRING.TXT").write_bytes("CURRDATAFILE:gc2_r000100.d\r\n".encode("utf-16"))

    got = seqfile.find_active_sequence([str(root)], recent_data_dir=str(recent))
    assert got == {
        "name": "DEF_GC1.S",
        "current_line": 2,
        "total": 3,
        "curr_data_file": "gc2_r000100",
        "rows": [
            {"line": 1, "vial": 39, "name": "44430", "data_file": "GC2_R000099", "state": "ended"},
            {"line": 2, "vial": 40, "name": "44431", "data_file": "GC2_R000100", "state": "running"},
            {"line": 3, "vial": 41, "name": "44432", "data_file": "GC2_R000101", "state": "waiting"},
        ],
    }


def test_find_active_sequence_scans_depth_2_and_picks_newest(tmp_path):
    root = tmp_path / "DATA"
    d1 = root / "SEQ1"
    d2 = root / "2026" / "SEQ2"
    d3 = root / "2026" / "12" / "TOO_DEEP"
    for d in (d1, d2, d3):
        d.mkdir(parents=True)
    (d1 / "SEQ1.S").write_bytes(_make_s_bytes([{"vial": 1, "name": "Old", "data_file": "OLD1"}]))
    acq1 = d1 / "ACQUIRING.TXT"
    acq1.write_text("CURRDATAFILE:OLD1.D\n", encoding="ascii")
    os.utime(acq1, (1_700_000_000, 1_700_000_000))

    (d2 / "SEQ2.S").write_bytes(_make_s_bytes([{"vial": 2, "name": "New", "data_file": "NEW2"}]))
    acq2 = d2 / "ACQUIRING.TXT"
    acq2.write_text("CURRDATAFILE:NEW2.D\n", encoding="ascii")
    os.utime(acq2, (1_800_000_000, 1_800_000_000))

    (d3 / "DEEP.S").write_bytes(_make_s_bytes([{"vial": 3, "name": "Deep", "data_file": "DEEP3"}]))
    acq3 = d3 / "ACQUIRING.TXT"
    acq3.write_text("CURRDATAFILE:DEEP3.D\n", encoding="ascii")
    os.utime(acq3, (1_900_000_000, 1_900_000_000))

    got = seqfile.find_active_sequence([str(tmp_path / "missing"), str(root)])
    assert got is not None
    assert got["name"] == "SEQ2.S" and got["current_line"] == 1
    assert got["rows"][0]["name"] == "New"


def test_find_active_sequence_falls_back_to_current_vial_for_blank_data_files(tmp_path):
    seq_dir = tmp_path / "GC1_SEQ"
    seq_dir.mkdir()
    (seq_dir / "GC1_SEQ.S").write_bytes(_make_s_bytes([
        {"vial": 1, "name": "Blank", "data_file": ""},
        {"vial": 2, "name": "ASTM", "data_file": ""},
        {"vial": 3, "name": "23998", "data_file": ""},
    ]))
    (seq_dir / "ACQUIRING.TXT").write_text("CURRDATAFILE:002F0201.D\n", encoding="ascii")

    got = seqfile.find_active_sequence([str(tmp_path)], current_vial=2)
    assert got is not None
    assert got["current_line"] == 2
    assert [r["state"] for r in got["rows"]] == ["ended", "running", "waiting"]


def test_find_active_sequence_caps_rows_at_200_and_truncates_name(tmp_path):
    seq_dir = tmp_path / "BIG"
    seq_dir.mkdir()
    many = [{"vial": i, "name": "X" * 40, "data_file": "R%04d" % i} for i in range(1, 221)]
    (seq_dir / "BIG.S").write_bytes(_make_s_bytes(many))
    (seq_dir / "ACQUIRING.TXT").write_text("CURRDATAFILE:R0010.D\n", encoding="ascii")

    got = seqfile.find_active_sequence([str(tmp_path)])
    assert got is not None
    assert got["total"] == 220
    assert len(got["rows"]) == 200
    assert got["current_line"] == 10
    assert all(len(r["name"]) <= 80 for r in got["rows"])


def test_find_active_sequence_prefers_newest_dirs_among_many_historical_folders(tmp_path):
    root = tmp_path / "DATA"
    root.mkdir()
    for i in range(40):
        old = root / ("OLD_%03d" % i)
        old.mkdir()
        os.utime(old, (1_600_000_000 + i, 1_600_000_000 + i))
    parent = root / "08082022"
    seq_dir = parent / "10272025 2026-12-08 22-11-12"
    seq_dir.mkdir(parents=True)
    (seq_dir / "10272025.S").write_bytes(_make_s_bytes([
        {"vial": 1, "name": "Blank", "data_file": "GCHUB_1"},
        {"vial": 2, "name": "Sample2", "data_file": "GCHUB_2"},
    ]))
    (seq_dir / "ACQUIRING.TXT").write_text("CURRDATAFILE:GCHUB_2.D\n", encoding="ascii")
    os.utime(parent, (1_800_000_000, 1_800_000_000))

    got = seqfile.find_active_sequence([str(root)])
    assert got is not None
    assert got["name"] == "10272025.S"
    assert got["current_line"] == 2


def test_corelog_sets_last_data_dir_at_sequence_start_from_data_method_load():
    from datetime import datetime
    from gc_agent.chemstation import corelog

    st = corelog.LogState()
    t0 = datetime(2026, 12, 8, 22, 11, 13)
    st.feed(corelog.Line(
        1, t0, "MTH",
        r"StartStateMachine, load Data 93b8bc type 1 file C:\CHEM32\1\DATA\08082022\10272025 2026-12-08 22-11-12\SIMDISTB.M" + "\\",
    ))
    assert st.last_data_dir == r"C:\CHEM32\1\DATA\08082022\10272025 2026-12-08 22-11-12"
    # Loading a method back from METHODS\ when the sequence finishes must not overwrite last_data_dir
    st.feed(corelog.Line(
        2, datetime(2026, 12, 8, 22, 17, 9), "MTH",
        r"StartStateMachine, load Data 93b8bc type 1 file C:\CHEM32\1\METHODS\SIMDISTB.M" + "\\",
    ))
    assert st.last_data_dir == r"C:\CHEM32\1\DATA\08082022\10272025 2026-12-08 22-11-12"


# ── parse_injector_method ────────────────────────────────────────────────────

def test_parse_injector_method_reads_i7673_and_xml(tmp_path):
    mdir = tmp_path / "SIMDISTB.M"
    mdir.mkdir()
    (mdir / "I7673.MTH").write_text(
        "SetSolventPostWashes FRONT A 4\r\n"
        "SetSolventPostWashes FRONT B 3\r\n"
        "SetSlowPlungerEnable FRONT 1\r\n",
        encoding="cp1252",
    )
    (mdir / "RapidControl.InstrumentConfig.xml").write_text(
        "<InstrumentConfig><Injector><SampleOverlap>false</SampleOverlap></Injector></InstrumentConfig>",
        encoding="utf-8",
    )
    info = seqfile.parse_injector_method(mdir)
    # 25 + (4 + 3) * 6 + 15 = 82
    assert info == {
        "post_washes_a": 4,
        "post_washes_b": 3,
        "slow_plunger": True,
        "sample_overlap": False,
        "recommended_abort_wait_s": 82,
    }


@pytest.mark.parametrize("xml_body,expected_overlap", [
    ("<Cfg><SampleOverlap>true</SampleOverlap></Cfg>", True),
    ("<Cfg><SampleOverlap>1</SampleOverlap></Cfg>", True),
    ("<Cfg><SampleOverlap>false</SampleOverlap></Cfg>", False),
    ("<Cfg><SampleOverlap>0</SampleOverlap></Cfg>", False),
    ("<Cfg><Other>true</Other></Cfg>", None),
    (None, None),
])
def test_parse_injector_method_overlap_values_and_clamping(tmp_path, xml_body, expected_overlap):
    mdir = tmp_path / "M.M"
    mdir.mkdir()
    (mdir / "i7673.mth").write_bytes((
        "SetSolventPostWashes FRONT A 0\r\n"
        "SetSolventPostWashes FRONT B 0\r\n"
        "SetSlowPlungerEnable FRONT 0\r\n"
    ).encode("utf-16"))
    if xml_body is not None:
        (mdir / "RapidControl.InstrumentConfig.xml").write_text(xml_body, encoding="utf-8")
    info = seqfile.parse_injector_method(mdir)
    assert info["post_washes_a"] == 0
    assert info["post_washes_b"] == 0
    assert info["slow_plunger"] is False
    assert info["sample_overlap"] is expected_overlap
    assert info["recommended_abort_wait_s"] == 45     # min clamp


def test_parse_injector_method_upper_clamp_and_missing(tmp_path):
    assert seqfile.parse_injector_method(tmp_path / "missing.M") is None
    empty = tmp_path / "EMPTY.M"
    empty.mkdir()
    assert seqfile.parse_injector_method(empty) is None

    mdir = tmp_path / "HEAVY.M"
    mdir.mkdir()
    (mdir / "I7673.MTH").write_text(
        "SetSolventPostWashes FRONT A 15\nSetSolventPostWashes FRONT B 15\n"
        "SetSlowPlungerEnable FRONT 1\n",
        encoding="ascii",
    )
    info = seqfile.parse_injector_method(mdir)
    assert info["recommended_abort_wait_s"] == 180    # max clamp


# ── parse_method_timings ─────────────────────────────────────────────────────

def test_parse_method_timings_gc1_and_gc2_simdistb_and_utf16(tmp_path):
    # GC-1 SIMDISTB.M: 60 -> 270 @ 35 (6.00) -> 360 @ 25 (3.60) = 9.60 min, postrun 2.00, equil 0.50
    m1 = tmp_path / "GC1_SIMDISTB.M"
    m1.mkdir()
    (m1 / "IQ1.MTH").write_text(
        "GCPO 2.00,360\r\n"
        "OVSP 0.50\r\n"
        "OVTR 60,0.00,35.00,270.00,0.00,25.00,360.00,0.00,0.00,0.00\r\n",
        encoding="ascii",
    )
    (m1 / "I7673.MTH").write_text(
        "SetSolventPreWashes FRONT A 3\r\n"
        "SetSolventPreWashes FRONT B 3\r\n"
        "SetSampleWashes FRONT 3\r\n"
        "SetSamplePumps FRONT 6\r\n"
        "SetSlowPlungerEnable FRONT 2\r\n",
        encoding="ascii",
    )
    t1 = seqfile.parse_method_timings(m1)
    assert t1["run_min"] == 9.6
    assert t1["postrun_min"] == 2.0
    assert t1["equil_min"] == 0.5
    assert t1["notready_min"] == 3.5          # (360-60)/100 + 0.5
    assert t1["inject_min"] == 1.0            # (24 + 12 + 12 + 12) = 60s -> 1.0 min

    # GC-2 SIMDISTB.M (UTF-16LE iq1.mth): extra 2.00 min final hold -> 11.60 min
    m2 = tmp_path / "GC2_SIMDISTB.M"
    m2.mkdir()
    (m2 / "iq1.mth").write_bytes((
        "GCPO 2.00,360\r\n"
        "OVSP 0.50\r\n"
        "OVTR 60,0.00,35.00,270.00,0.00,25.00,360.00,2.00,0.00,0.00\r\n"
    ).encode("utf-16"))
    t2 = seqfile.parse_method_timings(m2)
    assert t2["run_min"] == 11.6
    assert t2["postrun_min"] == 2.0
    assert t2["equil_min"] == 0.5
    assert t2["notready_min"] == 3.5
    assert t2["inject_min"] is None

    # Isothermal GC-TEST.M: 150 C hold 3.00 min, postrun 0.00
    m3 = tmp_path / "GC-TEST.M"
    m3.mkdir()
    (m3 / "IQ1.MTH").write_text("GCPO 0.00,50\r\nOVSP 0.50\r\nOVTR 150,3.00,0.00\r\n", encoding="ascii")
    t3 = seqfile.parse_method_timings(m3)
    assert t3["run_min"] == 3.0
    assert t3["postrun_min"] == 0.0
    assert t3["notready_min"] == 0.5

    assert seqfile.parse_method_timings(tmp_path / "missing.M") is None
