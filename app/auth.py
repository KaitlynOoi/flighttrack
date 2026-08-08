import secrets


def new_token() -> str:
    """Opaque per-user API token, used both as their MCP connector auth and
    as their implicit account identity. Not a JWT on purpose - there's
    nothing to decode, it's just a lookup key into the users table, so a
    leaked token can be revoked by rotating the row rather than needing a
    signing-key rollover."""
    return secrets.token_urlsafe(24)
