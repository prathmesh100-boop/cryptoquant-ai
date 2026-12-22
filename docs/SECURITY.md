# Security

| Asset | Protection |
|---|---|
| Passwords | scrypt (per-user salt), policy ≥10 chars, constant-time compare, generic errors, timing-equalised unknown-email path |
| Sessions | HS256 JWT with `token_version`; password change / "sign out everywhere" / suspension revoke all tokens; WS re-checks every cycle |
| Brute force | per-IP limiter + per-account lockout (5 failures → 15 min) |
| Exchange API secrets | Fernet-encrypted at rest, **bound to user id + purpose**; never returned by any endpoint; decrypted only inside the worker / verification call; error text scrubbed; rotation via `CQ_MASTER_KEY=NEW,OLD` |
| Tenant isolation | user id comes only from the JWT; every query filters `user_id`; commands go to the caller's own bot; see `tests/test_tenancy.py` |
| Going live | server-side checklist, password re-entry, typed phrase, risk acknowledgement, capital cap, operator `ALLOW_REAL_MONEY`, global halt, audit log |
| Transport/browser | HTTPS via Caddy (HSTS), CSP, X-Frame-Options, nosniff, no-store on API |

**Customer guidance (shown in the UI):** API key = trading permission only, never withdrawal; whitelist the platform IP.
The platform records the customer's attestation but cannot verify withdrawal permission through the exchange API.

**Not covered yet:** TOTP/2FA, email verification and reset, JWT in localStorage (XSS could trigger trading actions,
never reveal keys), secrets in env rather than a KMS/HSM, anomaly alerts, a formal pen-test, KYC/AML and regulatory work.
