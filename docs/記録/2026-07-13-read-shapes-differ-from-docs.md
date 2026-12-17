# 2026-07-13 — two read shapes differ from the write schema and the docs

Measured against live responses of `GET /accounts/{account_id}/tokens` and
`GET /accounts/{account_id}/logs/audit` (Audit Logs v2).

- **IP condition key.** The token-create API takes the dotted key
  `condition["request.ip"]`. Every read path — the token list and the create
  response — returned the underscored `condition["request_ip"]`.
- **Acting token in the audit log.** The live event nested the acting token as
  `actor.token = {id, name}`. The API documentation described flat
  `actor.token_id` / `actor.token_name`.
