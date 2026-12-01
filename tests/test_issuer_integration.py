import secrets
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI, Header
from fastapi.testclient import TestClient

from agent_auth.authorization import authorize
from agent_auth.client import TokenClient
from agent_auth.contracts import BROKER, IDENTITY, PROVISION_SCOPE, REGISTRY, SCOPES
from agent_auth.identity import create_issuer
from agent_auth.resource import AccessTokenValidator, JwksCache
from agent_auth.service import main as service_main
from agent_auth.store import IdentityStore


class IssuerIntegrationTests(unittest.TestCase):
    issuer = "https://identity.example.test"
    agent = "team_01_test"
    other_agent = "team_02_test"

    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(root) / "identity.sqlite3"
        self.store = IdentityStore(self.path)
        self.store.initialize()
        self.secret = secrets.token_urlsafe(32)
        self.store.add_client(self.agent, self.secret, {
            REGISTRY: {"registry:register", "registry:heartbeat"},
            BROKER: {"broker:send", "broker:receive", "broker:ack"},
        })
        self.identity = self.enterContext(TestClient(
            create_issuer(self.issuer, IdentityStore(self.path), set(SCOPES), public=True),
            base_url=self.issuer,
        ))

    def issue(self, resource, *scopes, secret=None):
        return self.identity.post("/oauth/token", auth=(self.agent, secret or self.secret), data={
            "grant_type": "client_credentials", "resource": resource, "scope": " ".join(scopes),
        })

    def validator(self, audience):
        jwks_url = f"{self.issuer}/.well-known/jwks.json"
        return AccessTokenValidator(self.issuer, audience, JwksCache(jwks_url))

    def test_registry_and_broker_bind_requests_to_the_verified_agent(self):
        registry = self.validator(REGISTRY)
        broker = self.validator(BROKER)
        cards = set()
        operations = []
        fixture = FastAPI()

        @fixture.post("/v1/agents", status_code=201)
        def register(card: dict, authorization: str | None = Header(None)):
            owner = authorize(registry, authorization, "registry:register", agent_id=card["agent_id"])
            cards.add(owner)
            return {"agent_id": owner}

        @fixture.post("/send", status_code=202)
        def send(envelope: dict, authorization: str | None = Header(None)):
            sender = authorize(broker, authorization, "broker:send", agent_id=envelope["from"])
            operations.append(("send", sender))

        @fixture.get("/receive")
        def receive(agent_id: str, authorization: str | None = Header(None)):
            caller = authorize(broker, authorization, "broker:receive", agent_id=agent_id)
            operations.append(("receive", caller))
            return []

        @fixture.post("/ack")
        @fixture.post("/messages/{message_id}/ack")
        def ack(acknowledgment: dict, authorization: str | None = Header(None)):
            caller = authorize(broker, authorization, "broker:ack", agent_id=acknowledgment["agent_id"])
            operations.append(("ack", caller))

        http = self.enterContext(TestClient(fixture))
        self.enterContext(patch("agent_auth.resource.httpx.get", side_effect=lambda url, **_: self.identity.get(url)))
        client = TokenClient(self.identity, self.issuer, self.agent, self.secret)
        registry_headers = client.authorization(REGISTRY, "registry:register")
        broker_headers = client.authorization(BROKER, "broker:send", "broker:receive", "broker:ack")
        self.assertEqual(broker_headers, client.authorization(BROKER, "broker:ack", "broker:send", "broker:receive"))
        self.assertEqual(http.post("/v1/agents", headers=broker_headers, json={"agent_id": self.agent}).status_code, 401)
        self.assertEqual(http.post("/v1/agents", headers=registry_headers, json={"agent_id": self.other_agent}).status_code, 403)
        self.assertFalse(cards)
        self.assertEqual(http.post("/v1/agents", headers=registry_headers, json={"agent_id": self.agent}).status_code, 201)
        self.assertEqual(http.post("/send", headers=broker_headers, json={"from": self.other_agent}).status_code, 403)
        self.assertEqual(http.get("/receive", headers=broker_headers, params={"agent_id": self.other_agent}).status_code, 403)
        for path in ("/ack", "/messages/example/ack"):
            self.assertEqual(http.post(path, headers=broker_headers, json={"agent_id": self.other_agent}).status_code, 403)
        self.assertFalse(operations)
        limited_headers = client.authorization(BROKER, "broker:receive")
        self.assertEqual(http.post("/send", headers=limited_headers, json={"from": self.agent}).status_code, 403)
        self.assertEqual(http.post("/send", headers=broker_headers, json={"from": self.agent}).status_code, 202)
        self.assertEqual(http.get("/receive", headers=broker_headers, params={"agent_id": self.agent}).status_code, 200)
        self.assertEqual(http.post("/messages/example/ack", headers=broker_headers, json={"agent_id": self.agent}).status_code, 200)

    def test_rotate_credentials_and_disable_issuance(self):
        original = self.issue(BROKER, "broker:send")
        self.assertEqual(original.status_code, 200)
        secret = secrets.token_urlsafe(32)
        self.store.rotate_secret(self.agent, secret)
        self.assertEqual(self.issue(BROKER, "broker:send").status_code, 401)
        self.assertEqual(self.issue(BROKER, "broker:send", secret=secret).status_code, 200)
        self.store.set_grants(self.agent, {BROKER: {"broker:receive"}})
        self.assertEqual(self.issue(BROKER, "broker:send", secret=secret).json()["error"], "invalid_scope")
        self.store.disable(self.agent)
        self.assertEqual(self.issue(BROKER, "broker:receive", secret=secret).status_code, 401)
        self.enterContext(patch("agent_auth.resource.httpx.get", side_effect=lambda url, **_: self.identity.get(url)))
        self.assertEqual(self.validator(BROKER).validate(original.json()["access_token"])["sub"], self.agent)

    def test_signing_rotation_preserves_unexpired_tokens(self):
        first = self.issue(BROKER, "broker:send").json()["access_token"]
        first_kid = self.store.signing_key()[0]
        pending_kid = self.store.publish_key()
        self.assertEqual({k["kid"] for k in self.store.public_keys()}, {first_kid, pending_kid})
        with self.assertRaises(ValueError):
            self.store.activate_key(pending_kid)
        with patch("agent_auth.store.time.time", return_value=time.time() + 66):
            self.store.activate_key(pending_kid)
        self.assertEqual(IdentityStore(self.path).signing_key()[0], pending_kid)
        second = self.issue(BROKER, "broker:send").json()["access_token"]
        self.enterContext(patch("agent_auth.resource.httpx.get", side_effect=lambda url, **_: self.identity.get(url)))
        validator = self.validator(BROKER)
        self.assertEqual(validator.validate(first)["sub"], self.agent)
        self.assertEqual(validator.validate(second)["sub"], self.agent)

    def test_registry_provisions_new_agent_and_rejects_duplicates_or_invalid_requests(self):
        registry_secret = secrets.token_urlsafe(32)
        self.store.add_client("registry", registry_secret, {IDENTITY: {PROVISION_SCOPE}})
        registry_client = TokenClient(self.identity, self.issuer, "registry", registry_secret)
        agent_client = TokenClient(self.identity, self.issuer, self.agent, self.secret)

        provision_headers = registry_client.authorization(IDENTITY, PROVISION_SCOPE)
        broker_headers = agent_client.authorization(BROKER, "broker:send")

        self.assertEqual(self.identity.post("/clients", json={"agent_id": "team_09_auto"}).status_code, 401)
        self.assertEqual(
            self.identity.post("/clients", headers=broker_headers, json={"agent_id": "team_09_auto"}).status_code, 401,
        )
        self.assertEqual(
            self.identity.post("/clients", headers=provision_headers, json={"agent_id": "../bad"}).status_code, 400,
        )
        self.assertEqual(
            self.identity.post(
                "/clients", headers=provision_headers, json={"agent_id": "team_09_auto", "scopes": ["admin"]},
            ).status_code,
            400,
        )

        created = self.identity.post("/clients", headers=provision_headers, json={"agent_id": "team_09_auto"})
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.headers["Cache-Control"], "no-store")
        body = created.json()
        self.assertEqual(body["agent_id"], "team_09_auto")
        self.assertEqual(body["client_id"], "team_09_auto")
        self.assertEqual(body["scopes"], {BROKER: ["broker:ack", "broker:receive", "broker:send"]})
        self.assertTrue(body["client_secret"])

        duplicate = self.identity.post("/clients", headers=provision_headers, json={"agent_id": "team_09_auto"})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()["error"], "client_exists")

        new_agent = TokenClient(self.identity, self.issuer, "team_09_auto", body["client_secret"])
        self.assertIn("Authorization", new_agent.authorization(BROKER, "broker:send", "broker:receive", "broker:ack"))
        denied = self.identity.post(
            "/oauth/token",
            auth=("team_09_auto", body["client_secret"]),
            data={"grant_type": "client_credentials", "resource": IDENTITY, "scope": PROVISION_SCOPE},
        )
        self.assertEqual((denied.status_code, denied.json()["error"]), (400, "invalid_scope"))

    def test_service_cli_add_client_supports_identity_scope(self):
        secret_file = self.path.parent / "registry.secret"
        with patch("sys.argv", [
            "agent_auth.service", "--db", str(self.path), "add-client", "registry_cli",
            "--identity-scope", PROVISION_SCOPE, "--secret-file", str(secret_file),
        ]):
            service_main()
        secret = secret_file.read_text().strip()
        issued = self.identity.post(
            "/oauth/token",
            auth=("registry_cli", secret),
            data={"grant_type": "client_credentials", "resource": IDENTITY, "scope": PROVISION_SCOPE},
        )
        self.assertEqual(issued.status_code, 200)
        self.assertEqual(issued.json()["scope"], PROVISION_SCOPE)


if __name__ == "__main__":
    unittest.main()
