#!/usr/bin/env python3
"""cf-mint-watch.py — the watcher for the mint model (invoked by cf-mint-watch.sh).

The mint root can create, update and delete tokens. The mint model rests on two
things: a token can be constrained (permissions, expiry, source IP) when it is
created, and Cloudflare keeps a record of the creation. So this watches that
record — the token events in Audit Logs v2 — and posts each one to a channel a
human reads. It has nothing to do with the ledger.

- It asks the audit log for the token events only: product=tokens, every action
  type except reads ("view"). Event types it does not know are posted too. It
  does not read the rest of the account's audit log: every read of the audit log
  is itself recorded there, so a watcher that reads the whole log every few
  minutes fills the log with its own reads (measured 2026-12-17).
- For a creation it re-reads the token by the id in the record and checks it
  against the recipe definitions in cf_mint_policy.py. The creation record's
  policies carry no `resources` (measured 2026-12-15), so the record alone does
  not say what the token can reach.
- Whether the actor is the mint root is decided by token id (MINT_ROOT_ID), not
  by name. Update MINT_ROOT_ID when the root is re-issued.
- An event is recorded as posted only after the post succeeds. On failure it is
  posted again on the next run.
- While it cannot read the record it says so, and says so again every hour until
  it can read again: a watcher that has stopped must not look like a quiet one.
- From the request/response bodies of update/delete records, only the name and
  the id are used: a token value appearing there cannot be ruled out. The target
  token is re-read instead and its current contents are shown.
- A creation that is as the recipe says is posted as its name and its
  permissions only. Each permission is one line saying what it can do, marked by
  weight: red = can break the whole account, yellow = can write within a fixed
  scope or costs money, green = read only. Worker deploy is yellow (every deploy
  key carries it). A permission not in the table is red.
- Expiry, source IP and creator are not shown for an OK creation: if any of them
  were off, the creation would be CHECK. A CHECK message shows them, with the
  reason and the token's state at re-read time.
- The created token's source IP is checked against the mint root's own source-IP
  restriction (read from the root token on each run). A root that only works
  from one place could otherwise create a leaf restricted to another place and
  so carry a usable key out.

Environment: ACCOUNT_ID, TOKEN (read-only; empty is treated as "cannot read"),
NOTIFY_WEBHOOK (JSON {"content": ...}; empty is treated as "cannot post"),
STATE (state file path), MINT_ROOT_ID,
DRY_RUN (1 = post nothing, write no state, mask IPs, print to stdout).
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
from cf_mint_policy import EPHEMERAL_LEAF_RULES, PG  # noqa: E402

LOOKBACK_HOURS = 24      # re-read this much every run; absorbs the delay before an event appears in the log
SEEN_KEEP_HOURS = 26     # remember posted event ids this long (longer than LOOKBACK)
MAX_LOG_PAGES = 20       # 2,000 token events in the window; reaching it is itself reported
# Server-side filter: token events, everything except reads.
EVENT_FILTER = {"resource_product": "tokens", "action_type.not": "view"}
FAIL_REPOST_MINUTES = 60  # while the record cannot be read, say so again this often
UTC = datetime.timezone.utc


# ---- check against the recipe ---------------------------------------------------------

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


PG_KEY_BY_ID = {v: k for k, v in PG.items()}


def validate_policies(actual_policies, rule_policies):
    """Does the whole policy set match the recipe exactly? Reports a permission
    surplus/shortfall separately from a resource (reach) mismatch."""
    actual_pg = {}
    for p in actual_policies:
        for pg in p.get("permission_groups", []):
            actual_pg[pg.get("id")] = pg.get("name") or pg.get("id")
    rule_pg = set().union(*(r["permission_groups"] for r in rule_policies)) if rule_policies else set()
    if set(actual_pg) != rule_pg:
        extra = [clean(actual_pg[i]) for i in actual_pg if i not in rule_pg]
        missing = [PG_KEY_BY_ID.get(i, i) for i in rule_pg if i not in actual_pg]
        parts = []
        if extra:
            parts.append("extra: " + ", ".join(sorted(extra)))
        if missing:
            parts.append("missing: " + ", ".join(sorted(missing)))
        return [f"permissions differ from the recipe ({'; '.join(parts)})"]
    if len(actual_policies) != len(rule_policies):
        return ["resources differ from the recipe"]
    remaining = list(rule_policies)
    for policy in actual_policies:
        idx = next((i for i, r in enumerate(remaining) if policy_matches_rule(policy, r)), None)
        if idx is None:
            return ["resources differ from the recipe"]
        remaining.pop(idx)
    return []


def condition_ips(t):
    cond = t.get("condition") or {}
    # The write schema takes the dotted "request.ip"; every read path returns the
    # underscored "request_ip" (measured 2026-07-13). Read both.
    return (((cond.get("request_ip") or cond.get("request.ip")) or {}).get("in")) or []


def parse_ts(s):
    try:
        return datetime.datetime.fromisoformat((s or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def fmt_dur(td):
    mins = int(td.total_seconds() // 60)
    d, rest = divmod(mins, 60 * 24)
    h, m = divmod(rest, 60)
    out = " ".join(p for p in (f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m" if m else "") if p)
    return out or "<1m"


def fmt_when(dt):
    return dt.astimezone(UTC).strftime("%m-%d %H:%M UTC")


UNSET = object()


def place_problem(leaf_ip, root_ips):
    """Is the created token's source IP inside the mint root's own source-IP
    restriction? None = it is."""
    if root_ips is None:
        return "could not read the mint root; source IP not checked against it"
    if not root_ips:
        return "the mint root has no source-IP restriction; source IP cannot be checked against it"
    try:
        leaf = ipaddress.ip_network(leaf_ip, strict=False)
        for r in root_ips:
            net = ipaddress.ip_network(r, strict=False)
            if net.version == leaf.version and leaf.subnet_of(net):
                return None
    except ValueError:
        return "unreadable source IP on the mint root"
    return "source IP is outside the mint root's restriction"


def validate_mint_token(t, rules, root_ips=UNSET):
    """Check one mint token against the recipe (name form, expiry <= 1h, a single
    source address, permissions and resources). Empty list = as the recipe says."""
    problems = []
    parsed = parse_mint_name(t.get("name", ""))
    if not parsed:
        return ["name is not in the form mint:<recipe>:<timestamp>"]
    recipe, _ts = parsed
    if recipe not in rules:
        return [f"no such recipe ({clean(recipe)})"]

    nb, ex = parse_ts(t.get("not_before")), parse_ts(t.get("expires_on"))
    if not t.get("expires_on"):
        problems.append("no expiry")
    elif not nb or not ex:
        problems.append("unreadable expiry")
    elif ex - nb > datetime.timedelta(hours=1):
        problems.append(f"lifetime exceeds 1h ({fmt_dur(ex - nb)})")

    ips = condition_ips(t)
    if not ips:
        problems.append("no source-IP restriction")
    elif len(ips) > 1:
        problems.append(f"{len(ips)} source addresses (expected 1)")
    else:
        try:
            net = ipaddress.ip_network(ips[0], strict=True)
            if net.version != 4 or net.prefixlen != 32:
                problems.append("source IP is not a single address")
            elif root_ips is not UNSET:
                why = place_problem(ips[0], root_ips)
                if why:
                    problems.append(why)
        except ValueError:
            problems.append("unreadable source IP")

    problems += validate_policies(t.get("policies", []), rules[recipe]["policies"])
    return problems


def clean(v, limit=120):
    """Make a provider-supplied string safe to put in a posted message. A token
    name is chosen by whoever creates the token, so it must not be able to add
    lines, close the code span, or mention anyone."""
    v = "".join(c if c.isprintable() else " " for c in str(v))
    v = v.replace("`", "'").replace("@", "(at)")
    return v[:limit] + ("..." if len(v) > limit else "")


# ---- permissions as what they can do, by weight ---------------------------------------

RED, YELLOW, GREEN = "\U0001F534", "\U0001F7E1", "\U0001F7E2"
_ORDER = {RED: 0, YELLOW: 1, GREEN: 2}
# PG key -> (weight, phrase). {where} is filled with the scope the policy reaches.
#   red    = can break or take over the whole account
#   yellow = can write within a fixed scope, or costs money
#   green  = read only
PERMISSIONS = {
    # Worker deploy is yellow: Cloudflare has no per-Worker scope, so every deploy
    # key carries it. Marked red, most messages would start red and red would
    # stop marking anything.
    "workers_scripts_write": (YELLOW, "can overwrite or delete every Worker in the account"),
    "dns_write":             (RED, "can rewrite DNS records {where}"),
    "d1_write":              (RED, "can rewrite or delete D1 data"),
    "ssl_certs_write":       (RED, "can change certificate settings {where}"),
    "r2_storage_write":      (YELLOW, "can write to and delete from {where}"),
    "workers_routes_write":  (YELLOW, "can re-point Worker routes {where}"),
    "workers_ai_write":      (YELLOW, "can run AI inference (costs money)"),
    "r2_storage_read":       (GREEN, "can read {where}"),
    "zone_read":             (GREEN, "can read settings {where}"),
}
_BUCKET_KEY = re.compile(r"^com\.cloudflare\.edge\.r2\.bucket\.[0-9a-f]{32}_[a-z]+_(.+)$")


def _where(pg_key, resources):
    """The scope as words. Returns (words, is it narrowed)."""
    is_r2 = pg_key.startswith("r2_")
    if resources is None:   # the creation record's policies carry no resources
        return ("buckets (scope not readable)" if is_r2 else "(scope not readable)"), False
    keys = list(resources)
    if is_r2:
        buckets = [m.group(1) for m in (_BUCKET_KEY.match(k) for k in keys) if m]
        if buckets and len(buckets) == len(keys):
            return "bucket " + ", ".join(clean(b, 40) for b in buckets), True
        return "every bucket", False
    if keys and all(".zone." in k and not k.endswith("*") for k in keys):
        return ("in 1 zone" if len(keys) == 1 else f"in {len(keys)} zones"), True
    return "in every zone", False


def permission_lines(t, expected_pg=None):
    """The token's permissions, one line each, heaviest first. A permission not in
    the table is red and shown by its provider name. With expected_pg (the
    recipe's permission ids), a permission outside it is tagged."""
    out = {}
    for p in t.get("policies") or []:
        res = p.get("resources")
        for pg in p.get("permission_groups") or []:
            key = PG_KEY_BY_ID.get(pg.get("id"))
            if key in PERMISSIONS:
                level, phrase = PERMISSIONS[key]
                if "{where}" in phrase:
                    where, narrowed = _where(key, res)
                    if key == "r2_storage_write" and not narrowed:
                        level = RED   # a write that is not narrowed to a bucket weighs more
                    phrase = phrase.format(where=where)
                text = phrase
            else:
                level, text = RED, f"unknown permission: {clean(pg.get('name') or pg.get('id') or '?')}"
            if expected_pg is not None and pg.get("id") not in expected_pg:
                text += " (not in the recipe)"
            out[text] = level
    lines = sorted(out.items(), key=lambda kv: (_ORDER[kv[1]], kv[0]))
    return [f"{level} {text}" for text, level in lines] or ["permissions: none"]


# ---- read events ----------------------------------------------------------------------

def is_watched(e):
    """Every token event except reads."""
    act = e.get("action") or {}
    return (e.get("resource") or {}).get("product") == "tokens" and act.get("type") != "view"


def target_token_id(e):
    """The token the event is about: from the record's response for a creation,
    from the URI otherwise."""
    res = e.get("resource") or {}
    tid = (res.get("response") or {}).get("id")
    if tid:
        return tid
    m = re.search(r"/tokens/([0-9a-f]{32})", ((e.get("raw") or {}).get("uri")) or "")
    return m.group(1) if m else None


def fmt_actor(e, mint_root_id):
    # In live Audit Logs v2 responses the acting token is nested: actor.token =
    # {id, name} (measured 2026-07-13). The API docs describe a flat
    # actor.token_id; a record in that shape does not match the root here and is
    # flagged rather than trusted.
    actor = e.get("actor") or {}
    tok = actor.get("token") or {}
    if tok.get("id") and tok.get("id") == mint_root_id:
        return "mint root"
    if tok.get("id") or tok.get("name"):
        return f"token {clean(tok.get('name') or 'unnamed')} (id={clean(tok.get('id') or '?', 8)[:8]})"
    if actor.get("type") == "user":
        return f"user {clean(actor.get('email') or '')}".strip()
    return clean(actor.get("type") or "unknown")


def describe(t, mask_ip):
    """The actual expiry and source IP; shown only in a CHECK message."""
    nb, ex = parse_ts(t.get("not_before") or t.get("issued_on")), parse_ts(t.get("expires_on"))
    if not t.get("expires_on"):
        period = "none"
    elif nb and ex:
        period = f"{fmt_dur(ex - nb)} (until {fmt_when(ex)})"
    else:
        period = clean(t.get("expires_on"))
    ips = [clean(i, 50) for i in condition_ips(t)]
    place = ("masked" if mask_ip else ", ".join(i[:-3] if i.endswith("/32") else i for i in ips)) if ips else "unrestricted"
    return [f"expiry: {period}", f"source IP: {place}"]


def status_line(token, now):
    at = f" (as of {now.astimezone(UTC):%H:%M} UTC)"
    if token is None:
        return "state: could not re-read; possibly deleted" + at
    st = token.get("status")
    ex = parse_ts(token.get("expires_on"))
    if st == "expired" or (ex and ex <= now):
        return "state: expired" + at
    if st == "disabled":
        return "state: disabled" + at
    if st != "active":
        return f"state: {clean(st, 30)}" + at
    return (f"state: active, {fmt_dur(ex - now)} left" if ex else "state: active, no expiry") + at


def judge(e, mint_root_id, fetch_token, rules=EPHEMERAL_LEAF_RULES, mask_ip=False, now=None, root_ips=UNSET):
    """Turn one event into a fixed-form message. Returns (text, matches_recipe).
    OK: the name and the permissions only. CHECK: the reason and every actual value.
    root_ips is the mint root's source-IP restriction (None = could not be read);
    when it is not passed, the source IP is not checked against the root.
    From the bodies of update/delete records only the name and the id are used."""
    now = now or datetime.datetime.now(UTC)
    act = e.get("action") or {}
    kind = clean(act.get("type") or "?", 30)
    res = e.get("resource") or {}
    actor_id = ((e.get("actor") or {}).get("token") or {}).get("id")
    result = clean(act.get("result") or "?", 30)

    tid = target_token_id(e)
    token = fetch_token(tid) if tid else None
    rec_name = (res.get("response") or {}).get("name") or (res.get("request") or {}).get("name")
    name = clean((token or {}).get("name") or rec_name or f"unnamed id={(tid or '?')[:8]}")

    reasons = []
    if result != "success":
        reasons.append(f"result is {result}")
    if kind == "create":
        if actor_id != mint_root_id:
            reasons.append("created by something other than the mint root")
        elif token is None:
            reasons.append("could not re-read the created token; resources not checked")
        else:
            reasons += validate_mint_token(token, rules, root_ips)
        shown = token or res.get("response") or {}
    else:
        reasons.append(f"the mint does not {kind}")
        shown = token

    expected = None
    parsed = parse_mint_name((shown or {}).get("name", "")) if shown else None
    if parsed and parsed[0] in rules:
        expected = set().union(*(r["permission_groups"] for r in rules[parsed[0]]["policies"]))

    if not reasons:
        return "\n".join([f"OK  {kind}  `{name}`"] + permission_lines(shown)), True

    lines = [f"CHECK  {kind}  `{name}`", "reason: " + " / ".join(reasons)]
    t = parse_ts(act.get("time"))
    lines.append(f"by: {fmt_actor(e, mint_root_id)} ({fmt_when(t) if t else '?'})")
    if shown:
        lines += permission_lines(shown, expected) + describe(shown, mask_ip)
    lines.append(status_line(token, now))
    return "\n".join(lines), False


# ---- API, state, posting --------------------------------------------------------------

def api_get(account_id, token, path, params=None):
    qs = ("?" + urllib.parse.urlencode(params)) if params else ""
    req = urllib.request.Request(f"https://api.cloudflare.com/client/v4/accounts/{account_id}{path}{qs}",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as e:
        try:
            return json.load(e)
        except Exception:
            return {"success": False, "errors": [{"message": f"HTTP {e.code}"}]}
    except Exception as e:
        return {"success": False, "errors": [{"message": str(e)}]}


def fetch_events(account_id, token, since, before):
    out, cursor = [], None
    for _ in range(MAX_LOG_PAGES):
        params = {"since": since, "before": before, "limit": 100, **EVENT_FILTER}
        if cursor:
            params["cursor"] = cursor
        d = api_get(account_id, token, "/logs/audit", params)
        if not d.get("success"):
            return None, d.get("errors")
        out.extend(d.get("result") or [])
        cursor = (d.get("result_info") or {}).get("cursor")
        if not cursor or not d.get("result"):
            return out, None
    return None, [{"message": f"more than {MAX_LOG_PAGES * 100} token events in the window; not fully read"}]


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"seen": {}}


def failure_post_due(state, now):
    """While the record cannot be read: is it time to say so (again)?"""
    last = parse_ts(state.get("fail_posted_at"))
    return last is None or now - last >= datetime.timedelta(minutes=FAIL_REPOST_MINUTES)


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def post(webhook, text):
    if not webhook:
        return False
    try:
        req = urllib.request.Request(
            webhook, data=json.dumps({"content": text}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=30)
        return True
    except Exception as e:
        print("webhook post failed:", e)
        return False


def main():
    account_id = os.environ["ACCOUNT_ID"]
    token = os.environ.get("TOKEN", "")
    webhook = os.environ.get("NOTIFY_WEBHOOK", "")
    state_path = os.environ["STATE"]
    mint_root_id = os.environ["MINT_ROOT_ID"]
    dry = os.environ.get("DRY_RUN") == "1"
    hours = float(os.environ.get("LOOKBACK_HOURS", LOOKBACK_HOURS))

    state = load_state(state_path)
    now = datetime.datetime.now(UTC)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    def fail(msg):
        # Say so on entering the cannot-read state, and again every
        # FAIL_REPOST_MINUTES for as long as it lasts.
        print(f"{stamp} {msg}")
        if not dry:
            since = state.setdefault("failing_since", stamp)
            if failure_post_due(state, now):
                lasted = now - (parse_ts(since) or now)
                how_long = f" for {fmt_dur(lasted)}" if lasted >= datetime.timedelta(minutes=1) else ""
                if post(webhook, f"CHECK  cf-mint-watch: the watcher cannot read the record{how_long}; "
                                 f"token events are not being checked — {clean(msg, 300)}"):
                    state["fail_posted_at"] = stamp
            state["last_run"] = stamp
            save_state(state_path, state)
        sys.exit(2)

    if not token:
        fail("read-only token not found")
    if not dry and not webhook:
        print(f"{stamp} NOTIFY_WEBHOOK is not set; nothing can be posted (use DRY_RUN=1 to print)")
        sys.exit(2)

    since = (now - datetime.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    events, err = fetch_events(account_id, token, since, stamp)
    if events is None:
        fail(f"audit log API failed: {err}")

    msgs = []
    if state.get("fail_posted_at"):
        msgs.append("cf-mint-watch: the watcher can read the record again")

    seen = state.get("seen", {})
    new = sorted((e for e in events if is_watched(e) and e.get("id") not in seen),
                 key=lambda e: (e.get("action") or {}).get("time") or "")

    def fetch_token(tid):
        d = api_get(account_id, token, f"/tokens/{tid}")
        return d.get("result") if d.get("success") else None

    # The mint root's current source-IP restriction; a created token's IP is checked
    # against it (None when the root cannot be read).
    root_ips = None
    if any((e.get("action") or {}).get("type") == "create" for e in new):
        root = fetch_token(mint_root_id)
        root_ips = condition_ips(root) if root else None

    for e in new:
        text, _ok = judge(e, mint_root_id, fetch_token, mask_ip=dry, root_ips=root_ips)
        msgs.append(text)

    if dry:
        print("\n\n".join(msgs) if msgs else f"{stamp} no new events ({len(events)} read)")
        return

    if msgs and not post(webhook, "\n\n".join(msgs)):
        print(f"{stamp} post failed; will post again on the next run")
        state["last_run"] = stamp
        save_state(state_path, state)
        sys.exit(1)

    if new:
        print(f"{stamp} posted {len(new)} event(s)")
    keep_from = (now - datetime.timedelta(hours=SEEN_KEEP_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for e in new:
        seen[e["id"]] = (e.get("action") or {}).get("time") or stamp
    state["seen"] = {k: v for k, v in seen.items() if v >= keep_from}
    state.pop("failing_since", None)
    state.pop("fail_posted_at", None)
    state.pop("failing", None)  # key used by earlier versions
    state["last_run"] = stamp
    save_state(state_path, state)


if __name__ == "__main__":
    main()
