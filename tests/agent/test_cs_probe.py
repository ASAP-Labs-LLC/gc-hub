import io
import os

from gc_agent.chemstation import probe
from gc_agent.chemstation.transport import DdeError

WIN_INI = ("; junk before any section\n"
           "stray line without a section\n"
           "[fonts]\n"
           "100%=yes\n"
           "[PCS,1]\n"
           "_DDEOnline=HPCORE\n"
           "_DDEOnline=SECOND\n"
           "[PCS, 2]\n"
           "_ddeonline = HPCORE2 \n"
           "[PCS,3]\n"
           "_DDEOnline=bad|name\n"
           "[PCS,x]\n"
           "_DDEOnline=NOPE\n"
           "[PCS,1]\n"
           "Other=1\n")


def _ini(tmp_path, encoding="cp1252"):
    p = tmp_path / "win.ini"
    p.write_text(WIN_INI, encoding=encoding)
    return str(p)


def test_dde_services_tolerates_win_ini_quirks(tmp_path):
    assert probe.dde_services(_ini(tmp_path)) == {1: "HPCORE", 2: "HPCORE2", 3: "bad|name"}


def test_utf16_with_bom(tmp_path):
    assert probe.dde_services(_ini(tmp_path, "utf-16")) == {1: "HPCORE", 2: "HPCORE2",
                                                            3: "bad|name"}


def test_service_for_an_instrument(tmp_path):
    p = _ini(tmp_path)
    assert probe.dde_service_from_win_ini(1, path=p) == "HPCORE"
    assert probe.dde_service_from_win_ini(2, path=p) == "HPCORE2"
    assert probe.dde_service_from_win_ini(3, path=p) is None          # not a valid name
    assert probe.dde_service_from_win_ini(4, path=p) is None
    assert probe.dde_service_from_win_ini(1, path=str(tmp_path / "none.ini")) is None


def test_win_ini_path():
    assert probe.win_ini_path({"WINDIR": "D:\\Win"}) == os.path.join("D:\\Win", "win.ini")
    assert probe.win_ini_path({"SystemRoot": "E:\\W"}) == os.path.join("E:\\W", "win.ini")
    assert probe.win_ini_path({}) == os.path.join("C:\\Windows", "win.ini")


def test_main_reports_without_executing(tmp_path, cs):
    out = io.StringIO()
    rc = probe.main(["--win-ini", _ini(tmp_path), "--instrument", "1"],
                    transport_factory=lambda service: cs, out=out)
    text = out.getvalue()
    assert rc == 0
    for part in ("[PCS,1] _DDEOnline=HPCORE", "service: HPCORE", "SYSTEM Status", "READY",
                 "ACQSTATUS$", "STANDBY", "_InstName$", "GC2", "_MethFile$", "DIESEL.M",
                 "result: connected"):
        assert part in text, part
    assert cs.executed == [] and cs.closes == 1


def test_main_service_argument_wins(tmp_path, cs):
    seen = []
    out = io.StringIO()
    probe.main(["--win-ini", _ini(tmp_path), "--service", "OTHER"],
               transport_factory=lambda s: seen.append(s) or cs, out=out)
    assert seen == ["OTHER"]


def test_main_chemstation_closed(tmp_path, cs):
    cs.quit()
    out = io.StringIO()
    rc = probe.main(["--win-ini", _ini(tmp_path)], transport_factory=lambda s: cs, out=out)
    assert rc == 1
    assert "ERROR DdeNoServer" in out.getvalue() and "no answer from ChemStation" in out.getvalue()


def test_main_no_service(tmp_path):
    out = io.StringIO()
    assert probe.main(["--win-ini", str(tmp_path / "none.ini")], out=out) == 2
    assert "no usable DDE service name for instrument 1" in out.getvalue()
    assert probe.main(["--win-ini", _ini(tmp_path), "--instrument", "9"], out=io.StringIO()) == 2


def test_main_dde_unavailable(tmp_path):
    def boom(service):
        raise DdeError("DDE needs Windows")
    out = io.StringIO()
    assert probe.main(["--win-ini", _ini(tmp_path)], transport_factory=boom, out=out) == 1
    assert "cannot start DDE: DDE needs Windows" in out.getvalue()
