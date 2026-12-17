#!/usr/bin/env python3
"""cf-mint — the "minter" for the Cloudflare Tier-1 mint model.

It replaces the dashboard token-creation ritual with a program. A single narrow
mint root (scope: "Account API Tokens:Edit" only, held in the OS keychain) is
used to API-mint whatever token you actually need. Cloudflare permits privilege
escalation at token-creation time, so a narrow root can cast a broader leaf.

Ordering honesty: in standing mode this minter issues the token first and then
prints the ledger row (issue-then-record), which is the reverse of the "record
before issuing" invariant. The daily ledger reconcile (cf-audit.py: live token
list − ledger) reports a standing token that never made it into the ledger.

Two modes:
  standing   long-lived (default 183d), name = logical id (svc:...), recorded in
             the ledger. No IP restriction.
  ephemeral  short-lived (default 1h), name = mint:<use>:<timestamp>, pinned to
             the current egress IP as a /32, NEVER written to the ledger.
             cf-mint-watch.py reads its creation record from the audit log and
             checks the token against the recipe. Expiry removes the permission,
             not the token: it stays in the account's token list.

Recipes (generic examples — adapt to your own workloads):
  r2-write          R2 read/write scoped to one or more buckets; writes S3-style
                    credentials to an env file. --bucket may repeat or be comma-
                    separated. Multiple buckets are all listed in the policy and
                    appended to env as R2_BUCKETS (R2_BUCKET=first kept for
                    backward compatibility).
  deploy-bootstrap  A one-shot "bring up a new app's CF resources" leaf (always
                    ephemeral). Bundles the account + zone permissions needed to
                    run a first-time wrangler sequence: d1 create/execute,
                    worker deploy + secret put, R2 bucket create/CORS/custom
                    domain, and the zone-side DNS + cert a custom domain needs.
                    Writes the raw token as CLOUDFLARE_API_TOKEN to a 0600 env
                    file (wrangler needs the value itself); trash the env file
                    when done (the token also self-expires within 1h).
  worker-deploy     A short-lived leaf (always ephemeral, TTL forced into (0,1]h)
                    whose only permission is workers_scripts_write (account). Use
                    it to `wrangler deploy` a set of assets-only static Workers
                    from your laptop without wiring up Workers Builds.
                    Caveat: this permission cannot be scoped to a single Worker;
                    it grants create/overwrite/delete over ALL Worker scripts in
                    the account. Short TTL + IP /32 is what keeps that acceptable.
  ai-run            A short-lived leaf (always ephemeral) whose only permission is
                    Workers AI Write (account), to call POST /ai/run/{model}
                    directly over REST from a local CLI for a one-off trial. No
                    standing mode: if the use outgrows "try it", register a
                    standing svc: token in the ledger first.

Usage (after `source config.local.sh`):
  python3 cf-mint.py r2-write --bucket my-data --logical-id svc:cf-app-r2-write \
      --env-out ~/.config/myapp/r2.env [--ttl-days 183]
  python3 cf-mint.py r2-write --bucket my-data,my-public \
      --logical-id svc:cf-app-v2-r2-write --env-out ~/.config/myapp/r2-v2.env
  python3 cf-mint.py deploy-bootstrap --env-out /tmp/deploy.env  # source, run wrangler, trash
  python3 cf-mint.py worker-deploy --env-out /tmp/worker-deploy.env  # source, deploy N times, trash

Verification is left to the caller (the wrangler command's own connectivity check).
Freshly minted tokens take a few seconds to propagate.
"""
import argparse, datetime, hashlib, json, os, subprocess, sys, urllib.request, urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cf_mint_policy import ACCOUNT_ID, ZONE_ID_DEFAULT, PG  # noqa: E402 (shared with cf-mint-watch.py)

KEYCHAIN_SERVICE = os.environ.get("CF_MINT_ROOT_KEYCHAIN", "cf-mint-root")


def mint_root():
    # macOS keychain read. This is the single OS-specific line; swap it to your
    # own secret store when porting (see README "What this is NOT").
    v = subprocess.run(["security", "find-generic-password", "-w", "-s", KEYCHAIN_SERVICE],
                       capture_output=True, text=True)
    if v.returncode != 0 or not v.stdout.strip():
        sys.exit("mint root not found in keychain: " + KEYCHAIN_SERVICE)
    return v.stdout.strip()


def api(token, method, path, body=None):
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4{path}",
        data=json.dumps(body).encode() if body else None, method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as e:
        return json.load(e)


def current_ip():
    return urllib.request.urlopen("https://api.ipify.org", timeout=10).read().decode().strip()


def create_token(root, name, resources=None, pg_ids=None, policies=None, ttl_days=None, ttl_hours=None, ip=None):
    now = datetime.datetime.now(datetime.timezone.utc)
    end = now + (datetime.timedelta(days=ttl_days) if ttl_days else datetime.timedelta(hours=ttl_hours or 1))
    if policies is None:  # single-policy (resources+pg_ids) back-compat; pass policies= for multi
        policies = [{"effect": "allow", "resources": resources,
                     "permission_groups": [{"id": i} for i in pg_ids]}]
    body = {
        "name": name,
        "policies": policies,
        "not_before": now.strftime('%Y-%m-%dT%H:%M:%SZ'),
        "expires_on": end.strftime('%Y-%m-%dT%H:%M:%SZ'),
    }
    if ip:
        body["condition"] = {"request.ip": {"in": [f"{ip}/32"]}}
    r = api(root, "POST", f"/accounts/{ACCOUNT_ID}/tokens", body)
    if not r.get("success"):
        sys.exit("mint failed: " + json.dumps(r.get("errors"), ensure_ascii=False))
    return r["result"], end


def cmd_r2_write(args):
    if not args.ephemeral and not args.logical_id:
        sys.exit("standing mode requires --logical-id")
    # --bucket repeats (action=append) and each value may be comma-separated
    # (a comma is not legal in an R2 bucket name, so splitting is safe).
    buckets = [b for chunk in args.bucket for b in chunk.split(",") if b]
    if not buckets:
        sys.exit("--bucket is empty")
    resources = {f"com.cloudflare.edge.r2.bucket.{ACCOUNT_ID}_default_{b}": "*" for b in buckets}
    root = mint_root()
    ephemeral = args.ephemeral
    if ephemeral:
        ts = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        name = f"mint:r2-{'+'.join(buckets)}:{ts}"
        tok, end = create_token(root, name, resources,
                                [PG["r2_storage_write"], PG["r2_storage_read"]],
                                ttl_hours=args.ttl_hours, ip=current_ip())
    else:
        name = args.logical_id
        tok, end = create_token(root, name, resources,
                                [PG["r2_storage_write"], PG["r2_storage_read"]],
                                ttl_days=args.ttl_days)  # standing: no IP pin (avoid silent fail)
    secret = hashlib.sha256(tok["value"].encode()).hexdigest()
    env_path = os.path.expanduser(args.env_out)
    os.makedirs(os.path.dirname(env_path), exist_ok=True)
    # secret inside, so open at 0600 first (avoid the brief 0644 window of open->chmod)
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("# cf-mint generated (R2 write). AccessKey=token id, Secret=SHA256(value)\n")
        f.write(f"export R2_ACCOUNT_ID={ACCOUNT_ID}\n")
        f.write(f"export R2_ACCESS_KEY_ID={tok['id']}\n")
        f.write(f"export R2_SECRET_ACCESS_KEY={secret}\n")
        f.write(f"export R2_BUCKET={buckets[0]}\n")  # back-compat (single-bucket readers)
        if len(buckets) > 1:
            f.write(f"export R2_BUCKETS={','.join(buckets)}\n")
    os.chmod(env_path, 0o600)  # re-force 0600 on overwrite (O_CREAT mode only applies on create)
    # never print the value; emit only what the ledger entry needs
    print(json.dumps({"name": name, "token_id": tok["id"], "expires_on": end.strftime('%Y-%m-%d'),
                      "env_out": env_path, "mode": "ephemeral" if ephemeral else "standing"}, ensure_ascii=False))


def cmd_deploy_bootstrap(args):
    """One-shot bring-up of a new app's CF resources through a single short-lived
    leaf (TTL<=1h, IP /32, ledger-less).

    For CI, prefer keyless (Workers Builds / OIDC / the git integration) over
    minting any token at all; this recipe is for local / non-CI first-run use.

    Two policies, each permission
    mapping 1:1 to a command in the first-run wrangler sequence (no over-scoping):
      account: D1 Write (d1 create/execute --remote) / Workers Scripts Write
               (deploy, secret put) / Workers R2 Storage Write (bucket create, CORS)
      zone   : Workers Routes Write (Worker custom domain) / DNS Write + SSL and
               Certificates Write (the DNS+cert an R2 custom domain creates) /
               Zone Read (wrangler's zone name resolution, read only)
    No Cache Rule permission: that is an optimization, not a precondition; add any
    such one-off tweak by hand in the dashboard. wrangler needs the token value
    itself, so the raw value is written to a 0600 env file; the 1h + IP /32 pin is
    the whole reason that exposure is acceptable.
    """
    root = mint_root()
    ip = current_ip()
    zone_id = args.zone_id
    if not zone_id:
        sys.exit("deploy-bootstrap needs a zone: set CF_ZONE_ID or pass --zone-id")
    ts = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    name = f"mint:deploy-bootstrap:{ts}"
    acct = {f"com.cloudflare.api.account.{ACCOUNT_ID}": "*"}
    zone = {f"com.cloudflare.api.account.zone.{zone_id}": "*"}
    policies = [
        {"effect": "allow", "resources": acct,
         "permission_groups": [{"id": PG[k]} for k in (
             "d1_write", "workers_scripts_write", "r2_storage_write")]},
        {"effect": "allow", "resources": zone,
         "permission_groups": [{"id": PG[k]} for k in (
             "workers_routes_write", "dns_write", "ssl_certs_write", "zone_read")]},
    ]
    tok, end = create_token(root, name, policies=policies, ttl_hours=args.ttl_hours, ip=ip)
    env_path = os.path.expanduser(args.env_out)
    os.makedirs(os.path.dirname(env_path), exist_ok=True)
    # raw token inside, so open at 0600 first (avoid the brief 0644 window)
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("# cf-mint deploy-bootstrap ephemeral leaf (TTL<=1h, IP /32, ledger-less).\n")
        f.write("# source it, run the wrangler sequence (d1/deploy/secret/r2/custom domain), then trash.\n")
        f.write("# Setting CLOUDFLARE_ACCOUNT_ID too lets wrangler skip membership enumeration\n")
        f.write("# (so Account Settings:Read is not needed).\n")
        f.write(f"export CLOUDFLARE_ACCOUNT_ID={ACCOUNT_ID}\n")
        f.write(f"export CLOUDFLARE_API_TOKEN={tok['value']}\n")
    os.chmod(env_path, 0o600)  # re-force 0600 on overwrite
    # never print the value; ledger-less leaf, so emit only id + expiry
    print(json.dumps({"name": name, "token_id": tok["id"], "ip": ip,
                      "expires_on": end.strftime('%Y-%m-%d %H:%M UTC'),
                      "env_out": env_path, "mode": "ephemeral"}, ensure_ascii=False))


def cmd_worker_deploy(args):
    """Short-lived leaf (TTL<=1h, IP /32, ledger-less) whose only permission is
    workers_scripts_write (account resource), to `wrangler deploy` a set of
    assets-only static Workers from your laptop instead of wiring Workers Builds.
    For CI deploys, prefer keyless (Workers Builds / OIDC) over this recipe; it is
    for local / non-CI use.
    This permission cannot be scoped to a single Worker: it grants create /
    overwrite / delete over EVERY Worker script in the account. Short TTL + IP /32
    is what keeps it acceptable; a standing mode is deliberately not offered.
    """
    if not (0 < args.ttl_hours <= 1):
        sys.exit("worker-deploy is ephemeral-only: --ttl-hours must be in (0, 1]")
    root = mint_root()
    ip = current_ip()
    ts = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    name = f"mint:worker-deploy:{ts}"
    acct = {f"com.cloudflare.api.account.{ACCOUNT_ID}": "*"}
    policies = [
        {"effect": "allow", "resources": acct,
         "permission_groups": [{"id": PG["workers_scripts_write"]}]},
    ]
    tok, end = create_token(root, name, policies=policies, ttl_hours=args.ttl_hours, ip=ip)
    env_path = os.path.expanduser(args.env_out)
    os.makedirs(os.path.dirname(env_path), exist_ok=True)
    # raw token inside, so open at 0600 first (avoid the brief 0644 window)
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("# cf-mint worker-deploy ephemeral leaf (TTL<=1h, IP /32, ledger-less).\n")
        f.write("# source it, run `wrangler deploy` N times, then trash.\n")
        f.write("# NOTE: this token can create/overwrite/delete ALL Worker scripts in the account\n")
        f.write("# (per-Worker scoping is not expressible in CF's permission model).\n")
        f.write(f"export CLOUDFLARE_ACCOUNT_ID={ACCOUNT_ID}\n")
        f.write(f"export CLOUDFLARE_API_TOKEN={tok['value']}\n")
    os.chmod(env_path, 0o600)  # re-force 0600 on overwrite
    # never print the value; ledger-less leaf, so emit only id + expiry
    print(json.dumps({"name": name, "token_id": tok["id"], "ip": ip,
                      "expires_on": end.strftime('%Y-%m-%d %H:%M UTC'),
                      "env_out": env_path, "mode": "ephemeral"}, ensure_ascii=False))


def cmd_ai_run(args):
    """Short-lived leaf (TTL<=1h, IP /32, ledger-less) that only allows Workers AI
    POST /ai/run/{model}. workers_ai_write only (account resource). For a one-off
    trial or comparison of a model over REST from a local CLI (no Worker deploy or
    binding needed). A standing mode is deliberately not offered.
    """
    if not (0 < args.ttl_hours <= 1):
        sys.exit("ai-run is ephemeral-only: --ttl-hours must be in (0, 1]")
    root = mint_root()
    ip = current_ip()
    ts = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    name = f"mint:ai-run:{ts}"
    acct = {f"com.cloudflare.api.account.{ACCOUNT_ID}": "*"}
    policies = [
        {"effect": "allow", "resources": acct,
         "permission_groups": [{"id": PG["workers_ai_write"]}]},
    ]
    tok, end = create_token(root, name, policies=policies, ttl_hours=args.ttl_hours, ip=ip)
    env_path = os.path.expanduser(args.env_out)
    os.makedirs(os.path.dirname(env_path), exist_ok=True)
    # raw token inside, so open at 0600 first (avoid the brief 0644 window)
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("# cf-mint ai-run ephemeral leaf (TTL<=1h, IP /32, ledger-less).\n")
        f.write("# source it, call POST .../accounts/$CLOUDFLARE_ACCOUNT_ID/ai/run/{model}, then trash.\n")
        f.write("# Workers AI Write only (no Worker deploy permission).\n")
        f.write(f"export CLOUDFLARE_ACCOUNT_ID={ACCOUNT_ID}\n")
        f.write(f"export CLOUDFLARE_API_TOKEN={tok['value']}\n")
    os.chmod(env_path, 0o600)  # re-force 0600 on overwrite
    print(json.dumps({"name": name, "token_id": tok["id"], "ip": ip,
                      "expires_on": end.strftime('%Y-%m-%d %H:%M UTC'),
                      "env_out": env_path, "mode": "ephemeral"}, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="recipe", required=True)
    r2 = sub.add_parser("r2-write")
    r2.add_argument("--bucket", required=True, action="append",
                    help="target bucket; repeat or comma-separate for several")
    r2.add_argument("--logical-id", help="standing-mode name = logical id (svc:...)")
    r2.add_argument("--env-out", required=True)
    r2.add_argument("--ttl-days", type=int, default=183)
    r2.add_argument("--ttl-hours", type=int, default=1)
    r2.add_argument("--ephemeral", action="store_true")
    r2.set_defaults(func=cmd_r2_write)

    db = sub.add_parser("deploy-bootstrap")
    db.add_argument("--zone-id", default=ZONE_ID_DEFAULT,
                    help="zone for the custom domain (default: $CF_ZONE_ID)")
    db.add_argument("--env-out", required=True,
                    help="where to write CLOUDFLARE_API_TOKEN etc. (0600; trash after use)")
    db.add_argument("--ttl-hours", type=int, default=1)
    db.set_defaults(func=cmd_deploy_bootstrap)

    wd = sub.add_parser("worker-deploy")
    wd.add_argument("--env-out", required=True,
                    help="where to write CLOUDFLARE_API_TOKEN etc. (0600; trash after use)")
    wd.add_argument("--ttl-hours", type=int, default=1,
                    help="ephemeral-only, so (0, 1] range only (default 1)")
    wd.set_defaults(func=cmd_worker_deploy)

    ai = sub.add_parser("ai-run")
    ai.add_argument("--env-out", required=True,
                    help="where to write CLOUDFLARE_API_TOKEN etc. (0600; trash after use)")
    ai.add_argument("--ttl-hours", type=int, default=1,
                    help="ephemeral-only, so (0, 1] range only (default 1)")
    ai.set_defaults(func=cmd_ai_run)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
