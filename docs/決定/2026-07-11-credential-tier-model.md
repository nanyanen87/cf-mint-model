# ADR: Credential Tier model and the mint template

Status: accepted

This is the public, account-agnostic version of an internal ADR. It keeps the
reasoning intact — the Tier decision, the mint template, the growth model, the
rejected alternatives, and the honest weaknesses — because that reasoning is the
point. The reference implementation (`../../reference/`) is the Cloudflare instance
of the "Tier 1" row.

## Scope (read this first)

This ADR governs **machine credentials only** (API tokens, service tokens, deploy
keys — ledger `kind: long-lived | short-lived | keyless`).

**Human authentication is a different system and out of scope**: browsers,
passkeys, TOTP, password vaults, recovery codes. Human logins have no issuance
API, no TTL, and no "list all tokens" concept, so Tier assessment, minting, and
drift detection simply do not apply to them. Govern that surface separately
(a vault + a recovery kit + an ordering of proof factors). The two surfaces meet
in exactly two places, and nowhere else:

1. **The ledger registers both** (registration only — the governance rules differ per kind).
2. **Vault scoping**: human logins go in the human vault; machine values go in a
   machine secret store (sops / OS keychain). Never put an API token or a "crown"
   token in the human vault.

## Context

- A heavy ledger-and-ritual regime is a **compensating control for a provider's
  missing features**. If the provider itself offers short-lived issuance, a list
  API, and an audit API, you can replace ritual-based prevention with
  "minimize at issuance + detect daily".
- We proved this on Cloudflare (`../../reference/cf-mint.py` + `../../tools/account-audit/cf-audit.sh`,
  with ledger entries `svc:cf-mint-root` + `svc:cf-audit-readonly`).
- Growth model we accept up front: **the number of mint roots grows linearly with
  the number of providers.** The mint model is not a spell that removes keys; it
  is a compression from "N standing tokens per provider" down to "1 root + 1 audit
  token per provider". Each root is a crown-grade object with real custodial duty
  (keychain storage, expiry, a detection net, a lockout runbook).

## Decision

### 1. The management style is decided by provider maturity (Tier) alone — not by who owns the account

Every account of a given provider goes through the same Tier table. Ownership
differences (personal vs. org, one principal vs. many) show up only as **posture
parameters** (number of principals, blast radius, who runs detection, grant
complexity), never as a different method. Managing one provider two different ways
because two different people own the accounts is a split in thinking, and it makes
the number of mechanisms you must hold in your head grow with the number of owners.

**The 3 Tier questions** (ask these first, whenever a new provider shows up):

1. Can you issue a token/key via API (including root self-escalating to a broader leaf)?
2. Is there a **list API** for issued tokens/keys?
3. Is there an **audit-log API**?

- 3 × Yes = **Tier 1 (mint model)**
- list + expiry exist but issuance/audit automation is weak = **Tier 2 (standing token + ledger + expiry monitoring)**
- one static key, manual revocation, no audit = **Tier 3 (full ritual: ledger + a three-stage exclusion ladder + the pre-issue questions + rotation discipline)**

### 2. The Tier 1 standard form = the mint template (four fixed parts per provider)

| # | Part | Rule |
|---|---|---|
| 1 | **mint root** | Scope is **issuance only** (on CF: `Account API Tokens:Edit` — the root itself cannot touch resources; it is a casting die only). Owned by the Account, not a person. Stored locally (keychain; not even in sops). Expiry required (~6 months). IP-restrict if possible. Recorded in the ledger. |
| 2 | **audit token** | **Read-only** (token list + audit log). The point of the split is that a theft of it cannot mutate anything. **Issue it *before* the root** — you put up the detection net before you start casting. Recorded in the ledger. |
| 3 | **leaf convention** | ephemeral = TTL ≤ 1h, name `mint:<use>:<timestamp>`, pin the egress IP as a /32 at issuance, **not written to the ledger (it evaporates)**. standing = name = logical id, recorded in the ledger planned→active. |
| 4 | **detection harness** | Daily: "the provider's token list − (the ledger's logical-id set ∪ `mint:*`)" = unknown tokens → alert (silent when healthy). Also scan the audit log for structurally high-risk operations (member add, ownership transfer, role change, token-create). |

Invariants (account-agnostic): **record before issuing / provider-side token name =
ledger logical id / service tokens are Account-owned and not tied to a person /
`expires_on` required / values are never written to the ledger.**

**Which half of the harness is genuinely load-bearing** (be honest about it):

- *Layer 1 — reconcile the live token list against the ledger.* This has **no CF
  substitute**: only you know the intended logical-id set, so "live tokens − ledger
  = unknown" cannot be expressed as a provider-side rule. This is the core value.
- *Layer 2 — scan the audit log for high-risk operations and token-create actor.*
  This is **replaceable by CF-native machinery** — Audit Logs v2 filters, or
  Logpush → your SIEM with alerting there. The reference implements it inline only
  because this is a **zero-infra, single-user** posture (no SIEM to run, no server
  to keep up); a multi-actor org should route layer 2 through Logpush/SIEM instead.

### 3. Growth model: roots may grow linearly; what must not grow is the *kinds* of mechanism

- The count of roots scales with the number of Tier-1 providers. **Accept this** —
  a per-provider root that is independent of the others is itself a bulkhead.
- Do not try to control that growth at the key layer. A root only appears because
  a provider appeared, so the real control is the first stage of the exclusion
  ladder ("do you even need this?") and a tool budget (one-in-one-out). If you
  start from "how do I safely hold the root for this new service", you skipped
  that first stage.
- Onboarding a new Tier-1 provider should cost only "add a ledger entry + add one
  reconciliation target to the existing harness". If you find yourself inventing a
  new detection mechanism or storage style per provider, that is a degradation signal.
- The ledger's long-term shape converges from "a list of standing tokens" toward
  "a register of roots + the residual keys of Tiers 2/3".

## External tool design (the shape for when a new service arrives)

- **Tier 1 reference = Cloudflare (this repo)**: `../../reference/cf-mint.py` (minter,
  standing/ephemeral modes, recipe-based) + `../../tools/account-audit/cf-audit.sh` (daily,
  two-layer detection, webhook alert) + ledger entries `svc:cf-mint-root` /
  `svc:cf-audit-readonly`. When you build a mint for a new provider, copy these four parts.
- **If the provider offers its own short-lived mechanism, prefer the platform
  mechanism over a home-grown mint** (AWS STS / OIDC federation / CF Workers Builds,
  etc.). This is the same judgment as the "keyless" stage: if you can avoid holding
  a root at all, that is strictly better.
- **Tier 2 example = GitHub**: issue a standing fine-grained PAT, put it in the
  ledger with expiry monitoring. Issuance/audit APIs are weak, so do not build a
  mint — a mint root you cannot watch is an undetected crown.
- **Tier 3 example = most SaaS**: full ritual. This is the layer where the ledger earns its keep.

## Applying this to a multi-account organization

If you run several accounts of the same provider (e.g. a personal account and an
org account), the whole point of Decision 1 is that you do **not** fork the method
per owner. Run every account through the same Tier table and the same four-part
mint template. What legitimately differs between accounts is posture, not method:

- multiple principals (service tokens for CI, several humans, an accountant)
- break-glass and offboarding procedures
- who runs the detection harness (a laptop vs. a always-on server)

These are multi-actor parameters, not a different management style. A common
failure is to "keep the busy account on the old way for now" — that freezes a
mis-allocation where only one side ever improves.

## Rejected alternatives

- **Fork the method by account owner** ("the busy account stays on the old way") —
  running two management styles on one provider makes the number of mechanisms you
  must hold in your head grow with the number of owners, and locks in the
  mis-allocation of only improving one side.
- **root-of-roots / meta-mint** (bundle several providers' roots under one vault
  token) — this reproduces the crown problem with a cross-provider blast radius.
  The independence of each root *is* the bulkhead.
- **Force a mint on every provider** — Tiers 2/3 have no list/audit API, so no
  detection net can be strung up; the mint root becomes an **undetected crown**,
  which is more dangerous than the old way.

## Honest weaknesses (do not paper over these)

- **The root's custodial duty does not go away.** The mint model compresses many
  standing tokens into one root, but that root is a crown: keychain storage,
  expiry, a detection net, and a lockout runbook are all still on you. "Fewer
  tokens" is not "no duty".
- **CF permits privilege escalation at token creation** (verified against the live
  CF API on 2026-07-11: a root scoped to `Account API Tokens:Edit` only successfully
  minted an R2 read/write leaf and that leaf then worked), which is exactly what
  lets a narrow root cast a broad leaf — and also exactly why a stolen root is
  dangerous. The IP pin, short TTL, and the read-before-write audit ordering are the
  mitigations, not a proof of safety.
- **Detection only covers what the audit token can see.** If some tokens are owned
  by a user rather than the account (or live outside the audited scope), they sit
  outside the net. Bringing everything under one owned, audited scope is ongoing work.
- **Some leaf recipes cannot be scoped tightly.** `worker-deploy`, for instance,
  grants create/overwrite/delete over *all* Worker scripts in the account because
  CF cannot express per-Worker scope. Short TTL + IP /32 is the whole reason that
  is tolerated; it is a mitigation, not tight scoping.
