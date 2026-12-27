"""Local encrypted secret storage for provider keys and connector config.

Uses only the Python standard library: a 32-byte key file under ``.orx/``
(0600 permissions) encrypts values with an HMAC-SHA256 stream cipher plus an
integrity tag. Raw secrets never leave this module in API responses; callers
only ever see :func:`mask_secret` previews.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

PREFIX = "orx1:"


def mask_secret(value: str | None) -> str:
    """Return a masked preview such as ``AIza...9x2Q`` (never the raw value)."""
    if not value:
        return ""
    text = str(value)
    if len(text) >= 9:
        return f"{text[:4]}...{text[-4:]}"
    if len(text) >= 5:
        return f"{text[:2]}...{text[-2:]}"
    return "••••"


class SecretBox:
    """Encrypt/decrypt small secrets with a local keyfile."""

    def __init__(self, key_path: str | Path | None = None, *, data_dir: str | Path | None = None) -> None:
        if key_path is not None:
            self.key_path = Path(key_path)
        else:
            base = Path(data_dir or os.environ.get("FORGECORP_DATA_DIR", ".forgecorp"))
            self.key_path = base / ".orx" / "secret.key"
        self._key = self._load_or_create_key()

    def _load_or_create_key(self) -> bytes:
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.key_path.parent, 0o700)
        except OSError:
            pass
        if self.key_path.is_file():
            raw = self.key_path.read_bytes().strip()
            if raw:
                try:
                    decoded = bytes.fromhex(raw.decode("ascii"))
                except (ValueError, UnicodeDecodeError):
                    decoded = raw
                if len(decoded) >= 32:
                    return hashlib.sha256(decoded).digest()
        key = secrets.token_bytes(32)
        fd = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(key.hex().encode("ascii"))
        return hashlib.sha256(key).digest()

    def _keystream(self, nonce: bytes, length: int) -> bytes:
        chunks: list[bytes] = []
        counter = 0
        while sum(len(chunk) for chunk in chunks) < length:
            chunks.append(hmac.new(self._key, b"stream" + nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest())
            counter += 1
        return b"".join(chunks)[:length]

    def encrypt(self, plaintext: str | None) -> str:
        if plaintext is None or plaintext == "":
            return ""
        data = str(plaintext).encode("utf-8")
        nonce = secrets.token_bytes(16)
        stream = self._keystream(nonce, len(data))
        cipher = bytes(a ^ b for a, b in zip(data, stream))
        tag = hmac.new(self._key, b"tag" + nonce + cipher, hashlib.sha256).digest()[:16]
        return PREFIX + base64.urlsafe_b64encode(nonce + cipher + tag).decode("ascii")

    def decrypt(self, sealed: str | None) -> str:
        if not sealed:
            return ""
        text = str(sealed)
        if not text.startswith(PREFIX):
            # Legacy/unknown format: never echo raw ciphertext back as a secret.
            raise ValueError("unsupported secret envelope")
        try:
            blob = base64.urlsafe_b64decode(text[len(PREFIX):].encode("ascii"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("corrupt secret envelope") from exc
        if len(blob) < 32:
            raise ValueError("corrupt secret envelope")
        nonce, cipher, tag = blob[:16], blob[16:-16], blob[-16:]
        expected = hmac.new(self._key, b"tag" + nonce + cipher, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(tag, expected):
            raise ValueError("secret integrity check failed")
        stream = self._keystream(nonce, len(cipher))
        return bytes(a ^ b for a, b in zip(cipher, stream)).decode("utf-8")

    def status(self) -> dict[str, object]:
        """Public status flag: encrypted at rest with a local keyfile."""
        return {
            "mode": "encrypted-local-keyfile",
            "algorithm": "hmac-sha256-stream+integrity-tag",
            "keyfile": ".orx/secret.key",
            "keyfile_present": self.key_path.is_file(),
            "plaintext_fallback": False,
        }
