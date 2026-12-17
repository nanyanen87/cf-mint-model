# The mint is watched through the provider's creation record, not the ledger

Decided 2026-12-15. Replaces part 4 (detection harness) of the mint template in
[2026-07-11 credential tier model](2026-07-11-credential-tier-model.md), and the
paragraph there that calls the ledger reconcile the load-bearing half.

## Decision

Part 4 of the mint template is a **watcher on the creation record**:

- Every few minutes, read the token events in the provider's audit log (everything
  except reads) and post each one, in a fixed form, to a place a human reads.
- For a creation, re-read the token by the id in the record and check it against
  the leaf recipe; mark it OK or CHECK.
- Anything not created by the mint root (decided by token id), and every update
  and deletion, is CHECK.
- The watcher does not consult the ledger.

The **ledger reconcile is not a part of the mint template.** It runs separately,
daily, as the management of standing tokens (the mint root and the read-only token
included), the same as on a Tier 2 provider. The scan for structurally high-risk
account operations is also a separate duty and runs with it.

## Why

The premise of the mint is that the provider's record of creation stands in for
the ledger. Putting the mint's detection in a ledger reconcile contradicted that:
leaves are not in the ledger, so the reconcile had to skip everything named
`mint:` — and then nothing was watching the mint's own tokens.

Checking is done once, at creation, by re-reading the token:

- The creation record does not contain the token's resources
  ([measured 2026-12-15](../記録/2026-12-15-creation-record-has-no-resources.md)),
  so the record alone cannot show what the token reaches.
- Expired leaves stay in the token list
  ([measured 2026-08-04](../記録/2026-08-04-expired-tokens-stay-listed.md)).
  Re-checking listed leaves against the current recipes makes a leaf created
  correctly under an earlier recipe look wrong each time a recipe is revised.

## Rejected

- **Keep the daily "token list − (ledger ∪ `mint:*`)" as the mint's detection.**
  For the reason above: it leaves the mint's tokens unwatched, and a `mint:` name
  becomes a pass.
- **Validate every listed `mint:` token against the recipes in the daily
  reconcile.** Expired leaves stay listed, so each revision of a recipe makes
  leaves created correctly under the earlier one look wrong.
