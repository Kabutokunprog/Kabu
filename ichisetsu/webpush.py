"""Web Push（スマホへの通知）を送るための最小限の実装。

RFC 8291（中身の暗号化 aes128gcm）と RFC 8292（VAPID 署名）に沿って、
cryptography ライブラリだけで通知を組み立てる。
"""
import base64
import json
import os
import struct
import time
from urllib.parse import urlparse

import requests
from cryptography.hazmat.primitives import hashes, hmac, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def b64u_encode(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64u_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _hmac(key: bytes, data: bytes) -> bytes:
    h = hmac.HMAC(key, hashes.SHA256())
    h.update(data)
    return h.finalize()


def _raw_public(pub: ec.EllipticCurvePublicKey) -> bytes:
    return pub.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def load_private_key(b64u_raw: str) -> ec.EllipticCurvePrivateKey:
    """環境変数に入れた秘密鍵（32バイトをbase64url化したもの）を読み込む。"""
    return ec.derive_private_key(int.from_bytes(b64u_decode(b64u_raw), "big"), ec.SECP256R1())


def public_key_b64u(priv: ec.EllipticCurvePrivateKey) -> str:
    """ブラウザに渡す公開鍵（applicationServerKey）。"""
    return b64u_encode(_raw_public(priv.public_key()))


def generate_private_key_b64u() -> str:
    priv = ec.generate_private_key(ec.SECP256R1())
    return b64u_encode(priv.private_numbers().private_value.to_bytes(32, "big"))


def encrypt(payload: bytes, p256dh: str, auth: str, salt: bytes = None, as_priv=None) -> bytes:
    """RFC 8291 に沿って通知の中身を暗号化し、送信する本文（ヘッダ＋暗号文）を返す。"""
    ua_pub_raw = b64u_decode(p256dh)
    auth_secret = b64u_decode(auth)
    ua_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub_raw)
    as_priv = as_priv or ec.generate_private_key(ec.SECP256R1())
    as_pub_raw = _raw_public(as_priv.public_key())
    salt = salt or os.urandom(16)

    shared = as_priv.exchange(ec.ECDH(), ua_pub)
    prk_key = _hmac(auth_secret, shared)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_pub_raw + as_pub_raw + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]

    ciphertext = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    header = salt + struct.pack("!I", 4096) + bytes([len(as_pub_raw)]) + as_pub_raw
    return header + ciphertext


def vapid_headers(endpoint: str, priv: ec.EllipticCurvePrivateKey, subject: str) -> dict:
    """RFC 8292 の VAPID 認証ヘッダを作る（ES256 署名の JWT）。"""
    u = urlparse(endpoint)
    head = b64u_encode(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": subject}
    body = b64u_encode(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{head}.{body}".encode()
    r, s = decode_dss_signature(priv.sign(signing_input, ec.ECDSA(hashes.SHA256())))
    sig = b64u_encode(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return {"Authorization": f"vapid t={head}.{body}.{sig}, k={public_key_b64u(priv)}"}


def send(sub: dict, message: dict, priv, subject: str, ttl: int = 6 * 3600, topic: str = None) -> int:
    """1台の端末へ通知を送り、HTTPステータスを返す（404/410 は登録が無効になった印）。"""
    data = encrypt(json.dumps(message, ensure_ascii=False).encode(), sub["p256dh"], sub["auth"])
    headers = {
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(ttl),
        "Urgency": "normal",
        **vapid_headers(sub["endpoint"], priv, subject),
    }
    if topic:
        headers["Topic"] = topic
    resp = requests.post(sub["endpoint"], data=data, headers=headers, timeout=15)
    return resp.status_code
