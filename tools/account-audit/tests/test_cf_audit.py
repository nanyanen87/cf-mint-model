#!/usr/bin/env python3
"""Self-test for cf-audit.py (offline; plain asserts, no pytest needed).

Run: python3 tools/account-audit/tests/test_cf_audit.py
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

    # 1) the keyword filter lists an event whose type contains a listed word
    #    (member added), and nothing else.
    alerts = cf_audit.audit_logs(logs)
    assert len(alerts) == 1 and "Member added" in alerts[0], alerts
    assert alerts[0].count("\n") == 1, alerts

    # 2) reconcile: a token that lives longer than 1h (or has no expiry) and is
    #    not a ledger logical id is reported, whatever its name. A token that
    #    expires within 1h of its start is not.
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as lf:
        lf.write("svc:in-the-ledger:\n")
        ledger_path = lf.name
    try:
        (alert,) = cf_audit.audit_tokens(tokens, ledger_path)
        assert "svc:in-the-ledger" not in alert, alert
        assert "svc:some-forgotten-token" in alert and "no expiry" in alert, alert
        assert "short-lived-any-name" not in alert, alert
        assert "mint:r2-example-data:20260713T020000Z" in alert, alert   # a name is not a pass
        assert "issued-on-only" in alert, alert                          # start falls back to issued_on

        # a name cannot add lines to the message or mention anyone
        evil = [{"id": "e" * 32, "name": "x\n- fake line @" + "everyone", "status": "active"}]
        (alert,) = cf_audit.audit_tokens(evil, ledger_path)
        assert len(alert.split("\n")) == 2 and "@" not in alert, alert
    finally:
        os.unlink(ledger_path)

    print("test_cf_audit: OK")


if __name__ == "__main__":
    main()
