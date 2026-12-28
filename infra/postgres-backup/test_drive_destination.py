import hashlib
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from drive_destination import (
    FILE_MIME,
    FOLDER_MIME,
    SOURCE,
    DigestSink,
    retention_candidates,
    upload_and_verify,
    verify_folder,
)

FOLDER = "privateFolder123456"
OWNER = "owner@example.test"
ARCHIVE = b"age-encryption.org/v1\n" + b"encrypted fixture"
NAME = "food-porn-postgres-20261228T020000Z-" + "a" * 32 + ".dump.age"
SHA = hashlib.sha256(ARCHIVE).hexdigest()


def request(value):
    obj = Mock()
    obj.execute.return_value = value
    return obj


def fixture_api():
    api = Mock()
    api.about().get.return_value = request({
        "user": {"emailAddress": OWNER}, "storageQuota": {"limit": str(15 * 1024**3), "usage": "0"},
    })
    api.files().get.return_value = request({
        "id": FOLDER, "mimeType": FOLDER_MIME, "ownedByMe": True, "trashed": False,
    })
    api.permissions().list.return_value = request({"permissions": [{"type": "user", "role": "owner"}]})
    api.files().list.return_value = request({"files": []})
    return api


def archive_record(stamp, n, *, verified=True):
    return {
        "id": str(n), "mimeType": FILE_MIME, "parents": [FOLDER], "ownedByMe": True,
        "name": f"food-porn-postgres-{stamp:%Y%m%dT%H%M%SZ}-{n:032x}.dump.age",
        "appProperties": {"source": SOURCE, "sha256": SHA, "verified": "true" if verified else "false"},
        "size": str(len(ARCHIVE)),
    }


class DriveBackupTest(unittest.TestCase):
    def test_check_owner_quota_private_folder_and_limit(self):
        api = fixture_api()
        self.assertEqual(verify_folder(api, FOLDER, OWNER, len(ARCHIVE), 2 * 1024**3), [])
        with self.assertRaisesRegex(ValueError, "configured owner"):
            verify_folder(api, FOLDER, "other@example.test", 1, 1024**3)
        api.permissions().list.return_value = request({"permissions": [
            {"type": "user", "role": "owner"}, {"type": "anyone", "role": "reader"},
        ]})
        with self.assertRaisesRegex(ValueError, "owner-only"):
            verify_folder(api, FOLDER, OWNER, 1, 1024**3)
        api = fixture_api()
        api.about().get.return_value = request({
            "user": {"emailAddress": OWNER}, "storageQuota": {"limit": "1000", "usage": "0"},
        })
        with self.assertRaisesRegex(ValueError, "quota reserve"):
            verify_folder(api, FOLDER, OWNER, 1, 1024**3)
        api = fixture_api()
        api.files().list.return_value = request({"files": [{"mimeType": FILE_MIME, "size": "200"}]})
        with self.assertRaisesRegex(ValueError, "byte limit"):
            verify_folder(api, FOLDER, OWNER, 10, 200)
        api.files().create.assert_not_called()

    def test_full_readback_and_receipt_only_after_checksum(self):
        class Download:
            def __init__(self, sink, *args, **kwargs):
                self.sink = sink

            def next_chunk(self, **kwargs):
                self.sink.write(ARCHIVE)
                return None, True

        api = fixture_api()
        remote = {"id": "encryptedFile", "name": NAME, "parents": [FOLDER], "ownedByMe": True,
                  "mimeType": FILE_MIME, "size": str(len(ARCHIVE)),
                  "appProperties": {"source": SOURCE, "sha256": SHA}}
        folder_request = api.files().get.return_value
        api.files().get.side_effect = [folder_request, request(remote)]
        api.files().create.return_value.next_chunk.return_value = (None, remote)
        api.files().update.return_value = request({
            **remote, "appProperties": {**remote["appProperties"], "verified": "true"},
        })
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.age"
            path.write_bytes(ARCHIVE)
            with patch("googleapiclient.http.MediaIoBaseDownload", Download):
                result = upload_and_verify(api, path, FOLDER, OWNER, NAME, 2 * 1024**3)
            self.assertEqual(result["appProperties"]["verified"], "true")
            self.assertEqual(api.files().create.call_args.kwargs["body"]["parents"], [FOLDER])
            self.assertEqual(api.files().update.call_count, 1)
            api.files().delete.assert_not_called()

            class Corruption(Download):
                def next_chunk(self, **kwargs):
                    self.sink.write(b"x" * len(ARCHIVE))
                    return None, True

            api.files().get.side_effect = [folder_request, request(remote)]
            api.files().update.reset_mock()
            with patch("googleapiclient.http.MediaIoBaseDownload", Corruption):
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    upload_and_verify(api, path, FOLDER, OWNER, NAME, 2 * 1024**3)
            api.files().update.assert_not_called()

    def test_reject_plaintext_even_before_api(self):
        api = fixture_api()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "plain.sql"
            path.write_bytes(b"CREATE TABLE sample;")
            with self.assertRaisesRegex(ValueError, "not an age"):
                upload_and_verify(api, path, FOLDER, OWNER, NAME, 2 * 1024**3)
        api.about().get.assert_not_called()
        with self.assertRaisesRegex(ValueError, "exceeds expected"):
            DigestSink(2).write(b"123")

    def test_retention_is_scoped_and_keeps_newest(self):
        now = datetime(2026, 12, 28, tzinfo=UTC)
        records = [archive_record(now - timedelta(days=i), i) for i in range(45)]
        unverified = archive_record(now - timedelta(days=100), 990, verified=False)
        other = archive_record(now - timedelta(days=101), 991)
        other["parents"] = ["otherfolder"]
        old_foreign = archive_record(now - timedelta(days=120), 992)
        old_foreign["appProperties"]["source"] = "foreign"
        candidates = retention_candidates(records + [unverified, other, old_foreign], FOLDER, "0")
        ids = {x["id"] for x in candidates}
        self.assertTrue(all(str(i) not in ids for i in range(7)))
        self.assertTrue(all(x not in ids for x in ("990", "991", "992")))
        self.assertEqual(len(records) - len(candidates), 11)
        with self.assertRaisesRegex(ValueError, "new verified"):
            retention_candidates(records, FOLDER, "missing")
