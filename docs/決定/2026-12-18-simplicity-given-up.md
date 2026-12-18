# Simplicity is given up, for narrow keys, a record, and an agent that proceeds alone

Decided 2026-12-18. Adds to [2026-07-11 credential tier model](2026-07-11-credential-tier-model.md)
and [2026-07-15 CLI authentication](2026-07-15-cli-auth-is-the-mint-token.md).

## Decision

To hand an AI agent a Cloudflare key, the mint model is used, and its cost is
accepted: the minter and the watcher are mechanisms the operator owns and has to
keep working.

## What was compared

Four ways of getting a key to an agent:

1. **A person creates a key each time.** For each piece of work, a person opens
   the dashboard, creates a key with the permissions that work needs, and hands it
   over.
2. **Browser login.** Once, a person approves in a browser; the CLI receives a
   key, keeps it, and renews it. When it can no longer renew, the person approves
   again.
3. **A do-everything key is kept.** Once, a person creates a key that can do
   everything and leaves it where the agent can use it.
4. **The mint model.** For each piece of work, a script creates a key with the
   permissions fixed for that kind of work; a watcher posts every creation.

They were measured with four of the design principles in Saltzer and Schroeder,
"The Protection of Information in Computer Systems" (1975), section I.A.3: least
privilege, compromise recording, psychological acceptability, and economy of
mechanism. The principles were applied after the model was built; it was not
designed from them. The paper offers them as warnings, not as rules.

| | 1 person each time | 2 browser login | 3 do-everything key | 4 mint model |
|---|---|---|---|---|
| **Privilege** — is the key handed over the least the work needs? | ✓ | × | × | ✓ |
| **Record** — when something happened, can you tell which work did it? | ✓ | × | × | ✓ |
| **Ease of use** — does the agent proceed without a person present? | × | × | ✓ | ✓ |
| **Simplicity** — can you run it without owning a mechanism? | ✓ | ✓ | ✓ | × |

- **Privilege.** What a key can do is what a leak, or an agent's mistake, can
  reach. Ways 1 and 4 hand over a key for one kind of work. Ways 2 and 3 use one
  key for everything. This row is about the key handed to the agent: the mint
  root kept on the machine is not narrow, and its use there is watched, not
  prevented.
- **Record.** The provider records which token did an operation. With one key for
  everything, every line names the same key. With a key per piece of work, the
  key's name says which work it was. The mint model also posts each key as it is
  created, so the record does not have to be gone and looked at.
- **Ease of use.** Way 1 waits for a person at every piece of work. Way 2 waits
  for a person at that machine's browser, at first login and whenever the key
  cannot be renewed. Ways 3 and 4 need nobody present. The mint model leaves the
  reading of the watcher's posts, which is done afterwards and does not hold up
  the work.
- **Simplicity.** Way 1 keeps nothing once the work is done. In way 2 the CLI
  keeps and renews the key. In way 3 the operator keeps one key. The mint model
  keeps a key and, on top of it, the minter, the recipes and the watcher with its
  own token and a place to run.

## Why

What was wanted was for the agent to do the whole job with nobody present, without
leaving a key that can do everything. Ways 1 and 2 stop for a person. Way 3 does
not, and is the simplest thing that works; it gives up privilege and record. The
mint model keeps those two as way 1 has them, without the person, and pays for it
in simplicity.

Every one of the four gains something and gives something up. This is the one
whose loss was chosen.

## Rejected

- **A person creates a key each time.** The agent cannot start until a person has
  made the key.
- **Browser login.** The approval has to be pressed in the browser of the machine
  the CLI runs on; work asked for from elsewhere stops there. Its key is one key
  for every operation.
- **A do-everything key is kept.** One key for every operation, so a leak or a
  mistake reaches everything, and the record cannot tell one piece of work from
  another.

## Corrects

Two statements in the 2026-07-15 decision are more exact here. A browser login's
permissions can be narrowed when logging in; left unnarrowed, Cloudflare's `cf`
CLI asks for every permission it offers. What cannot be set is where the key may be used from. And
the key it yields is renewed by the CLI rather than simply long-lived. The
2026-07-15 decision itself stands.
