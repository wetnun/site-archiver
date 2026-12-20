# site-archiver

Turn old PHP websites into static sites with identical URLs, hosted on Cloudflare
Pages (HTML in a GitHub repo per site) + Cloudflare R2 (images and downloads).

- **Design & rationale:** [PLAN.md](PLAN.md)
- **Resume a lost session / environment setup / incident log:** [RECOVERY.md](RECOVERY.md)

## Quick start (WSL2 / Linux)

```
python3 -m venv .venv
source .venv/bin/activate
pip install -e .            # add [r2] for the upload step: pip install -e '.[r2]'

archiver list                              # configured sites
archiver crawl         fabletlcmod.com --limit 300   # SAMPLE first, eyeball for crawl traps
archiver crawl         fabletlcmod.com               # then the full crawl (resumable)
archiver build         fabletlcmod.com               # -> dist/<domain>/ (public/ + _assets/)
archiver verify        fabletlcmod.com               # -> dist/<domain>/archive/verify-report.md
archiver upload-assets fabletlcmod.com               # _assets/ -> R2 (needs R2_* env vars)
archiver publish       fabletlcmod.com --create --org YOUR-GH-ORG
```

## Adding a site

Copy `sites/fabletlcmod.com.yaml` to `sites/<domain>.yaml`; edit `domain`,
`origin`, `repo_name`, `github_org`, `seeds`, `crawl.exclude_paths`, and the
`r2` block (`bucket`, `public_base`). Always sample-crawl with `--limit` and
scan the manifest for crawl traps before a full run (see RECOVERY.md).

## Commands

| Command | What it does |
|---|---|
| `archiver list` | List sites with a config in `sites/`. |
| `archiver paths <domain>` | Print the work/dist paths for a site. |
| `archiver crawl <domain>` | BFS crawl of the live origin. Resumable; `--fresh`, `--limit N`, `--seed-file FILE`. Circuit breaker: `crawl.max_per_signature`. |
| `archiver build <domain>` | Rewrite + assemble `dist/<domain>/`: `public/` (HTML/CSS/text), `functions/`, `_assets/` (binaries staged for R2), `archive/`. |
| `archiver verify <domain>` | Confirm every crawled 200 URL resolves (in `public/` or staged for R2); mixed-content scan. |
| `archiver upload-assets <domain>` | Push `_assets/` to the site's R2 bucket via the S3 API. `--dry-run`, `--overwrite`. Env: `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`. |
| `archiver publish <domain>` | `git init` + commit in `dist/<domain>/` (LFS only if R2 inactive); `--create --org ORG` also runs `gh repo create --push`. |

`work/` and `dist/` are gitignored. When `r2.public_base` is empty the R2 path is
off and binaries go into `public/` with Git LFS instead.

## DNS migration (Linode -> Cloudflare): `tools/dns_migrate.py`

Standalone script (Python stdlib; `dig` optional). Tokens come from env
(`LINODE_TOKEN`, `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`) or the git-ignored
`auth.json` (`{"linode": "...", "cloudflare": "...", "account_id": "..."}`).

- Linode token: Personal Access Token, *Domains: Read Only*.
- Cloudflare token: Zone:Read + DNS:Edit (+ Zone:Edit if you use `--create-zone`).

```bash
python3 tools/dns_migrate.py example.com                          # dry run: shows every record
python3 tools/dns_migrate.py example.com --apply --create-zone    # create zone + records
python3 tools/dns_migrate.py example.com --verify                 # dig Linode NS vs Cloudflare NS
```

Then change the name servers at the registrar to the two printed by the script.
It is idempotent (existing records are skipped), never deletes anything, creates
records DNS-only unless `--proxy www,@` is given, and skips apex NS / PTR / SOA.
For a site moving to Pages: copy DNS first (mail etc. keeps working), switch
name servers, THEN attach the custom domain to the Pages project (Cloudflare
replaces the apex/www web records with its own CNAME).
