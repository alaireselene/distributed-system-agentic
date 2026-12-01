"""Audience and scope values for the IRIS integration environment."""

IDENTITY = "urn:mi4304:staging:identity"
REGISTRY = "urn:mi4304:staging:registry"
BROKER = "urn:mi4304:staging:broker"
PROVISION_SCOPE = "identity:provision"
BROKER_SCOPES = frozenset({"broker:send", "broker:receive", "broker:ack"})
DEFAULT_AGENT_GRANTS = {BROKER: BROKER_SCOPES}
SCOPES = {
    IDENTITY: frozenset({PROVISION_SCOPE}),
    REGISTRY: frozenset({
        "registry:register", "registry:update", "registry:heartbeat",
        "registry:unregister", "registry:delete",
    }),
    BROKER: BROKER_SCOPES,
}
TOKEN_LIFETIME = 300
JWKS_TTL = 60
