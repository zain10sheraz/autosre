"""Console sign-in: one configured account, signed expiring session tokens (no database).

A session token is `base64url(email|expiry).hmac_sha256`. It is verified statelessly, so it
survives nothing but the secret: restart the API with a new secret and everyone signs in again.
The static `AUTOSRE_API_TOKEN` keeps working for scripts and `curl`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass, field


@dataclass(frozen=True)
class LoginConfig:
    email: str
    password: str
    secret: bytes = field(default_factory=lambda: secrets.token_bytes(32), repr=False)
    ttl_seconds: int = 12 * 3600

    def check(self, email: str, password: str) -> bool:
        """Constant-time on both fields, so neither leaks through timing."""
        ok_email = hmac.compare_digest(email.strip().lower().encode(), self.email.lower().encode())
        ok_pass = hmac.compare_digest(password.encode(), self.password.encode())
        return ok_email and ok_pass

    def issue(self, email: str, now: float | None = None) -> str:
        expiry = int((now if now is not None else time.time()) + self.ttl_seconds)
        body = base64.urlsafe_b64encode(f"{email}|{expiry}".encode()).decode().rstrip("=")
        return f"{body}.{self._sign(body)}"

    def verify(self, token: str, now: float | None = None) -> str | None:
        """The signed-in email, or None for a bad, tampered or expired token."""
        body, _, sig = token.partition(".")
        if not body or not hmac.compare_digest(sig.encode(), self._sign(body).encode()):
            return None
        try:
            email, expiry = (
                base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode().split("|")
            )
            if float(expiry) < (now if now is not None else time.time()):
                return None
        except ValueError:
            return None
        return email

    def _sign(self, body: str) -> str:
        return hmac.new(self.secret, body.encode(), hashlib.sha256).hexdigest()
