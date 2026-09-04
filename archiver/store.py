"""Content-addressed store for raw crawl responses."""
from __future__ import annotations

import hashlib
from pathlib import Path


class RawStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, sha: str) -> Path:
        return self.root / sha[:2] / sha

    def put(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        p = self._path(sha)
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        return sha

    def get(self, sha: str) -> bytes:
        return self._path(sha).read_bytes()

    def has(self, sha: str) -> bool:
        return self._path(sha).exists()
