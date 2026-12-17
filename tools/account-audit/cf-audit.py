#!/usr/bin/env python3
"""cf-audit.py — a daily account check (invoked by cf-audit.sh). A separate tool;
not part of the mint model.

It does two unrelated things with one read-only token:

1. Ledger reconcile. The ledger is the list of long-lived tokens. Every token in
   the account's token list that lives longer than 1h (or has no expiry) must be
   a ledger logical id; one that is not is reported. The name of a token is not
   looked at: what makes a token long-lived is its expiry, not what it is called.
2. Audit-log keyword filter. It lists the last 25h of audit-log events whose
   description or resource type contains one of a few words (member, role, owner,
   billing, 2FA ...). It does not judge them. It is the same as opening the audit
   log in the dashboard and filtering by those words, done once a day; whether a
   listed event was legitimate can only be told by whoever knows what work was
   being done.

It is silent when there is nothing to report; otherwise it posts and exits
non-zero.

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
SHORT_LIVED_MAX = datetime.timedelta(hours=1)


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


def parse_ts(s):
    try:
        return datetime.datetime.fromisoformat((s or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def clean(v, limit=120):
    """Make a provider-supplied string safe to put in a posted message (a token
    name is chosen by whoever creates the token)."""
    v = "".join(c if c.isprintable() else " " for c in str(v))
    v = v.replace("`", "'").replace("@", "(at)")
    return v[:limit] + ("..." if len(v) > limit else "")


def lifetime_note(t):
    """None if the token expires within 1h of its start (short-lived: not the
    ledger's business). Otherwise a note on how long it lives."""
    if not t.get("expires_on"):
        return "no expiry"
    start = parse_ts(t.get("not_before") or t.get("issued_on"))
    end = parse_ts(t.get("expires_on"))
    if not start or not end:
        return "unreadable expiry"
    if end - start > SHORT_LIVED_MAX:
        return f"expires {clean(t.get('expires_on'), 30)}"
    return None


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
        if name in allowed:
            continue
        note = lifetime_note(t)
        if note is None:
            continue
        unknown.append(f"{clean(name)} (status={clean(t.get('status'), 30)}, "
                       f"id={clean(t.get('id', ''), 8)[:8]}, {note})")

    alerts = []
    if unknown:
        alerts.append("**long-lived token not in the ledger**\n" + "\n".join(f"- {u}" for u in unknown))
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
        hay = (desc + " " + rtype).lower()

        if any(k in hay for k in RISK):
            who = clean(actor.get("email") or actor.get("type") or "?")
            ip = clean(actor.get("ip_address", ""), 50)
            when = clean(act.get("time") or "", 16)[:16]
            risk_hits.append(f"- {when} {who}({ip}): {clean(act.get('type', ''), 30)} "
                             f"{clean(res.get('type', ''), 30)} — {clean(desc, 60)}")

    if risk_hits:
        alerts.append("**audit-log events matching the keyword filter (not judged)**\n" + "\n".join(risk_hits[:15]))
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
        notify(f"cf-audit: audit log API failed/incomplete; the keyword filter did NOT run: {log_err}")
        sys.exit(2)

    alerts = audit_tokens(tokens, LEDGER)
    alerts += audit_logs(logs)

    if alerts:
        msg = "**cf-audit**\n\n" + "\n\n".join(alerts)
        notify(msg)
        sys.exit(1)

    print(f"cf-audit: OK ({len(tokens)} tokens, {len(logs)} audit events, nothing to report)")


if __name__ == "__main__":
    main()
