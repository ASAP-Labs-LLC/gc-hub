"""Lane W (review ruling 4): the history import applies the vetting hold
inside its own transaction. While vetting is on for the GC, every imported
final result is held (it is backfill too, so it then needs both a release
and an approval); with vetting off nothing is held."""
from __future__ import annotations

from import_history_testlib import ALIASES, hub, one, row, sample, src, write_csv  # noqa: F401

from datetime import datetime

import pytest

import store
import vetting
from jobs.import_history import import_history

T1 = datetime(2026, 9, 17, 14, 50, 18)
T2 = datetime(2026, 9, 18, 15, 33, 41)


def _iso(d: datetime) -> str:
    return d.isoformat(sep=" ")


@pytest.fixture()
def processed(hub):
    hub.gc1()
    return hub.root / "robocopy" / "processed_cdfs2"


def _import(hub, processed):
    a = sample(processed, "AF26", T1)
    rows = [row("AF26", _iso(T1), source=src(a.name), ibp="106.61"),
            row("40304", _iso(T2), ibp="150.00")]                  # result-only
    csv_path = write_csv(hub.root / "distill_results.csv", rows)
    return import_history("gc1", processed, csv_path, instrument_folder_aliases=ALIASES,
                          db=hub.db, data_dir=hub.data, conf=hub.conf)


def test_imported_results_are_held_while_vetting_is_on(hub, processed):
    vetting.turn_on("gc1", by="Ryan C (10.0.0.5)", reason="LEM down", db=hub.db)
    _import(hub, processed)
    for lab in ("AF26", "40304"):
        s = one(hub, lab)
        assert s["status"] == "final" and s["backfill"] == 1, lab
        assert s["vetting_hold"] == 1 and s["vetted_at"] is None, lab
        assert store.samples.is_gated(s["id"], db=hub.db) is False


def test_imported_results_are_not_held_with_vetting_off(hub, processed):
    _import(hub, processed)
    for lab in ("AF26", "40304"):
        assert one(hub, lab)["vetting_hold"] == 0, lab


def test_the_hold_is_in_the_import_transaction(hub, processed, monkeypatch):
    vetting.turn_on("gc1", by="Ryan C (10.0.0.5)", reason="LEM down", db=hub.db)
    seen = []
    real = vetting.hold_on_final

    def spy(conn, sample):
        assert conn.in_transaction
        seen.append(sample["lab_id"])
        return real(conn, sample)

    monkeypatch.setattr(vetting, "hold_on_final", spy)
    _import(hub, processed)
    assert sorted(seen) == ["40304", "AF26"]
