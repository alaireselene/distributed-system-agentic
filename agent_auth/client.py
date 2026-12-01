"""Obtain and reuse an access token for each resource and requested scope set."""

import time
from threading import Lock
from urllib.parse import urlsplit

import httpx


class TokenClient:
    def __init__(self, http: httpx.Client, issuer: str, agent_id: str, secret: str):
        url = urlsplit(issuer)
        loopback = url.scheme == "http" and url.hostname in {"127.0.0.1", "::1", "localhost"}
        if (not (url.scheme == "https" or loopback) or not url.hostname
                or url.username is not None or url.path or url.query or url.fragment):
            raise ValueError("Configure a trusted HTTPS issuer origin")
        self.http = http
        self.issuer = issuer
        self.credentials = (agent_id, secret)
        self._endpoint = None
        self._tokens: dict[tuple[str, frozenset[str]], tuple[float, str]] = {}
        self._lock = Lock()

    def authorization(self, resource: str, *scopes: str) -> dict[str, str]:
        scope_set = frozenset(scopes)
        if not scope_set or any(not scope or any(char.isspace() for char in scope) for scope in scope_set):
            raise ValueError("Pass each required scope as a separate non-empty value")
        key = (resource, scope_set)
        with self._lock:
            current = self._tokens.get(key)
            now = time.monotonic()
            if current is None or current[0] <= now:
                current = self._issue(resource, scope_set)
                self._tokens[key] = current
            return {"Authorization": f"Bearer {current[1]}"}

    def _issue(self, resource: str, scopes: frozenset[str]) -> tuple[float, str]:
        if self._endpoint is None:
            response = self.http.get(
                f"{self.issuer}/.well-known/oauth-authorization-server", auth=None, follow_redirects=False,
            )
            response.raise_for_status()
            metadata = response.json()
            endpoint = f"{self.issuer}/oauth/token"
            if metadata.get("issuer") != self.issuer or metadata.get("token_endpoint") != endpoint:
                raise ValueError("Unexpected metadata for the configured issuer")
            self._endpoint = endpoint

        started = time.monotonic()
        response = self.http.post(
            self._endpoint, auth=self.credentials, follow_redirects=False,
            data={"grant_type": "client_credentials", "resource": resource, "scope": " ".join(sorted(scopes))},
        )
        response.raise_for_status()
        data = response.json()
        token, lifetime = data.get("access_token"), data.get("expires_in")
        if (data.get("token_type") != "Bearer" or not isinstance(token, str) or not token
                or type(lifetime) is not int or lifetime <= 0 or not isinstance(data.get("scope"), str)
                or frozenset(data["scope"].split()) != scopes):
            raise ValueError("Invalid token response")
        return started + lifetime - min(30, lifetime / 2), token
