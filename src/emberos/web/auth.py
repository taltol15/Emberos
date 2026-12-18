"""Credentials, pairing code and brute-force protection.

- Passwords: scrypt from the standard library (n=2^14, r=8, p=1, 16 MiB),
  per-password random salt, constant-time comparison.
- There is no default password. Until an admin password exists, a one-time
  pairing code is shown on the TV; whoever can see the screen can claim the
  device (threat model T-7).
- Failed logins and pairing attempts are rate limited per client address and
  globally (T-8).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
MIN_PASSWORD = 8
MAX_PASSWORD = 256


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        digest = hashlib.scrypt(
            password.encode(), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected), maxmem=2**26
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


def password_problem(password: object) -> str | None:
    """Return an error code for an unacceptable new password, else None."""
    if not isinstance(password, str):
        return "password_invalid"
    if len(password) < MIN_PASSWORD:
        return "password_too_short"
    if len(password) > MAX_PASSWORD:
        return "password_too_long"
    if len(set(password)) < 4:
        return "password_too_simple"
    return None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class PairingCode:
    """Six-digit one-time code shown on the TV until the admin password is set."""

    MAX_ATTEMPTS = 5

    def __init__(self, on_change: Callable[[str], None] | None = None) -> None:
        self._on_change = on_change
        self.code = ""
        self.attempts = 0
        self.regenerate()

    def regenerate(self) -> None:
        self.code = f"{secrets.randbelow(10**6):06d}"
        self.attempts = 0
        if self._on_change is not None:
            self._on_change(self.code)

    @property
    def display(self) -> str:
        return f"{self.code[:3]} {self.code[3:]}"

    def check(self, candidate: object) -> bool:
        """Constant-time check; after MAX_ATTEMPTS failures a new code is issued."""
        if not isinstance(candidate, str):
            candidate = ""
        cleaned = "".join(ch for ch in candidate if ch.isdigit())
        ok = hmac.compare_digest(cleaned.encode(), self.code.encode())
        if ok:
            return True
        self.attempts += 1
        if self.attempts >= self.MAX_ATTEMPTS:
            self.regenerate()
        return False


@dataclass
class _Bucket:
    failures: list[float] = field(default_factory=list)
    locked_until: float = 0.0
    lockouts: int = 0


class RateLimiter:
    """Per-key failure counting with exponential lockout, plus a global cap.

    After ``per_key`` failures within ``window`` seconds a key is locked for
    30 s, doubling with every further lockout up to 15 min. More than
    ``global_max`` failures from all keys within ``window`` lock everyone out
    for 60 s (slows distributed guessing)."""

    def __init__(self, per_key: int = 5, window: float = 900.0, global_max: int = 50) -> None:
        self.per_key = per_key
        self.window = window
        self.global_max = global_max
        self._buckets: dict[str, _Bucket] = {}
        self._global: list[float] = []
        self._global_locked_until = 0.0

    def retry_after(self, key: str, now: float) -> float:
        b = self._buckets.get(key)
        wait = max(self._global_locked_until - now, (b.locked_until - now) if b else 0.0)
        return max(0.0, wait)

    def failure(self, key: str, now: float) -> None:
        b = self._buckets.setdefault(key, _Bucket())
        b.failures = [t for t in b.failures if now - t < self.window] + [now]
        if len(b.failures) >= self.per_key:
            b.lockouts += 1
            b.locked_until = now + min(900.0, 30.0 * 2 ** (b.lockouts - 1))
            b.failures.clear()
        self._global = [t for t in self._global if now - t < self.window] + [now]
        if len(self._global) > self.global_max:
            self._global_locked_until = now + 60.0
            self._global.clear()
        if len(self._buckets) > 4096:  # bound memory
            for k in list(self._buckets)[:1024]:
                del self._buckets[k]

    def success(self, key: str) -> None:
        self._buckets.pop(key, None)
