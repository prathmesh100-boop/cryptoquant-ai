"""Security primitives: password hashing, JWT, secret encryption at rest, rate limiting.

Design notes
* Passwords: scrypt (stdlib, memory-hard) with a per-user random salt; constant-time verification.
* Sessions: HS256 JWT carrying the user's ``token_version``. Bumping that counter (password change,
  "sign out everywhere", account suspension) revokes every token already issued.
* Exchange secrets: Fernet (AES-128-CBC + HMAC-SHA256). The plaintext is wrapped with the owner's user id and a
  purpose label, so a ciphertext copied onto another user's row will not decrypt. ``CQ_MASTER_KEY`` may hold
  several comma-separated keys (newest first) to allow rotation.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
from collections import defaultdict, deque
from typing import Optional

import jwt
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

# ------------------------------------------------------------------ passwords
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1
MIN_PASSWORD_LEN = 10
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
_COMMON = {"password", "password1", "1234567890", "qwertyuiop", "iloveyou12", "letmein123", "admin12345"}


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def valid_email(email: str) -> bool:
    return bool(_EMAIL_RE.match(normalize_email(email))) and len(email) <= 255


def check_password_policy(password: str, email: str = "") -> Optional[str]:
    """Return a human-readable problem, or None when the password is acceptable."""
    if len(password or "") < MIN_PASSWORD_LEN:
        return f"Password must be at least {MIN_PASSWORD_LEN} characters."
    if len(password) > 256:
        return "Password is too long."
    if password.lower() in _COMMON or len(set(password)) < 5:
        return "That password is too easy to guess."
    if email and password.lower() == normalize_email(email):
        return "Password must not be the same as your email."
    classes = sum(bool(re.search(p, password)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    if classes < 2:
        return "Use a mix of letters, numbers or symbols."
    return None


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    b64 = lambda b: base64.b64encode(b).decode()
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${b64(salt)}${b64(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(dk_b64)
        dk = hashlib.scrypt(password.encode(), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected))
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


# a real hash to burn time against when the email does not exist (blunts user-enumeration by timing)
_DUMMY_HASH = hash_password("not-a-real-password-" + base64.b64encode(os.urandom(6)).decode())


def burn_password_time(password: str) -> None:
    verify_password(password, _DUMMY_HASH)


# ------------------------------------------------------------------ JWT
def issue_token(secret: str, uid: int, token_version: int, ttl_minutes: int = 720) -> str:
    now = int(time.time())
    return jwt.encode({"sub": str(uid), "tv": int(token_version), "iat": now, "exp": now + ttl_minutes * 60},
                      secret, algorithm="HS256")


def decode_token(secret: str, token: str) -> Optional[dict]:
    """Return the claims, or None if the token is missing, forged or expired."""
    if not token or not secret:
        return None
    try:
        c = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub", "tv"]})
        return {"uid": int(c["sub"]), "tv": int(c["tv"])}
    except (jwt.PyJWTError, ValueError, KeyError):
        return None


# ------------------------------------------------------------------ encryption at rest
class VaultError(Exception):
    pass


def generate_master_key() -> str:
    return Fernet.generate_key().decode()


class Vault:
    """Encrypts short secrets, bound to an owner id and a purpose label."""

    def __init__(self, master_keys: str):
        keys = [k.strip() for k in (master_keys or "").split(",") if k.strip()]
        if not keys:
            raise VaultError("no master key configured")
        self._f = MultiFernet([Fernet(k.encode()) for k in keys])

    def encrypt(self, value: str, owner_id: int, purpose: str) -> str:
        blob = json.dumps({"u": int(owner_id), "p": purpose, "v": value}, separators=(",", ":"))
        return self._f.encrypt(blob.encode()).decode()

    def decrypt(self, token: str, owner_id: int, purpose: str) -> str:
        try:
            data = json.loads(self._f.decrypt(token.encode()).decode())
        except (InvalidToken, ValueError):
            raise VaultError("stored secret cannot be decrypted (wrong master key?)")
        if data.get("u") != int(owner_id) or data.get("p") != purpose:
            raise VaultError("stored secret does not belong to this account")
        return data["v"]

    def rotate(self, token: str) -> str:
        """Re-encrypt under the newest key (call after adding a new key at the front of CQ_MASTER_KEY)."""
        return self._f.rotate(token.encode()).decode()


def mask_key(api_key: str) -> str:
    return ("…" + api_key[-4:]) if len(api_key) >= 8 else "…"


# ------------------------------------------------------------------ rate limiting
class RateLimiter:
    """Sliding-window limiter. In-memory: correct for one API process; use a shared store (Redis) if you scale
    the API horizontally and need a global limit. Per-account lockout in the database is global already."""

    def __init__(self, limit: int, window_seconds: float, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window_seconds, clock
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        """Record an attempt; False when the key has exceeded its budget."""
        now = self.clock()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            if len(self._hits) > 50_000:                      # bound memory under attack
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] > self.window][:10_000]:
                    self._hits.pop(k, None)
            return True

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)
