"""Parent credentials are stored as digests, never as plaintext.

SHA-256 is appropriate for high-entropy bearer tokens (unlike human passwords,
they gain nothing from a slow KDF). Comparison is constant-time.
"""
import hashlib
import secrets


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_matches(token: str, token_hash: str) -> bool:
    return secrets.compare_digest(hash_token(token), token_hash)
