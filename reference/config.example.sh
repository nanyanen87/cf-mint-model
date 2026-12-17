# cf-mint-model — configuration template.
#
# Copy this file to `config.local.sh`, fill in the values, and `source config.local.sh`
# before running cf-mint.py, cf-mint-watch.sh or cf-audit.sh. `config.local.sh` is gitignored.
#
# Every value below is read from the environment by both the Python and shell scripts,
# so there are no account identifiers hardcoded anywhere in this repo.

# --- Required ---------------------------------------------------------------

# Your Cloudflare account id (Dashboard -> account home -> "Account ID").
export CF_ACCOUNT_ID=""

# Path to your ledger file (see ../examples/ledger-sample.yaml for the schema).
export CF_LEDGER="./ledger.yaml"

# --- Recipe-specific --------------------------------------------------------

# Default zone id for recipes that attach a custom domain (deploy-bootstrap).
# Leave empty if you never use those recipes.
export CF_ZONE_ID=""

# --- Secret storage ---------------------------------------------------------
# This reference implementation reads the two long-lived tokens from the macOS
# login keychain via `security find-generic-password`. To port to another OS,
# replace the `mint_root()` / `security ...` calls (see README "What this is NOT").

export CF_MINT_ROOT_KEYCHAIN="cf-mint-root"     # scope: API Tokens:Edit only
export CF_AUDIT_KEYCHAIN="cf-audit-readonly"    # scope: read-only (token list + audit log)

# --- Notifications (optional) ----------------------------------------------
# Webhook for the watcher's stream and the audit's alerts. Any endpoint that accepts a JSON body of the shape
# {"content": "..."} works (Discord and Slack-compatible incoming webhooks do).
# cf-audit.sh prints to stdout only when this is empty; cf-mint-watch.sh needs it
# unless DRY_RUN=1.
export CF_NOTIFY_WEBHOOK=""

# Token id of the mint root (the 32-hex id, not the name). The watcher decides
# "was this created by the mint root?" by this id. Update it when the root is
# re-issued. It is an identifier, not a secret, but it is yours: keep it in
# config.local.sh.
export CF_MINT_ROOT_ID=""

# Where the watcher keeps what it has already posted.
export CF_MINT_WATCH_STATE="./.cf-mint-watch.state"
