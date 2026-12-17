# 2026-08-04 — expired tokens stayed in the token list

Measured against the live Cloudflare API, on an account that had been minting
leaves with a 1h lifetime.

- `GET /accounts/{account_id}/tokens` still returned leaves whose `expires_on`
  was in the past.
- Those entries had `status=active`.

Cloudflare had not deleted the tokens at expiry.
