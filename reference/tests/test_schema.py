#!/usr/bin/env python3
"""Self-test for cf-audit.py: pins the Cloudflare JSON shapes the ledger reconcile
and the high-risk scan parse.

Run: python3 reference/tests/test_schema.py   (plain asserts; no pytest needed)

The fixtures pin the shapes of GET /tokens and /logs/audit verified against live
responses on 2026-07-13, and assert the reconcile and the high-risk scan actually
fire on them. The check of mint tokens against the recipes is tested in
test_cf_mint_watch.py.
"""
import importlib.util
import json
import os
import tempfile

TEST_ACCOUNT_ID = "0123456789abcdef0123456789abcdef"
HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.dirname(HERE)

# cf-audit.py reads these at import time; set before importing.
os.environ.setdefault("ACCOUNT_ID", TEST_ACCOUNT_ID)
os.environ.setdefault("TOKEN", "test-token")
os.environ.setdefault("LEDGER", os.path.join(HERE, "fixtures", "unused"))

_spec = importlib.util.spec_from_file_location("cf_audit", os.path.join(REF, "cf-audit.py"))
cf_audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cf_audit)


# Fixtures keep no IP-shaped literals on disk (so a public-repo leak-lint that
# flags any IPv4 form stays clean); the placeholders are substituted at load time
# with RFC 5737 documentation addresses (reserved for examples).
_IP_SUBS = {
    "__EGRESS_IP__": ".".join(map(str, (203, 0, 113, 7))),    # RFC 5737 TEST-NET-3
    "__EGRESS_IP2__": ".".join(map(str, (198, 51, 100, 9))),  # RFC 5737 TEST-NET-2
    # likewise no email-shaped literals on disk (example.com is reserved, RFC 2606)
    "__USER_EMAIL__": "someone" + "@" + "example.com",
    "__OWNER_EMAIL__": "owner" + "@" + "example.com",
}


def load(name):
    with open(os.path.join(HERE, "fixtures", name), encoding="utf-8") as f:
        text = f.read()
    for placeholder, ip in _IP_SUBS.items():
        text = text.replace(placeholder, ip)
    return json.loads(text)


def main():
    tokens = load("token-list.json")
    logs = load("audit-log.json")

    # 1) a structurally high-risk op (member add) is flagged.
    members = [e for e in logs if e["resource"].get("product") == "members"]
    risk_alerts = cf_audit.audit_logs(members)
    assert any("high-risk" in a for a in risk_alerts), f"risk op not flagged: {risk_alerts}"

    # 2) token events are not looked at here (cf-mint-watch.py posts them).
    token_events = [e for e in logs if e["resource"].get("product") == "tokens"]
    assert token_events and cf_audit.audit_logs(token_events) == []

    # 3) reconcile: a mint token (name starts with mint:) is skipped; a standing
    #    token that is not in the ledger is flagged.
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as lf:
        lf.write("svc:cf-mint-root:\nsvc:cf-audit-readonly:\n")
        ledger_path = lf.name
    try:
        alerts = cf_audit.audit_tokens(tokens, ledger_path)
        assert any("rogue-standing-token" in a for a in alerts), f"unknown token not flagged: {alerts}"
        assert any("svc:some-forgotten-token" in a for a in alerts), f"unregistered svc token not flagged: {alerts}"
        assert not any("mint:" in a for a in alerts), f"mint token leaked into the reconcile: {alerts}"
    finally:
        os.unlink(ledger_path)

    print("test_schema: OK")


if __name__ == "__main__":
    main()
