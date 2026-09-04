# SESSION RECOVERY

Read this first if the session was lost. Full design is in `PLAN.md`.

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

- `site-archiver` tool fully scaffolded AND smoke-tested end to end:
  `crawl --limit 40` -> `build` -> `verify` PASS on fabletlcmod.com.
- Python 3.12.10 installed for the user via winget at
  `%LOCALAPPDATA%\Programs\Python\Python312\python.exe`. venv at
  `site-archiver\.venv`. Tool installed with `pip install -e .`.
- `git` 2.55 available. `gh` NOT installed (winget id `GitHub.cli`). No Node yet
  (needed only for `npx wrangler pages dev` local preview).
- Only a 40-page sample crawl exists in `work/fabletlcmod.com/`. A FULL crawl has
  not been run (the forum alone queued 6600+ URLs after 40 fetches).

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

### 1. Environment (already done on this machine - repeat only on a fresh box)

Python 3.12 is installed and the venv exists. To recreate:

```
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
cd D:\claude\site-archiver
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

Optional: `winget install -e --id GitHub.cli` (for `archiver publish --create`).

Run commands as `.\.venv\Scripts\python.exe -m archiver ...` (or activate the venv
with `.\.venv\Scripts\Activate.ps1` then use `archiver ...`).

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
