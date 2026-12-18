"""Legacy menu cleanup is bounded to reviewed, old, unlinked output files."""

import os

import pytest

from app.crm import legacy_menu_cleanup as cleanup


def old_file(root, path, payload=b"legacy output"):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(payload)
    old = cleanup.CUTOFF.timestamp() - 10
    os.utime(file, (old, old))
    return file


@pytest.mark.skipif(not cleanup.supports_delete(), reason="requires Linux file descriptor APIs")
def test_legacy_cleanup_protects_current_uploads_links_and_new_files(tmp_path):
    old = old_file(tmp_path, "generated/145/food_porn_menu_145_A3_print.pdf")
    cmyk = old_file(tmp_path, "generated/145/inside_cmyk.jpg")
    protected = [
        old_file(tmp_path, "generated/1/food_porn_menu_1_A3_print.pdf"),
        old_file(tmp_path, "generated/146/preview_outside.jpg"),
        old_file(tmp_path, "generated/145/user_photo.jpg"),
        old_file(tmp_path, "uploads/145/preview_outside.jpg"),
        old_file(tmp_path, "generated/wallpapers/desktop.jpg"),
        old_file(tmp_path, "elsewhere/preview_outside.jpg"),
    ]
    new = cmyk.with_name("outside_cmyk.jpg")
    new.write_bytes(b"fresh")
    hardlink = cmyk.with_name("preview_inside.jpg")
    hardlink.hardlink_to(protected[-1])
    (tmp_path / "generated/147").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    rows = cleanup.candidates(tmp_path, {1}, {"generated/146/preview_outside.jpg"})
    assert {p for p, _, _ in rows} == {
        "generated/145/food_porn_menu_145_A3_print.pdf", "generated/145/inside_cmyk.jpg",
    }
    assert cleanup.preview(rows)["batch_files"] == 2
    cmyk.write_bytes(b"changed since preview")
    result = cleanup.remove_batch(tmp_path, rows)
    assert result == {"deleted": 1, "bytes": len(b"legacy output"), "skipped": 1}
    assert not old.exists()
    assert all(p.exists() for p in [*protected, new, cmyk, hardlink])


@pytest.mark.skipif(not cleanup.supports_delete(), reason="requires Linux file descriptor APIs")
def test_batch_limit_is_the_same_in_preview_and_apply(tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup, "LIMIT", 2)
    for index in range(21, 24):
        old_file(tmp_path, f"generated/{index}/preview_inside.jpg")
    rows = cleanup.candidates(tmp_path, set(), set())
    preview = cleanup.preview(rows)
    assert preview["total_files"] == 3
    assert preview["batch_files"] == 2 and preview["total_bytes"] > preview["batch_bytes"]
    assert cleanup.remove_batch(tmp_path, rows)["deleted"] == 2
    assert len(cleanup.candidates(tmp_path, set(), set())) == 1
