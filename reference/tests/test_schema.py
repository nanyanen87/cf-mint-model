#!/usr/bin/env python3
"""Minimal self-test guarding against schema drift in the shapes cf-audit.py parses.

Run: python3 reference/tests/test_schema.py   (plain asserts; no pytest needed)

Why this exists: the detector reads specific keys out of live Cloudflare JSON --
the token list's condition["request.ip"], and the FLAT actor.token_id / actor.token_name
of Audit Logs v2. If CF changes those shapes, or a refactor regresses a key, the
detector would silently fail-open (parse nothing, flag nothing). These fixtures pin
the shapes and assert the parse/validation logic actually fires on them.
"""
import copy
import importlib.util
import json
import os
import sys
import tempfile

TEST_ACCOUNT_ID = "0123456789abcdef0123456789abcdef"
ROOT_ID = "root00000000000000000000000000cc"
HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.dirname(HERE)

# cf_mint_policy and cf-audit read these at import time; set before importing.
os.environ.setdefault("CF_ACCOUNT_ID", TEST_ACCOUNT_ID)
os.environ.setdefault("ACCOUNT_ID", TEST_ACCOUNT_ID)
os.environ.setdefault("TOKEN", "test-token")
os.environ.setdefault("LEDGER", os.path.join(HERE, "fixtures", "unused"))

sys.path.insert(0, REF)  # so cf-audit.py can import cf_mint_policy
_spec = importlib.util.spec_from_file_location("cf_audit", os.path.join(REF, "cf-audit.py"))
cf_audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cf_audit)
from cf_mint_policy import EPHEMERAL_LEAF_RULES  # noqa: E402


# Fixtures keep no IP-shaped literals on disk (so a public-repo leak-lint that
# flags any IPv4 form stays clean); the placeholders are substituted at load time
# with RFC 5737 documentation addresses (reserved for examples).
_IP_SUBS = {
    "__EGRESS_IP__": ".".join(map(str, (203, 0, 113, 7))),    # RFC 5737 TEST-NET-3
    "__EGRESS_IP2__": ".".join(map(str, (198, 51, 100, 9))),  # RFC 5737 TEST-NET-2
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
    leaf = next(t for t in tokens if t["name"].startswith("mint:r2-"))

    # 1) name convention parses to the normalized recipe key
    parsed = cf_audit.parse_mint_name(leaf["name"])
    assert parsed and parsed[0] == "r2", parsed

    # 2) a well-formed leaf validates clean -- exercises the condition["request.ip"]
    #    read (S1), the TTL<=1h check, the IPv4 /32 pin, and the exact policy match.
    problems = cf_audit.validate_mint_token(leaf, EPHEMERAL_LEAF_RULES)
    assert problems == [], f"valid leaf unexpectedly flagged: {problems}"

    # 2b) S1 regression guard: the pre-fix underscored key must NOT satisfy the IP check.
    stale = copy.deepcopy(leaf)
    stale["condition"] = {"request_ip": stale["condition"]["request.ip"]}
    stale_problems = cf_audit.validate_mint_token(stale, EPHEMERAL_LEAF_RULES)
    assert any("IP pin" in p for p in stale_problems), \
        f"detector no longer requires condition['request.ip']: {stale_problems}"

    # 3) token-create actor verification against the flat Audit Logs v2 shape (S2).
    create_root = [e for e in logs if e["resource"].get("product") == "tokens"
                   and e["actor"].get("token_id") == ROOT_ID]
    create_other = [e for e in logs if e["resource"].get("product") == "tokens"
                    and e["actor"].get("token_id") != ROOT_ID]
    assert create_root and create_other, "fixtures must cover both create actors"

    assert cf_audit.audit_logs(create_root, ROOT_ID) == [], \
        "root-minted token-create should not be flagged (flat token_id read broken?)"
    other_alerts = cf_audit.audit_logs(create_other, ROOT_ID)
    assert any("mint root" in a for a in other_alerts), \
        f"non-root token-create not flagged: {other_alerts}"

    # 4) a structurally high-risk op (member add) is flagged.
    members = [e for e in logs if e["resource"].get("product") == "members"]
    risk_alerts = cf_audit.audit_logs(members, ROOT_ID)
    assert any("high-risk" in a for a in risk_alerts), f"risk op not flagged: {risk_alerts}"

    # 5) end-to-end reconcile: the leaf validates clean; an unknown standing token
    #    (not in the ledger, not a mint: leaf) is flagged.
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as lf:
        lf.write("svc:cf-mint-root:\nsvc:cf-audit-readonly:\n")
        ledger_path = lf.name
    try:
        alerts = cf_audit.audit_tokens(tokens, ledger_path, EPHEMERAL_LEAF_RULES)
        assert any("not in ledger" in a for a in alerts), f"unknown token not flagged: {alerts}"
        assert not any("convention-violating" in a for a in alerts), \
            f"valid leaf wrongly flagged as violating: {alerts}"
    finally:
        os.unlink(ledger_path)

    print("test_schema: OK")


if __name__ == "__main__":
    main()
