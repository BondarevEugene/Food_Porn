"""A verified private archive copy never removes a working file."""

import io
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

from app.crm import menu_archive
from app.database.models import FileKind, MenuStatus

RELATIVE = "generated/145/food_porn_menu_145_A3_print.pdf"
PDF = b"%PDF-1.6\n" + b"x" * 1500


class Body(io.BytesIO):
    def iter_chunks(self, chunk_size):
        while chunk := self.read(chunk_size):
            yield chunk


class Storage:
    def __init__(self):
        self.objects = {}
        self.corrupt = False

    def put_object(self, Bucket, Key, Body, ContentType, IfNoneMatch):
        assert Bucket == menu_archive.BUCKET and ContentType == "application/pdf"
        assert IfNoneMatch == "*"
        if Key in self.objects:
            raise ClientError({"ResponseMetadata": {"HTTPStatusCode": 412}}, "PutObject")
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        assert Bucket == menu_archive.BUCKET
        data = self.objects[Key]
        if self.corrupt:
            data = b"?" * len(data)
        return dict(Body=Body(data), ContentLength=len(data), ETag='"immutable"')


def test_private_copy_is_repeatable_and_verifies_every_byte(tmp_path, monkeypatch):
    path = tmp_path / RELATIVE
    path.parent.mkdir(parents=True)
    path.write_bytes(PDF)
    storage = Storage()
    monkeypatch.setattr(menu_archive, "_client", lambda: storage)

    first = menu_archive.archive_copy(tmp_path, RELATIVE)
    second = menu_archive.archive_copy(tmp_path, RELATIVE)
    assert first == second
    assert first.key.startswith("food-porn/menu/v1/145/")
    assert first.size == len(PDF)
    assert len(storage.objects) == 1
    assert path.read_bytes() == PDF

    storage.corrupt = True
    with pytest.raises(menu_archive.ArchiveUnavailable, match="не совпало"):
        menu_archive.archive_copy(tmp_path, RELATIVE)
    assert path.read_bytes() == PDF


def test_symlink_is_not_read_for_upload(tmp_path, monkeypatch):
    volume = tmp_path / "volume"
    volume.mkdir()
    external = tmp_path / "outside"
    file = external / "145" / "food_porn_menu_145_A3_print.pdf"
    file.parent.mkdir(parents=True)
    file.write_bytes(PDF)
    (volume / "generated").symlink_to(external, target_is_directory=True)
    storage = Storage()
    monkeypatch.setattr(menu_archive, "_client", lambda: storage)
    with pytest.raises(menu_archive.ArchiveUnavailable):
        menu_archive.archive_copy(volume, RELATIVE)
    assert not storage.objects


def test_only_completed_order_with_its_own_registered_pdf(tmp_path):
    menu = SimpleNamespace(
        status=MenuStatus.COMPLETED, is_paid=True, processing_token=None, id=145,
        files=[SimpleNamespace(kind=FileKind.PRINT_PDF, path=str(tmp_path / RELATIVE))],
    )
    assert menu_archive.menu_pdf_path(menu, tmp_path) == RELATIVE
    menu.status = MenuStatus.QUEUED
    with pytest.raises(menu_archive.ArchiveUnavailable, match="завершённый"):
        menu_archive.menu_pdf_path(menu, tmp_path)
    menu.status = MenuStatus.COMPLETED
    menu.id = 999
    with pytest.raises(menu_archive.ArchiveUnavailable, match="не совпадает"):
        menu_archive.menu_pdf_path(menu, tmp_path)
