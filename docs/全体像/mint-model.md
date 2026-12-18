# The mint model, as it stands

What holds today. Why it is this way and not another is in [`../決定/`](../決定/);
the measurements this page leans on are in [`../記録/`](../記録/).

## Two stages, one model

1. **Mint and hand over.** For each piece of work, a script creates a key with the
   permissions fixed for that kind of work and hands it to the tool. The key dies
   within the hour and works only from the IP it was created at.
2. **Watch.** A watcher reads the provider's record of token creations and posts
   every created key to a channel a human reads.

Stage 1 alone is close to keeping a do-everything key. What stays on the machine
is the mint root, and the root can create a key with any permission. Anything
running on that machine that can use the root can give itself whatever it wants.
The key handed to the agent is narrow; the key kept on the machine is not.

Stage 2 is what the root's shape makes possible. The root can create and change
tokens and do nothing else, so whoever uses it has to create or change a token
before touching any resource. Everything enters through that one door, and the
provider records each passage. Watching that record is watching everything the
root is used for. It does not prevent misuse; it makes misuse visible.

The model is both stages together.

## The parts

| Part | What it is |
|---|---|
| **mint root** | One long-lived token whose only permission is creating tokens (on Cloudflare: `Account API Tokens:Edit`). It cannot touch resources. Account-owned, kept in the OS keychain, has an expiry, usable only from the source IPs it is restricted to, registered in the ledger. |
| **read-only token** | One long-lived token that can read the token list and the audit log (`API Tokens Read` + `Account Settings Read`). It is issued before the root. Registered in the ledger. |
| **recipes** | The fixed set of leaves the mint may create: for each use, which permissions on which resources. The minter and the watcher read the same definitions. |
| **minter** | A script that uses the root to create a leaf from a recipe: lifetime ≤ 1h, restricted to the current egress IP as a `/32`, named `mint:<recipe>:<timestamp>`. A leaf is not written to the ledger. |
| **watcher** | A script that, every 5 minutes, reads the token events in the provider's audit log and posts each one to a channel a human reads, marked OK or CHECK. |

## How a piece of work gets its key

1. The minter reads the root from the keychain and asks the egress IP.
2. It creates the leaf through the token API. Cloudflare allows a token with only
   `API Tokens:Edit` to create a token with broader permissions
   ([measured 2026-07-11](../記録/2026-07-11-narrow-root-mints-broader-leaf.md)).
3. The leaf's value is handed to the tool as `CLOUDFLARE_API_TOKEN` (with
   `CLOUDFLARE_ACCOUNT_ID`). The value is never printed; the minter prints only the
   name, the token id and the expiry.
4. The leaf's permission ends at its expiry, within the hour.

In this repo's reference the leaf is written to a `0600` env file that you source
and then trash. The tool it was exercised with is wrangler. Cloudflare's `cf` CLI
reads the same two variables, and `CLOUDFLARE_API_TOKEN` takes priority over a
stored login, according to its documentation
([Use cf in CI](https://developers.cloudflare.com/cf/ci/)); handing a leaf to `cf`
has not been measured here.

A freshly created leaf is not usable at once. The reference's S3-style R2
credentials need a few seconds; see also "A second deployment" below.

## What the watcher does

The watcher is stage 2: it watches the provider's record of token events, the one
door described above.

- It asks the audit log for the token events only: `product=tokens`, every action
  type except reads. Event types it does not know are posted too. It does not read
  the rest of the account's log. Every read of the audit log is itself recorded in
  the audit log, so a watcher that reads the whole log every few minutes fills it
  with its own reads; one that did stopped on its own page limit
  ([measured 2026-12-17](../記録/2026-12-17-reading-the-audit-log-fills-it.md)).
- For a **creation** it takes the token id from the record, re-reads the token,
  and checks it against the recipe: name form, lifetime ≤ 1h, exactly one IPv4
  `/32`, and the full policy set (effect, resources, permission groups). The
  record alone is not enough: its policies carry no resources
  ([measured 2026-12-15](../記録/2026-12-15-creation-record-has-no-resources.md)).
- Whether the actor is the mint root is decided by **token id**, not by name.
- These are marked CHECK: a creation by anything other than the root, a creation
  that does not match a recipe, a created token that cannot be re-read, any update
  or deletion, any event whose result is not success.
- From the bodies of update and delete records it uses only the name and the id,
  because a token value appearing there cannot be ruled out. It re-reads the token
  and shows its current contents instead.
- The created leaf's source IP is checked against the mint root's own source-IP
  restriction, read from the root on each run. A root that only works from one
  place could otherwise create a leaf restricted to another place and so carry a
  usable key out. A root with no restriction makes every creation CHECK.
- A message shows each permission as one line saying what it can do, marked by
  weight: red can break the whole account, yellow can write within a fixed scope
  or costs money, green only reads. Worker deploy is yellow although it reaches every Worker:
  every deploy key carries it, and marked red it would make most messages start
  red. A permission the watcher does not know is red.
- An OK creation is posted as its name and its permissions only. Expiry, source
  IP and creator are left out, because any of them being off makes it CHECK. A
  CHECK message carries the reason, those actual values, and the token's state at
  re-read time.
- An event counts as posted only after the post succeeds; otherwise it is posted
  again on the next run.
- While the watcher cannot read the log it says so, and says so again every hour
  until it can read again. A watcher that has stopped must not look like a quiet
  one.

The watcher does not consult the ledger. A leaf is not in the ledger, so the thing
to check it against is the recipe.

Two shapes in live responses differ from Cloudflare's write schema and API docs,
and the watcher reads the live shapes
([measured 2026-07-13](../記録/2026-07-13-read-shapes-differ-from-docs.md)).

## What the human reads

Nothing per piece of work. The work does not wait for a person: the script creates
the key, and the posts are read afterwards, in a batch.

Every post has the same form: the key's name, then one line per permission,
coloured by weight. A leaf's name carries the use it was created for
(`mint:<recipe>:<timestamp>`), so the reader's question is whether that use, with
those permissions, fits the work that was asked for at that time. A key that can
change DNS, appearing while only a Worker deploy was asked for, is what this
shows. What the reader looks at is which keys were created, not what the agent
did.

The watcher does not answer that question. Its OK says only that the root created
the key and that the key is as a recipe says.

## What you own to run it

- **The mint root**: a place to keep it, and re-issuing it before it expires.
- **The minter and the recipes**: a recipe is written, and revised, for each kind
  of work.
- **The watcher**: somewhere to run it every 5 minutes, the read-only token it
  reads with, and the channel it posts to. It needs only the read-only token, so
  it does not have to run on the machine that holds the root.

This is the model's cost. Keeping a do-everything key means owning one key and no
moving parts. Here there are two keys, two scripts and a schedule, and each of
them can be wrong in ways ordinary use does not show. How this compares with
other ways of handing a key to an agent, and why the cost was accepted, is in
[the 2026-12-18 decision](../決定/2026-12-18-simplicity-given-up.md).

## What is not part of the mint

The mint's two long-lived tokens are ordinary long-lived tokens, and long-lived
tokens are kept in a ledger. Checking the account's token list against that ledger
is a separate job with a separate tool
([`tools/account-audit/`](../../tools/account-audit/README.md)); it runs daily and
has nothing to do with leaves. Its rule is by lifetime, not by name: a token that
lives longer than 1h, or has no expiry, must be in the ledger, whatever it is
called. So a long-lived token created under a `mint:` name is reported there every
day, as well as being marked CHECK by the watcher when it is created.

The same tool also lists audit-log events that match a keyword filter (member,
role, billing ...). That is a filter, not a judgement, and is not part of the mint
either.

## Expiry removes the permission, not the token

After `expires_on` a leaf can do nothing, but Cloudflare does not delete it: it
stays in the account's token list with `status=active`
([measured 2026-08-04](../記録/2026-08-04-expired-tokens-stay-listed.md)). So:

- A leaf is checked against the recipe once, at creation. Leaves still in the list
  are not re-checked against the current recipes; after a recipe is revised, a
  leaf made correctly under the old one would look wrong.
- The list fills up with dead leaves unless they are deleted. The reference has no
  cleanup command.

## A second deployment

The same model also runs on a second, multi-person account with its own
implementation (bash, not published). What it has that the reference here does not:

- **`--exec` mode.** The minter runs the given command as a child process with the
  leaf only in that process's environment; nothing is written to disk. Most
  recipes there accept only this mode. The command's existence is checked before
  the leaf is created.
- **Recipes as data.** The recipes are one JSON file read by both the minter and
  the watcher.
- **Cleanup (`prune`).** Deletes tokens that match all of: name exactly
  `mint:<recipe>:<timestamp>`, a strict-UTC `expires_on` in the past, and not in
  the ledger. Dry-run by default; the dry-run needs only the read-only token, and
  the root is read only for the actual delete. The watcher remembers the leaves it
  saw created, and posts the root deleting them after expiry as cleanup, in one
  OK message.
- **Gaps.** The watcher reads from the last time it finished posting, so events
  from a period when it was down are still read, up to a limit; beyond the limit
  it reports the unread range as CHECK.
- **Propagation.** A D1 call right after creating the leaf can return `401`
  (code 10000); the same leaf succeeds on retry a few seconds later (measured
  there 2026-10-16). Consumers retry the first read rather than minting again.

## Known weaknesses

- The root is still a crown. Whoever holds it can create a token with any
  permission. The IP restriction on the root stops a leaked value from being used
  elsewhere; use on the machine itself is not prevented, only made visible by the
  watcher. The keychain and the expiry narrow who can use it and for how long.
- The model is more machinery than any of the ways it replaces (see "What you own
  to run it").
- Some recipes cannot be narrow. `worker-deploy` can create, overwrite and delete
  every Worker script in the account, because Cloudflare has no per-Worker scope.
- The watcher sees only what the read-only token can read. An Account-owned token
  cannot read `/user/*` endpoints
  ([measured 2026-07-16](../記録/2026-07-16-account-token-cannot-read-user-endpoints.md)),
  so user-owned tokens are outside an Account-owned watcher's view.
- The leaf's IP restriction is a single IPv4 `/32`. A machine that reaches
  Cloudflare over IPv6 cannot use the leaf as written.
- The watcher posts; a human has to read the channel.
- The watcher's OK says two things only: the creator was the mint root, and the
  token is as a recipe says. It does not say what work the token was created for.
  A leaf created by someone holding the root, as a recipe says, is posted as OK.
- The filter the watcher reads with was measured against creations only. No token
  update or deletion occurred in the measured windows, so those passing the filter
  has not been observed.
- Names in the watcher's messages (token names, actor names) come from the
  provider and are chosen by whoever created the token. The reference strips
  control characters, backticks and `@` from them before posting.
