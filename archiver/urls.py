"""URL canonicalization and mapping.

The query-string canonicalization here (`route_key_path`) MUST stay byte-identical
to `canonKey()` in templates/functions_router.js. Change them together.
"""
from __future__ import annotations

import fnmatch
import hashlib
import posixpath
import re
from urllib.parse import parse_qsl, quote, unquote, urljoin, urlsplit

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
    # NOTE: this filter (drop list + junk-key guard) MUST match canonKey() in
    # templates/functions_router.js.
    dl = {d.lower() for d in drop}
    pairs = [
        (k, v) for k, v in parse_qsl(query, keep_blank_values=True)
        if k.lower() not in dl
        and len(k) <= 40
        and not any(c.isspace() for c in k)  # whitespace in a param name = broken markup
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


_CT_EXT = {
    "text/html": "html", "application/xhtml+xml": "html",
    "text/plain": "txt", "text/css": "css", "text/xml": "xml",
    "application/xml": "xml", "application/json": "json",
    "application/javascript": "js", "text/javascript": "js",
    "application/x-javascript": "js",
    "image/jpeg": "jpg", "image/pjpeg": "jpg", "image/png": "png",
    "image/gif": "gif", "image/webp": "webp", "image/bmp": "bmp",
    "image/x-ms-bmp": "bmp", "image/svg+xml": "svg", "image/tiff": "tif",
    "image/vnd.microsoft.icon": "ico", "image/x-icon": "ico",
    "application/zip": "zip", "application/x-zip-compressed": "zip",
    "application/x-rar": "rar", "application/x-rar-compressed": "rar",
    "application/x-7z-compressed": "7z", "application/gzip": "gz",
    "application/x-gzip": "gz", "application/pdf": "pdf",
    "application/msword": "doc", "application/rtf": "rtf",
    "application/vnd.ms-excel": "xls",
}


def disposition_filename(disposition: str) -> str:
    if not disposition:
        return ""
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)\"?", disposition, re.I)
    if not m:
        return ""
    return unquote(m.group(1).replace("+", " ")).strip().replace("\\", "_").replace("/", "_")


def ext_for(content_type: str, disposition: str = "", url: str = "") -> str:
    """Best-guess file extension (no dot) from a response's content-type /
    Content-Disposition / URL path."""
    fn = disposition_filename(disposition)
    if fn and "." in fn:
        return fn.rsplit(".", 1)[1].lower()[:8]
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct in _CT_EXT:
        return _CT_EXT[ct]
    p = urlsplit(url)
    name = posixpath.basename(p.path)
    # only trust the URL-path extension for non-dynamic URLs (a query string means
    # the body is generated, e.g. index.php?t=getfile - its ".php" is meaningless)
    if "." in name and not p.query:
        return name.rsplit(".", 1)[1].lower()[:8]
    if ct.startswith("text/"):
        return "txt"
    return "bin"


def q_slug(url: str, drop, content_type: str = "", disposition: str = "") -> str:
    p = urlsplit(url)
    base = posixpath.basename(_norm_path(p.path).rstrip("/")) or "index"
    parts = "_".join(f"{k}-{v}" for k, v in _filtered_sorted_q(p.query, drop))
    raw = f"{base}__{parts}" if parts else base
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", raw)[:70].strip("-") or "q"
    h = hashlib.sha1(route_key_path(url, drop).encode("utf-8")).hexdigest()[:8]
    ext = ext_for(content_type, disposition, url) or "html"
    return f"_q/{safe}-{h}.{ext}"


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
