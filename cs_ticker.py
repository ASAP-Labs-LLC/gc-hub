"""cs_ticker.py: the hub's one ChemStation housekeeping thread (v9; master §1).

Every pass (15 s): ``sequences.tick`` (request expiry, the 2-minute start
timeout, QC late, agent/ChemStation offline, trial expiry, finishing),
``cs_status.refresh_live`` and ``vetting.refresh_live``; every 60 s
``qc_check.rejudge_pending`` and the LEM-down check ``vetting.check_lem``
(lane W, spec §23); once per
local day the 180-day ``cs_timeline`` prune (by ``received_at``, UTC). Each
step is its own try: one failing never stops the others. ``hub.start`` starts
it beside ``Maintenance``; processing pause does not stop it (Contract note 15)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import cs_status
import cs_store
import qc_check
import sequences
import vetting

log = logging.getLogger("cs_ticker")

TICK_SECONDS = 15.0
REJUDGE_SECONDS = 60.0
TIMELINE_DAYS = 180


class Ticker:
    def __init__(self, db, *, clock: Callable[[], float] = time.monotonic):
        self.db = db
        self.clock = clock
        self._last_rejudge: Optional[float] = None
        self._pruned_day: Optional[str] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _step(self, name: str, fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except Exception:  # noqa: BLE001
            log.exception("cs_ticker: %s failed", name)
            return None

    def run_once(self, now: Optional[datetime] = None) -> dict:
        now = now or datetime.now(timezone.utc)
        out: dict = {"tick": self._step("tick", lambda: sequences.tick(db=self.db, now=now))}
        t = self.clock()
        if self._last_rejudge is None or t - self._last_rejudge >= REJUDGE_SECONDS:
            self._last_rejudge = t
            out["rejudged"] = self._step("rejudge",
                                         lambda: qc_check.rejudge_pending(db=self.db, now=now))
            out["vetting"] = self._step("vetting",
                                        lambda: vetting.check_lem(db=self.db, now=now))
        day = now.astimezone().strftime("%Y-%m-%d")
        if self._pruned_day != day:
            cutoff = cs_status.iso(now - timedelta(days=TIMELINE_DAYS))
            out["pruned"] = self._step("prune", lambda: cs_store.timeline.prune(
                older_than=cutoff, db=self.db))
            if out["pruned"] is not None:
                self._pruned_day = day
        self._step("live", lambda: cs_status.refresh_live(db=self.db, now=now))
        self._step("vetting-live", lambda: vetting.refresh_live(db=self.db))
        return out

    def start(self, interval: float = TICK_SECONDS) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.run_once()
                except Exception:  # noqa: BLE001 - the loop must survive
                    log.exception("cs_ticker: pass failed")
                self._stop.wait(interval)

        self._thread = threading.Thread(target=loop, name="gc-cs-ticker", daemon=True)
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
