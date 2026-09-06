# Plan: PHP sites -> static, hosted on Cloudflare Pages, one repo per site

Status: tooling scaffolded and smoke-tested end to end 2026-09-03 (WSL2 Ubuntu,
Python 3.12). Runs in `~/site-archiver`. Full crawl of the reference site not yet
done. See RECOVERY.md for state and next steps.

Reference site: http://fabletlcmod.com/ - hand-rolled PHP, query-string routing
(`/?id=5`), plus a forum (`/forum`, phpBB-style), a wiki (`/wiki/`, **DokuWiki**),
and a gallery (`/gallery`), which are third-party packages.

---

## Decisions locked in (user Q&A, 2026-09-03)

| Area | Choice |
|---|---|
| Server access | Full (PHP source + files + DB dumps) - used to enumerate/verify, not as crawl target |
| Crawl target | Live production, with politeness delays |
| Sub-apps (forum/wiki/gallery) | Snapshot all of them as static HTML |
| URL fidelity | Exact, including query strings like `/?id=5` |
| Scale | 6-20 sites, similar vintage |
| Tooling | Python |
| Repos | One GitHub org: `site-archiver` (tooling) + one repo per site |
| Deploy | Cloudflare Pages <-> GitHub integration (push = deploy) |
| Binary assets | **Cloudflare R2** (images + downloads). Repo is HTML/CSS/text only - no LFS. (Superseded the original "Git LFS" choice on 2026-09-05 once the reference site measured ~859 MB / 636 MB of it binary - LFS on GitHub free tier can't sustain that with per-deploy repo clones.) LFS path is still in the tool for `r2.public_base`-empty sites. |
| HTML changes | Minimal - fix only what breaks HTTPS / internal linking |
| Cloudflare | User owns the account; domains NOT yet on Cloudflare (nameserver migration needed per domain) |

---

## Pipeline

```
crawl  ->  build (emit repo)  ->  verify  ->  upload-assets (R2)  ->  publish
```

State between stages lives in a per-site working dir:
`work/<domain>/` = `raw/` (content-addressed store) + `manifest.json` + `frontier.json`.
Emitted per-site repo: `dist/<domain>/` (HTML/CSS/text). Binary assets staged for
R2 in `dist/<domain>/_assets/` (git-ignored) + `archive/r2-manifest.json`.

---

## Binary assets -> Cloudflare R2

`build` classifies every 200 response by content-type. Anything not in
`r2.keep_content_types` (defaults: html, css, js, xml, json, svg) is treated as a
binary asset:

- **not** written into `public/`; instead staged to `dist/<domain>/_assets/<key>`
  and recorded in `archive/r2-manifest.json` (`key -> {sha256, content_type, bytes, src}`).
- every HTML/CSS reference to it is rewritten to the absolute R2 URL
  (`r2.public_base` + `/` + key).
- **path assets** (`/gallery/d/x.jpg`) keep their path as the R2 key; asset-only
  directories also get a wildcard `_redirects` rule so a direct hit still resolves.
- **query assets** (`/forum/index.php?t=getfile&id=N`) are served by the Pages
  Function: `ASSET_MAP[key]` -> 302 to R2 (`r2.getfile_mode: redirect`) or a
  proxy `fetch` that keeps the URL bar (`proxy`). Filename comes from the crawl's
  `Content-Disposition`, else `<id>.<ext-from-content-type>`.

`archiver upload-assets <domain>` pushes `_assets/` to the bucket via R2's
S3 API (boto3; `pip install 'site-archiver[r2]'`; env `R2_ACCOUNT_ID`,
`R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`). Re-runs skip objects already present.

When `r2.public_base` is empty the whole mechanism is off: binaries go into
`public/` and are Git-LFS-tracked as originally planned.

---

## The one genuinely hard problem: `/?id=5`

Cloudflare Pages resolves static assets by path only - query strings are ignored,
so `/?id=5` would just serve the homepage `index.html`. To preserve those URLs
exactly we generate a Cloudflare Pages Function router:

- During the crawl, every distinct query-string URL is saved to a stable path,
  e.g. `/_q/utilities__id-5-<hash8>.html`, recorded in `route-map.json`
  (`"/?id=5" -> "/_q/utilities__id-5-<hash8>.html"`).
- `build` renders `functions/[[path]].js`: it canonicalizes the request
  (drop session params, sort the rest, exactly matching the Python side), looks
  the key up in the embedded route map, and if found serves the mapped file via
  `env.ASSETS.fetch()`. Otherwise `next()` -> normal static serving.
- `public/_routes.json` restricts the Function to just the handful of pathnames
  that actually have query-string variants (usually only `/`), so there is no
  perf cost on the static case.

This is the only piece of runtime code per site. Everything else is flat files.

Other legacy redirects (moved paths, `index.php` -> `/`, content-path 301s
observed during the crawl) go in `public/_redirects`.

---

## `site-archiver` repo layout

```
site-archiver/
  archiver/
    cli.py         # `archiver` CLI: crawl / build / verify / publish / list / paths
    config.py      # per-site YAML -> dataclasses
    urls.py        # URL canonicalization, url->file mapping, query-route keys, slugs
    store.py       # content-addressed raw-response store
    crawl.py       # BFS crawler: politeness, dedupe, link extraction, manifest
    rewrite.py     # REGEX-based, document-preserving HTML/CSS URL rewriting (+ R2 asset_map)
    emit_repo.py   # assemble dist/<domain>/ (public/, functions/, _assets/, _redirects, meta)
    r2.py          # `archiver upload-assets` - push _assets/ to R2 via S3 API (boto3)
    verify.py      # check every source 200 URL resolves (public/ or staged R2); mixed-content scan
    publish.py     # git init (+ LFS only if R2 inactive) + commit; optional `gh repo create --push`
  sites/
    fabletlcmod.com.yaml
    <domain>.yaml ...
  templates/
    functions_router.js   # __ROUTE_MAP__ / __DROP__ placeholders
    site_README.md         # __TOKENS__ for the per-site repo README + CF checklist
  work/   <- gitignored, per-site crawl state
  dist/   <- gitignored, emitted per-site repos
```

### Per-site config (`sites/<domain>.yaml`)

```yaml
domain: fabletlcmod.com
origin: http://fabletlcmod.com
github_org: REPLACE-ME-ORG          # <-- set once the org name is known
repo_name: fabletlcmod-com
seeds: ["/", "/?id=5", "/?id=6", "/wiki/", "/forum/", "/gallery/"]
url_enumeration: []                 # optional SQL run against your DB dump to list every URL
crawl:
  delay_ms: 750
  max_pages: 60000
  drop_query_params: [PHPSESSID, sid, s, sort, order, start_from, view, mode, st, sk, hilit]
  exclude_paths: ["*action=edit*", "*Special:*", "*/posting.php*", ...]
rewrite:
  https_internal: true
  keep_external_http: true
  neutralize_forms: true
lfs_patterns: ["*.zip","*.7z","*.rar","*.exe","*.msi","*.bin","*.iso","*.pdf"]
redirects:
  - { from: /index.php, to: /, code: 301 }
```

---

## Per-site repo output (`dist/<domain>/`)

```
<domain>/
  public/                  # committed to git
    index.html  styles.css  ...
    wiki/**  forum/**  gallery/**   (HTML pages only)
    _q/*                   # query-string snapshots (.html, and .zip/.jpg/... before R2 was added)
    _redirects  _headers  _routes.json
  functions/
    [[path]].js            # query router: ?query HTML -> _q/ snapshot; ?query binary -> 302 R2
  _assets/                 # GIT-IGNORED: binaries staged for `archiver upload-assets` -> R2
    gallery/d/**  forum/_getfile/**  ...
  archive/
    manifest.json          # provenance: every source URL, status, checksum, dest / r2_key
    route-map.json
    r2-manifest.json       # r2 key -> {sha256, content_type, bytes, src}
    verify-report.md
  wrangler.toml            # `npx wrangler pages dev public` for local preview
  README.md                # provenance + exact R2 + Cloudflare setup checklist
```

---

## Crawler behavior

- Seeds: config `seeds` + `/sitemap.xml` if present + `--seed-file` (URLs/paths
  produced by running `url_enumeration` SQL against your DB dump).
- Link extraction: `a/@href`, `link/@href`, `script/@src`, `img/@src|@srcset`,
  `source/@src|@srcset`, `iframe/@src`, `area/@href`, `embed/@src`, `object/@data`,
  `video/@poster`, plus `<base href>`. Forms (POST targets) are not followed.
- Same-origin only (apex and `www.` both treated as internal). External refs are
  recorded, never fetched.
- Normalization / loop prevention: lowercase host, resolve dot-segments, drop
  `drop_query_params`, sort remaining params, strip fragments, apply
  `exclude_paths` globs. Hard caps: `max_pages`, `--limit`.
- Resumable: `manifest.json` + `frontier.json` are checkpointed every 25 fetches;
  re-running `archiver crawl <domain>` continues where it stopped
  (`--fresh` to start over).
- Sub-apps need no special logic - the uniform crawler snapshots whatever
  phpBB / MediaWiki / Coppermine serves logged-out. Expect 1-2 rounds of tuning
  `exclude_paths` per forum (print views, quote links, per-session URLs are the
  usual explosion sources).
- Assets incl. binaries downloaded to `public/downloads/**`; anything matching
  `lfs_patterns` is committed via Git LFS.
- Encoding: bytes preserved; HTML re-saved as UTF-8 only when it already decoded
  as UTF-8, otherwise left as cp1252 bytes and declared via `_headers`.
- Politeness: identifiable User-Agent, sequential fetches, 750 ms delay (tunable).
  You own the servers, so allowlist the crawler / relax the WAF for the run.

---

## Rewrite pass (deliberately minimal, regex-based, no DOM reparse)

Only these are touched; everything else is byte-for-byte:

1. `href` / `src` / `srcset` / `poster` / `data` / `action` attributes and CSS
   `url(...)` values.
2. First-party absolute or protocol-relative URLs -> root-relative (`/path`),
   which also drops `http:` so HTTPS just works.
3. Query-string internal links -> kept as `/path?params` (root-relative); the
   Pages Function resolves them, so old inbound links keep working too.
4. Session IDs stripped from any surviving in-page URLs.
5. Third-party URLs: left exactly as authored (`keep_external_http`).
6. `<form>` with `method=post` or an action pointing at search/login/register/
   posting/profile gets `onsubmit="return false" data-archived="1"` - markup
   otherwise untouched. (A real client-side search index via Pagefind is an easy
   later add and needs no URL changes.)

---

## Verification gate (per site, before publish)

`archiver verify <domain>`:
- every original 200 URL resolves to a non-empty file in `public/`
  (query URLs checked through `route-map.json`);
- lists query routes, page count, asset count, missing files;
- scans emitted HTML for surviving `http://<origin-host>` (mixed content);
- writes `dist/<domain>/archive/verify-report.md`.

Deep verification (`wrangler pages dev` + re-crawl + DOM-text diff) is a planned
`--deep` flag - see RECOVERY.md TODO.

---

## Cloudflare setup - per site (manual; the exact checklist is generated into each `dist/<domain>/README.md`)

1. Add the domain as a zone (Free plan). Copy the two assigned nameservers.
2. At the registrar: replace nameservers; wait for activation.
3. Pages -> Create project -> connect the site's GitHub repo. Production branch
   `main`, build command empty, output directory `public`, root `/`.
4. First deploy lands on `<project>.pages.dev` - smoke-test there.
5. Pages -> Custom domains -> add apex + `www`.
6. SSL/TLS: Full; Always Use HTTPS on; Automatic HTTPS Rewrites on.
7. Post-cutover: `archiver verify <domain> --against-live https://<domain>` (planned).

Recommended order: build + verify on `pages.dev` first, then migrate nameservers,
then attach the custom domain - keeps each cutover to minutes.

---

## Per-site iteration workflow

```
# 1. add sites/<domain>.yaml  (set r2.bucket + r2.public_base)
archiver crawl         <domain>   # snapshot + manifest (resumable). Sample with --limit first!
archiver build         <domain>   # -> dist/<domain>/ (public/ + _assets/)
archiver verify        <domain>   # coverage report; tune yaml; repeat
archiver upload-assets <domain>   # push _assets/ -> R2  (needs R2_* env vars)
archiver publish       <domain> --create --org <ORG>
# 2. do the R2 + Cloudflare checklist from dist/<domain>/README.md
```

Always `crawl --limit 300` and eyeball the manifest for crawl traps
(`t=error`, cache-busted `rand=`, combinatorial `g2_return`-style params)
before starting a full unattended crawl - see the INCIDENT notes in RECOVERY.md.

`fabletlcmod.com` is the reference implementation - it exercises every case
(query-string routing, forum, wiki, gallery, binary downloads, cp1252,
table-soup HTML). Get it fully green, then the rest are mostly config.

---

## Expect to iterate on

- Forum crawl size - biggest unknown; tune `exclude_paths` per forum package.
- Wiki - keep article / `Category:` / `Talk:` namespaces; exclude `action=`,
  `Special:`, `oldid=`.
- Gallery - Coppermine `pos=` / slideshow params cause loops; normalize hard.
- Login-gated content - captured as the logged-out view only.
- Dead search / forms - inert in v1.
- Trailing-slash canonicalization - lock via `_redirects` if originals disagree
  with Pages defaults.
- Route-key param encoding must stay identical between `urls.py` and
  `functions_router.js` (both use percent-encoding via `quote(safe='')` /
  `encodeURIComponent`).

---

## What Claude can / cannot do

Can: build the tool, run crawls, generate and push site repos, write the exact
per-site Cloudflare checklists, run verification.

Cannot (account-scoped / ToS / registrar): create Cloudflare zones, accept
Cloudflare or GitHub org terms, change nameservers at registrars. The user does
these; Claude supplies step-by-step instructions.
