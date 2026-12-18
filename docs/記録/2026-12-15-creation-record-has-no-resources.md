# 2026-12-15 — the audit log's creation record carried no resources

Measured against live responses of `GET /accounts/{account_id}/logs/audit`
(Audit Logs v2), for events with `resource.product = "tokens"` and
`action.type = "create"`.

- `resource.request.policies[]` and `resource.response.policies[]` had `effect`
  and `permission_groups`.
- Neither had `resources`.
- `resource.response` had the created token's `id`, `name`, `not_before`,
  `expires_on` and `condition`.

`../../reference/tests/fixtures/audit-token-events.json` keeps this shape with the
values replaced.
