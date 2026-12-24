"""Fill work/<domain>/ from a folder of files instead of crawling.

For sites that are mostly files nothing links to: put copies of the ones to keep
in a folder laid out like the web root, set source_dir in the site YAML, and run
`archiver import`. build/verify/upload-assets then work as after a crawl.
"""
from __future__ import annotations

import json
import mimetypes
from email.utils import formatdate
from pathlib import Path
from urllib.parse import quote

from . import urls
from .config import SiteConfig
from .store import RawStore

# What Apache sends for these; mimetypes varies between machines.
_TYPES = {
    ".htm": "text/html", ".html": "text/html", ".txt": "text/plain",
    ".ico": "image/vnd.microsoft.icon", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".png": "image/png", ".gif": "image/gif", ".mp4": "video/mp4",
    ".mpeg": "video/mpeg", ".wmv": "video/x-ms-wmv", ".mpga": "audio/mpeg",
    ".zip": "application/zip", ".rar": "application/x-rar-compressed",
    ".doc": "application/msword", ".exe": "application/octet-stream",
}


def run(cfg: SiteConfig, source: Path, work_dir: Path, log=print) -> int:
    source, work_dir = Path(source), Path(work_dir)
    if not source.is_dir():
        raise SystemExit(f"source_dir not found: {source}")
    work_dir.mkdir(parents=True, exist_ok=True)
    store = RawStore(work_dir / "raw")
    drop = cfg.crawl.drop_query_params
    manifest: dict[str, dict] = {}
    total = 0
    for f in sorted(source.rglob("*")):
        rel = f.relative_to(source).as_posix()
        if not f.is_file() or any(part.startswith(".") for part in rel.split("/")):
            continue                        # .htaccess and friends are never served
        if quote(rel) != rel:
            raise SystemExit(f"file name needs URL encoding, not supported: {rel}")
        data = f.read_bytes()
        url = f"{cfg.origin.rstrip('/')}/{rel}"
        key = urls.route_key_full(url, drop)
        ext = f.suffix.lower()
        manifest[key] = {
            "requested": url,
            "url": url,
            "status": 200,
            "content_type": _TYPES.get(ext) or mimetypes.guess_type(rel)[0]
                            or "application/octet-stream",
            "content_disposition": "",
            "last_modified": formatdate(f.stat().st_mtime, usegmt=True),
            "bytes": len(data),
            "sha256": store.put(data),
            "final_key": key,
            "redirected": False,
        }
        total += len(data)
    (work_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=1), encoding="utf-8"
    )
    log(f"imported {len(manifest)} files ({total / 1e6:.1f} MB) from {source}")
    return len(manifest)
