"""GC-2 on 6d0b69f, A10: during a CPMAIN --read-table someone typed in
ChemStation's command line and opened its menus; one read file was claimed
(.run) but not answered within 70 s, the first typed line never showed, and
the macro recovered by itself. The cause is unknown and GC-2 keeps no more
data, so a timeout now says what is known: the heartbeat's age then, how far
the macro got (the half-written answer), and whether the answer came late.

A read (Q lines only) uses its late answer; with none, and a fresh
heartbeat, it is read once more under a new number. A command (C) is never
sent again: it may have run, the readback or ChemStation's log decides."""
from __future__ import annotations

import pytest

from fakes.macro_pc import MacroPC
from gc_agent.chemstation import cmdbuild as cb, macrolink as ml
from gc_agent.chemstation.cmderrors import NotTaken

ROWS = [{"Vial": i, "SampleName": "S%d" % i, "Method": "SIMDISTB"} for i in range(1, 41)]


@pytest.fixture
def pc(tmp_path, clock):
    p = MacroPC(tmp_path, clock, rows=ROWS)
    return p


def _reads(n):
    return [cb.cell(1 + i % 40, "SampleName", number=False) for i in range(n)]


def _files(pc):
    return sorted(p.name.lower() for p in pc.box.iterdir() if p.name.lower().startswith("cmd-"))


def test_a_late_read_answer_is_used_and_said(pc):
    link = pc.link()
    sent = []
    link.on_sent = sent.append
    pc.mac.stall_reads = (30, 100)                    # the 30th read holds GCHUB 100 s
    got = link.ask(_reads(60))
    assert got[:3] == ["S1", "S2", "S3"] and len(got) == 60
    late = [s for s in sent if s.get("no_answer")]
    assert len(late) == 1 and len(sent) == 1            # one file: never sent again
    words = late[0]["no_answer"]
    assert "didn't answer within 60 s" in words
    assert "29 line(s) answered, the last 0029" in words
    assert "answered" in words and "s late" in words and "used" in words
    assert "heartbeat" in words


def test_no_answer_at_all_says_what_is_known_and_is_not_sent_again(pc):
    link = pc.link()
    sent = []
    link.on_sent = sent.append
    pc.mac.stall_reads = (30, 10000)
    with pytest.raises(ml.NoAnswer) as exc:
        link.ask(_reads(60))
    r = exc.value.reason
    assert isinstance(exc.value, NotTaken)
    assert "didn't answer within 60 s" in r and "29 line(s) answered, the last 0029" in r
    assert "no answer in 60 s more" in r and "heartbeat" in r
    assert exc.value.facts["s_lines"] == 29 and exc.value.facts["last_tag"] == "0029"
    assert exc.value.facts["hb_age"] > ml.FRESH_S          # GCHUB was held: no beats
    assert len(sent) == 1                                # stale heartbeat: no second try


def test_a_read_whose_answer_vanished_is_read_once_more_under_a_new_number(pc):
    link = pc.link()
    sent = []
    link.on_sent = sent.append
    first = "%06d" % (link.last_seq + 1)
    pc.mac.lose_answers = {first}
    got = link.ask(_reads(5))
    assert got == ["S1", "S2", "S3", "S4", "S5"]
    assert [s["seq"] for s in sent][0] == first and len(sent) == 2
    assert sent[1]["seq"] != first and sent[1].get("retry_of") == first
    assert "no answer in 60 s more" in sent[0]["no_answer"]


def test_a_read_is_tried_twice_at_most(pc):
    link = pc.link()
    sent = []
    link.on_sent = sent.append
    n = link.last_seq
    pc.mac.lose_answers = {"%06d" % (n + 1), "%06d" % (n + 2), "%06d" % (n + 3)}
    with pytest.raises(ml.NoAnswer) as exc:
        link.ask(_reads(5))
    assert len(sent) == 2 and "second try" in exc.value.reason


def test_a_command_whose_answer_vanished_is_never_sent_again(pc):
    link = pc.link(mode="direct", cp_guard=False)       # its own file is the next number
    sent = []
    link.on_sent = sent.append
    before = list(pc.cs.typed)
    pc.mac.lose_answers = {"%06d" % (link.last_seq + 1)}
    with pytest.raises(NotTaken) as exc:
        link.send(cb.set_text(1, "SampleName", "AB"))
    assert "may have run" in exc.value.reason and "no answer in 60 s more" in exc.value.reason
    assert len(sent) == 1
    assert [t for t in pc.cs.typed if t not in before] == [
        'SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "AB"']


def test_a_command_answered_late_says_how_it_ended(pc):
    link = pc.link(mode="direct")
    pc.mac.stall_reads = None
    real = pc.mac._stmt

    def slow(f, s, _real=real):
        if s.strip().startswith("Evaluate bd$"):
            yield 80                                     # the command itself takes 80 s
        yield from _real(f, s)
    pc.mac._stmt = slow
    with pytest.raises(NotTaken) as exc:
        link.send(cb.set_text(1, "SampleName", "AB"))
    r = exc.value.reason
    assert "answered" in r and "s late" in r and "0001 OK" in r and "may have run" in r


def test_the_half_written_answer_is_read_in_any_case_and_encoding(pc):
    link = pc.link()
    (pc.box / "ANS-000042.TMP").write_bytes(
        b"GCHUB-ANS\t1\t000042\tabc\tCPMAIN\r\nL0001\tx\r\nS0001\tOK\r\nS0002\tOK\r\n")
    assert link._partial("000042") == {"answer_file": "read", "s_lines": 2, "last_tag": "0002"}
    (pc.box / "ans-000043.tmp").write_bytes(
        b"\xff\xfe" + "GCHUB-ANS\t1\t000043\r\nS0001\tOK\r\nS0002\tERR\t3\tx\r\nS00".encode(
            "utf-16-le"))
    assert link._partial("000043") == {"answer_file": "read", "s_lines": 2, "last_tag": "0002"}
    assert link._partial("000044") == {"answer_file": "none", "s_lines": 0, "last_tag": None}


def test_the_probe_prints_what_is_known(tmp_path, clock):
    import io
    from test_cs_macroprobe import Env
    env = Env(tmp_path, clock)
    env.start()
    env.mac.stall_reads = (2, 10000)
    code, out = env.run("--read-table")
    assert code == 1
    assert "didn't answer within" in out and "line(s) answered" in out
    assert "no answer in 60 s more" in out and "heartbeat" in out


def test_the_probe_prints_a_late_answer_it_used(tmp_path, clock):
    from test_cs_macroprobe import Env
    env = Env(tmp_path, clock)
    env.start()
    env.mac.stall_reads = (3, 100)
    code, out = env.run("--read-table")
    assert code == 0, out
    line = next(ln for ln in out.splitlines() if "didn't answer within" in ln)
    assert "s late" in line and "values were used" in line and "heartbeat" in line


def test_the_probe_prints_a_read_sent_again(tmp_path, clock):
    from test_cs_macroprobe import Env
    env = Env(tmp_path, clock)
    env.start()
    env.mac.lose_answers = {"000001"}                     # the probe's first file
    code, out = env.run("--read-table")
    assert code == 0, out
    assert "no answer in 60 s more" in out
    assert any("read again" in ln and "in place of" in ln for ln in out.splitlines()), out


# ── GC-2 on 6d0b69f, finding 5: several commands in one file ─────────────────
def test_every_command_after_a_failed_one_in_its_file_is_skipped(tmp_path, clock):
    """Reads after it still run (harmless, and they say what ChemStation holds)."""
    from test_cs_macro_loop import Env
    env = Env(tmp_path, clock)
    env.start()
    env.write(4, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "A"',
                  'C SetTabText _SEQUENCE[1], "SeqTable1", 200, "SampleName", "B"',
                  'C SetTabText _SEQUENCE[1], "SeqTable1", 2, "SampleName", "C"',
                  'Q TabText$(_SEQUENCE[1], "SeqTable1", 1, "SampleName")'])
    ans = env.answer(4)
    st = {row[0]: row[1] for row in ans if row[0].startswith("S")}
    assert st == {"S0001": "OK", "S0002": "ERR", "S0003": "SKIPPED", "S0004": "OK"}
    assert [r["SampleName"] for r in env.cs.table][:2] == ["A", "42100"]   # row 2 untouched


def test_a_failed_read_never_skips_the_reads_after_it(tmp_path, clock):
    from test_cs_macro_loop import Env
    env = Env(tmp_path, clock)
    env.start()
    env.write(5, ['Q TabText$(_SEQUENCE[1], "SeqTable1", 200, "SampleName")',
                  'Q TabText$(_SEQUENCE[1], "SeqTable1", 1, "SampleName")'])
    ans = env.answer(5)
    st = {row[0]: row[1] for row in ans if row[0].startswith("S")}
    assert st == {"S0001": "ERR", "S0002": "OK"}


def test_send_many_sends_them_in_one_file_and_stops_on_any_non_ok(pc):
    link = pc.link()
    sent = []
    link.on_sent = sent.append
    link.send_many([cb.set_text(1, "SampleName", "A"), cb.set_text(2, "SampleName", "B")])
    assert len(sent) == 1 and len(sent[0]["commands"]) == 2
    assert [r["SampleName"] for r in pc.cs.table[:2]] == ["A", "B"]
    with pytest.raises(ml.CmdError) as exc:
        link.send_many([cb.set_text(1, "SampleName", "C"), cb.set_text(200, "SampleName", "D"),
                        cb.set_text(2, "SampleName", "E")])
    r = exc.value.reason
    assert "1 of 3" in r and "SampleName\", \"D\"" in r and "1 skipped" in r
    assert [r["SampleName"] for r in pc.cs.table[:2]] == ["C", "B"]


def test_send_many_splits_a_long_list_into_files(pc):
    link = pc.link()
    sent = []
    link.on_sent = sent.append
    total = 2 * ml.BATCH_C + 5
    link.send_many([cb.set_text(1 + i % 40, "SampleName", "N%d" % i) for i in range(total)])
    assert [len(s["commands"]) for s in sent] == [ml.BATCH_C, ml.BATCH_C, 5]
