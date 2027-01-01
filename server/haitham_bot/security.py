"""Secrets at rest, device pairing, tokens and the pinned TLS certificate."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from .db import DB


def _write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class Vault:
    """Broker credentials, encrypted with a key kept in a separate 0600 file (or HB_SECRET_KEY)."""

    def __init__(self, db: DB, data_dir: Path):
        key = os.environ.get("HB_SECRET_KEY", "").encode()
        if not key:
            p = data_dir / "secret.key"
            if not p.exists():
                _write_private(p, Fernet.generate_key())
            key = p.read_bytes().strip()
        self._f, self._db = Fernet(key), db

    def put(self, name: str, value: dict) -> None:
        self._db.run("INSERT INTO secrets VALUES(?,?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated=excluded.updated",
                     name, self._f.encrypt(json.dumps(value).encode()), time.time())

    def get(self, name: str) -> dict | None:
        r = self._db.one("SELECT v FROM secrets WHERE k=?", name)
        return json.loads(self._f.decrypt(r["v"])) if r else None

    def drop(self, name: str) -> None:
        self._db.run("DELETE FROM secrets WHERE k=?", name)


class Auth:
    CODE_TTL = 30 * 60

    def __init__(self, db: DB):
        self.db = db
        self._fails: dict[str, list[float]] = {}

    def blocked(self, ip: str) -> bool:
        now = time.time()
        f = self._fails[ip] = [t for t in self._fails.get(ip, []) if now - t < 900]
        if not f:
            self._fails.pop(ip, None)
        return len(f) >= 10

    def fail(self, ip: str) -> None:
        if len(self._fails) > 5000:
            self._fails.clear()
        self._fails.setdefault(ip, []).append(time.time())

    def new_code(self) -> str:
        code = secrets.token_urlsafe(18)
        self.db.set("pair_code", {"hash": sha(code), "exp": time.time() + self.CODE_TTL})
        return code

    def pair(self, code: str, device: str) -> str | None:
        """One-time code -> long random device token. Only the hash of the token is stored."""
        rec = self.db.get("pair_code")
        if not rec or rec["exp"] < time.time() or not hmac.compare_digest(rec["hash"], sha(code)):
            return None
        self.db.set("pair_code", None)
        token = secrets.token_urlsafe(32)
        self.db.insert("devices", name=device[:60] or "phone", token_hash=sha(token), created=time.time(), last_seen=time.time())
        return token

    def check(self, header: str | None) -> dict | None:
        if not header or not header.startswith("Bearer "):
            return None
        d = self.db.one("SELECT * FROM devices WHERE token_hash=? AND revoked=0", sha(header[7:]))
        if d and time.time() - (d["last_seen"] or 0) > 60:
            self.db.update("devices", d["id"], last_seen=time.time())
        return d


def ensure_cert(data_dir: Path) -> tuple[Path, Path, str]:
    """Self-signed certificate. The app trusts exactly this one (pinned fingerprint), so no domain is needed."""
    key_p, crt_p = data_dir / "tls.key", data_dir / "tls.crt"
    if not (key_p.exists() and crt_p.exists()):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "haitham-bot")])
        now = dt.datetime.now(dt.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
                .not_valid_after(now + dt.timedelta(days=3650))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName("haitham-bot")]), False)
                .sign(key, hashes.SHA256()))
        _write_private(key_p, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        crt_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    cert = x509.load_pem_x509_certificate(crt_p.read_bytes())
    return key_p, crt_p, cert.fingerprint(hashes.SHA256()).hex()


def pairing_string(host: str, port: int, fingerprint: str, code: str) -> str:
    raw = json.dumps({"h": host, "p": port, "f": fingerprint, "c": code}, separators=(",", ":")).encode()
    return "HB1." + base64.urlsafe_b64encode(raw).decode().rstrip("=")
