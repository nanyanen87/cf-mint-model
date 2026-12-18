# CLI authentication is the mint token; the OAuth login is not used

Decided 2026-07-15. Adds to [2026-07-11 credential tier model](2026-07-11-credential-tier-model.md).

## Decision

For command-line work against Cloudflare, the credential is a token from the mint.
`wrangler login` and wrangler's named OAuth profiles are not used as the CLI's
authentication path.

For deploying a Worker, pick in this order — the earlier, the fewer keys exist:

1. **Workers Builds** (the git integration). A push deploys; no credential exists.
2. **A standing leaf**, injected into the environment from the secret store, for
   deploys that recur but are started by a person or an agent.
3. **An ephemeral leaf**, for one-off operations.

## Why

- The mint issues a narrow, short-lived token by API, non-interactively. The
  OAuth login has a person authenticate in a browser and yields a long-lived
  credential with broad scope by default, stored in a local file and then used
  mechanically. In practice that is one broad static credential whose only
  revocation is `logout` and which goes through neither the issuance nor the
  audit API — it undoes the reason Cloudflare was judged Tier 1.
- An OAuth login needs an interactive browser step at first login and again
  whenever it lapses. The mint can be scripted end to end, which is what agent
  work needs.
- An OAuth profile chooses which account it reaches; it cannot narrow permissions
  inside the account. A leaf is narrowed per use.

## Rejected

- **Named OAuth profiles bound to a directory as the main CLI path.** Binding by
  directory does keep the wrong account's credential out, but it brings a
  Tier 3 style of operation to a Tier 1 provider.
- **A self-run CI (e.g. GitHub Actions) holding a deploy token, to get automatic
  deploys without the git integration.** Compared with a standing leaf it adds a
  place where a secret is kept, and it does not replace keyless. Chosen only when
  the orchestration cannot be expressed in the Workers Builds build/deploy
  command model.
