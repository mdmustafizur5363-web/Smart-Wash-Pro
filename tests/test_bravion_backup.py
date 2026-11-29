from datetime import UTC, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tarfile

import pytest

from scripts import bravion_backup as backup


NOW = datetime(2026, 11, 29, 21, tzinfo=UTC)


@pytest.fixture
def workspace(tmp_path):
    destination = tmp_path / 'card'
    destination.mkdir()
    for name in (*backup.KINDS.values(), 'system-config'):
        (destination / name).mkdir(mode=0o700)
    repo = tmp_path / 'repository'
    repo.mkdir()
    for name, contents in {
        'README.md': 'Initial notes', '.env.example': 'SAFE=example', 'backend/requirements.txt': '',
        'touchscreen/package.json': '{}', 'touchscreen/package-lock.json': '{}', 'docs/tracked.md': 'before',
    }.items():
        write(repo / name, contents)
    backup.git(repo, 'init', '--quiet', '--initial-branch=main')
    backup.git(repo, 'add', '.')
    backup.git(repo, '-c', 'user.name=Backup Test', '-c', 'user.email=test@example.invalid',
               'commit', '--quiet', '-m', 'fixture')
    write(repo / 'docs/tracked.md', 'uncommitted changes')
    write(repo / 'docs/untracked.md', 'new notes')
    write(repo / '.env', 'PRIVATE=secret')
    write(repo / 'docs/private.key', 'private')
    write(repo / 'touchscreen/dist/index.html', '<script src="assets/main.js"></script>')
    write(repo / 'touchscreen/dist/assets/main.js', 'console.log("fixture")')
    etc, boot, deployment = (tmp_path / name for name in ('etc', 'boot', 'deployment'))
    write(etc / 'fstab', 'fixture fstab')
    write(boot / 'config.txt', 'fixture boot')
    write(boot / 'cmdline.txt', 'fixture startup')
    release = deployment / '20261129T100000Z-release.example'
    write(release / 'ROLLBACK-COMMIT', 'fixture rollback reference')
    write(release / 'sqlite-final/private.db', 'excluded data')
    database = repo / 'data/smart_wash_pro.db'
    database.parent.mkdir()
    with sqlite3.connect(database) as connection:
        connection.executescript('CREATE TABLE parent(id PRIMARY KEY); INSERT INTO parent VALUES (1);'
                                 'CREATE TABLE child(ref REFERENCES parent(id)); INSERT INTO child VALUES (1);')
    connection.close()
    return destination, backup.Sources(repo, database, etc, boot, deployment)


def write(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)


def run(workspace, kind='daily', now=NOW, retention='off'):
    destination, sources = workspace
    with backup.directory(destination) as root:
        relative = backup.create_backup(root, kind, sources, now, retention)
    return destination / relative


def manifest(path):
    return (path / 'SHA256SUMS').read_text().splitlines()


def protection(path, reason='Engineering checkpoint'):
    return {'backup_id': path.name, 'category': path.name.split('-', 1)[0],
            'manifest_sha256': hashlib.sha256((path / 'SHA256SUMS').read_bytes()).hexdigest(), 'reason': reason}


def registry_import(workspace, entries):
    destination, _ = workspace
    source = destination.parent / 'approved-protection-input.json'
    source.write_text(json.dumps({'schema_version': 1, 'checkpoints': entries}))
    source.chmod(0o600)
    return source


def protect(workspace, *entries):
    source = registry_import(workspace, entries)
    with backup.directory(workspace[0]) as root:
        return backup.update_registry(root, source)


def test_snapshot_success_read_only_wal_and_isolated_restore(workspace, tmp_path):
    _, sources = workspace
    writer = sqlite3.connect(sources.database)
    try:
        writer.execute('PRAGMA journal_mode=wal')
        writer.execute('PRAGMA wal_autocheckpoint=0')
        writer.execute('INSERT INTO parent VALUES (2)')
        writer.commit()
        writer.execute('INSERT INTO parent VALUES (3)')
        source_hash = hashlib.sha256(sources.database.read_bytes()).digest()
        result = run(workspace)
        assert hashlib.sha256(sources.database.read_bytes()).digest() == source_hash
        assert len(manifest(result)) == 2
        assert (result.stat().st_mode & 0o777) == 0o700
        assert all((file.stat().st_mode & 0o777) == 0o600 for file in result.iterdir())
        restored = tmp_path / 'restored.sqlite3'
        restored.write_bytes((result / 'database.sqlite3').read_bytes())
        with sqlite3.connect(restored) as connection:
            assert connection.execute('SELECT id FROM parent').fetchall() == [(1,), (2,)]
            assert connection.execute('PRAGMA integrity_check').fetchone() == ('ok',)
            assert connection.execute('PRAGMA foreign_key_check').fetchall() == []
        connection.close()
        assert json.loads((result / 'metadata.json').read_text())['database_counts'] == {'child': 1, 'parent': 2}
    finally:
        writer.close()


@pytest.mark.parametrize('damage', ['foreign-key', 'invalid-file'])
def test_sqlite_verification_rejects_damage(workspace, damage):
    _, sources = workspace
    if damage == 'foreign-key':
        connection = sqlite3.connect(sources.database)
        connection.execute('INSERT INTO child VALUES (404)')
        connection.commit()
        connection.close()
    else:
        sources.database.write_bytes(b'not sqlite')
    with pytest.raises((backup.BackupError, sqlite3.DatabaseError)):
        run(workspace)


def test_project_artifact_and_git_restore(workspace, tmp_path):
    _, sources = workspace
    result = run(workspace, 'weekly')
    assert len(manifest(result)) == 4
    with tarfile.open(result / 'project.tar.gz') as archive:
        paths = archive.getnames()
        assert 'project/.env' not in paths and 'project/docs/private.key' not in paths
        assert not any('sqlite-final' in path for path in paths)
        assert 'touchscreen-dist/assets/main.js' in paths
        assert 'project/touchscreen/package-lock.json' in paths
        assert 'system-config/etc/fstab' in paths
        assert any(path.endswith('ROLLBACK-COMMIT') for path in paths)
        assert archive.extractfile('project/docs/tracked.md').read() == b'uncommitted changes'
        archive.extractall(tmp_path / 'restored-files', filter='data')
    assert (tmp_path / 'restored-files/project/docs/untracked.md').read_text() == 'new notes'
    clone = tmp_path / 'git-restore'
    backup.git(tmp_path, 'clone', '--quiet', '--branch', 'main', str(result / 'repository.bundle'), str(clone))
    backup.git(clone, 'fsck', '--full', '--strict')
    assert backup.git(clone, 'rev-parse', 'HEAD') == backup.git(sources.repo, 'rev-parse', 'HEAD')


def test_sha256_corruption_rejected(workspace):
    result = run(workspace)
    (result / 'database.sqlite3').write_bytes(b'changed')
    with backup.directory(result.parent) as parent, pytest.raises(backup.BackupError, match='checksum'):
        backup.verify_backup(parent, result.name, 'daily')


@pytest.mark.parametrize('failure', ['missing', 'unmounted', 'wrong-uuid', 'wrong-type', 'wrong-mount-id'])
def test_mount_gate_fails_before_any_writes(tmp_path, monkeypatch, failure):
    target = tmp_path / 'backups'
    if failure == 'missing':
        with pytest.raises(FileNotFoundError), backup.directory(target):
            pass
        return
    target.mkdir()
    with backup.directory(target) as descriptor:
        device = os.fstat(descriptor).st_dev
        entry = {'target': str(target), 'source': backup.DEVICE, 'fstype': 'ext4', 'uuid': backup.UUID,
                 'maj:min': f'{os.major(device)}:{os.minor(device)}', 'id': backup.mount_id(descriptor)}
        if failure == 'unmounted':
            result = subprocess.CompletedProcess([], 1, b'')
        else:
            field, invalid = {'wrong-uuid': ('uuid', 'other'), 'wrong-type': ('fstype', 'tmpfs'),
                              'wrong-mount-id': ('id', -1)}[failure]
            entry[field] = invalid
            result = subprocess.CompletedProcess([], 0, json.dumps({'filesystems': [entry]}).encode())
        monkeypatch.setattr(backup.subprocess, 'run', lambda *args, **kwargs: result)
        with pytest.raises(backup.BackupError):
            backup.check_mount(descriptor, target, backup.UUID, backup.DEVICE)
    assert not tuple(target.iterdir())


def test_insufficient_space(workspace, monkeypatch):
    monkeypatch.setattr(backup, 'STORAGE_RESERVE', 2**62)
    with pytest.raises(backup.BackupError, match='Insufficient free space'):
        run(workspace)


def test_permission_denied(workspace):
    destination, _ = workspace
    if os.geteuid() == 0:
        pytest.skip('Permission test requires an unprivileged test owner')
    (destination / 'system-config').chmod(0o000)
    try:
        with pytest.raises(PermissionError):
            run(workspace)
    finally:
        (destination / 'system-config').chmod(0o700)


def test_concurrent_backup_is_blocked(workspace):
    destination, _ = workspace
    with backup.directory(destination / 'system-config') as descriptor, backup.backup_lock(descriptor):
        with pytest.raises(backup.BackupError, match='Another backup'):
            run(workspace, 'weekly')


def test_interrupted_backup_never_publishes_or_runs_retention(workspace, monkeypatch):
    oldest = run(workspace, now=NOW - timedelta(days=60))
    previous = run(workspace, now=NOW - timedelta(days=50))
    protect(workspace, protection(run(workspace, 'weekly')))

    def interrupt(*_args):
        raise KeyboardInterrupt

    monkeypatch.setattr(backup, 'sqlite_snapshot', interrupt)
    with pytest.raises(KeyboardInterrupt):
        run(workspace, retention='apply')
    assert {oldest, previous} == set(previous.parent.iterdir())


def test_abandoned_staging_is_preserved_and_new_backup_can_run(workspace, capsys):
    older = run(workspace)
    abandoned = older.parent / ('.stage-' + 'a' * 32)
    abandoned.mkdir(mode=0o700)
    (abandoned / 'incomplete').write_text('fixture')
    assert run(workspace).is_dir()
    assert (abandoned / 'incomplete').is_file()
    assert 'interrupted staging' in capsys.readouterr().err


def test_atomic_publication_follows_verification(workspace, monkeypatch):
    original = backup.os.rename
    observed = []

    def publish(source, target, *, src_dir_fd, dst_dir_fd):
        assert src_dir_fd == dst_dir_fd
        assert target not in os.listdir(dst_dir_fd)
        assert backup.verify_backup(src_dir_fd, source, 'daily')['name'] == target
        observed.append(target)
        return original(source, target, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(backup.os, 'rename', publish)
    assert observed == []
    result = run(workspace)
    assert observed == [result.name]


def test_post_publish_verification_failure_is_quarantined_without_retention(workspace, monkeypatch):
    oldest = run(workspace, now=NOW - timedelta(days=60))
    previous = run(workspace, now=NOW - timedelta(days=50))
    protect(workspace, protection(run(workspace, 'weekly')))
    original = backup.verify_backup

    def fail_only_final(parent, name, kind, *, deep=False, expected_manifest=None):
        if name.startswith(f'daily-{NOW:%Y%m%dT%H%M%SZ}-'):
            raise backup.BackupError('Simulated readback failure')
        return original(parent, name, kind, deep=deep, expected_manifest=expected_manifest)

    monkeypatch.setattr(backup, 'verify_backup', fail_only_final)
    with pytest.raises(backup.BackupError, match='readback failure'):
        run(workspace, retention='apply')
    assert {path for path in previous.parent.iterdir() if not path.name.startswith('.')} == {oldest, previous}
    assert len(list(previous.parent.glob('.stage-*'))) == 1


@pytest.mark.parametrize('kind,age', [('daily', 30), ('weekly', 56)])
def test_retention_dry_run_and_delete_only_managed_old_backups(workspace, capsys, kind, age):
    permanent = run(workspace, kind, now=NOW - timedelta(days=age + 20))
    oldest = run(workspace, kind, now=NOW - timedelta(days=age + 12))
    previous = run(workspace, kind, now=NOW - timedelta(days=age + 10))
    protect(workspace, protection(permanent))
    unrelated = oldest.parent.parent / 'previous-verified-backup'
    unrelated.mkdir()
    release = run(workspace, 'release', now=NOW - timedelta(days=365), retention='apply')
    dryrun = run(workspace, kind, retention='dry-run')
    report = capsys.readouterr().out
    assert oldest.name in report and permanent.name not in report
    assert oldest.exists() and previous.exists()
    assert release.exists() and unrelated.exists()
    assert run(workspace, kind, now=NOW + timedelta(seconds=1), retention='apply').exists()
    assert not oldest.exists()
    assert dryrun.exists() and release.exists() and unrelated.exists() and permanent.exists()


def test_retention_keeps_last_known_good_even_if_expired(workspace):
    previous = run(workspace, now=NOW - timedelta(days=90))
    protect(workspace, protection(run(workspace, 'weekly')))
    assert run(workspace, retention='apply').exists()
    assert previous.exists()


@pytest.mark.parametrize('problem', ['missing', 'invalid-json', 'invalid-schema', 'duplicate-field', 'unsafe-id',
                                     'wrong-hash', 'missing-checkpoint', 'permission', 'unreadable', 'symlink', 'owner'])
def test_protected_registry_fail_closed(workspace, tmp_path, monkeypatch, capsys, problem):
    destination, _ = workspace
    oldest = run(workspace, now=NOW-timedelta(days=90))
    run(workspace, now=NOW-timedelta(days=80))
    checkpoint = run(workspace, 'weekly')
    entry = protection(checkpoint)
    path = destination / 'system-config' / backup.REGISTRY
    if problem != 'missing':
        protect(workspace, entry)
    if problem == 'invalid-json':
        path.write_text('{')
    elif problem == 'invalid-schema':
        path.write_text(json.dumps({'schema_version': True, 'checkpoints': [entry]}))
    elif problem == 'duplicate-field':
        path.write_text('{"schema_version": 1, "schema_version": 1, "checkpoints": ' + json.dumps([entry]) + '}')
    elif problem == 'unsafe-id':
        path.write_text(json.dumps({'schema_version': 1, 'checkpoints': [dict(entry, backup_id='../elsewhere')]}))
    elif problem == 'wrong-hash':
        path.write_text(json.dumps({'schema_version': 1, 'checkpoints': [dict(entry, manifest_sha256='0' * 64)]}))
    elif problem == 'missing-checkpoint':
        shutil.rmtree(checkpoint)
    elif problem == 'permission':
        path.chmod(0o640)
    elif problem == 'unreadable':
        path.chmod(0o000)
    elif problem == 'symlink':
        outside = tmp_path / 'outside.json'
        path.rename(outside)
        path.symlink_to(outside)
    elif problem == 'owner':
        info = path.stat()
        original = backup.os.fstat

        def wrong_owner(descriptor):
            result = original(descriptor)
            if (result.st_dev, result.st_ino) == (info.st_dev, info.st_ino):
                fields = list(result)
                fields[4] += 1
                return os.stat_result(fields)
            return result

        monkeypatch.setattr(backup.os, 'fstat', wrong_owner)
    new = run(workspace, retention='dry-run')
    report = capsys.readouterr()
    assert 'Retention dry-run: []' in report.out and 'Retention dry-run blocked:' in report.err
    assert oldest.exists() and new.exists()
    with pytest.raises(backup.RegistryError):
        run(workspace, retention='apply')
    assert oldest.exists()


def test_registry_atomically_adds_protections_and_does_not_replace_existing(workspace, monkeypatch):
    first, second = run(workspace), run(workspace, 'weekly')
    assert protect(workspace, protection(first)) == 1
    destination, _ = workspace
    registry = destination / 'system-config' / backup.REGISTRY
    previous = registry.read_bytes()
    original = backup.os.replace

    def updated(source, target, *, src_dir_fd, dst_dir_fd):
        assert src_dir_fd == dst_dir_fd and target == backup.REGISTRY
        assert registry.read_bytes() == previous
        assert set(backup.read_registry(src_dir_fd, source)) == {first.name, second.name}
        return original(source, target, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(backup.os, 'replace', updated)
    assert protect(workspace, protection(second)) == 2
    assert registry.stat().st_mode & 0o777 == 0o600
    published = registry.read_bytes()
    with pytest.raises(backup.RegistryError, match='cannot be changed'):
        protect(workspace, protection(first, 'Changed reason'))
    assert registry.read_bytes() == published


def test_registry_failed_atomic_update_preserves_old_contents(workspace, monkeypatch):
    first, second = run(workspace), run(workspace, 'weekly')
    protect(workspace, protection(first))
    registry = workspace[0] / 'system-config' / backup.REGISTRY
    previous = registry.read_bytes()

    def deny(*args, **kwargs):
        raise PermissionError('simulated registry publication failure')

    monkeypatch.setattr(backup.os, 'replace', deny)
    with pytest.raises(PermissionError):
        protect(workspace, protection(second))
    assert registry.read_bytes() == previous
    assert not list(registry.parent.glob('.registry-stage-*'))


@pytest.mark.parametrize('name', ['../escape', '/absolute', './dot', 'dir//double', 'line\nbreak'])
def test_unsafe_paths(name):
    with pytest.raises(backup.BackupError):
        backup.path_parts(name)


def test_symlink_backup_paths_never_follow_outside_directory(workspace, tmp_path):
    destination, _ = workspace
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir(mode=0o700)
    (destination / 'database' / backup.ENGINE).symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(OSError):
        run(workspace)
    assert not tuple(elsewhere.iterdir())
