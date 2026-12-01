import base64
import binascii
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import parse_qs, unquote_plus
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from jwt.algorithms import RSAAlgorithm
from starlette.concurrency import run_in_threadpool

from agent_auth.authorization import authorize
from agent_auth.contracts import IDENTITY, PROVISION_SCOPE
from agent_auth.resource import AccessTokenValidator


class ClientExistsError(ValueError):
    pass


class _PayloadTooLarge(ValueError):
    pass


class _LocalKeys:
    def __init__(self, state: "IdentityState"):
        self._state = state

    def get(self, kid: str) -> jwt.PyJWK | None:
        for entry in self._state.public_keys():
            if entry.get("kid") == kid:
                return jwt.PyJWK.from_dict(entry, algorithm="RS256")
        return None


async def _read_limited_body(request: Request, limit: int = 4096) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise _PayloadTooLarge
        body.extend(chunk)
    return bytes(body)


@dataclass(frozen=True)
class Client:
    secret_digest: bytes
    scopes_by_resource: dict[str, frozenset[str]]


def public_jwk(private_key: rsa.RSAPrivateKey, kid: str) -> dict:
    return {**json.loads(RSAAlgorithm.to_jwk(private_key.public_key())), "kid": kid, "use": "sig", "alg": "RS256"}


class IdentityState(Protocol):
    def client(self, client_id: str) -> Client | None: ...
    def signing_key(self) -> tuple[str, rsa.RSAPrivateKey]: ...
    def public_keys(self) -> list[dict]: ...


@dataclass(frozen=True)
class LocalState:
    private_key: rsa.RSAPrivateKey
    kid: str
    clients: dict[str, Client]

    def client(self, client_id: str) -> Client | None:
        return self.clients.get(client_id)

    def signing_key(self) -> tuple[str, rsa.RSAPrivateKey]:
        return self.kid, self.private_key

    def public_keys(self) -> list[dict]:
        return [public_jwk(self.private_key, self.kid)]


def digest_secret(secret: str) -> bytes:
    return hashlib.sha256(secret.encode()).digest()


def basic_credentials(header: str) -> tuple[str, str]:
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic" or not encoded:
        raise ValueError("Expected HTTP Basic credentials")
    decoded = base64.b64decode(encoded, validate=True).decode()
    client_id, separator, secret = decoded.partition(":")
    if not separator or not client_id or not secret:
        raise ValueError("Expected client ID and secret")
    return unquote_plus(client_id), unquote_plus(secret)


def token_response(body: dict, status: int = 200) -> JSONResponse:
    headers = {"Cache-Control": "no-store", "Pragma": "no-cache"}
    if status == 401:
        headers["WWW-Authenticate"] = 'Basic realm="identity"'
    return JSONResponse(body, status_code=status, headers=headers)


def create_identity(
    issuer: str,
    private_key: rsa.RSAPrivateKey,
    key_id: str,
    clients: dict[str, Client],
    token_lifetime: int = 300,
) -> FastAPI:
    resources = {resource for client in clients.values() for resource in client.scopes_by_resource}
    return create_issuer(issuer, LocalState(private_key, key_id, clients), resources, token_lifetime)


def create_issuer(
    issuer: str, state: IdentityState, resources: set[str], token_lifetime: int = 300, *, public: bool = False,
) -> FastAPI:
    app = FastAPI(title="Agent Identity", openapi_url=None if public else "/openapi.json")

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/.well-known/oauth-authorization-server")
    def metadata():
        return {
            "issuer": issuer,
            "token_endpoint": f"{issuer}/oauth/token",
            "jwks_uri": f"{issuer}/.well-known/jwks.json",
            "grant_types_supported": ["client_credentials"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic"],
            "response_types_supported": [],
        }

    @app.get("/.well-known/jwks.json")
    def jwks():
        return JSONResponse({"keys": state.public_keys()}, headers={"Cache-Control": "no-store"})

    @app.post("/oauth/token")
    async def issue_token(request: Request):
        try:
            client_id, secret = basic_credentials(request.headers.get("Authorization", ""))
        except (ValueError, binascii.Error):
            return token_response({"error": "invalid_client"}, 401)
        client = await run_in_threadpool(state.client, client_id)
        expected_digest = client.secret_digest if client else digest_secret("")
        if not hmac.compare_digest(digest_secret(secret), expected_digest) or client is None:
            return token_response({"error": "invalid_client"}, 401)

        content_type = request.headers.get("Content-Type", "").partition(";")[0].strip().lower()
        if content_type != "application/x-www-form-urlencoded":
            return token_response({"error": "invalid_request"}, 400)
        try:
            body = await _read_limited_body(request)
            fields = parse_qs(body.decode(), keep_blank_values=True, max_num_fields=8)
        except (UnicodeDecodeError, ValueError):
            return token_response({"error": "invalid_request"}, 400)
        if set(fields) - {"grant_type", "resource", "scope"} or any(
            len(values) != 1 or not values[0] for values in fields.values()
        ):
            return token_response({"error": "invalid_request"}, 400)
        if "grant_type" not in fields:
            return token_response({"error": "invalid_request"}, 400)
        if fields["grant_type"] != ["client_credentials"]:
            return token_response({"error": "unsupported_grant_type"}, 400)

        resource = fields.get("resource", [""])[0]
        if resource not in resources:
            return token_response({"error": "invalid_target"}, 400)
        allowed_scopes = client.scopes_by_resource.get(resource, frozenset())
        scope = fields.get("scope", [""])[0]
        requested_scopes = set(scope.split(" "))
        if "" in requested_scopes or not requested_scopes <= allowed_scopes:
            return token_response({"error": "invalid_scope"}, 400)

        granted_scope = " ".join(sorted(requested_scopes))
        token = await run_in_threadpool(issue_signed_token, client_id, resource, granted_scope)
        request.state.demo_detail = f"{client_id} · cấp JWT ({granted_scope}, {token_lifetime} giây)"
        return token_response({
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": token_lifetime,
            "scope": granted_scope,
        })

    provision = getattr(state, "provision_client", None)
    if callable(provision) and IDENTITY in resources:
        provision_validator = AccessTokenValidator(issuer, IDENTITY, _LocalKeys(state))

        @app.post("/clients")
        async def provision_client_endpoint(request: Request):
            authorize(provision_validator, request.headers.get("Authorization"), PROVISION_SCOPE)
            content_type = request.headers.get("Content-Type", "").partition(";")[0].strip().lower()
            if content_type != "application/json":
                return token_response({"error": "invalid_request"}, 400)
            try:
                body = await _read_limited_body(request)
                payload = json.loads(body.decode())
            except (_PayloadTooLarge, UnicodeDecodeError, json.JSONDecodeError):
                return token_response({"error": "invalid_request"}, 400)
            if not isinstance(payload, dict) or set(payload) != {"agent_id"}:
                return token_response({"error": "invalid_request"}, 400)
            agent_id = payload["agent_id"]
            if not isinstance(agent_id, str) or not agent_id:
                return token_response({"error": "invalid_request"}, 400)
            try:
                secret, grants = await run_in_threadpool(provision, agent_id)
            except ClientExistsError:
                return token_response({"error": "client_exists"}, 409)
            except ValueError:
                return token_response({"error": "invalid_request"}, 400)
            return token_response(
                {
                    "agent_id": agent_id,
                    "client_id": agent_id,
                    "client_secret": secret,
                    "scopes": {resource: sorted(scopes) for resource, scopes in grants.items()},
                },
                status=201,
            )

    def issue_signed_token(client_id: str, resource: str, granted_scope: str) -> str:
        now = int(time.time())
        kid, private_key = state.signing_key()
        return jwt.encode(
            {
                "iss": issuer,
                "sub": client_id,
                "aud": resource,
                "client_id": client_id,
                "scope": granted_scope,
                "iat": now,
                "exp": now + token_lifetime,
                "jti": uuid4().hex,
            },
            private_key,
            algorithm="RS256",
            headers={"typ": "at+jwt", "kid": kid},
        )

    return app
