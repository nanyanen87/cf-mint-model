# A read-only token that must see user-owned tokens may be User-owned, for now

Decided 2026-07-16. Amends part 2 (audit token) and the invariant "service tokens
are Account-owned" in [2026-07-11 credential tier model](2026-07-11-credential-tier-model.md).

## Decision

A read-only token whose audited set includes legacy **user-owned** tokens may
itself be User-owned. This is the only approved exception to "service tokens are
Account-owned".

The exception holds only while user-owned tokens remain. When the audited
user-owned tokens reach zero, the read-only token is re-issued Account-owned and
the exception ends.

A token using the exception is registered in the ledger as an approved exception,
in a form a check can read, separately from violations.

## Why

An Account-owned token cannot read `/user/*` endpoints at all
([measured 2026-07-16](../記録/2026-07-16-account-token-cannot-read-user-endpoints.md)).
Watching user-owned tokens is therefore only possible with a User-owned token.

## Rejected

- **Making it a permanent rule.** The end state is zero user-owned tokens, with
  the audited surface closed to the account's token list and audit log. A
  permanent exception would remove the pressure to get there.
