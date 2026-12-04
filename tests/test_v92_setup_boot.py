"""v9.2 (spec §25) in the booted app: one Setup per GC. Every
``/api/instruments`` row carries ``run_setup`` (the run setup brief the
sidebar, the Instruments cards and the GC page's Setup card summarize), and
the old run setup page's address lands on the setup page's part 2."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS, TESTS / "instruments_admin"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")

from a2_helpers import Hub  # noqa: E402
from bootapp import booted, get  # noqa: E402


def test_instrument_rows_carry_the_run_setup_brief(tmp_path):
    hub = Hub(tmp_path)
    hub.gc1()
    with booted(tmp_path) as (port, _proc, _data, _home):
        code, body = get(port, "/api/instruments", timeout=30)
        assert code == 200
        rs = body["instruments"][0]["run_setup"]
        assert [i["item"] for i in rs["items"]] == list(range(1, 11))
        assert rs["view"]["log"] == "off" and rs["view"]["found"] is False
        assert isinstance(rs["bridge_locked"], str) and rs["bridge_locked"]
        code, one = get(port, "/api/instruments/gc1", timeout=30)
        assert one["instrument"]["run_setup"]["view"] == rs["view"]
