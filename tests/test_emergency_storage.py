import os

from app.services.emergency_storage import prune_before


def test_prune_preserves_recent_and_protected_orders(tmp_path):
    for order in ("100", "101", "133", "134"):
        folder = tmp_path / "uploads" / order
        folder.mkdir(parents=True)
        file = folder / "photo.jpg"
        file.write_bytes(b"photo")
        if order == "101":
            os.utime(file, (2000000000, 2000000000))
            os.utime(folder, (2000000000, 2000000000))
        else:
            os.utime(file, (1, 1))
            os.utime(folder, (1, 1))
    assert prune_before(tmp_path, "2026-12-13T00:00:00+02:00") == 1
    assert not (tmp_path / "uploads" / "100").exists()
    for order in ("101", "133", "134"):
        assert (tmp_path / "uploads" / order / "photo.jpg").exists()
