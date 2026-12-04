"""ASP.NET Core Identity compatible password hashing.

The existing admn_user_master.password_hash values are produced by
Microsoft.AspNetCore.Identity.PasswordHasher (format v3):

    0x01 | prf:uint32be | iterations:uint32be | salt_len:uint32be | salt | subkey

prf 0=HMACSHA1, 1=HMACSHA256, 2=HMACSHA512. Hashes created here use v3/SHA512/100000
so the original .NET application keeps accepting them.
"""
import base64
import hashlib
import hmac
import os
import struct

_PRF = {0: "sha1", 1: "sha256", 2: "sha512"}
DEFAULT_ITERATIONS = 100_000


def make_password(password: str, iterations: int = DEFAULT_ITERATIONS) -> str:
    salt = os.urandom(16)
    subkey = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt, iterations, 32)
    blob = b"\x01" + struct.pack(">III", 2, iterations, len(salt)) + salt + subkey
    return base64.b64encode(blob).decode("ascii")


def check_password(password: str, encoded: str) -> bool:
    if not password or not encoded:
        return False
    try:
        raw = base64.b64decode(encoded)
    except (ValueError, TypeError):
        return False
    if not raw:
        return False
    if raw[0] == 0x01 and len(raw) >= 13:
        prf, iterations, salt_len = struct.unpack(">III", raw[1:13])
        algo = _PRF.get(prf)
        salt = raw[13:13 + salt_len]
        expected = raw[13 + salt_len:]
        if not algo or len(salt) != salt_len or len(expected) < 16:
            return False
        actual = hashlib.pbkdf2_hmac(algo, password.encode("utf-8"), salt, iterations, len(expected))
        return hmac.compare_digest(actual, expected)
    if raw[0] == 0x00 and len(raw) == 49:  # Identity v2: PBKDF2-SHA1, 1000 iterations
        salt, expected = raw[1:17], raw[17:]
        actual = hashlib.pbkdf2_hmac("sha1", password.encode("utf-8"), salt, 1000, 32)
        return hmac.compare_digest(actual, expected)
    return False
