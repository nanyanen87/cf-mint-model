# 2026-12-17 — reading the audit log is itself recorded in the audit log

Measured on a single-person Cloudflare account running the watcher
every 5 minutes. Audit Logs v2 (`GET /accounts/{account_id}/logs/audit`), read with
a read-only token (`API Tokens Read` + `Account Settings Read`).

## What was measured

The watcher at the time read the account's whole audit log for the last 24 hours,
100 events a page, up to 20 pages, and picked the token events out locally.

| Window | Events in the whole log | of which `product=logs`, `type=view` | Token events other than reads |
|---|---|---|---|
| last 24h | 5,619 (57 pages) | 5,581 | 1 |
| last 72h | 8,846 (89 pages) | 8,458 | 19 |

- Each page read of the audit log appears in the audit log as an event with
  `resource.product = "logs"` and `action.type = "view"`.
- The watcher had been stopping on its 20-page limit ("not fully read") on every
  run since 2026-12-16 09:24 UTC. It had posted that once.

## Reading with server-side filters

The same windows were read again with `resource_product=tokens` and
`action_type.not=view`:

| Window | Events returned | Pages | Same set of token events as the unfiltered read |
|---|---|---|---|
| last 24h | 1 | 1 | yes |
| last 72h | 19 | 1 | yes |
| last 30d | 41 | 1 | (not compared; unfiltered read not done) |

- With `resource_product=tokens` alone, the 30-day read returned 122 events over 2
  pages (cursor pagination works with the filter): 41 `create`, 81 `view`.
- Every event returned with both filters had `product=tokens` and a type other
  than `view`.
- All token events in these windows were `create`. An `update` or a `delete`
  passing the `action_type.not=view` filter was not observed.
- The page size was 100 with `per_page=100`, with `limit=100`, and with neither.
  The API definition has `limit` (max 1000) and no `per_page`.
