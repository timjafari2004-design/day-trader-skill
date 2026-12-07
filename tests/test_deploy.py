"""Validate local backup/restore safety without a Docker daemon."""
import importlib.util
import io
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest

DEPLOY = Path(__file__).resolve().parents[1] / 'deploy/backup.py'
spec = importlib.util.spec_from_file_location('deploy_backup', DEPLOY)
backup_tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup_tool)


class VolumeBackup(unittest.TestCase):
    def test_roundtrip_sqlite_and_private_file(self):
        with tempfile.TemporaryDirectory() as left, tempfile.TemporaryDirectory() as right:
            root = Path(left)
            (root/'auth').mkdir()
            (root/'auth/access-code.txt').write_text('test-only-code')
            with sqlite3.connect(root/'paper.sqlite3') as db:
                db.execute('CREATE TABLE funds(amount TEXT)')
                db.execute('INSERT INTO funds VALUES(?)',('500.00',))
            archive = io.BytesIO()
            backup_tool.backup(left,archive)
            archive.seek(0)
            backup_tool.restore(right,archive)
            self.assertEqual((Path(right)/'auth/access-code.txt').read_text(),'test-only-code')
            with sqlite3.connect(Path(right)/'paper.sqlite3') as db:
                self.assertEqual(db.execute('SELECT amount FROM funds').fetchone(),('500.00',))
            self.assertEqual((Path(right)/'auth/access-code.txt').stat().st_mode & 0o777,0o600)

    def test_restore_rejects_traversal_symlink_and_duplicates(self):
        for filename, kind in [('../outside',tarfile.REGTYPE),('/outside',tarfile.REGTYPE),('link',tarfile.SYMTYPE)]:
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive,mode='w:gz') as tar:
                member = tarfile.TarInfo(filename)
                member.type = kind
                tar.addfile(member, io.BytesIO())
            archive.seek(0)
            with tempfile.TemporaryDirectory() as target, self.assertRaises(ValueError):
                backup_tool.restore(target,archive)

    def test_restore_rejects_duplicate_members(self):
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive,mode='w:gz') as tar:
            for _ in range(2):
                member = tarfile.TarInfo('duplicate.txt')
                member.size = 1
                tar.addfile(member,io.BytesIO(b'x'))
        archive.seek(0)
        with tempfile.TemporaryDirectory() as target, self.assertRaises(ValueError):
            backup_tool.restore(target,archive)

    def test_invalid_database_does_not_overwrite_existing_data(self):
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive,mode='w:gz') as tar:
            member = tarfile.TarInfo('paper.sqlite3')
            member.size = 3
            tar.addfile(member,io.BytesIO(b'bad'))
        archive.seek(0)
        with tempfile.TemporaryDirectory() as target:
            sentinel = Path(target)/'paper.sqlite3'
            sentinel.write_bytes(b'original')
            with self.assertRaises(sqlite3.DatabaseError):
                backup_tool.restore(target,archive)
            self.assertEqual(sentinel.read_bytes(),b'original')

    def test_sessions_revoked_on_restore(self):
        with tempfile.TemporaryDirectory() as left, tempfile.TemporaryDirectory() as right:
            auth = Path(left)/'auth'
            auth.mkdir()
            with sqlite3.connect(auth/'auth.sqlite3') as db:
                db.executescript('CREATE TABLE auth_sessions(token TEXT); CREATE TABLE auth_attempts(peer TEXT);')
                db.execute('INSERT INTO auth_sessions VALUES(?)',('fake-session',))
                db.execute('INSERT INTO auth_attempts VALUES(?)',('fake-peer',))
            archive = io.BytesIO()
            backup_tool.backup(left,archive)
            archive.seek(0)
            backup_tool.restore(right,archive)
            with sqlite3.connect(Path(right)/'auth/auth.sqlite3') as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM auth_sessions').fetchone()[0],0)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM auth_attempts').fetchone()[0],0)


if __name__ == '__main__':
    unittest.main()
