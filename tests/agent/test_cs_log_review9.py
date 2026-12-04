"""v9.1 review, item 9: the start-up tail scan reads at most 8 MB in all,
extending backwards without reading again what it already read."""
from __future__ import annotations

from gc_agent.chemstation import corelog
from test_cs_corelog_tail import NAME, enc, rec, texts, write


class Counting:
    def __init__(self, fh, box):
        self.fh, self.box = fh, box

    def read(self, n=-1):
        data = self.fh.read(n)
        self.box.append(len(data))
        return data

    def __getattr__(self, name):
        return getattr(self.fh, name)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.fh.close()


def test_the_scan_reads_each_byte_once_and_at_most_tail_max(tmp_path, monkeypatch):
    log = tmp_path / NAME
    write(log, [rec(0, "ACQ: AcqSetNewAcqCpStatus: NOTREADY"),
                rec(1, "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: Get _SEQUENCEON==1.000000")]
          + [rec(i) for i in range(2, 400)])                        # about 38 KB
    reads = []
    real = corelog.open_shared
    monkeypatch.setattr(corelog, "open_shared", lambda p: Counting(real(p), reads))
    t = corelog.LogTail(str(log), max_read=2000, tail_max=10000)
    got = t.start()
    assert sum(reads) <= 10000 + corelog.HEAD_BYTES
    assert "AcqSetNewAcqCpStatus: NOTREADY" not in texts(got)          # beyond 10 KB
    assert len(got) > 90 and t.offset == log.stat().st_size


def test_the_lines_are_the_same_as_reading_it_whole(tmp_path):
    log = tmp_path / NAME
    write(log, [rec(0, "ACQ: AcqSetNewAcqCpStatus: NOTREADY"),
                rec(1, "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: Get _SEQUENCEON==1.000000")]
          + [rec(i) for i in range(2, 200)])
    whole = corelog.LogTail(str(log), max_read=10 ** 6).start()
    pieces = corelog.LogTail(str(log), max_read=1000, tail_max=10 ** 6).start()
    assert pieces == whole and len(pieces) == 200
