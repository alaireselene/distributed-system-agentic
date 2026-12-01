"""Local SQLite state for the issuer and its operator CLI."""

import json
import os
import re
import secrets
import sqlite3
import time
from collections.abc import Mapping, Set as AbstractSet
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from agent_auth.contracts import DEFAULT_AGENT_GRANTS, JWKS_TTL, SCOPES, TOKEN_LIFETIME
from agent_auth.identity import Client, ClientExistsError, digest_secret, public_jwk


SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    client_id TEXT PRIMARY KEY,
    secret_digest BLOB NOT NULL,
    grants TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS signing_keys (
    kid TEXT PRIMARY KEY,
    public_jwk TEXT NOT NULL,
    private_pem BLOB,
    published_at INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'pending', 'retired')),
    retire_at INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS single_active_key ON signing_keys(status) WHERE status = 'active';
CREATE UNIQUE INDEX IF NOT EXISTS single_pending_key ON signing_keys(status) WHERE status = 'pending';
"""
AGENT_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}\Z")


@lru_cache(maxsize=2)
def load_signing_key(pem: bytes) -> rsa.RSAPrivateKey:
    key = serialization.load_pem_private_key(pem, password=None)
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("Expected an RSA signing key")
    return key


class IdentityStore:
    def __init__(self, path: Path):
        self.path = path.resolve()

    @contextmanager
    def connection(self, *, write: bool = False):
        mode = "rw" if write else "ro"
        with closing(sqlite3.connect(f"{self.path.as_uri()}?mode={mode}", uri=True, timeout=5)) as db, db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def initialize(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.executescript(SCHEMA)
                self._insert_key(db, "active")
        except Exception:
            self.path.unlink()
            raise

    def client(self, client_id: str) -> Client | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT secret_digest, grants FROM clients WHERE client_id = ? AND enabled = 1",
                (client_id,),
            ).fetchone()
        if row is None:
            return None
        secret_digest, grants = row
        return Client(secret_digest, {resource: frozenset(scopes) for resource, scopes in json.loads(grants).items()})

    def add_client(self, client_id: str, secret: str, grants: Mapping[str, AbstractSet[str]]) -> None:
        self._validate_grants(client_id, grants)
        with self.connection(write=True) as db:
            db.execute(
                "INSERT INTO clients (client_id, secret_digest, grants) VALUES (?, ?, ?)",
                (client_id, digest_secret(secret), json.dumps({r: sorted(s) for r, s in grants.items()})),
            )

    def provision_client(self, client_id: str) -> tuple[str, dict[str, frozenset[str]]]:
        secret = secrets.token_urlsafe(32)
        try:
            self.add_client(client_id, secret, DEFAULT_AGENT_GRANTS)
        except sqlite3.IntegrityError as error:
            raise ClientExistsError("Client already exists") from error
        return secret, DEFAULT_AGENT_GRANTS

    def set_grants(self, client_id: str, grants: Mapping[str, AbstractSet[str]]) -> None:
        self._validate_grants(client_id, grants)
        with self.connection(write=True) as db:
            changed = db.execute(
                "UPDATE clients SET grants = ? WHERE client_id = ?",
                (json.dumps({r: sorted(s) for r, s in grants.items()}), client_id),
            ).rowcount
            if changed != 1:
                raise ValueError("Unknown client")

    def rotate_secret(self, client_id: str, secret: str) -> None:
        with self.connection(write=True) as db:
            changed = db.execute(
                "UPDATE clients SET secret_digest = ? WHERE client_id = ? AND enabled = 1",
                (digest_secret(secret), client_id),
            ).rowcount
            if changed != 1:
                raise ValueError("Unknown or disabled client")

    def disable(self, client_id: str) -> None:
        with self.connection(write=True) as db:
            if db.execute("UPDATE clients SET enabled = 0 WHERE client_id = ?", (client_id,)).rowcount != 1:
                raise ValueError("Unknown client")

    def signing_key(self) -> tuple[str, rsa.RSAPrivateKey]:
        with self.connection() as db:
            row = db.execute("SELECT kid, private_pem FROM signing_keys WHERE status = 'active'").fetchone()
        if row is None:
            raise ValueError("No active signing key")
        kid, pem = row
        return kid, load_signing_key(pem)

    def public_keys(self) -> list[dict]:
        with self.connection() as db:
            rows = db.execute(
                "SELECT public_jwk FROM signing_keys WHERE status != 'retired' OR retire_at > ? ORDER BY kid",
                (int(time.time()),),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def publish_key(self) -> str:
        with self.connection(write=True) as db:
            if db.execute("SELECT 1 FROM signing_keys WHERE status = 'pending'").fetchone():
                raise ValueError("Activate the published key before publishing another")
            return self._insert_key(db, "pending")

    def activate_key(self, kid: str) -> None:
        with self.connection(write=True) as db:
            now = int(time.time())
            row = db.execute(
                "SELECT published_at FROM signing_keys WHERE kid = ? AND status = 'pending'", (kid,),
            ).fetchone()
            if row is None or now - row[0] < JWKS_TTL + 5:
                raise ValueError("Activate a pending key at least 65 seconds after publication")
            db.execute(
                "UPDATE signing_keys SET status = 'retired', retire_at = ?, private_pem = NULL WHERE status = 'active'",
                (now + TOKEN_LIFETIME + 5,),
            )
            db.execute("UPDATE signing_keys SET status = 'active' WHERE kid = ?", (kid,))
            db.execute("DELETE FROM signing_keys WHERE status = 'retired' AND retire_at <= ?", (now,))

    @staticmethod
    def _insert_key(db: sqlite3.Connection, status: str) -> str:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        kid = uuid4().hex
        pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        )
        db.execute(
            "INSERT INTO signing_keys (kid, public_jwk, private_pem, published_at, status) VALUES (?, ?, ?, ?, ?)",
            (kid, json.dumps(public_jwk(key, kid)), pem, int(time.time()), status),
        )
        return kid

    @staticmethod
    def _validate_grants(client_id: str, grants: Mapping[str, AbstractSet[str]]) -> None:
        if AGENT_ID.fullmatch(client_id) is None:
            raise ValueError("Invalid agent ID")
        if not grants or any(not scopes or not scopes <= SCOPES.get(resource, frozenset())
                             for resource, scopes in grants.items()):
            raise ValueError("Use only allowed scopes for the selected resource")
