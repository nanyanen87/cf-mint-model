# cf-mint-model

**A "mint" model for Cloudflare credentials, and the design reasoning behind it.**
Instead of holding a pile of long-lived API tokens, you hold exactly two: a narrow
*mint root* (issuance-only) and a read-only *audit token*. Everything else is cast
on demand — short-lived leaf tokens (TTL ≤ 1h, pinned to your egress IP as a /32)
that are never written to any ledger and simply evaporate. A daily audit reconciles
the account's live token list against the ledger and alerts on anything it doesn't
recognize. This repo is the design note (an ADR) plus a working reference
implementation for Cloudflare, plus an example of wiring the same discipline into
an AI coding agent.

日本語:

- **これは何か** — Cloudflare の資格情報を「常設トークンの山」ではなく「鋳造（mint）方式」で
  管理するモデルの設計思想（ADR）と、その参照実装。ダッシュボードでの発行儀式をプログラムに
  置き換え、狭い *mint root*（発行専用）1 本から、必要な権限の短命 leaf をその都度鋳造する。
- **なぜ mint 方式か** — 台帳と儀式による重い管理は、本来「プロバイダの機能不足を外側で補う
  補償統制」にすぎない。Cloudflare のように **短命発行 API・一覧 API・監査 API** を備えた
  プロバイダなら、「儀式による予防」を「**発行時に最小化 + 日次で検知**」へ置き換えられる。
- **何が独自か** — 鍵を消す魔法ではなく、「プロバイダごとに N 本の常設トークン」を
  「**root 1 本 + audit 1 本**」へ圧縮する統治モデルであること。圧縮の代償（root は王冠級の
  お守り義務が残る）を隠さず、成長モデル・却下案・弱点まで正直に書いてあるのが価値。

## The three ideas worth stealing

### 1. The evaporation model — leaves are not written down

Ephemeral leaves carry three things and no ledger entry:

- **TTL ≤ 1h** — the token is dead within the hour whether or not you clean up.
- **egress IP pinned as a /32** — it only works from where it was minted.
- **daily detection by name convention** — the leaf is named
  `mint:<recipe>:<timestamp>`, and the audit tracks the *whole family* by that
  pattern, so no per-leaf bookkeeping is needed.

Because a leaf is short-lived, IP-bound, and detectable by name, writing it into a
ledger would add custodial work for a thing that is already gone. So it isn't
written down — it evaporates.

> Note on originality: the TTL and the client-IP condition are **native Cloudflare
> token features**, not something this repo invents. The novel part is the
> governance side — *not writing the leaf down* and detecting the whole `mint:*`
> name-family in one daily reconcile — not the expiry/IP mechanics themselves.

### 2. Compression to one root + one audit — and the ordering rule

The model compresses "many standing tokens" into **one mint root** (scope:
issuance only — it cannot touch resources) plus **one read-only audit token**. Only
those two live in the ledger.

The non-obvious rule is the **order of issuance: create the audit token *before* the
root.** You string up the detection net *before* you start casting, so there is no
window in which minting can happen unobserved.

### 3. The 3 Tier questions — and why you must not mint everywhere

Before adopting this model for any provider, ask three questions:

1. Can you issue tokens via **API**?
2. Is there a **list API** for issued tokens?
3. Is there an **audit-log API**?

Only "yes, yes, yes" earns the mint model. This is a gate, not a default: if a
provider has no list/audit API, you cannot string up a detection net, and a mint
root you cannot watch becomes an **undetected crown** — strictly more dangerous
than the standing-token approach it replaced. That is the whole reason to *reject*
minting on immature providers (GitHub, most SaaS) and keep them on a plain ledger
+ expiry monitoring.

The full reasoning — Tier table, the four-part mint template, the growth model,
the rejected alternatives, and the honest weaknesses — is in
[docs/adr-credential-tier-model.md](docs/adr-credential-tier-model.md).

## What's in here

```
docs/adr-credential-tier-model.md   the design note (start here for the "why")
reference/
  cf-mint.py                        the minter (standing + ephemeral, recipe-based)
  cf-audit.py                       the detector (ledger reconcile + audit-log scan)
  cf-audit.sh                       thin wrapper: reads the token, runs cf-audit.py
  cf_mint_policy.py                 shared constants + the recipe policy definitions
  config.example.sh                 copy to config.local.sh and fill in
  tests/test_schema.py              offline self-test: pins the CF JSON shapes the
                                    detector parses (run: python3 tests/test_schema.py)
examples/
  ledger-sample.yaml                a fictional ledger showing the schema
  agent-skill/SKILL.md              wiring the discipline into an AI coding agent
```

## Quick start

```sh
cd reference
cp config.example.sh config.local.sh
# edit config.local.sh: CF_ACCOUNT_ID, CF_LEDGER, keychain service names, etc.
source config.local.sh

# store your two long-lived tokens in the OS keychain (macOS example):
#   mint root  scope: API Tokens:Edit only
#   audit      scope: API Tokens Read + Account Settings Read (the latter is what
#              the Audit Logs v2 API requires)
#   security add-generic-password -s cf-mint-root     -a cf -w
#   security add-generic-password -s cf-audit-readonly -a cf -w

# mint a standing R2 read/write token, recorded under a logical id:
python3 cf-mint.py r2-write --bucket example-app-data \
    --logical-id svc:cf-app-r2-write --env-out ~/.config/example-app/r2.env

# run the daily audit (exits non-zero + alerts on anything unrecognized):
sh cf-audit.sh

# run the offline schema self-test (no network; asserts the detector still parses
# CF's token-list and Audit Logs v2 shapes — guards against silent fail-open):
python3 tests/test_schema.py
```

## What this is NOT

- **It is a reference implementation, not a general-purpose CLI product.** The
  recipes (`r2-write`, `deploy-bootstrap`, `worker-deploy`) are concrete examples
  of the pattern, not a finished tool you install and forget. Read them, then adapt
  them to your own workloads. There is no plugin system, no stability guarantee.
- **It assumes the macOS keychain.** Both long-lived tokens are read via
  `security find-generic-password`. That is exactly one line in `cf-mint.py`
  (`mint_root()`) and one line in `cf-audit.sh`; swap those for your OS secret
  store (libsecret, pass, a cloud secret manager) to port it. Nothing else is
  OS-specific.
- **The root's custodial duty does not go away.** "Two tokens instead of twenty" is
  a real reduction, but the mint root is a crown: keychain storage, expiry, the
  detection net, and a lockout runbook are all still your responsibility. If you
  want that duty gone entirely, prefer a platform keyless mechanism (OIDC / Workers
  Builds) over holding a root at all — the ADR says so explicitly.
- **It assumes IPv4 egress.** The leaf IP pin is written as a single `/32`, so if
  the machine that mints (and then uses) a leaf reaches Cloudflare over IPv6, the
  pin will not match and the token will not work. Adapt `current_ip()` and the
  audit's `/32` check for IPv6 (`/128`) if that is your environment.

## License

MIT — see [LICENSE](LICENSE).
