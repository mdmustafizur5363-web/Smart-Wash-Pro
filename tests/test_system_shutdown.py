import asyncio
from contextlib import nullcontext
from dataclasses import replace
import os
import socket
import subprocess
import threading
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from backend.app.api.shutdown import KIOSK_ORIGIN, router
from backend.app.core.exceptions import AppError, register_exception_handlers
from backend.app.services.simulation import ControlCommand, SelectProgram, SetLoad
from backend.app.services.simulation_lifecycle import launch_simulation
from backend.app.services import shutdown
from scripts import bravion_backup
from scripts.shutdown_credential import HEADER, KioskCredential, LIFETIME, consume_proof


CREDENTIAL = KioskCredential(b'\xaa' * 32, 'boot-fixture')
PATH = '/api/v1/system/shutdown'
AUTH = {'origin': KIOSK_ORIGIN, 'sec-fetch-site': 'same-origin', 'x-bravion-shutdown-intent': 'kiosk'}


def authorized():
    return AUTH | {HEADER: CREDENTIAL.issue(KIOSK_ORIGIN + PATH)}


@pytest.fixture
def endpoint(tmp_path):
    app = FastAPI()
    app.include_router(router)
    register_exception_handlers(app)
    app.state.kiosk_shutdown_credential = CREDENTIAL
    tmp_path.chmod(0o700)
    app.state.kiosk_replay_directory = tmp_path
    calls = []

    class Coordinator:
        async def request(self):
            calls.append('queued mock')

    app.state.system_shutdown = Coordinator()
    return app, calls


@pytest.mark.parametrize(('client', 'changes'), [
    ('192.168.1.4', {}), ('127.0.0.1', {'origin': None}), ('127.0.0.1', {'origin': 'http://example.invalid'}),
    ('127.0.0.1', {'sec-fetch-site': 'cross-site'}), ('127.0.0.1', {HEADER: None}),
    ('127.0.0.1', {HEADER: '0' * 64}), ('127.0.0.1', {'host': 'example.invalid'}),
    ('127.0.0.1', {'x-bravion-shutdown-intent': None}),
])
def test_denies_untrusted_shutdown(endpoint, client, changes):
    app, calls = endpoint
    headers = {name: value for name, value in (authorized() | changes).items() if value is not None}
    with TestClient(app, client=(client, 50000), base_url=KIOSK_ORIGIN) as web:
        response = web.post(PATH, headers=headers)
    assert response.status_code == 403 and not calls


def test_requires_post_and_single_credential(endpoint):
    app, calls = endpoint
    with TestClient(app, client=('127.0.0.1', 50000), base_url=KIOSK_ORIGIN) as web:
        assert web.get(PATH, headers=AUTH).status_code == 405
        assert web.options(PATH, headers=AUTH).status_code == 405
        headers = authorized()
        assert web.post(PATH, headers=list(headers.items()) + [(HEADER, headers[HEADER])]).status_code == 403
        result = web.post(PATH, headers=headers)
    assert result.status_code == 202 and result.json()['message'] == 'Shutting down safely...'
    assert calls == ['queued mock']


def test_shutdown_disabled_without_loaded_credential(endpoint):
    app, calls = endpoint
    app.state.kiosk_shutdown_credential = None
    with TestClient(app, client=('127.0.0.1', 50000), base_url=KIOSK_ORIGIN) as web:
        assert web.post(PATH, headers=authorized()).status_code == 403
    assert not calls


def test_same_proof_cannot_authorize_again_after_completion_or_backend_replacement(endpoint):
    app, calls = endpoint
    headers = authorized()
    with TestClient(app, client=('127.0.0.1', 50000), base_url=KIOSK_ORIGIN) as web:
        assert web.post(PATH, headers=headers).status_code == 202
        assert web.post(PATH, headers=headers).json()['error']['code'] == 'SHUTDOWN_REPLAYED'

    replacement = FastAPI()
    replacement.include_router(router)
    register_exception_handlers(replacement)
    replacement.state.kiosk_shutdown_credential = KioskCredential(CREDENTIAL.key, CREDENTIAL.boot_id)
    replacement.state.kiosk_replay_directory = app.state.kiosk_replay_directory
    replacement.state.system_shutdown = app.state.system_shutdown
    with TestClient(replacement, client=('127.0.0.1', 50000), base_url=KIOSK_ORIGIN) as web:
        response = web.post(PATH, headers=headers)
        assert response.status_code == 409 and response.json()['error']['code'] == 'SHUTDOWN_REPLAYED'
        assert web.post(PATH, headers=authorized()).status_code == 202
    assert calls == ['queued mock', 'queued mock']


@pytest.mark.asyncio
async def test_action_proof_is_atomic_and_claims_expire(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    tmp_path.chmod(0o700)
    expired = tmp_path / ('proof-1-' + '0' * 32)
    expired.touch()
    proof = authorized()[HEADER]
    loop = asyncio.get_running_loop()
    with ThreadPoolExecutor(max_workers=8) as executor:
        claimed = await asyncio.gather(*(loop.run_in_executor(executor, consume_proof, proof, tmp_path)
                                        for _ in range(8)))
    assert sum(claimed) == 1 and not expired.exists()
    stored, = tmp_path.iterdir()
    assert stored.stat().st_size == 0 and stored.stat().st_mode & 0o777 == 0o600


def test_replay_storage_must_be_private(endpoint):
    app, calls = endpoint
    app.state.kiosk_replay_directory.chmod(0o755)
    with TestClient(app, client=('127.0.0.1', 50000), base_url=KIOSK_ORIGIN) as web:
        assert web.post(PATH, headers=authorized()).status_code == 503
    assert not calls


def test_removes_only_an_inactive_owned_handoff_socket(tmp_path):
    path = tmp_path / 'handoff.sock'
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        listener.bind(str(path))
        listener.listen()
        with pytest.raises(OSError, match='already active'):
            shutdown.clear_stale_socket(path)
    shutdown.clear_stale_socket(path)
    assert not path.exists()
    path.symlink_to(tmp_path / 'unrelated')
    with pytest.raises(OSError, match='Unsafe'):
        shutdown.clear_stale_socket(path)
    assert path.is_symlink()


@pytest_asyncio.fixture
async def running(tmp_path):
    database = create_async_engine(f'sqlite+aiosqlite:///{tmp_path / "test.db"}')
    async with launch_simulation(database, auto_tick=False) as lifecycle:
        yield lifecycle


async def database_ok():
    return {'status': 'connected', 'foreign_keys_enabled': True}


def mock_handoff(calls):
    async def handoff(_verify, _fd, accepted):
        calls.append('mock')
        accepted.set_result(None)
    return handoff


async def issue(runtime, model, action, **fields):
    snapshot = runtime.snapshot
    return await runtime.execute(model(action=action, generation=snapshot.generation, revision=snapshot.revision,
                                       command_id=uuid4(), **fields))


@pytest.mark.asyncio
@pytest.mark.parametrize(('active', 'error'), [(True, 'WASH_ACTIVE'), (False, 'UNSAFE_OUTPUTS')])
async def test_rejects_washing_or_locked_virtual_door(running, active, error):
    runtime = running.runtime
    await issue(runtime, SelectProgram, 'select_program', program_id='quick-cold')
    await issue(runtime, SetLoad, 'set_load', weight_kg=3.0)
    if active:
        await issue(runtime, ControlCommand, 'start')
    calls = []
    controller = shutdown.ShutdownCoordinator(running, database_ok, nullcontext, mock_handoff(calls))
    with pytest.raises(AppError, match='Standby|stopped') as incident:
        await controller.request()
    assert incident.value.code == error and not calls and runtime.snapshot.accepting_commands


@pytest.mark.asyncio
@pytest.mark.parametrize('field', ['pending_events', 'pending_terminal_outcomes', 'failed_writes',
                                  'failed_events', 'capture_failures', 'dropped_events', 'unconfirmed_terminal_outcomes'])
async def test_rejects_pending_or_failed_persistence(running, monkeypatch, field):
    health = replace(running.worker.health, **{field: 1})
    monkeypatch.setattr(type(running.worker), 'health', property(lambda _worker: health))
    poweroffs = []
    controller = shutdown.ShutdownCoordinator(running, database_ok, nullcontext, mock_handoff(poweroffs))
    with pytest.raises(AppError) as incident:
        await controller.request()
    assert incident.value.code == 'PERSISTENCE_UNSAFE' and not poweroffs
    assert running.runtime.snapshot.accepting_commands


@pytest.mark.asyncio
async def test_live_database_health_required_even_before_first_write(running):
    async def unavailable():
        return {'status': 'unavailable'}

    poweroffs = []
    controller = shutdown.ShutdownCoordinator(running, unavailable, nullcontext, mock_handoff(poweroffs))
    with pytest.raises(AppError) as incident:
        await controller.request()
    assert incident.value.code == 'DATABASE_UNAVAILABLE' and not poweroffs
    assert running.runtime.snapshot.accepting_commands


@pytest.fixture
def fake_card(tmp_path, monkeypatch):
    card = tmp_path / 'backup'
    config = card / 'system-config'
    config.mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(bravion_backup, 'MOUNT', card)
    monkeypatch.setattr(bravion_backup, 'check_mount', lambda *_: None)
    monkeypatch.setattr(shutdown, 'systemctl', lambda *_: subprocess.CompletedProcess([], 0, '', ''))
    monkeypatch.setattr(shutdown, 'unit_properties', lambda *_: {'LoadState': 'loaded', 'ActiveState': 'inactive'})
    return config


@pytest.mark.asyncio
@pytest.mark.parametrize('state', ['lock-held', 'job-queued', 'unit-running', 'wrong-mount'])
async def test_rejects_active_backup_and_unsafe_storage(running, fake_card, monkeypatch, state):
    if state == 'job-queued':
        monkeypatch.setattr(shutdown, 'systemctl', lambda *_: subprocess.CompletedProcess(
            [], 0, '39 bravion-backup@daily.service start waiting\n', '',
        ))
    elif state == 'unit-running':
        monkeypatch.setattr(shutdown, 'unit_properties', lambda *_: {'LoadState': 'loaded', 'ActiveState': 'activating'})
    elif state == 'wrong-mount':
        def wrong(*_):
            raise bravion_backup.BackupError('Wrong UUID')
        monkeypatch.setattr(bravion_backup, 'check_mount', wrong)
    calls = []
    async def check_jobs(verify, fd, accepted):
        shutdown.check_backup_jobs()
        await mock_handoff(calls)(verify, fd, accepted)

    controller = shutdown.ShutdownCoordinator(running, database_ok, shutdown.acquire_backup_guard, check_jobs)
    with bravion_backup.directory(fake_card) as config:
        with (bravion_backup.backup_lock(config) if state == 'lock-held' else nullcontext()):
            with pytest.raises(AppError) as incident:
                await controller.request()
    assert incident.value.code == ('BACKUP_UNAVAILABLE' if state == 'wrong-mount' else 'BACKUP_ACTIVE')
    assert not calls and running.runtime.snapshot.accepting_commands
    assert not (fake_card / bravion_backup.REGISTRY).exists()


@pytest.mark.asyncio
async def test_waiting_and_accepted_shutdown_block_duplicate_commands_and_backup(running, fake_card):
    entered, release = threading.Event(), threading.Event()

    async def mock_poweroff(_verify, _fd, accepted):
        entered.set()
        accepted.set_result(None)
        assert await asyncio.to_thread(release.wait, 5)

    controller = shutdown.ShutdownCoordinator(running, database_ok, shutdown.acquire_backup_guard, mock_poweroff)
    first = asyncio.create_task(controller.request())
    try:
        await first
        assert entered.is_set()
        with pytest.raises(AppError) as duplicate:
            await controller.request()
        assert duplicate.value.code == 'SHUTDOWN_IN_PROGRESS'
        with pytest.raises(AppError) as blocked:
            await issue(running.runtime, SelectProgram, 'select_program', program_id='quick-cold')
        assert blocked.value.code == 'SIMULATION_STOPPED'
        with bravion_backup.directory(fake_card) as config:
            with pytest.raises(bravion_backup.BackupError, match='Another backup'):
                with bravion_backup.backup_lock(config):
                    pytest.fail('Backup acquired the shutdown lock')
    finally:
        release.set()
        await first
    try:
        while controller.in_progress:
            await asyncio.sleep(0)
        assert running.runtime.snapshot.accepting_commands
    finally:
        await controller.close()
    with bravion_backup.directory(fake_card) as config, bravion_backup.backup_lock(config):
        pass


@pytest.mark.asyncio
async def test_restores_guards_after_confirmed_rejection(running, fake_card):
    async def mock_poweroff(_verify, _fd, _accepted):
        raise AppError('SHUTDOWN_UNAVAILABLE', 'Rejected by test', 503)

    controller = shutdown.ShutdownCoordinator(running, database_ok, shutdown.acquire_backup_guard, mock_poweroff)
    try:
        with pytest.raises(AppError):
            await controller.request()
        assert running.runtime.snapshot.accepting_commands
    finally:
        await controller.close()


def test_only_fixed_poweroff_unit_is_queued(monkeypatch):
    calls = []
    monkeypatch.setattr(shutdown, 'systemctl', lambda *args: calls.append(args) or subprocess.CompletedProcess([], 0, '', ''))
    shutdown.queue_poweroff()
    assert calls == [('--no-block', 'start', 'smart-wash-pro-poweroff.service')]


def test_proof_expiry_endpoint_boot_and_key_rotation():
    target = KIOSK_ORIGIN + PATH
    old = CREDENTIAL.issue(target, now=100)
    assert old != CREDENTIAL.issue(target, now=100)
    assert CREDENTIAL.accepts(old, target, now=101)
    assert not CREDENTIAL.accepts(old, target + '/access', now=101)
    assert not CREDENTIAL.accepts(old, target, now=100 - 1)
    assert not CREDENTIAL.accepts(old, target, now=100 + LIFETIME)
    assert not KioskCredential(CREDENTIAL.key, 'other-boot').accepts(old, target, now=101)
    assert not KioskCredential(b'\xbb' * 32, 'boot-fixture').accepts(old, target, now=101)


@pytest.mark.asyncio
async def test_backend_replacement_and_backup_still_blocked_by_root_marker(running, fake_card, tmp_path, monkeypatch):
    marker = tmp_path / 'inhibit'
    monkeypatch.setattr(bravion_backup, 'POWEROFF_INHIBIT', marker)
    old = running

    async def mock_poweroff(_verify, _fd, accepted):
        marker.touch()
        accepted.set_result(None)

    coordinator = shutdown.ShutdownCoordinator(old, database_ok, shutdown.acquire_backup_guard, mock_poweroff)
    await coordinator.request()
    await coordinator.close()
    db = create_async_engine(f'sqlite+aiosqlite:///{tmp_path / "replacement.db"}')
    async with launch_simulation(db, auto_tick=False) as replacement:
        runtime = replacement.runtime
        with pytest.raises(AppError, match='shutting down'):
            await issue(runtime, ControlCommand, 'start')
        with pytest.raises(AppError, match='already in progress'):
            await shutdown.ShutdownCoordinator(replacement, database_ok).request()
        with bravion_backup.directory(fake_card) as config:
            with pytest.raises(bravion_backup.BackupError, match='poweroff is in progress'):
                with bravion_backup.backup_lock(config):
                    pytest.fail('Backup started under the durable inhibit')
        marker.unlink()
        await issue(runtime, SelectProgram, 'select_program', program_id='quick-cold')


@pytest.mark.skipif(os.geteuid() == 0, reason='Need an unprivileged mock backend peer')
@pytest.mark.asyncio
@pytest.mark.parametrize('late', ['healthy', 'pending', 'failed', 'database', 'backup', 'untrusted-peer'])
async def test_final_handoff_rechecks_after_acceptance(running, fake_card, tmp_path, monkeypatch, late):
    from test_shutdown_handoff import load_helper

    helper = load_helper()
    marker = tmp_path / 'inhibit'
    control = tmp_path / 'handoff.sock'
    calls = []
    helper_task = None
    syncing, continue_after_sync = threading.Event(), threading.Event()
    monkeypatch.setattr(bravion_backup, 'POWEROFF_INHIBIT', marker)
    monkeypatch.setattr(shutdown, 'HANDOFF_SOCKET', control)
    if late != 'untrusted-peer':
        # Both processes in this acceptance fixture are intentionally unprivileged.
        monkeypatch.setattr(shutdown, 'peer_uid', lambda _: 0)
    monkeypatch.setattr(helper, 'INHIBIT', marker)
    monkeypatch.setattr(helper, 'SOCKET', control)
    monkeypatch.setattr(helper, 'backend_pid', os.getpid)
    monkeypatch.setattr(helper, 'validate_backup_lock', lambda *_: None)
    monkeypatch.setattr(helper, 'queue_system_poweroff', lambda: calls.append('mock poweroff'))
    monkeypatch.setattr(helper, 'hold_until_shutdown', lambda: None)

    def sync_fixture():
        syncing.set()
        assert continue_after_sync.wait(5)

    monkeypatch.setattr(helper, 'synchronize', sync_fixture)
    loop = asyncio.get_running_loop()

    def begin_helper():
        nonlocal helper_task
        helper_task = loop.run_in_executor(None, helper.coordinate)

    monkeypatch.setattr(shutdown, 'queue_poweroff', lambda: loop.call_soon_threadsafe(begin_helper))
    database_connected = True

    async def check_database():
        return await database_ok() if database_connected else {'status': 'unavailable'}

    coordinator = shutdown.ShutdownCoordinator(running, check_database)
    try:
        if late == 'untrusted-peer':
            with pytest.raises(AppError, match='Could not verify'):
                await coordinator.request()
        else:
            await coordinator.request()
            assert await asyncio.to_thread(syncing.wait, 4)
            if late in ('pending', 'failed'):
                counters = {'pending_events': 1} if late == 'pending' else {'failed_writes': 1}
                health = replace(running.worker.health, **counters)
                monkeypatch.setattr(type(running.worker), 'health', property(lambda _worker: health))
            if late == 'database':
                database_connected = False
            if late == 'backup':
                monkeypatch.setattr(shutdown, 'unit_properties',
                                    lambda *_: {'LoadState': 'loaded', 'ActiveState': 'activating'})
    finally:
        continue_after_sync.set()
    try:
        if late == 'healthy':
            await asyncio.wait_for(helper_task, 5)
        else:
            with pytest.raises(OSError):
                await asyncio.wait_for(helper_task, 5)
        assert bool(calls) is (late == 'healthy')
        assert marker.exists() is (late == 'healthy')
    finally:
        await coordinator.close()
