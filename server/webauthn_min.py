"""Minimal WebAuthn (FIDO2) verification in Python stdlib (zero external packages).

Implements:
  - Minimal CBOR decoder for WebAuthn attestationObject & COSE_Key (ES256 / P-256)
  - Pure-Python NIST P-256 (secp256r1) ECDSA signature verification
  - Registration (attestation) and Authentication (assertion) verification
"""
import base64
import hashlib
import json
import struct
from typing import Any, Dict, Optional, Tuple

# NIST P-256 (secp256r1) domain parameters
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5


def b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64u_decode(text: str) -> bytes:
    s = (text or "").strip()
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode(s + pad)


# ── Minimal CBOR Decoder ─────────────────────────────────────────────────────
def cbor_decode(data: bytes) -> Any:
    val, pos = _cbor_read(data, 0)
    return val


def _cbor_uint(data: bytes, pos: int, add: int) -> Tuple[int, int]:
    if add < 24:
        return add, pos
    if add == 24:
        return data[pos], pos + 1
    if add == 25:
        return struct.unpack(">H", data[pos : pos + 2])[0], pos + 2
    if add == 26:
        return struct.unpack(">I", data[pos : pos + 4])[0], pos + 4
    if add == 27:
        return struct.unpack(">Q", data[pos : pos + 8])[0], pos + 8
    raise ValueError(f"unsupported CBOR additional info {add}")


def _cbor_read(data: bytes, pos: int) -> Tuple[Any, int]:
    if pos >= len(data):
        raise ValueError("truncated CBOR")
    initial = data[pos]
    pos += 1
    major = initial >> 5
    add = initial & 0x1F

    if major == 0:  # unsigned int
        return _cbor_uint(data, pos, add)
    if major == 1:  # negative int
        u, pos = _cbor_uint(data, pos, add)
        return -1 - u, pos
    if major == 2:  # byte string
        length, pos = _cbor_uint(data, pos, add)
        return data[pos : pos + length], pos + length
    if major == 3:  # text string
        length, pos = _cbor_uint(data, pos, add)
        return data[pos : pos + length].decode("utf-8", errors="replace"), pos + length
    if major == 4:  # array
        length, pos = _cbor_uint(data, pos, add)
        arr = []
        for _ in range(length):
            item, pos = _cbor_read(data, pos)
            arr.append(item)
        return arr, pos
    if major == 5:  # map
        length, pos = _cbor_uint(data, pos, add)
        mp: Dict[Any, Any] = {}
        for _ in range(length):
            k, pos = _cbor_read(data, pos)
            v, pos = _cbor_read(data, pos)
            mp[k] = v
        return mp, pos
    if major == 7:
        if add == 20:
            return False, pos
        if add == 21:
            return True, pos
        if add == 22:
            return None, pos
    raise ValueError(f"unsupported CBOR major={major} add={add}")


# ── NIST P-256 (secp256r1) ECDSA Verification ────────────────────────────────
def _pt_add(p1: Optional[Tuple[int, int]], p2: Optional[Tuple[int, int]]) -> Optional[Tuple[int, int]]:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % _P == 0:
            return None
        lam = ((3 * x1 * x1 + _A) * pow((2 * y1) % _P, -1, _P)) % _P
    else:
        lam = ((y2 - y1) * pow((x2 - x1) % _P, -1, _P)) % _P
    x3 = (lam * lam - x1 - x2) % _P
    y3 = (lam * (x1 - x3) - y1) % _P
    return (x3, y3)


def _pt_mul(k: int, pt: Tuple[int, int]) -> Tuple[int, int] | None:
    res = None
    addend: Tuple[int, int] | None = pt
    while k > 0:
        if k & 1:
            res = _pt_add(res, addend)
        addend = _pt_add(addend, addend)
        k >>= 1
    return res


def _is_on_curve(x: int, y: int) -> bool:
    if not (0 <= x < _P and 0 <= y < _P):
        return False
    b = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
    return (y * y - (x * x * x + _A * x + b)) % _P == 0


def _decode_der_sig(sig: bytes) -> Tuple[int, int]:
    if len(sig) < 8 or sig[0] != 0x30:
        raise ValueError("invalid DER signature")
    pos = 2
    if sig[1] & 0x80:
        pos += sig[1] & 0x7F
    if sig[pos] != 0x02:
        raise ValueError("invalid DER r tag")
    r_len = sig[pos + 1]
    r = int.from_bytes(sig[pos + 2 : pos + 2 + r_len], "big")
    pos = pos + 2 + r_len
    if sig[pos] != 0x02:
        raise ValueError("invalid DER s tag")
    s_len = sig[pos + 1]
    s = int.from_bytes(sig[pos + 2 : pos + 2 + s_len], "big")
    return r, s


def verify_es256(pub_x: bytes, pub_y: bytes, message: bytes, der_sig: bytes) -> bool:
    x = int.from_bytes(pub_x, "big")
    y = int.from_bytes(pub_y, "big")
    if not _is_on_curve(x, y):
        return False
    r, s = _decode_der_sig(der_sig)
    if not (1 <= r < _N and 1 <= s < _N):
        return False
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    w = pow(s, -1, _N)
    u1 = (z * w) % _N
    u2 = (r * w) % _N
    pt = _pt_add(_pt_mul(u1, (_GX, _GY)), _pt_mul(u2, (x, y)))
    if pt is None:
        return False
    return (pt[0] % _N) == r


# ── WebAuthn Verification Helpers ────────────────────────────────────────────
def _verify_client_data(
    client_data_b64: str, expected_type: str, expected_challenge: str, expected_origin: str
) -> bytes:
    raw = b64u_decode(client_data_b64)
    obj = json.loads(raw.decode("utf-8"))
    if obj.get("type") != expected_type:
        raise ValueError("Unexpected WebAuthn ceremony type.")
    if obj.get("challenge") != expected_challenge:
        raise ValueError("Invalid or expired Passkey challenge.")
    origin = (obj.get("origin") or "").rstrip("/")
    if expected_origin and origin != expected_origin.rstrip("/"):
        raise ValueError(f"Passkey origin mismatch ({origin}).")
    return raw


def verify_registration(
    credential: dict,
    expected_challenge: str,
    expected_rp_id: str,
    expected_origin: str,
) -> Tuple[str, bytes, bytes, int]:
    """Verify navigator.credentials.create response; return (cred_id_b64, pub_x, pub_y, sign_count)."""
    resp = credential.get("response") or {}
    _verify_client_data(
        str(resp.get("clientDataJSON", "")),
        "webauthn.create",
        expected_challenge,
        expected_origin,
    )

    att = cbor_decode(b64u_decode(str(resp.get("attestationObject", ""))))
    auth_data: bytes = att.get("authData", b"")
    if len(auth_data) < 55:
        raise ValueError("Invalid authenticator data.")

    rp_hash = auth_data[:32]
    if rp_hash != hashlib.sha256(expected_rp_id.encode("utf-8")).digest():
        raise ValueError("Passkey RP ID mismatch.")

    flags = auth_data[32]
    if not (flags & 0x01) or not (flags & 0x40):  # UP + AT flags
        raise ValueError("Passkey did not provide attested credential data.")

    sign_count = struct.unpack(">I", auth_data[33:37])[0]
    cred_len = struct.unpack(">H", auth_data[53:55])[0]
    cred_id = auth_data[55 : 55 + cred_len]
    cose_bytes = auth_data[55 + cred_len :]
    cose = cbor_decode(cose_bytes)

    # COSE_Key: 1=kty (2=EC2), 3=alg (-7=ES256), -1=crv (1=P-256), -2=x, -3=y
    if cose.get(1) != 2 or cose.get(3) != -7 or cose.get(-1) != 1:
        raise ValueError("Only ES256 (P-256) Passkeys are supported.")
    pub_x = cose.get(-2)
    pub_y = cose.get(-3)
    if not isinstance(pub_x, bytes) or not isinstance(pub_y, bytes) or len(pub_x) != 32 or len(pub_y) != 32:
        raise ValueError("Invalid P-256 public key in Passkey.")
    if not _is_on_curve(int.from_bytes(pub_x, "big"), int.from_bytes(pub_y, "big")):
        raise ValueError("Passkey public key is not on curve P-256.")

    return b64u_encode(cred_id), pub_x, pub_y, sign_count


def verify_assertion(
    credential: dict,
    expected_challenge: str,
    expected_rp_id: str,
    expected_origin: str,
    pub_x: bytes,
    pub_y: bytes,
    prev_sign_count: int,
) -> int:
    """Verify navigator.credentials.get assertion and return updated sign_count."""
    resp = credential.get("response") or {}
    client_bytes = _verify_client_data(
        str(resp.get("clientDataJSON", "")),
        "webauthn.get",
        expected_challenge,
        expected_origin,
    )
    auth_data = b64u_decode(str(resp.get("authenticatorData", "")))
    if len(auth_data) < 37:
        raise ValueError("Invalid authenticator data.")

    if auth_data[:32] != hashlib.sha256(expected_rp_id.encode("utf-8")).digest():
        raise ValueError("Passkey RP ID mismatch.")
    if not (auth_data[32] & 0x01):  # User Present
        raise ValueError("Passkey user presence check failed.")

    sign_count = struct.unpack(">I", auth_data[33:37])[0]
    if prev_sign_count > 0 and sign_count > 0 and sign_count <= prev_sign_count:
        raise ValueError("Passkey sign count anomaly detected.")

    sig = b64u_decode(str(resp.get("signature", "")))
    signed_payload = auth_data + hashlib.sha256(client_bytes).digest()
    if not verify_es256(pub_x, pub_y, signed_payload, sig):
        raise ValueError("Invalid Passkey signature.")

    return sign_count
