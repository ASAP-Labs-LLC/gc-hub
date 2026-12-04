"""v9.3 (spec §26 "Also in v9.3"): the method list without DDE. The log
bridge lists ChemStation's method folder (``_METHPATH$`` from ChemStation.ini's
``[PCS,<n>]``, else ``<_INSTPATH$>METHODS``, else ``C:\\Chem32\\<n>\\METHODS``)
with the DDE bridge's ``poller.list_methods`` (a read-only folder listing), at
start and every 10 minutes, and queues the hub's ``/inventory`` only when the
list changed. It needs no log (GC-1 may never write one). On GC-2 the hub had
0 methods: only the locked DDE bridge sent them.

Tests use temp folders only: the conftest guard refuses a real C:\\Chem32
path (test_real_pc_guards.py)."""
from __future__ import annotations

import os

import pytest

from gc_agent.chemstation import bridge, corelog, logbridge, poller
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger

CFG = {"enabled": False, "instrument": 1, "dde_service": None, "control_enabled": False,
       "poll_seconds": 5, "log_enabled": True}

# GC-2's C:\Windows\ChemStation.ini, cut down (UTF-16 LE with a BOM on GC-2)
INI = ("[PCS]\r\nPath=C:\\Chem32\r\n\r\n"
       "[PCS,1]\r\nInstName=D7096\r\n_DDEOnLine=hpcore23360\r\n_INSTPATH$=C:\\Chem32\\1\\\r\n"
       "_METHPATH$=C:\\Chem32\\1\\METHODS\\\r\n_DATAPATH$=C:\\Chem32\\1\\DATA\\\r\n"
       "[PCS,2]\r\nInstName=GC 1 Front\r\n_INSTPATH$=D:\\Chem32\\2\r\n"
       "[PCS,4]\r\n_INSTPATH$=E:\\GC4\\\r\n_METHPATH$=   \r\n")


def _ini(path, text, encoding="utf-16"):
    path.write_bytes(text.encode(encoding))
    return str(path)


# ── where the method folder is (pure) ─────────────────────────────────────

@pytest.mark.parametrize("encoding", ["utf-16", "utf-8", "cp1252"])
def test_methods_path_from_chemstation_ini(tmp_path, encoding):
    ini = _ini(tmp_path / "ChemStation.ini", INI, encoding)
    assert corelog.methods_path(1, ini_path=ini) == "C:\\Chem32\\1\\METHODS\\"
    assert corelog.methods_path(2, ini_path=ini) == "D:\\Chem32\\2\\METHODS"
    assert corelog.methods_path(4, ini_path=ini) == "E:\\GC4\\METHODS"       # blank _METHPATH$


def test_methods_path_falls_back_like_the_log(tmp_path):
    ini = _ini(tmp_path / "ChemStation.ini", INI)
    assert corelog.methods_path(3, ini_path=ini) == "C:\\Chem32\\3\\METHODS"
    missing = str(tmp_path / "nope.ini")
    assert corelog.methods_path(1, ini_path=missing) == "C:\\Chem32\\1\\METHODS"
    assert corelog.FALLBACK_INSTPATH % 1 == "C:\\Chem32\\1\\"


def test_methods_path_reads_windows_own_ini_by_default(tmp_path):
    windir = tmp_path / "Windows"
    windir.mkdir()
    _ini(windir / "ChemStation.ini", INI)
    assert corelog.methods_path(1, env={"WINDIR": str(windir)}) == "C:\\Chem32\\1\\METHODS\\"
    assert corelog.methods_path(2, env={"WINDIR": str(windir)}) == "D:\\Chem32\\2\\METHODS"


def test_the_bridge_uses_the_dde_bridge_s_timings():
    assert logbridge.INVENTORY_EVERY_S == bridge.INVENTORY_EVERY_S == 600
    assert logbridge.INVENTORY_RETRY_S == bridge.INVENTORY_RETRY_S == 30


# ── the log bridge sends the list ─────────────────────────────────────────

def _methods(folder, *names):
    for n in names:
        (folder / n).mkdir(parents=True)
    return folder


@pytest.fixture
def setup(tmp_path, hub, clock):
    client = HubClient(hub.url, hub.token, version="9.3.0")

    def make(ini_text, **kw):
        ini = _ini(tmp_path / "ChemStation.ini", ini_text)
        args = dict(ledger=Ledger(tmp_path / "ledger.db"), client_fn=lambda: client, cs_cfg=CFG,
                    clock=clock, path=str(tmp_path / "no-log" / "HPCORELOG-ONLINE.TXT"),
                    ini_path=ini, running_fn=lambda: None)
        args.update(kw)
        return logbridge.LogBridge(**args)
    return make


def _meth_ini(folder):
    return "[PCS,1]\r\nInstName=D7096\r\n_METHPATH$=%s\r\n" % folder


def _inventories(lb):
    return [b for k, _p, b in lb.outbox.items() if k == "inventory"]


def test_the_list_is_sent_at_start_without_the_log(setup, hub, clock, tmp_path):
    meth = _methods(tmp_path / "METHODS", "DIESEL.M", "GASOLINE.M", "notes", "bad name.M")
    (meth / "README.M").write_text("a file, not a method folder")
    lb = setup(_meth_ini(meth))
    lb.step()
    assert lb.snapshot()["bridge"] == "no-chemstation"           # the log isn't there
    assert hub.cs_inventories == [["DIESEL.M", "GASOLINE.M"]]
    assert lb.outbox.pending() == 0


def test_queued_as_the_hubs_inventory_body(setup, clock, tmp_path):
    meth = _methods(tmp_path / "METHODS", "DIESEL.M")
    lb = setup(_meth_ini(meth), client_fn=lambda: None)          # hub not reachable
    lb.step()
    assert lb.outbox.items() == [("inventory", "/api/agent/chemstation/inventory",
                                  {"methods": ["DIESEL.M"]})]


def test_nothing_new_while_unchanged_and_a_new_list_after_10_min(setup, hub, clock, tmp_path):
    meth = _methods(tmp_path / "METHODS", "DIESEL.M")
    lb = setup(_meth_ini(meth))
    lb.step()
    assert hub.cs_inventories == [["DIESEL.M"]]
    for _ in range(3):
        clock.advance(600)
        lb.step()
    assert hub.cs_inventories == [["DIESEL.M"]]                  # unchanged: nothing sent
    _methods(meth, "JET.M")
    clock.advance(599)
    lb.step()
    assert hub.cs_inventories == [["DIESEL.M"]]                  # not before the 10 minutes
    clock.advance(1)
    lb.step()
    assert hub.cs_inventories == [["DIESEL.M"], ["DIESEL.M", "JET.M"]]


def test_falls_back_to_instpath_methods(setup, hub, clock, tmp_path):
    inst = tmp_path / "Chem" / "1"
    _methods(inst / "METHODS", "DIESEL.M")
    lb = setup("[PCS,1]\r\nInstName=D7096\r\n_INSTPATH$=%s\r\n" % (str(inst) + os.sep))
    lb.step()
    assert hub.cs_inventories == [["DIESEL.M"]]


def test_the_instrument_number_picks_the_section(setup, hub, clock, tmp_path):
    one = _methods(tmp_path / "one", "ONE.M")
    two = _methods(tmp_path / "two", "TWO.M")
    lb = setup("[PCS,1]\r\n_METHPATH$=%s\r\n[PCS,2]\r\n_METHPATH$=%s\r\n" % (one, two),
               cs_cfg=dict(CFG, instrument=2))
    lb.step()
    assert hub.cs_inventories == [["TWO.M"]]
    lb.configure(dict(CFG, instrument=1), path=str(tmp_path / "no-log-1"))   # another GC: at once
    lb.step()
    assert hub.cs_inventories == [["TWO.M"], ["ONE.M"]]


def test_an_unreadable_folder_is_tried_again_after_30_s(setup, hub, clock, tmp_path):
    meth = tmp_path / "METHODS"
    lb = setup(_meth_ini(meth))
    lb.step()
    assert hub.cs_inventories == [] and lb.outbox.pending() == 0
    _methods(meth, "DIESEL.M")
    clock.advance(29)
    lb.step()
    assert hub.cs_inventories == []
    clock.advance(1)
    lb.step()
    assert hub.cs_inventories == [["DIESEL.M"]]


def test_an_oserror_is_survived_and_retried(setup, hub, clock, tmp_path, monkeypatch):
    meth = _methods(tmp_path / "METHODS", "DIESEL.M")
    lb = setup(_meth_ini(meth))
    calls = []
    guarded = poller.list_methods

    def broken(path):
        calls.append(path)
        raise PermissionError("denied")
    monkeypatch.setattr(poller, "list_methods", broken)
    lb.step()
    assert calls == [str(meth)] and hub.cs_inventories == []
    assert lb.snapshot()["polled_at"] is not None                # the pass finished
    monkeypatch.setattr(poller, "list_methods", guarded)
    clock.advance(30)
    lb.step()
    assert hub.cs_inventories == [["DIESEL.M"]]


def test_an_ini_that_cannot_be_read_falls_back(setup, hub, clock, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(poller, "list_methods", lambda path: seen.append(path) or None)
    lb = setup("", ini_path=str(tmp_path / "missing.ini"))
    lb.step()
    assert seen == ["C:\\Chem32\\1\\METHODS"] and hub.cs_inventories == []


def test_the_ini_is_read_at_most_once_a_minute_while_retrying(setup, clock, tmp_path,
                                                               monkeypatch):
    """Review item 8's rule holds for the retries too: while the folder is
    missing (tried every 30 s) ChemStation.ini is read at most once a minute."""
    reads, tried = [], []
    real_path, guarded = corelog.methods_path, poller.list_methods
    monkeypatch.setattr(corelog, "methods_path",
                        lambda *a, **k: reads.append(1) or real_path(*a, **k))
    monkeypatch.setattr(poller, "list_methods", lambda p: tried.append(p) or guarded(p))
    lb = setup(_meth_ini(tmp_path / "METHODS"))
    for _ in range(60):                                          # 2 minutes, a poll every 2 s
        lb.step()
        clock.advance(2)
    assert len(tried) == 4 and len(reads) == 2
