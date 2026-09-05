"""URL canonicalization and mapping.

The query-string canonicalization here (`route_key_path`) MUST stay byte-identical
to `canonKey()` in templates/functions_router.js. Change them together.
"""
from __future__ import annotations

import fnmatch
import hashlib
import posixpath
import re
from urllib.parse import parse_qsl, quote, urljoin, urlsplit

SKIP_PREFIXES = ("mailto:", "tel:", "javascript:", "about:", "data:")


def clean_raw(raw: str) -> str:
    return (raw or "").strip().replace("\n", "").replace("\r", "").replace("\t", "")


def absolutize(base: str, raw: str) -> str:
    return urljoin(base, clean_raw(raw))


def host_of(url: str) -> str:
    h = (urlsplit(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def is_internal(url: str, origin_host: str) -> bool:
    p = urlsplit(url)
    if p.scheme and p.scheme not in ("http", "https", ""):
        return False
    oh = origin_host.lower()
    oh = oh[4:] if oh.startswith("www.") else oh
    return host_of(url) in ("", oh)


def _norm_path(path: str) -> str:
    had_slash = path.endswith("/")
    collapsed = posixpath.normpath(path or "/")
    if collapsed == ".":
        collapsed = "/"
    if not collapsed.startswith("/"):
        collapsed = "/" + collapsed
    if had_slash and not collapsed.endswith("/"):
        collapsed += "/"
    return collapsed


def _filtered_sorted_q(query: str, drop) -> list[tuple[str, str]]:
    dl = {d.lower() for d in drop}
    pairs = [
        (k, v) for k, v in parse_qsl(query, keep_blank_values=True)
        if k.lower() not in dl
    ]
    pairs.sort()
    return pairs


def _qs(pairs) -> str:
    # percent-encoding compatible with JS encodeURIComponent for typical values
    return "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in pairs)


def route_key_full(url: str, drop) -> str:
    """Scheme-insensitive identity key: host + path + ?sorted-filtered-query."""
    p = urlsplit(url)
    key = host_of(url) + _norm_path(p.path)
    qs = _qs(_filtered_sorted_q(p.query, drop))
    return key + (("?" + qs) if qs else "")


def route_key_path(url: str, drop) -> str:
    """Path + ?sorted-filtered-query, no host. Used by the Pages Function map."""
    p = urlsplit(url)
    path = _norm_path(p.path).replace("//", "/")
    qs = _qs(_filtered_sorted_q(p.query, drop))
    return path + (("?" + qs) if qs else "")


def has_query(url: str, drop) -> bool:
    return bool(_filtered_sorted_q(urlsplit(url).query, drop))


def dest_path(url: str, drop) -> str:
    """Relative path under public/ for a NON-query response."""
    path = _norm_path(urlsplit(url).path)
    if path.endswith("/"):
        return (path + "index.html").lstrip("/")
    name = posixpath.basename(path)
    if "." in name and not name.endswith("."):
        return path.lstrip("/")
    return (path + ".html").lstrip("/")


def clean_link(url: str, drop) -> str:
    """Root-relative target for rewriting an internal reference."""
    p = urlsplit(url)
    path = _norm_path(p.path)
    qs = _qs(_filtered_sorted_q(p.query, drop))
    return path + (("?" + qs) if qs else "")


def q_slug(url: str, drop) -> str:
    p = urlsplit(url)
    base = posixpath.basename(_norm_path(p.path).rstrip("/")) or "index"
    parts = "_".join(f"{k}-{v}" for k, v in _filtered_sorted_q(p.query, drop))
    raw = f"{base}__{parts}" if parts else base
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", raw)[:70].strip("-") or "q"
    h = hashlib.sha1(route_key_path(url, drop).encode("utf-8")).hexdigest()[:8]
    return f"_q/{safe}-{h}.html"


def signature(url: str, drop) -> str:
    """Shape key ignoring param VALUES: path + sorted param NAMES.

    Used only as a circuit breaker for runaway crawls (e.g. an app that emits
    endless distinct query values for what is structurally the same page) - it
    is deliberately coarser than route_key_path, which is the real dedupe key.
    """
    p = urlsplit(url)
    path = _norm_path(p.path)
    names = sorted({k for k, _ in parse_qsl(p.query, keep_blank_values=True)})
    return path + "?" + ",".join(names)


def excluded(url: str, patterns) -> bool:
    for pat in patterns:
        if fnmatch.fnmatch(url, pat):
            return True
        core = pat.strip("*")
        if core and core in url:
            return True
    return False
