"""Disposable fixture tests for the reviewed deployment helper, without sudo."""

from contextlib import closing
import fcntl
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tarfile

import pytest


ROOT = Path(__file__).resolve().parent
SOURCE = (ROOT / 'deploy-hardened-shutdown.sh').read_text()
if 'BRAVION_TEST_PAYLOAD' not in os.environ:
    # Collected by a plain repository-wide pytest run; these checks need the approved payload archive.
    pytest.skip('Set BRAVION_TEST_PAYLOAD to the approved payload archive', allow_module_level=True)
ARCHIVE = Path(os.environ['BRAVION_TEST_PAYLOAD'])


def section(start, end):
    return SOURCE.split(start, 1)[1].split(end, 1)[0]


VALIDATOR = section('"$root/approved-payload.tar" "$run" <<\'PY\'\n', '\nPY\n')
GUARDIAN = section("code=$(cat <<'PY'\n", '\nPY\n')
TRAPS = section('maintenance_started=0\n', '\nfor directory in /usr/local/libexec')
PROJECT_SWAP = section('\nverify_project() {\n', '\nread_subject() {')
KIOSK_START = section('\nkiosk_running() {\n', '\nwait_kiosk_readiness() {')
RESTORE = section('\nrestore() {\n', '\nvalidate_key() {')
KEY = section('\nvalidate_key() {\n', '\nmaintenance_started=0')
AUTHORIZATION = section('"$1" "$action" "$2" "$3" <<\'PY\'\n', '\nPY\n')


def validate_bundle(source, destination):
    return subprocess.run([sys.executable, '-I', '-S', '-c', VALIDATOR, source, destination],
                          text=True, capture_output=True, timeout=5)


def test_exact_package_inventory_and_checksums(tmp_path):
    result = validate_bundle(ARCHIVE, tmp_path)
    assert result.returncode == 0, result.stderr
    assert '32 regular files' in result.stdout
    assert (tmp_path / 'new/deployment/systemd/bravion-poweroff-handoff.py').is_file()


@pytest.mark.parametrize('kind', ['absolute', 'traversal', 'unexpected', 'duplicate', 'symlink', 'hardlink',
                                 'fifo', 'block', 'char', 'missing', 'bad-hash', 'unsafe-manifest',
                                 'wrong-runtime', 'wrong-system', 'pax', 'trailing'])
def test_rejects_malformed_package_before_writing_any_file(tmp_path, kind):
    modified = tmp_path / 'bad.tar'
    output = tmp_path / 'out'
    output.mkdir()
    with tarfile.open(ARCHIVE, 'r:') as original, tarfile.open(modified, 'w') as archive:
        for entry in original:
            if kind == 'missing' and entry.name == 'runtime-files':
                continue
            if entry.isreg():
                with original.extractfile(entry) as member:
                    contents = member.read()
                mutations = {
                    'unsafe-manifest': ('PAYLOAD.sha256', lambda data: data + b'0' * 64 + b'  ../etc/passwd\n'),
                    'wrong-runtime': ('runtime-files', lambda data: data + b'../extra\n'),
                    'wrong-system': ('system-files', lambda data: data.replace(b'49-smart', b'00-smart')),
                    'bad-hash': ('new/scripts/bravion_backup.py', lambda data: data + b'altered'),
                }
                if kind in mutations and entry.name == mutations[kind][0]:
                    contents = mutations[kind][1](contents)
                entry.size = len(contents)
                archive.addfile(entry, io.BytesIO(contents))
            else:
                archive.addfile(entry)
        types = {'symlink': tarfile.SYMTYPE, 'hardlink': tarfile.LNKTYPE, 'fifo': tarfile.FIFOTYPE,
                 'block': tarfile.BLKTYPE, 'char': tarfile.CHRTYPE}
        if kind in {'absolute', 'traversal', 'unexpected', 'duplicate', 'pax'} | types.keys():
            extra = tarfile.TarInfo({'absolute': '/etc/passwd', 'traversal': '../escape',
                                     'duplicate': 'PAYLOAD.sha256', 'pax': 'old'}.get(kind, 'extra'))
            extra.type = types.get(kind, tarfile.REGTYPE)
            extra.linkname = '/etc/passwd' if kind in ('symlink', 'hardlink') else ''
            if kind == 'pax':
                extra.pax_headers = {'comment': 'unexpected extension'}
            archive.addfile(extra, io.BytesIO(b'') if extra.isreg() else None)
    if kind == 'trailing':
        with modified.open('ab') as stream:
            stream.write(b'undeclared entry')
    result = validate_bundle(modified, output)
    assert result.returncode != 0 and not list(output.iterdir())


def test_real_shared_flock_survives_launcher_exit(tmp_path):
    config = tmp_path / 'system-config'
    config.mkdir(mode=0o700)
    lock = config / '.bravion-backup.lock'
    lock.touch(mode=0o600)
    # The fixture substitutes only the mount identity probe. The locker opens
    # the real disposable inode and sends the actual Unix readiness datagram.
    code = re.sub(r'result = subprocess.run\(.*?entry, = json.loads\(result.stdout\)\[.filesystems.\]',
                  "entry = dict(target=mount, source='/dev/mmcblk0p1', fstype='ext4', "
                  "uuid='bf4141c2-901d-437e-a1cb-2c71eb373228', id=mount_id(lock))\n"
                  "entry['maj:min'] = f'{os.major(info.st_dev)}:{os.minor(info.st_dev)}'",
                  GUARDIAN, count=1, flags=re.DOTALL)
    address = f'bravion-lock-fixture-{os.getpid()}'
    args = [sys.executable, '-I', '-S', '-c', code, str(tmp_path), str(os.getuid()), str(os.getgid())]
    env = {**os.environ, 'NOTIFY_SOCKET': '@' + address}
    with lock.open('rb') as existing:
        fcntl.flock(existing, fcntl.LOCK_EX | fcntl.LOCK_NB)
        failed = subprocess.run(args, env=env, capture_output=True, timeout=5)
        assert failed.returncode != 0 and b'BlockingIOError' in failed.stderr
        fcntl.flock(existing, fcntl.LOCK_UN)
    with closing(socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)) as notify:
        notify.bind('\0' + address)
        notify.settimeout(5)
        guardian = subprocess.Popen(args, env=env, start_new_session=True)
        try:
            assert notify.recv(64) == b'READY=1'
            exited_helper = subprocess.run(['/usr/bin/bash', '-c', 'exit 143'], check=False)
            assert exited_helper.returncode == 143 and guardian.poll() is None
            with lock.open('rb') as backup:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(backup, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            guardian.terminate()
            guardian.wait(timeout=5)
    with lock.open('rb') as backup:
        fcntl.flock(backup, fcntl.LOCK_EX | fcntl.LOCK_NB)


@pytest.mark.parametrize('failure', ['die', 'exit', 'err', 'term', 'int', 'hup', 'partial-install',
                                     'backend-start', 'kiosk-start', 'polkit', 'credential',
                                     'failed-rollback', 'failed-recovery', 'before-mutation', 'start-limit'])
def test_rollback_and_recovery_paths(tmp_path, failure):
    root = tmp_path / 'root'
    root.mkdir(mode=0o700)
    stage = tmp_path / 'archive'
    stage.mkdir(mode=0o700)
    assert validate_bundle(ARCHIVE, stage).returncode == 0
    live = tmp_path / 'app'
    live.mkdir()
    work = tmp_path / 'swaps'
    work.mkdir()
    for name in (stage / 'runtime-files').read_text().splitlines():
        (live / name).parent.mkdir(parents=True, exist_ok=True)
    (live / 'touchscreen').mkdir(exist_ok=True)
    script = tmp_path / 'scenario.sh'
    script.write_text(r'''
set -Eeuo pipefail
umask 077
root=$1 run=$2 live=$3 failure=$4 work=$5
handoff=poweroff-fixture
backend=backend-fixture
kiosk=kiosk-fixture
maintenance="$root/maintenance"
dirty="$root/dirty"
replacement="$root/replacement"
mode=deploy
as_admin() { "$@"; }
no_shutdown() { return 0; }
http() { return 0; }
wait_backend() { return 0; }
mark() { : >"$1"; }
root_file() { [[ -f "$1" && ! -L "$1" && $(stat -c '%a' "$1") == "$2" ]]; }
die() { exit 6; }
systemctl() {
    if [[ $failure == failed-rollback || $failure == failed-recovery ]]; then
        [[ $1 != stop ]] || return 1
    fi
    if [[ $1 == show ]]; then
        if [[ $* == *--value* ]]; then
            if [[ $failure == start-limit ]]; then
                printf 'start-limit-hit\n'
            else
                printf 'success\n'
            fi
        else
            printf 'ActiveState=active\nSubState=running\nResult=success\nMainPID=444\nNRestarts=0\n'
        fi
        return 0
    fi
    printf '%s\n' "$*" >>"$root/events"
}
sleep() { :; }
finish_maintenance() {
    for file in "$maintenance" "$replacement" "$dirty"; do
        if [[ -f "$file" ]]; then unlink "$file"; fi
    done
    printf 'released\n' >>"$root/events"
}
mapfile -t app_files <"$run/runtime-files"
mapfile -t system_sources <"$run/system-files"
system_files=()
for i in "${!system_sources[@]}"; do system_files+=("$root/unit.$i"); done
''' + '\nverify_project() {\n' + PROJECT_SWAP.replace('/home/admin/smart-wash-pro-backups/', '$work/')
                      .replace('$work/', '${work}/') + '\nkiosk_running() {\n' + KIOSK_START
                     + '\nrestore() {\n' + RESTORE.replace('/usr/bin/sync', 'true')
                     + '\nmaintenance_started=0\n' + TRAPS + r'''
if [[ $failure == before-mutation ]]; then
    apply_project old
    maintenance_started=1
    mark "$maintenance"
    die
fi
if [[ $failure == retry-recovery ]]; then
    mode=recover
    maintenance_started=1
    restore
    finish_maintenance
    maintenance_started=0
    exit 0
fi
maintenance_started=1
mark "$maintenance"
mark "$dirty"
mark "$replacement"
apply_project new
for i in "${!system_sources[@]}"; do
    install -m 0644 "$run/new/${system_sources[i]}" "${system_files[i]}"
    if [[ $failure == partial-install ]]; then exit 7; fi
done
case "$failure" in
    die) die ;;
    exit) exit 37 ;;
    term) kill -TERM "$$" ;;
    int) kill -INT "$$" ;;
    hup) kill -HUP "$$" ;;
    failed-recovery) mode=recover; restore ;;
    *) false ;;
esac
''')
    command = ['/usr/bin/bash', script, root, stage, live, failure, work]
    result = subprocess.run(command, capture_output=True, text=True, timeout=8)
    assert result.returncode != 0, result.stdout
    if failure in {'failed-rollback', 'failed-recovery'}:
        assert (root / 'maintenance').is_file() and (root / 'dirty').is_file()
        assert 'Recovery is required' in result.stderr
        assert (live / 'backend/app/api/shutdown.py').exists()
        resumed = subprocess.run([*command[:-2], 'retry-recovery', work], capture_output=True, text=True, timeout=8)
        assert resumed.returncode == 0, resumed.stderr
    assert not (root / 'maintenance').exists() and not (root / 'dirty').exists()
    assert not (live / 'backend/app/api/shutdown.py').exists()
    assert (live / 'touchscreen/dist/assets/index-FQn_DTJn.js').is_file()
    assert not list(root.glob('unit.*'))
    events = (root / 'events').read_text().splitlines()
    assert 'released' in events
    if failure == 'start-limit':
        assert events.index('reset-failed kiosk-fixture') < events.index('start kiosk-fixture')


@pytest.mark.parametrize(('previous', 'current', 'state', 'expected', 'reset'), [
    ('start-limit-hit', 'success', 'running', 0, True),
    ('success', 'start-limit-hit', 'running', 0, True),
    ('exit-code', 'exit-code', 'running', 0, False),
    ('success', 'success', 'failed', 1, False),
    ('success', 'success', 'auto-restart', 1, False),
    ('success', 'success', 'no-pid', 1, False),
    ('success', 'success', 'second-sample-exit', 1, False),
])
def test_baseline_kiosk_start_limit_and_stability(tmp_path, previous, current, state, expected, reset):
    log = tmp_path / 'systemctl.log'
    sample_file = tmp_path / 'samples'
    script = r'''
set -Eeuo pipefail
previous=$1 current=$2 state=$3 log=$4 sample_file=$5
kiosk=fixture-kiosk.service
sleep() { :; }
systemctl() {
    case "$1" in
        show)
            if [[ $* == *--value* ]]; then printf '%s\n' "$current"; return 0; fi
            samples=0
            if [[ -f "$sample_file" ]]; then read -r samples <"$sample_file"; fi
            printf '%s\n' "$((samples + 1))" >"$sample_file"
            case "$state" in
                failed) printf 'ActiveState=failed\nSubState=failed\nResult=exit-code\nMainPID=0\n' ;;
                auto-restart) printf 'ActiveState=activating\nSubState=auto-restart\nResult=success\nMainPID=0\n' ;;
                no-pid) printf 'ActiveState=active\nSubState=running\nResult=success\nMainPID=0\n' ;;
                second-sample-exit)
                    if ((samples)); then
                        printf 'ActiveState=inactive\nSubState=dead\nResult=success\nMainPID=0\n'
                    else
                        printf 'ActiveState=active\nSubState=running\nResult=success\nMainPID=444\n'
                    fi ;;
                *) printf 'ActiveState=active\nSubState=running\nResult=success\nMainPID=444\n' ;;
            esac ;;
        reset-failed|start) printf '%s\n' "$*" >>"$log" ;;
        *) return 9 ;;
    esac
}
''' + '\nkiosk_running() {\n' + KIOSK_START + '\nstart_baseline_kiosk "$previous"\n'
    result = subprocess.run(['/usr/bin/bash', '-c', script, 'test', previous, current, state, log, sample_file],
                            text=True, capture_output=True, timeout=5)
    assert result.returncode == expected, result.stderr
    commands = log.read_text().splitlines()
    assert commands == (['reset-failed fixture-kiosk.service'] if reset else []) + ['start fixture-kiosk.service']
    assert ('Kiosk process did not stay running' in result.stderr) is bool(expected)


READINESS = section('\nwait_kiosk_readiness() {\n', '\nrestore() {')
RUNNING = section('\nkiosk_running() {\n', '\nstart_baseline_kiosk() {')


@pytest.mark.parametrize(('scenario', 'expected', 'samples'), [
    ('ready-first', 0, 1), ('ready-third', 0, 3), ('exit-first', 1, 1), ('exit-third', 1, 3),
    ('restart-second', 1, 2), ('denied-only', 1, 70), ('timeout', 1, 70),
])
def test_kiosk_readiness_detects_early_exit_and_requires_authenticated_probe(tmp_path, scenario, expected, samples):
    counter = tmp_path / 'samples'
    script = r'''
set -Eeuo pipefail
scenario=$1 counter=$2
kiosk=fixture-kiosk.service backend=fixture-backend.service since=fixture
sleep() { :; }
count() { local n=0; [[ ! -f "$counter" ]] || read -r n <"$counter"; printf '%s\n' "$n"; }
systemctl() {
    [[ $1 == show ]] || return 9
    local n; n=$(count)
    if [[ $* == *--value* ]]; then
        if [[ $scenario == restart-second ]] && ((n >= 2)); then printf '1\n'; else printf '0\n'; fi
        return 0
    fi
    n=$((n + 1)); printf '%s\n' "$n" >"$counter"
    if [[ $scenario == exit-first ]] || { [[ $scenario == exit-third ]] && ((n >= 3)); }; then
        printf 'ActiveState=activating\nSubState=auto-restart\nResult=exit-code\nMainPID=0\nNRestarts=0\n'
    else
        printf 'ActiveState=active\nSubState=running\nResult=success\nMainPID=444\nNRestarts=0\n'
    fi
}
journalctl() {
    local n; n=$(count)
    case "$scenario" in
        ready-first) printf 'INFO: 127.0.0.1:1 - "POST /api/v1/system/shutdown/access HTTP/1.1" 200 OK\n' ;;
        ready-third) if ((n >= 3)); then printf 'INFO: 127.0.0.1:1 - "POST /api/v1/system/shutdown/access HTTP/1.1" 200 OK\n'; fi ;;
        denied-only) printf 'INFO: 127.0.0.1:1 - "POST /api/v1/system/shutdown/access HTTP/1.1" 403 Forbidden\n' ;;
    esac
}
''' + '\nkiosk_running() {\n' + RUNNING + '\nwait_kiosk_readiness() {\n' + READINESS + '\nwait_kiosk_readiness\n'
    result = subprocess.run(['/usr/bin/bash', '-c', script, 'test', scenario, counter],
                            text=True, capture_output=True, timeout=10)
    assert result.returncode == expected, result.stderr
    observed = int(counter.read_text()) - (1 if expected == 0 else 0)
    assert observed == samples, (observed, result.stderr)
    if scenario.startswith('exit'):
        assert 'Kiosk exited before authenticated readiness' in result.stderr
    if scenario == 'restart-second':
        assert 'Kiosk restarted before authenticated readiness' in result.stderr


def test_deployment_never_submits_a_shutdown_action():
    # Every HTTP request the helper can send to the shutdown API targets the access probe.
    requests = [line for line in SOURCE.splitlines()
                if 'system/shutdown' in line and ('127.0.0.1:8080/api' in line or re.search(r'\bhttp /api', line))]
    urls = [re.search(r'/api/v1/system/shutdown[\w/]*', line)[0] for line in requests]
    assert urls and all(url == '/api/v1/system/shutdown/access' for url in urls), urls
    # The only other mention is the post-deployment journal guard against an action request.
    others = [line.strip() for line in SOURCE.splitlines() if 'system/shutdown' in line and line not in requests
              and 'POST /api/v1/system/shutdown/access HTTP/1.1" 200' not in line]
    assert others == ["assert not re.search(rb'\"POST /api/v1/system/shutdown(?:\\?| )', log), "
                      "'Shutdown action appeared in the journal'"], others
    start = SOURCE.index('systemctl start "$kiosk"\n')
    assert SOURCE[start:].split('\n', 2)[1] == "kiosk_running || die 'Kiosk exited immediately after start.'"


def test_payload_kiosk_drop_in_uses_verified_lifecycle(tmp_path):
    assert validate_bundle(ARCHIVE, tmp_path).returncode == 0
    lines = (tmp_path / 'new/deployment/systemd/smart-wash-kiosk.service.d/shutdown-launcher.conf'
             ).read_text().splitlines()
    settings = [line for line in lines if line and not line.startswith('#')]
    assert settings == [
        '[Service]', 'Type=simple', 'LoadCredential=shutdown-key:/etc/smart-wash-pro/shutdown.key', 'LimitCORE=0',
        'RuntimeDirectory=smart-wash-kiosk-control', 'RuntimeDirectoryMode=0700', 'ExecStartPre=+/usr/bin/chvt 2',
        'ExecStartPost=', 'ExecStart=',
        'ExecStart=/usr/bin/dbus-run-session -- /usr/bin/cage -- /usr/bin/python3 -B '
        '/home/admin/projects/smart-wash-pro/scripts/start_shutdown_kiosk.py',
    ]
    text = '\n'.join(lines).lower()
    assert not any(word in text for word in ('type=exec', 'tty2-', 'probe', 'synthetic', 'fixture', 'runtimemaxsec'))


VERIFIER = section('"$run/browser-service.log" "$main_pid" <<\'PY\'\n', '\nPY\n')
# Enrolled-browser check from RC-YRBc3g as deployed on 2026-11-30, kept to reproduce its failure.
FAILED_RC_CHECK = r'''
import sys
from pathlib import Path
proc, procs = Path(sys.argv[1]), sys.argv[2:]
enrolled = 0
for pid in procs:
    args = (proc / pid / 'cmdline').read_bytes().split(b'\0')
    if b'--remote-debugging-pipe' in args and not any(a.startswith(b'--type=') for a in args):
        assert args.count(b'http://127.0.0.1:8080/touchscreen/') == 1
        enrolled += 1
assert enrolled == 1, enrolled
'''
SCOPE = '/user.slice/user-1000.slice/session-c60.scope'
LAUNCHER = '/home/admin/projects/smart-wash-pro/scripts/start_shutdown_kiosk.py'
BROWSER_ARGS = ['/usr/lib/chromium/chromium', '--show-component-extension-options', '--ozone-platform=wayland',
                '--kiosk', '--no-first-run', '--disable-logging', '--remote-debugging-pipe',
                '--user-data-dir=/run/smart-wash-kiosk-control', 'http://127.0.0.1:8080/touchscreen/']


def fake_kiosk(tmp_path, variant='rewritten'):
    """Build a /proc and cgroup tree shaped like the production kiosk session scope."""
    proc, cgroup = tmp_path / 'proc', tmp_path / 'cgroup'
    processes = {
        '500': (b'/usr/bin/dbus-run-session\0--\0/usr/bin/cage\0--\0/usr/bin/python3\0-B\0' + LAUNCHER.encode() + b'\0',
                '1', '/usr/bin/dbus-run-session', {}),
        '510': (b'/usr/bin/cage\0--\0/usr/bin/python3\0-B\0' + LAUNCHER.encode() + b'\0', '500', '/usr/bin/cage', {}),
        '520': (b'/usr/bin/python3\0-B\0' + LAUNCHER.encode() + b'\0', '510', '/usr/bin/python3.13',
                {'0': '/dev/null', '5': 'pipe:[9001]', '6': 'pipe:[9002]'}),
        # Chromium rewrites its title: one space-joined field, no NUL separators.
        '530': (' '.join(BROWSER_ARGS).encode(), '520', '/usr/lib/chromium/chromium',
                {'0': '/dev/null', '3': 'pipe:[9001]', '4': 'pipe:[9002]'}),
        '540': (b'/usr/lib/chromium/chromium --type=zygote --crashpad-handler-pid=0', '530',
                '/usr/lib/chromium/chromium', {}),
        '550': (b'/usr/lib/chromium/chromium --type=renderer --remote-debugging-pipe --lang=en-US', '540',
                '/usr/lib/chromium/chromium', {}),
    }
    if variant == 'nul-separated':
        processes['530'] = (b'\0'.join(arg.encode() for arg in BROWSER_ARGS) + b'\0', *processes['530'][1:])
    if variant == 'two-browsers':
        processes['560'] = processes['530']
    if variant == 'wrong-exe':
        processes['530'] = (*processes['530'][:2], '/tmp/chromium', processes['530'][3])
    if variant == 'foreign-parent':
        processes['530'] = (processes['530'][0], '510', *processes['530'][2:])
    if variant == 'pipe-not-held':
        processes['530'] = (*processes['530'][:3], {'3': 'pipe:[9001]', '4': 'pipe:[7777]'})
    if variant == 'socket-fd':
        processes['530'] = (*processes['530'][:3], {'3': 'socket:[9001]', '4': 'pipe:[9002]'})
    if variant == 'same-pipe':
        processes['530'] = (*processes['530'][:3], {'3': 'pipe:[9001]', '4': 'pipe:[9001]'})
    if variant == 'two-pages':
        processes['530'] = ((' '.join(BROWSER_ARGS) + ' http://127.0.0.1:8080/touchscreen/').encode(),
                            *processes['530'][1:])
    if variant == 'debug-port':
        processes['550'] = (processes['550'][0] + b' --remote-debugging-port=9222', *processes['550'][1:])
    if variant == 'proof-in-argv':
        processes['550'] = (processes['550'][0] + b' 123.' + b'a' * 32 + b'.' + b'b' * 64, *processes['550'][1:])
    if variant == 'wrong-launcher':
        processes['520'] = (b'/usr/bin/python3\0/tmp/other.py\0', *processes['520'][1:])
    if variant == 'launcher-not-python':
        processes['520'] = (processes['520'][0], processes['520'][1], '/usr/bin/cage', processes['520'][3])
    members = list(processes)
    if variant == 'main-outside-scope':
        members.remove('500')
    for pid, (cmdline, parent, exe, fds) in processes.items():
        directory = proc / pid
        (directory / 'fd').mkdir(parents=True)
        (directory / 'cmdline').write_bytes(cmdline)
        (directory / 'status').write_text(f'Name:\tfixture\nPid:\t{pid}\nPPid:\t{parent}\n')
        (directory / 'cgroup').write_text(f'0::{SCOPE}\n')
        (directory / 'exe').symlink_to(exe)
        for number, target in fds.items():
            (directory / 'fd' / number).symlink_to(target)
    (cgroup / SCOPE.lstrip('/')).mkdir(parents=True)
    (cgroup / SCOPE.lstrip('/') / 'cgroup.procs').write_text('\n'.join(members) + '\n')
    key = tmp_path / 'shutdown.key'
    key.write_text('c' * 64 + '\n')
    log = tmp_path / 'service.log'
    log.write_bytes(b'INFO: 127.0.0.1:1 - "POST /api/v1/system/shutdown/access HTTP/1.1" 200 OK\n')
    if variant == 'key-in-log':
        log.write_bytes(log.read_bytes() + b'c' * 64 + b'\n')
    if variant == 'action-in-log':
        log.write_bytes(log.read_bytes() + b'INFO: 127.0.0.1:1 - "POST /api/v1/system/shutdown HTTP/1.1" 202\n')
    return proc, cgroup, key, log, members


def run_verifier(tmp_path, variant):
    proc, cgroup, key, log, _ = fake_kiosk(tmp_path, variant)
    return subprocess.run([sys.executable, '-I', '-', str(log), '500', str(proc), str(cgroup), str(key), LAUNCHER],
                          input=VERIFIER, text=True, capture_output=True, timeout=10)


def test_failed_rc_check_reproduces_assertion_zero_on_rewritten_browser_title(tmp_path):
    proc, _, _, _, members = fake_kiosk(tmp_path)
    result = subprocess.run([sys.executable, '-I', '-c', FAILED_RC_CHECK, str(proc), *members],
                            text=True, capture_output=True, timeout=10)
    assert result.returncode == 1 and result.stderr.strip().endswith('AssertionError: 0'), result.stderr


@pytest.mark.parametrize('variant', ['rewritten', 'nul-separated'])
def test_verifier_identifies_the_enrolled_browser(tmp_path, variant):
    result = run_verifier(tmp_path, variant)
    assert result.returncode == 0, result.stderr
    assert 'browser 530 (exe /usr/lib/chromium/chromium) enrolled by launcher 520' in result.stdout


@pytest.mark.parametrize(('variant', 'message'), [
    ('two-browsers', 'AssertionError: 2'), ('wrong-exe', 'Unexpected browser executable'),
    ('foreign-parent', 'Browser parent is not the reviewed launcher'),
    ('pipe-not-held', 'Launcher does not hold the browser pipe peers'),
    ('socket-fd', 'Browser fd 3/4 are not two anonymous pipes'),
    ('same-pipe', 'Browser fd 3/4 are not two anonymous pipes'),
    ('two-pages', 'Expected one kiosk page argument'), ('debug-port', 'AssertionError: 550'),
    ('proof-in-argv', 'AssertionError: 550'), ('wrong-launcher', 'Browser parent is not the reviewed launcher'),
    ('launcher-not-python', 'Browser parent is not the reviewed launcher'),
    ('main-outside-scope', 'AssertionError'), ('key-in-log', 'AssertionError'),
    ('action-in-log', 'Shutdown action appeared in the journal'),
])
def test_verifier_fails_closed(tmp_path, variant, message):
    result = run_verifier(tmp_path, variant)
    assert result.returncode != 0 and message in result.stderr, result.stderr


def test_private_credential_retry_and_atomic_failure(tmp_path):
    script = tmp_path / 'key.sh'
    preamble = r'''
set -Eeuo pipefail
umask 077
key=$1
root_file() { [[ -f "$1" && ! -L "$1" && $(stat -c '%a:%h' "$1") == "$2:1" ]]; }
'''
    def run(code):
        script.write_text(preamble + '\nvalidate_key() {\n' + code + '\nprovision_key\n')
        return subprocess.run(['/usr/bin/bash', script, key], capture_output=True, timeout=5)

    key = tmp_path / 'shutdown.key'
    failed = run(KEY.replace('os.replace(temporary, target)', 'raise OSError("fixture replacement failure")'))
    assert failed.returncode != 0 and not key.exists() and not list(tmp_path.glob('.shutdown-key.*'))
    assert run(KEY).returncode == 0
    original = key.read_bytes()
    assert re.fullmatch(rb'[0-9a-f]{64}\n', original) and key.stat().st_mode & 0o777 == 0o600
    reused = run(KEY)
    assert reused.returncode == 0 and not reused.stdout and original == key.read_bytes()
    key.chmod(0o644)
    assert run(KEY).returncode != 0 and original == key.read_bytes()


@pytest.mark.skipif(os.geteuid() == 0, reason='The probe requires a non-root subject')
@pytest.mark.parametrize(('decision', 'expected'), [
    ([True, False, {}], 0), ([False, False, {}], 1), ([False, True, {}], 2),
    ([True, True, {}], 3), (['true', False, {}], 3), ('transport', 3), ('replaced', 3),
])
def test_polkit_inspection_passes_pinned_pidfd_and_fails_closed(monkeypatch, decision, expected):
    action = 'org.freedesktop.systemd1.manage-units'
    unit = 'smart-wash-pro-poweroff.service'
    pid = os.getpid()
    proc = Path(f'/proc/{pid}')
    uid = proc.stat().st_uid
    start = int((proc / 'stat').read_text().rsplit(')', 1)[1].split()[19])
    calls = []

    def fake_bus(args, *, pass_fds, **options):
        fd, = pass_fds
        assert f'Pid:\t{pid}\n' in Path(f'/proc/self/fdinfo/{fd}').read_text()
        assert args == [
            '/usr/bin/busctl', '--system', '--json=short', '--timeout=4s',
            '--allow-interactive-authorization=no', 'call', 'org.freedesktop.PolicyKit1',
            '/org/freedesktop/PolicyKit1/Authority', 'org.freedesktop.PolicyKit1.Authority',
            'CheckAuthorization', '(sa{sv})sa{ss}us',
            'unix-process', '2', 'pidfd', 'h', str(fd), 'uid', 'i', str(uid),
            action, '2', 'unit', unit, 'verb', 'start', '0', '',
        ]
        assert options['timeout'] == 5 and options['check']
        calls.append(fd)
        if decision == 'transport':
            raise subprocess.CalledProcessError(1, args, stderr='disposable connection failure')
        return subprocess.CompletedProcess(args, 0, json.dumps({'type': '(bba{ss})', 'data': [decision]}))

    requested_start = start + (decision == 'replaced')
    monkeypatch.setattr(sys, 'argv', ['probe', f'{pid},{requested_start},{uid}', action, unit, 'start'])
    monkeypatch.setattr(subprocess, 'run', fake_bus)
    with pytest.raises(SystemExit) as result:
        exec(AUTHORIZATION, {})
    assert result.value.code == expected
    assert len(calls) == (0 if decision == 'replaced' else 1)
    if calls:
        with pytest.raises(OSError):
            os.fstat(calls[0])
