"""push.py: Web Push, the transport for alerts since v9.3 (spec §26 "Server").

* **Encryption** (RFC 8291, ``aes128gcm``) is ``http_ece.encrypt`` and the
  **VAPID** signature (RFC 8292, ES256) is ``py_vapid``: both pinned in
  requirements.txt (Mozilla's web-push-libs; pywebpush is these two plus a
  ``requests`` call, which the hub makes itself, below). ``encrypt`` is
  checked against RFC 8291's own example (tests/test_push_crypto.py).
* **The key pair** is made once and kept in the store: the private key (32
  bytes, base64url) in ``settings_kv[VAPID_KEY]``; the public key is derived
  from it. The private key never leaves the store: it is never served, never
  logged, and the diagnostics bundle drops and redacts it (``VAPID_KEY`` is a
  secret key name: ``diagnostics.is_secret_key``).
"""
from __future__ import annotations

import base64
import re
import urllib.parse
from typing import Any, Optional

import admin_auth
import store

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
