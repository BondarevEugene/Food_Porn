"""Private, explicitly requested copies of completed print PDFs; no deletion."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.crm.local_storage import _revision, print_pdf_order
from app.database.models import FileKind, MenuStatus

BUCKET = "food-porn-order-archive"
CONNECTION = "food-porn-order-archive"
MAX_BYTES = 32 * 1024 * 1024
_LOCK = threading.BoundedSemaphore(1)


class ArchiveUnavailable(ValueError):
    """The configuration, authoritative file or verified copy is unavailable."""


@dataclass(frozen=True)
class ArchiveReceipt:
    key: str
    size: int
    etag: str


def configured(env: Mapping[str, str] | None = None) -> bool:
    env = env if env is not None else os.environ
    return bool(
        re.fullmatch(r"[a-f0-9]{32}", env.get("FOOD_ARCHIVE_R2_ACCOUNT_ID", ""))
        and env.get("FOOD_ARCHIVE_R2_ACCESS_KEY_ID")
        and env.get("FOOD_ARCHIVE_R2_SECRET_ACCESS_KEY")
    )


def _client():
    if not configured():
        raise ArchiveUnavailable("Архив заказов ещё не подключён.")
    account = os.environ["FOOD_ARCHIVE_R2_ACCOUNT_ID"]
    return boto3.client(
        "s3",
        endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
        region_name="auto",
        aws_access_key_id=os.environ["FOOD_ARCHIVE_R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["FOOD_ARCHIVE_R2_SECRET_ACCESS_KEY"],
        config=Config(
            s3={"addressing_style": "path"}, connect_timeout=5, read_timeout=12,
            retries={"total_max_attempts": 2, "mode": "standard"},
            request_checksum_calculation="when_required", response_checksum_validation="when_required",
        ),
    )


def menu_pdf_path(menu, root: Path, *, for_read: bool = False) -> str:
    statuses = (MenuStatus.COMPLETED, MenuStatus.SENT_TO_PRINTSHOP) if for_read else (MenuStatus.COMPLETED,)
    if menu.status not in statuses or not menu.is_paid or menu.processing_token:
        raise ArchiveUnavailable("Копировать можно только завершённый сет с готовыми файлами.")
    paths = [Path(file.path) for file in menu.files if file.kind == FileKind.PRINT_PDF]
    if len(paths) != 1:
        raise ArchiveUnavailable("Печатный PDF не привязан к этому сету.")
    # Normalize the managed root only, not the file or its parents: symlinks
    # in generated/ or its descendants must not be used to read another file.
    try:
        relative = paths[0].absolute().relative_to(root.absolute()).as_posix()
    except ValueError:
        raise ArchiveUnavailable("Печатный PDF расположен вне хранилища заказа.") from None
    if print_pdf_order(relative) != menu.id:
        raise ArchiveUnavailable("Файл не совпадает с печатным PDF этого сета.")
    return relative


def read_managed_version(root: Path, relative: str) -> tuple[bytes, str]:
    if print_pdf_order(relative) is None or not hasattr(os, "O_NOFOLLOW"):
        raise ArchiveUnavailable("Не удалось безопасно прочитать печатный PDF.")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    descriptors = []
    try:
        descriptors.append(os.open(root.resolve(), flags | os.O_DIRECTORY))
        device = os.fstat(descriptors[0]).st_dev
        folder, order, name = relative.split("/")
        for part in (folder, order):
            descriptors.append(os.open(part, flags | os.O_DIRECTORY, dir_fd=descriptors[-1]))
            if os.fstat(descriptors[-1]).st_dev != device:
                raise ArchiveUnavailable("Файл не на рабочем томе.")
        fd = os.open(name, flags | os.O_NONBLOCK, dir_fd=descriptors[-1])
        with os.fdopen(fd, "rb") as src:
            info = os.fstat(src.fileno())
            if (
                not stat.S_ISREG(info.st_mode) or info.st_dev != device
                or info.st_nlink != 1 or not 1024 <= info.st_size <= MAX_BYTES
            ):
                raise ArchiveUnavailable("Поддерживается обычный печатный PDF размером до 32 МБ.")
            payload = src.read(MAX_BYTES + 1)
            after = os.fstat(src.fileno())
            if (
                len(payload) != info.st_size or not payload.startswith(b"%PDF-")
                or (info.st_mtime_ns, info.st_ctime_ns) != (after.st_mtime_ns, after.st_ctime_ns)
            ):
                raise ArchiveUnavailable("Файл изменился или не является PDF.")
            return payload, _revision(after)
    except OSError as exc:
        raise ArchiveUnavailable("Печатный PDF отсутствует или не читается.") from exc
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def _read_managed_pdf(root: Path, relative: str) -> bytes:
    return read_managed_version(root, relative)[0]


def archive_copy(root: Path, relative: str) -> ArchiveReceipt:
    """Copy and read back one exact version; existing local and cloud files are untouched."""
    if not _LOCK.acquire(blocking=False):
        raise ArchiveUnavailable("Уже проверяется другой файл. Повторите позже.")
    try:
        client = _client()
        payload = _read_managed_pdf(root, relative)
        digest = hashlib.sha256(payload).hexdigest()
        _, order, name = relative.split("/")
        key = f"food-porn/menu/v1/{order}/{digest}/{name}"
        try:
            client.put_object(
                Bucket=BUCKET, Key=key, Body=payload, ContentType="application/pdf", IfNoneMatch="*",
            )
        except ClientError as exc:
            # The same immutable name may exist after a retry. Still compare
            # every downloaded byte; do not overwrite an unexpected object.
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
                raise
        stored = client.get_object(Bucket=BUCKET, Key=key)
        body = stored["Body"]
        verification = hashlib.sha256()
        seen = 0
        try:
            if stored.get("ContentLength") != len(payload):
                raise ArchiveUnavailable("Размер копии в архиве не совпал.")
            for chunk in body.iter_chunks(chunk_size=1024 * 1024):
                seen += len(chunk)
                if seen > len(payload):
                    raise ArchiveUnavailable("Размер копии в архиве не совпал.")
                verification.update(chunk)
        finally:
            body.close()
        if seen != len(payload) or verification.hexdigest() != digest:
            raise ArchiveUnavailable("Содержимое архива не совпало с оригиналом.")
        etag = str(stored.get("ETag", "")).strip('"')
        if not etag or len(etag) > 255:
            raise ArchiveUnavailable("Хранилище не подтвердило версию файла.")
        return ArchiveReceipt(key=key, size=seen, etag=etag)
    finally:
        _LOCK.release()
