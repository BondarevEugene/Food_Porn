import os

import pytest

from app.services.storage_breakdown import measure_storage


def test_breakdown_groups_files_without_exposing_paths(tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    file = uploads / "private-name"
    file.write_bytes(b"x" * 4096)
    elsewhere = tmp_path / "extra"
    elsewhere.mkdir()
    (elsewhere / "asset").write_bytes(b"x" * 8192)
    os.link(file, uploads / "another-reference")

    result = measure_storage(tmp_path)
    assert result.complete
    assert result.allocated_bytes["uploads"] == 4096
    assert result.allocated_bytes["other"] == 8192
    assert "private-name" not in str(result)


def test_breakdown_marks_partial_scan(tmp_path):
    for i in range(5):
        (tmp_path / str(i)).write_bytes(b"x")
    result = measure_storage(tmp_path, max_entries=2)
    assert not result.complete
    assert result.scanned_entries == 2


def test_breakdown_skips_symlink_directory(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "file").write_bytes(b"x")
    try:
        (root / "uploads").symlink_to(other, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks unavailable")
    result = measure_storage(root)
    assert result.complete
    assert result.allocated_bytes["uploads"] == 0
    assert result.scanned_entries == 1
