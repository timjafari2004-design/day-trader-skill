"""Stream a local volume backup or validate and restore one (no shell tools).

Stop all writers before invoking this tool for cross-database consistency.
SQLite's backup API protects each database individually while reading.
"""
import argparse
from contextlib import closing
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import sys
import tarfile
import tempfile

MAX_RESTORE_BYTES = 1024 * 1024 * 1024


def backup(directory, output):
    root = Path(directory).resolve()
    with tempfile.TemporaryDirectory() as task_temp:
        staged = Path(task_temp)
        with tarfile.open(fileobj=output, mode='w|gz') as archive:
            for path in sorted(root.rglob('*')):
                rel = path.relative_to(root)
                if path.is_symlink():
                    raise ValueError('Symlinks im Datenverzeichnis sind für Backups nicht erlaubt')
                if not path.is_file() or rel.parts[0] == 'backups' or path.name.endswith(('-wal','-shm','-journal')):
                    continue
                source = path
                if path.suffix in ('.sqlite3','.sqlite','.db'):
                    source = staged / rel
                    source.parent.mkdir(parents=True, exist_ok=True)
                    with closing(sqlite3.connect('file:' + str(path) + '?mode=ro', uri=True)) as original:
                        with closing(sqlite3.connect(source)) as copy:
                            original.backup(copy)
                archive.add(source, arcname=str(rel), recursive=False)


def restore(directory, source):
    root = Path(directory).resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory() as task_temp:
        staged = Path(task_temp)
        seen, total = set(), 0
        with tarfile.open(fileobj=source, mode='r|gz') as archive:
            for item in archive:
                rel = PurePosixPath(item.name)
                if (not item.isfile() or rel.is_absolute() or '..' in rel.parts or not rel.parts
                        or item.name in seen):
                    raise ValueError('Unsicherer oder doppelter Archivpfad')
                seen.add(item.name)
                total += item.size
                if total > MAX_RESTORE_BYTES or len(seen) > 100000:
                    raise ValueError('Backup überschreitet das Wiederherstellungslimit von 1 GiB')
                target = staged.joinpath(*rel.parts)
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with archive.extractfile(item) as data, target.open('wb') as output:
                    shutil.copyfileobj(data, output)
                target.chmod(0o600)
                if target.suffix in ('.sqlite3','.sqlite','.db'):
                    db = sqlite3.connect('file:' + str(target) + '?mode=ro', uri=True)
                    try:
                        if db.execute('PRAGMA integrity_check').fetchone() != ('ok',):
                            raise ValueError('Beschädigte SQLite-Datenbank im Backup')
                    finally:
                        db.close()
        if not seen:
            raise ValueError('Leeres Backup')
        for path in staged.rglob('*'):
            if not path.is_file():
                continue
            target = root / path.relative_to(staged)
            if not target.resolve().is_relative_to(root):
                raise ValueError('Zielpfad verlässt das Datenverzeichnis')
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copyfile(path, target)
            target.chmod(0o600)
        auth_db = root / 'auth/auth.sqlite3'
        if auth_db.exists():
            db = sqlite3.connect(auth_db)
            try:
                with db:
                    db.execute('DELETE FROM auth_sessions')
                    db.execute('DELETE FROM auth_attempts')
            finally:
                db.close()


def main():
    parser = argparse.ArgumentParser(description='Lokales Datenbackup via stdin/stdout; alle Schreiber vorher stoppen')
    parser.add_argument('command', choices=['backup','restore'])
    parser.add_argument('--data-dir', default='/data')
    args = parser.parse_args()
    os.umask(0o077)
    if args.command == 'backup':
        backup(args.data_dir, sys.stdout.buffer)
    else:
        restore(args.data_dir, sys.stdin.buffer)


if __name__ == '__main__':
    main()
