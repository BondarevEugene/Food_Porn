from types import SimpleNamespace

from app.config import Settings
from app.crm import system_status


def test_groups_folders_on_same_mount_and_separates_container(tmp_path, monkeypatch):
    volume = tmp_path / "volume"
    for relative in ("uploads", "generated", "cache"):
        (volume / relative).mkdir(parents=True)
    monkeypatch.setattr(system_status, "_mounts", lambda: {"/", str(volume)})
    monkeypatch.setattr(system_status.shutil, "disk_usage", lambda _: SimpleNamespace(total=100, used=96, free=4))
    actual = system_status._disk_snapshot(Settings(_env_file=None, storage_root=volume), str(volume))
    assert actual["volume_state"] == "verified"
    disk = next(d for d in actual["filesystems"] if d["verified_railway_mount"])
    assert disk["roles"] == ["railway_volume", "project_storage", "uploads", "generated", "cache"]
    assert (disk["total_bytes"], disk["percent"], disk["pressure"]) == (100, 96, "critical")
    assert next(d for d in actual["filesystems"] if "temporary" in d["roles"])["verified_railway_mount"] is False


def test_declared_mount_does_not_make_container_storage_persistent(tmp_path, monkeypatch):
    volume = tmp_path / "unmounted"
    volume.mkdir()
    monkeypatch.setattr(system_status, "_mounts", lambda: {"/"})
    monkeypatch.setattr(system_status.shutil, "disk_usage", lambda _: SimpleNamespace(total=500, used=50, free=450))
    actual = system_status._disk_snapshot(Settings(_env_file=None, storage_root=volume), str(volume))
    assert actual["volume_state"] == "unverified"
    assert all(not d["verified_railway_mount"] for d in actual["filesystems"])
    assert {"uploads", "generated", "cache"} <= set(actual["unavailable"])


def test_context_and_resources_are_from_fixed_safe_fields(monkeypatch):
    context = system_status.railway_context({
        "RAILWAY_PROJECT_NAME": "Меню",
        "RAILWAY_GIT_COMMIT_SHA": "nope",
        "RAILWAY_VOLUME_MOUNT_PATH": "/a/../b",
        "RAILWAY_TOKEN": "should-never-be-in-the-response",
    })
    assert context["project"] == "Меню"
    assert context["commit"] is None and context["mount_path"] is None
    assert "should-never-be-in-the-response" not in str(context)
    files = {"cpu.max": "125000 100000", "memory.max": "max", "memory.current": "1050"}
    monkeypatch.setattr(system_status, "_read_cgroup", files.__getitem__)
    snap = system_status._resources()
    assert snap["cpu_quota_cores"] == 1.25
    assert snap["memory_limit_bytes"] is None and snap["memory_current_bytes"] == 1050
    assert system_status._model("sk-proj-unknown") == "custom_model"
