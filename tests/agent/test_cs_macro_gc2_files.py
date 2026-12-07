"""Phase 0 on GC-2 (92d582e, 2026-12-05 ~20:30): ChemStation B.04.03 SP1
writes the mailbox files as UTF-16 LE with a BOM, and with UPPERCASE names
(HEARTBEAT.TXT, STOPPED.TXT). The agent read them as cp1252 by their
lower-case names, so the tag never matched: ``--status``, ``--ping`` and
``--probe-refusal`` all said "isn't running … its heartbeat isn't protocol
1", and after the probe stopped itself, "never started" instead of "it
stopped: ...". Here the agent reads GC-2's own bytes."""
from __future__ import annotations

import os

import pytest

from gc_agent.chemstation import macrolink as ml

# GC-2's heartbeat as 92d582e wrote it (no END line yet), tab-separated
GC2_HB = ("GCHUB-HB\t1\tprobe\t26\t1.79653e+009\tGCHUB\tD7096\t1.79653e+009\t"
          "CP,CP2,CP3,CpPluginServ,CPRCAdapter,CPRC,CPBatch,CPBatchDraw,GCGUI,AE_CP,AEQ_CP,"
          "CPNavTable,GCHUB\tnone\tdev\t0\t0")
STOP_WHY = "the probe's time limit (no command file in time)"


def _chemstation_writes(path, lines, clock, age=0.0):
    """As B.04.03 SP1 writes a file: UTF-16 LE, a BOM, CRLF lines."""
    path.write_bytes(b"\xff\xfe" + "".join(ln + "\r\n" for ln in lines).encode("utf-16-le"))
    t = clock() - age
    os.utime(str(path), (t, t))


@pytest.fixture
def box(tmp_path):
    b = tmp_path / "cs-mailbox"
    b.mkdir()
    return b


def test_gc2s_heartbeat_reads_as_a_heartbeat(box, clock):
    _chemstation_writes(box / "HEARTBEAT.TXT", [GC2_HB, "END"], clock)
    link = ml.MacroLink(str(box), clock=clock, sleep=clock.advance)
    assert link.status() == ("ok", None)
    hb = link.heartbeat()
    assert (hb.protocol, hb.kind, hb.counter, hb.inst_name) == ("1", "probe", 26.0, "D7096")
    assert hb.cps[-1] == "GCHUB" and "CPRC" in hb.cps and hb.offline == 0
    assert ml.MacroLink(str(box), clock=clock, sleep=clock.advance,
                        cp_guard=False).find().inst_name == "D7096"


def test_gc2s_exact_92d582e_heartbeat_is_half_written_not_another_protocol(box, clock):
    """Byte for byte what GC-2 had: no END line (92d582e). The words must not
    say the protocol is wrong: the agent read it, the file just isn't whole."""
    _chemstation_writes(box / "HEARTBEAT.TXT", [GC2_HB], clock)
    raw = (box / "HEARTBEAT.TXT").read_bytes()
    assert raw[:2] == b"\xff\xfe" and raw[2:20] == "GCHUB-HB\t".encode("utf-16-le")
    state, why = ml.MacroLink(str(box), clock=clock, sleep=clock.advance).status()
    assert state == "not-running" and "half written" in why and "protocol" not in why


def test_gc2s_stopped_file_says_it_stopped(box, clock):
    _chemstation_writes(box / "STOPPED.TXT", [
        "GCHUB-STOPPED\t1\t%s\t1.79653e+009" % STOP_WHY], clock)
    state, why = ml.MacroLink(str(box), clock=clock, sleep=clock.advance).status()
    assert state == "not-running" and why.startswith("it stopped: " + STOP_WHY), why


def test_a_stopped_file_newer_than_the_heartbeat_wins_in_any_case(box, clock):
    _chemstation_writes(box / "HEARTBEAT.TXT", [GC2_HB, "END"], clock, age=5)
    _chemstation_writes(box / "STOPPED.TXT", ["GCHUB-STOPPED\t1\tthe stop file\t1"], clock)
    state, why = ml.MacroLink(str(box), clock=clock, sleep=clock.advance).status()
    assert state == "not-running" and "the stop file" in why


@pytest.mark.parametrize("data,text", [
    (b"\xff\xfe" + "A\tb".encode("utf-16-le"), "A\tb"),
    (b"\xfe\xff" + "A\tb".encode("utf-16-be"), "A\tb"),
    (b"\xef\xbb\xbf" + "A\tb".encode("utf-8"), "A\tb"),
    ("GCHUB-HB\t1".encode("utf-16-le"), "GCHUB-HB\t1"),          # no BOM, NULs in odd bytes
    ("caf\xe9".encode("cp1252"), "caf\xe9"),                      # ANSI
    (b"", ""),
])
def test_every_mailbox_file_is_decoded_by_what_it_is(data, text):
    assert ml.decode(data) == text


def test_answers_in_utf16_with_an_uppercase_name_are_read(box, clock):
    """What the macro answers, as ChemStation writes it."""
    link = ml.MacroLink(str(box), clock=clock, sleep=clock.advance)
    ans = box / "ANS-000003.TXT"
    _chemstation_writes(ans, ["GCHUB-ANS\t1\t000003\t0123456789abcdef\tDIRECT",
                              "L0001\tD7096", "S0001\tOK", "END 0123456789abcdef"], clock)
    got = link._read_answer(link._actual("ans-000003.txt"), "000003", "0123456789abcdef")
    assert got.values == {"0001": "D7096"} and got.status == {"0001": ["OK"]}
    assert not any(n.lower() == "ans-000003.txt" for n in os.listdir(str(box)))   # read: gone


def test_names_are_matched_whatever_their_case(box, clock):
    for n in ("CMD-000004.DONE", "CMD-000005.GONE", "STOP.DONE", "CMD-000006.LOST"):
        (box / n).write_bytes(b"x")
        os.utime(str(box / n), (clock(), clock()))
    link = ml.MacroLink(str(box), clock=clock, sleep=clock.advance)
    assert sorted(os.listdir(str(box))) == ["CMD-000006.LOST"]      # cleared, the .lost kept
    assert link.last_seq == 6
    (box / "ANS-000007.TMP").write_bytes(b"x")
    link.last_seq = 6
    assert link._next_seq() == "000008"                      # 7's answer is still there


@pytest.mark.parametrize("enc,first", [("utf-16-le", b"\xff\xfe"), ("ansi", b"GCHUB-CMD")])
def test_command_files_are_written_in_the_chosen_encoding(box, clock, enc, first):
    """GC-2 writes UTF-16 LE; whether its Input # reads ANSI is phase 0's to say,
    so it is a setting (macro_cmd_encoding), UTF-16 LE by default."""
    link = ml.MacroLink(str(box), clock=clock, sleep=clock.advance, cmd_encoding=enc)
    assert ml.MacroLink(str(box)).cmd_encoding == "utf-16-le"
    data = link._encode_cmd(["GCHUB-CMD 1 000001 0123456789abcdef DIRECT 0000",
                             "END 0123456789abcdef"])
    assert data.startswith(first)
    assert ml.decode(data).split("\r\n")[0].startswith("GCHUB-CMD 1 000001")
    with pytest.raises(ValueError):
        ml.MacroLink(str(box), cmd_encoding="utf-8")
