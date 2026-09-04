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
| Large files | Git LFS in each site repo |
| HTML changes | Minimal - fix only what breaks HTTPS / internal linking |
| Cloudflare | User owns the account; domains NOT yet on Cloudflare (nameserver migration needed per domain) |

---

## Pipeline

```
crawl  ->  build (emit repo)  ->  verify  ->  publish
```

State between stages lives in a per-site working dir:
`work/<domain>/` = `raw/` (content-addressed store) + `manifest.json` + `frontier.json`.
Emitted per-site repo: `dist/<domain>/`.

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
    rewrite.py     # REGEX-based, document-preserving HTML/CSS URL rewriting
    emit_repo.py   # assemble dist/<domain>/ (public/, functions/, _redirects, _headers, meta)
    verify.py      # check every source 200 URL resolves in the build; mixed-content scan
    publish.py     # git init + LFS + commit; optional `gh repo create --push`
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
  public/
    index.html  styles.css  ...
    wiki/**  forum/**  gallery/**
    downloads/**            # LFS-tracked
    _q/*.html               # query-string snapshots
    _redirects  _headers  _routes.json
  functions/
    [[path]].js             # query-string router (route map embedded)
  archive/
    manifest.json           # provenance: every source URL, status, checksum, dest
    route-map.json
    verify-report.md
  .gitattributes            # LFS patterns
  wrangler.toml             # `npx wrangler pages dev public` for local preview
  README.md                 # provenance + exact Cloudflare setup checklist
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
# 1. add sites/<domain>.yaml
archiver crawl   <domain>          # snapshot + manifest (resumable)
archiver build   <domain>          # -> dist/<domain>/
archiver verify  <domain>          # diff report; tune yaml; repeat
archiver publish <domain> --create --org <ORG>
# 2. do the Cloudflare checklist from dist/<domain>/README.md
```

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
