"""Owner-scoped Google Drive destination; only encrypted payloads are uploaded."""

from __future__ import annotations

import hashlib
import os
import re
from datetime import UTC, datetime
from pathlib import Path

SCOPE = "https://www.googleapis.com/auth/drive.file"
SOURCE = "food-porn-postgres-v1"
FOLDER_MIME = "application/vnd.google-apps.folder"
FILE_MIME = "application/octet-stream"
FILE_PATTERN = re.compile(r"food-porn-postgres-(\d{8}T\d{6}Z)-[0-9a-f]{32}\.dump\.age")
FIELDS = "id,name,mimeType,parents,ownedByMe,trashed,size,createdTime,appProperties"
MAX_FOLDER_BYTES = 2 * 1024**3
MIN_FREE_BYTES = 1024**3


def execute(request):
    return request.execute(num_retries=2)


def positive_limit(value: str) -> int:
    result = int(value)
    if result < 256 * 1024**2 or result > 50 * 1024**3:
        raise ValueError("invalid backup folder limit")
    return result


def drive_api():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    credentials = Credentials(
        token=None,
        refresh_token=os.environ["BACKUP_DRIVE_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["BACKUP_DRIVE_CLIENT_ID"],
        client_secret=os.environ["BACKUP_DRIVE_CLIENT_SECRET"],
        scopes=[SCOPE],
    )
    credentials.refresh(Request())
    return build("drive", "v3", credentials=credentials, cache_discovery=False)


def list_pages(request_factory, key):
    token = None
    for _ in range(100):
        page = execute(request_factory(token))
        yield from page.get(key, ())
        token = page.get("nextPageToken")
        if not token:
            return
    raise ValueError("too many Drive inventory pages")


def private_owner_only(api, file_id: str) -> None:
    permissions = list(list_pages(lambda token: api.permissions().list(
        fileId=file_id, pageToken=token, fields="nextPageToken,permissions(type,role)", pageSize=100,
    ), "permissions"))
    if len(permissions) != 1 or permissions[0] != {"type": "user", "role": "owner"}:
        raise ValueError("backup destination must be private and owner-only")


def verify_folder(api, folder_id: str, owner: str, size: int, max_bytes: int) -> list[dict]:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{10,150}", folder_id):
        raise ValueError("invalid Drive folder id")
    profile = execute(api.about().get(fields="user(emailAddress),storageQuota(limit,usage)"))
    if profile.get("user", {}).get("emailAddress", "").casefold() != owner.casefold():
        raise ValueError("Drive account is not the configured owner")
    quota = profile.get("storageQuota", {})
    if "limit" not in quota or "usage" not in quota:
        raise ValueError("Drive quota not verified")
    if int(quota["limit"]) - int(quota["usage"]) - size < MIN_FREE_BYTES:
        raise ValueError("insufficient Drive quota reserve")
    folder = execute(api.files().get(fileId=folder_id, fields="id,mimeType,ownedByMe,trashed"))
    if folder.get("id") != folder_id or folder.get("mimeType") != FOLDER_MIME or not folder.get("ownedByMe") or folder.get("trashed"):
        raise ValueError("invalid or unowned Drive backup folder")
    private_owner_only(api, folder_id)
    items = list(list_pages(lambda token: api.files().list(
        q=f"'{folder_id}' in parents and trashed = false", pageToken=token,
        fields=f"nextPageToken,files({FIELDS})", pageSize=1000, spaces="drive",
    ), "files"))
    # Dedicated folder, no subfolders or non-binary items whose quota cannot
    # be accounted for. Never delete unfamiliar files to make room.
    for item in items:
        if item.get("mimeType") != FILE_MIME or "size" not in item:
            raise ValueError("backup folder contains unsupported item")
    if sum(int(item["size"]) for item in items) + size > max_bytes:
        raise ValueError("backup folder byte limit reached")
    return items


class DigestSink:
    """Bounded streamed readback; no decrypted contents and no extra file."""

    def __init__(self, limit: int):
        self.limit = limit
        self.count = 0
        self.digest = hashlib.sha256()

    def write(self, chunk: bytes) -> int:
        self.count += len(chunk)
        if self.count > self.limit:
            raise ValueError("Drive downloaded object exceeds expected size")
        self.digest.update(chunk)
        return len(chunk)


def upload_and_verify(api, path: Path, folder_id: str, owner: str, name: str, max_bytes: int) -> dict:
    from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

    if not FILE_PATTERN.fullmatch(name):
        raise ValueError("invalid backup filename")
    size = path.stat().st_size
    with path.open("rb") as stream:
        if not stream.read(22).startswith(b"age-encryption.org/v1"):
            raise ValueError("not an age encrypted archive")
        stream.seek(0)
        expected = hashlib.file_digest(stream, "sha256").hexdigest()
    verify_folder(api, folder_id, owner, size, max_bytes)
    request = api.files().create(
        body={"name": name, "parents": [folder_id], "mimeType": FILE_MIME,
              "appProperties": {"source": SOURCE, "sha256": expected}},
        media_body=MediaFileUpload(str(path), mimetype=FILE_MIME, chunksize=8 * 1024**2, resumable=True),
        fields=FIELDS,
    )
    result = None
    while result is None:
        _, result = request.next_chunk(num_retries=2)
    file_id = result["id"]
    remote = execute(api.files().get(fileId=file_id, fields=FIELDS))
    if (remote.get("name") != name or remote.get("parents") != [folder_id]
            or not remote.get("ownedByMe") or remote.get("trashed")
            or int(remote.get("size", -1)) != size
            or remote.get("appProperties") != {"source": SOURCE, "sha256": expected}):
        raise ValueError("unexpected Drive object metadata")
    # A shared folder or externally shared file is a hard error, not a
    # successful backup. Do not change permissions automatically.
    private_owner_only(api, file_id)
    sink = DigestSink(size)
    download = MediaIoBaseDownload(sink, api.files().get_media(fileId=file_id), chunksize=8 * 1024**2)
    done = False
    while not done:
        _, done = download.next_chunk(num_retries=2)
    if sink.count != size or sink.digest.hexdigest() != expected:
        raise ValueError("Drive backup readback checksum mismatch")
    verified = execute(api.files().update(
        fileId=file_id,
        body={"appProperties": {"source": SOURCE, "sha256": expected, "verified": "true"}},
        fields=FIELDS,
    ))
    if verified.get("appProperties", {}).get("verified") != "true":
        raise ValueError("Drive verification receipt missing")
    return verified


def retention_candidates(files: list[dict], folder_id: str, newest_id: str) -> list[dict]:
    """Plan only our verified archives, keep 7 latest dates + 4 older ISO weeks.

    Keep the newest successful file per date/week. Unknown or unverified
    objects and the newest confirmed file are never candidates.
    """
    valid = []
    for item in files:
        match = FILE_PATTERN.fullmatch(item.get("name", ""))
        props = item.get("appProperties", {})
        if (not match or props.get("source") != SOURCE
                or props.get("verified") != "true"
                or not re.fullmatch(r"[0-9a-f]{64}", props.get("sha256", ""))
                or not item.get("ownedByMe") or item.get("trashed")
                or item.get("parents") != [folder_id] or item.get("mimeType") != FILE_MIME
                or not item.get("id")):
            continue
        try:
            stamp = datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError:
            continue
        valid.append((stamp, item))
    valid.sort(key=lambda row: row[0], reverse=True)
    if not any(item["id"] == newest_id for _, item in valid):
        raise ValueError("new verified file not found; cannot plan retention")
    daily = {}
    for stamp, item in valid:
        if len(daily) == 7:
            break
        daily.setdefault(stamp.date(), item["id"])
    daily_weeks = {date.isocalendar()[:2] for date in daily}
    weekly = {}
    for stamp, item in valid:
        week = stamp.date().isocalendar()[:2]
        if week in daily_weeks:
            continue
        if len(weekly) == 4:
            break
        weekly.setdefault(week, item["id"])
    keep = {newest_id, *daily.values(), *weekly.values()}
    return [item for _, item in valid if item["id"] not in keep]


def run_drive(path: Path, stamp: str, suffix: str) -> None:
    owner = os.environ["BACKUP_DRIVE_OWNER_EMAIL"]
    folder_id = os.environ["BACKUP_DRIVE_FOLDER_ID"]
    max_bytes = positive_limit(os.getenv("BACKUP_DRIVE_MAX_BYTES", str(MAX_FOLDER_BYTES)))
    api = drive_api()
    name = f"food-porn-postgres-{stamp}-{suffix}.dump.age"
    verified = upload_and_verify(api, path, folder_id, owner, name, max_bytes)
    # Retention planning only in this release; never delete real backups until
    # the owner independently validates a restore and authorizes pruning.
    files = verify_folder(api, folder_id, owner, 0, max_bytes)
    candidates = retention_candidates(files, folder_id, verified["id"])
    print(f"BACKUP_OK drive {name} bytes={path.stat().st_size} retention_candidates={len(candidates)}", flush=True)
