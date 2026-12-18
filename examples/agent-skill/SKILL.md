---
name: add-credential
description: Use whenever a new credential (token / key / password) is added. Guides acceptance decision -> ledger-first entry -> issuance -> storage -> verification. Triggers on "issue a token", "add a secret", "I need an API key".
---

# Adding a credential

This is an example of wiring the ledger-side discipline for **standing**
credentials into an AI coding agent
(e.g. Claude Code / a Claude Agent SDK subagent) as a skill. It encodes the rule
"a key that is not in the ledger must not exist" so the agent does not re-derive
the reasoning on the spot. Adapt the paths and provider names to your setup.

It does not cover short-lived leaves from the mint: those are not written to the
ledger and are created by the minter from a recipe (see
`docs/全体像/mint-model.md`). If a short-lived leaf is enough for the work, use
one and issue no standing credential.

Core principle: judgment lives in this skill and in your ledger's README, and is
not re-invented per session.

## Steps

1. **Acceptance decision** — run the "three-stage exclusion ladder" top to bottom.
   - **Stage 1 (find another design) is the most important**: ask not "how do I
     issue this key safely" but "can the purpose this key serves be met by a
     design with no key at all?" (don't do it / reverse the direction / move the
     location / change an existing component). If solved, **stop here** (issue nothing).
   - Stage 2: keyless (Workers Builds / OIDC / git integration). If the key count
     can be zero, stop here.
   - If you proceed to stage 3, write in the notes why stages 1 and 2 did not hold.
2. **Answer the 3 pre-issue questions** — "what happens if it is stolen / how do
   you recover if it is lost / when and how does it die?" Put the answers in the
   ledger entry's notes.
3. **Write the ledger first** — add the entry (schema in the ledger's README).
   - Logical-id prefix: `human:` / `svc:` / `infra:`
   - `expires_on` required (6 months to 1 year by default; if non-expiring, write
     a rotation policy in notes).
   - Run your ledger check here (e.g. a lint that verifies schema + expiry).
4. **Issue** — issuing at the provider is a human step. Hand over concrete UI
   instructions with **token name = logical id**, and scope + expiry exactly as
   the ledger says.
   - **Always state the owner type explicitly** (never implicit): `svc:` →
     Account-owned token; `human:` → user-owned. On Cloudflare, do not confuse the
     User (profile/api-tokens) surface with the Account surface.
5. **Store** — machine-read values go to the secret store. **Do not ask the user to
   edit the secrets file by hand**; give a single one-line command with an input
   prompt so the value never lands in chat, history, or the screen. Values a human
   types go to the human vault.
6. **Verify and clean up** — confirm it works at the injection point, run your
   ledger + secrets checks, and confirm no plaintext is left in chat or temp files.

## Do not

- Ask for issuance before the ledger entry exists.
- Propose an account-wide token (if unavoidable, write the reason in notes and get
  the user's explicit approval).
- Write a value into the ledger, chat, or a plaintext file.
- Ask the user to "open the secrets file and paste it in" (use the prompted one-line command).
