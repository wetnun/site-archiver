"""Per-site YAML config -> dataclasses."""
from __future__ import annotations

import dataclasses
from pathlib import Path
from urllib.parse import urlsplit

import yaml


@dataclasses.dataclass
class CrawlCfg:
    delay_ms: int = 750
    concurrency: int = 2          # reserved; the v1 crawler is sequential
    # Connect to this IP (Host header unchanged) instead of resolving the origin;
    # use to bypass a CDN in front of an http:// origin, which may alter pages.
    connect_ip: str = ""
    max_pages: int = 50000
    max_per_signature: int = 3000  # circuit breaker: cap fetches per (path + param-NAMES) shape
    timeout_s: int = 30
    retries: int = 4               # extra attempts on 5xx / network errors (flaky origins)
    retry_backoff_s: float = 2.0   # sleep = backoff * attempt
    # Some PHP origins answer HTTP 200 with an error body when their DB is down
    # (e.g. "Couldn't connect to database."). Bodies < 4 KB containing one of
    # these strings are treated like a 5xx: retried, never archived as content.
    error_body_markers: list[str] = dataclasses.field(default_factory=lambda: [
        "Couldn't connect to database",
        "Could not connect to database",
        "Error establishing a database connection",
        "MySQL server has gone away",
    ])
    user_agent: str = (
        "site-archiver/0.1 (+static archival crawl; run by the site owner)"
    )
    drop_query_params: list[str] = dataclasses.field(default_factory=lambda: [
        "PHPSESSID", "sid", "s", "sort", "order", "start_from", "view", "mode",
        "st", "sk", "hilit",
    ])
    exclude_paths: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class RewriteCfg:
    https_internal: bool = True
    keep_external_http: bool = True
    neutralize_forms: bool = True
    # external-link redirectors to skip: links whose query contains every
    # key=value in "match" are replaced by the URL in parameter "param"
    unwrap_redirector: dict = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class Redirect:
    from_: str
    to: str
    code: int = 301


@dataclasses.dataclass
class R2Cfg:
    """Offload binary assets (images, downloads, ...) to a Cloudflare R2 bucket
    instead of committing them to the git repo. Inactive while public_base is
    empty - then everything stays in public/ as before."""
    bucket: str = ""
    public_base: str = ""          # e.g. https://pub-xxxx.r2.dev or https://assets.example.com
    getfile_mode: str = "redirect"  # redirect (302 to R2) | proxy (Function streams it)
    # Object-key prefix so many sites can share ONE bucket (e.g. the site's
    # domain). URLs become <public_base>/<key_prefix>/<path>. Empty = no prefix.
    key_prefix: str = ""
    # content-types that STAY in the repo; everything else is offloaded to R2:
    keep_content_types: list[str] = dataclasses.field(default_factory=lambda: [
        "text/html", "application/xhtml+xml", "text/css", "text/javascript",
        "application/javascript", "application/x-javascript", "text/xml", "application/xml",
        "application/json", "image/svg+xml",
        "application/rss+xml", "application/atom+xml",
        # tiny root-level files that must be served directly, not redirected
        "text/plain", "image/x-icon", "image/vnd.microsoft.icon",
    ])

    @property
    def active(self) -> bool:
        return bool(self.public_base)

    @property
    def prefix(self) -> str:
        return self.key_prefix.strip("/")

    @property
    def base_url(self) -> str:
        """Public URL under which this site's objects are served."""
        b = self.public_base.rstrip("/")
        return f"{b}/{self.prefix}" if self.prefix else b


@dataclasses.dataclass
class SiteConfig:
    domain: str
    origin: str
    github_org: str = "REPLACE-ME-ORG"
    repo_name: str = ""
    # staging: emit `X-Robots-Tag: noindex` on every response (turn off for the
    # production cutover build).
    staging: bool = False
    seeds: list[str] = dataclasses.field(default_factory=lambda: ["/"])
    url_enumeration: list[str] = dataclasses.field(default_factory=list)
    crawl: CrawlCfg = dataclasses.field(default_factory=CrawlCfg)
    rewrite: RewriteCfg = dataclasses.field(default_factory=RewriteCfg)
    r2: R2Cfg = dataclasses.field(default_factory=R2Cfg)
    lfs_patterns: list[str] = dataclasses.field(default_factory=lambda: [
        "*.zip", "*.7z", "*.rar", "*.gz", "*.bz2", "*.exe", "*.msi", "*.bin",
        "*.iso", "*.dll",
    ])
    redirects: list[Redirect] = dataclasses.field(default_factory=list)
    # Permalinks that only re-serve part of another page (e.g. forum post URLs).
    # Not crawled (exclude them); generated at build time as 200 rewrites.
    # keys: url (with {id}), page_prefix, anchor (regex with one group = id)
    permalinks: dict = dataclasses.field(default_factory=dict)
    # Edits to emitted HTML, for things the live server rendered per request.
    # Each: {pattern: <regex>, replace: <re.sub replacement>}
    html_replacements: list = dataclasses.field(default_factory=list)
    # Directory (relative to the tool root) copied over public/ after a build.
    overlay: str = ""
    # Folder of files (relative to the tool root) for `archiver import`, used
    # instead of crawling.
    source_dir: str = ""

    @property
    def origin_host(self) -> str:
        return (urlsplit(self.origin).hostname or self.domain).lower()

    @property
    def repo(self) -> str:
        return self.repo_name or self.domain.replace(".", "-")

    @classmethod
    def load(cls, path: str | Path) -> "SiteConfig":
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}

        def merge(dc_cls, key):
            base = dataclasses.asdict(dc_cls())
            base.update(raw.get(key) or {})
            unknown = set(base) - {f.name for f in dataclasses.fields(dc_cls)}
            if unknown:
                raise ValueError(f"{path}: unknown {key} keys: {sorted(unknown)}")
            return dc_cls(**base)

        crawl = merge(CrawlCfg, "crawl")
        rw = merge(RewriteCfg, "rewrite")
        r2 = merge(R2Cfg, "r2")
        reds = [
            Redirect(from_=r.get("from"), to=r.get("to"), code=int(r.get("code", 301)))
            for r in (raw.get("redirects") or [])
        ]
        handled = {"crawl", "rewrite", "r2", "redirects"}
        rest = {k: v for k, v in raw.items() if k not in handled}
        allowed = {f.name for f in dataclasses.fields(cls)}
        unknown = set(rest) - allowed
        if unknown:
            raise ValueError(f"{path}: unknown keys: {sorted(unknown)}")
        return cls(crawl=crawl, rewrite=rw, r2=r2, redirects=reds, **rest)
