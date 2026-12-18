#!/usr/bin/env python3
"""Self-test for cf-mint-watch.py: pins the shape of the audit log's token events
and the messages the watcher produces.

Run: python3 reference/tests/test_cf_mint_watch.py   (plain asserts; no pytest needed)

Fixtures:
- token-list.json: the shape of GET /tokens (measured 2026-07-13). Used as the
  re-read token.
- audit-token-events.json: the shape of token events in /logs/audit (measured
  2026-12-15), with the values replaced. As measured, the creation record's
  policies carry no `resources` — the record alone does not say what the token
  can reach.

Caution: CF's docs and write schemas do NOT match the read responses. The
token-create API takes the dotted condition key ("request.ip") but every read path
returns the underscored "request_ip"; the audit-logs doc describes a flat
actor.token_id but the live response nests it under actor.token. Trust live
responses over docs here.
"""
import copy
import datetime
import importlib.util
import json
import os
import sys

TEST_ACCOUNT_ID = "0123456789abcdef0123456789abcdef"
ROOT_ID = "root00000000000000000000000000cc"
NOW = datetime.datetime(2026, 7, 13, 0, 18, tzinfo=datetime.timezone.utc)  # 42 min before the leaf expires (01:00)
HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.dirname(HERE)

os.environ.setdefault("CF_ACCOUNT_ID", TEST_ACCOUNT_ID)  # cf_mint_policy reads it at import time

_spec = importlib.util.spec_from_file_location("cf_mint_watch", os.path.join(REF, "cf-mint-watch.py"))
w = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(w)
from cf_mint_policy import EPHEMERAL_LEAF_RULES  # noqa: E402 (cf-mint-watch puts reference/ on sys.path)

# No IP- or email-shaped literals on disk (so a public-repo leak-lint stays clean);
# substituted at load time with RFC 5737 addresses and RFC 2606 example.com.
EGRESS_IP = ".".join(map(str, (203, 0, 113, 7)))
EGRESS_IP2 = ".".join(map(str, (198, 51, 100, 9)))
USER_EMAIL = "someone" + "@" + "example.com"
_IP_SUBS = {
    "__USER_EMAIL__": USER_EMAIL,
    "__OWNER_EMAIL__": "owner" + "@" + "example.com",
    "__EGRESS_IP2__": EGRESS_IP2,
    "__EGRESS_IP__": EGRESS_IP,
}


def load(name):
    with open(os.path.join(HERE, "fixtures", name), encoding="utf-8") as f:
        text = f.read()
    for placeholder, ip in _IP_SUBS.items():
        text = text.replace(placeholder, ip)
    return json.loads(text)


def main():
    tokens = load("token-list.json")
    events = {e["id"]: e for e in load("audit-token-events.json")}
    leaf = next(t for t in tokens if t["name"].startswith("mint:r2-"))
    by_id = {t["id"]: t for t in tokens}

    def fetch(tid):
        return by_id.get(tid)

    # 1) the name parses to the normalized recipe key
    parsed = w.parse_mint_name(leaf["name"])
    assert parsed and parsed[0] == "r2", parsed

    # 2) a token made as the recipe says has no problems (condition["request_ip"]
    #    read, lifetime <= 1h, IPv4 /32, exact policy match)
    assert w.validate_mint_token(leaf, EPHEMERAL_LEAF_RULES) == []

    # 2b) the dotted key ("request.ip") reads too
    dotted = copy.deepcopy(leaf)
    dotted["condition"] = {"request.ip": dotted["condition"]["request_ip"]}
    assert w.validate_mint_token(dotted, EPHEMERAL_LEAF_RULES) == []

    # 2c) a token with no IP restriction is always flagged
    naked = copy.deepcopy(leaf)
    del naked["condition"]
    assert "no source-IP restriction" in w.validate_mint_token(naked, EPHEMERAL_LEAF_RULES)

    # 2d) a token whose resources differ from the recipe (= widened reach) is flagged
    wide = copy.deepcopy(leaf)
    wide["policies"][0]["resources"] = {"com.cloudflare.api.account.*": "*"}
    assert w.validate_mint_token(wide, EPHEMERAL_LEAF_RULES) == ["resources differ from the recipe"]

    # 2e) a permission surplus and shortfall are reported separately
    more = copy.deepcopy(leaf)
    more["policies"][0]["permission_groups"] = [{"id": "e086da7e2179491d91ee5f35b3ca210a", "name": "Workers Scripts Write"},
                                                {"id": "bf7481a1826f439697cb59a20b22293e", "name": "Workers R2 Storage Write"}]
    probs = w.validate_mint_token(more, EPHEMERAL_LEAF_RULES)
    assert probs and "extra: Workers Scripts Write" in probs[0] and "missing: r2_storage_read" in probs[0], probs

    # 2f) a lifetime over 1h is reported with its length
    long_ = copy.deepcopy(leaf)
    long_["expires_on"] = "2026-07-14T00:00:00Z"
    assert "lifetime exceeds 1h (1d)" in w.validate_mint_token(long_, EPHEMERAL_LEAF_RULES)

    # 3) reads (view) are not watched; every other token event is
    assert not w.is_watched(events["ev-view"])
    for k in ("ev-root-create", "ev-other-create", "ev-update", "ev-root-create-gone"):
        assert w.is_watched(events[k]), k

    # 4) created by the mint root, re-read token matches the recipe -> OK
    text, ok = w.judge(events["ev-root-create"], ROOT_ID, fetch, now=NOW)
    assert ok and text.startswith("OK  create"), text
    #    an OK message is the name and the permissions only: one line per
    #    permission saying what it can do, by weight, heaviest first
    assert text.split("\n")[1:] == [w.YELLOW + " can write to and delete from bucket example-data",
                                    w.GREEN + " can read bucket example-data"], text
    assert "expiry" not in text and "source IP" not in text and "state" not in text and "by:" not in text, text

    # 4b) a CHECK message carries the actual expiry, source IP and state; past the
    #     expiry it says expired
    later = NOW + datetime.timedelta(hours=2)
    text, _ = w.judge(events["ev-update"], ROOT_ID, fetch, now=later)
    assert "expiry: 1h" in text and "source IP: " in text and "state: expired" in text, text
    text, _ = w.judge(events["ev-update"], ROOT_ID, fetch, now=NOW)
    assert "state: active, 42m left" in text, text

    # 4c) the created token's source IP is checked against the mint root's own
    #     restriction: inside -> OK; outside, no restriction, unreadable -> CHECK
    leaf_ip = w.condition_ips(leaf)[0]
    _, ok = w.judge(events["ev-root-create"], ROOT_ID, fetch, now=NOW, root_ips=[leaf_ip])
    assert ok
    for root_ips, why in (([EGRESS_IP2 + "/32"], "outside the mint root's restriction"),
                          ([], "the mint root has no source-IP restriction"),
                          (None, "could not read the mint root")):
        text, ok = w.judge(events["ev-root-create"], ROOT_ID, fetch, now=NOW, root_ips=root_ips)
        assert not ok and why in text and "source IP: " in text, (root_ips, text)

    # 4d) weight: a permission not in the table is red and shown by name; a write
    #     that is not narrowed to a bucket is red; one outside the recipe is tagged
    odd = copy.deepcopy(leaf)
    odd["policies"][0]["permission_groups"].append({"id": "f" * 32, "name": "Brand New Write"})
    lines = w.permission_lines(odd, expected_pg={pg["id"] for pg in leaf["policies"][0]["permission_groups"]})
    assert lines[0] == w.RED + " unknown permission: Brand New Write (not in the recipe)", lines
    assert w.permission_lines(wide)[0] == w.RED + " can write to and delete from every bucket", w.permission_lines(wide)
    #     Worker deploy is yellow (every deploy key carries it)
    assert w.PERMISSIONS["workers_scripts_write"][0] == w.YELLOW

    # 5) created by something other than the mint root -> CHECK
    text, ok = w.judge(events["ev-other-create"], ROOT_ID, fetch, now=NOW)
    assert not ok and "reason: created by something other than the mint root" in text, text
    assert "user someone(at)example.com" in text and "state: active, no expiry" in text, text

    # 5b) if the actor switched to the docs' flat shape, the id cannot be read and
    #     the event is flagged (never silently trusted)
    flat = copy.deepcopy(events["ev-root-create"])
    flat["actor"] = {"type": "account", "token_id": ROOT_ID, "token_name": "svc:cf-mint-root"}
    _, ok = w.judge(flat, ROOT_ID, fetch, now=NOW)
    assert not ok, "flat-shape actor was accepted as the mint root"

    # 6) an update -> CHECK. The record's bodies (request/response) are not shown
    text, ok = w.judge(events["ev-update"], ROOT_ID, fetch, now=NOW)
    assert not ok and "CHECK  update" in text and "the mint does not update" in text, text
    assert "`mint:r2-example-data:20260713T000000Z`" in text, "the re-read token's name is missing"
    assert "SECRET" not in text, "the update record's body leaked into the message"

    # 7) the token cannot be re-read -> CHECK (the record alone does not give the
    #    resources, so it is not silently OK)
    text, ok = w.judge(events["ev-root-create-gone"], ROOT_ID, fetch, now=NOW)
    assert not ok and "could not re-read" in text and "state: could not re-read; possibly deleted" in text, text

    # 8) with IP masking, no IP appears in the message
    text, _ = w.judge(events["ev-update"], ROOT_ID, fetch, now=NOW)
    assert EGRESS_IP in text, text
    text, _ = w.judge(events["ev-update"], ROOT_ID, fetch, mask_ip=True, now=NOW)
    assert EGRESS_IP not in text and "source IP: masked" in text, text

    # 9) a token name cannot add lines, close the code span, or mention anyone
    evil = copy.deepcopy(events["ev-other-create"])
    evil["resource"]["response"]["name"] = "x`\nOK  create  `mint:fake:20260713T000000Z` @" + "everyone"
    text, ok = w.judge(evil, ROOT_ID, lambda tid: None, now=NOW)
    assert not ok and text.startswith("CHECK  create"), text
    assert not any(line.startswith("OK") for line in text.split("\n")), text
    assert "@" not in text and text.split("\n")[0].count("`") == 2, text

    # 10) while the record cannot be read, the failure is posted on entering that
    #     state and again every hour, not once
    assert w.failure_post_due({}, NOW)
    posted = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert not w.failure_post_due({"fail_posted_at": posted}, NOW + datetime.timedelta(minutes=59))
    assert w.failure_post_due({"fail_posted_at": posted}, NOW + datetime.timedelta(minutes=60))

    # 11) the watcher asks the audit log for token events only, and the local
    #     check agrees with what it asks for
    asked = []

    def fake_get(account_id, token, path, params=None):
        asked.append(dict(params))
        return {"success": True, "result": list(events.values()), "result_info": {}}

    real_get, w.api_get = w.api_get, fake_get
    try:
        got, err = w.fetch_events("acc", "tok", "2026-07-12T00:00:00Z", "2026-07-13T00:00:00Z")
    finally:
        w.api_get = real_get
    assert err is None and len(got) == len(events), err
    assert asked[0]["resource_product"] == "tokens" and asked[0]["action_type.not"] == "view", asked
    assert "per_page" not in asked[0] and asked[0]["limit"] == 100, asked

    print("test_cf_mint_watch: OK")


if __name__ == "__main__":
    sys.exit(main())
