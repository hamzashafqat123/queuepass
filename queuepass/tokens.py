"""Signed tokens: base64url(json) + "." + base64url(HMAC-SHA256). Anyone can read one."""

import base64
import binascii
import hashlib
import hmac
import json
from collections.abc import Sequence
from typing import Any, Literal

Kind = Literal["browser", "ticket", "pass"]


class InvalidToken(Exception):
    pass


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode(text: str) -> bytes:
    return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)


class Signer:
    """The first secret signs. All of them verify, so a secret can be replaced during a sale."""

    def __init__(self, secrets: Sequence[str]) -> None:
        if not secrets or any(len(secret) < 32 for secret in secrets):
            raise ValueError("Signing secrets must have at least 32 characters.")
        self._keys = [secret.encode() for secret in secrets]

    def sign(self, kind: Kind, claims: dict[str, str | int]) -> str:
        body = _encode(json.dumps({**claims, "kind": kind}, separators=(",", ":")).encode())
        return f"{body}.{_encode(self._mac(self._keys[0], body))}"

    def read(self, kind: Kind, token: str) -> dict[str, Any]:
        try:
            body, signature = token.split(".")
            mac = _decode(signature)
        except (ValueError, binascii.Error) as error:
            raise InvalidToken("malformed") from error
        # Check the signature before looking at anything the sender could have written.
        if not any([hmac.compare_digest(mac, self._mac(key, body)) for key in self._keys]):
            raise InvalidToken("bad signature")
        claims: dict[str, Any] = json.loads(_decode(body))
        # Every kind uses the same secret, so a ticket must not be accepted as a pass.
        if claims.get("kind") != kind:
            raise InvalidToken("wrong kind")
        return claims

    @staticmethod
    def _mac(key: bytes, body: str) -> bytes:
        return hmac.new(key, body.encode(), hashlib.sha256).digest()
