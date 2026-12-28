import io
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from backup import db_environment, encrypted_dump, upload_and_check, validate_recipient


class ObjectBody(io.BytesIO):
    def iter_chunks(self, chunk_size):
        while chunk := self.read(chunk_size):
            yield chunk


class Store:
    def put_object(self, **kwargs):
        self.data = kwargs["Body"].read()
        assert kwargs["ContentLength"] == len(self.data)

    def get_object(self, **kwargs):
        return {"Body": ObjectBody(self.data)}


class TamperedStore(Store):
    def get_object(self, **kwargs):
        return {"Body": ObjectBody(b"x" * len(self.data))}


class BackupTest(unittest.TestCase):
    def test_only_internal_pg_server_and_password_not_in_command(self):
        env = db_environment("postgresql://report:p%40ss@postgres.railway.internal/railway")
        self.assertEqual(env["PGPASSWORD"], "p@ss")
        self.assertEqual(env["PGSSLMODE"], "require")
        self.assertEqual(env["PGHOST"], "postgres.railway.internal")
        for url in (
            "postgresql://a:b@external.example/railway",
            "postgresql://a:b@postgres.railway.internal/railway?sslmode=disable",
            "postgresql://a:b@postgres.railway.internal/railway?host=elsewhere.example",
        ):
            with self.assertRaises(ValueError):
                db_environment(url)

    def test_upload_checks_full_object_bytes(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "dump.age"
            path.write_bytes(b"encrypted fixture")
            upload_and_check(Store(), path, "private", "fixture")
            with self.assertRaisesRegex(ValueError, "verification failed"):
                upload_and_check(TamperedStore(), path, "private", "fixture")

    def test_reject_invalid_recipient_before_connecting(self):
        with self.assertRaisesRegex(ValueError, "public age recipient"):
            encrypted_dump(Path("/unused"), "", "wrong")

    def test_native_hybrid_and_legacy_recipients(self):
        pq = "age1pq1" + "a" * 1952
        classic = "age1" + "a" * 58
        validate_recipient(pq, require_pq=True)
        validate_recipient(classic)
        for invalid in (classic, pq + "\n", pq[:-1], "AGE-SECRET-KEY-" + "a" * 58):
            with self.assertRaises(ValueError):
                validate_recipient(invalid, require_pq=True)

    @unittest.skipUnless(os.environ.get("BACKUP_TEST_POSTGRES") == "1", "requires local Postgres")
    def test_real_dump_encryption_and_restore(self):
        import subprocess
        from unittest.mock import patch

        def command(*args, **kwargs):
            return subprocess.check_output(args, **kwargs)

        env = dict(os.environ, PGHOST="127.0.0.1", PGPORT="5432",
                   PGUSER="postgres", PGPASSWORD="fixture", PGDATABASE="postgres")
        command("createdb", "backup_fixture", env=env)
        command("createdb", "restore_fixture", env=env)
        command(
            "psql", "-v", "ON_ERROR_STOP=1", "-d", "backup_fixture", "-c",
            "CREATE TABLE sample (id int PRIMARY KEY); INSERT INTO sample VALUES (42);", env=env,
        )
        with TemporaryDirectory() as tmp:
            identity = Path(tmp) / "age.key"
            result = subprocess.run(
                ["age-keygen", "-o", str(identity)], capture_output=True, check=True, text=True,
            )
            recipient = result.stderr.strip().split()[-1]
            validate_recipient(recipient, require_pq=True)
            path = Path(tmp) / "backup.age"
            with patch("backup.db_environment", return_value=dict(env, PGDATABASE="backup_fixture")):
                encrypted_dump(path, "unused", recipient)
            self.assertTrue(path.read_bytes().startswith(b"age-encryption.org/v1"))
            upload_and_check(Store(), path, "private", "fixture")
            decrypted = command("age", "-d", "-i", str(identity), str(path))
            subprocess.run(
                ["pg_restore", "--exit-on-error", "--no-owner", "--no-privileges",
                 "-d", "restore_fixture"],
                input=decrypted, env=env, check=True,
            )
            restored = command("psql", "-At", "-d", "restore_fixture", "-c", "SELECT id FROM sample", env=env)
            self.assertEqual(restored.strip(), b"42")
            with patch("backup.db_environment", return_value=dict(env, PGDATABASE="does_not_exist")):
                with self.assertRaises(subprocess.CalledProcessError):
                    encrypted_dump(path, "unused", recipient)


if __name__ == "__main__":
    unittest.main()
