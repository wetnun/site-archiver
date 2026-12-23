"""BFS crawler for the live origin.

Writes work/<domain>/manifest.json (keyed by scheme-insensitive route_key_full)
and work/<domain>/frontier.json (pending URLs). Both are checkpointed so the
crawl is resumable: re-running continues; pass fresh=True to start over.
"""
from __future__ import annotations

import json
import re
import time
from collections import deque
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from . import urls
from .config import SiteConfig
from .store import RawStore

_LINK_ATTRS = [
    ("a", "href"), ("link", "href"), ("script", "src"), ("img", "src"),
    ("iframe", "src"), ("frame", "src"), ("area", "href"), ("embed", "src"),
    ("object", "data"), ("source", "src"), ("audio", "src"), ("video", "poster"),
    # legacy presentational attrs and image buttons
    ("body", "background"), ("table", "background"), ("td", "background"),
    ("th", "background"), ("tr", "background"), ("input", "src"),
]

# files browsers/crawlers request without any page linking to them
_WELL_KNOWN = [
    "/favicon.ico", "/robots.txt", "/sitemap.xml", "/apple-touch-icon.png",
    "/crossdomain.xml",
]

_CSS_URL = re.compile(r'url\(\s*([\'"]?)([^)\'"]+)\1\s*\)', re.I)
_CSS_IMPORT = re.compile(r'@import\s+([\'"])([^\'"]+)\1', re.I)


def _soft_error(status: int, body: bytes, markers: list[str]) -> bool:
    """HTTP 200 whose small body is really a DB/app error message."""
    if status != 200 or len(body) >= 4000 or not markers:
        return False
    text = body.decode("utf-8", errors="replace")
    return any(m in text for m in markers)


class _PinnedTransport(httpx.HTTPTransport):
    """Send plain-http requests for the origin host to a fixed IP."""

    def __init__(self, host: str, ip: str):
        super().__init__()
        self.hosts, self.ip = {host, "www." + host}, ip

    def handle_request(self, request):
        if request.url.scheme == "http" and request.url.host in self.hosts:
            # a copy, so the recorded URL keeps the hostname
            request = httpx.Request(
                request.method, request.url.copy_with(host=self.ip),
                headers=request.headers, stream=request.stream,
                extensions=request.extensions,
            )
        return super().handle_request(request)


def css_links(css: str, base: str) -> list[str]:
    """url(...) and @import targets in CSS text (stylesheets, <style>, style="")."""
    out: list[str] = []
    for rx in (_CSS_URL, _CSS_IMPORT):
        for mt in rx.finditer(css):
            raw = mt.group(2).strip()
            if raw and not raw.lower().startswith(urls.SKIP_PREFIXES) and not raw.startswith("#"):
                out.append(urls.absolutize(base, raw))
    return out


def extract_css_links(body: bytes, css_url: str) -> list[str]:
    return css_links(body.decode("utf-8", errors="replace"), css_url)


def _looks_html(content_type: str, body: bytes) -> bool:
    if content_type in ("text/html", "application/xhtml+xml"):
        return True
    if not content_type and b"<html" in body[:4000].lower():
        return True
    return False


def extract_links(html: bytes, page_url: str) -> list[str]:
    soup = BeautifulSoup(html, "lxml")
    base = page_url
    b = soup.find("base", href=True)
    if b and b.get("href"):
        base = urls.absolutize(page_url, b["href"])
    out: list[str] = []
    for tag, attr in _LINK_ATTRS:
        for el in soup.find_all(tag):
            v = el.get(attr)
            if v:
                out.append(urls.absolutize(base, v))
    for el in soup.find_all(["img", "source"]):
        ss = el.get("srcset")
        if not ss:
            continue
        for cand in ss.split(","):
            u = cand.strip().split(" ")[0]
            if u:
                out.append(urls.absolutize(base, u))
    # CSS referenced from inline style="" attributes and <style> blocks
    for el in soup.find_all(style=True):
        out.extend(css_links(el["style"], base))
    for el in soup.find_all("style"):
        if el.string:
            out.extend(css_links(el.string, base))
    return out


def run(
    cfg: SiteConfig,
    work_dir: Path,
    *,
    limit: int | None = None,
    fresh: bool = False,
    seed_file: Path | None = None,
    rescan: bool = False,
    retry_errors: bool = False,
    log=print,
) -> dict:
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    store = RawStore(work_dir / "raw")
    man_path = work_dir / "manifest.json"
    fr_path = work_dir / "frontier.json"

    manifest: dict = {}
    frontier: deque[str] = deque()
    seen: set[str] = set()
    sig_counts: dict[str, int] = {}
    tripped: set[str] = set()

    if not fresh and man_path.exists():
        manifest = json.loads(man_path.read_text(encoding="utf-8"))
        seen = set(manifest.keys())
        if fr_path.exists():
            frontier = deque(json.loads(fr_path.read_text(encoding="utf-8")))
        for v in manifest.values():
            if "sha256" in v:
                sig = urls.signature(v["url"], cfg.crawl.drop_query_params)
                sig_counts[sig] = sig_counts.get(sig, 0) + 1

    if retry_errors:
        # drop 5xx / network-error records so they are fetched again
        bad = [k for k, v in manifest.items()
               if "error" in v or (v.get("status") or 0) >= 500
               or (v.get("status") == 200 and v.get("bytes", 9999) < 4000
                   and "sha256" in v
                   and _soft_error(200, store.get(v["sha256"]), cfg.crawl.error_body_markers))]
        for k in bad:
            frontier.append(manifest[k]["requested"])
            del manifest[k]
            seen.discard(k)
        log(f"retry-errors: re-queued {len(bad)} failed URL(s)")

    seeds: list[str] = []
    if fresh or not manifest:
        seeds += [urls.absolutize(cfg.origin, s) for s in cfg.seeds]
    if seed_file:
        for line in Path(seed_file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                seeds.append(urls.absolutize(cfg.origin, line))
    seeds += [urls.absolutize(cfg.origin, s) for s in _WELL_KNOWN]
    for s in seeds:
        k = urls.route_key_full(s, cfg.crawl.drop_query_params)
        if k not in seen:
            frontier.append(s)

    def enqueue(links):
        for link in links:
            lk = urls.route_key_full(link, cfg.crawl.drop_query_params)
            if (
                lk not in seen
                and urls.is_internal(link, cfg.origin_host)
                and not urls.excluded(link, cfg.crawl.exclude_paths)
            ):
                frontier.append(link)

    if rescan:
        # re-extract links from every stored HTML/CSS body with the CURRENT
        # extractor, queueing only URLs the earlier crawl never discovered
        before = len(frontier)
        for v in list(manifest.values()):
            if v.get("status") != 200 or "sha256" not in v:
                continue
            ct = v.get("content_type", "")
            body = store.get(v["sha256"])
            if _looks_html(ct, body):
                enqueue(extract_links(body, v["url"]))
            elif ct == "text/css":
                enqueue(extract_css_links(body, v["url"]))
        uniq = list(dict.fromkeys(frontier))
        frontier.clear()
        frontier.extend(uniq)
        log(f"rescan: {len(frontier) - before} new URL(s) queued from stored pages")

    markers = cfg.crawl.error_body_markers
    headers = {"User-Agent": cfg.crawl.user_agent, "Accept": "*/*"}
    delay = cfg.crawl.delay_ms / 1000.0
    fetched = 0

    def checkpoint():
        man_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        fr_path.write_text(json.dumps(list(frontier)), encoding="utf-8")

    transport = (_PinnedTransport(cfg.origin_host, cfg.crawl.connect_ip)
                 if cfg.crawl.connect_ip else None)
    with httpx.Client(
        follow_redirects=True, headers=headers, timeout=cfg.crawl.timeout_s,
        transport=transport,
    ) as client:
        while frontier:
            raw_url = frontier.popleft()
            key = urls.route_key_full(raw_url, cfg.crawl.drop_query_params)
            if key in seen:
                continue
            if not urls.is_internal(raw_url, cfg.origin_host):
                continue
            if urls.excluded(raw_url, cfg.crawl.exclude_paths):
                seen.add(key)
                continue
            sig = urls.signature(raw_url, cfg.crawl.drop_query_params)
            if sig_counts.get(sig, 0) >= cfg.crawl.max_per_signature:
                seen.add(key)
                if sig not in tripped:
                    tripped.add(sig)
                    log(
                        f"  !! circuit breaker: '{sig}' hit max_per_signature="
                        f"{cfg.crawl.max_per_signature} - further URLs of this "
                        f"shape are being skipped. If this is real content (a "
                        f"big forum/wiki), raise crawl.max_per_signature; "
                        f"otherwise add an exclude_paths pattern for it."
                    )
                continue
            seen.add(key)

            r = None
            err = None
            soft = False
            for attempt in range(cfg.crawl.retries + 1):
                try:
                    r = client.get(raw_url)
                    err = None
                    soft = _soft_error(r.status_code, r.content, markers)
                    if r.status_code < 500 and not soft:
                        break
                except Exception as e:  # noqa: BLE001
                    r, err, soft = None, e, False
                if attempt < cfg.crawl.retries:
                    time.sleep(cfg.crawl.retry_backoff_s * (attempt + 1))
            if r is None:  # never got a response: record and move on
                manifest[key] = {"requested": raw_url, "error": repr(err)}
                continue
            status = 503 if soft else r.status_code   # soft = 200 with a DB-error body

            body = r.content
            ct = r.headers.get("content-type", "").split(";")[0].strip().lower()
            sha = store.put(body)
            final = str(r.url)
            final_key = urls.route_key_full(final, cfg.crawl.drop_query_params)
            manifest[key] = {
                "requested": raw_url,
                "url": final,
                "status": status,
                "content_type": ct,
                "content_disposition": r.headers.get("content-disposition", ""),
                "last_modified": r.headers.get("last-modified", ""),
                "bytes": len(body),
                "sha256": sha,
                "final_key": final_key,
                "redirected": final_key != key,
            }
            seen.add(final_key)
            sig_counts[sig] = sig_counts.get(sig, 0) + 1
            fetched += 1

            if status == 200 and _looks_html(ct, body):
                enqueue(extract_links(body, final))
            elif status == 200 and ct == "text/css":
                enqueue(extract_css_links(body, final))

            if fetched % 25 == 0:
                checkpoint()
                log(f"  {fetched} fetched | {len(frontier)} queued | last: {raw_url}")

            if limit and fetched >= limit:
                log("reached --limit")
                break
            if len(manifest) >= cfg.crawl.max_pages:
                log("reached crawl.max_pages")
                break
            time.sleep(delay)

    checkpoint()
    statuses: dict[int, int] = {}
    for v in manifest.values():
        s = v.get("status")
        if s:
            statuses[s] = statuses.get(s, 0) + 1
    log(
        f"crawl done: +{fetched} this run | {len(manifest)} records | "
        f"{len(frontier)} queued | status counts: {dict(sorted(statuses.items()))}"
    )
    if tripped:
        log(f"circuit breaker tripped on {len(tripped)} URL shape(s): {sorted(tripped)}")
    return manifest
