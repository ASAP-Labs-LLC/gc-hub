"""v9.5 (spec §28): the installed and the probe copies of ``gchub.mac`` are
the template with its settings block filled in (the mailbox, the probe's
time limit, the kind, the agent's version) and a versioned header. Nothing
else in the macro changes, and a value a macro string can't hold is refused."""
from __future__ import annotations

import pytest

from gc_agent.chemstation import macroinstall as mi

BOX = "C:\\Users\\user\\AppData\\Local\\ASAPLabs\\gc-agent\\cs-mailbox"


def test_the_settings_block_is_filled_in_and_nothing_else_changes():
    tpl = mi.template_bytes().decode("ascii").split("\r\n")
    out = mi.render_macro(BOX, kind="probe", max_minutes=30, version="9.5.0").decode("ascii")
    lines = out.split("\r\n")
    assert '  GCHubDir$ = "%s"' % BOX in lines
    assert "  GCHubMaxS = 1800" in lines
    assert '  GCHubKind$ = "probe"' in lines
    assert '  GCHubVer$ = "9.5.0"' in lines
    assert "! gchub.mac for GC Hub agent 9.5.0 (probe)" in lines
    changed = [a for a in lines if a not in tpl]
    assert sorted(changed) == sorted([
        '  GCHubDir$ = "%s"' % BOX, "  GCHubMaxS = 1800", '  GCHubKind$ = "probe"',
        '  GCHubVer$ = "9.5.0"', "! gchub.mac for GC Hub agent 9.5.0 (probe)"])
    assert len(lines) == len(tpl) + 1


def test_installed_copies_have_no_time_limit_and_are_the_same_every_time():
    a = mi.render_macro(BOX + "\\", version="9.5.0")
    assert a == mi.render_macro(BOX, version="9.5.0")         # a trailing backslash is dropped
    assert b"  GCHubMaxS = 0\r\n" in a and b'  GCHubKind$ = "installed"\r\n' in a


@pytest.mark.parametrize("box", [
    "relative\\cs-mailbox", "C:\\Users\\J\xf6rg\\cs-mailbox", 'C:\\a"b', "C:\\a;b", "C:\\a!b",
    "C:\\a:b", "\\\\server\\share\\box", "C:\\" + "x" * 200, ""])
def test_a_mailbox_a_macro_string_cant_hold_is_refused(box):
    with pytest.raises(mi.InstallError) as e:
        mi.render_macro(box)
    assert "mailbox" in e.value.reason


@pytest.mark.parametrize("kw", [{"kind": "other"}, {"max_minutes": -1}, {"max_minutes": 2000},
                                {"version": 'x"y'}, {"version": ""}])
def test_bad_settings_are_refused(kw):
    with pytest.raises(mi.InstallError):
        mi.render_macro(BOX, **kw)
