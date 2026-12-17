# 2026-07-11 — a narrow root created a broader leaf

Measured against the live Cloudflare API.

- A token whose only permission was `Account API Tokens:Edit` called
  `POST /accounts/{account_id}/tokens` to create a token with R2 read/write on one
  bucket. The call succeeded.
- The created token then worked for R2 read/write.

Cloudflare did not require the creating token to hold the permissions it granted.
