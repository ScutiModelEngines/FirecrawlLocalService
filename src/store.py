"""Settings and secrets in SQLite in the data folder. Calls block: run them off the event loop.

The admin password is kept as a scrypt hash and the API token as a SHA-256 hash, because both are only compared.
The Firecrawl Cloud key has to be read back, so it is encrypted with a key file beside the database."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

CLOUD_MODES = ("off", "search", "auto")
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


@dataclass(frozen=True)
class ScraperSettings:
    """What the scraper process is started with."""

    cloud: str = "off"
    cloud_key: str = ""
    allow_private: bool = False


def _hash_password(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT).hex()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class SettingsStore:
    def __init__(self, data_dir: Path) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        self._path = data_dir / "firecrawl.db"
        self._cipher = Fernet(self._load_key(data_dir / "secret.key"))
        with closing(self._connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)")

    @staticmethod
    def _load_key(path: Path) -> bytes:
        try:
            handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return path.read_bytes()
        key = Fernet.generate_key()
        with os.fdopen(handle, "wb") as file:
            file.write(key)
        return key

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path, timeout=10)

    def _get(self, name: str) -> str:
        with closing(self._connect()) as db:
            row = db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
        return row[0] if row else ""

    def _put(self, values: dict[str, str]) -> None:
        with closing(self._connect()) as db, db:
            db.executemany(
                "INSERT INTO settings (name, value) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                list(values.items()),
            )

    # --- scraper settings ------------------------------------------------------------------------------------

    def scraper_settings(self) -> ScraperSettings:
        sealed = self._get("cloud_key")
        try:
            cloud_key = self._cipher.decrypt(sealed.encode()).decode() if sealed else ""
        except InvalidToken:
            cloud_key = ""  # the key file was replaced: the administrator enters the cloud key again
        cloud = self._get("cloud")
        return ScraperSettings(
            cloud=cloud if cloud in CLOUD_MODES else "off",
            cloud_key=cloud_key,
            allow_private=self._get("allow_private") == "1",
        )

    def save_scraper_settings(self, cloud: str, allow_private: bool, cloud_key: str | None) -> None:
        """`cloud_key` None keeps the saved key; an empty string removes it."""
        if cloud not in CLOUD_MODES:
            raise ValueError(f"cloud must be one of {', '.join(CLOUD_MODES)}")
        values = {"cloud": cloud, "allow_private": "1" if allow_private else "0"}
        if cloud_key is not None:
            values["cloud_key"] = self._cipher.encrypt(cloud_key.encode()).decode() if cloud_key else ""
        self._put(values)

    # --- API token -------------------------------------------------------------------------------------------

    def new_token(self) -> str:
        """Replace the API token and return the new one; only its hash is kept."""
        token = secrets.token_hex(32)
        self._put({"token_hash": _sha256(token)})
        return token

    def has_token(self) -> bool:
        return bool(self._get("token_hash"))

    def check_token(self, token: str) -> bool:
        saved = self._get("token_hash")
        return bool(saved and token) and hmac.compare_digest(saved, _sha256(token))

    # --- admin password and first-run setup ------------------------------------------------------------------

    def has_password(self) -> bool:
        return bool(self._get("password"))

    def setup_code(self) -> str:
        """The one-time code for choosing the first password, made when needed."""
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO settings (name, value) VALUES ('setup_code', ?)", (secrets.token_hex(8),))
        return self._get("setup_code")

    def check_setup_code(self, code: str) -> bool:
        saved = self._get("setup_code")
        return bool(saved) and hmac.compare_digest(saved.encode(), code.encode())

    def set_password(self, password: str) -> None:
        salt = secrets.token_bytes(16)
        self._put({"password": f"{salt.hex()}:{_hash_password(password, salt)}"})
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM settings WHERE name = 'setup_code'")

    def check_password(self, password: str) -> bool:
        salt, _, digest = self._get("password").partition(":")
        if not digest:
            return False
        return hmac.compare_digest(digest, _hash_password(password, bytes.fromhex(salt)))

    def reset_password(self) -> str:
        """Forget the password and return a new setup code."""
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM settings WHERE name IN ('password', 'setup_code')")
        return self.setup_code()
