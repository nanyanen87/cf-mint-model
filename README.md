# cf-mint-model

**A "mint" model for handing Cloudflare credentials to an AI agent.** It has two
stages, and it is both together:

1. **Mint and hand over.** No do-everything key is kept. What is kept is a *mint
   root* that can only create tokens. For each piece of work a script uses the
   root to create a *leaf* from a fixed recipe — the permissions that kind of work
   needs, dead within the hour, usable only from the IP it was created at — and
   hands it to the tool.
2. **Watch.** The root can create any key, so stage 1 alone is close to keeping a
   do-everything key. But the root can do nothing except create and change
   tokens, so every use of it starts there, and Cloudflare records each one. A
   watcher reads that record with a separate *read-only token*, checks each
   created key against the recipe, and posts it to a channel a human reads.

**What it gains and what it gives up.** The agent gets a key for one kind of work,
the record tells which work did what, and nobody has to be present. What is given
up is simplicity: you own a script, recipes and a watcher, and have to keep them
working. The comparison with the other ways of handing over a key is in
[this decision](docs/決定/2026-12-18-simplicity-given-up.md).

This repo holds the description of the model, the decisions behind it, and a
reference implementation for Cloudflare.

日本語:

- **これは何か** — AI エージェントに Cloudflare の鍵を渡すやり方と、その参照実装。2つの段でできていて、
  2つ合わせて1つのやり方。
- **1段目：作って渡す** — 何でもできる鍵は置かない。置くのは、鍵を作る事だけができる鍵（mint root）。
  作業のたびに、スクリプトがその作業に決めた権限で、1 時間で切れる鍵（leaf）を作り、道具に渡す。
- **2段目：見張る** — mint root はどんな権限の鍵でも作れるので、1段目だけでは、何でもできる鍵を置くのと
  ほぼ同じ。ただ、mint root は鍵を作る事しかできないので、何をするにもまず鍵を作るしかなく、作れば
  Cloudflare の記録に残る。見張りが、読むだけの別の鍵でその記録を読み、作られた鍵をスクリプトの決めた物と
  照らして、人が読む場所に流す。
- **得た物と捨てた物** — 渡す鍵は作業の分だけになり、どの作業がした事かが記録で分かり、エージェントだけで
  進む。捨てたのは単純さで、スクリプトと見張りを自分で持って面倒を見る。ほかの渡し方と比べた表は
  [決定](docs/決定/2026-12-18-simplicity-given-up.md) に、弱点は [全体像](docs/全体像/mint-model.md) にある。

## Where to read

| Your question | Read |
|---|---|
| How does it work today? | [docs/全体像/mint-model.md](docs/全体像/mint-model.md) |
| Why this way and not another? | [docs/決定/](docs/決定/) — for the trade-off against other ways of handing over a key, [what is gained and given up](docs/決定/2026-12-18-simplicity-given-up.md); for the reasoning in order, start with [the credential tier model](docs/決定/2026-07-11-credential-tier-model.md), then the later ones by date. A later decision replaces the part of an earlier one it names. |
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
