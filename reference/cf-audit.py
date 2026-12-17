#!/usr/bin/env python3
"""cf-audit.py — the ledger reconcile and the account high-risk scan (invoked by cf-audit.sh).

Layer 1: reconcile the live token list against the ledger. A token that is not a
ledger logical id is reported, unless its name starts with `mint:`.
Layer 2: scan the audit log for structurally high-risk account operations
(member, role, ownership, billing, 2FA ...).

Tokens the mint creates (name starts with `mint:`) have nothing to do with the
ledger, so they are not looked at here. Every token creation, update and deletion
is posted by cf-mint-watch.py (a token created under a forged `mint:` name still
shows up there as a creation). It stays silent when healthy; it alerts and exits
non-zero on anomaly.

Environment: ACCOUNT_ID, TOKEN (read-only), LEDGER (ledger path),
NOTIFY_WEBHOOK (optional; JSON {"content": ...}).
"""
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

ACCOUNT_ID = os.environ["ACCOUNT_ID"]
TOKEN = os.environ["TOKEN"]
LEDGER = os.environ["LEDGER"]
NOTIFY_WEBHOOK = os.environ.get("NOTIFY_WEBHOOK", "")
API = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}"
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


def audit_tokens(tokens, ledger_path):
    allowed = set()
    with open(ledger_path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r'^([a-z]+:[A-Za-z0-9._:-]+):\s*$', line)
            if m:
                allowed.add(m.group(1))

    unknown = []
    for t in tokens:
        name = t.get("name", "")
        if name in allowed or name.startswith("mint:"):
            continue
        unknown.append(f"{name} (status={t.get('status')}, id={t.get('id', '')[:8]})")

    alerts = []
    if unknown:
        alerts.append("**account token not in ledger**\n" + "\n".join(f"- {u}" for u in unknown))
    return alerts


RISK = ("member", "ownership", "owner", "role", "billing", "two_factor", "2fa", "password", "invite")


def audit_logs(logs):
    alerts = []
    risk_hits = []
    for e in logs:
        act = e.get("action") or {}
        res = e.get("resource") or {}
        actor = e.get("actor") or {}
        desc = (act.get("description") or "")
        rtype = (res.get("type") or "").lower()
        product = (res.get("product") or "").lower()
        hay = (desc + " " + rtype).lower()

        if product == "tokens":
            continue  # token events are posted by cf-mint-watch.py

        if any(k in hay for k in RISK):
            who = actor.get("email") or actor.get("type") or "?"
            ip = actor.get("ip_address", "")
            when = (act.get("time") or "")[:16]
            risk_hits.append(f"- {when} {who}({ip}): {act.get('type', '')} {res.get('type', '')} — {desc[:60]}")

    if risk_hits:
        alerts.append("**structurally high-risk operations (audit log v2)**\n" + "\n".join(risk_hits[:15]))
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

    alerts = audit_tokens(tokens, LEDGER)
    alerts += audit_logs(logs)

    if alerts:
        msg = "**CF audit: anomaly detected**\n\n" + "\n\n".join(alerts) + \
              "\n\nIf unexpected, act now (revoke/escalate). If legitimate, add it to the ledger."
        notify(msg)
        sys.exit(1)

    print(f"cf-audit: OK ({len(tokens)} tokens, {len(logs)} audit events, no anomalies)")


if __name__ == "__main__":
    main()
