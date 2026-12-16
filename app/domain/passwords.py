"""Password hashing with scrypt (stdlib: no extra dependency).

Hashes are self-describing, ``scrypt$n$r$p$salt$digest`` (base64), so the cost can be raised
later while old hashes keep verifying. Verification is constant-time.
"""
import base64
import functools
import hashlib
import hmac
import secrets

_N, _R, _P = 2**14, 8, 1
_MAXMEM = 64 * 1024 * 1024
_KEY_LENGTH = 32
_SCHEME = "scrypt"


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=_MAXMEM, dklen=_KEY_LENGTH
    )


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, _N, _R, _P)
    return f"{_SCHEME}${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != _SCHEME:
            return False
        candidate = _scrypt(password, base64.b64decode(salt), int(n), int(r), int(p))
        return hmac.compare_digest(candidate, base64.b64decode(digest))
    except ValueError:
        return False


@functools.cache
def _dummy_hash() -> str:
    return hash_password(secrets.token_urlsafe(16))


def verify_login(password: str, stored: str | None) -> bool:
    """Verify a login attempt; an unknown account (``stored`` is None) still pays the full cost.

    A miss therefore takes as long as a wrong password, so timing does not reveal which emails exist.
    """
    if stored is None:
        verify_password(password, _dummy_hash())
        return False
    return verify_password(password, stored)
