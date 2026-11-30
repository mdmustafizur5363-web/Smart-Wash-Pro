"""Short-lived, boot-bound kiosk credentials shared by the launcher and API."""

import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import stat
import time


HEADER = "x-bravion-kiosk-proof"
LIFETIME = 15
TOKEN = re.compile(r"([0-9]{1,12})\.([0-9a-f]{32})\.([0-9a-f]{64})")
CLAIM = re.compile(r"proof-([0-9]{1,12})-[0-9a-f]{32}")


def load_key() -> bytes | None:
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if not directory:
        return None
    try:
        with (Path(directory) / "shutdown-key").open("rb") as stream:
            key = stream.read(66).strip()
    except OSError:
        return None
    return bytes.fromhex(key.decode("ascii")) if re.fullmatch(rb"[0-9a-f]{64}", key) else None


class KioskCredential:
    def __init__(self, key: bytes, boot_id: str | None = None) -> None:
        self.key = key
        self.boot_id = boot_id if boot_id is not None else Path("/proc/sys/kernel/random/boot_id").read_text().strip()

    def _sign(self, target: str, expiry: str, nonce: str) -> str:
        payload = f"bravion-kiosk-v1:{self.boot_id}:{target}:{expiry}:{nonce}".encode()
        return hmac.digest(self.key, payload, hashlib.sha256).hex()

    def issue(self, target: str, *, now: int | None = None) -> str:
        expiry = (int(time.monotonic()) if now is None else now) + LIFETIME
        nonce = secrets.token_hex(16)
        return f"{expiry}.{nonce}.{self._sign(target, str(expiry), nonce)}"

    def accepts(self, value: str, target: str, *, now: int | None = None) -> bool:
        match = TOKEN.fullmatch(value)
        if not match:
            return False
        expiry, nonce, signature = match.groups()
        current = int(time.monotonic()) if now is None else now
        return (current < int(expiry) <= current + LIFETIME
                and hmac.compare_digest(signature, self._sign(target, expiry, nonce)))


def load_credential() -> KioskCredential | None:
    key = load_key()
    return KioskCredential(key) if key is not None else None


def consume_proof(value: str, runtime: Path) -> bool:
    """Claim a validated action proof once, independently of the backend process."""
    match = TOKEN.fullmatch(value)
    current = int(time.monotonic())
    if not match or not current < int(match[1]) <= current + LIFETIME:
        return False
    directory = os.open(runtime, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError("Unsafe shutdown runtime directory")
        for name in os.listdir(directory):
            claim = CLAIM.fullmatch(name)
            if claim and int(claim[1]) <= current:
                try:
                    os.unlink(name, dir_fd=directory)
                except FileNotFoundError:
                    pass
        try:
            descriptor = os.open(f"proof-{match[1]}-{match[2]}",
                                 os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=directory)
        except FileExistsError:
            return False
        os.close(descriptor)
        return True
    finally:
        os.close(directory)
