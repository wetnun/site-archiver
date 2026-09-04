# site-archiver

Turn old PHP websites into static sites with identical URLs, ready to host on
Cloudflare Pages as one GitHub repo per site.

- **Design & rationale:** [PLAN.md](PLAN.md)
- **Resume a lost session / environment setup:** [RECOVERY.md](RECOVERY.md)

## Quick start

```
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # Windows PowerShell
# source .venv/bin/activate           # bash
pip install -e .

archiver list                          # show configured sites
archiver crawl   fabletlcmod.com       # snapshot live site -> work/<domain>/
archiver build   fabletlcmod.com       # emit static repo -> dist/<domain>/
archiver verify  fabletlcmod.com       # check coverage -> dist/<domain>/archive/verify-report.md
archiver publish fabletlcmod.com --create --org YOUR-GH-ORG
```

## Adding a site

Copy `sites/fabletlcmod.com.yaml` to `sites/<domain>.yaml` and edit `domain`,
`origin`, `repo_name`, `seeds`, and `crawl.exclude_paths`. Then run the four
commands above.

## Commands

| Command | What it does |
|---|---|
| `archiver list` | List sites with a config in `sites/`. |
| `archiver paths <domain>` | Print the work/dist paths for a site. |
| `archiver crawl <domain>` | BFS crawl of the live origin. Resumable; `--fresh`, `--limit N`, `--seed-file FILE`. |
| `archiver build <domain>` | Rewrite + assemble `dist/<domain>/` (public/, functions/, _redirects, _headers, meta). |
| `archiver verify <domain>` | Confirm every source 200 URL resolves in the build; mixed-content scan. |
| `archiver publish <domain>` | `git init` + LFS + commit in `dist/<domain>/`; `--create --org ORG` also runs `gh repo create --push`. |

`work/` and `dist/` are gitignored.
