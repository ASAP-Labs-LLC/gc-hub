"""A step's progress, posted to the hub while it runs (v9.5.1).

Ryan on GC-2 (v9.5.0): "Spiny wheel while waiting for 'read chemstation
table' it took long and I thought it errored out". A step takes minutes
(GC-2: reading the table about 75 s, putting the lab's table back about
165 s), so the agent says what it is doing, in plain words with counts,
as each command file comes back (``MacroLink.phase``).

``Poster`` sends only the newest words, at most every ``MIN_S``, from a
thread of its own: the step never waits on the hub, a hub that is slow or
refuses changes nothing, and nothing is posted after ``close``. Stdlib only,
Python 3.9."""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger("gc_agent.chemstation.progress")

MIN_S = 2.0                  # at most one post this often
CLOSE_WAIT_S = 0.0           # how long close() lets a post in flight finish (tests: longer)


class Poster:
    """``poster(text)``: the newest progress, posted in the background by ``post(text)``."""

    def __init__(self, post, min_s=None):
        self._post = post
        self._min_s = MIN_S if min_s is None else min_s
        self._lock = threading.Lock()
        self._text = self._sent = None
        self._closed = False
        self._thread = None

    def __call__(self, text):
        with self._lock:
            if self._closed:
                return
            self._text = text
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="gc-progress",
                                                daemon=True)
                self._thread.start()

    def _run(self):
        while True:
            with self._lock:
                text = self._text
                if self._closed or text is None or text == self._sent:
                    self._thread = None
                    return
                self._sent = text
            try:
                self._post(text)
            except Exception as exc:              # progress is never relied on
                log.debug("progress not posted: %s", exc)
            if self._min_s:
                time.sleep(self._min_s)

    def close(self, wait=None):
        """No more posts; ``wait``: seconds to let the newest words go out first."""
        wait = CLOSE_WAIT_S if wait is None else wait
        if wait:
            end = time.monotonic() + wait
            while time.monotonic() < end:
                with self._lock:
                    if self._thread is None and self._text == self._sent:
                        break
                time.sleep(0.01)
        with self._lock:
            self._closed = True
