"""push.py: Web Push, the transport for alerts since v9.3 (spec §26 "Server").

* **Encryption** (RFC 8291, ``aes128gcm``) is ``http_ece.encrypt`` (http-ece
  1.2.1, vendored as ``http_ece.py``: its PyPI release is an sdist) and the
  **VAPID** signature (RFC 8292, ES256) is ``py_vapid`` (pinned in
  requirements.txt): Mozilla's web-push-libs; pywebpush is these two plus a
  ``requests`` call, which the hub makes itself, below. ``encrypt`` is
  checked against RFC 8291's own example (tests/test_push_crypto.py).
* **The key pair** is made once and kept in the store: the private key (32
  bytes, base64url) in ``settings_kv[VAPID_KEY]``; the public key is derived
  from it. The private key never leaves the store: it is never served, never
  logged, and the diagnostics bundle drops and redacts it (``VAPID_KEY`` is a
  secret key name: ``diagnostics.is_secret_key``).
* **One request** (``post``): https to a public push service only (SSRF
  guard), pinned to the checked address, no redirects, a hard deadline.
  ``deliver`` encrypts one message for one device, signs it and reads the
  answer: ``ok``, ``gone`` (404/410: drop the subscription) or ``failed``
  with the reason in words that never carry the endpoint (a secret URL).
"""
from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import logging
import os
import re
import socket
import ssl
import threading
import urllib.parse
from typing import Any, NamedTuple, Optional

import admin_auth
import store

log = logging.getLogger("push")

VAPID_KEY = "push_vapid_private_key"
MAX_RECORD = 4096
HEADER_BYTES = 86                 # salt 16 + rs 4 + idlen 1 + the sender's key 65
MAX_PLAINTEXT = MAX_RECORD - HEADER_BYTES - 17     # one record: a 0x02 delimiter + the tag
VAPID_LIFETIME_S = 12 * 3600      # RFC 8292: at most 24 hours
_B64URL_RE = re.compile(r"[A-Za-z0-9_-]+={0,2}")
_SUB_HOST_RE = re.compile(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def unb64url(text: Any) -> bytes:
    """Strict base64url (padding optional); ``ValueError`` otherwise."""
    if not isinstance(text, str) or not _B64URL_RE.fullmatch(text):
        raise ValueError("not base64url")
    raw = text.rstrip("=")
    try:
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except (ValueError, TypeError) as exc:
        raise ValueError("not base64url") from exc


def _ec():
    from cryptography.hazmat.primitives.asymmetric import ec
    return ec


def browser_key(p256dh: Any) -> bytes:
    """The subscription's ``p256dh``: an uncompressed P-256 point (65 bytes,
    on the curve); ``ValueError`` otherwise."""
    raw = unb64url(p256dh)
    if len(raw) != 65 or raw[0] != 4:
        raise ValueError("p256dh is not an uncompressed P-256 key")
    ec = _ec()
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)   # ValueError off the curve
    return raw


def auth_secret(auth: Any) -> bytes:
    """The subscription's ``auth``: 16 bytes; ``ValueError`` otherwise."""
    raw = unb64url(auth)
    if len(raw) != 16:
        raise ValueError("auth is not 16 bytes")
    return raw


def encrypt(plaintext: bytes, p256dh: str, auth: str, *, salt: Optional[bytes] = None,
            sender_key=None) -> bytes:
    """One push message body (RFC 8291 ``aes128gcm``, one record). ``salt``
    and ``sender_key`` are random unless given (RFC 8291's example)."""
    import http_ece
    if len(plaintext) > MAX_PLAINTEXT:
        raise ValueError(f"a push message holds at most {MAX_PLAINTEXT} bytes")
    dh, secret = browser_key(p256dh), auth_secret(auth)
    if sender_key is None:
        ec = _ec()
        sender_key = ec.generate_private_key(ec.SECP256R1())
    return http_ece.encrypt(plaintext, salt=salt, private_key=sender_key, dh=dh,
                            auth_secret=secret, version="aes128gcm", rs=MAX_RECORD)


# ── VAPID ───────────────────────────────────────────────────────────────────

def new_private_key() -> str:
    """A new P-256 private key: its 32-byte scalar, base64url."""
    ec = _ec()
    key = ec.generate_private_key(ec.SECP256R1())
    return b64url(key.private_numbers().private_value.to_bytes(32, "big"))


def _private(raw: str):
    ec = _ec()
    return ec.derive_private_key(int.from_bytes(unb64url(raw), "big"), ec.SECP256R1())


def public_key_of(private_raw: str) -> str:
    """The public key for ``private_raw`` as the browser wants it
    (``applicationServerKey``: the uncompressed point, base64url)."""
    from cryptography.hazmat.primitives import serialization
    pub = _private(private_raw).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return b64url(pub)


def _private_key(db) -> str:
    """The stored private key, made (once, whoever comes first) when absent."""
    with store._writing(db) as conn:
        conn.execute("INSERT INTO settings_kv(key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO NOTHING", (VAPID_KEY, new_private_key()))
        return conn.execute("SELECT value FROM settings_kv WHERE key=?",
                            (VAPID_KEY,)).fetchone()[0]


def public_key(*, db=None) -> str:
    """``GET /api/push/key``: the hub's VAPID public key (made once)."""
    return public_key_of(_private_key(admin_auth.hub_db() if db is None else db))


def origin(endpoint: str) -> str:
    """``https://host[:port]`` of a push endpoint (the JWT's audience)."""
    u = urllib.parse.urlsplit(endpoint)
    host = (u.hostname or "").lower()
    port = f":{u.port}" if u.port and u.port != 443 else ""
    return f"https://{host}{port}"


def vapid_subject(hub_url: Optional[str]) -> str:
    """The JWT's ``sub``: the hub's own https address when it is a public
    name (no port or path), else ``admin_auth.DEFAULT_HUB_URL``: RFC 8292
    wants https: or mailto:, and push services refuse a LAN host."""
    u = urllib.parse.urlsplit(hub_url or "")
    host = (u.hostname or "")
    if (u.scheme == "https" and _SUB_HOST_RE.fullmatch(host) and not u.port
            and not re.fullmatch(r"[0-9.]+", host)):
        return f"https://{host.lower()}"
    return admin_auth.DEFAULT_HUB_URL


def vapid_authorization(private_raw: str, endpoint: str, *, sub: str, now: float) -> str:
    """``Authorization: vapid t=<JWT>,k=<public key>`` for one push request."""
    from py_vapid import Vapid02
    claims = {"aud": origin(endpoint), "exp": int(now) + VAPID_LIFETIME_S, "sub": sub}
    return Vapid02(_private(private_raw)).sign(claims)["Authorization"]


# ── one push request (SSRF-safe) ────────────────────────────────────────────
#
# The endpoint comes from a browser, so the hub POSTs to it only when it is an
# https push service on a public address: ``endpoint_problem`` (the URL's
# form: https, a DNS name with a dot, port 443, no credentials or fragment;
# never this machine, the LAN, an IP literal or ``*.local``; and one of the
# browsers' push services, ``PUSH_SERVICES``, checked at subscribe and at
# every send), then every
# address the name resolves to must be public (``allowed_ip``), and the
# connection goes to the address that was checked, with TLS verified against
# the name (``_request``: no second lookup, so no DNS rebinding). Nothing
# follows a redirect (http.client never does), the answer is read up to
# 64 KiB, and the whole request ends within ``timeout`` whatever the far end
# does: it runs on a daemon thread whose sockets are shut at the deadline.


PUSH_PORT = 443
TIMEOUT_SECONDS = 8
OFF_ENV = "GC_PUSH_OFFLINE"        # set: nothing is sent (the test suite sets it; never on ASAPSV1)
# The browsers' push services (review, v9.3): an exact name, or ".name" for its subdomains.
PUSH_SERVICES = ("fcm.googleapis.com",                       # Chrome, Android, Opera, Samsung
                 ".notify.windows.com",                      # Edge (WNS)
                 "web.push.apple.com",                       # Safari, iPhone and iPad
                 ".push.services.mozilla.com")               # Firefox (updates., autopush.)
NOT_A_PUSH_SERVICE = ("the push address must be one of the browsers' push services "
                      "(Google, Microsoft, Apple, Mozilla)")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")
MAX_ENDPOINT = 2048
MAX_ANSWER = 64 * 1024
_LAN_SUFFIXES = (".localhost", ".local", ".lan", ".internal", ".home.arpa", ".localdomain")
_HOST_RE = re.compile(r"(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                      r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+")
_PATH_RE = re.compile(r"[\x21-\x7e]*")


class PushError(Exception):
    """A push request that did not get an HTTP answer."""


class PushRefused(PushError):
    """The endpoint is not a public https push service (nothing was sent)."""


class PushFailed(PushError):
    """No answer: the name did not resolve, the connection or TLS failed."""


class PushTimeout(PushError):
    """No complete answer within the deadline."""


class PushOff(PushFailed):
    """``GC_PUSH_OFFLINE`` is set: nothing is resolved or sent."""


def endpoint_problem(url: Any) -> Optional[str]:
    """Why ``url`` can't be a push endpoint, or None when its form is fine."""
    if not isinstance(url, str) or not url:
        return "the push address is missing"
    if len(url) > MAX_ENDPOINT or not _PATH_RE.fullmatch(url):
        return "the push address is too long or holds spaces or control characters"
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        return "the push address is not a URL"
    if u.scheme != "https":
        return "the push address must be https"
    if u.username is not None or u.password is not None or "@" in u.netloc:
        return "the push address must not hold a user name or password"
    if u.fragment or url.endswith("#"):
        return "the push address must not have a fragment"
    if port not in (None, PUSH_PORT):
        return "the push address must use the https port"
    host = (u.hostname or "").rstrip(".").lower()
    if not _HOST_RE.fullmatch(host) or re.fullmatch(r"[0-9.]+|0x[0-9a-f.x]+", host):
        return "the push address must be a public name, not an address"
    if host == "localhost" or host.endswith(_LAN_SUFFIXES):
        return "the push address must not be this machine or the lab network"
    try:
        socket.inet_aton(host)          # 127.1, 0x7f.1, 2130706433: an address after all
        return "the push address must be a public name, not an address"
    except OSError:
        pass
    if not push_service(host):
        return NOT_A_PUSH_SERVICE
    return None


def push_service(host: str) -> bool:
    """``host`` is one of ``PUSH_SERVICES`` (case-insensitive, no trailing dot)."""
    h = host.rstrip(".").lower()
    return any(h.endswith(s) and len(h) > len(s) if s.startswith(".") else h == s
               for s in PUSH_SERVICES)


def _v4_ok(ip) -> bool:
    return bool(ip.is_global) and not ip.is_multicast


def allowed_ip(text: Any) -> bool:
    """A public unicast address: never loopback, private, link-local, shared,
    reserved, multicast or unspecified. IPv6 site-local (fec0::/10) and
    IPv4-compatible (::/96) are refused; an IPv4 inside an IPv6 address
    (::ffff:, NAT64 64:ff9b::/96, 6to4, Teredo's server and client) must be
    public itself, and the IPv6 address too (except a mapped one, which is
    its IPv4)."""
    try:
        ip = ipaddress.ip_address(str(text).split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        return _v4_ok(ip)
    if ip.ipv4_mapped is not None:
        return _v4_ok(ip.ipv4_mapped)
    if ip.is_site_local or int(ip) >> 32 == 0 or ip in _NAT64_LOCAL:
        return False
    inner = []
    if ip in _NAT64:
        inner.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    if ip.sixtofour is not None:
        inner.append(ip.sixtofour)
    if ip.teredo is not None:
        inner.extend(ip.teredo)
    if not all(_v4_ok(v4) for v4 in inner):
        return False
    return bool(ip.is_global) and not ip.is_multicast


def _resolve(host: str) -> list:
    """Every address ``host`` resolves to (TCP, port 443)."""
    try:
        infos = socket.getaddrinfo(host, PUSH_PORT, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise PushFailed("the name did not resolve") from exc
    out = []
    for info in infos:
        ip = info[4][0]
        if ip not in out:
            out.append(ip)
    return out


class _Sockets:
    """The sockets one request opened, so the deadline can shut them."""

    def __init__(self):
        self._lock = threading.Lock()
        self._socks: list = []
        self._aborted = False

    def add(self, sock) -> None:
        with self._lock:
            self._socks.append(sock)
            aborted = self._aborted
        if aborted:
            self._kill(sock)

    def abort(self) -> None:
        with self._lock:
            self._aborted = True
            socks = list(self._socks)
        for s in socks:
            self._kill(s)

    @staticmethod
    def _kill(sock) -> None:
        for step in (lambda: sock.shutdown(socket.SHUT_RDWR), sock.close):
            try:
                step()
            except OSError:
                pass


class _Pinned(http.client.HTTPSConnection):
    """HTTPS to ``ip``, TLS verified against ``host`` (the checked address)."""

    def __init__(self, host: str, ip: str, port: int, timeout: float, context, holder):
        super().__init__(host, port, timeout=timeout, context=context)
        self._ip, self._holder = ip, holder

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self._holder.add(sock)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


_TLS_LOCK = threading.Lock()
_TLS = None


def tls_context() -> ssl.SSLContext:
    """The TLS context for push services: the system's roots plus certifi's
    (Mozilla's) list. On Windows, Python reads only the roots already in the
    Windows store, and Windows downloads some roots on demand: Apple's push
    service (web.push.apple.com) chains to "COMODO ECC Certification Authority",
    which a server may not have yet, so every iPhone alert failed on ASAPSV1
    with "unable to get local issuer certificate" (v9.3.1). Verification stays
    full: CERT_REQUIRED and the host name checked. Made once, then shared."""
    global _TLS
    with _TLS_LOCK:
        if _TLS is None:
            ctx = ssl.create_default_context()
            try:
                import certifi
                ctx.load_verify_locations(cafile=certifi.where())
            except (ImportError, OSError, ssl.SSLError):
                log.warning("push: certifi's roots could not be loaded; only the system's are used")
            _TLS = ctx
        return _TLS


def _request(host: str, ip: str, port: int, target: str, body: bytes, headers: dict,
             timeout: float, context, holder: _Sockets) -> tuple:
    """One POST; ``(status, Retry-After or None)``. Raises on no answer."""
    conn = _Pinned(host, ip, port, timeout, context or tls_context(), holder)
    try:
        conn.request("POST", target, body=body, headers=headers)
        resp = conn.getresponse()
        resp.read(MAX_ANSWER)
        return resp.status, resp.getheader("Retry-After")
    finally:
        conn.close()


def post(endpoint: str, body: bytes, headers: dict, *, timeout: float = TIMEOUT_SECONDS,
         resolve=_resolve, context=None) -> tuple:
    """POST ``body`` to a push endpoint under the rules above:
    ``(status, retry_after)``, or ``PushRefused``/``PushFailed``/``PushTimeout``."""
    if os.environ.get(OFF_ENV, "").strip() not in ("", "0"):
        raise PushOff(f"{OFF_ENV} is set")
    problem = endpoint_problem(endpoint)
    if problem:
        raise PushRefused(problem)
    u = urllib.parse.urlsplit(endpoint)
    host = u.hostname.rstrip(".").lower()
    target = (u.path or "/") + (f"?{u.query}" if u.query else "")
    holder, box = _Sockets(), {}

    def run():
        try:
            ips = resolve(host)
            if not ips or not all(allowed_ip(ip) for ip in ips):
                raise PushRefused("the push service's name points at this network")
            last: Optional[BaseException] = None
            for ip in ips:
                try:
                    box["ok"] = _request(host, ip, PUSH_PORT, target, body, headers, timeout,
                                         context, holder)
                    return
                except (TimeoutError, socket.timeout) as exc:
                    raise PushTimeout("no answer in time") from exc
                except (OSError, http.client.HTTPException) as exc:
                    last = exc
                    if holder._aborted:
                        break
            raise PushFailed("no answer") from last
        except BaseException as exc:  # handed to the caller
            box["err"] = exc

    worker = threading.Thread(target=run, name="gc-push", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        holder.abort()
        raise PushTimeout(f"no complete answer within {timeout} s")
    if "err" in box:
        err = box["err"]
        raise err if isinstance(err, PushError) else PushFailed("no answer") from err
    return box["ok"]


def failure_text(exc: BaseException) -> str:
    """Why a push failed, in words that never carry the endpoint (a secret)."""
    if isinstance(exc, PushTimeout):
        return f"the push service did not answer within {TIMEOUT_SECONDS} s"
    if isinstance(exc, PushOff):
        return f"sending is off on this hub ({OFF_ENV} is set)"
    if isinstance(exc, PushRefused):
        return "the device's push address is not a public https push service"
    cause, seen = exc.__cause__ or exc.__context__, 0
    while cause is not None and seen < 5:
        if isinstance(cause, ssl.SSLCertVerificationError):
            return "the push service's certificate could not be checked on this server"
        cause, seen = cause.__cause__ or cause.__context__, seen + 1
    return "the push service could not be reached"


# ── one message to one device ───────────────────────────────────────────────

GONE = (404, 410)                 # RFC 8030: the subscription has ended
_WHY = {429: "too many messages", 413: "the message is too large",
        401: "it refused the hub's signature", 403: "it refused the hub's signature",
        400: "it refused the request"}


class Outcome(NamedTuple):
    """``kind``: ``ok`` (the push service took it), ``gone`` (404/410: the
    subscription ended; drop it) or ``failed`` (``error`` says why, in words)."""
    kind: str
    status: Optional[int]
    error: Optional[str]


def deliver(sub: dict, message: dict, *, private_key: str, sub_claim: str, ttl: int,
            urgency: str, now: float, transport=None,
            timeout: float = TIMEOUT_SECONDS) -> Outcome:
    """Encrypt ``message`` (JSON) for one subscription row and POST it to its
    endpoint, signed with the hub's VAPID key. Never raises."""
    import version
    plain = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(plain) > MAX_PLAINTEXT:
        return Outcome("failed", None, f"the alert is too long for one push message "
                                       f"({MAX_PLAINTEXT} bytes at most)")
    try:
        body = encrypt(plain, sub["p256dh"], sub["auth"])
    except ValueError:
        return Outcome("failed", None, "this device's keys are not valid")
    try:
        auth = vapid_authorization(private_key, sub["endpoint"], sub=sub_claim, now=now)
    except Exception:  # noqa: BLE001 - never raises: a bad stored key is a failed send
        return Outcome("failed", None, "the hub could not sign the message")
    headers = {"Content-Type": "application/octet-stream", "Content-Encoding": "aes128gcm",
               "TTL": str(int(ttl)), "Urgency": urgency, "Authorization": auth,
               "User-Agent": f"gc-hub/{version.APP_VERSION}"}
    try:
        status, _retry = (transport or post)(sub["endpoint"], body, headers, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - every failure becomes words
        return Outcome("failed", None, failure_text(exc))
    if 200 <= status < 300:
        return Outcome("ok", status, None)
    if status in GONE:
        return Outcome("gone", status, "the push service no longer knows this device")
    why = _WHY.get(status)
    return Outcome("failed", status, f"the push service answered HTTP {status}"
                   + (f" ({why})" if why else ""))
