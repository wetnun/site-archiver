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
- Large binaries via Git LFS in each site repo.
- HTML rewriting is minimal / document-preserving (regex, not a DOM reparse).
- User is the Cloudflare account owner. Domains are NOT on Cloudflare yet -
  nameserver migration per domain is required and only the user can do it.

## STILL NEEDED FROM THE USER

- GitHub org name -> currently the placeholder `REPLACE-ME-ORG` in
  `sites/*.yaml`. Set `github_org:` there (or pass `--org` to `archiver publish`).
- Optional: DB SQL to enumerate every content URL, per site -> `url_enumeration:`.
- Confirmation that logged-out snapshots of forum/wiki are acceptable (assumed yes).

## CURRENT STATE (2026-09-03)

- `site-archiver` tool fully scaffolded AND smoke-tested end to end in WSL2
  (Ubuntu 24.04, Python 3.12.3): `crawl --limit 25` -> `build` -> `verify` PASS
  on fabletlcmod.com. Also verified working on Windows Python earlier; code is
  pure-Python and OS-agnostic.
- git repo at `~/site-archiver`, one commit (`cd8d12c`), branch `main`,
  `core.autocrlf=false`. `work/` and `dist/` are gitignored.
- `git` 2.43 in WSL with GitHub auth already set up (per user). `gh` CLI: check
  with `which gh`; if missing, `sudo apt install gh` or use a plain
  `git remote add` + `git push` in `archiver publish`. Node not required unless
  you want `npx wrangler pages dev` local preview.
- Only a ~25-page sample crawl exists in `work/fabletlcmod.com/`. A FULL crawl
  has NOT been run (the forum alone queued 5000+ URLs after 25 fetches).

### What the sample run revealed about fabletlcmod.com

- Wiki is **DokuWiki** (`/wiki/doku.php?id=...`, `:` namespaces -> `%3A`), not
  MediaWiki. Forum is a phpBB-style app at `/forum/index.php?t=msg&th=NNNN`.
  Gallery redirects `/gallery/` -> `/gallery/main.php`.
- Forum causes frontier explosion as predicted -> needs `exclude_paths` tuning
  after a real crawl (permalink `goto=` redirectors, `t=msg` print/quote variants).
- DokuWiki junk to exclude/drop next: `do=login|media|recent|index|edit`,
  params `sectok`, `ns`, `rev`, `at`, `tab_details`, `image`.
- AUTO-REDIRECT BUG TO CHECK: sample emitted `/wiki/  /wiki/doku.php  301` and
  `/gallery/  /gallery/main.php  301`. The gallery one is fine; the `/wiki/` one
  may break the wiki entry point if the real start page is `doku.php?id=start`.
  Revisit `emit_repo._write_redirects` / the auto-redirect heuristic against a
  full crawl; consider suppressing auto-redirects whose target is a bare
  `*.php` front controller.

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

### 2. Run the reference site (do a FULL crawl now)

```
archiver crawl   fabletlcmod.com          # resumable; --fresh to restart, --limit N to sample
archiver build   fabletlcmod.com
archiver verify  fabletlcmod.com          # read dist/fabletlcmod.com/archive/verify-report.md
```

Iterate: tune `sites/fabletlcmod.com.yaml` (`exclude_paths`, `drop_query_params`),
re-crawl, re-build, re-verify until the report is clean.

### 3. Publish (after the org name is known)

```
archiver publish fabletlcmod.com --create --org <ORG>     # needs `gh` authenticated
# or without gh: archiver publish prints the manual git+LFS commands
```

### 4. Cloudflare (user does this)

Follow the generated checklist in `dist/fabletlcmod.com/README.md`.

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
  query URLs -> `_q/<sanitized>-<sha1_8>.html`.
- Rewrite (`archiver/rewrite.py`) only edits href/src/srcset/poster/data/action
  attrs + CSS `url()`. Internal absolute -> root-relative; externals untouched;
  search/login/post `<form>`s get `onsubmit="return false"`.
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
