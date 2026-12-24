# SESSION RECOVERY

Read this first if the session was lost. Full design is in `PLAN.md`.

**Canonical location:** `~/site-archiver` (`/home/jon/site-archiver`) inside
WSL2 Ubuntu-24.04. This is the git repo to work in and push from (git/GitHub
auth is already configured in WSL). Run everything from a WSL shell, not
Windows PowerShell. There is no Windows copy any more; a throwaway one existed
at `D:\claude\site-archiver` during initial scaffolding and was removed.
From Windows the tree is reachable at
`\\wsl.localhost\Ubuntu-24.04\home\jon\site-archiver`.

## What this project is

Convert 6-20 old hand-rolled PHP websites into static sites with identical URLs,
hosted on Cloudflare Pages, one GitHub repo per site, driven by the reusable
Python tool in this directory (`site-archiver`).

Reference site: http://fabletlcmod.com/ (custom PHP + `/?id=N` routing + phpBB-ish
`/forum` + MediaWiki-ish `/wiki/` + `/gallery`).

## Locked decisions (user Q&A, 2026-09-03)

- Full server + DB access exists, BUT the crawler targets LIVE production. Server
  access is for URL enumeration (SQL -> `url_enumeration` in the site YAML) and
  completeness verification only.
- Snapshot forum + wiki + gallery as static HTML (one uniform crawler).
- Preserve URLs EXACTLY, including query strings (`/?id=5`).
- ~6-20 sites, similar vintage.
- Tooling in Python.
- One GitHub org: this tooling repo + one repo per site. Repo name convention:
  domain with dots -> hyphens, e.g. `fabletlcmod.com` -> `fabletlcmod-com`.
- Deploy via Cloudflare Pages <-> GitHub integration (push = deploy),
  output dir `public`, no build command.
- Binary assets (images + downloads) -> **Cloudflare R2**, NOT Git LFS.
  (Changed 2026-09-05: the reference site is ~859 MB, 636 MB of it binary;
  LFS on GitHub free tier can't take that with per-deploy repo clones.
  User picked "R2 for downloads + images"; repo = HTML/CSS/text only.
  The tool still supports LFS when `r2.public_base` is empty.)
- Attachments keep their real filenames via a Content-Disposition-capturing
  re-crawl (user asked for this).
- HTML rewriting is minimal / document-preserving (regex, not a DOM reparse).
- User is the Cloudflare account owner. Domains are NOT on Cloudflare yet -
  nameserver migration per domain is required and only the user can do it.

## STILL NEEDED FROM THE USER

RESOLVED 2026-12-20 (kept for history):
- GitHub org = `wetnun`. Tooling repo `wetnun/site-archiver`; site repo
  `wetnun/fabletclmod` (sic - user's spelling; the domain is fabletlcmod.com).
  `dist/<domain>/` is its own git repo (user did `git init` + first push); the
  tooling repo git-ignores `dist/`. `archiver build` never touches `.git`.
- ONE shared R2 bucket `old-sites` for all sites; per-site key prefix
  (`r2.key_prefix: fabletlcmod.com`). TEST public URL = the bucket's r2.dev
  managed domain `https://pub-55b43e9b8d624769bc634e7f87252764.r2.dev` (enabled
  via API 2026-12-20; r2.dev is rate-limited -> swap for a custom domain at
  cutover, then rebuild+republish; keys don't change so NO re-upload).
- Testing happens on `<project>.pages.dev` (no domain needed). `staging: true`
  in the site YAML emits `X-Robots-Tag: noindex`; set false for cutover build.
- Credentials: git-ignored `auth.json` at the repo root:
  `{"cloudflare": "<cfut_ user/account token>", "account_id": "...",
  "r2_access_key": "...", "r2_secret_key": "..."}`. `archiver/r2.py` reads R2
  creds from env OR auth.json. NEVER commit/print it. Cloudflare account id
  `536d909140cb5fbfaf10a8d20685a380`. The Global API Key (`cfk_`) was once put
  there by mistake - user told to roll it.
- Pages "Git integration" project must be created by the user in the dashboard
  (GitHub OAuth app can't be authorised via API). Connect `wetnun/fabletclmod`,
  build command: none, output dir: `public`.

STILL OPEN:
- Optional: DB SQL to enumerate every content URL, per site -> `url_enumeration:`.
- Confirmation that logged-out snapshots of forum/wiki are acceptable (assumed yes).

## CURRENT STATE (2026-09-06)

- `site-archiver` runs in WSL2 (`~/site-archiver`, Ubuntu 24.04, Python 3.12.3),
  venv `.venv`, `pip install -e .` done. git `main`, `core.autocrlf=false`,
  `work/` + `dist/` git-ignored. `git` 2.43 with GitHub auth set up. `gh` NOT
  installed. Latest commit ~`96885ff`.
- **Node v24.20.0 + npm 11.19 + wrangler 4.129** installed USER-SPACE at
  `~/.local/node` (PATH line in `~/.profile` and `~/.bashrc`; no sudo, apt's
  old node 18 left untouched). `npm i -g` needs
  `--allow-scripts=esbuild,workerd` (npm 11 blocks lifecycle scripts;
  `workerd` postinstall fetches the 150 MB local runtime).
- **Pages Function verified** via `wrangler pages dev` against the real build:
  `/?id=5` and `?t=msg&th=N` serve inline with the URL preserved; param
  reordering + session-param drop match; `?t=getfile` -> 302 to R2; image
  paths -> 302 to R2; unknown path -> 404; `/wiki/` -> 301. To re-run:
  `cd dist/fabletlcmod.com && PATH=$HOME/.local/node/bin:$PATH wrangler pages dev
  --port 8788 --ip 127.0.0.1` (run as a tracked bg task, not `nohup &` - that
  dies when the wsl command returns).
- **fabletlcmod.com is crawled, built, and verified PASS.** 4 crawls total
  (see INCIDENT). Crawl #4 (header-capturing) is the good one:
  13,958 records, frontier drained, NO traps, NO 500s/timeouts. Crawl #3's
  4,291 "500s" were transient origin errors under load - those attachments are
  actually fine.
- Build output at `dist/fabletlcmod.com/`:
  - `public/` ~273 MB, 6,915 files = 496 path HTML pages + 6,570 `_q/` query
    snapshots + 9 kept CSS/JS + `_maps/{routes,assets}.json` + `_redirects`
    (9 asset-dir rules) + `_routes.json` (15 include paths).
  - `functions/[[path]].js` ~2 KB - lazy-loads `_maps/*.json`, isolate-cached.
  - `_assets/` (git-ignored) ~1.3 GB, 5,112 objects for R2 - images + downloads,
    all 5,306 `?t=getfile` attachments have real filenames from Content-Disposition.
  - `archive/{manifest,route-map,r2-manifest,verify-report}.json/.md`.
- verify PASS: 0 missing, 0 mixed-content.
- Total live content measured: 1,854 MB (860 img / 739 downloads / 253 HTML).

### NEXT ACTIONS (in order)

1. DONE - Function verified locally with wrangler (see state above).
2. DONE - org/bucket/r2.dev settled (see above); key_prefix + staging flag added.
3. 2026-12-20: `archiver upload-assets fabletlcmod.com` run (5,112 objects, 1.3 GB,
   8 threads, skips existing; log in `work/upload.log`). Re-run is idempotent.
4. Commit the rebuilt `dist/fabletlcmod.com` (links now point at the r2.dev URL
   with the `fabletlcmod.com/` prefix) and push it (user approves the push).
5. User does the Cloudflare + R2 setup from `dist/fabletlcmod.com/README.md`.
6. RESOLVED: `/wiki/ -> /wiki/doku.php 301` is fine - `doku.php` with no query
   serves the DokuWiki start page (200). Left as-is.

### Residual risks / not yet done

- The Pages **Function** is only statically reviewed - no `wrangler`/deploy test
  yet (see action 1). `canonKey()` (JS) vs `urls._filtered_sorted_q` (Py) must
  stay in sync - both now also drop param names with whitespace or >40 chars.
- 273 MB repo / 6,915 files: under Pages' 20k-file limit, fine, but each deploy
  clones it. Acceptable; watch if more sites are bigger.
- Snapshots still contain links to excluded URLs (`t=search`, `t=finduser`,
  `feed.php`); these 404 on click. Cosmetic; could neutralize in a later pass.
- `emitted pages: 496` seems low vs 6,570 query snapshots - expected here
  (this site is almost entirely `?query`-routed), but sanity-check per site.

### fabletlcmod.com facts learned

- Wiki = **DokuWiki** (`/wiki/doku.php?id=ns%3Apage`). Forum = **FUDforum**
  (`/forum/index.php?t=msg&th=N&start=M`; `t=` is the view type). Gallery =
  **Gallery2** (`/gallery/main.php?g2_view=...`, `/gallery/v/<album>/`,
  `/gallery/d/<id>/<file>` for image data).
- Forum has ~4,300+ real threads (`th` up to 11139) and ~3,100+ attachments
  (`id` up to 12027); ~69% of `t=getfile` links are dead (500, 0 bytes).
- AUTO-REDIRECT BUG STILL OPEN: build emits `/wiki/ -> /wiki/doku.php 301` and
  `/gallery/ -> /gallery/main.php 301`. Gallery one is fine. Verify the wiki one
  doesn't break `/wiki/` as an entry point; if it does, suppress auto-redirects
  whose target is a bare `*.php` front controller in `emit_repo`.

## HOW TO RESUME

### 1. Environment (WSL2 Ubuntu; venv already created)

```
cd ~/site-archiver
python3 -m venv .venv           # only if .venv is missing
source .venv/bin/activate
pip install -e .                # only if `archiver` is missing
archiver list
```

If `python3 -m venv` errors, `sudo apt install -y python3.12-venv`.
The examples below assume the venv is activated; otherwise prefix with
`./.venv/bin/python -m archiver ...`.

### 2. Run the reference site

```
archiver crawl         fabletlcmod.com     # resumable; --fresh to restart, --limit N to sample
archiver build         fabletlcmod.com     # -> dist/fabletlcmod.com/ (public/ + _assets/)
archiver verify        fabletlcmod.com     # read dist/fabletlcmod.com/archive/verify-report.md
archiver upload-assets fabletlcmod.com --dry-run   # then without --dry-run once R2_* env is set
```

Iterate: tune `sites/fabletlcmod.com.yaml` (`exclude_paths`, `drop_query_params`,
`crawl.max_per_signature`), re-crawl, re-build, re-verify until clean.

### 3. Publish (after the org name is known)

```
archiver publish fabletlcmod.com --create --org <ORG>     # needs `gh` (not installed) or manual push
# without gh: `archiver publish` prints the git remote add + push commands
```

### 4. R2 + Cloudflare (user does this)

Follow the generated checklist in `dist/fabletlcmod.com/README.md`: create the R2
bucket + public domain, `archiver upload-assets`, then add the Cloudflare zone,
connect Pages to the repo, migrate nameservers, attach the custom domain.

## KEY FILE / DATA LOCATIONS

- Per-site config:      `sites/<domain>.yaml`
- Crawl state (gitignored): `work/<domain>/manifest.json`, `work/<domain>/frontier.json`,
  `work/<domain>/raw/<sha2>/<sha256>`
- Emitted repo (gitignored): `dist/<domain>/`
- Provenance for a built site: `dist/<domain>/archive/manifest.json` + `route-map.json`

## KEY TECHNICAL NOTES

- `/?id=5` preservation: `build` emits `functions/[[path]].js` + `public/_routes.json`.
  The Function canonicalizes the request (drop session params, sort remaining,
  percent-encode) and serves the matching `/_q/<slug>.html` via
  `env.ASSETS.fetch()`; non-matching requests fall through to `next()`.
  The canonicalization in `archiver/urls.py` and `templates/functions_router.js`
  MUST stay byte-identical - change them together.
- URL -> file mapping (`archiver/urls.py`): trailing slash -> `index.html`;
  extensionless -> `.html`; keep `.php` / `.css` / image extensions as-is;
  query URLs -> `_q/<sanitized>-<sha1_8>.<ext>` where `<ext>` comes from the
  response content-type / Content-Disposition (`urls.ext_for`) - NOT always
  `.html` any more.
- Rewrite (`archiver/rewrite.py`) only edits href/src/srcset/poster/data/action
  attrs + CSS `url()`. Internal absolute -> root-relative; externals untouched;
  search/login/post `<form>`s get `onsubmit="return false"`. Also: internal refs
  whose route-key is in `asset_map` -> absolute R2 URL.
- **R2 offload** (`archiver/emit_repo.py`, active when `r2.public_base` set):
  every 200 response whose content-type is not in `r2.keep_content_types` is
  staged to `dist/<domain>/_assets/<key>` (git-ignored) + `archive/r2-manifest.json`
  instead of `public/`. Path assets keep their path as the R2 key; `?query`
  binaries get `<dir>/_getfile/<id>-<dispositionname>` or `<id>.<ext>`. HTML refs
  are rewritten to `r2.public_base + '/' + key`. `?query` binaries are served by
  the Pages Function (`ASSET_MAP`) as 302 -> R2 (`r2.getfile_mode`, or `proxy`).
  Asset-only directories also get wildcard `_redirects` rules for direct hits.
  `archiver upload-assets <domain>` pushes `_assets/` to R2 via the S3 API
  (boto3; `R2_ACCOUNT_ID` / `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY`).
- The two canonicalizers that MUST stay byte-identical: `urls.route_key_path`
  (Python) and `canonKey()` in `templates/functions_router.js` (JS).
- Encoding: HTML re-saved UTF-8 only if it decoded clean as UTF-8; else kept as
  cp1252 bytes + charset declared in `public/_headers`.
- Content-path redirects observed during crawl (requested != final, beyond a
  trailing slash) are auto-added to `public/_redirects`.

## INCIDENT: first full crawl hit a crawl trap (2026-09-04)

`archiver crawl fabletlcmod.com --fresh` ran ~23h overnight and consumed the
entire `max_pages: 60000` budget with **371,453 URLs still queued** - i.e. it
never got close to finishing. Breakdown of what got fetched: real content
(`t=msg` threads ~6.5k, `t=getfile` attachments ~2.8k, DokuWiki pages ~357) was
a small fraction; the rest was crawl-trap junk:

- `t=error` (27k+ hits) - FUDforum's generic error page. Each error page's own
  markup contains further malformed/stateful links, so following them
  self-perpetuates. Root cause of most of the blowup.
- `t=selmsg`, `t=showposts`, `t=finduser` - "jump to date" / per-user-post /
  user-search views; combinatorial over date x forum, not real content.
- `t=tree` - a duplicate flat-tree rendering of a thread already captured via
  `t=msg`.
- `feed.php` - redundant RSS/Atom per thread.
- Gallery2 (`gallery/main.php`): `g2_return` (a URL-encoded "return to X"
  param) made otherwise-identical pages look distinct for every referring
  context - the real combinatorial multiplier. `g2_controller=exif.*`,
  `g2_view=core.UserAdmin/UserLogin/Register/search.*/rss.*/comment.*` are
  non-content actions, not photos/albums.
- DokuWiki `/wiki/lib/exe/indexer.php` - fulltext-index AJAX endpoint called
  with a cache-busting random number appended -> infinite unique URLs.

**Fix applied** (commit after `399eccf`): added the above to `exclude_paths`,
added `g2_return`/`g2_GALLERYSID` to `drop_query_params`, dropped `max_pages`
to 20000 (real content is expected to be a few thousand pages, so the crawl
should now terminate naturally well under that ceiling). Re-ran with `--fresh`
since the poisoned 371k-URL frontier wasn't worth resuming from.

**Lesson for the next site:** run a short `--limit 200-500` sample first and
grep the manifest for `t=error`/high-count query-param signatures (see the
one-liner in this section's git history / conversation) before committing to
a full unattended crawl - a forum's error/search/date-jump/permalink-in-context
features are the recurring trap shape, not a one-off to this site.

### Round 2: the circuit breaker itself under- and over-shot (2026-09-05)

Added `crawl.max_per_signature` (default 3000, see `archiver/urls.signature` +
`archiver/crawl.py`) as a generic safety net: cap fetches per (path + sorted
query-PARAM-NAMES) shape, log loudly, keep going instead of burning the whole
`max_pages` budget blind. Re-ran `--fresh` with the round-1 excludes in place:
finished cleanly this time (frontier drained to 0, no `max_pages` hit) at
15,843 records - but the breaker tripped on 3 shapes, and it was RIGHT ONLY
FOR ONE OF THEM:

- `/forum/index.php?rand,t` (capped at 3000) - mixed two different `t=` values
  under one shape bucket: `t=actions` (an activity-log page) and
  `t=online_today` ("who's online right now"), both re-rendered fresh with a
  new `rand=` cache-buster on every single request. Confirmed junk - added
  `*t=actions*` and `*t=online_today*` to `exclude_paths`.
- `/forum/index.php?start,t,th` (capped at 3000) - this is `t=msg&th=N&start=0`,
  **the actual thread content** (100-150KB pages). WRONGLY capped: distinct
  `th` values seen go up to 11139, i.e. this forum has thousands of real
  threads, well past the default cap.
- `/forum/index.php?id,t` (capped at 3000) - `t=getfile&id=N`, **real file
  attachments** (up to 2.4MB each). WRONGLY capped: distinct `id` values go up
  to 12027.

Fix: raised `crawl.max_per_signature` to 20000 for this site (comfortably above
the real thread/attachment counts, still far below a pathological blowup) and
added the two confirmed-junk excludes. Re-running `--fresh` a third time.

**Lesson:** the breaker's shape key (param NAMES only) can't tell "3000 real
distinct threads" from "3000 junk pages of the same shape" - it only proves
something needs a human look. Every time it trips, check what's actually in
that bucket (see the inspection one-liner used here: filter manifest.json
entries by `signature()`, print a few URLs + byte sizes) before deciding
whether to exclude the shape or raise its cap. Don't assume a trip means junk.

## TODO / KNOWN GAPS

- `verify --deep`: spin up `wrangler pages dev public`, re-crawl the local build,
  diff normalized visible text vs the original crawl. Not implemented.
- `verify --against-live https://<domain>`: post-cutover re-check. Not implemented.
- External stylesheet `url()` rewriting is basic - check wiki/gallery skins.
- `url_enumeration` SQL is read from YAML but there is no DB connector; produce a
  URL list yourself and pass `archiver crawl <domain> --seed-file urls.txt`.
- `gh` not installed -> `archiver publish --create` will fall back to printing
  manual commands until GitHub CLI is present and authenticated.
- Harden `exclude_paths` for the forum once the first real crawl shows its shape.

## UPDATE 2026-12-20 (late): crawler gap fixed
- Live Pages test: `/favicon.ico` and `/top-background.jpg` were 404. Cause: crawler
  only followed HTML links. Now also follows CSS `url()`/`@import` (stylesheets,
  `<style>`, `style=""`), `background=` attrs, `<input src>`, and always tries
  well-known files (favicon.ico, robots.txt, sitemap.xml, ...). `archiver crawl <d>
  --rescan` re-extracts from stored bodies and fetches only what was missed
  (fabletlcmod: +276 fetched, 183 new 200s; 31 getfile ids 500/404 flaky on the ORIGIN
  = genuinely broken attachments, unobtainable).
- `text/plain` + icon types are now kept in the repo (robots.txt/favicon.ico served
  directly, not redirected to R2).
- GOTCHA: `repo_name` in the site YAML is also the wrangler.toml `name` (Pages
  project name); a rebuild overwrites hand edits to wrangler.toml. Now `fabletlcmod`.
- Local `wrangler pages dev` needs `--compatibility-date 2026-09-10` (installed
  workerd is older than the generated date); run as tracked bg task with `timeout`.
- Pages project is `fabletlcmod` -> https://fabletlcmod.pages.dev ; R2 objects now 5,293.
- 2026-12-20: live pages.dev sample check (400 random archived URLs) found (a) 14/400
  `.html` URLs got the Pages clean-URL 308 redirect (URL changed), (b) direct hits on
  some old asset URLs 404'd (collapsed prefix redirects skipped dirs with kept
  content). Fixes in emit_repo: `.html` URLs get a `_redirects` 200 REWRITE to the
  clean path (URL preserved); every path-based R2 asset gets its own EXACT 302 rule
  (<=1500; falls back to prefix rules). `_redirects` now ~1,680 static rules; Pages
  limits are 2000 static / 100 dynamic (build warns when exceeded). Sample checker
  idea: random-sample manifest URLs vs https://<project>.pages.dev, no-redirect GET.

## UPDATE 2026-12-20 (cutover prep)
- Registry delegation for fabletlcmod.com now points at Cloudflare (arch/etta.ns.cloudflare.com);
  DNS was copied with tools/dns_migrate.py. Local resolvers may lag (old TTLs).
- R2 custom domain `assets.fabletlcmod.com` is active on bucket `old-sites` (objects under
  `/fabletlcmod.com/...`). site YAML now: `public_base: https://assets.fabletlcmod.com`,
  `staging: false`. Rebuilt + verified; NO re-upload needed (same keys).
- FOUND: Cloudflare apex + www records were imported as PROXIED A -> 45.79.107.216 (old
  server). Over HTTPS the old origin answers with the CentOS "Apache Test Page" (403) because
  its 443 vhost is a default one. Fix = delete those A/AAAA records and attach `fabletlcmod.com`
  + `www.fabletlcmod.com` as Pages custom domains (project `fabletlcmod`). Rollback = recreate
  `A @`/`A www` -> 45.79.107.216 (DNS only).
- Token (account API token in auth.json) cannot read zones/DNS; Pages domain attach is done
  by the user in the dashboard unless the token is widened (Zone:Read, DNS:Edit).

## fable3mod.com (site #2) - state 2026-12-20
- Same stack/host as fabletlcmod (CentOS Apache, DokuWiki `/wiki/`, FUDforum at `/forums/` NOT `/forum/`).
  Config `sites/fable3mod.com.yaml` (staging: true, shared bucket `old-sites`, prefix `fable3mod.com`,
  r2.dev test URL). GitHub repo `wetnun/fable3mod`, Pages project name `fable3mod`.
- Origin is FLAKY: ~35% random HTTP 500s, AND sometimes HTTP 200 with the body "Couldn't connect to
  database." Crawler now retries 5xx (`crawl.retries`, backoff) and treats small bodies containing
  `crawl.error_body_markers` as failures (status 503, never archived). `archiver crawl <d> --retry-errors`
  re-fetches any remaining 5xx/soft-error records (also rescans stored small 200s for markers).
- `/forums/pdf.php` (thread PDF export) excluded as duplicate content.
- `/?id=N` is the home news page for every N (only ids 30/40 differ, empty) -> nothing to enumerate.
- Crawl result: 1,076 records (200:1073, 404:3), ~31 MB live; build: 871 files, 849 query snapshots, 202 R2
  objects (13 MB) uploaded to `old-sites/fable3mod.com/`; verify PASS; wrangler pages dev sample OK.
- Site repo `dist/fable3mod.com` git-initialised + committed locally (55ac6ff); remote `origin` =
  git@github.com:wetnun/fable3mod.git; NOT pushed yet. Still TODO: push, create Pages project (Git
  connect, output dir `public`), copy DNS Linode -> Cloudflare (tools/dns_migrate.py), R2 custom domain
  or reuse `assets.fabletlcmod.com`?, then rebuild with staging:false + final public_base, attach domains.

## fable3mod.com - LIVE (2026-12-21)
- Cutover done: NS at registry = arch/etta.ns.cloudflare.com; Pages project `fable3mod` (repo wetnun/fable3mod,
  output `public`, no build cmd) has custom domains fable3mod.com + www.fable3mod.com.
- R2: shared bucket `old-sites`, prefix `fable3mod.com/`, custom domain `assets.fable3mod.com`
  (each site gets its OWN assets.<domain>; R2 limit is 100 custom domains/bucket).
- Config: `staging: false`, `public_base: https://assets.fable3mod.com`. Deployed commit e1fa48a.
- Live check (600 random archived URLs on apex and www): all 200/302, 302s go to assets.fable3mod.com,
  0 html size mismatches, unknown path -> 404, no noindex header.
- Known: local/ISP resolvers may keep serving the old Linode IP for assets.* up to the old TTL
  (shows as SEC_E_UNTRUSTED_ROOT / self-signed); public 8.8.8.8/9.9.9.9 are correct. Test with --resolve.
- git fetch/push over ssh needs a password in WSL: the user pushes; never run git network cmds.
- Per-site checklist for the next site: yaml -> sample crawl -> full crawl (--retry-errors) -> build -> verify ->
  upload-assets -> publish -> user pushes -> Pages project -> dns_migrate -> user flips NS -> delete imported
  A @/www, attach Pages domains -> R2 assets.<domain> -> rebuild staging:false -> push -> livecheck.

## fable2mod.com - IN PROGRESS (2026-12-21)
- Stack: static home page, DokuWiki /wiki/ (path-style /wiki/doku.php/Page), UNB forum /forums/ (URLs like forum/9;, post/784;, user/1;; session id param `unb476sess` is dropped).
- Built + verified + 34 R2 assets uploaded (prefix fable2mod.com, r2.dev test URL). Site repo dist/fable2mod.com commit 86a6fc2 (origin wetnun/fable2mod, NOT pushed, built WITHOUT forum).
- Tooling: emit_repo parks a file at <name>.html when the same path is also a directory (doku.php vs doku.php/Welcome); verify accepts it.
- Forum crawl BLOCKED: origin MariaDB (shared host) keeps failing ("UNB Error: Cannot connect to database", HTTP 200, 78 bytes; marker "UNB Error" => 503, not archived). Cause: AI scrapers ignoring robots.txt overloading the host. User moved fable2mod DNS to Cloudflare (proxied, Bot Fight Mode) and watches load/fail2ban. USER WILL TELL ME when to crawl. Then: `archiver crawl fable2mod.com --retry-errors --limit 300`, inspect signatures (exclude req=derefer), full crawl (delay_ms 1500, sequential), build, verify, upload-assets, publish.
- Origin is now behind Cloudflare proxy: if crawling hits CF bot protection, test with a UA/the user may need an allow rule; do not bypass challenges.

### fable2mod crawl state (2026-12-22)
- Forum partly archived (thread pages mostly ok). Post permalinks /forums/post/N are excluded and generated at build (`permalinks:` in the yaml).
- UNB has per-IP flood protection ("flood protection active", HTTP 200) - now a soft-error marker. Behind Cloudflare proxy the origin sees CF IPs unless mod_remoteip is set.
- Resume: `archiver crawl fable2mod.com --retry-errors`, then build, verify, upload-assets, publish. dist/fable2mod.com currently holds a partial, uncommitted build: rebuild before publishing.

### fable2mod forum done (2026-12-23)
- Full crawl direct to origin (crawl.connect_ip 45.79.107.216; Apache vhost allows only Cloudflare IPs + ours): 245 ok, 3 expected 404. Never crawl an origin through the Cloudflare proxy: it injects cdn-cgi scripts.
- Tooling fixes: <base href> honored in rewriter; rewrite.unwrap_redirector (UNB req=derefer); permalinks for /forums/post/N; *.css.php / *.js.php content types.
- Remaining expected 404s: search, user email forms, wiki feed/indexer/opensearch.
- Next: user pushes, creates Pages project fable2mod; cutover = delete proxied A records, attach Pages domains + assets.fable2mod.com, set staging false + public_base, rebuild, publish.

## fable2mod.com - LIVE (2026-12-23)
- Pages project fable2mod, deployed e158c8a; assets.fable2mod.com active. Live check on apex and www: 399 URLs all 200/302, CSS types correct.
- Bot Fight Mode on the zone injects a cdn-cgi script into live pages (not present in the repo).
- Done so far: fabletlcmod.com, fable3mod.com, fable2mod.com.

## mcguild.com - RETIRED, not migrating (2026-12-23)
- User decided to turn the site off: the FUDforum is 99% spam and nothing is worth keeping. No further crawl, build or Pages project.
- At retirement: DNS already on Cloudflare, proxied to the old server (`@`, `www`, wildcard `*`); MX/SPF point to Fastmail and must stay. Turning it off (web records, Apache vhost) is the user's step.
- Leftovers, not deleted: work/mcguild.com, dist/mcguild.com (650f6dc, never pushed), R2 objects under `mcguild.com/` in `old-sites`, sites/mcguild.com.yaml.

## wetnun.net - cutover build ready (2026-12-23); repo and Pages project are both "wetnun" (not wetnun-net). Waiting: user push, DNS, custom domains, live check.
- Origin is 45.79.107.216 (crawl.connect_ip). 173.203.211.105 (older Apache) also serves a copy but is NOT the real one.
- dist/wetnun.net committed, not pushed; repo/Pages name wetnun-net; r2.dev test URL, staging on. 5 R2 assets uploaded.
- Next: user pushes, creates Pages project; then assets.wetnun.net, staging false, rebuild, push, live check.
- Cloudflare zone: keep bible.wetnun.net and thumpin.wetnun.net records (separate sites), MX/SPF (Fastmail). A wildcard record exists.
- Next site after this: thumpin.wetnun.net (gallery), origin 173.203.211.105.

## Order after wetnun.net (2026-12-23)
1. thumpin.wetnun.net - Gallery v1 (PHP, path-style album URLs), 173.203.211.105, about 31 albums / 2,600 items (from the album list). Not crawled yet.
2. bible.wetnun.net - user fixed its DNS; loads over http.

## thumpin.wetnun.net - crawl started (2026-12-23)
- Config sites/thumpin.wetnun.net.yaml (Gallery v1, connect_ip 173.203.211.105, 1 req/s). Resume with `archiver crawl thumpin.wetnun.net` (no --fresh).
- Then build, verify, upload-assets, publish; repo/Pages name thumpin.

## Repo / Pages names (from the user)
- thumpin.wetnun.net -> "thumpin"; bible.wetnun.net -> "bible".

- thumpin: crawl done (14,480 x 200, ~2 GB), build verified. Pages limits _routes.json to 100 rules: build now uses "/*" plus excludes for large route sets.

- thumpin: built, assets uploaded (7,069 objects), committed in dist/thumpin.wetnun.net, not pushed. r2.dev URL, staging on. Login/slideshow/RSS links 404 (excluded).

- All wetnun.net sites (wetnun.net, thumpin, bible) share assets.wetnun.net (user decision); key_prefix keeps them apart. thumpin rebuilt for it, staging off.

## bible.wetnun.net - crawl started (2026-12-23)
- wetnun.net is LIVE and checked. thumpin: user finishing Pages/DNS; live check pending.
- bible: origin 45.79.107.216, ?b&c&l pages (66 books, 1189 chapters, 14 languages, about 16.7k pages; Pages limit 20,000 files).
- Crawl: archiver crawl bible.wetnun.net --seed-file sites/bible.wetnun.net.seeds.txt (resume without --fresh). Then build, verify, publish; repo/Pages "bible".
- Route maps over 3000 entries are now split into _maps/routes/<xx>.json.

- 2026-12-24: thumpin.wetnun.net is live on Cloudflare Pages; live check passed.
- 2026-12-24: bible.wetnun.net crawled (16718 records, only 4 probe 404s), built (16975 files, sharded route map), verify and local wrangler test passed, committed in dist/bible.wetnun.net with origin wetnun/bible. Waiting on user: create repo, push, Pages project, DNS, custom domain; then live check.

- 2026-12-24: bible.wetnun.net live; live check passed. User moved to a paid Cloudflare plan.
- 2026-12-24: purplefoot.com: not crawled; `archiver import` reads dist/purplefoot.com/_live (git-ignored, keep it). 75 files uploaded to R2, site committed with origin wetnun/purplefoot. Waiting on user: push, Pages project, DNS to Cloudflare (mail records!), assets.purplefoot.com on bucket, custom domains apex + www; then live check.

- 2026-12-24: troop80alumni.org (WordPress on 45.79.107.216): crawled, built (feeds typed via _headers; login/comment/search controls stripped), verified, 119 images uploaded to R2, site committed with origin wetnun/troop80alumni. Waiting on user: push, Pages project, domain transfer to Cloudflare, assets.troop80alumni.org, custom domains; then live check.
