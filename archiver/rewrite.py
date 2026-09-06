"""Minimal, document-preserving URL rewriting (regex, no DOM reparse).

Only href/src/srcset/poster/data/action attributes and CSS url() values are
touched. First-party absolute / protocol-relative URLs become root-relative
(which also drops http: so HTTPS just works). External URLs are left exactly as
authored. Query-string internal links are kept as `/path?params` so the Pages
Function resolves them and old inbound links keep working.
"""
from __future__ import annotations

import re

from . import urls
from .config import SiteConfig

_ATTR = re.compile(
    r'(?P<pre>\b(?:href|src|poster|data|action)\s*=\s*)'
    r'(?P<q>["\'])(?P<url>[^"\'>\s]*)(?P=q)',
    re.I,
)
_SRCSET = re.compile(
    r'(?P<pre>\bsrcset\s*=\s*)(?P<q>["\'])(?P<val>[^"\']*)(?P=q)', re.I
)
_CSSURL = re.compile(r'url\(\s*(?P<q>["\']?)(?P<url>[^)"\']+)(?P=q)\s*\)', re.I)
_FORM = re.compile(r'<form\b[^>]*>', re.I)
_DISABLE_HINT = re.compile(
    r'(search|login|logout|register|posting|ucp\.php|profile|memberlist|'
    r'sendmessage|subscribe|reply|newtopic)',
    re.I,
)


def _make_mapper(
    page_url: str,
    route_keys: set[str],
    cfg: SiteConfig,
    asset_map: dict[str, str] | None = None,
):
    drop = cfg.crawl.drop_query_params
    origin_host = cfg.origin_host
    asset_map = asset_map or {}

    def m(raw: str) -> str:
        r = urls.clean_raw(raw)
        if not r or r.startswith("#") or r.lower().startswith(urls.SKIP_PREFIXES):
            return raw
        absu = urls.absolutize(page_url, r)
        if not urls.is_internal(absu, origin_host):
            return raw  # external: leave exactly as authored
        key = urls.route_key_path(absu, drop)
        if key in asset_map:
            return asset_map[key]  # binary offloaded to R2 -> absolute R2 URL
        if key in route_keys:
            return key  # query route; the Pages Function serves it
        return urls.clean_link(absu, drop)

    return m


def _sub_attr(text: str, m) -> str:
    def repl(mt):
        new = m(mt.group("url"))
        if new == mt.group("url"):
            return mt.group(0)
        return f'{mt.group("pre")}{mt.group("q")}{new}{mt.group("q")}'

    return _ATTR.sub(repl, text)


def _sub_srcset(text: str, m) -> str:
    def repl(mt):
        parts = []
        for cand in mt.group("val").split(","):
            c = cand.strip()
            if not c:
                continue
            bits = c.split(None, 1)
            bits[0] = m(bits[0])
            parts.append(" ".join(bits))
        return f'{mt.group("pre")}{mt.group("q")}{", ".join(parts)}{mt.group("q")}'

    return _SRCSET.sub(repl, text)


def _sub_css(text: str, m) -> str:
    def repl(mt):
        new = m(mt.group("url"))
        if new == mt.group("url"):
            return mt.group(0)
        return f'url({mt.group("q")}{new}{mt.group("q")})'

    return _CSSURL.sub(repl, text)


def _neutralize_forms(text: str) -> str:
    def repl(mt):
        tag = mt.group(0)
        if "onsubmit=" in tag.lower():
            return tag
        is_post = re.search(r'method\s*=\s*["\']?\s*post', tag, re.I)
        action = re.search(r'action\s*=\s*["\']([^"\']*)["\']', tag, re.I)
        hinted = action and _DISABLE_HINT.search(action.group(1))
        if is_post or hinted:
            return tag[:-1] + ' onsubmit="return false" data-archived="1">'
        return tag

    return _FORM.sub(repl, text)


def rewrite_html(
    text: str,
    page_url: str,
    route_keys: set[str],
    cfg: SiteConfig,
    asset_map: dict[str, str] | None = None,
) -> str:
    m = _make_mapper(page_url, route_keys, cfg, asset_map)
    text = _sub_attr(text, m)
    text = _sub_srcset(text, m)
    text = _sub_css(text, m)
    if cfg.rewrite.neutralize_forms:
        text = _neutralize_forms(text)
    return text


def rewrite_css(
    text: str,
    css_url: str,
    route_keys: set[str],
    cfg: SiteConfig,
    asset_map: dict[str, str] | None = None,
) -> str:
    return _sub_css(text, _make_mapper(css_url, route_keys, cfg, asset_map))
