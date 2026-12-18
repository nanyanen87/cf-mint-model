# cf-mint-model

**A "mint" model for Cloudflare credentials.** No do-everything key is kept. Two
long-lived tokens are: a *mint root* that can only create tokens, and a
*read-only token*. For each piece of work a script uses the root to create a
*leaf* from a fixed recipe — the permissions that work needs, dead within the
hour, usable only from the IP it was created at — and hands it to the tool. A
watcher reads the provider's record of every token creation and checks it against
the recipe.

This repo holds the description of the model, the decisions behind it, and a
reference implementation for Cloudflare.

日本語:

- **これは何か** — 何でもできる鍵を置かず、「鍵を作るだけの鍵」（mint root）と読むだけの鍵の
  2 本だけを置くやり方と、その Cloudflare 向けの参照実装。作業のたびに、スクリプトが
  その作業ごとに決めた権限で、1 時間で切れる鍵（leaf）を API で作り、道具に渡す。
- **見張り** — 見張りは、プロバイダに残る鍵の作成記録（監査ログ）を数分おきに読み、作られた鍵の
  名前・権限・期限・場所を、スクリプトの決めた物と照らして、人が読む場所に流す。台帳とは照らさない。
- **代償** — 鍵が無くなるわけではない。mint root は、どんな権限の鍵でも作れる鍵として残る。
  弱点は [全体像](docs/全体像/mint-model.md) に書いてある。

## Where to read

| Your question | Read |
|---|---|
| How does it work today? | [docs/全体像/mint-model.md](docs/全体像/mint-model.md) |
| Why this way and not another? | [docs/決定/](docs/決定/) — start with [the credential tier model](docs/決定/2026-07-11-credential-tier-model.md), then the later ones by date. A later decision replaces the part of an earlier one it names. |
| What was measured, and when? | [docs/記録/](docs/記録/) |

How the docs folder is divided is in [docs/README.md](docs/README.md) (Japanese).

## What's in here

```
docs/                               see the table above
reference/
  cf-mint.py                        the minter (standing + ephemeral, recipe-based)
  cf_mint_policy.py                 the recipe definitions, shared by minter and watcher
  cf-mint-watch.py                  the watcher (audit log -> check against recipe -> post)
  cf-mint-watch.sh                  thin wrapper: reads the read-only token, runs the watcher
  config.example.sh                 copy to config.local.sh and fill in
  tests/                            offline self-test pinning the CF JSON shapes
tools/
  account-audit/                    NOT part of the mint. A daily account check: long-lived
                                    tokens vs the ledger, and an audit-log keyword filter
examples/
  ledger-sample.yaml                a fictional ledger showing the schema
  agent-skill/SKILL.md              the standing-credential discipline as an AI agent skill
```

## Quick start

```sh
cd reference
cp config.example.sh config.local.sh
# edit config.local.sh: CF_ACCOUNT_ID, CF_MINT_ROOT_ID, keychain service names, webhook
source config.local.sh

# store your two long-lived tokens in the OS keychain (macOS example).
# Issue the read-only token first, then the root.
#   read-only  scope: API Tokens Read + Account Settings Read (the latter is what
#              the Audit Logs v2 API requires)
#   mint root  scope: API Tokens:Edit only, restricted to the source IP(s) you
#              mint from (the watcher checks each leaf's IP against this)
#   security add-generic-password -s cf-audit-readonly -a cf -w
#   security add-generic-password -s cf-mint-root     -a cf -w

# create a 1h leaf that can only deploy Worker scripts, use it, trash it:
python3 cf-mint.py worker-deploy --env-out /tmp/worker-deploy.env
( . /tmp/worker-deploy.env && wrangler deploy )
trash /tmp/worker-deploy.env

# see what the watcher would post, without posting (schedule it every 5 minutes):
DRY_RUN=1 sh cf-mint-watch.sh

# offline self-test (no network):
python3 tests/test_cf_mint_watch.py
```

## What this is NOT

- **It is a reference implementation, not a general-purpose CLI product.** The
  recipes (`r2-write`, `deploy-bootstrap`, `worker-deploy`, `ai-run`) are concrete
  examples of the pattern. Read them, then adapt them to your own workloads. There
  is no plugin system, no stability guarantee.
- **It assumes the macOS keychain.** Both long-lived tokens are read via
  `security find-generic-password`: one line in `cf-mint.py` (`mint_root()`) and
  one line in each `.sh` wrapper. Swap those for your OS secret store to port it.
- **It assumes IPv4 egress.** The leaf's IP restriction is a single `/32`. Adapt
  `current_ip()` and the watcher's `/32` check if your machine reaches Cloudflare
  over IPv6.
- **It is not everything the model runs with.** Running a command with the leaf
  only in its environment (no file) and cleanup of expired leaves are described in
  [docs/全体像/mint-model.md](docs/全体像/mint-model.md) but are not in this reference.

## License

MIT — see [LICENSE](LICENSE).
