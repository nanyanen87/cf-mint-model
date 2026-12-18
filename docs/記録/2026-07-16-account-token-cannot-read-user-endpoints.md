# 2026-07-16 — an Account-owned token could not read `/user/*`

Measured against the live Cloudflare API.

- An Account-owned API token called `/user/*` endpoints. Every call was rejected
  with error `9109 Invalid access token`.
