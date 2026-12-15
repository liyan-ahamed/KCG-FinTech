# Security and authorization design

JWT utilities validate HS256 signatures, expiration, issuer, audience and token type; Argon2id handles password hashes. Set a cryptographically random signing key of at least 32 characters through a secret manager. Protected route and generic role dependencies exist but no identity provider, login, registration, role provisioning or protected business routes are implemented. Existing JWT role claims may remain valid until access-token expiry: evaluate server-side authorization and immediate revocation requirements before use.

## Refresh rotation and revocation — not implemented

Do not expose refresh issuance or accept refresh tokens for sessions until durable rotation is implemented. Store only a keyed hash of each token's random `jti` in PostgreSQL, linked to user, token family, expiry, revocation and replacement state. Lock the current row and atomically mark it used and insert its replacement in a single transaction. On reuse, revoke the family and require reauthentication. Use secure, HttpOnly, SameSite cookies with CSRF protection when browser cookies are used, TLS everywhere, short access lifetimes, key rotation and audit events. Resolve concurrency and key rotation explicitly in implementation and tests. Redis or process memory must not be the only revocation store.

## Tenancy and logging

Tenant identity must come from authenticated membership, never an untrusted request field. Enforce tenant filters in every repository and database constraint, consider PostgreSQL row-level security with transaction-scoped tenant context, and test cross-tenant denial. No tenant isolation is implemented yet.

Application request logs use JSON and avoid request bodies, query strings and authorization headers. Disable Uvicorn access logs as shown in startup commands. Configure collector-side redaction, retention and access control; audit third-party library and tracing settings before production because SQL text and exporter errors may contain sensitive information. Telemetry is off by default. Never place credentials or personal data in URLs, log messages or span attributes. Test and review all logging and redaction before production.
