# Security and authorization design

JWT utilities validate HS256 signatures, expiration, issuer, audience and token type; Argon2id handles password hashes. Set a cryptographically random signing key of at least 32 characters through a secret manager. Phase 2 implements registration, login, refresh rotation, logout and organization-scoped role checks (`app/api/dependencies.py`, `app/services/auth.py`). Access tokens carry no roles: every protected request reloads the user (deactivated users get 401) and the organization membership from PostgreSQL, so role changes and removals take effect immediately. An access token stays valid until it expires (15 minutes by default) even after logout; logout revokes refresh tokens only.

## Refresh rotation and revocation

Refresh tokens are signed JWTs. PostgreSQL stores only an HMAC-SHA256 of each token (keyed with the JWT signing secret), linked to user, token family, expiry, revocation and replacement. Refresh locks the presented row (`SELECT … FOR UPDATE`), marks it revoked, links its replacement and inserts the new row in one transaction. Presenting a revoked token again revokes the whole family and is audited as `auth.refresh_reuse_detected`; of several concurrent refreshes with one token, at most one succeeds. Logout revokes the presented token's family. Rotating the signing secret invalidates all refresh and portal tokens. Tokens are returned in JSON bodies; if browser cookies are adopted later, use secure, HttpOnly, SameSite cookies with CSRF protection.

Not yet implemented: login rate limiting or lockout (put a rate limiter in front of `/api/v1/auth/*` before production), email verification and password reset.

## Customer portal tokens

Portal tokens are 256-bit random values; only their HMAC is stored. They expire (14 days by default, at most 90), can be revoked, and are scoped to one customer and optionally one invoice. Portal routes only return issued or void receivable invoices in that scope, exclude internal fields, and record `portal.invoice_viewed` audit entries. The shareable URL carries the token in the fragment (`/portal#token=…`), which browsers do not send to servers; clients send it back in the `X-Portal-Token` header.

## Tenancy and logging

Tenant identity comes from authenticated membership, never an untrusted request field. Every organization route resolves `{org_id}` through an active membership in the database (non-members receive 404) and filters every query by that organization; composite foreign keys back this up. Cross-tenant denial is covered by `tests/test_api_phase2.py`. PostgreSQL row-level security is not enabled.

Audit entries record actor, organization, action, entity and UTC time, with before/after snapshots that never include passwords, password hashes or token values. Authentication events (`auth.*`) have no organization.

Application request logs use JSON and avoid request bodies, query strings and authorization headers. Disable Uvicorn access logs as shown in startup commands. Configure collector-side redaction, retention and access control; audit third-party library and tracing settings before production because SQL text and exporter errors may contain sensitive information. Telemetry is off by default. Never place credentials or personal data in URLs, log messages or span attributes. Test and review all logging and redaction before production.
