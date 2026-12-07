# ADR-0003: Opaque server-side sessions instead of JWTs

Status: accepted (2026-12-07)

## Context
The SPA is served from the same origin as the API. We need immediate revocation (logout everywhere, password
reset, role removal), MFA step-up and visible session lists.

## Decision
- A 256-bit random token in an HttpOnly, Secure, SameSite=Lax `__Host-` cookie. The database stores only its
  SHA-256.
- Idle and absolute expiry. The token rotates on login, MFA completion and password change.
- CSRF is mitigated with a per-session token in a header plus an Origin check.
- API keys are a separate, scoped mechanism for machine clients.

## Alternatives considered
JWT access/refresh tokens. Revocation needs a deny-list (state again), tokens stored in JavaScript-accessible
storage are exposed to XSS, and there is no cross-domain requirement that would justify them.

## Consequences
One indexed lookup per request. Revocation is immediate. Session state is inspectable by the user.
