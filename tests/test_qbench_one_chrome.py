"""v8.4.0: one Chrome and one QBench sign-in per upload run.

Ryan: uploading three reports locked the QBench account; it opened a new
Chrome (a fresh profile, so no cookies) and signed in again for every
report, plus another Chrome and sign-in to double-check after a browser
error. A ``Session`` now carries one browser across the run: it signs in
once, and a browser that dies is replaced once and reused for the check
and the reports after it.

No browser and no QBench: the Selenium and API seams are patched.
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

q = pytest.importorskip("qbench_pdf_uploader")
if not getattr(q, "_SELENIUM_OK", False):     # pragma: no cover
    pytest.skip("selenium is not installed", allow_module_level=True)
from selenium.common.exceptions import WebDriverException  # noqa: E402


class FakeQBench:
    """A browser on QBench: the sign-in form shows until this browser signs in
    (cookies live as long as the browser); every page lists what was saved."""

    def __init__(self, world, n):
        self.world, self.n = world, n
        self.signed_in = False
        self.current_url = "about:blank"
        self.quit_calls = 0
        self.dead = False

    def _alive(self):
        if self.dead:
            raise WebDriverException("chrome not reachable")

    def get(self, url):
        self._alive()
        if self.world.die_on_get and self.n == 1 and "#attachments" in url and self.signed_in:
            self.world.die_on_get = False
            self.dead = True
            raise WebDriverException("chrome not reachable")
        if self.world.die_always and "#attachments" in url and self.signed_in:
            self.dead = True
            raise WebDriverException("chrome not reachable")
        self.current_url = url

    @property
    def page_source(self):
        self._alive()
        return " ".join(self.world.saved)

    def find_element(self, by, value):
        self._alive()
        if value == "qbenchLoginLIMSButton" and not self.signed_in:
            return mock.MagicMock()
        raise q.NoSuchElementException(value)

    def execute_script(self, *a):
        self._alive()

    @property
    def window_handles(self):          # what Session asks to see that the browser lives
        self._alive()
        return ["w1"]

    def save_screenshot(self, *a):
        return True

    def quit(self):
        self.quit_calls += 1
        self.dead = True


class World:
    def __init__(self):
        self.browsers = []
        self.logins = 0
        self.saved = []
        self.die_on_get = False
        self.die_always = False        # every browser dies on its attachments page
        self.stale_input = False       # the file input goes stale (the browser lives)

    def make_driver(self, headless=True):
        d = FakeQBench(self, len(self.browsers) + 1)
        self.browsers.append(d)
        return d

    def login(self, driver, username, password, cb=None):
        self.logins += 1
        driver.signed_in = True


@pytest.fixture
def world(monkeypatch):
    w = World()
    monkeypatch.setattr(q, "_make_driver", w.make_driver)
    monkeypatch.setattr(q, "_login", w.login)
    monkeypatch.setattr(q, "_api_lookup", lambda *a, **k: 123)
    monkeypatch.setattr(q.time, "sleep", lambda s: None)

    class Wait:
        def __init__(self, driver, *a, **k):
            self.driver = driver

        def until(self, *_a, **_k):
            self.driver._alive()
            el = mock.MagicMock()

            def send_keys(path):
                if w.stale_input:
                    raise q.StaleElementReferenceException("stale element reference")
                w.saved.append(Path(path).stem)
            el.send_keys.side_effect = send_keys
            return el
    monkeypatch.setattr(q, "WebDriverWait", Wait)
    return w


def _pdfs(tmp_path, n):
    out = []
    for i in range(n):
        p = tmp_path / f"4030{i}_analysis.pdf"
        p.write_bytes(b"%PDF-1.4\n%fake\n")
        out.append(p)
    return out


def _attach(pdf, **kw):
    return q.attach_pdf_to_sample(pdf.stem.split("_")[0], pdf, username="lab@example.com",
                                  password="pw", **kw)


def test_three_reports_one_chrome_one_sign_in(world, tmp_path):
    with q.Session() as s:
        assert [_attach(p, session=s) for p in _pdfs(tmp_path, 3)] == [True, True, True]
        assert len(world.browsers) == 1 and world.logins == 1
        assert world.browsers[0].quit_calls == 0             # kept for the next report
    assert world.browsers[0].quit_calls == 1                 # closed with the run
    assert s.logins == 1


def test_without_a_session_one_report_still_closes_its_chrome(world, tmp_path):
    (pdf,) = _pdfs(tmp_path, 1)
    assert _attach(pdf) is True
    assert len(world.browsers) == 1 and world.browsers[0].quit_calls == 1


def test_a_dead_browser_is_replaced_once_and_the_check_reuses_it(world, tmp_path):
    """The first browser dies after saving: the check opens ONE new browser
    (one sign-in), and the next report reuses that browser."""
    world.die_on_get = True
    a, b = _pdfs(tmp_path, 2)
    with q.Session() as s:
        world.saved.append(a.stem)               # it did land on QBench before the crash
        assert _attach(a, session=s) is True     # confirmed by the check
        assert _attach(b, session=s) is True
        assert len(world.browsers) == 2 and world.logins == 2
        assert world.browsers[1].quit_calls == 0
    assert world.browsers[1].quit_calls == 1


def test_a_refused_sign_in_keeps_the_browser_for_the_next_try(world, tmp_path, monkeypatch):
    (pdf,) = _pdfs(tmp_path, 1)
    monkeypatch.setattr(q, "_login", mock.Mock(side_effect=q.LoginFailedError("Bad credentials: x")))
    with q.Session() as s:
        with pytest.raises(q.LoginFailedError):
            _attach(pdf, session=s)
        assert len(world.browsers) == 1 and world.browsers[0].quit_calls == 0
        monkeypatch.setattr(q, "_login", world.login)
        assert _attach(pdf, session=s) is True
        assert len(world.browsers) == 1


def test_cancel_quits_the_session_s_browser(world, tmp_path):
    a, b = _pdfs(tmp_path, 2)
    with q.Session() as s:
        assert _attach(a, session=s) is True
        with q._driver_lock:
            q._active_driver = s.driver
        q.cancel_upload()
        assert world.browsers[0].quit_calls == 1
        q._cancelled.clear()
        assert _attach(b, session=s) is True      # a stopped run's session is not reused dead
        assert len(world.browsers) == 2


def test_a_browser_that_still_works_is_never_replaced(world, tmp_path):
    """A stale element (the browser lives) used to drop the browser and sign
    in on a new one, per report: 3 reports, 4 sign-ins."""
    world.stale_input = True
    with q.Session() as s:
        assert [_attach(p, session=s) for p in _pdfs(tmp_path, 3)] == [False, False, False]
        assert len(world.browsers) == 1 and world.logins == 1


def test_a_browser_that_keeps_dying_is_replaced_once_per_run(world, tmp_path):
    world.die_always = True
    with q.Session() as s:
        results = [_attach(p, session=s) for p in _pdfs(tmp_path, 3)]
    assert results == [False, False, False]
    assert len(world.browsers) == 2 and world.logins == 2
    assert "Chrome kept failing" in q.last_failure()


def test_a_refused_sign_in_during_the_check_is_raised(world, tmp_path, monkeypatch):
    world.die_on_get = True
    (pdf,) = _pdfs(tmp_path, 1)
    calls = []

    def login(driver, *a, **k):
        calls.append(driver.n)
        if driver.n == 2:
            raise q.LoginFailedError("Account locked: too many attempts")
        driver.signed_in = True
    monkeypatch.setattr(q, "_login", login)
    with q.Session() as s:
        with pytest.raises(q.LoginFailedError):
            _attach(pdf, session=s)
    assert calls == [1, 2]


def test_stop_never_opens_a_browser_to_check(world, tmp_path, monkeypatch):
    """Stop lands in a sleep; the next call fails with an error that is not
    a WebDriverException (urllib3's MaxRetryError): no new browser, no sign-in."""
    (pdf,) = _pdfs(tmp_path, 1)

    class Stopped:
        def __init__(self, *a, **k):
            pass

        def until(self, *_a, **_k):
            q._cancelled.set()
            raise ConnectionError("Max retries exceeded (the browser was quit)")
    monkeypatch.setattr(q, "WebDriverWait", Stopped)
    with q.Session() as s:
        assert _attach(pdf, session=s) is False
    assert len(world.browsers) == 1 and world.logins == 1
    q._cancelled.clear()


def test_stop_reaches_a_replacement_browser(world, tmp_path):
    world.die_on_get = True
    (pdf,) = _pdfs(tmp_path, 1)
    with q.Session() as s:
        s.browser()
        s.drop()
        d = s.browser()
        with q._driver_lock:
            assert q._active_driver is d
        q.cancel_upload()
        assert d.quit_calls == 1
    q._cancelled.clear()


def test_a_hub_stop_closes_every_open_run_browser(world):
    s = q.Session()
    d = s.browser()
    q.close_all_sessions()
    assert d.quit_calls == 1 and s.driver is None
