"""v9.3 (spec §26 "Server"): one push request. The endpoint must be an https
push service on a public address (never this machine or the LAN: SSRF), the
connection goes to the address that was checked (no DNS rebinding), nothing
follows a redirect, and the whole request ends within a hard deadline."""
from __future__ import annotations

import datetime
import http.server
import json
import socket
import ssl
import threading
import time

import pytest

pytest.importorskip("http_ece")

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

import push  # noqa: E402

FCM = "https://fcm.googleapis.com/fcm/send/dXk:APA91b"


@pytest.fixture(autouse=True)
def _online(monkeypatch):
    """tests/conftest.py turns sending off for the session (GC_PUSH_OFFLINE);
    these tests check the request itself, against fakes and a local stub."""
    monkeypatch.delenv("GC_PUSH_OFFLINE", raising=False)


@pytest.mark.parametrize("url", [
    FCM, "https://updates.push.services.mozilla.com/wpush/v2/gAAAA",
    "https://autopush.push.services.mozilla.com/wpush/v2/x",
    "https://web.push.apple.com/QGuQyavXutnMH", "https://wns2-par02p.notify.windows.com/w/?token=BQY",
    "https://db5p.notify.windows.com/w/?token=x", "https://fcm.googleapis.com:443/fcm/send/x",
    "https://FCM.googleapis.com/fcm/send/x"])
def test_push_services_are_valid_endpoints(url):
    assert push.endpoint_problem(url) is None


@pytest.mark.parametrize("url", [
    "https://push.example.com/x", "https://push.example.invalid/x", "https://googleapis.com/x",
    "https://android.googleapis.com/gcm/send/x", "https://fcm.googleapis.com.evil.example/x",
    "https://evilfcm.googleapis.com/x", "https://notify.windows.com/w/x",
    "https://notify.windows.com.evil.example/x", "https://push.services.mozilla.com/x",
    "https://evil.example/web.push.apple.com", "https://apple.com/x", "https://push.apple.com/x"])
def test_only_the_browsers_push_services(url):
    """Review (v9.3): an allowlist, at subscribe and at send."""
    assert push.endpoint_problem(url) == ("the push address must be one of the browsers' push "
                                          "services (Google, Microsoft, Apple, Mozilla)")


@pytest.mark.parametrize("url", [
    None, 42, "", "http://fcm.googleapis.com/fcm/send/x", "ftp://fcm.googleapis.com/x",
    "https://user:pw@fcm.googleapis.com/x", "https://fcm.googleapis.com:8443/x",
    "https://127.0.0.1/x", "https://10.0.0.5/x", "https://[::1]/x", "https://169.254.169.254/x",
    "https://2130706433/x", "https://0x7f.1/x", "https://127.1/x", "https://localhost/x",
    "https://gc.localhost/x", "https://asapsv1/x", "https://asapsv1.local/x",
    "https://fcm.googleapis.com/x#frag", "https://fcm.googleapis.com/a b",
    "https://fcm.googleapis.com/x\n", "https://fcm.googleapis.com/" + "a" * 2100])
def test_anything_else_is_refused(url):
    assert isinstance(push.endpoint_problem(url), str)


@pytest.mark.parametrize("ip,ok", [
    ("142.250.74.106", True), ("17.188.128.1", True), ("2a00:1450:4001:82b::200a", True),
    ("127.0.0.1", False), ("10.1.2.3", False), ("192.168.1.10", False), ("172.16.0.1", False),
    ("169.254.169.254", False), ("100.64.0.1", False), ("0.0.0.0", False), ("224.0.0.1", False),
    ("::1", False), ("fe80::1", False), ("fd00::1", False), ("::ffff:127.0.0.1", False),
    ("::ffff:10.0.0.1", False), ("not an ip", False),
    # review: IPv4 inside IPv6, and site-local
    ("::ffff:8.8.8.8", True), ("::10.0.0.1", False), ("::8.8.8.8", False), ("::127.0.0.1", False),
    ("64:ff9b::a00:1", False), ("64:ff9b::7f00:1", False), ("64:ff9b::808:808", True),
    ("64:ff9b:1::a00:1", False), ("2002:a00:1::1", False), ("2002:7f00:1::1", False),
    ("2001:0:4136:e378:8000:63bf:3fff:fdd2", False), ("2001:0:a00:1::1", False),
    ("fec0::1", False), ("fec0:1::8.8.8.8", False), ("2001:4860:4860::8888", True)])
def test_only_public_addresses_are_used(ip, ok):
    assert push.allowed_ip(ip) is ok


def _refused_before_connecting(monkeypatch):
    monkeypatch.setattr(push, "_request", lambda *a, **k: pytest.fail("connected"))


@pytest.mark.parametrize("answers", [["10.0.0.5"], ["127.0.0.1"], ["142.250.74.106", "10.0.0.5"],
                                     ["169.254.169.254"], []])
def test_a_name_that_resolves_to_this_network_is_refused(monkeypatch, answers):
    _refused_before_connecting(monkeypatch)
    with pytest.raises(push.PushRefused):
        push.post(FCM, b"x", {}, resolve=lambda host: answers)


def test_an_invalid_endpoint_is_refused_before_resolving(monkeypatch):
    _refused_before_connecting(monkeypatch)
    with pytest.raises(push.PushRefused):
        push.post("https://10.0.0.5/x", b"x", {}, resolve=lambda h: pytest.fail("resolved"))


def test_the_checked_address_is_the_one_connected(monkeypatch):
    seen = {}

    def fake(host, ip, port, target, body, headers, timeout, context, holder):
        seen.update(host=host, ip=ip, port=port, target=target, body=body, headers=headers)
        return 201, None
    monkeypatch.setattr(push, "_request", fake)
    assert push.post(FCM + "?q=1", b"body", {"TTL": "60"},
                     resolve=lambda host: ["142.250.74.106"]) == (201, None)
    assert seen == {"host": "fcm.googleapis.com", "ip": "142.250.74.106", "port": 443,
                    "target": "/fcm/send/dXk:APA91b?q=1", "body": b"body",
                    "headers": {"TTL": "60"}}


def test_an_unknown_name_is_a_plain_failure_with_no_address_in_it():
    with pytest.raises(push.PushFailed) as exc:
        push.post(FCM + "-secret-token", b"x", {}, timeout=5,
                  resolve=lambda host: push._resolve("no-such-host.invalid"))
    assert "secret-token" not in str(exc.value) and "invalid" not in str(exc.value)


def test_with_push_off_nothing_is_resolved_or_sent(monkeypatch):
    """GC_PUSH_OFFLINE (tests set it for the whole session, booted hubs
    included): every send fails at once, with words that say why."""
    monkeypatch.setenv("GC_PUSH_OFFLINE", "1")
    _refused_before_connecting(monkeypatch)
    with pytest.raises(push.PushOff) as exc:
        push.post(FCM, b"x", {}, resolve=lambda host: pytest.fail("resolved"))
    assert push.failure_text(exc.value) == "sending is off on this hub (GC_PUSH_OFFLINE is set)"


# ── the real request, against a local TLS stub ──────────────────────────────

def _cert(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "push.test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("push.test")]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    (tmp_path / "cert.pem").write_bytes(pem)
    (tmp_path / "key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    return pem


class _Stub:
    def __init__(self, tmp_path, status=201, headers=None, hang=False, body=None):
        """``hang``: no answer for 5 s. ``body``: ``("drip", seconds)`` sends the
        headers then one byte every 0.1 s; ``("big", n)`` claims 10 MB, sends
        ``n`` bytes at once, then waits 5 s."""
        pem = _cert(tmp_path)
        self.context = ssl.create_default_context(cadata=pem.decode())
        self.got = []
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                stub.got.append({"path": self.path, "headers": dict(self.headers),
                                 "body": self.rfile.read(n)})
                if hang:
                    time.sleep(5)
                    return
                if body is not None:
                    self.send_response(status)
                    self.send_header("Content-Length", "10000000")
                    self.end_headers()
                    try:
                        if body[0] == "drip":
                            end = time.monotonic() + body[1]
                            while time.monotonic() < end:
                                self.wfile.write(b"x")
                                self.wfile.flush()
                                time.sleep(0.1)
                        else:
                            self.wfile.write(b"x" * body[1])
                            self.wfile.flush()
                            time.sleep(5)
                    except OSError:
                        pass
                    return
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        sctx.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
        self.server.socket = sctx.wrap_socket(self.server.socket, server_side=True)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def request(self, timeout=5.0):
        return push._request("push.test", "127.0.0.1", self.port, "/push/abc?x=1", b"\x01\x02",
                             {"TTL": "60", "Content-Encoding": "aes128gcm",
                              "Authorization": "vapid t=a.b.c,k=K"},
                             timeout, self.context, push._Sockets())

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_the_request_reaches_the_push_service_as_sent(tmp_path):
    stub = _Stub(tmp_path)
    try:
        assert stub.request() == (201, None)
    finally:
        stub.close()
    (got,) = stub.got
    assert got["path"] == "/push/abc?x=1" and got["body"] == b"\x01\x02"
    h = {k.lower(): v for k, v in got["headers"].items()}
    assert h["host"] == f"push.test:{stub.port}"          # just "push.test" on port 443
    assert h["ttl"] == "60" and h["content-encoding"] == "aes128gcm"
    assert h["authorization"] == "vapid t=a.b.c,k=K"


def test_a_redirect_is_an_answer_not_followed(tmp_path):
    stub = _Stub(tmp_path, status=307, headers={"Location": "https://10.0.0.5/inside"})
    try:
        assert stub.request()[0] == 307
    finally:
        stub.close()
    assert len(stub.got) == 1


def test_retry_after_is_passed_on(tmp_path):
    stub = _Stub(tmp_path, status=429, headers={"Retry-After": "120"})
    try:
        assert stub.request() == (429, "120")
    finally:
        stub.close()


def test_a_wrong_certificate_is_refused(tmp_path):
    stub = _Stub(tmp_path)
    try:
        with pytest.raises(ssl.SSLError):
            push._request("push.test", "127.0.0.1", stub.port, "/x", b"", {}, 5.0,
                          ssl.create_default_context(), push._Sockets())
    finally:
        stub.close()


def test_a_push_service_that_never_answers_is_cut_at_the_deadline(tmp_path, monkeypatch):
    stub = _Stub(tmp_path, hang=True)
    monkeypatch.setattr(push, "allowed_ip", lambda ip: True)
    real = push._request
    monkeypatch.setattr(push, "_request", lambda host, ip, port, *a: real(
        "push.test", ip, stub.port, *a[:-2], stub.context, a[-1]))
    t0 = time.monotonic()
    try:
        with pytest.raises(push.PushTimeout):
            push.post(FCM, b"x", {}, timeout=0.6, resolve=lambda host: ["127.0.0.1"])
    finally:
        stub.close()
    assert time.monotonic() - t0 < 3


def test_errors_say_what_went_wrong_in_plain_words():
    assert push.failure_text(push.PushTimeout()) == "the push service did not answer within 8 s"
    assert push.failure_text(push.PushRefused("x")) == ("the device's push address is not a "
                                                        "public https push service")
    assert push.failure_text(push.PushFailed("x")) == "the push service could not be reached"
    assert push.failure_text(ssl.SSLError()) == "the push service could not be reached"
    assert json.dumps(push.failure_text(socket.timeout()))      # always a string


# ── deliver: one message to one device ──────────────────────────────────────

def _device():
    ua = ec.generate_private_key(ec.SECP256R1())
    pub = ua.public_key().public_bytes(serialization.Encoding.X962,
                                       serialization.PublicFormat.UncompressedPoint)
    return ua, {"id": 7, "endpoint": FCM, "p256dh": push.b64url(pub),
                "auth": push.b64url(b"0123456789abcdef")}


def test_deliver_encrypts_signs_and_sends(monkeypatch):
    import http_ece
    ua, sub = _device()
    sent = {}

    def fake_post(endpoint, body, headers, **kw):
        sent.update(endpoint=endpoint, body=body, headers=headers, kw=kw)
        return 201, None
    key = push.new_private_key()
    msg = {"title": "GC-2: QC failed", "body": "Held before vial 13.", "tag": "gc:qc-failed:9",
           "url": "/instruments/gc2/run", "urgent": True}
    out = push.deliver(sub, msg, private_key=key, sub_claim="https://gc.asaplabs.net",
                       ttl=86400, urgency="high", now=1_800_000_000, transport=fake_post)
    assert out == push.Outcome("ok", 201, None)
    assert sent["endpoint"] == FCM
    h = sent["headers"]
    assert h["Content-Encoding"] == "aes128gcm" and h["Content-Type"] == "application/octet-stream"
    assert h["TTL"] == "86400" and h["Urgency"] == "high"
    assert h["Authorization"].startswith("vapid t=") and push.public_key_of(key) in h["Authorization"]
    assert h["User-Agent"].startswith("gc-hub/")
    plain = http_ece.decrypt(sent["body"], private_key=ua, auth_secret=b"0123456789abcdef",
                             version="aes128gcm")
    assert json.loads(plain) == msg


@pytest.mark.parametrize("status,kind,error", [
    (200, "ok", None), (202, "ok", None), (404, "gone", "the push service no longer knows this device"),
    (410, "gone", "the push service no longer knows this device"),
    (429, "failed", "the push service answered HTTP 429 (too many messages)"),
    (413, "failed", "the push service answered HTTP 413 (the message is too large)"),
    (403, "failed", "the push service answered HTTP 403 (it refused the hub's signature)"),
    (500, "failed", "the push service answered HTTP 500"),
    (307, "failed", "the push service answered HTTP 307")])
def test_deliver_reads_the_answer(status, kind, error):
    _ua, sub = _device()
    out = push.deliver(sub, {"title": "t"}, private_key=push.new_private_key(),
                       sub_claim="https://gc.asaplabs.net", ttl=60, urgency="normal",
                       now=1_800_000_000, transport=lambda *a, **k: (status, None))
    assert out == push.Outcome(kind, status, error)


def test_deliver_turns_every_failure_into_words():
    _ua, sub = _device()

    def down(*a, **k):
        raise push.PushTimeout("x")
    out = push.deliver(sub, {"title": "t"}, private_key=push.new_private_key(),
                       sub_claim="https://gc.asaplabs.net", ttl=60, urgency="normal",
                       now=1_800_000_000, transport=down)
    assert out == push.Outcome("failed", None, "the push service did not answer within 8 s")
    bad = dict(sub, p256dh="AAAA")
    out = push.deliver(bad, {"title": "t"}, private_key=push.new_private_key(),
                       sub_claim="https://gc.asaplabs.net", ttl=60, urgency="normal",
                       now=1_800_000_000, transport=lambda *a, **k: pytest.fail("sent"))
    assert out == push.Outcome("failed", None, "this device's keys are not valid")


# ── review: deliver never raises, and says why a message didn't fit ──────────

def test_deliver_says_a_message_is_too_long():
    _ua, sub = _device()
    out = push.deliver(sub, {"title": "t", "body": "x" * 5000}, private_key=push.new_private_key(),
                       sub_claim="https://gc.asaplabs.net", ttl=60, urgency="normal",
                       now=1_800_000_000, transport=lambda *a, **k: pytest.fail("sent"))
    assert out == push.Outcome("failed", None, f"the alert is too long for one push message "
                                                f"({push.MAX_PLAINTEXT} bytes at most)")


def test_deliver_never_raises_even_when_signing_fails():
    _ua, sub = _device()
    out = push.deliver(sub, {"title": "t"}, private_key="not a key", sub_claim="https://gc.asaplabs.net",
                       ttl=60, urgency="normal", now=1_800_000_000,
                       transport=lambda *a, **k: pytest.fail("sent"))
    assert out == push.Outcome("failed", None, "the hub could not sign the message")



# ── review: the hard deadline, and the answer's cap ──────────────────────────

def _via_stub(monkeypatch, stub):
    monkeypatch.setattr(push, "allowed_ip", lambda ip: True)
    real = push._request
    monkeypatch.setattr(push, "_request", lambda host, ip, port, *a: real(
        "push.test", ip, stub.port, *a[:-2], stub.context, a[-1]))


def test_a_dripping_push_service_is_cut_at_the_hard_deadline(tmp_path, monkeypatch):
    """A byte every 0.1 s never trips a socket timeout: only the deadline
    (the worker thread's join, then shutting its sockets) ends the request."""
    stub = _Stub(tmp_path, body=("drip", 8))
    _via_stub(monkeypatch, stub)
    t0 = time.monotonic()
    try:
        with pytest.raises(push.PushTimeout):
            push.post(FCM, b"x", {}, timeout=1.0, resolve=lambda host: ["127.0.0.1"])
    finally:
        stub.close()
    assert time.monotonic() - t0 < 2.5


def test_a_huge_answer_is_read_only_up_to_the_cap(tmp_path):
    """The answer claims 10 MB: the hub reads MAX_ANSWER (64 KiB) and is done,
    without waiting for the rest."""
    stub = _Stub(tmp_path, body=("big", push.MAX_ANSWER + 8192))
    t0 = time.monotonic()
    try:
        assert stub.request(timeout=3.0) == (201, None)
    finally:
        stub.close()
    assert time.monotonic() - t0 < 2.0


# ── v9.3.1: Apple's push service on Windows (real failure on ASAPSV1, 2026-12-04) ──
# web.push.apple.com chains to "COMODO ECC Certification Authority", a root Windows
# only downloads on demand: Python's ssl, reading the Windows store, failed with
# "unable to get local issuer certificate" (proved on the GC-2 PC), so every iPhone
# alert failed while Google/Microsoft/Mozilla worked. The push context must trust
# the system's roots plus certifi's (Mozilla's) list, pinned in requirements.txt.

def test_the_push_tls_context_trusts_certifis_roots_too():
    import push
    ctx = push.tls_context()
    subjects = [dict(x[0] for x in c.get("subject", ())).get("commonName", "")
                for c in ctx.get_ca_certs()]
    assert "COMODO ECC Certification Authority" in subjects
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True


def test_a_request_without_a_context_uses_the_push_context(monkeypatch):
    import push
    made = []
    real = push.tls_context

    def spy():
        made.append(1)
        return real()

    monkeypatch.setattr(push, "tls_context", spy)

    class Boom(Exception):
        pass

    def no_connect(self):
        raise OSError("stop before the network")

    monkeypatch.setattr(push._Pinned, "connect", no_connect)
    try:
        push._request("web.push.apple.com", "17.188.143.78", 443, "/x", b"", {}, 1.0, None,
                      push._Sockets())
    except OSError:
        pass
    assert made == [1]


def test_a_certificate_failure_is_named_as_one():
    import push
    try:
        try:
            raise ssl.SSLCertVerificationError(1, "certificate verify failed: unable to get local issuer certificate")
        except ssl.SSLError as cause:
            raise push.PushFailed("no answer") from cause
    except push.PushFailed as exc:
        text = push.failure_text(exc)
    assert "certificate" in text and "could not be reached" not in text
    assert "http" not in text.lower()      # never the endpoint


def test_without_certifi_the_push_context_still_works(monkeypatch):
    import sys
    import push
    monkeypatch.setitem(sys.modules, "certifi", None)      # import certifi -> ImportError
    monkeypatch.setattr(push, "_TLS", None)
    ctx = push.tls_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    monkeypatch.setattr(push, "_TLS", None)                  # the next test builds it afresh
