"""Upload a built site's staged assets (dist/<domain>/_assets/) to Cloudflare R2.

Uses R2's S3-compatible API via boto3. Credentials come from the environment:
  R2_ACCOUNT_ID          Cloudflare account id
  R2_ACCESS_KEY_ID       R2 API token access key
  R2_SECRET_ACCESS_KEY   R2 API token secret

Install the optional dependency first:  pip install "site-archiver[r2]"
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .config import SiteConfig


def _client(cfg: SiteConfig):
    try:
        import boto3  # noqa: PLC0415
        from botocore.config import Config  # noqa: PLC0415
    except ModuleNotFoundError as e:  # pragma: no cover
        raise SystemExit(
            "boto3 not installed - run:  pip install 'site-archiver[r2]'"
        ) from e
    acct = os.environ.get("R2_ACCOUNT_ID")
    ak = os.environ.get("R2_ACCESS_KEY_ID")
    sk = os.environ.get("R2_SECRET_ACCESS_KEY")
    if not (acct and ak and sk):
        raise SystemExit(
            "set R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY in the env"
        )
    return boto3.client(
        "s3",
        endpoint_url=f"https://{acct}.r2.cloudflarestorage.com",
        aws_access_key_id=ak,
        aws_secret_access_key=sk,
        config=Config(signature_version="s3v4", retries={"max_attempts": 5}),
        region_name="auto",
    )


def upload(cfg: SiteConfig, out_dir: Path, *, dry_run: bool = False,
           overwrite: bool = False, log=print) -> None:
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
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=cfg.r2.bucket):
            for obj in page.get("Contents", []):
                existing.add(obj["Key"])
        log(f"  {len(existing)} objects already in bucket - skipping those")

    done = skipped = 0
    for key, m in manifest.items():
        if key in existing:
            skipped += 1
            continue
        f = assets_dir / key
        if not f.is_file():
            log(f"  ! missing staged file for {key}")
            continue
        s3.put_object(
            Bucket=cfg.r2.bucket,
            Key=key,
            Body=f.read_bytes(),
            ContentType=m.get("content_type", "application/octet-stream"),
        )
        done += 1
        if done % 100 == 0:
            log(f"  uploaded {done} ...")
    log(f"upload complete: {done} uploaded, {skipped} already present")
