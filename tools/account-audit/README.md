# account-audit

A daily check of a Cloudflare account. **It is a separate tool, not part of the
mint model**; it is here because the mint's two long-lived tokens (the mint root
and the read-only token) are themselves long-lived tokens that belong in a ledger.

It does two unrelated things with one read-only token
(`API Tokens Read` + `Account Settings Read`).

## 1. Ledger reconcile

The ledger is the list of long-lived tokens
([sample](../../examples/ledger-sample.yaml)).

- Every token in the account's token list that lives longer than 1h, or has no
  expiry, must be a ledger logical id. One that is not is reported, every day,
  until it is deleted or added to the ledger.
- A token that expires within 1h of its start is not the ledger's business and is
  not reported.
- The token's name is not looked at. What makes a token long-lived is its expiry,
  not what it is called.

## 2. Audit-log keyword filter

It lists the events of the last 25 hours whose description or resource type
contains one of: `member`, `ownership`, `owner`, `role`, `billing`, `two_factor`,
`2fa`, `password`, `invite` (at most 15 lines).

It does not judge them. It is the same as opening the audit log in the dashboard
and filtering by those words, done once a day. Whether a listed event was
legitimate can only be told by someone, or something, that knows what work was
being done at the time; without that check the list is noise.

It reads the whole account's audit log for the window, 100 events a page, up to 20
pages. If there is more than that, it stops and says the log was not fully read.
Every read of the audit log is itself recorded in the audit log
([measured 2026-12-17](../../docs/記録/2026-12-17-reading-the-audit-log-fills-it.md)),
so anything else that reads the whole log often can push this over its limit.

## Run

```sh
export CF_ACCOUNT_ID=...            # required
export CF_LEDGER=./ledger.yaml      # required
export CF_AUDIT_KEYCHAIN=cf-audit-readonly   # keychain service holding the read-only token
export CF_NOTIFY_WEBHOOK=...        # optional; JSON {"content": ...}. Empty = stdout only
sh cf-audit.sh

python3 tests/test_cf_audit.py      # offline self-test
```

Exit code: 0 nothing to report, 1 something reported, 2 could not read.
