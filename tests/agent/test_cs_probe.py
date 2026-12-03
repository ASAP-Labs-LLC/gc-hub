"""The probe (v9.0.1: files only) and the win.ini reader the bridge uses."""
import ast
import io
import os

import pytest

from gc_agent.chemstation import dde, probe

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


# ── v9.0.1: the probe only reads files (DDE requests crashed ChemStation) ──
# C:\Windows\ChemStation.ini on GC-2 (phase 0 report, 2026-12-03): UTF-16 LE
# with a BOM; the key is _DDEOnLine (capital L) and changes every start.
CS_INI = ("[PCS]\r\n"
          "Instruments=1\r\n"
          "[PCS,1]\r\n"
          "InstName=D7096\r\n"
          "_DDEOnLine=hpcore23360\r\n"
          "_DDEOffLine=\r\n"
          "_SEQPATH$=C:\\CHEM32\\1\\SEQUENCE\\\r\n"
          "_METHPATH$=C:\\Chem32\\1\\METHODS\\\r\n"
          "_DATAPATH$=C:\\Chem32\\1\\DATA\\\r\n"
          "_SEQFILE$=DEF_GC1.S\r\n"
          "REV=B.04.03\r\n")
NO_PCS_WIN_INI = "[fonts]\r\n[extensions]\r\ntxt=notepad.exe ^.txt\r\n"


def _cs_ini(tmp_path, encoding="utf-16-le-bom", text=CS_INI):
    p = tmp_path / "ChemStation.ini"
    if encoding == "utf-16-le-bom":
        p.write_bytes(b"\xff\xfe" + text.encode("utf-16-le"))
    elif encoding == "utf-8-bom":
        p.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    else:
        p.write_bytes(text.encode(encoding))
    return str(p)


def _main(tmp_path, *extra, win_ini=NO_PCS_WIN_INI, cs_encoding="utf-16-le-bom"):
    w = tmp_path / "win.ini"
    w.write_text(win_ini, encoding="cp1252")
    out = io.StringIO()
    rc = probe.main(["--win-ini", str(w), "--chemstation-ini", _cs_ini(tmp_path, cs_encoding),
                     *extra], out=out)
    return rc, out.getvalue()


@pytest.mark.parametrize("encoding", ["utf-16-le-bom", "utf-8-bom", "utf-8", "cp1252"])
def test_chemstation_ini_sections_in_any_encoding(tmp_path, encoding):
    got = probe.pcs_sections(_cs_ini(tmp_path, encoding))
    assert list(got) == [1]
    assert got[1]["_ddeonline"] == "hpcore23360" and got[1]["instname"] == "D7096"
    assert got[1]["_datapath$"] == "C:\\Chem32\\1\\DATA\\" and got[1]["rev"] == "B.04.03"


def test_utf16_le_without_a_bom_is_read_too(tmp_path):
    p = tmp_path / "ChemStation.ini"
    p.write_bytes(CS_INI.encode("utf-16-le"))
    assert probe.pcs_sections(str(p))[1]["_ddeonline"] == "hpcore23360"


def test_the_report_names_each_pcs_section_s_keys(tmp_path):
    rc, text = _main(tmp_path)
    assert rc == 0
    for line in ("  no [PCS,n] section", "  [PCS,1]", "    _DDEOnLine=hpcore23360",
                 "    InstName=D7096", "    _SEQPATH$=C:\\CHEM32\\1\\SEQUENCE\\",
                 "    _METHPATH$=C:\\Chem32\\1\\METHODS\\", "    _DATAPATH$=C:\\Chem32\\1\\DATA\\",
                 "    REV=B.04.03"):
        assert line in text.splitlines(), line
    assert "_SEQFILE$" not in text and "[PCS]" not in text
    assert probe.DDE_DISABLED_LINE in text.splitlines()
    assert "crashed ChemStation" in probe.DDE_DISABLED_LINE and "DEPLOY.md" in probe.DDE_DISABLED_LINE


def test_a_key_case_insensitively_and_a_missing_one(tmp_path):
    text = CS_INI.replace("_DDEOnLine", "_ddeonline").replace("REV=B.04.03\r\n", "")
    w = tmp_path / "win.ini"
    w.write_text("[PCS,2]\r\n_DDEONLINE=HPCORE2\r\n", encoding="cp1252")
    out = io.StringIO()
    rc = probe.main(["--win-ini", str(w), "--chemstation-ini",
                     _cs_ini(tmp_path, "utf-16-le-bom", text)], out=out)
    lines = out.getvalue().splitlines()
    assert rc == 0
    assert "    _DDEOnLine=hpcore23360" in lines and "    REV=(not in this section)" in lines
    assert "  [PCS,2]" in lines and "    _DDEOnLine=HPCORE2" in lines      # win.ini's, its own section


def test_no_files_and_no_sections(tmp_path):
    out = io.StringIO()
    rc = probe.main(["--win-ini", str(tmp_path / "none.ini"),
                     "--chemstation-ini", str(tmp_path / "none2.ini")], out=out)
    assert rc == 2
    assert out.getvalue().count("not found") == 2 and probe.DDE_DISABLED_LINE in out.getvalue()


@pytest.mark.parametrize("flag", [["--service", "HPCORE"], ["--dde"], ["--request"],
                                  ["--instrument", "1"]])
def test_no_flag_turns_the_dde_requests_back_on(tmp_path, flag, capsys):
    with pytest.raises(SystemExit) as exc:
        _main(tmp_path, *flag)
    assert exc.value.code == 2


def test_the_probe_never_opens_dde(tmp_path, monkeypatch):
    def never(*_a, **_k):
        raise AssertionError("the probe opened DDE")
    monkeypatch.setattr(dde, "DdeTransport", never)
    monkeypatch.setattr(dde, "_load_api", never)
    assert _main(tmp_path)[0] == 0
    # and nothing in it could: no DDE or transport import, no request or execute call
    tree = ast.parse(open(probe.__file__, encoding="utf-8").read())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.module not in ("dde", "transport", "poller", "bridge"), node.module
            assert not (node.module or "").endswith((".dde", ".transport")), node.module
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            assert node.func.attr not in ("request", "execute"), node.func.attr
    assert "transport_factory" not in probe.main.__code__.co_varnames


def test_the_bridge_s_own_lookup_never_reads_chemstation_ini(tmp_path):
    """The report asks that the bridge not use ChemStation.ini before the crash
    is understood: its lookup stays win.ini's [PCS,n] _DDEOnline."""
    win = tmp_path / "Win"
    win.mkdir()
    (win / "win.ini").write_text(NO_PCS_WIN_INI, encoding="cp1252")
    (win / "ChemStation.ini").write_bytes(b"\xff\xfe" + CS_INI.encode("utf-16-le"))
    assert probe.dde_service_from_win_ini(1, env={"WINDIR": str(win)}) is None
    assert probe.chemstation_ini_path({"WINDIR": str(win)}) == str(win / "ChemStation.ini")


def test_chemstation_ini_path():
    assert probe.chemstation_ini_path({"WINDIR": "D:\\Win"}) == os.path.join("D:\\Win", "ChemStation.ini")
    assert probe.chemstation_ini_path({}) == os.path.join("C:\\Windows", "ChemStation.ini")


# ── review fix 10: the VirtualStore copy of win.ini wins when it exists ───
def test_win_ini_prefers_the_virtualstore_copy(tmp_path):
    local = tmp_path / "Local"
    vs = local / "VirtualStore" / "Windows"
    vs.mkdir(parents=True)
    (vs / "win.ini").write_text("[PCS,1]\n_DDEOnline=HPCORE\n", encoding="cp1252")
    win = tmp_path / "Win"
    win.mkdir()
    (win / "win.ini").write_text("[PCS,1]\n_DDEOnline=OLDCORE\n", encoding="cp1252")
    env = {"WINDIR": str(win), "LOCALAPPDATA": str(local)}
    assert probe.win_ini_path(env) == os.path.join(str(local), "VirtualStore", "Windows",
                                                   "win.ini")
    assert probe.dde_service_from_win_ini(1, env=env) == "HPCORE"
    env["LOCALAPPDATA"] = str(tmp_path / "nowhere")
    assert probe.win_ini_path(env) == os.path.join(str(win), "win.ini")
    assert probe.dde_service_from_win_ini(1, env=env) == "OLDCORE"
