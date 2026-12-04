"""v9.3 (spec §26 "Server"): Web Push encryption (RFC 8291, aes128gcm) and
VAPID signing (RFC 8292, ES256), done by the pinned libraries http-ece and
py-vapid through ``push``. The encryption is checked byte for byte against
RFC 8291's own example (§5 and Appendix A)."""
from __future__ import annotations

import base64
import json
import re
import threading
from pathlib import Path

import pytest

pytest.importorskip("http_ece")
pytest.importorskip("py_vapid")

from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec, utils  # noqa: E402

import push  # noqa: E402
import store  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def _d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# RFC 8291 §5 / Appendix A
PLAINTEXT = b"When I grow up, I want to be a watermelon"
AS_PRIVATE = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
UA_PUBLIC = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
UA_PRIVATE = "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
SALT = "DGv6ra1nlYgDCS1FRnbzlw"
BODY = ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
        "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
        "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def _private(raw: str):
    return ec.derive_private_key(int.from_bytes(_d(raw), "big"), ec.SECP256R1())


def test_encryption_matches_the_rfc_8291_example():
    out = push.encrypt(PLAINTEXT, UA_PUBLIC, AUTH, salt=_d(SALT),
                       sender_key=_private(AS_PRIVATE))
    assert push.b64url(out) == BODY
    assert len(out) == 144          # the example's 86-octet header + one record


def test_a_fresh_message_decrypts_with_the_browsers_keys():
    import http_ece
    ua = ec.generate_private_key(ec.SECP256R1())
    ua_pub = ua.public_key().public_bytes(serialization.Encoding.X962,
                                          serialization.PublicFormat.UncompressedPoint)
    auth = b"0123456789abcdef"
    body = push.encrypt(b'{"title": "GC-2: QC failed"}', push.b64url(ua_pub), push.b64url(auth))
    assert body[:16] != _d(SALT)                       # a random salt each time
    assert http_ece.decrypt(body, private_key=ua, auth_secret=auth,
                            version="aes128gcm") == b'{"title": "GC-2: QC failed"}'


@pytest.mark.parametrize("p256dh,auth", [
    ("not base64!", AUTH), (UA_PUBLIC, "short"), (push.b64url(b"\x04" + b"\x00" * 64), AUTH),
    (UA_PUBLIC[:-4], AUTH), (UA_PUBLIC, AUTH + "AA")])
def test_bad_browser_keys_are_refused(p256dh, auth):
    with pytest.raises(ValueError):
        push.encrypt(PLAINTEXT, p256dh, auth)


def test_a_message_too_big_for_one_record_is_refused():
    with pytest.raises(ValueError):
        push.encrypt(b"x" * 4000, UA_PUBLIC, AUTH)


# ── VAPID (RFC 8292) ─────────────────────────────────────────────────────────

def _jwt_parts(header: str):
    m = re.fullmatch(r"vapid t=([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+),"
                     r"k=([A-Za-z0-9_-]+)", header)
    assert m, header
    token, k = m.groups()
    head, claims, sig = token.split(".")
    return token, json.loads(_d(head)), json.loads(_d(claims)), _d(sig), k


def test_the_vapid_header_is_an_es256_jwt_for_the_push_service():
    key = push.new_private_key()
    header = push.vapid_authorization(key, "https://fcm.googleapis.com/fcm/send/abc:def",
                                      sub="https://gc.asaplabs.net", now=1_800_000_000)
    token, head, claims, sig, k = _jwt_parts(header)
    assert head == {"typ": "JWT", "alg": "ES256"}
    assert claims == {"aud": "https://fcm.googleapis.com", "exp": 1_800_000_000 + 12 * 3600,
                      "sub": "https://gc.asaplabs.net"}
    assert k == push.public_key_of(key)
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _d(k))
    r, s = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")
    pub.verify(utils.encode_dss_signature(r, s), token.rsplit(".", 1)[0].encode(),
               ec.ECDSA(hashes.SHA256()))                      # raises if wrong


def test_the_audience_keeps_a_port_and_drops_the_path():
    key = push.new_private_key()
    _t, _h, claims, _s, _k = _jwt_parts(push.vapid_authorization(
        key, "https://push.example.net:8443/push/x?y=1", sub="https://gc.asaplabs.net",
        now=1_800_000_000))
    assert claims["aud"] == "https://push.example.net:8443"


def test_a_lan_hub_address_is_not_the_subject():
    """RFC 8292's ``sub`` must be https: or mailto:, and Apple refuses a
    private host; a LAN hub URL falls back to the hub's public address."""
    assert push.vapid_subject("http://asapsv1:5560") == "https://gc.asaplabs.net"
    assert push.vapid_subject("https://gc.example.org") == "https://gc.example.org"
    assert push.vapid_subject("https://10.0.0.5") == "https://gc.asaplabs.net"


# ── the key pair, made once in the store ─────────────────────────────────────

def test_the_key_pair_is_made_once_and_kept(tmp_path):
    db = tmp_path / "gc.db"
    store.migrate(db)
    assert store.settings_kv.get(push.VAPID_KEY, db=db) is None
    first = push.public_key(db=db)
    raw = store.settings_kv.get(push.VAPID_KEY, db=db)
    assert raw and len(_d(raw)) == 32
    assert push.public_key(db=db) == first == push.public_key_of(raw)
    assert len(_d(first)) == 65 and _d(first)[0] == 4
    assert first not in raw and raw not in first


def test_two_threads_making_the_key_agree(tmp_path):
    db = tmp_path / "gc.db"
    store.migrate(db)
    got = []
    threads = [threading.Thread(target=lambda: got.append(push.public_key(db=db)))
               for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(got)) == 1


def test_the_private_key_is_a_secret_for_diagnostics():
    import diagnostics
    assert diagnostics.is_secret_key(push.VAPID_KEY) is True


def test_the_libraries_are_pinned():
    """py-vapid and cryptography pinned; http-ece is vendored (test_vendor_http_ece.py)."""
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    for pin in ("py-vapid==1.9.6", "cryptography==50.0.1"):
        assert re.search(rf"^{re.escape(pin)}\b", text, re.MULTILINE), pin
