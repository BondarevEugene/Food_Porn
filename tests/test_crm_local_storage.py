"""Inspect the mounted volume without disclosing file contents or following links."""

import os

import pytest

from app.crm import local_storage


def _file(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_inventory_counts_products_and_orders_without_double_counting(tmp_path):
    _file(tmp_path, "uploads/144/original.jpg", b"a" * 4)
    _file(tmp_path, "generated/144/menu.pdf", b"b" * 8)
    _file(tmp_path, "generated/wallpapers/123/job/result.jpg", b"c" * 7)
    _file(tmp_path, "miniapp_jobs/123/job/meta.json", b"d" * 3)
    _file(tmp_path, "cache/gift_scratch/work.tmp", b"e" * 2)
    _file(tmp_path, "unmanaged/no-scan.pdf", b"a lot")
    result = local_storage.inventory(tmp_path, search="144", category="menu")
    assert result["status"] == "ok"
    assert result["used_bytes"] == 24
    assert result["file_count"] == 5
    assert [g["bytes"] for g in result["groups"]] == [12, 10, 2]
    assert [f["path"] for f in result["items"]] == ["generated/144/menu.pdf", "uploads/144/original.jpg"]
    assert result["total"] == 2
    assert str(tmp_path) not in str(result)


def test_inventory_doesnt_follow_symbolic_links_or_read_files(tmp_path):
    volume = tmp_path / "volume"
    outside = _file(tmp_path, "other/not-approved.txt", b"sensitive content")
    _file(volume, "generated/7/safe.pdf", b"content")
    (volume / "generated" / "linked-directory").symlink_to(outside.parent, target_is_directory=True)
    (volume / "generated" / "linked-file").symlink_to(outside)
    (volume / "uploads").symlink_to(outside.parent, target_is_directory=True)
    result = local_storage.inventory(volume)
    assert result["status"] == "partial"
    assert result["used_bytes"] == 7
    assert [item["path"] for item in result["items"]] == ["generated/7/safe.pdf"]
    assert "not-approved.txt" not in str(result)


def test_inventory_caps_scan_and_never_labels_lower_bound_exact(tmp_path, monkeypatch):
    for i in range(10):
        _file(tmp_path, f"generated/{i}.pdf", b"x")
    monkeypatch.setattr(local_storage, "SCAN_LIMIT", 4)
    result = local_storage.inventory(tmp_path)
    assert result["status"] == "partial"
    assert result["truncated"]
    assert result["file_count"] == 4


def test_inventory_pages_metadata_and_clamps_page_after_deletion(tmp_path, monkeypatch):
    for i in range(4):
        _file(tmp_path, f"generated/1/{i}.pdf", b"x" * (i + 1))
    monkeypatch.setattr(local_storage, "PAGE_SIZE", 2)
    result = local_storage.inventory(tmp_path, page=10)
    assert result["page"] == 2
    assert [item["bytes"] for item in result["items"]] == [2, 1]


def test_delete_uses_exact_pdf_revision_and_does_not_follow_links(tmp_path):
    volume = tmp_path / "volume"
    name = "generated/7/food_porn_menu_7_A3_print.pdf"
    original = _file(volume, name, b"original")
    revision = local_storage.inventory(volume)["items"][0]["delete_revision"]
    original.write_bytes(b"replacement")
    with pytest.raises(FileExistsError):
        local_storage.delete_print_pdf(volume, name, revision)
    assert original.read_bytes() == b"replacement"

    outside = _file(tmp_path / "outside", name, b"outside")
    original.unlink()
    original.parent.rmdir()
    original.parent.symlink_to(outside.parent, target_is_directory=True)
    with pytest.raises(OSError):
        local_storage.delete_print_pdf(volume, name, revision)
    assert outside.read_bytes() == b"outside"


def test_local_delete_accepts_only_exact_print_name():
    assert local_storage.print_pdf_order("generated/7/food_porn_menu_7_A3_print.pdf") == 7
    for name in (
        "generated/7/food_porn_menu_8_A3_print.pdf",
        "uploads/7/food_porn_menu_7_A3_print.pdf",
        "generated/7/../food_porn_menu_7_A3_print.pdf",
        "/generated/7/food_porn_menu_7_A3_print.pdf",
    ):
        assert local_storage.print_pdf_order(name) is None


def test_filter_totals_cover_every_page_but_exclude_other_products(tmp_path, monkeypatch):
    oldest = _file(tmp_path, "generated/2/old.pdf", b"123")
    newer = _file(tmp_path, "generated/2/new.pdf", b"123456")
    _file(tmp_path, "generated/4/other.pdf", b"1234567890")
    _file(tmp_path, "generated/wallpapers/job/result.jpg", b"gift")
    os.utime(oldest, (100, 100))
    os.utime(newer, (200, 200))
    monkeypatch.setattr(local_storage, "PAGE_SIZE", 1)

    one = local_storage.inventory(tmp_path, category="menu", search="generated/2/", sort="oldest")
    two = local_storage.inventory(tmp_path, page=2, category="menu", search="generated/2/", sort="oldest")
    assert one["total"] == two["total"] == 2
    assert one["matched_bytes"] == two["matched_bytes"] == 9
    assert one["items"][0]["path"] == "generated/2/old.pdf"
    assert two["items"][0]["path"] == "generated/2/new.pdf"
    assert one["used_bytes"] == 23
    assert oldest.read_bytes() == b"123" and newer.read_bytes() == b"123456"
