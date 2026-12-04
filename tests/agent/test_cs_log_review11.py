"""v9.1 review, item 11: tests that kill three mutants the reviewer found
alive: the rotation guard (a .bak is finished only when it starts like the
old file), the warm-up's closed-reported guard, and _even_crlf's forward
search past a CRLF at an odd offset."""
from __future__ import annotations

import os
from datetime import datetime

from gc_agent.chemstation import corelog, logrules
from test_cs_corelog_tail import NAME, append, enc, rec, texts, write


def T(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


def L(at, text):
    [ln] = corelog.parse_physical("Instr 1[%s]: %s" % (at, text))
    return ln


def test_a_deleted_not_rotated_log_never_replays_an_old_bak(tmp_path):
    log = tmp_path / NAME
    write(log, [rec(i, "SEQ: current %d" % i, minute=5) for i in range(3)])
    t = corelog.LogTail(str(log))
    t.start()
    # an older rotation's .bak, longer than the offset, starting like another file
    old = tmp_path / (NAME + ".bak20261101-0900")
    old.write_bytes(enc([rec(i, "SEQ: from an old rotation %d" % i, minute=1)
                         for i in range(40)], bom=True))
    assert old.stat().st_size > t.offset
    os.remove(str(log))                                   # deleted, not renamed
    write(log, [rec(0, "SEQ: new file", minute=9)])
    assert texts(t.poll()) == ["new file"]


def test_a_close_seen_in_the_start_up_tail_is_not_raised_at_the_next_start():
    r = logrules.Rules()
    r.warm([L("2026-12-01 17:00:00.000", "TOP: in WM_TOP_BYE"),
            L("2026-12-01 17:00:30.000", "TOP: end of PHOENIX Toplevel")],
           now=T("2026-12-01 18:00:00.000"))
    ev = r.feed([L("2026-12-02 07:00:00.000", "TOP: entering application's message loop - x")])
    assert [e for e in ev if e["kind"] == "cs-closed"] == []


def test_even_crlf_searches_on_past_an_odd_crlf():
    odd = "ു਀一".encode("utf-16-le")            # 41 0D 00 0A 00 4E
    data = odd + "\r\n".encode("utf-16-le") + "x\r\n".encode("utf-16-le")
    assert data.find(b"\r\x00\n\x00") == 1                     # the odd one comes first
    assert corelog._even_crlf(data) == 6
    assert corelog._even_crlf(data, start=7) == 12
    assert corelog._even_crlf(data, last=True) == 12
    assert corelog._even_crlf(odd) == -1 and corelog._even_crlf(odd, last=True) == -1
