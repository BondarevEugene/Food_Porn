"""One-shot PostgreSQL backup. No plaintext dump or private age key on Railway."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import uuid4

MAX_BYTES = 256 * 1024 * 1024
DUMP_COMMAND = (
    'umask 077; ulimit -f 262144; '
    'pg_dump --no-password --format=custom --no-owner --no-privileges '
    '--lock-wait-timeout=5s | age -r "$AGE_RECIPIENT" > "$ARCHIVE"'
)


def db_environment(url: str) -> dict[str, str]:
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"postgresql", "postgres"}
        or not re.fullmatch(r"[a-z0-9-]+\.railway\.internal", parsed.hostname or "")
        or not parsed.username
        or not parsed.password
        or not re.fullmatch(r"/[a-zA-Z0-9_-]+", parsed.path)
        or parsed.fragment
        or parsed.query not in {"", "sslmode=require"}
    ):
        raise ValueError("invalid private PostgreSQL reference")
    return {
        "PATH": os.environ["PATH"],
        "PGHOST": parsed.hostname or "",
        "PGPORT": str(parsed.port or 5432),
        "PGDATABASE": parsed.path[1:],
        "PGUSER": unquote(parsed.username),
        "PGPASSWORD": unquote(parsed.password),
        "PGSSLMODE": "require",
        "PGCONNECT_TIMEOUT": "10",
        "PGAPPNAME": "food-porn-postgres-backup",
    }


def validate_recipient(recipient: str, *, require_pq: bool = False) -> None:
    # Native age v1.4 hybrid public keys have 1959 characters; old X25519
    # recipients remain supported for the legacy R2 job only.
    if re.fullmatch(r"age1pq1[023456789acdefghjklmnpqrstuvwxyz]{1952}", recipient):
        return
    if not require_pq and re.fullmatch(r"age1[023456789acdefghjklmnpqrstuvwxyz]{58}", recipient):
        return
    raise ValueError("expected one public age recipient" + (" (age1pq1 hybrid)" if require_pq else ""))


def encrypted_dump(path: Path, database_url: str, recipient: str) -> None:
    validate_recipient(recipient)
    subprocess.run(
        ["timeout", "--kill-after=10s", "10m", "bash", "-o", "pipefail", "-c", DUMP_COMMAND],
        env={**db_environment(database_url), "AGE_RECIPIENT": recipient, "ARCHIVE": str(path)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    if not 0 < path.stat().st_size <= MAX_BYTES:
        raise ValueError("encrypted backup exceeds size limit")


def upload_and_check(client: Any, path: Path, bucket: str, key: str) -> None:
    with path.open("rb") as src:
        expected = hashlib.file_digest(src, "sha256").digest()
        src.seek(0)
        client.put_object(
            Bucket=bucket, Key=key, Body=src,
            ContentLength=path.stat().st_size, ContentType="application/octet-stream",
        )
    body = client.get_object(Bucket=bucket, Key=key)["Body"]
    checksum = hashlib.sha256()
    seen = 0
    try:
        for chunk in body.iter_chunks(chunk_size=1024 * 1024):
            seen += len(chunk)
            if seen > path.stat().st_size:
                raise ValueError("backup size mismatch")
            checksum.update(chunk)
    finally:
        body.close()
    if seen != path.stat().st_size or checksum.digest() != expected:
        raise ValueError("backup verification failed")


def run_r2() -> None:
    import boto3
    from botocore.config import Config

    account = os.environ["BACKUP_R2_ACCOUNT_ID"]
    bucket = os.environ["BACKUP_R2_BUCKET"]
    if not re.fullmatch(r"[0-9a-f]{32}", account) or not re.fullmatch(
        r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket
    ):
        raise ValueError("invalid R2 destination")
    client = boto3.client(
        "s3",
        endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
        region_name="auto",
        aws_access_key_id=os.environ["BACKUP_R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["BACKUP_R2_SECRET_ACCESS_KEY"],
        config=Config(
            s3={"addressing_style": "path"},
            connect_timeout=10,
            read_timeout=60,
            retries={"total_max_attempts": 3, "mode": "standard"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    key = f"food-porn/postgres/v1/{stamp}-{uuid4().hex}.dump.age"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "postgres.dump.age"
        encrypted_dump(
            path, os.environ["BACKUP_DATABASE_URL"], os.environ["BACKUP_AGE_RECIPIENT"]
        )
        upload_and_check(client, path, bucket, key)
        print(f"BACKUP_OK {key} bytes={path.stat().st_size}", flush=True)


def run() -> None:
    destination = os.getenv("BACKUP_DESTINATION", "r2")
    if destination == "r2":
        run_r2()
        return
    if destination != "drive":
        raise ValueError("unsupported backup destination")
    from drive_destination import run_drive

    recipient = os.environ["BACKUP_AGE_RECIPIENT"]
    validate_recipient(recipient, require_pq=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "postgres.dump.age"
        encrypted_dump(path, os.environ["BACKUP_DATABASE_URL"], recipient)
        run_drive(path, stamp, uuid4().hex)


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        # Provider exceptions can contain endpoints, keys, or request/response data.
        raise SystemExit(f"BACKUP_FAILED {type(exc).__name__}") from None
