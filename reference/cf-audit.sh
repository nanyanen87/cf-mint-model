#!/bin/sh
# Reconcile the live CF token list against the ledger (the "detect" half of the
# Tier-1 mint model). Fetches the account's token list, and flags anything that
# is neither a ledger logical id nor a convention-compliant `mint:` leaf.
# Uses a read-only token (from the OS keychain) so a theft cannot mutate anything.
# Alerts (webhook + non-zero exit) only on unknown/violating tokens; silent when clean.
# Run: manually, or on a daily schedule (launchd/cron; on a server is ideal).
#
# Config comes from the environment (source config.local.sh first):
#   CF_ACCOUNT_ID    required
#   CF_LEDGER        required (path to ledger.yaml)
#   CF_AUDIT_KEYCHAIN  keychain service holding the read-only token (default cf-audit-readonly)
#   CF_NOTIFY_WEBHOOK  optional JSON {"content": ...} webhook
#   CF_MINT_ROOT_NAME  optional ledger name of the mint root (default svc:cf-mint-root)
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"

: "${CF_ACCOUNT_ID:?set CF_ACCOUNT_ID (see config.example.sh)}"
: "${CF_LEDGER:?set CF_LEDGER (path to your ledger.yaml)}"
KEYCHAIN="${CF_AUDIT_KEYCHAIN:-cf-audit-readonly}"

# macOS keychain read. Swap this line for your OS secret store when porting.
TOKEN=$(security find-generic-password -w -s "$KEYCHAIN" 2>/dev/null || true)
if [ -z "$TOKEN" ]; then
  MSG="cf-audit: read-only audit token not found in keychain ($KEYCHAIN). The audit is NOT running -- investigate now (do not silent-skip)."
  echo "$MSG" >&2
  if [ -n "${CF_NOTIFY_WEBHOOK:-}" ]; then
    curl -fsS -H 'Content-Type: application/json' \
      --data "$(printf '{"content": "%s"}' "$MSG")" "$CF_NOTIFY_WEBHOOK" >/dev/null 2>&1 || true
  fi
  exit 1
fi

ACCOUNT_ID="$CF_ACCOUNT_ID" TOKEN="$TOKEN" LEDGER="$CF_LEDGER" \
  NOTIFY_WEBHOOK="${CF_NOTIFY_WEBHOOK:-}" MINT_ROOT_NAME="${CF_MINT_ROOT_NAME:-svc:cf-mint-root}" \
  python3 "$DIR/cf-audit.py"
