"""v9.1 (spec §24 "Reading rules"): the log reader. It opens the file for
each read (share-delete on Windows) and closes it at once, reads at most
2 MB a poll, keeps offsets even, uses a line only once its CRLF is there,
scans only the tail at start-up (no events), and follows ChemStation's
rotation to HPCORELOG-ONLINE.TXT.bakYYYYMMDD-HHMM."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from gc_agent.chemstation import corelog

NAME = "HPCORELOG-ONLINE.TXT"


def rec(i, text="TOP: RT=0.3", minute=0):
    return "Instr 1[2026-12-01 08:%02d:%02d.%03d]: %s" % (minute, i // 1000 % 60, i % 1000, text)


def enc(lines, bom=False, end=True):
    s = "\r\n".join(lines) + ("\r\n" if end else "")
    return (b"\xff\xfe" if bom else b"") + s.encode("utf-16-le")


def write(path, lines, bom=True):
    path.write_bytes(enc(lines, bom=bom))


def append(path, data):
    with open(str(path), "ab") as fh:
        fh.write(data)


def texts(lines):
    return [ln.text for ln in lines]


@pytest.fixture
def log(tmp_path):
    return tmp_path / NAME


def test_open_shared_reads(log):
    write(log, [rec(1)])
    with corelog.open_shared(str(log)) as fh:
        assert fh.read(2) == b"\xff\xfe"
    with pytest.raises(FileNotFoundError):
        corelog.open_shared(str(log) + ".nope")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing modes")
def test_a_rename_while_the_reader_holds_the_file_succeeds_on_windows(log):
    """Spec §24 verification 3: ChemStation renames the log at rotation."""
    write(log, [rec(1)])
    with corelog.open_shared(str(log)) as fh:
        os.rename(str(log), str(log) + ".bak20261203-1200")
        assert fh.read(2) == b"\xff\xfe"
    assert not log.exists()


def test_start_reads_the_tail_and_ends_at_the_last_whole_line(log):
    write(log, [rec(1, "ACQ: AcqSetNewAcqCpStatus: PRERUN"), rec(2)])
    append(log, rec(3).encode("utf-16-le"))                     # no CRLF yet
    t = corelog.LogTail(str(log))
    got = t.start()
    assert texts(got) == ["AcqSetNewAcqCpStatus: PRERUN", "RT=0.3"]
    first = rec(1, "ACQ: AcqSetNewAcqCpStatus: PRERUN")
    assert t.offset == len(enc([first, rec(2)], bom=True)) and t.offset % 2 == 0
    assert t.found is True


def test_poll_returns_new_whole_lines_only(log):
    write(log, [rec(1)])
    t = corelog.LogTail(str(log))
    t.start()
    assert t.poll() == []
    append(log, enc([rec(2, "SEQ: a")]))
    append(log, "Instr 1[2026-12-01 08:00:03".encode("utf-16-le"))
    assert texts(t.poll()) == ["a"]
    append(log, "]: SEQ: b\r".encode("utf-16-le"))
    assert t.poll() == []                                       # CR without LF: not yet
    append(log, "\n".encode("utf-16-le"))
    assert texts(t.poll()) == ["b"]
    assert t.offset == log.stat().st_size


def test_at_most_max_read_bytes_a_poll(log):
    write(log, [rec(0)])
    t = corelog.LogTail(str(log), max_read=1000)
    t.start()
    append(log, enc([rec(i) for i in range(1, 51)]))           # about 7 KB
    seen, polls = [], 0
    while True:
        before = t.offset
        got = t.poll()
        if not got:
            break
        polls += 1
        assert t.offset - before <= 1000 and t.offset % 2 == 0
        seen += [ln.at for ln in got]
    assert len(seen) == 50 and polls >= 5 and seen == sorted(seen)


def test_a_crlf_at_an_odd_offset_is_not_a_line_end(log):
    tricky = "ു਀一"                                # bytes 41 0D 00 0A 00 4E
    assert b"\r\x00\n\x00" in tricky.encode("utf-16-le")[1:]
    write(log, [rec(0)])
    t = corelog.LogTail(str(log))
    t.start()
    append(log, enc([rec(1, "TOP: " + tricky)]))
    [ln] = t.poll()
    assert ln.text == tricky


def test_start_scans_back_until_it_sees_a_state_and_a_sequence(log):
    head = [rec(0, "ACQ: AcqSetNewAcqCpStatus: NOTREADY"),
            rec(1, "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: Get _SEQUENCEON==1.000000")]
    write(log, head + [rec(i) for i in range(2, 200)])
    t = corelog.LogTail(str(log), max_read=2000, tail_max=40000)
    got = t.start()
    assert texts(got)[:2] == ["AcqSetNewAcqCpStatus: NOTREADY",
                              "AcqRunState: WMU_ACQ_STA_RUNSTATE0: Get _SEQUENCEON==1.000000"]
    t2 = corelog.LogTail(str(log), max_read=2000, tail_max=6000)       # not far enough back
    got2 = t2.start()
    assert "AcqSetNewAcqCpStatus: NOTREADY" not in texts(got2)
    assert 0 < len(got2) < 70 and t2.offset == t.offset


def test_start_stops_early_when_the_tail_has_both(log):
    write(log, [rec(i) for i in range(200)] + [
        rec(200, "ACQ: AcqSetNewAcqCpStatus: PRERUN"),
        rec(201, "SEQ: HandleEndPostSequence, bStopped=0")])
    t = corelog.LogTail(str(log), max_read=2000, tail_max=40000)
    got = t.start()
    assert len(got) <= 21 and texts(got)[-1] == "HandleEndPostSequence, bStopped=0"


def test_rotation_finishes_the_bak_then_reads_the_new_file(log, tmp_path):
    write(log, [rec(1)])
    t = corelog.LogTail(str(log))
    t.start()
    append(log, enc([rec(2, "SEQ: last of the old file")]))
    os.rename(str(log), str(tmp_path / (NAME + ".bak20261203-1200")))
    (tmp_path / (NAME + ".bak20261101-0900")).write_bytes(enc([rec(9, "SEQ: older")], bom=True))
    write(log, [rec(3, "SEQ: first of the new file", minute=1), rec(4, "SEQ: second", minute=1)])
    assert texts(t.poll()) == ["last of the old file", "first of the new file", "second"]
    append(log, enc([rec(5, "SEQ: more", minute=1)]))
    assert texts(t.poll()) == ["more"]


def test_rotation_seen_by_the_first_line_when_the_new_file_is_already_longer(log, tmp_path):
    write(log, [rec(1)])
    t = corelog.LogTail(str(log))
    t.start()
    os.rename(str(log), str(tmp_path / (NAME + ".bak20261203-1200")))
    write(log, [rec(i, "SEQ: new %d" % i, minute=2) for i in range(5)])
    assert texts(t.poll()) == ["new %d" % i for i in range(5)]


def test_a_new_file_whose_first_line_is_still_being_written(log):
    write(log, [rec(1)])
    t = corelog.LogTail(str(log))
    t.start()
    first = enc([rec(1, "SEQ: x", minute=3)], bom=True)
    log.write_bytes(first[:20])                       # renamed and a new one begun: shorter
    assert t.poll() == []
    log.write_bytes(first)
    assert texts(t.poll()) == ["x"]                   # the same new file, not another rotation
    append(log, enc([rec(2, "SEQ: y", minute=3)]))
    assert texts(t.poll()) == ["y"]


def test_a_missing_file(log):
    t = corelog.LogTail(str(log))
    with pytest.raises(FileNotFoundError):
        t.start()
    assert t.found is False
    write(log, [rec(1)])
    t.start()
    log.rename(str(log) + ".x")
    assert t.poll() == [] and t.found is False
    Path(str(log) + ".x").rename(str(log))
    append(log, enc([rec(2, "SEQ: back")]))
    assert texts(t.poll()) == ["back"] and t.found is True


def test_the_reader_never_writes(log, monkeypatch):
    write(log, [rec(1)])
    opened = []
    real = corelog.open_shared

    def spy(path):
        fh = real(path)
        opened.append(fh.mode)
        return fh
    monkeypatch.setattr(corelog, "open_shared", spy)
    t = corelog.LogTail(str(log))
    t.start()
    append(log, enc([rec(2)]))
    t.poll()
    assert opened and set(opened) == {"rb"}
