"""Assemble dist/<domain>/ from a completed crawl.

Outputs:
  dist/<domain>/public/      static site (HTML/CSS/JS/text + query snapshots)
  dist/<domain>/functions/   Pages Function router for legacy ?query URLs
  dist/<domain>/_assets/     binary assets staged for R2 upload (git-ignored)
  dist/<domain>/archive/     manifest, route-map, r2-manifest, verify report

When cfg.r2 is active, binary responses (images, downloads, ...) are NOT written
into public/; they go to _assets/<key>, references to them are rewritten to the
R2 public URL, and query-string binaries (e.g. ?t=getfile&id=N) are served by the
Function as a 302 to R2 (or a proxy fetch). When r2 is inactive, everything is
written into public/ as before and tracked with Git LFS.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from . import urls
from .config import SiteConfig
from .rewrite import rewrite_css, rewrite_html
from .store import RawStore

_TPL = Path(__file__).resolve().parent.parent / "templates"
_HTML_EXT = (".html", ".htm", ".php", ".phtml")
_FEED_TYPES = ("application/rss+xml", "application/atom+xml")


def _is_htmlish(content_type: str, data: bytes) -> bool:
    if content_type in ("text/html", "application/xhtml+xml"):
        return True
    if not content_type and b"<html" in data[:4000].lower():
        return True
    return False


def _decode(data: bytes) -> tuple[str, str]:
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), "cp1252"


def _r2_key(url: str, rec: dict, drop) -> str:
    p = urlsplit(url)
    ct = rec.get("content_type", "")
    disp = rec.get("content_disposition", "")
    if urls.has_query(url, drop):
        qs = dict(parse_qsl(p.query))
        ident = qs.get("id") or hashlib.sha1(
            urls.route_key_path(url, drop).encode("utf-8")
        ).hexdigest()[:10]
        base = p.path.strip("/").rsplit("/", 1)[0] or "root"
        fn = urls.disposition_filename(disp)
        if fn:
            safe = re.sub(r"[^A-Za-z0-9._-]+", "_", fn).strip("_")
            return f"{base}/_getfile/{ident}-{safe}"
        return f"{base}/_getfile/{ident}.{urls.ext_for(ct, disp, url)}"
    key = p.path.lstrip("/")
    name = key.rsplit("/", 1)[-1]
    if "." not in name:
        key += "." + urls.ext_for(ct, disp, url)
    return key


def build(cfg: SiteConfig, work_dir: Path, out_dir: Path, log=print) -> dict:
    work_dir, out_dir = Path(work_dir), Path(out_dir)
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    store = RawStore(work_dir / "raw")
    drop = cfg.crawl.drop_query_params
    r2_on = cfg.r2.active
    keep_ct = set(cfg.r2.keep_content_types)

    pub = out_dir / "public"
    assets_dir = out_dir / "_assets"
    for d in (pub, out_dir / "functions", assets_dir):
        if d.exists():
            shutil.rmtree(d)
    pub.mkdir(parents=True)
    (out_dir / "archive").mkdir(parents=True, exist_ok=True)

    ok = {
        k: v for k, v in manifest.items()
        if v.get("status") == 200 and "sha256" in v
    }

    # ---- classify every 200 response -------------------------------------
    route_map: dict[str, str] = {}        # ?query HTML snapshot -> /_q/x.html
    asset_map: dict[str, str] = {}        # internal route-key   -> absolute R2 URL
    r2_manifest: dict[str, dict] = {}     # r2 key -> {sha256, content_type, bytes, src}
    dests: dict[str, str] = {}            # manifest key -> public/ rel path
    for k, v in ok.items():
        u = v["url"]
        ct = v.get("content_type", "")
        offload = r2_on and ct not in keep_ct and not (
            ct == "" and _is_htmlish(ct, store.get(v["sha256"])[:4000])
        )
        if offload:
            rel = _r2_key(u, v, drop)                    # path within the site
            key = f"{cfg.r2.prefix}/{rel}" if cfg.r2.prefix else rel   # bucket key
            asset_map[urls.route_key_path(u, drop)] = cfg.r2.base_url + "/" + rel
            r2_manifest[key] = {
                "sha256": v["sha256"],
                "content_type": ct or "application/octet-stream",
                "bytes": v.get("bytes", 0),
                "src": u,
            }
            disp = v.get("content_disposition", "")
            if disp and disp.isascii():
                r2_manifest[key]["content_disposition"] = disp
            v["r2_key"] = key
            v["r2_rel"] = rel
            continue
        if urls.has_query(u, drop):
            slug = urls.q_slug(u, drop, ct, v.get("content_disposition", ""))
            dests[k] = slug
            # map to the EXTENSIONLESS path for .html so Cloudflare's clean-URL
            # rule serves it inline (mapping to /foo.html triggers a 308 -> /foo,
            # which the Function would pass through and break URL preservation)
            served = slug[:-5] if slug.endswith(".html") else slug
            route_map[urls.route_key_path(u, drop)] = "/" + served
        else:
            dests[k] = urls.dest_path(u, drop)
    # A URL like /wiki/doku.php (file) can coexist with /wiki/doku.php/Welcome
    # (needs doku.php to be a DIRECTORY). Park the file at <name>.html: Pages
    # clean-URL serving maps /wiki/doku.php -> wiki/doku.php.html.
    _all = set(dests.values())
    _dirs = {d for r in _all for d in
             (r.rsplit("/", i)[0] for i in range(1, r.count("/") + 1))}
    for _k, _r in list(dests.items()):
        if _r in _dirs and not _r.endswith("/index.html"):
            dests[_k] = _r + ".html"
            print(f"  note: {_r} is also a directory; stored as {_r}.html")
    route_keys = set(route_map)

    # ---- content-path redirects seen during the crawl -------------------
    auto_redirects: list[tuple[str, str, int]] = []
    for v in manifest.values():
        if not v.get("redirected") or v.get("status") != 200:
            continue
        src = urls.route_key_path(v["requested"], drop)
        dst = urls.route_key_path(v["url"], drop)
        if src.rstrip("/") != dst.rstrip("/") and "?" not in src:
            auto_redirects.append((src, dst, 301))

    # ---- write kept files ---------------------------------------------------
    written = 0
    replaced = [0] * len(cfg.html_replacements)
    feeds: dict[str, str] = {}            # URL path -> content type
    for k, v in ok.items():
        if k not in dests:
            continue
        rel = dests[k]
        dest = pub / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = store.get(v["sha256"])
        ct = v.get("content_type", "")
        if ct in _FEED_TYPES:
            # feeds need absolute links, so only upgrade the site's own to https
            text, _ = _decode(data)
            if cfg.rewrite.https_internal:
                text = re.sub(
                    r"http://(?=(?:www\.)?" + re.escape(cfg.origin_host) + ")",
                    "https://", text,
                )
            dest.write_text(text, encoding="utf-8", newline="")
            # /feed/ is stored as feed/index.html, so name the type in _headers
            if rel.lower().endswith(_HTML_EXT) and not urls.has_query(v["url"], drop):
                feeds[urlsplit(v["url"]).path] = ct
        elif _is_htmlish(ct, data) or rel.lower().endswith(_HTML_EXT):
            text, enc = _decode(data)
            text = rewrite_html(text, v["url"], route_keys, cfg, asset_map)
            for i, r in enumerate(cfg.html_replacements):
                text, n = re.subn(r["pattern"], r["replace"], text)
                replaced[i] += n
            dest.write_text(
                text,
                encoding="utf-8", newline="",
            )
            v["emitted_encoding"] = enc
        elif rel.lower().endswith(".css"):
            text, _ = _decode(data)
            dest.write_text(
                rewrite_css(text, v["url"], route_keys, cfg, asset_map),
                encoding="utf-8", newline="",
            )
        else:
            dest.write_bytes(data)
        v["dest"] = rel
        written += 1

    for r, n in zip(cfg.html_replacements, replaced):
        log(f"  replacement matched {n} time(s): {r['pattern'][:50]}")
    if cfg.overlay:
        src = _TPL.parent / cfg.overlay
        if not src.is_dir():
            raise SystemExit(f"overlay directory not found: {src}")
        shutil.copytree(src, pub, dirs_exist_ok=True)

    # ---- stage R2 assets --------------------------------------------------
    staged_bytes = 0
    for key, meta in r2_manifest.items():
        p = assets_dir / key
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(store.get(meta["sha256"]))
        staged_bytes += meta["bytes"]
    if r2_manifest:
        (out_dir / "archive" / "r2-manifest.json").write_text(
            json.dumps(r2_manifest, indent=1, sort_keys=True), encoding="utf-8"
        )

    # ---- asset-only directory redirects (best-effort direct access) -----
    kept_url_paths = {
        urlsplit(v["url"]).path for k, v in ok.items() if k in dests
    }
    # Cloudflare Pages 308s any `/x.html` request to `/x` (clean URLs). To keep
    # the ORIGINAL `.html` URL in the browser, rewrite (status 200) it to the
    # clean path that serves the same file. Only when the file path == URL path.
    html_rewrites: list[tuple[str, str, int]] = []
    clean_targets: set[str] = set()
    for k, v in ok.items():
        if k not in dests:
            continue
        p = urlsplit(v["url"]).path
        rel = dests[k]
        if not p.lower().endswith(".html") or rel != p.lstrip("/"):
            continue
        clean = "/" + rel[: -len("index.html")] if rel.endswith("index.html") else "/" + rel[:-5]
        if any(c in p + clean for c in ":* \t"):
            continue
        html_rewrites.append((p, clean, 200))
        clean_targets.add(clean)

    if cfg.permalinks:
        html_rewrites += _permalink_rewrites(cfg, ok, dests, store, log)

    dir_redirects = (
        _asset_dir_redirects(cfg, kept_url_paths | clean_targets, ok, log) if r2_on else []
    )

    static_paths = [src for src, _ in dir_redirects] + [
        "/" + rel for rel in dests.values()
        if not rel.startswith("_q/") and not rel.lower().endswith(_HTML_EXT)
    ]
    _write_functions(cfg, out_dir, route_map, asset_map, log, static_paths)
    _write_redirects(cfg, pub, auto_redirects + html_rewrites, dir_redirects)
    _write_headers(cfg, pub, feeds)
    _write_404(cfg, pub)
    _write_meta(cfg, out_dir, work_dir, route_map, asset_map, r2_manifest,
                manifest, ok, staged_bytes)

    log(
        f"build: {written} files -> public/ | {len(route_map)} query snapshots | "
        f"{len(r2_manifest)} R2 assets ({staged_bytes/1e6:.1f} MB) | "
        f"{len(auto_redirects)} auto-redirects | {len(dir_redirects)} asset-dir rules"
    )
    return {
        "written": written,
        "routes": len(route_map),
        "r2_assets": len(r2_manifest),
        "r2_bytes": staged_bytes,
    }


_MAX_DIR_RULES = 60
_MAX_EXACT_RULES = 1500   # Pages: 2000 static rules total; leave room for .html + redirects


def _asset_dir_redirects(cfg, kept_url_paths: set[str], ok, log) -> list[tuple[str, str]]:
    """A FEW `_redirects` rules so a direct hit on an old (path-based) asset URL
    still resolves. Only for prefixes that contain offloaded assets and NO kept
    content (files or ?query routes). Cloudflare honours ~100 dynamic rules, so
    we collapse hard and cap. Correctness for embedded refs does not depend on
    these - HTML rewriting already points them at R2."""
    base = cfg.r2.base_url

    # Preferred: one EXACT rule per original asset URL path (Pages allows ~2000
    # static rules). Keeps hotlinks / direct hits on old image URLs working.
    exact_rules: dict[str, str] = {}
    for v in ok.values():
        rel = v.get("r2_rel")
        if not rel or "/_getfile/" in rel:
            continue
        src = urlsplit(v["url"]).path
        if not src or src in kept_url_paths or any(c in src for c in ":* \t"):
            continue
        exact_rules[src] = f"{base}/{rel}"
    if exact_rules and len(exact_rules) <= _MAX_EXACT_RULES:
        return sorted(exact_rules.items())
    if exact_rules:
        log(f"  ! {len(exact_rules)} exact asset rules > {_MAX_EXACT_RULES}; "
            f"falling back to collapsed prefix rules")

    asset_paths = sorted(
        "/" + v["r2_rel"] for v in ok.values()
        if v.get("r2_rel") and "/_getfile/" not in v["r2_rel"]
    )
    if not asset_paths:
        return []

    def kept_under(prefix: str) -> bool:
        return any(k.startswith(prefix) for k in kept_url_paths)

    wild: list[str] = []
    exact: list[str] = []
    for p in asset_paths:
        if any(p.startswith(w) for w in wild):
            continue
        segs = p.strip("/").split("/")
        if len(segs) == 1:                      # root-level file: exact rule only
            if not kept_under(p):
                exact.append(p)
            continue
        chosen = None
        for depth in range(1, len(segs)):
            cand = "/" + "/".join(segs[:depth]) + "/"
            if not kept_under(cand):
                chosen = cand
                break
        if chosen is None:
            continue                            # every ancestor has kept content -> skip
        wild = [w for w in wild if not w.startswith(chosen)]
        if not any(chosen.startswith(w) for w in wild):
            wild.append(chosen)

    # exact rules first (Cloudflare evaluates top-down; splat rules last)
    rules = [(p, f"{base}{p}") for p in sorted(exact)]
    rules += [(f"{d}*", f"{base}{d}:splat") for d in sorted(wild)]
    if len(rules) > _MAX_DIR_RULES:
        log(f"  ! {len(rules)} asset-dir rules -> capping at {_MAX_DIR_RULES}; "
            f"direct hits on the rest 404 (embedded refs still work via rewriting)")
        rules = rules[:_MAX_DIR_RULES]
    return rules


_MAX_ROUTE_RULES = 99     # Pages: 100 include + exclude rules; one is the exclude


def _route_rules(paths: list[str]) -> list[str]:
    """Fit the Function's include list within the Pages limit, collapsing
    pages under the same first path segment into one wildcard."""
    if len(paths) <= _MAX_ROUTE_RULES:
        return paths
    rules = set()
    for path in paths:
        parts = path.strip("/").split("/")
        rules.add(path if len(parts) == 1 else f"/{parts[0]}/*")
    if len(rules) <= _MAX_ROUTE_RULES:
        return sorted(rules)
    return ["/*"]


def _exclude_rules(static_paths: list[str], routed: list[str]) -> list[str]:
    """With a catch-all include, keep static files away from the Function:
    _redirects and _headers do not apply to what a Function serves, and each
    Function request counts against the daily limit."""
    rules = {"/_maps/*"}
    for path in static_paths:
        parts = path.strip("/").split("/")
        rule = path if len(parts) == 1 else f"/{parts[0]}/*"
        prefix = rule[:-1] if rule.endswith("/*") else None
        if any(r == rule or (prefix and r.startswith(prefix)) for r in routed):
            continue
        rules.add(rule)
    return sorted(rules)[:_MAX_ROUTE_RULES]


_SHARD_OVER = 3000        # larger route maps are split so the Function parses little


def _write_route_maps(maps: Path, route_map: dict) -> bool:
    """routes.json, or routes/<first byte of SHA-1(key)>.json for a big map.
    templates/functions_router.js must pick the shard the same way."""
    if len(route_map) <= _SHARD_OVER:
        (maps / "routes.json").write_text(
            json.dumps(route_map, sort_keys=True), encoding="utf-8"
        )
        return False
    shards: dict[str, dict] = {}
    for key, value in route_map.items():
        shard = hashlib.sha1(key.encode("utf-8")).hexdigest()[:2]
        shards.setdefault(shard, {})[key] = value
    (maps / "routes").mkdir(exist_ok=True)
    for shard, entries in shards.items():
        (maps / "routes" / f"{shard}.json").write_text(
            json.dumps(entries, sort_keys=True), encoding="utf-8"
        )
    return True


def _write_functions(cfg, out_dir: Path, route_map: dict, asset_map: dict, log,
                     static_paths: list[str]) -> None:
    # only ?query asset keys need the Function; path assets use _redirects / rewrites
    q_asset_map = {k: u for k, u in asset_map.items() if "?" in k}
    # no ?query URLs: no Function (an empty _routes.json include list is invalid)
    if not route_map and not q_asset_map:
        return
    pub = out_dir / "public"
    fns = out_dir / "functions"
    fns.mkdir(parents=True, exist_ok=True)
    # lookup tables ship as static JSON and are lazy-loaded by the Function
    maps = pub / "_maps"
    maps.mkdir(parents=True, exist_ok=True)
    sharded = _write_route_maps(maps, route_map)
    (maps / "assets.json").write_text(
        json.dumps(q_asset_map, sort_keys=True), encoding="utf-8"
    )

    tpl = (_TPL / "functions_router.js").read_text(encoding="utf-8")
    js = (
        tpl.replace("__GETFILE_MODE__", json.dumps(cfg.r2.getfile_mode))
        .replace("__SHARDED__", json.dumps(sharded))
        .replace("__DROP__", json.dumps(sorted({d.lower() for d in cfg.crawl.drop_query_params})))
    )
    (fns / "[[path]].js").write_text(js, encoding="utf-8", newline="\n")

    routed = sorted(
        {key.split("?", 1)[0] or "/" for key in list(route_map) + list(q_asset_map)}
    )
    include = _route_rules(routed)
    exclude = _exclude_rules(static_paths, routed) if include == ["/*"] else ["/_maps/*"]
    (pub / "_routes.json").write_text(
        json.dumps({"version": 1, "include": include, "exclude": exclude}, indent=2),
        encoding="utf-8",
    )
    log(
        f"  functions router: {len(include)} include paths | "
        f"routes.json {len(route_map)} entries | assets.json {len(q_asset_map)} entries"
    )


def _write_redirects(cfg, pub: Path, auto, dir_rules) -> None:
    exact: list[str] = []
    wild: list[str] = []
    seen: set[str] = set()

    def add(src: str, dst: str, code: int) -> None:
        if src in seen:
            return
        seen.add(src)
        (wild if "*" in src else exact).append(f"{src}  {dst}  {code}")

    for rd in cfg.redirects:
        add(rd.from_, rd.to, rd.code)
    for src, dst in dir_rules:
        add(src, dst, 302)
    for src, dst, code in auto:
        add(src, dst, code)

    # Cloudflare evaluates top-down; keep exact matches above splat rules
    if len(exact) > 1950 or len(wild) > 95:
        print(f"  ! _redirects has {len(exact)} static / {len(wild)} dynamic rules "
              f"(Cloudflare Pages limits: 2000 / 100) - some will be ignored!")
    lines = ["# generated by site-archiver", *exact, *wild]
    (pub / "_redirects").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_headers(cfg, pub: Path, feeds: dict[str, str]) -> None:
    text = (_TPL / "headers").read_text(encoding="utf-8")
    for path, ct in sorted(feeds.items()):
        text += f"\n{path}\n  ! Content-Type\n  Content-Type: {ct}; charset=utf-8\n"
    rules = sum(1 for line in text.splitlines() if line.startswith("/"))
    if rules > 100:
        print(f"  ! _headers has {rules} rules (Cloudflare Pages limit: 100)")
    if cfg.staging:
        text += "\n/*\n  X-Robots-Tag: noindex, nofollow\n"
    (pub / "_headers").write_text(text, encoding="utf-8")


def _write_404(cfg, pub: Path) -> None:
    # Without a 404.html, Cloudflare Pages serves /index.html with 200 for any
    # unmatched path. This archive should 404 what the original 404'd.
    if (pub / "404.html").exists():
        return
    (pub / "404.html").write_text(
        "<!doctype html><meta charset=utf-8><title>Not found</title>\n"
        f"<h1>404 - Not found</h1>\n<p>No archived page at this URL on "
        f"{cfg.domain}.</p>\n<p><a href=\"/\">Home</a></p>\n",
        encoding="utf-8",
    )


def _write_meta(cfg, out_dir, work_dir, route_map, asset_map, r2_manifest,
                manifest, ok, staged_bytes) -> None:
    arch = out_dir / "archive"
    (arch / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    (arch / "route-map.json").write_text(
        json.dumps(route_map, indent=2, sort_keys=True), encoding="utf-8"
    )

    if cfg.r2.active:
        # binaries live in R2; nothing in the repo needs LFS
        for stale in (out_dir / ".gitattributes",):
            if stale.exists():
                stale.unlink()
        gitignore = "node_modules/\n.wrangler/\n/_assets/\n.DS_Store\nThumbs.db\n"
    else:
        (out_dir / ".gitattributes").write_text(
            "\n".join(f"{p} filter=lfs diff=lfs merge=lfs -text" for p in cfg.lfs_patterns)
            + "\n",
            encoding="utf-8",
        )
        gitignore = "node_modules/\n.wrangler/\n.DS_Store\nThumbs.db\n"
    if cfg.source_dir:
        source = (_TPL.parent / cfg.source_dir).resolve()
        if source.is_relative_to(out_dir.resolve()):
            gitignore += f"/{source.relative_to(out_dir.resolve()).as_posix()}/\n"
    (out_dir / ".gitignore").write_text(gitignore, encoding="utf-8")
    (out_dir / "wrangler.toml").write_text(
        f'name = "{cfg.repo}"\n'
        f'pages_build_output_dir = "public"\n'
        f'compatibility_date = "{datetime.now(timezone.utc).strftime("%Y-%m-%d")}"\n',
        encoding="utf-8",
    )

    pages = sum(1 for v in ok.values()
                if str(v.get("dest", "")).lower().endswith(_HTML_EXT))
    kept_assets = sum(1 for v in ok.values() if v.get("dest") and
                      not str(v["dest"]).lower().endswith(_HTML_EXT))
    readme = (_TPL / "site_README.md").read_text(encoding="utf-8")
    repl = {
        "__DOMAIN__": cfg.domain,
        "__ORIGIN__": cfg.origin,
        "__REPO__": cfg.repo,
        "__ORG__": cfg.github_org,
        "__GENERATED__": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "__PAGES__": str(pages),
        "__ASSETS__": str(kept_assets),
        "__ROUTES__": str(len(route_map)),
        "__TOTAL__": str(len(manifest)),
        "__R2_ASSETS__": str(len(r2_manifest)),
        "__R2_MB__": f"{staged_bytes/1e6:.0f}",
        "__R2_BUCKET__": cfg.r2.bucket or "(unset)",
        "__R2_BASE__": cfg.r2.public_base or "(unset)",
    }
    for tok, val in repl.items():
        readme = readme.replace(tok, val)
    (out_dir / "README.md").write_text(readme, encoding="utf-8")


def _permalink_rewrites(cfg, ok, dests, store, log) -> list[tuple[str, str, int]]:
    """200 rewrites for permalinks, derived from anchors in the archived pages."""
    tmpl = cfg.permalinks["url"]
    prefix = cfg.permalinks["page_prefix"]
    anchor = re.compile(cfg.permalinks["anchor"])
    pages = []
    for k, v in ok.items():
        u = urlsplit(v["url"])
        if k not in dests or u.query or ";" in u.path or not u.path.startswith(prefix):
            continue
        # order 11 < 11,2 < 11,10 so the first page showing an id wins
        order = [int(n) for n in re.findall(r"\d+", u.path[len(prefix):])]
        pages.append((order, u.path, v))
    have = {urlsplit(v["url"]).path for k, v in ok.items() if k in dests}
    out: dict[str, str] = {}
    for _, path, v in sorted(pages, key=lambda t: t[0]):
        for ident in anchor.findall(store.get(v["sha256"]).decode("utf-8", "replace")):
            src = tmpl.format(id=ident)
            if src not in have:
                out.setdefault(src, path)
    log(f"  permalinks: {len(out)} rewrites from {len(pages)} pages")
    return [(src, dst, 200) for src, dst in out.items()]
