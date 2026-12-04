"""Phone notifications ("Web Push") with no extra service and no extra settings.

- The server's notification keys (VAPID) are made automatically the first time and kept in the database,
  so they survive restarts (phones only accept notifications signed with the same key they subscribed with).
- Messages are encrypted exactly as the Web Push standard says (RFC 8291 aes128gcm, RFC 8292 VAPID),
  using only the `cryptography` library + Python's own urllib.
"""
import base64
import json
import logging
import os
import struct
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives import hashes, hmac, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from db import connection

log = logging.getLogger("studypilot.push")
CONTACT = os.getenv("PUSH_CONTACT", "mailto:studypilot@example.com")


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(text: str) -> bytes:
    text = (text or "").strip()
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _hmac(key: bytes, data: bytes) -> bytes:
    h = hmac.HMAC(key, hashes.SHA256())
    h.update(data)
    return h.finalize()


def _raw_public(pub) -> bytes:
    return pub.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


# ------------------------------------------------------------------ storage
def init_push_tables():
    with connection() as db:
        db.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)")
        db.execute(
            """CREATE TABLE IF NOT EXISTS push_subscriptions (
            endpoint TEXT PRIMARY KEY, student_id TEXT NOT NULL, p256dh TEXT NOT NULL, auth TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP)"""
        )


_KEY_CACHE = {}


def vapid_keys():
    """(private_key_object, public_key_b64url). Made once, then kept in the database."""
    if "k" in _KEY_CACHE:
        return _KEY_CACHE["k"]
    with connection() as db:
        row = db.execute("SELECT value FROM app_settings WHERE key = ?", ("vapid_private_pem",)).fetchone()
        if row:
            pem = row[0].encode()
        else:
            key = ec.generate_private_key(ec.SECP256R1())
            pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            db.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                ("vapid_private_pem", pem.decode()),
            )
            # if two workers raced, use whichever key was saved first
            pem = db.execute("SELECT value FROM app_settings WHERE key = ?", ("vapid_private_pem",)).fetchone()[0].encode()
    priv = serialization.load_pem_private_key(pem, password=None)
    _KEY_CACHE["k"] = (priv, b64u(_raw_public(priv.public_key())))
    return _KEY_CACHE["k"]


def save_subscription(student_id: str, sub: dict):
    endpoint = str(sub.get("endpoint") or "")
    keys = sub.get("keys") or {}
    p256dh, auth = str(keys.get("p256dh") or ""), str(keys.get("auth") or "")
    if not endpoint.startswith("https://") or len(unb64u(p256dh)) != 65 or len(unb64u(auth)) < 16:
        raise ValueError("That notification permission didn't come through properly.")
    with connection() as db:
        db.execute(
            "INSERT INTO push_subscriptions (endpoint, student_id, p256dh, auth) VALUES (?,?,?,?) "
            "ON CONFLICT(endpoint) DO UPDATE SET student_id = excluded.student_id, p256dh = excluded.p256dh, auth = excluded.auth",
            (endpoint, student_id, p256dh, auth),
        )


def remove_subscription(endpoint: str):
    with connection() as db:
        db.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))


def subscriptions_for(student_id: str):
    with connection() as db:
        rows = db.execute("SELECT endpoint, p256dh, auth FROM push_subscriptions WHERE student_id = ?", (student_id,)).fetchall()
    return [{"endpoint": r[0], "keys": {"p256dh": r[1], "auth": r[2]}} for r in rows]


# ------------------------------------------------------------------ RFC 8291 encryption
def encrypt(plaintext: bytes, ua_public: bytes, auth_secret: bytes, as_private=None, salt: bytes = None) -> bytes:
    """aes128gcm body for one push message (as_private/salt are only passed in by tests)."""
    as_private = as_private or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    as_public = _raw_public(as_private.public_key())
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    ecdh_secret = as_private.exchange(ec.ECDH(), ua_key)

    prk_key = _hmac(auth_secret, ecdh_secret)
    key_info = b"WebPush: info\x00" + ua_public + as_public
    ikm = _hmac(prk_key, key_info + b"\x01")[:32]
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]

    ciphertext = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)
    header = salt + struct.pack("!I", 4096) + bytes([len(as_public)]) + as_public
    return header + ciphertext


# ------------------------------------------------------------------ RFC 8292 VAPID
def vapid_header(endpoint: str) -> str:
    priv, pub = vapid_keys()
    u = urllib.parse.urlsplit(endpoint)
    claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": CONTACT}
    signing_input = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode()) + "." + b64u(
        json.dumps(claims, separators=(",", ":")).encode()
    )
    der = priv.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    jwt = signing_input + "." + b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={jwt}, k={pub}"


def send(sub: dict, payload: dict, ttl: int = 6 * 3600) -> bool:
    """Send one notification. Returns True if the push service accepted it."""
    endpoint = sub["endpoint"]
    try:
        body = encrypt(json.dumps(payload).encode(), unb64u(sub["keys"]["p256dh"]), unb64u(sub["keys"]["auth"]))
        req = urllib.request.Request(
            endpoint,
            data=body,
            method="POST",
            headers={
                "Authorization": vapid_header(endpoint),
                "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream",
                "TTL": str(ttl),
                "Urgency": "high",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):  # the phone unsubscribed or the browser data was cleared
            remove_subscription(endpoint)
        else:
            log.info("Push not delivered (%s): %s", exc.code, exc.read()[:200])
    except Exception as exc:
        log.info("Push not delivered: %s", str(exc)[:200])
    return False


def notify_student(student_id: str, payload: dict) -> int:
    sent = 0
    for sub in subscriptions_for(student_id):
        sent += 1 if send(sub, payload) else 0
    return sent