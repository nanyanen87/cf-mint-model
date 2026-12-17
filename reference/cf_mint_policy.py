"""cf_mint_policy.py — shared constants and ephemeral-leaf recipe definitions
used by both cf-mint.py (the minter) and cf-mint-watch.py (the watcher).

No side effects: importing this module never calls an API or touches the
filesystem. cf-mint.py has a hyphen in its name so it cannot be imported;
this side-car module exists so the minter and the watcher share one source of truth.

If you change how a recipe builds its policy in cf-mint.py, you MUST update
EPHEMERAL_LEAF_RULES here too, or the watcher's check silently rots.

Account/zone ids are read from the environment (never hardcoded):
  CF_ACCOUNT_ID   required
  CF_ZONE_ID      required only for recipes that attach a custom domain
"""
import os
import re

ACCOUNT_ID = os.environ.get("CF_ACCOUNT_ID")
if not ACCOUNT_ID:
    raise SystemExit("CF_ACCOUNT_ID is not set (see reference/config.example.sh)")

ZONE_ID_DEFAULT = os.environ.get("CF_ZONE_ID", "")  # empty is fine unless a recipe needs it

# Verified Cloudflare permission-group ids. These are PUBLIC, account-independent
# constants (identical for every CF account); confirm with
#   GET /accounts/{id}/tokens/permission_groups
PG = {
    "r2_storage_write": "bf7481a1826f439697cb59a20b22293e",
    "r2_storage_read":  "b4992e1108244f5d8bfbd5744320c2e1",
    "d1_write":                 "09b2857d1c31407795e75e3fed8617a1",  # D1 Write (account)
    "workers_scripts_write":    "e086da7e2179491d91ee5f35b3ca210a",  # Workers Scripts Write (account)
    "workers_routes_write":     "28f4b596e7d643029c524985477ae49a",  # Workers Routes Write (zone)
    "dns_write":                "4755a26eedb94da69e1066d98aa820be",  # DNS Write (zone)
    "ssl_certs_write":          "c03055bc037c4ea9afb9a9f104b7b721",  # SSL and Certificates Write (zone)
    "zone_read":                "c8fed203ed3043cba015a93ad1616f1f",  # Zone Read (zone), read only
    "workers_ai_write":         "bacc64e0f6c34fc0883a1223f938a104",  # Workers AI Write (account): POST /ai/run/{model}
}

ACCOUNT_RESOURCE = f"com.cloudflare.api.account.{ACCOUNT_ID}"
ZONE_RESOURCE_DEFAULT = f"com.cloudflare.api.account.zone.{ZONE_ID_DEFAULT}"
# The `_default_` segment is R2's default jurisdiction. Buckets created in the EU
# or FedRAMP jurisdictions carry a different segment (e.g. `_eu_`), so adjust this
# regex (and the resource cf-mint.py writes) if you use a non-default jurisdiction.
R2_BUCKET_RESOURCE_RE = re.compile(
    r'^com\.cloudflare\.edge\.r2\.bucket\.' + re.escape(ACCOUNT_ID) + r'_default_[A-Za-z0-9_-]+$')

# The exact policy set each ephemeral recipe is allowed to mint. cf-mint-watch.py checks
# that a token's real policies match one of these EXACTLY (resource, effect and
# permission_groups all three). r2-write's mint name embeds the bucket names
# (mint:r2-<bucket...>:<ts>), so the watcher normalizes it back to the "r2" key.
EPHEMERAL_LEAF_RULES = {
    "r2": {
        "policies": [
            {"resource_regex": R2_BUCKET_RESOURCE_RE, "resource_value": "*",
             "permission_groups": frozenset({PG["r2_storage_write"], PG["r2_storage_read"]}),
             "effect": "allow"},
        ],
    },
    "worker-deploy": {
        "policies": [
            {"resource_exact": ACCOUNT_RESOURCE, "resource_value": "*",
             "permission_groups": frozenset({PG["workers_scripts_write"]}),
             "effect": "allow"},
        ],
    },
    "deploy-bootstrap": {
        "policies": [
            {"resource_exact": ACCOUNT_RESOURCE, "resource_value": "*",
             "permission_groups": frozenset({PG["d1_write"], PG["workers_scripts_write"], PG["r2_storage_write"]}),
             "effect": "allow"},
            {"resource_exact": ZONE_RESOURCE_DEFAULT, "resource_value": "*",
             "permission_groups": frozenset({PG["workers_routes_write"], PG["dns_write"],
                                             PG["ssl_certs_write"], PG["zone_read"]}),
             "effect": "allow"},
        ],
    },
    "ai-run": {
        "policies": [
            {"resource_exact": ACCOUNT_RESOURCE, "resource_value": "*",
             "permission_groups": frozenset({PG["workers_ai_write"]}),
             "effect": "allow"},
        ],
    },
}
