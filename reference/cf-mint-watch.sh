#!/bin/sh
# The mint watcher. Reads the token events (everything except reads) from the
# Cloudflare audit log and posts each one to a webhook. A creation is checked
# against the recipe definitions (cf_mint_policy.py) and marked OK / CHECK; a
# human reads the stream. Uses the read-only token from the OS keychain. It has
# nothing to do with the ledger (that is cf-audit.sh).
# Run: every 5 minutes on a schedule (launchd/cron). DRY_RUN=1 prints instead of posting.
#
# Config comes from the environment (source config.local.sh first):
#   CF_ACCOUNT_ID       required
#   CF_MINT_ROOT_ID     required: the token id of the mint root (not its name).
#                       Update it when the root is re-issued.
#   CF_AUDIT_KEYCHAIN   keychain service holding the read-only token (default cf-audit-readonly)
#   CF_NOTIFY_WEBHOOK   JSON {"content": ...} webhook (required unless DRY_RUN=1)
#   CF_MINT_WATCH_STATE state file path (default ./.cf-mint-watch.state)
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"

: "${CF_ACCOUNT_ID:?set CF_ACCOUNT_ID (see config.example.sh)}"
: "${CF_MINT_ROOT_ID:?set CF_MINT_ROOT_ID (the mint root token id)}"
KEYCHAIN="${CF_AUDIT_KEYCHAIN:-cf-audit-readonly}"

# macOS keychain read. Swap this line for your OS secret store when porting.
# An empty token is passed through: cf-mint-watch.py reports "cannot read" once.
TOKEN=$(security find-generic-password -w -s "$KEYCHAIN" 2>/dev/null || true)

ACCOUNT_ID="$CF_ACCOUNT_ID" TOKEN="$TOKEN" MINT_ROOT_ID="$CF_MINT_ROOT_ID" \
  NOTIFY_WEBHOOK="${CF_NOTIFY_WEBHOOK:-}" \
  STATE="${CF_MINT_WATCH_STATE:-./.cf-mint-watch.state}" \
  python3 "$DIR/cf-mint-watch.py"
