"""Upload a built site's staged assets (dist/<domain>/_assets/) to Cloudflare R2.

Uses R2's S3-compatible API via boto3. Credentials come from the environment
  R2_ACCOUNT_ID / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY
or, if unset, from `auth.json` at the site-archiver repo root (git-ignored):
  {"account_id": "...", "r2_access_key": "...", "r2_secret_key": "..."}

Install the optional dependency first:  pip install -e '.[r2]'
"""
from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .config import SiteConfig

_AUTH = Path(__file__).resolve().parent.parent / "auth.json"


def _creds() -> tuple[str, str, str]:
    acct = os.environ.get("R2_ACCOUNT_ID")
    ak = os.environ.get("R2_ACCESS_KEY_ID")
    sk = os.environ.get("R2_SECRET_ACCESS_KEY")
    if not (acct and ak and sk) and _AUTH.exists():
        a = json.loads(_AUTH.read_text(encoding="utf-8"))
        acct = acct or a.get("account_id")
        ak = ak or a.get("r2_access_key")
        sk = sk or a.get("r2_secret_key")
    if not (acct and ak and sk):
        raise SystemExit(
            "R2 credentials missing: set R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, "
            f"R2_SECRET_ACCESS_KEY, or put account_id/r2_access_key/r2_secret_key in {_AUTH}"
        )
    return acct, ak, sk


def _client(cfg: SiteConfig):
    try:
        import boto3  # noqa: PLC0415
        from botocore.config import Config  # noqa: PLC0415
    except ModuleNotFoundError as e:  # pragma: no cover
        raise SystemExit(
            "boto3 not installed - run:  pip install -e '.[r2]'"
        ) from e
    acct, ak, sk = _creds()
    return boto3.client(
        "s3",
        endpoint_url=f"https://{acct}.r2.cloudflarestorage.com",
        aws_access_key_id=ak,
        aws_secret_access_key=sk,
        config=Config(signature_version="s3v4", retries={"max_attempts": 5},
                      max_pool_connections=16),
        region_name="auto",
    )


def upload(cfg: SiteConfig, out_dir: Path, *, dry_run: bool = False,
           overwrite: bool = False, workers: int = 8, log=print) -> None:
    out_dir = Path(out_dir)
    man_path = out_dir / "archive" / "r2-manifest.json"
    assets_dir = out_dir / "_assets"
    if not man_path.exists():
        raise SystemExit(f"no r2-manifest.json in {out_dir/'archive'} - run `archiver build` first")
    if not cfg.r2.bucket:
        raise SystemExit(f"r2.bucket is unset in the site config for {cfg.domain}")
    manifest: dict[str, dict] = json.loads(man_path.read_text(encoding="utf-8"))
    total = len(manifest)
    total_bytes = sum(m.get("bytes", 0) for m in manifest.values())
    log(f"{total} assets, {total_bytes/1e6:.1f} MB -> r2://{cfg.r2.bucket}")
    if dry_run:
        for key, m in list(manifest.items())[:15]:
            log(f"  would put  {key}  ({m.get('content_type')}, {m.get('bytes')}b)")
        if total > 15:
            log(f"  ... and {total - 15} more")
        return

    s3 = _client(cfg)
    existing: set[str] = set()
    if not overwrite:
        # only list this site's prefix, so other sites in the shared bucket
        # don't slow it down
        paginator = s3.get_paginator("list_objects_v2")
        kw = {"Bucket": cfg.r2.bucket}
        if cfg.r2.prefix:
            kw["Prefix"] = cfg.r2.prefix + "/"
        for page in paginator.paginate(**kw):
            for obj in page.get("Contents", []):
                existing.add(obj["Key"])
        log(f"  {len(existing)} objects already under this site's prefix - skipping those")

    todo = []
    skipped = 0
    for key, m in manifest.items():
        if key in existing:
            skipped += 1
            continue
        f = assets_dir / key
        if not f.is_file():
            log(f"  ! missing staged file for {key}")
            continue
        todo.append((key, m, f))

    lock = threading.Lock()
    state = {"done": 0, "failed": 0}

    def put(key, m, f):
        extra = {"ContentType": m.get("content_type", "application/octet-stream")}
        if m.get("content_disposition"):
            extra["ContentDisposition"] = m["content_disposition"]
        s3.upload_file(str(f), cfg.r2.bucket, key, ExtraArgs=extra)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(put, *t): t[0] for t in todo}
        for fut in as_completed(futs):
            try:
                fut.result()
                with lock:
                    state["done"] += 1
                    if state["done"] % 100 == 0:
                        log(f"  uploaded {state['done']}/{len(todo)} ...")
            except Exception as e:  # noqa: BLE001
                with lock:
                    state["failed"] += 1
                log(f"  ! FAILED {futs[fut]}: {e}")
    log(f"upload complete: {state['done']} uploaded, {skipped} already present, "
        f"{state['failed']} failed")
    if state["failed"]:
        raise SystemExit(f"{state['failed']} uploads failed - re-run (it skips existing keys)")
