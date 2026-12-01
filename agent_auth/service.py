"""Persistent issuer and its operator-only management commands."""

import argparse
import os
import secrets
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from agent_auth.contracts import BROKER, IDENTITY, REGISTRY, SCOPES, TOKEN_LIFETIME
from agent_auth.identity import create_issuer
from agent_auth.store import IdentityStore


def create_app():
    issuer = os.environ["AGENT_AUTH_ISSUER"]
    url = urlsplit(issuer)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.path or url.query or url.fragment):
        raise ValueError("AGENT_AUTH_ISSUER must be an HTTPS origin without a trailing slash")
    store = IdentityStore(Path(os.environ["AGENT_AUTH_DB"]))
    store.signing_key()
    return create_issuer(issuer, store, set(SCOPES), TOKEN_LIFETIME, public=True)


def parse_grants(args) -> dict[str, set[str]]:
    return {
        resource: set(values)
        for resource, values in (
            (IDENTITY, args.identity_scope),
            (REGISTRY, args.registry_scope),
            (BROKER, args.broker_scope),
        )
        if values
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=os.environ.get("AGENT_AUTH_DB"))
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("init")
    for action in ("add-client", "set-grants", "rotate-secret", "disable-client"):
        cmd = commands.add_parser(action)
        cmd.add_argument("agent_id")
        if action in ("add-client", "set-grants"):
            cmd.add_argument("--identity-scope", action="append", default=[])
            cmd.add_argument("--registry-scope", action="append", default=[])
            cmd.add_argument("--broker-scope", action="append", default=[])
        if action in ("add-client", "rotate-secret"):
            cmd.add_argument("--secret-file", required=True, type=Path)
    commands.add_parser("publish-key")
    commands.add_parser("activate-key").add_argument("kid")
    args = parser.parse_args()
    if args.db is None:
        parser.error("Use --db or set AGENT_AUTH_DB")

    store = IdentityStore(args.db)
    try:
        match args.action:
            case "init":
                store.initialize()
            case "add-client" | "rotate-secret":
                secret = secrets.token_urlsafe(32)
                fd = os.open(args.secret_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    with os.fdopen(fd, "w") as output:
                        output.write(secret + "\n")
                        output.flush()
                        os.fsync(output.fileno())
                    if args.action == "add-client":
                        store.add_client(args.agent_id, secret, parse_grants(args))
                    else:
                        store.rotate_secret(args.agent_id, secret)
                except Exception:
                    args.secret_file.unlink()
                    raise
            case "set-grants":
                store.set_grants(args.agent_id, parse_grants(args))
            case "disable-client":
                store.disable(args.agent_id)
            case "publish-key":
                print(store.publish_key())
            case "activate-key":
                store.activate_key(args.kid)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
