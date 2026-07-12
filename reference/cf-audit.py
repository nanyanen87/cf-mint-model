#!/usr/bin/env python3
"""cf-audit.py — the detection half of the mint model (invoked by cf-audit.sh).

Using EPHEMERAL_LEAF_RULES from cf_mint_policy.py, it verifies each `mint:` token
not just by name pattern but by TTL, IP restriction and its full policy set. It
reconciles the live token list against the ledger (layer 1) and scans the audit
log for structurally high-risk operations plus token-create actor verification
(layer 2). It stays silent when healthy; it alerts and exits non-zero on anomaly.

Environment: ACCOUNT_ID, TOKEN (read-only), LEDGER (ledger path),
NOTIFY_WEBHOOK (optional; JSON {"content": ...}), MINT_ROOT_NAME (optional).
"""
import datetime
import ipaddress
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cf_mint_policy import EPHEMERAL_LEAF_RULES  # noqa: E402

ACCOUNT_ID = os.environ["ACCOUNT_ID"]
TOKEN = os.environ["TOKEN"]
LEDGER = os.environ["LEDGER"]
NOTIFY_WEBHOOK = os.environ.get("NOTIFY_WEBHOOK", "")
API = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}"
MINT_ROOT_NAME = os.environ.get("MINT_ROOT_NAME", "svc:cf-mint-root")
MAX_LOG_PAGES = 20  # 25h @ per_page=100 = 2000 events. On reach, treat as not-fully-fetched.


def api_get(path, params):
    qs = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{API}{path}?{qs}",
                                 headers={"Authorization": f"Bearer {TOKEN}"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as e:
        return json.load(e)
    except Exception as e:
        return {"success": False, "errors": [{"message": str(e)}]}


def fetch_all_tokens():
    """Fetch the full token list across pages. On failure return (None, error) —
    never silently fail."""
    out = []
    page = 1
    while True:
        d = api_get("/tokens", {"per_page": 50, "page": page})
        if not d.get("success"):
            return None, d.get("errors")
        out.extend(d["result"])
        info = d.get("result_info") or {}
        if page >= info.get("total_pages", 1):
            break
        page += 1
    return out, None


def fetch_all_audit_logs(since, before):
    """Fetch audit logs v2 via cursor pagination. If MAX_LOG_PAGES is reached with
    a cursor still remaining, treat it as "not fully fetched" and fail (do not let
    a flood of events be used to slip past the audit — never silently truncate)."""
    out = []
    cursor = None
    for _ in range(MAX_LOG_PAGES):
        params = {"since": since, "before": before, "per_page": 100}
        if cursor:
            params["cursor"] = cursor
        d = api_get("/logs/audit", params)
        if not d.get("success"):
            return None, d.get("errors")
        out.extend(d.get("result", []))
        cursor = (d.get("result_info") or {}).get("cursor")
        if not cursor or not d.get("result"):
            return out, None
    return None, [{"message": f"audit logs exceeded {MAX_LOG_PAGES} pages "
                              f"(={MAX_LOG_PAGES * 100} events) and could not be fully fetched "
                              "(cursor remained). Shorten the window or investigate."}]


def parse_mint_name(name):
    """Parse `mint:<recipe>:<YYYYMMDDTHHMMSSZ>`; normalize r2-* to "r2"."""
    m = re.match(r'^mint:(.+):(\d{8}T\d{6}Z)$', name)
    if not m:
        return None
    recipe_raw, ts = m.group(1), m.group(2)
    try:
        datetime.datetime.strptime(ts, "%Y%m%dT%H%M%SZ")
    except ValueError:
        return None
    recipe = "r2" if recipe_raw.startswith("r2-") else recipe_raw
    return recipe, ts


def policy_matches_rule(policy, rule):
    if policy.get("effect") != rule["effect"]:
        return False
    resources = policy.get("resources", {})
    if "resource_exact" in rule:
        if set(resources.keys()) != {rule["resource_exact"]}:
            return False
        if resources.get(rule["resource_exact"]) != rule["resource_value"]:
            return False
    elif "resource_regex" in rule:
        if not resources:
            return False
        for key, val in resources.items():
            if val != rule["resource_value"] or not rule["resource_regex"].match(key):
                return False
    else:
        return False
    actual_pg = {pg.get("id") for pg in policy.get("permission_groups", [])}
    return actual_pg == rule["permission_groups"]


def validate_policies(actual_policies, rule_policies):
    """Verify a token's whole policy set matches the recipe exactly (resource,
    effect and permission_groups), order-independent, 1:1. Any surplus/shortfall
    is an anomaly."""
    if len(actual_policies) != len(rule_policies):
        return [f"policy count mismatch: actual={len(actual_policies)} expected={len(rule_policies)}"]
    remaining = list(rule_policies)
    for policy in actual_policies:
        idx = next((i for i, r in enumerate(remaining) if policy_matches_rule(policy, r)), None)
        if idx is None:
            return [f"policy matches no recipe definition: {json.dumps(policy, ensure_ascii=False)[:200]}"]
        remaining.pop(idx)
    return []


def validate_mint_token(t, rules):
    """Validate one mint: token against the convention (name form, TTL, IP pin,
    full policy set). Return a list of reason strings (empty = valid)."""
    problems = []
    parsed = parse_mint_name(t.get("name", ""))
    if not parsed:
        return [f"name does not match `mint:<recipe>:<YYYYMMDDTHHMMSSZ>`: {t.get('name')}"]
    recipe, _ts = parsed
    if recipe not in rules:
        return [f"unknown recipe `{recipe}` (not in cf_mint_policy.EPHEMERAL_LEAF_RULES)"]

    not_before = t.get("not_before")
    expires_on = t.get("expires_on")
    if not not_before or not expires_on:
        problems.append("missing not_before/expires_on (required for ephemeral leaves)")
    else:
        try:
            nb = datetime.datetime.strptime(not_before, "%Y-%m-%dT%H:%M:%SZ")
            ex = datetime.datetime.strptime(expires_on, "%Y-%m-%dT%H:%M:%SZ")
            if ex - nb > datetime.timedelta(hours=1):
                problems.append(f"TTL exceeds the convention (<=1h): {ex - nb}")
        except ValueError:
            problems.append(f"bad not_before/expires_on format: {not_before} / {expires_on}")

    cond = t.get("condition") or {}
    # CF's condition key is asymmetric between write and read: cf-mint.py writes the
    # dotted "request.ip" (per the token-create API schema), but every read path —
    # GET /tokens and the create response — returns the underscored "request_ip"
    # (verified against live responses 2026-07-13). Read both so a serializer change
    # can't cause false positives; if neither is present, ips=[] still flags (fail-closed).
    ips = (((cond.get("request_ip") or cond.get("request.ip")) or {}).get("in")) or []
    if len(ips) != 1:
        problems.append(f"IP pin should be exactly 1 egress IP but is {len(ips)}: {ips}")
    else:
        try:
            net = ipaddress.ip_network(ips[0], strict=True)
            if net.version != 4 or net.prefixlen != 32:
                problems.append(f"IP pin is not a single IPv4 /32: {ips[0]}")
        except ValueError:
            problems.append(f"malformed IP pin: {ips[0]}")

    problems += validate_policies(t.get("policies", []), rules[recipe]["policies"])
    return problems


def audit_tokens(tokens, ledger_path, rules):
    allowed = set()
    with open(ledger_path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r'^([a-z]+:[A-Za-z0-9._:-]+):\s*$', line)
            if m:
                allowed.add(m.group(1))

    unknown = []
    bad_mint = []
    for t in tokens:
        name = t.get("name", "")
        if name in allowed:
            continue
        if name.startswith("mint:"):
            problems = validate_mint_token(t, rules)
            if problems:
                bad_mint.append(f"{name} (id={t.get('id', '')[:8]}): " + "; ".join(problems))
            continue
        unknown.append(f"{name} (status={t.get('status')}, id={t.get('id', '')[:8]})")

    alerts = []
    if unknown:
        alerts.append("**account token not in ledger**\n" + "\n".join(f"- {u}" for u in unknown))
    if bad_mint:
        alerts.append("**convention-violating mint: leaf (forged or misconfigured?)**\n"
                      + "\n".join(f"- {b}" for b in bad_mint))
    return alerts


def find_mint_root_id(tokens):
    matches = [t for t in tokens if t.get("name") == MINT_ROOT_NAME]
    if len(matches) == 0:
        return None, f"mint root ({MINT_ROOT_NAME}) not found in the token list"
    if len(matches) > 1:
        return None, f"{len(matches)} tokens named {MINT_ROOT_NAME} (duplicate name; investigate)"
    return matches[0]["id"], None


RISK = ("member", "ownership", "owner", "role", "billing", "two_factor", "2fa", "password", "invite")


def audit_logs(logs, mint_root_id):
    """If mint_root_id is None (root missing/duplicate), do not skip token-create
    verification — report every token-create event unconditionally (fail-closed)."""
    alerts = []
    risk_hits = []
    bad_token_creates = []
    for e in logs:
        act = e.get("action") or {}
        res = e.get("resource") or {}
        actor = e.get("actor") or {}
        desc = (act.get("description") or "")
        rtype = (res.get("type") or "").lower()
        product = (res.get("product") or "").lower()
        hay = (desc + " " + rtype).lower()

        if product == "tokens" and act.get("type") == "create":
            # In live Audit Logs v2 responses the acting token is nested: actor.token
            # = {id, name} (verified 2026-07-13). The API docs describe a flat
            # actor.token_id / actor.token_name, but that does not match reality —
            # re-verify against a live /logs/audit response before changing this read.
            actor_token = actor.get("token") or {}
            actor_token_id = actor_token.get("id")
            if mint_root_id is None or actor_token_id != mint_root_id:
                who = actor.get("email") or actor_token.get("name") or actor.get("type") or "?"
                bad_token_creates.append(
                    f"- {act.get('time', '')[:19]} actor={who}(token_id={actor_token_id}): "
                    f"token created by something other than the mint root")
            continue

        if any(k in hay for k in RISK):
            who = actor.get("email") or actor.get("type") or "?"
            ip = actor.get("ip_address", "")
            when = (act.get("time") or "")[:16]
            risk_hits.append(f"- {when} {who}({ip}): {act.get('type', '')} {res.get('type', '')} — {desc[:60]}")

    if risk_hits:
        alerts.append("**structurally high-risk operations (audit log v2)**\n" + "\n".join(risk_hits[:15]))
    if bad_token_creates:
        alerts.append("**token created by something other than the mint root**\n"
                      + "\n".join(bad_token_creates[:15]))
    return alerts


def notify(msg):
    print(msg)
    if not NOTIFY_WEBHOOK:
        return
    try:
        req = urllib.request.Request(
            NOTIFY_WEBHOOK, data=json.dumps({"content": msg}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=30)
    except Exception as e:
        print("webhook notify failed:", e)


def main():
    tokens, err = fetch_all_tokens()
    if tokens is None:
        notify(f"cf-audit: token list API failed; the audit did NOT run: {err}")
        sys.exit(2)

    now = datetime.datetime.now(datetime.timezone.utc)
    since = (now - datetime.timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
    before = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    logs, log_err = fetch_all_audit_logs(since, before)
    if logs is None:
        notify(f"cf-audit: audit log API failed/incomplete; layer-2 checks did NOT run: {log_err}")
        sys.exit(2)

    mint_root_id, root_err = find_mint_root_id(tokens)

    alerts = audit_tokens(tokens, LEDGER, EPHEMERAL_LEAF_RULES)
    if root_err:
        alerts.append(f"**mint root not identified (token-create check is fail-closed: all flagged)**\n- {root_err}")
    alerts += audit_logs(logs, mint_root_id)

    if alerts:
        msg = "**CF audit: anomaly detected**\n\n" + "\n\n".join(alerts) + \
              "\n\nIf unexpected, act now (revoke/escalate). If legitimate, add to the ledger " \
              "or revise the recipe definition."
        notify(msg)
        sys.exit(1)

    print(f"cf-audit: OK ({len(tokens)} tokens, {len(logs)} audit events, no anomalies)")


if __name__ == "__main__":
    main()
