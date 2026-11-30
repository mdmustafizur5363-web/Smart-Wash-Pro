"""Create and verify private BRAVION backups on the dedicated Linux mount."""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import signal
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
from typing import BinaryIO, Iterator
from uuid import uuid4


MOUNT = Path('/mnt/bravion-backup')
DEVICE = '/dev/mmcblk0p1'
UUID = 'bf4141c2-901d-437e-a1cb-2c71eb373228'
REPO = Path('/home/admin/projects/smart-wash-pro')
DEPLOYMENT = Path('/home/admin/smart-wash-pro-deployment')
POWEROFF_INHIBIT = Path('/run/bravion-poweroff/inhibit')
KINDS = {'daily': 'database', 'weekly': 'projects', 'release': 'releases'}
KEEP_DAYS = {'daily': 30, 'weekly': 56}
ENGINE = 'bravion-engine-v1'
REGISTRY = 'protected-backups.json'
REGISTRY_LIMIT = 64 * 1024
SNAPSHOT_LIMIT = 128 * 1024 * 1024
STORAGE_RESERVE = 256 * 1024 * 1024
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
NAME = re.compile(r'(daily|weekly|release)-(\d{8}T\d{6}Z)-[0-9a-f]{32}\Z')
STAGE = re.compile(r'\.stage-[0-9a-f]{32}\Z')
PROVENANCE = re.compile(r'\d{8}T\d{6}Z-[A-Za-z0-9.-]+\Z')
CONFIG_FILES = (
    'fstab', 'systemd/system/smart-wash-pro.service', 'systemd/system/smart-wash-kiosk.service',
    'systemd/system/smart-wash-pro.service.d/recovery.conf',
    'systemd/system/smart-wash-kiosk.service.d/recovery.conf',
)
DEPLOYMENT_FILES = (
    'RELEASE-COMMIT', 'ROLLBACK-COMMIT', 'RELEASE.txt', 'RUNBOOK.md', 'SHA256SUMS',
    'ARTIFACTS.txt', 'INSTALLATION.md', 'release/backend.tar.gz', 'release/touchscreen-dist.tar.gz',
    'rollback/backend.tar.gz', 'rollback/touchscreen-dist.tar.gz', 'rollback/backend-modes.tsv',
)


class BackupError(RuntimeError):
    pass


class RegistryError(BackupError):
    pass


@dataclass(frozen=True)
class ProtectedCheckpoint:
    category: str
    backup_id: str
    manifest_sha256: str
    reason: str


@dataclass(frozen=True)
class Sources:
    repo: Path
    database: Path
    etc: Path = Path('/etc')
    boot: Path = Path('/boot/firmware')
    deployment: Path = DEPLOYMENT


def path_parts(value: str) -> tuple[str, ...]:
    path = PurePosixPath(value)
    if not path.parts or path.is_absolute() or value != path.as_posix() or '..' in path.parts:
        raise BackupError('Unsafe relative path')
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise BackupError('Control character in path')
    return path.parts


@contextmanager
def directory(path: Path) -> Iterator[int]:
    if not path.is_absolute() or '..' in path.parts or path.anchor != '/':
        raise BackupError('Expected an absolute directory path')
    descriptor = os.open('/', DIRECTORY)
    try:
        for component in path.parts[1:]:
            child = os.open(component, DIRECTORY, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def mount_id(descriptor: int) -> int:
    fields = Path(f'/proc/self/fdinfo/{descriptor}').read_text().splitlines()
    return int(next(line.split()[1] for line in fields if line.startswith('mnt_id:')))


def check_mount(descriptor: int, path: Path, expected_uuid: str, expected_device: str) -> None:
    result = subprocess.run(
        ['/usr/bin/findmnt', '--kernel', '--mountpoint', str(path), '--json',
         '--output', 'TARGET,SOURCE,FSTYPE,UUID,MAJ:MIN,ID'], capture_output=True, check=False,
    )
    if result.returncode:
        raise BackupError('Dedicated backup mount is missing or unmounted')
    mounts = json.loads(result.stdout)['filesystems']
    if len(mounts) != 1:
        raise BackupError('Ambiguous backup mount')
    entry = mounts[0]
    device = os.fstat(descriptor).st_dev
    if (entry['target'], entry['source'], entry['fstype'], entry['uuid'], entry['maj:min'], str(entry['id'])) != (
        str(path), expected_device, 'ext4', expected_uuid, f'{os.major(device)}:{os.minor(device)}',
        str(mount_id(descriptor)),
    ):
        raise BackupError('Wrong backup filesystem UUID, type, device or mount identity')


@contextmanager
def private_directory(parent: int, name: str, *, create: bool = False) -> Iterator[int]:
    if len(path_parts(name)) != 1:
        raise BackupError('Expected one directory component')
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
    descriptor = os.open(name, DIRECTORY, dir_fd=parent)
    try:
        metadata = os.fstat(descriptor)
        if (mount_id(descriptor) != mount_id(parent) or metadata.st_uid != os.geteuid()
                or stat.S_IMODE(metadata.st_mode) != 0o700):
            raise BackupError('Backup directory is not private or on the verified mount')
        yield descriptor
    finally:
        os.close(descriptor)


@contextmanager
def file_at(parent: int, name: str, *, write: bool = False, private: bool = True) -> Iterator[BinaryIO]:
    parts = path_parts(name)
    descriptor = os.dup(parent)
    try:
        for component in parts[:-1]:
            child = os.open(component, DIRECTORY, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        if write and len(parts) != 1:
            raise BackupError('Expected a flat backup file name')
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL if write else os.O_RDONLY
        handle = os.open(parts[-1], flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=descriptor)
        with os.fdopen(handle, 'wb' if write else 'rb') as file:
            info = os.fstat(handle)
            if not stat.S_ISREG(info.st_mode) or (private and (
                info.st_nlink != 1 or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600
                or mount_id(handle) != mount_id(parent)
            )):
                raise BackupError('Unsafe backup file')
            yield file
            if write:
                file.flush()
                os.fsync(handle)
    finally:
        os.close(descriptor)


def poweroff_inhibited() -> bool:
    try:
        POWEROFF_INHIBIT.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


@contextmanager
def backup_lock(root: int) -> Iterator[int]:
    descriptor = os.open('.bravion-backup.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                         0o600, dir_fd=root)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or mount_id(descriptor) != mount_id(root)):
            raise BackupError('Unsafe backup lock')
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise BackupError('Another backup is running') from error
        if poweroff_inhibited():
            raise BackupError('System poweroff is in progress')
        yield descriptor
    finally:
        os.close(descriptor)


def check_free(descriptor: int, needed: int) -> None:
    space = os.fstatvfs(descriptor)
    if space.f_bavail * space.f_frsize < needed + STORAGE_RESERVE:
        raise BackupError('Insufficient free space on backup filesystem')


def database_counts(connection: sqlite3.Connection) -> dict[str, int]:
    if connection.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
        raise BackupError('SQLite integrity check failed')
    if connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
        raise BackupError('SQLite foreign key check failed')
    tables = connection.execute(
        "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    if not tables:
        raise BackupError('SQLite database has no application tables')
    counts = {}
    for name, in tables:
        quoted = '"' + name.replace('"', '""') + '"'
        counts[name] = connection.execute(f'SELECT COUNT(*) FROM {quoted}').fetchone()[0]
    return counts


def sqlite_snapshot(source: Path, stage: int) -> dict[str, int]:
    with directory(source.parent) as parent, file_at(parent, source.name, private=False):
        with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=5)) as live:
            live.execute('PRAGMA query_only=ON')
            page_size = live.execute('PRAGMA page_size').fetchone()[0]
            deadline = datetime.now(UTC) + timedelta(minutes=2)

            def progress(_status: int, _remaining: int, total: int) -> None:
                if datetime.now(UTC) >= deadline or page_size * total > SNAPSHOT_LIMIT:
                    raise BackupError('SQLite snapshot exceeded time or memory limit')

            with closing(sqlite3.connect(':memory:')) as snapshot:
                live.backup(snapshot, pages=256, progress=progress, sleep=0.05)
                counts = database_counts(snapshot)
                contents = snapshot.serialize()
                if contents[18:20] == b'\x02\x02':
                    contents = contents[:18] + b'\x01\x01' + contents[20:]
                with file_at(stage, 'database.sqlite3', write=True) as stream:
                    stream.write(contents)
    return counts


def git(repo: Path, *arguments: str, output: BinaryIO | None = None, pass_fds: tuple[int, ...] = ()) -> bytes:
    result = subprocess.run(['/usr/bin/git', '-C', str(repo), *arguments],
                            stdout=output if output is not None else subprocess.PIPE, stderr=subprocess.PIPE,
                            check=False, timeout=180, pass_fds=pass_fds,
                            env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'LC_ALL': 'C'})
    if result.returncode:
        raise BackupError(f'Git {arguments[0]} failed (exit {result.returncode})')
    return result.stdout or b''


def included_source(name: str) -> bool:
    parts = path_parts(name)
    forbidden = {'.git', '.venv', 'venv', 'node_modules', 'dist', 'build', '__pycache__', 'data',
                 'backups', 'storage', 'uploads', 'secrets', 'models', 'datasets', 'logs', '.pytest_cache'}
    filename = parts[-1].lower()
    return (not any(part.lower() in forbidden for part in parts)
            and (filename == '.env.example' or not filename.startswith('.env'))
            and not re.search(r'\.(pem|key|p12|pfx|sqlite[3]?|db|log|img|gz|zip|xz|bundle)([-.]|$)', filename))


def archive_file(archive: tarfile.TarFile, root: Path, name: str, member: str) -> None:
    path_parts(member)
    with directory(root) as parent, file_at(parent, name, private=False) as stream:
        initial = os.fstat(stream.fileno())
        item = tarfile.TarInfo(member)
        item.size = initial.st_size
        item.mode = 0o600 | (initial.st_mode & 0o100)
        item.mtime = int(initial.st_mtime)
        archive.addfile(item, stream)
        final = os.fstat(stream.fileno())
        if (final.st_size, final.st_mtime_ns, final.st_ctime_ns) != (
            initial.st_size, initial.st_mtime_ns, initial.st_ctime_ns,
        ):
            raise BackupError('An input file changed during archiving')


def regular_files(root: Path, prefix: str = '') -> Iterator[str]:
    with directory(root) as descriptor:
        for name in sorted(os.listdir(descriptor)):
            path_parts(name)
            info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            relative = prefix + name
            if stat.S_ISDIR(info.st_mode):
                yield from regular_files(root / name, relative + '/')
            elif stat.S_ISREG(info.st_mode):
                yield relative
            else:
                raise BackupError('Unexpected nonregular asset in touchscreen build')


def input_files(sources: Sources) -> list[tuple[Path, str, str]]:
    tracked = git(sources.repo, 'ls-files', '--cached', '--deduplicate', '-z')
    pending = git(sources.repo, 'ls-files', '--others', '--exclude-standard', '-z', '--',
                  'docs', 'scripts', 'tests', 'deployment')
    names = {os.fsdecode(name) for data in (tracked, pending) for name in data.split(b'\0') if name}
    selected = [(sources.repo, name, f'project/{name}') for name in sorted(names) if included_source(name)]
    build = sources.repo / 'touchscreen/dist'
    assets = list(regular_files(build))
    if 'index.html' not in assets or not any(name.endswith('.js') for name in assets):
        raise BackupError('Incomplete production touchscreen build')
    selected.extend((build, name, f'touchscreen-dist/{name}') for name in assets)
    selected.extend((sources.etc, name, f'system-config/etc/{name}') for name in CONFIG_FILES
                    if name == 'fstab' or os.path.lexists(sources.etc / name))
    selected.extend((sources.boot, name, f'system-config/boot/{name}') for name in ('config.txt', 'cmdline.txt'))
    with directory(sources.deployment) as descriptor:
        for name in sorted(os.listdir(descriptor)):
            if PROVENANCE.fullmatch(name):
                root = sources.deployment / name
                with directory(root):
                    selected.extend((root, path, f'deployment-provenance/{name}/{path}')
                                    for path in DEPLOYMENT_FILES if os.path.lexists(root / path))
    return selected


def project_backup(sources: Sources, stage: int) -> dict[str, str | bool]:
    head = git(sources.repo, 'rev-parse', '--verify', 'HEAD').decode().strip()
    status = git(sources.repo, 'status', '--porcelain=v1', '-z', '--untracked-files=normal')
    selected = input_files(sources)
    estimated = 0
    for root, path, _member in selected:
        with directory(root) as descriptor, file_at(descriptor, path, private=False) as stream:
            estimated += os.fstat(stream.fileno()).st_size + 1024
    check_free(stage, estimated + SNAPSHOT_LIMIT)
    with file_at(stage, 'project.tar.gz', write=True) as stream:
        with tarfile.open(fileobj=stream, mode='w|gz', compresslevel=3) as archive:
            for root, name, member in selected:
                archive_file(archive, root, name, member)
    objects = dict(line.split(': ', 1) for line in git(sources.repo, 'count-objects', '-v').decode().splitlines()
                   if ': ' in line)
    check_free(stage, (int(objects['size']) + int(objects['size-pack'])) * 1024)
    with file_at(stage, 'repository.bundle', write=True) as stream:
        git(sources.repo, 'bundle', 'create', '-', '--all', 'HEAD', output=stream)
    if head != git(sources.repo, 'rev-parse', '--verify', 'HEAD').decode().strip() or status != git(
        sources.repo, 'status', '--porcelain=v1', '-z', '--untracked-files=normal',
    ):
        raise BackupError('Repository changed while creating the backup')
    return {'head': head, 'dirty': bool(status), 'worktree_status_sha256': hashlib.sha256(status).hexdigest()}


def payload(kind: str) -> set[str]:
    return {'database.sqlite3', 'metadata.json'} | ({'project.tar.gz', 'repository.bundle'} if kind != 'daily' else set())


def checksum(parent: int, name: str) -> str:
    with file_at(parent, name) as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def verify_backup(parent: int, name: str, kind: str, *, deep: bool = False,
                  expected_manifest: str | None = None) -> dict:
    expected = payload(kind)
    with private_directory(parent, name) as descriptor:
        if set(os.listdir(descriptor)) != expected | {'SHA256SUMS'}:
            raise BackupError('Backup payload is incomplete or unexpected')
        with file_at(descriptor, 'SHA256SUMS') as file:
            contents = file.read(2049)
        if expected_manifest is not None and hashlib.sha256(contents).hexdigest() != expected_manifest:
            raise BackupError('Protected backup manifest hash mismatch')
        manifest = contents.decode('ascii')
        if manifest != ''.join(f'{checksum(descriptor, item)}  {item}\n' for item in sorted(expected)):
            raise BackupError('Backup checksum verification failed')
        with file_at(descriptor, 'metadata.json') as file:
            metadata = json.load(file)
        if metadata['engine'] != ENGINE or metadata['kind'] != kind:
            raise BackupError('Unexpected backup metadata')
        with file_at(descriptor, 'database.sqlite3') as file, closing(sqlite3.connect(':memory:')) as snapshot:
            contents = file.read(SNAPSHOT_LIMIT + 1)
            if len(contents) > SNAPSHOT_LIMIT:
                raise BackupError('Oversized SQLite snapshot')
            snapshot.deserialize(contents)
            snapshot.execute('PRAGMA query_only=ON')
            if database_counts(snapshot) != metadata['database_counts']:
                raise BackupError('SQLite record counts do not match metadata')
        if kind != 'daily' and deep:
            verify_project(descriptor, metadata['repository']['head'])
        return metadata


def verify_project(descriptor: int, head: str) -> None:
    seen = set()
    with file_at(descriptor, 'project.tar.gz') as stream, gzip.GzipFile(fileobj=stream) as compressed:
        with tarfile.open(fileobj=compressed, mode='r|') as archive:
            for member in archive:
                path_parts(member.name)
                if not member.isfile() or member.name in seen:
                    raise BackupError('Unsafe or duplicate member in project archive')
                seen.add(member.name)
        while compressed.read(1024 * 1024):
            pass
    if not {'touchscreen-dist/index.html', 'system-config/etc/fstab'}.issubset(seen):
        raise BackupError('Incomplete project archive')
    with file_at(descriptor, 'repository.bundle') as file, tempfile.TemporaryDirectory() as scratch:
        workspace = Path(scratch)
        git(workspace, 'init', '--bare', '--quiet')
        bundle = f'/proc/self/fd/{file.fileno()}'
        git(workspace, 'bundle', 'verify', bundle, pass_fds=(file.fileno(),))
        heads = git(workspace, 'bundle', 'list-heads', bundle, 'HEAD', pass_fds=(file.fileno(),))
        if heads.decode().strip() != f'{head} HEAD':
            raise BackupError('Bundle HEAD does not match project metadata')
        git(workspace, 'bundle', 'unbundle', bundle, pass_fds=(file.fileno(),))
        git(workspace, 'fsck', '--full', '--strict', head)


def remove_flat(parent: int, name: str, allowed: set[str]) -> None:
    with private_directory(parent, name) as descriptor:
        files = set(os.listdir(descriptor))
        if not files <= allowed:
            raise BackupError('Refusing to remove unexpected backup contents')
        for filename in files:
            with file_at(descriptor, filename):
                pass
        for filename in files:
            os.unlink(filename, dir_fd=descriptor)
    os.rmdir(name, dir_fd=parent)


def unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise RegistryError('Duplicate protected registry fields')
    return result


def read_registry(parent: int, name: str = REGISTRY) -> dict[str, ProtectedCheckpoint]:
    try:
        with file_at(parent, name) as stream:
            raw = stream.read(REGISTRY_LIMIT + 1)
        if len(raw) > REGISTRY_LIMIT:
            raise RegistryError('Protected registry exceeds size limit')
        record = json.loads(raw, object_pairs_hook=unique_fields)
        if (not isinstance(record, dict) or set(record) != {'schema_version', 'checkpoints'}
                or type(record['schema_version']) is not int or record['schema_version'] != 1
                or not isinstance(record['checkpoints'], list) or not record['checkpoints']):
            raise RegistryError('Invalid protected registry schema')
        entries = {}
        for value in record['checkpoints']:
            if (not isinstance(value, dict) or set(value) != {'backup_id', 'category', 'manifest_sha256', 'reason'}
                    or not all(isinstance(field, str) for field in value.values())):
                raise RegistryError('Invalid protected checkpoint fields')
            checkpoint = ProtectedCheckpoint(**value)
            backup_name = NAME.fullmatch(checkpoint.backup_id)
            if (not backup_name or checkpoint.category not in KEEP_DAYS or checkpoint.category != backup_name[1]
                    or not re.fullmatch(r'[0-9a-f]{64}', checkpoint.manifest_sha256)
                    or not checkpoint.reason.strip() or len(checkpoint.reason) > 240
                    or not checkpoint.reason.isprintable() or checkpoint.backup_id in entries):
                raise RegistryError('Invalid or duplicate protected checkpoint')
            entries[checkpoint.backup_id] = checkpoint
        return entries
    except (OSError, ValueError, RecursionError) as error:
        raise RegistryError('Protected registry missing, unreadable or invalid') from error
    except BackupError as error:
        if isinstance(error, RegistryError):
            raise
        raise RegistryError('Protected registry file is unsafe') from error


def verify_checkpoints(root: int, entries: dict[str, ProtectedCheckpoint]) -> None:
    for checkpoint in entries.values():
        name = checkpoint.backup_id
        try:
            with private_directory(root, KINDS[checkpoint.category]) as category, private_directory(
                category, ENGINE,
            ) as parent:
                metadata = verify_backup(parent, name, checkpoint.category, expected_manifest=checkpoint.manifest_sha256)
                if metadata['name'] != name:
                    raise BackupError('Protected metadata does not match the backup ID')
        except (BackupError, OSError, KeyError, TypeError, ValueError, sqlite3.Error) as error:
            raise RegistryError(f'Protected checkpoint failed verification: {name}') from error


def update_registry(root: int, source: Path) -> int:
    with directory(source.parent) as parent:
        incoming = read_registry(parent, source.name)
    with private_directory(root, 'system-config') as config, backup_lock(config):
        entries = read_registry(config) if REGISTRY in os.listdir(config) else {}
        for name, checkpoint in incoming.items():
            if name in entries and entries[name] != checkpoint:
                raise RegistryError('An existing protection record cannot be changed')
            entries[name] = checkpoint
        verify_checkpoints(root, entries)
        import_data = {'schema_version': 1, 'checkpoints': [vars(entries[name]) for name in sorted(entries)]}
        contents = (json.dumps(import_data, sort_keys=True, indent=2) + '\n').encode()
        if len(contents) > REGISTRY_LIMIT:
            raise RegistryError('Combined protected registry exceeds size limit')
        staged = f'.registry-stage-{uuid4().hex}'
        created = False
        try:
            with file_at(config, staged, write=True) as stream:
                created = True
                stream.write(contents)
            os.replace(staged, REGISTRY, src_dir_fd=config, dst_dir_fd=config)
            created = False
            os.fsync(config)
        finally:
            if created:
                os.unlink(staged, dir_fd=config)
        return len(entries)


def retention(root: int, config: int, parent: int, kind: str, current: str, now: datetime, *, delete: bool) -> list[str]:
    if kind not in KEEP_DAYS:
        return []
    current_metadata = verify_backup(parent, current, kind)
    if current_metadata['name'] != current:
        raise BackupError('Current backup name does not match its metadata')
    protected = read_registry(config)
    verify_checkpoints(root, protected)
    previous = []
    for name in os.listdir(parent):
        match = NAME.fullmatch(name)
        if name == current or not match or match[1] != kind:
            continue
        try:
            date = datetime.strptime(match[2], '%Y%m%dT%H%M%SZ').replace(tzinfo=UTC)
            metadata = verify_backup(parent, name, kind)
            if metadata['name'] == name and metadata['created'] == date.isoformat():
                previous.append((date, name))
        except (BackupError, OSError, ValueError, KeyError, sqlite3.Error, tarfile.TarError):
            print(f'Retention preserved unverifiable backup: {name}', file=sys.stderr)
    cutoff = now - timedelta(days=KEEP_DAYS[kind])
    expired = [name for date, name in sorted(previous, reverse=True)[1:] if date < cutoff and name not in protected]
    if delete:
        for name in expired:
            remove_flat(parent, name, payload(kind) | {'SHA256SUMS'})
        os.fsync(parent)
    return expired


def create_backup(root: int, kind: str, sources: Sources, now: datetime, retention_mode: str) -> str:
    now = now.astimezone(UTC).replace(microsecond=0)
    token = uuid4().hex
    stage_name = f'.stage-{token}'
    name = f'{kind}-{now:%Y%m%dT%H%M%SZ}-{token}'
    with private_directory(root, 'system-config') as locks, backup_lock(locks), private_directory(
        root, KINDS[kind],
    ) as category, private_directory(
        category, ENGINE, create=True,
    ) as parent:
        check_free(parent, SNAPSHOT_LIMIT)
        leftover = sum(bool(STAGE.fullmatch(item)) for item in os.listdir(parent))
        if leftover:
            print(f'Preserved {leftover} interrupted staging directories for owner review', file=sys.stderr)
        os.mkdir(stage_name, 0o700, dir_fd=parent)
        published = False
        try:
            with private_directory(parent, stage_name) as stage:
                metadata = {'engine': ENGINE, 'name': name, 'kind': kind, 'created': now.isoformat(),
                            'database_counts': sqlite_snapshot(sources.database, stage)}
                if kind != 'daily':
                    metadata['repository'] = project_backup(sources, stage)
                with file_at(stage, 'metadata.json', write=True) as stream:
                    stream.write((json.dumps(metadata, sort_keys=True, indent=2) + '\n').encode())
                manifest = ''.join(f'{checksum(stage, item)}  {item}\n' for item in sorted(payload(kind)))
                with file_at(stage, 'SHA256SUMS', write=True) as stream:
                    stream.write(manifest.encode('ascii'))
                os.fsync(stage)
            verify_backup(parent, stage_name, kind, deep=True)
            if name in os.listdir(parent):
                raise BackupError('Backup destination already exists')
            os.rename(stage_name, name, src_dir_fd=parent, dst_dir_fd=parent)
            published = True
            os.fsync(parent)
            try:
                verify_backup(parent, name, kind)
                os.fsync(category)
            except BaseException:
                os.rename(name, stage_name, src_dir_fd=parent, dst_dir_fd=parent)
                os.fsync(parent)
                raise
            if retention_mode != 'off':
                try:
                    candidates = retention(root, locks, parent, kind, name, now, delete=retention_mode == 'apply')
                except RegistryError as error:
                    if retention_mode == 'apply':
                        raise
                    print(f'Retention dry-run blocked: {error}', file=sys.stderr)
                    candidates = []
                print(f'Retention {retention_mode}: {json.dumps(candidates)}')
        except BaseException:
            if not published:
                remove_flat(parent, stage_name, payload(kind) | {'SHA256SUMS'})
                os.fsync(parent)
            raise
    return f'{KINDS[kind]}/{ENGINE}/{name}'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=(*KINDS, 'protect'))
    parser.add_argument('--retention', choices=('off', 'dry-run', 'apply'), default='dry-run')
    parser.add_argument('--registry-file', type=Path, help='Private versioned JSON to merge with the protect command')
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error('Run the backup as the unprivileged backup owner')
    if args.kind == 'protect':
        if args.registry_file is None or not args.registry_file.is_absolute() or args.retention != 'dry-run':
            parser.error('protect requires an absolute --registry-file and does not apply retention')
    elif args.registry_file is not None:
        parser.error('--registry-file is only valid with protect')
    signal.signal(signal.SIGTERM, interrupted)
    try:
        with directory(MOUNT) as root:
            check_mount(root, MOUNT, UUID, DEVICE)
            if args.kind == 'protect':
                count = update_registry(root, args.registry_file)
                print(f'Protected backup registry verified and published: {count} checkpoint(s)')
                return 0
            path = create_backup(root, args.kind, Sources(REPO, REPO / 'data/smart_wash_pro.db'),
                                 datetime.now(UTC), args.retention)
        print(f'Published and verified: {path}')
    except (BackupError, OSError, ValueError, KeyError, sqlite3.Error, tarfile.TarError,
            subprocess.SubprocessError, KeyboardInterrupt) as error:
        print(f'Backup failed ({type(error).__name__}): {error.strerror if isinstance(error, OSError) else error}',
              file=sys.stderr)
        return 1
    return 0


def interrupted(_signal: int, _frame: object) -> None:
    raise KeyboardInterrupt('Interrupted')


if __name__ == '__main__':
    raise SystemExit(main())
