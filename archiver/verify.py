"""Static verification: does every source 200 URL resolve in the build?"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from . import urls
from .config import SiteConfig

_HTML_EXT = (".html", ".htm", ".php", ".phtml")


def verify(cfg: SiteConfig, work_dir: Path, out_dir: Path, log=print) -> bool:
    work_dir, out_dir = Path(work_dir), Path(out_dir)
    # prefer the build's annotated manifest (has dest / r2_key); fall back to crawl's
    built = out_dir / "archive" / "manifest.json"
    manifest = json.loads(
        (built if built.exists() else work_dir / "manifest.json").read_text(encoding="utf-8")
    )
    pub = out_dir / "public"
    assets_dir = out_dir / "_assets"
    arch = out_dir / "archive"
    rmap = _load(arch / "route-map.json")
    r2man = _load(arch / "r2-manifest.json")
    drop = cfg.crawl.drop_query_params

    ok = {k: v for k, v in manifest.items() if v.get("status") == 200 and "sha256" in v}
    errors = [v for v in manifest.values() if "error" in v]
    non200 = sorted(
        {v["status"] for v in manifest.values() if v.get("status") and v["status"] != 200}
    )

    missing: list[str] = []
    pages = kept_assets = routes = r2_assets = 0
    for v in ok.values():
        u = v["url"]
        if v.get("r2_key"):
            key = v["r2_key"]
            if key not in r2man or not (assets_dir / key).is_file():
                missing.append(f"{u}  ->  R2 {key} (not staged)")
            else:
                r2_assets += 1
            continue
        if urls.has_query(u, drop):
            key = urls.route_key_path(u, drop)
            tgt = rmap.get(key)
            # route-map values are extensionless for .html (clean-URL serving)
            hit = tgt and (
                (pub / tgt.lstrip("/")).is_file()
                or (pub / (tgt.lstrip("/") + ".html")).is_file()
            )
            if not hit:
                missing.append(f"{u}  ->  route {key}")
            else:
                routes += 1
        else:
            rel = urls.dest_path(u, drop)
            p = pub / rel
            if not p.is_file() and (pub / (rel + ".html")).is_file():
                p = pub / (rel + ".html")      # file/dir name collision (see emit_repo)
            if not p.is_file() or p.stat().st_size == 0:
                missing.append(f"{u}  ->  {rel}")
            elif rel.lower().endswith(_HTML_EXT):
                pages += 1
            else:
                kept_assets += 1

    mixed: list[str] = []
    # anything a browser loads over http from an https page (reported, not failed:
    # old pages often embed images from long-gone hosts)
    insecure: list[str] = []
    sub_pat = re.compile(
        r'<(?:img|script|iframe|embed|source)\b[^>]*?\b(?:src|srcset)\s*=\s*["\']http://'
        r'|http:\\/\\/(?:www\.)?' + re.escape(cfg.origin_host),
        re.I,
    )
    pat = re.compile(
        r'(?:href|src|action)\s*=\s*["\']http://(?:www\.)?' + re.escape(cfg.origin_host),
        re.I,
    )
    for f in pub.rglob("*"):
        if f.suffix.lower() not in (".html", ".htm", ".php", ".css"):
            continue
        try:
            t = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if pat.search(t):
            mixed.append(str(f.relative_to(pub)))
        if sub_pat.search(t):
            insecure.append(str(f.relative_to(pub)))

    fns_router = (out_dir / "functions" / "[[path]].js").is_file()
    r2_bytes = sum(m.get("bytes", 0) for m in r2man.values())

    report = [
        f"# verify: {cfg.domain}",
        "",
        f"- generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- manifest records: {len(manifest)}  (200: {len(ok)}, errors: {len(errors)})",
        f"- non-200 statuses seen: {non200 or 'none'}",
        f"- emitted pages: {pages}  kept assets: {kept_assets}  "
        f"query snapshots resolved: {routes}",
        f"- R2 assets: {r2_assets} source URLs -> {len(r2man)} objects staged "
        f"({r2_bytes/1e6:.1f} MB)",
        f"- functions router present: {fns_router}  (route-map entries: {len(rmap)})",
        f"- MISSING in build: {len(missing)}",
        f"- mixed-content (http://{cfg.origin_host}) in output: {len(mixed)}",
        f"- pages loading something over http: {len(insecure)}",
        "",
    ]
    if missing:
        report += ["## missing", "", *[f"- {m}" for m in missing[:500]], ""]
    if mixed:
        report += ["## mixed-content files", "", *[f"- {m}" for m in mixed[:500]], ""]
    if insecure:
        report += ["## loads over http", "", *[f"- {m}" for m in insecure[:500]], ""]
    if errors:
        report += ["## crawl errors", "",
                   *[f"- {e.get('requested')}: {e.get('error')}" for e in errors[:200]], ""]

    arch.mkdir(parents=True, exist_ok=True)
    (arch / "verify-report.md").write_text("\n".join(report), encoding="utf-8")

    clean = not missing and not mixed
    log("\n".join(report[1:12]))
    log(f"verify {'PASS' if clean else 'ISSUES'} -> {arch / 'verify-report.md'}")
    return clean


def _load(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
