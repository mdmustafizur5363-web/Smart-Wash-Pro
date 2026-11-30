"""Exercise the root-side protocol with real sockets and mocked system poweroff."""

from array import array
import fcntl
from importlib.util import module_from_spec, spec_from_file_location
import multiprocessing
import os
from pathlib import Path
import socket
import subprocess

import pytest


def load_helper():
    source = Path(__file__).resolve().parents[1] / 'deployment/systemd/bravion-poweroff-handoff.py'
    spec = spec_from_file_location('bravion_poweroff_handoff', source)
    helper = module_from_spec(spec)
    spec.loader.exec_module(helper)
    return helper


def backend_fixture(address, lock_path, ready, send_safe):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        listener.bind(str(address))
        listener.listen(1)
        ready.set()
        peer, _ = listener.accept()
        with peer, lock_path.open('rb+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            assert peer.recv(32) == b'prepare'
            peer.sendmsg([b'lock'], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array('i', [lock.fileno()]))])
            assert peer.recv(32) == b'held'
            assert peer.recv(32) == b'verify'
            peer.sendall(b'safe' if send_safe else b'unsafe')
            peer.recv(32)


@pytest.fixture
def handoff(tmp_path, monkeypatch):
    helper = load_helper()
    marker = tmp_path / 'inhibit'
    address = tmp_path / 'control.sock'
    lock_path = tmp_path / 'backup.lock'
    lock_path.touch(mode=0o600)
    calls = []
    monkeypatch.setattr(helper, 'INHIBIT', marker)
    monkeypatch.setattr(helper, 'SOCKET', address)
    monkeypatch.setattr(helper.time, 'sleep', lambda _: None)
    monkeypatch.setattr(helper, 'synchronize', lambda: calls.append('sync'))
    monkeypatch.setattr(helper, 'queue_system_poweroff', lambda: calls.append('poweroff mocked'))

    def check_fixture_lock(fd, _uid):
        assert os.fstat(fd).st_ino == lock_path.stat().st_ino
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def check_transferred_lock():
        assert marker.exists()
        with lock_path.open('rb+') as new_lock:
            with pytest.raises(BlockingIOError):
                fcntl.flock(new_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    monkeypatch.setattr(helper, 'validate_backup_lock', check_fixture_lock)
    monkeypatch.setattr(helper, 'hold_until_shutdown', check_transferred_lock)
    return helper, marker, address, lock_path, calls


@pytest.mark.skipif(os.geteuid() == 0, reason='Need an unprivileged mock backend peer')
@pytest.mark.parametrize('case', ['ok', 'dies_during_sync', 'replaced_before_commit', 'unsafe',
                                  'exec_failed', 'systemd_result_uncertain'])
def test_live_handoff_and_recovery(handoff, monkeypatch, case):
    helper, marker, address, lock_path, calls = handoff
    context = multiprocessing.get_context('fork')
    ready = context.Event()
    backend = context.Process(target=backend_fixture, args=(address, lock_path, ready, case != 'unsafe'))
    backend.start()
    try:
        assert ready.wait(4)
        monkeypatch.setattr(helper, 'backend_pid', lambda: backend.pid)
        if case == 'dies_during_sync':
            def crash():
                backend.kill()
                backend.join(4)
                assert backend.exitcode == -9

            monkeypatch.setattr(helper, 'synchronize', crash)
        if case == 'replaced_before_commit':
            pids = iter([backend.pid, backend.pid + 1])
            monkeypatch.setattr(helper, 'backend_pid', lambda: next(pids))
        if case in ('exec_failed', 'systemd_result_uncertain'):
            def fail_poweroff():
                calls.append('queue attempted')
                if case == 'exec_failed':
                    raise FileNotFoundError()
                raise subprocess.TimeoutExpired('mock systemctl', 5)

            monkeypatch.setattr(helper, 'queue_system_poweroff', fail_poweroff)

        if case == 'ok':
            helper.coordinate()
        else:
            with pytest.raises((OSError, subprocess.TimeoutExpired)):
                helper.coordinate()
        assert ('poweroff mocked' in calls) is (case == 'ok')
        assert marker.exists() is (case in ('ok', 'systemd_result_uncertain'))
        backend.join(4)
        assert backend.exitcode == (-9 if case == 'dies_during_sync' else 0)
    finally:
        if backend.is_alive():
            backend.kill()
            backend.join(4)


def test_stale_start_without_live_socket_aborts(handoff, monkeypatch):
    helper, marker, _, _, calls = handoff
    monkeypatch.setattr(helper, 'backend_pid', os.getpid)
    with pytest.raises(FileNotFoundError):
        helper.coordinate()
    assert not calls and not marker.exists()


def test_duplicate_or_orphan_marker_never_requeues(handoff):
    helper, marker, _, _, calls = handoff
    marker.touch()
    with pytest.raises(FileExistsError):
        helper.coordinate()
    assert not calls and marker.exists()


def test_fixed_poweroff_no_shell(handoff, monkeypatch):
    helper, _, _, _, _ = handoff
    calls = []
    monkeypatch.setattr(helper.subprocess, 'run', lambda argv, **_: calls.append(argv))
    # Reload to exercise the real function without the fixture's mock.
    load_helper().queue_system_poweroff()
    assert calls == [['/usr/bin/systemctl', '--no-ask-password', '--no-block', 'poweroff']]
