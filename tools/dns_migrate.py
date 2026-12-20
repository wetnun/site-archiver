#!/usr/bin/env python3
"""Copy a domain's DNS records from Linode DNS Manager to Cloudflare.

Standalone (Python 3.10+ standard library only; `dig` is optional, for --verify).

Typical flow
------------
  1. Dry run - read Linode, print exactly what would be created in Cloudflare:
         python3 tools/dns_migrate.py example.com
  2. Create the zone (if needed) and the records:
         python3 tools/dns_migrate.py example.com --apply --create-zone
  3. Compare answers from Linode's name servers vs Cloudflare's, record by record:
         python3 tools/dns_migrate.py example.com --verify
  4. Only when step 3 is clean: at your REGISTRAR, replace the name servers with the
     two Cloudflare ones this script prints. Nothing live changes before that step.

Credentials (never put them on the command line)
------------------------------------------------
  Environment:  LINODE_TOKEN, CLOUDFLARE_API_TOKEN, (optional) CLOUDFLARE_ACCOUNT_ID
  or auth.json: {"linode": "...", "cloudflare": "...", "account_id": "..."}
  (looked up next to this repo's root, or pass --auth FILE)

  Linode token      : Personal Access Token with  Domains: Read Only
  Cloudflare token  : Zone -> Zone: Read, Zone -> DNS: Edit
                      (+ Zone -> Zone: Edit / Account -> "Zone Create" if you use
                       --create-zone; otherwise add the domain in the dashboard first)

Behaviour
---------
  * Dry run is the default; --apply is required to change anything.
  * Idempotent: records that already exist in Cloudflare are skipped, so you can
    re-run after fixing something in Linode.
  * Records are created DNS-only (grey cloud) so mail/etc. behave exactly as before.
    Use --proxy www,@ to turn the orange cloud on for specific A/AAAA/CNAME names
    (e.g. the web hostnames you point at Pages).
  * Apex NS records are not copied (Cloudflare uses its own name servers).
    PTR records are skipped (reverse DNS is not hosted at Cloudflare).
  * Nothing is ever deleted from Linode or Cloudflare.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

LINODE_API = "https://api.linode.com/v4"
CF_API = "https://api.cloudflare.com/client/v4"
LINODE_NS = ["ns1.linode.com", "ns2.linode.com", "ns3.linode.com", "ns4.linode.com", "ns5.linode.com"]


# --------------------------------------------------------------------------- http
class ApiError(Exception):
    pass


def _request(method: str, url: str, token: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "site-archiver-dns-migrate",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(raw)
        except ValueError:
            msg = raw[:300]
        raise ApiError(f"HTTP {e.code} {method} {url.split('?')[0]}: {msg}") from None
    except urllib.error.URLError as e:
        raise ApiError(f"network error {method} {url}: {e.reason}") from None


# --------------------------------------------------------------------------- creds
def load_creds(auth_path: str | None) -> dict:
    out = {
        "linode": os.environ.get("LINODE_TOKEN", ""),
        "cloudflare": os.environ.get("CLOUDFLARE_API_TOKEN", ""),
        "account_id": os.environ.get("CLOUDFLARE_ACCOUNT_ID", ""),
    }
    candidates = [Path(auth_path)] if auth_path else [
        Path.cwd() / "auth.json",
        Path(__file__).resolve().parent.parent / "auth.json",
    ]
    for p in candidates:
        if p.is_file():
            try:
                a = json.loads(p.read_text(encoding="utf-8"))
            except ValueError as e:
                sys.exit(f"{p}: not valid JSON ({e})")
            for k in out:
                if not out[k] and isinstance(a.get(k), str):
                    out[k] = a[k].strip()
            break
    return out


# --------------------------------------------------------------------------- linode
def linode_get_all(token: str, path: str) -> list[dict]:
    items, page = [], 1
    while True:
        sep = "&" if "?" in path else "?"
        d = _request("GET", f"{LINODE_API}{path}{sep}page={page}&page_size=500", token)
        items += d.get("data", [])
        if page >= d.get("pages", 1):
            return items
        page += 1


def linode_fetch(token: str, domain: str) -> tuple[dict, list[dict]]:
    doms = linode_get_all(token, "/domains")
    match = [d for d in doms if d["domain"].lower() == domain.lower()]
    if not match:
        names = ", ".join(sorted(d["domain"] for d in doms)) or "(none)"
        sys.exit(f"'{domain}' not found in Linode DNS Manager. Domains on this account: {names}")
    dom = match[0]
    recs = linode_get_all(token, f"/domains/{dom['id']}/records")
    return dom, recs


# --------------------------------------------------------------------------- convert
def _host(target: str, domain: str) -> str:
    t = target.strip().rstrip(".")
    if t in ("", "@"):
        return domain
    if "." not in t:  # bare label is relative to the zone
        return f"{t}.{domain}"
    return t


def _fqdn(sub: str, domain: str) -> str:
    sub = (sub or "").strip().rstrip(".")
    return domain if sub in ("", "@") else f"{sub}.{domain}"


def _ttl(sec) -> int:
    sec = int(sec or 0)
    if sec < 60:
        return 1  # Cloudflare "Auto"
    return min(sec, 86400)


def convert(rec: dict, domain: str, proxy_names: set[str]) -> tuple[dict | None, str]:
    """Linode record -> Cloudflare record body. Returns (body, note); body None = skipped."""
    t = rec["type"].upper()
    sub = (rec.get("name") or "").strip().rstrip(".")
    name = _fqdn(sub, domain)
    ttl = _ttl(rec.get("ttl_sec"))
    target = (rec.get("target") or "").strip()
    is_apex = sub in ("", "@")

    if t == "NS":
        if is_apex:
            return None, "apex NS not copied (Cloudflare provides its own name servers)"
        return {"type": "NS", "name": name, "content": _host(target, domain), "ttl": ttl}, ""
    if t == "SOA":
        return None, "SOA is managed by Cloudflare"
    if t == "PTR":
        return None, "PTR not supported (reverse DNS is hosted by the IP owner)"

    if t in ("A", "AAAA"):
        body = {"type": t, "name": name, "content": target, "ttl": ttl, "proxied": False}
    elif t == "CNAME":
        body = {"type": "CNAME", "name": name, "content": _host(target, domain),
                "ttl": ttl, "proxied": False}
    elif t == "MX":
        body = {"type": "MX", "name": name, "content": _host(target, domain),
                "priority": int(rec.get("priority") or 0), "ttl": ttl}
    elif t == "TXT":
        body = {"type": "TXT", "name": name, "content": target, "ttl": ttl}
    elif t == "SRV":
        svc = (rec.get("service") or "").lstrip("_")
        proto = (rec.get("protocol") or "tcp").lstrip("_")
        host = f"_{svc}._{proto}" + (f".{sub}" if sub else "")
        body = {
            "type": "SRV", "name": f"{host}.{domain}", "ttl": ttl,
            "data": {
                "priority": int(rec.get("priority") or 0),
                "weight": int(rec.get("weight") or 0),
                "port": int(rec.get("port") or 0),
                "target": _host(target, domain),
            },
        }
    elif t == "CAA":
        body = {
            "type": "CAA", "name": name, "ttl": ttl,
            "data": {"flags": 0, "tag": rec.get("tag") or "issue", "value": target},
        }
    else:
        return None, f"record type {t} is not supported by this script - add it by hand"

    # only A/AAAA/CNAME can be proxied; '@' therefore never touches MX/TXT/etc.
    if t in ("A", "AAAA", "CNAME") and ((sub or "@").lower() in proxy_names or name in proxy_names):
        body["proxied"] = True
        body["ttl"] = 1
        return body, "proxied (orange cloud)"
    return body, ""


# --------------------------------------------------------------------------- compare
def _strip_q(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        s = s[1:-1]
    return s.replace('" "', "")


def signature(r: dict) -> tuple:
    t, n = r["type"], r["name"].lower().rstrip(".")
    if "data" in r:
        d = r["data"]
        if t == "CAA":
            return (t, n, int(d.get("flags", 0)), d.get("tag"), _strip_q(str(d.get("value", ""))))
        return (t, n, int(d.get("priority", 0)), int(d.get("weight", 0)),
                int(d.get("port", 0)), str(d.get("target", "")).lower().rstrip("."))
    c = str(r.get("content", ""))
    if t == "TXT":
        c = _strip_q(c)
    elif t in ("CNAME", "MX", "NS"):
        c = c.lower().rstrip(".")
    elif t == "AAAA":
        c = c.lower()
    return (t, n, c, int(r.get("priority", 0)) if t == "MX" else None)


# --------------------------------------------------------------------------- cloudflare
def cf_zone(token: str, domain: str) -> dict | None:
    d = _request("GET", f"{CF_API}/zones?name={urllib.parse.quote(domain)}", token)
    res = d.get("result") or []
    return res[0] if res else None


def cf_records(token: str, zone_id: str) -> list[dict]:
    out, page = [], 1
    while True:
        d = _request("GET", f"{CF_API}/zones/{zone_id}/dns_records?per_page=500&page={page}", token)
        out += d.get("result", [])
        info = d.get("result_info") or {}
        if page >= info.get("total_pages", 1):
            return out
        page += 1


# --------------------------------------------------------------------------- verify
def _dig(server: str, name: str, rtype: str) -> set[str]:
    p = subprocess.run(
        ["dig", "+short", "+time=4", "+tries=2", f"@{server}", name, rtype],
        capture_output=True, text=True,
    )
    out = set()
    for line in p.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        line = _strip_q(line).lower().rstrip(".")
        out.add(line)
    return out


def verify(domain: str, converted: list[dict], cf_ns: list[str]) -> int:
    if not shutil.which("dig"):
        sys.exit("--verify needs `dig` (apt install dnsutils)")
    if not cf_ns:
        sys.exit("no Cloudflare name servers known (zone missing?)")
    keys = sorted({(r["name"], r["type"]) for r in converted if not r.get("proxied")})
    bad = 0
    print(f"\nComparing {len(keys)} name/type pairs:  {LINODE_NS[0]}  vs  {cf_ns[0]}")
    for name, rtype in keys:
        a = _dig(LINODE_NS[0], name, rtype)
        b = _dig(cf_ns[0], name, rtype)
        if a == b:
            continue
        bad += 1
        print(f"  DIFF {rtype:5} {name}\n         linode    : {sorted(a)}\n         cloudflare: {sorted(b)}")
    if bad:
        print(f"\n{bad} difference(s). Fix them before changing the registrar.")
    else:
        print("  all answers identical - safe to switch name servers at the registrar.")
    return bad


# --------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser(
        description="Migrate DNS records for one domain from Linode to Cloudflare.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="See the top of this file for the step-by-step flow and token permissions.",
    )
    ap.add_argument("domain", help="e.g. example.com")
    ap.add_argument("--apply", action="store_true", help="actually create records (default: dry run)")
    ap.add_argument("--create-zone", action="store_true",
                    help="create the Cloudflare zone if it does not exist (needs an account id)")
    ap.add_argument("--account-id", help="Cloudflare account id (else env/auth.json)")
    ap.add_argument("--proxy", default="", metavar="NAMES",
                    help="comma list of names to proxy (orange cloud), e.g. '@,www'")
    ap.add_argument("--verify", action="store_true",
                    help="compare Linode vs Cloudflare answers with dig; changes nothing")
    ap.add_argument("--auth", help="path to an auth.json (default: ./auth.json or repo root)")
    ap.add_argument("--linode-json", metavar="FILE",
                    help="read records from a saved JSON list instead of the Linode API (testing)")
    args = ap.parse_args()

    domain = args.domain.lower().strip().rstrip(".")
    creds = load_creds(args.auth)
    proxy_names = {x.strip().lower() for x in args.proxy.split(",") if x.strip()}

    # ---- Linode -----------------------------------------------------------
    if args.linode_json:
        records = json.loads(Path(args.linode_json).read_text(encoding="utf-8"))
        dom_info = {"type": "master"}
    else:
        if not creds["linode"]:
            sys.exit("no Linode token: set LINODE_TOKEN or add {\"linode\": \"...\"} to auth.json")
        try:
            dom_info, records = linode_fetch(creds["linode"], domain)
        except ApiError as e:
            sys.exit(f"Linode: {e}")
    if dom_info.get("type") == "slave":
        print("! This Linode domain is a SLAVE zone; records shown are what Linode holds.")
    print(f"Linode: {len(records)} record(s) for {domain}")

    converted: list[dict] = []
    skipped = 0
    for rec in records:
        body, note = convert(rec, domain, proxy_names)
        label = f"{rec['type']:5} {(rec.get('name') or '@'):28} -> {rec.get('target', '')[:60]}"
        if body is None:
            skipped += 1
            print(f"  skip  {label}   [{note}]")
            continue
        converted.append(body)
        print(f"  ok    {label}" + (f"   [{note}]" if note else ""))
    print(f"-> {len(converted)} to migrate, {skipped} skipped")

    # ---- Cloudflare -------------------------------------------------------
    token = creds["cloudflare"]
    if not token:
        print("\n(no Cloudflare token - dry run stops here. Set CLOUDFLARE_API_TOKEN or auth.json 'cloudflare')")
        if args.apply or args.verify:
            sys.exit(1)
        return

    try:
        zone = cf_zone(token, domain)
        if zone is None:
            if not args.create_zone:
                print(f"\nCloudflare zone for {domain} does not exist yet. Re-run with --create-zone "
                      f"(or add the site in the dashboard first).")
                if args.apply or args.verify:
                    sys.exit(1)
                return
            account = args.account_id or creds["account_id"]
            if not account:
                sys.exit("--create-zone needs an account id: --account-id, CLOUDFLARE_ACCOUNT_ID or auth.json 'account_id'")
            if not args.apply:
                print(f"\n[dry run] would create Cloudflare zone {domain} in account {account[:6]}...")
                zone = None
            else:
                zone = _request("POST", f"{CF_API}/zones", token,
                                {"name": domain, "account": {"id": account}, "type": "full"})["result"]
                print(f"\nCreated Cloudflare zone {domain} (status: {zone.get('status')})")
        existing = cf_records(token, zone["id"]) if zone else []
    except ApiError as e:
        sys.exit(f"Cloudflare: {e}")

    have = {signature(r) for r in existing}
    todo = [r for r in converted if signature(r) not in have]
    dup = len(converted) - len(todo)
    print(f"\nCloudflare already has {len(existing)} record(s); {dup} of ours already present, {len(todo)} to create")

    failures = 0
    if args.apply and zone:
        for r in todo:
            try:
                _request("POST", f"{CF_API}/zones/{zone['id']}/dns_records", token, r)
                print(f"  created {r['type']:5} {r['name']}")
            except ApiError as e:
                failures += 1
                print(f"  FAILED  {r['type']:5} {r['name']}: {e}")
    elif not args.verify:
        for r in todo:
            print(f"  [dry run] would create {r['type']:5} {r['name']}")
        print("\nDry run only. Re-run with --apply (and --create-zone if the zone is new) to make changes.")

    ns = (zone or {}).get("name_servers") or []
    if args.verify:
        if not zone:
            sys.exit("zone missing - nothing to verify")
        failures += verify(domain, converted, ns)

    if ns:
        print("\nCloudflare name servers for this domain (set these at your registrar once verified):")
        for n in ns:
            print(f"    {n}")
    if failures:
        print(f"\n{failures} problem(s) - see above.")
        sys.exit(1)


if __name__ == "__main__":
    main()
