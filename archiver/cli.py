"""`archiver` command-line interface."""
from __future__ import annotations

from pathlib import Path

import click

from . import crawl as _crawl
from . import emit_repo, importdir, publish as _publish, r2 as _r2, verify as _verify
from .config import SiteConfig

ROOT = Path(__file__).resolve().parent.parent
SITES = ROOT / "sites"
WORK = ROOT / "work"
DIST = ROOT / "dist"


def _load(domain: str) -> SiteConfig:
    p = SITES / f"{domain}.yaml"
    if not p.exists():
        raise click.ClickException(f"no site config: {p}")
    try:
        return SiteConfig.load(p)
    except Exception as e:  # noqa: BLE001
        raise click.ClickException(f"bad config {p}: {e}") from e


def _dirs(domain: str) -> tuple[Path, Path]:
    return WORK / domain, DIST / domain


@click.group(help="Convert legacy PHP sites into static Cloudflare Pages repos.")
@click.version_option(package_name="site-archiver")
def main() -> None:  # pragma: no cover
    pass


@main.command("list")
def list_sites() -> None:
    """List sites that have a config in sites/."""
    for p in sorted(SITES.glob("*.yaml")):
        cfg = _load(p.stem)
        w, d = _dirs(cfg.domain)
        state = []
        if (w / "manifest.json").exists():
            state.append("crawled")
        if (d / "public").exists():
            state.append("built")
        click.echo(f"{cfg.domain:32} {cfg.origin:34} [{', '.join(state) or 'new'}]")


@main.command()
@click.argument("domain")
def paths(domain: str) -> None:
    """Print work/ and dist/ paths for a site."""
    w, d = _dirs(domain)
    click.echo(f"config : {SITES / (domain + '.yaml')}")
    click.echo(f"work   : {w}")
    click.echo(f"dist   : {d}")


@main.command()
@click.argument("domain")
@click.option("--limit", type=int, default=None, help="stop after N new fetches")
@click.option("--fresh", is_flag=True, help="ignore existing manifest/frontier")
@click.option("--seed-file", type=click.Path(exists=True, dir_okay=False),
              help="extra seed URLs/paths, one per line (e.g. from DB enumeration)")
@click.option("--rescan", is_flag=True,
              help="re-extract links from already-stored pages/CSS and fetch only what "
                   "the earlier crawl missed (css url(), background=, favicon, ...)")
@click.option("--retry-errors", is_flag=True,
              help="re-fetch records that ended in HTTP 5xx / network error")
def crawl(domain: str, limit, fresh, seed_file, rescan, retry_errors) -> None:
    """Crawl the live origin into work/<domain>/."""
    cfg = _load(domain)
    w, _ = _dirs(domain)
    _crawl.run(cfg, w, limit=limit, fresh=fresh, rescan=rescan,
               retry_errors=retry_errors,
               seed_file=Path(seed_file) if seed_file else None, log=click.echo)


@main.command("import")
@click.argument("domain")
def import_files(domain: str) -> None:
    """Fill work/<domain>/ from the site's source_dir instead of crawling."""
    cfg = _load(domain)
    if not cfg.source_dir:
        raise click.ClickException("set source_dir in the site YAML")
    w, _ = _dirs(domain)
    importdir.run(cfg, ROOT / cfg.source_dir, w, log=click.echo)


@main.command()
@click.argument("domain")
def build(domain: str) -> None:
    """Emit the static site repo into dist/<domain>/."""
    cfg = _load(domain)
    w, d = _dirs(domain)
    if not (w / "manifest.json").exists():
        raise click.ClickException(f"no crawl yet - run `archiver crawl {domain}`")
    emit_repo.build(cfg, w, d, log=click.echo)


@main.command()
@click.argument("domain")
def verify(domain: str) -> None:
    """Check that every crawled 200 URL resolves in the build."""
    cfg = _load(domain)
    w, d = _dirs(domain)
    if not (d / "public").exists():
        raise click.ClickException(f"no build yet - run `archiver build {domain}`")
    ok = _verify.verify(cfg, w, d, log=click.echo)
    raise SystemExit(0 if ok else 1)


@main.command("upload-assets")
@click.argument("domain")
@click.option("--dry-run", is_flag=True, help="list what would be uploaded, do nothing")
@click.option("--overwrite", is_flag=True, help="re-upload even if the key already exists")
def upload_assets(domain: str, dry_run, overwrite) -> None:
    """Push dist/<domain>/_assets/ to the site's R2 bucket (S3 API; needs R2_* env vars)."""
    cfg = _load(domain)
    _, d = _dirs(domain)
    _r2.upload(cfg, d, dry_run=dry_run, overwrite=overwrite, log=click.echo)


@main.command()
@click.argument("domain")
@click.option("--create", is_flag=True, help="also run `gh repo create --push`")
@click.option("--org", default=None, help="GitHub org (overrides github_org in YAML)")
@click.option("--public", "public_", is_flag=True, help="create a public repo")
def publish(domain: str, create, org, public_) -> None:
    """git init + LFS + commit in dist/<domain>/; optionally create the GitHub repo."""
    cfg = _load(domain)
    _, d = _dirs(domain)
    _publish.publish(cfg, d, create=create, org=org, private=not public_, log=click.echo)


if __name__ == "__main__":  # pragma: no cover
    main()
