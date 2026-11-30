#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
unset BASH_ENV ENV CDPATH PYTHONPATH PYTHONSTARTUP PYTHONHOME

root=/root/bravion-shutdown-rc2.YRBc3g
live=/home/admin/projects/smart-wash-pro
handoff=smart-wash-pro-poweroff.service
backend=smart-wash-pro.service
kiosk=smart-wash-kiosk.service
backup=/mnt/bravion-backup
key=/etc/smart-wash-pro/shutdown.key
inhibit=/run/bravion-poweroff/inhibit
payload_hash=ce4ef75f5c8f72c851742531da8970c9afb9ddf475596428ce83272c6a908971
action=org.freedesktop.systemd1.manage-units
mode=${1:-}
owner_pid=${2:-}
guardian=bravion-shutdown-deployment-guard.service
maintenance="$root/maintenance"
dirty="$root/recovery-required"
replacement="$root/replacement-in-progress"
fences=(
    /etc/systemd/system/bravion-backup@.service.d/90-bravion-shutdown-deployment.conf
    /etc/systemd/system/smart-wash-pro.service.d/90-bravion-shutdown-deployment.conf
    /etc/systemd/system/smart-wash-kiosk.service.d/90-bravion-shutdown-deployment.conf
)
markers=("$maintenance" "$replacement" "$replacement")

die() { printf 'STOP: %s\n' "$*" >&2; exit 1; }
as_admin() { /usr/sbin/runuser -u admin -- /usr/bin/env -i PATH=/usr/bin:/bin HOME=/home/admin "$@"; }
http() { /usr/bin/curl --noproxy '*' -fsS --max-time 4 "http://127.0.0.1:8080$1"; }
root_file() {
    test -f "$1" && test ! -L "$1" && test "$(stat -c '%u:%g:%a:%h' -- "$1")" = "0:0:$2:1"
}

[[ $EUID == 0 && ( $mode == deploy || $mode == rollback || $mode == recover ) ]] ||
    die 'Expected root owner and deploy, rollback or recover.'
[[ $(readlink -f -- "$0") == "$root/deploy-hardened-shutdown.sh" ]] || die 'Run the root-staged helper.'
[[ ! -L "$root" && $(stat -c '%u:%a' "$root") == 0:700 ]] || die 'Unsafe root staging directory.'
root_file "$root/deploy-hardened-shutdown.sh" 700 || die 'Unsafe helper ownership.'
root_file "$root/approved-payload.tar" 600 || die 'Unsafe archive ownership.'
printf '%s  %s\n' "$payload_hash" "$root/approved-payload.tar" | sha256sum --check --status || die 'Payload hash differs.'
exec 9>"$root/deployment.lock"
flock -n 9 || die 'A deployment helper is already active.'
run=$(mktemp -d "$root/run.XXXXXX")
printf 'Owner-only deployment evidence: %s\n' "$run"
exec > >(tee -a "$run/acceptance.log") 2>&1
/usr/bin/python3 -I -S - "$root/approved-payload.tar" "$run" <<'PY'
from hashlib import sha256
from pathlib import Path, PurePosixPath
import re
import sys
import tarfile

runtime = (
    'backend/app/api/shutdown.py',
    'backend/app/main.py',
    'backend/app/services/shutdown.py',
    'backend/app/services/simulation.py',
    'scripts/bravion_backup.py',
    'scripts/shutdown_credential.py',
    'scripts/start_shutdown_kiosk.py',
    'touchscreen/src/App.css',
    'touchscreen/src/App.tsx',
    'touchscreen/src/KioskShutdown.tsx',
    'touchscreen/src/shutdownApi.ts',
)
system = (
    'deployment/polkit/49-smart-wash-pro-poweroff.rules',
    'deployment/systemd/bravion-poweroff-handoff.py',
    'deployment/systemd/smart-wash-kiosk.service.d/shutdown-launcher.conf',
    'deployment/systemd/smart-wash-pro-poweroff.service',
    'deployment/systemd/smart-wash-pro.service.d/shutdown-credential.conf',
)
common_build = ('touchscreen/dist/index.html', 'touchscreen/dist/vite.svg')
new_build = ('touchscreen/dist/assets/index-CcUBsOYJ.css', 'touchscreen/dist/assets/index-CotMb883.js')
old_build = ('touchscreen/dist/assets/index-CkwiJrAB.css', 'touchscreen/dist/assets/index-FQn_DTJn.js')
old_runtime = tuple(runtime[index] for index in (1, 3, 4, 7, 8))
payload = {'new/' + name for name in (*runtime, *system, *common_build, *new_build)}
payload.update('old/' + name for name in (*old_runtime, *common_build, *old_build))
expected_files = payload | {'PAYLOAD.sha256', 'runtime-files', 'system-files'}
expected_dirs = {str(parent) for name in payload for parent in PurePosixPath(name).parents} - {'.'}
archive, destination = map(Path, sys.argv[1:])
if archive.stat().st_size > 2_000_000:
    raise SystemExit('Invalid payload archive size')
files, directories = {}, set()
end = 0
with tarfile.open(archive, mode='r:') as bundle:
    for member in bundle:
        name = member.name.removesuffix('/') if member.type == tarfile.DIRTYPE else member.name
        if (not name.isascii() or any(part in ('', '.', '..') for part in name.split('/'))
                or member.pax_headers or member.offset != end or member.offset_data != member.offset + 512
                or name in files or name in directories):
            raise SystemExit('Unsafe or duplicate archive member')
        end = member.offset_data + ((member.size + 511) // 512) * 512
        if member.type == tarfile.DIRTYPE and name in expected_dirs and member.size == 0:
            directories.add(name)
        elif member.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and name in expected_files:
            if not 0 < member.size <= 400_000:
                raise SystemExit('Invalid archive member size')
            with bundle.extractfile(member) as entry:
                files[name] = entry.read()
            if len(files[name]) != member.size:
                raise SystemExit('Truncated archive member')
        else:
            raise SystemExit('Unexpected archive path or file type')
with archive.open('rb') as stream:
    stream.seek(end)
    trailer = stream.read()
if len(trailer) < 1024 or any(trailer):
    raise SystemExit('Invalid archive trailer')
if files.keys() != expected_files or directories != expected_dirs:
    raise SystemExit('Incomplete archive inventory')
for name, inventory in (('runtime-files', runtime), ('system-files', system)):
    if files[name] != ('\n'.join(inventory) + '\n').encode('ascii'):
        raise SystemExit('Unexpected runtime or system inventory')
hashes = {}
for line in files['PAYLOAD.sha256'].decode('ascii').splitlines():
    match = re.fullmatch(r'([0-9a-f]{64})  ([\w./-]+)', line, re.ASCII)
    if not match or match[2] not in payload or match[2] in hashes:
        raise SystemExit('Unsafe or duplicate manifest path')
    hashes[match[2]] = match[1]
if hashes.keys() != payload or any(sha256(files[name]).hexdigest() != digest for name, digest in hashes.items()):
    raise SystemExit('Payload file checksum mismatch')
for name, data in files.items():
    target = destination / name
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with target.open('xb') as file:
        file.write(data)
print(f'Archive and exact inventories verified before extraction: {len(files)} regular files')
PY
mapfile -t app_files <"$run/runtime-files"
system_files=(
    /etc/polkit-1/rules.d/49-smart-wash-pro-poweroff.rules
    /usr/local/libexec/bravion-poweroff-handoff.py
    /etc/systemd/system/smart-wash-kiosk.service.d/shutdown-launcher.conf
    /etc/systemd/system/smart-wash-pro-poweroff.service
    /etc/systemd/system/smart-wash-pro.service.d/shutdown-credential.conf
)
mapfile -t system_sources <"$run/system-files"
[[ ${#system_sources[@]} == ${#system_files[@]} ]] || die 'System file manifest mismatch.'

no_shutdown() {
    [[ ! -e "$inhibit" && ! -L "$inhibit" ]] || return 1
    for unit in "$handoff" shutdown.target poweroff.target; do
        local state
        state=$(systemctl show -p ActiveState --value "$unit") || return 1
        [[ $state == inactive || $state == failed ]] || return 1
    done
    local jobs
    jobs=$(systemctl list-jobs --plain --no-legend --no-pager) || return 1
    ! grep -Eq '(^|[[:space:]])(smart-wash-pro-poweroff\.service|shutdown\.target|poweroff\.target)([[:space:]]|$)' <<< "$jobs"
}

no_pending() {
    no_shutdown || return 1
    local unit state jobs
    for unit in bravion-backup@daily.service bravion-backup@weekly.service bravion-backup@release.service; do
        state=$(systemctl show -p ActiveState --value "$unit") || return 1
        [[ $state == inactive || $state == failed ]] || return 1
    done
    jobs=$(systemctl list-jobs --plain --no-legend --no-pager) || return 1
    ! grep -Eq '(^|[[:space:]])bravion-backup@(daily|weekly|release)\.service([[:space:]]|$)' <<< "$jobs"
}

trusted_path() {
    local component
    component=$(readlink -e -- "$1") || return 1
    while :; do
        [[ $(stat -c '%u' -- "$component") == 0 ]] || return 1
        local permissions
        permissions=$(stat -c '%a' -- "$component") || return 1
        (( (8#$permissions & 022) == 0 )) || return 1
        if as_admin test -w "$component"; then return 1; fi
        [[ $component == / ]] && break
        component=$(dirname -- "$component")
    done
}

install_root_file() {
    local source=$1 destination=$2 temporary
    temporary=$(mktemp -- "${destination%/*}/.bravion-shutdown.XXXXXX") || return 1
    if ! { install -o root -g root -m 0644 -- "$source" "$temporary" &&
           root_file "$temporary" 644 && cmp -- "$source" "$temporary" &&
           mv -fT -- "$temporary" "$destination"; }; then
        unlink "$temporary" || true
        return 1
    fi
}

prepare_fences() {
    local i path directory
    for i in "${!fences[@]}"; do
        path=${fences[i]}
        directory=${path%/*}
        if [[ ! -e "$directory" && ! -L "$directory" ]]; then
            trusted_path "${directory%/*}" && mkdir -m 0755 -- "$directory" || return 1
        fi
        [[ ! -L "$directory" ]] && trusted_path "$directory" || return 1
        printf '[Unit]\nConditionPathExists=!%s\n' "${markers[i]}" >"$run/fence.$i" || return 1
        if [[ -e "$path" || -L "$path" ]]; then
            [[ $mode == recover ]] && root_file "$path" 644 && cmp -- "$run/fence.$i" "$path" || return 1
        else
            install_root_file "$run/fence.$i" "$path" || return 1
        fi
    done
    systemctl daemon-reload
}

start_guardian() {
    local code
    code=$(cat <<'PY'
import fcntl
import json
import os
from pathlib import Path
import signal
import socket
import stat
import subprocess
import sys

mount, uid, gid = sys.argv[1:]
uid, gid = int(uid), int(gid)
directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
parent = os.open('/', directory)
for part in mount.strip('/').split('/'):
    child = os.open(part, directory, dir_fd=parent)
    os.close(parent)
    parent = child
config = os.open('system-config', directory, dir_fd=parent)
lock = os.open('.bravion-backup.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=config)
def mount_id(fd):
    text = Path(f'/proc/self/fdinfo/{fd}').read_text()
    return int(next(line.split()[1] for line in text.splitlines() if line.startswith('mnt_id:')))
info = os.fstat(lock)
assert stat.S_ISREG(info.st_mode) and (info.st_uid, info.st_gid, info.st_nlink) == (uid, gid, 1)
assert stat.S_IMODE(info.st_mode) == 0o600 and mount_id(lock) == mount_id(config) == mount_id(parent)
config_info = os.fstat(config)
assert (config_info.st_uid, config_info.st_gid, stat.S_IMODE(config_info.st_mode)) == (uid, gid, 0o700)
result = subprocess.run(['/usr/bin/findmnt', '--kernel', '--mountpoint', mount, '--json',
                         '--output', 'TARGET,SOURCE,FSTYPE,UUID,MAJ:MIN,ID'],
                        capture_output=True, check=True, timeout=4)
entry, = json.loads(result.stdout)['filesystems']
assert (entry['target'], entry['source'], entry['fstype'], entry['uuid']) == (
    mount, '/dev/mmcblk0p1', 'ext4', 'bf4141c2-901d-437e-a1cb-2c71eb373228')
assert int(entry['id']) == mount_id(lock)
assert entry['maj:min'] == f'{os.major(info.st_dev)}:{os.minor(info.st_dev)}'
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
notify = os.environ['NOTIFY_SOCKET']
with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
    channel.connect('\0' + notify[1:] if notify.startswith('@') else notify)
    channel.send(b'READY=1')
while True:
    signal.pause()
PY
) || return 1
    if ! systemctl is-active --quiet "$guardian"; then
        systemd-run --quiet --collect --unit="$guardian" --property=Type=notify --property=TimeoutStartSec=10s \
            --property=Restart=no --property=NoNewPrivileges=yes --property=ProtectSystem=strict \
            --property=RestrictAddressFamilies=AF_UNIX \
            /usr/bin/python3 -I -S -c "$code" "$backup" "$(id -u admin)" "$(id -g admin)" || return 1
    fi
    local pid
    pid=$(systemctl show -p MainPID --value "$guardian") || return 1
    /usr/bin/python3 -I -S - "$pid" "$backup" <<'PY'
from pathlib import Path
import sys
pid, mount = int(sys.argv[1]), Path(sys.argv[2])
assert pid > 1 and Path(f'/proc/{pid}').stat().st_uid == 0
expected = (mount / 'system-config/.bravion-backup.lock').stat()
for descriptor in Path(f'/proc/{pid}/fd').iterdir():
    try:
        held = descriptor.stat()
    except FileNotFoundError:
        continue
    if (expected.st_dev, expected.st_ino) == (held.st_dev, held.st_ino):
        if any('FLOCK' in line and 'WRITE' in line for line in
               Path(f'/proc/{pid}/fdinfo/{descriptor.name}').read_text().splitlines()):
            break
else:
    raise SystemExit('Guardian lacks the production backup flock')
print('Independent guardian holds the verified production backup flock.')
PY
}

mark() { (set -o noclobber; : >"$1") || root_file "$1" 600; }

finish_maintenance() {
    local i name loaded
    # Check fence identities before releasing the independent lock.
    for i in "${!fences[@]}"; do
        name=${fences[i]}
        if [[ -e "$name" || -L "$name" ]]; then
            root_file "$name" 644 && cmp -- "$run/fence.$i" "$name" || return 1
        fi
    done
    loaded=$(systemctl show -p LoadState --value "$guardian") || return 1
    if [[ $loaded != not-found ]]; then systemctl stop "$guardian" || return 1; fi
    for name in "$replacement" "$dirty" "$maintenance"; do
        if [[ -e "$name" || -L "$name" ]]; then root_file "$name" 600 && unlink "$name" || return 1; fi
    done
    for name in "${fences[@]}"; do
        if [[ -e "$name" ]]; then unlink "$name" || return 1; fi
    done
    systemctl daemon-reload
}

check_idle() {
    http /api/v1/simulation/status >"$run/simulation.json"
    http /api/v1/simulation/persistence >"$run/persistence.json"
    /usr/bin/python3 -I - "$run" <<'PY'
import json
from pathlib import Path
import sys
d = Path(sys.argv[1])
status = json.loads((d / 'simulation.json').read_text())
p = json.loads((d / 'persistence.json').read_text())
cycle = status['cycle']
r = cycle['readings']
assert status['mode'] == 'simulation' and status['hardware_connected'] is False
assert status['session_id'] is None and cycle['state'] == 'idle' and cycle['fault'] is None
assert not any(cycle['outputs'].values()) and not r['door_locked'] and r['spin_speed_rpm'] == 0
assert r['water_level_percent'] == 0
assert p['accepting'] and p['database_available'] is not False and not p['degraded'] and not p['retrying']
assert not any(p[key] for key in ('pending_events', 'pending_terminal_outcomes', 'failed_writes', 'failed_events',
                                  'dropped_events', 'capture_failures', 'unconfirmed_terminal_outcomes'))
PY
}

check_db() {
    http /api/v1/database/health | /usr/bin/python3 -I -c 'import json,sys; d=json.load(sys.stdin); assert d["status"]=="connected" and d["foreign_keys_enabled"] is True'
    as_admin /usr/bin/python3 -I - <<'PY'
import sqlite3
from contextlib import closing
with closing(sqlite3.connect('file:/home/admin/projects/smart-wash-pro/data/smart_wash_pro.db?mode=ro',
                             uri=True, timeout=5)) as db:
    assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
    assert db.execute('PRAGMA foreign_key_check').fetchall() == []
    counts = tuple(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in
                   ('washing_sessions', 'washing_session_events', 'washing_session_custom_wash'))
    assert counts == (7, 257, 2), counts
    print('SQLite integrity and foreign keys PASS; sessions/events/custom:', counts)
PY
}

check_backups() {
    [[ $(findmnt --mountpoint "$backup" -n -o SOURCE,UUID,FSTYPE) == '/dev/mmcblk0p1 bf4141c2-901d-437e-a1cb-2c71eb373228 ext4' ]]
    printf '%s  %s\n' e3899e157f6ef643fdba9db3e5dcdde3970b21b11bac12375b37ae46b9ffed3d \
        "$backup/system-config/protected-backups.json" | sha256sum --check --status
    for unit in bravion-backup-daily.timer bravion-backup-weekly.timer; do
        systemctl is-active --quiet "$unit" && systemctl is-enabled --quiet "$unit" || return 1
        local next
        next=$(systemctl show -p NextElapseUSecRealtime --value "$unit")
        # Owner policy: no deployment within 30 minutes of a scheduled backup.
        [[ $(( $(date -d "$next" +%s) - $(date +%s) )) -ge 1800 ]] || return 1
    done
    systemctl show -p ExecStart --value bravion-backup@daily.service | grep -q -- '--retention dry-run'
}

verify_project() {
    local variant=$1 name
    while IFS= read -r name; do
        if [[ -f "$run/$variant/$name" ]]; then
            [[ $(as_admin sha256sum -- "$live/$name" | cut -d' ' -f1) == $(sha256sum -- "$run/$variant/$name" | cut -d' ' -f1) ]] || return 1
        else
            as_admin test ! -e "$live/$name" && as_admin test ! -L "$live/$name" || return 1
        fi
    done <"$run/runtime-files"
    diff -u <(cd "$run/$variant/touchscreen/dist" && find . -type f | sort) \
        <(as_admin find "$live/touchscreen/dist" -type f -printf './%P\n' | sort) || return 1
    while IFS= read -r -d '' name; do
        [[ $(as_admin sha256sum -- "$live/${name#"$run/$variant/"}" | cut -d' ' -f1) == $(sha256sum -- "$name" | cut -d' ' -f1) ]] || return 1
    done < <(find "$run/$variant/touchscreen/dist" -type f -print0)
}

copy_as_admin() {
    local src=$1 dest=$2 temporary
    temporary=$(as_admin mktemp "$dest.bravion.XXXXXX") || return 1
    if ! { as_admin tee "$temporary" <"$src" >/dev/null &&
           as_admin chmod 0644 "$temporary" &&
           as_admin mv -fT -- "$temporary" "$dest"; }; then
        as_admin unlink "$temporary" || true
        return 1
    fi
}

apply_project() {
    local variant=$1 name stage previous
    for name in "${app_files[@]}"; do
        if [[ -f "$run/$variant/$name" ]]; then
            copy_as_admin "$run/$variant/$name" "$live/$name" || return 1
        elif ! as_admin test ! -e "$live/$name" || ! as_admin test ! -L "$live/$name"; then
            as_admin unlink "$live/$name" || return 1
        fi
    done
    stage=$(as_admin mktemp -d /home/admin/smart-wash-pro-backups/.bravion-build.XXXXXX) || return 1
    previous=$(as_admin mktemp -d /home/admin/smart-wash-pro-backups/.bravion-build-previous.XXXXXX) || return 1
    tar -C "$run/$variant/touchscreen/dist" -cf - . |
        as_admin tar -C "$stage" -xf - --no-same-owner --no-same-permissions || return 1
    if as_admin test -d "$live/touchscreen/dist"; then
        as_admin mv -T -- "$live/touchscreen/dist" "$previous/dist" || return 1
    fi
    as_admin mv -T -- "$stage" "$live/touchscreen/dist" || return 1
    verify_project "$variant"
}

read_subject() {
    /usr/bin/python3 -I - "$1" "$(id -u admin)" <<'PY'
from pathlib import Path
import sys
pid, uid = map(int, sys.argv[1:])
proc = Path(f'/proc/{pid}')
assert pid > 1 and proc.stat().st_uid == uid
start = (proc / 'stat').read_text().rsplit(')', 1)[1].split()[19]
print(f'{pid},{start},{uid}')
PY
}

authorize() {
    /usr/bin/python3 -I -S - "$1" "$action" "$2" "$3" <<'PY'
import json
import os
from pathlib import Path
import select
import subprocess
import sys

subject, action, unit, verb = sys.argv[1:]
try:
    pid, start, uid = map(int, subject.split(','))
    if pid <= 1 or uid <= 0:
        raise ValueError('Expected a non-root process')
    proc = Path(f'/proc/{pid}')
    descriptor = os.pidfd_open(pid)
    try:
        observed_start = int((proc / 'stat').read_text().rsplit(')', 1)[1].split()[19])
        if select.select([descriptor], [], [], 0)[0] or (observed_start, proc.stat().st_uid) != (start, uid):
            raise ValueError('Authorization subject changed')

        # Polkit 126 needs a trusted PIDFD to populate system_unit and no_new_privileges.
        result = subprocess.run(
            ['/usr/bin/busctl', '--system', '--json=short', '--timeout=4s',
             '--allow-interactive-authorization=no', 'call', 'org.freedesktop.PolicyKit1',
             '/org/freedesktop/PolicyKit1/Authority', 'org.freedesktop.PolicyKit1.Authority',
             'CheckAuthorization', '(sa{sv})sa{ss}us',
             'unix-process', '2', 'pidfd', 'h', str(descriptor), 'uid', 'i', str(uid),
             action, '2', 'unit', unit, 'verb', verb, '0', ''],
            pass_fds=(descriptor,), text=True, capture_output=True, check=True, timeout=5,
        )
        reply = json.loads(result.stdout)
        (allowed, challenge, details), = reply['data']
        if (reply['type'] != '(bba{ss})' or type(allowed) is not bool or type(challenge) is not bool
                or not isinstance(details, dict) or (allowed and challenge)):
            raise ValueError('Unexpected PolicyKit decision')
    finally:
        os.close(descriptor)
except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as error:
    print(f'Polkit PIDFD probe failed for {unit} {verb}: {type(error).__name__}', file=sys.stderr)
    if isinstance(error, subprocess.CalledProcessError) and error.stderr:
        print(error.stderr.strip(), file=sys.stderr)
    raise SystemExit(3) from None
raise SystemExit(0 if allowed else (2 if challenge else 1))
PY
}

must_deny() {
    local status=0
    authorize "$@" || status=$?
    [[ $status == 1 || $status == 2 ]]
}

wait_backend() {
    for _ in {1..35}; do
        if http /api/v1/health >/dev/null 2>&1; then return 0; fi
        sleep 1
    done
    return 1
}

kiosk_running() {
    local status
    status=$(systemctl show -p ActiveState -p SubState -p Result -p MainPID -p NRestarts "$kiosk") || return 1
    if grep -Fxq 'ActiveState=active' <<<"$status" &&
        grep -Fxq 'SubState=running' <<<"$status" &&
        grep -Fxq 'Result=success' <<<"$status" &&
        grep -Eq '^MainPID=([2-9]|[1-9][0-9]+)$' <<<"$status"; then
        return 0
    fi
    printf 'Kiosk process did not stay running:\n%s\n' "$status" >&2
    return 1
}

start_baseline_kiosk() {
    local previous_result=$1 result
    result=$(systemctl show -p Result --value "$kiosk") || return 1
    if [[ $previous_result == start-limit-hit || $result == start-limit-hit ]]; then
        systemctl reset-failed "$kiosk" || return 1
        printf 'Cleared the kiosk start-limit for the verified Phase 02 baseline.\n'
    fi
    systemctl start "$kiosk" || return 1
    for _ in 1 2 3; do
        kiosk_running || return 1
        sleep 1
    done
}

wait_kiosk_readiness() {
    # Sample every 0.5 s for up to 35 s. An exit, automatic restart or missing
    # MainPID fails on the first sample that observes it. Readiness requires the
    # kiosk's own authenticated access probe (HTTP 200); no shutdown action is sent.
    local restarts sample
    restarts=$(systemctl show -p NRestarts --value "$kiosk") || return 1
    for sample in {1..70}; do
        if ! kiosk_running; then
            printf 'Kiosk exited before authenticated readiness (sample %s).\n' "$sample" >&2
            return 1
        fi
        if [[ $(systemctl show -p NRestarts --value "$kiosk") != "$restarts" ]]; then
            printf 'Kiosk restarted before authenticated readiness (sample %s).\n' "$sample" >&2
            return 1
        fi
        if journalctl -u "$backend" --since "$since" -q -o cat --no-pager |
            grep -F 'POST /api/v1/system/shutdown/access HTTP/1.1" 200 ' >/dev/null; then
            kiosk_running || return 1
            return 0
        fi
        sleep 0.5
    done
    printf 'Kiosk did not report authenticated readiness within 35 s.\n' >&2
    return 1
}

restore() {
    no_shutdown || return 1
    local original_kiosk_result
    original_kiosk_result=$(systemctl show -p Result --value "$kiosk") || return 1
    mark "$replacement" || return 1
    systemctl stop "$kiosk" "$backend" || return 1
    local i name
    for i in "${!system_files[@]}"; do
        name=${system_files[i]}
        if [[ -e "$name" || -L "$name" ]]; then
            root_file "$name" 644 && cmp -- "$run/new/${system_sources[i]}" "$name" &&
                unlink "$name" || return 1
        fi
    done
    apply_project old || return 1
    systemctl daemon-reload && /usr/bin/sync && unlink "$replacement" &&
        systemctl start "$backend" && wait_backend && start_baseline_kiosk "$original_kiosk_result" &&
        http /touchscreen/ >/dev/null && verify_project old
}

validate_key() {
    root_file "$key" 600 &&
        /usr/bin/python3 -I -S -c 'import re,sys; from pathlib import Path; assert re.fullmatch(rb"[0-9a-f]{64}\n", Path(sys.argv[1]).read_bytes())' "$key"
}

provision_key() {
    if [[ -e "$key" || -L "$key" ]]; then validate_key; return; fi
    /usr/bin/python3 -I -S - "$key" <<'PY'
import os
from pathlib import Path
from secrets import token_hex
import sys
import tempfile
target = Path(sys.argv[1])
fd, temporary = tempfile.mkstemp(prefix='.shutdown-key.', dir=target.parent)
try:
    with os.fdopen(fd, 'w', encoding='ascii') as stream:
        stream.write(token_hex(32) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, target)
finally:
    Path(temporary).unlink(missing_ok=True)
PY
    validate_key
}

maintenance_started=0
on_exit() {
    local status=$?
    trap - EXIT ERR
    trap '' HUP INT TERM
    if ((status && maintenance_started)); then
        if [[ -e "$dirty" ]]; then
            if [[ $mode == deploy ]] && restore && finish_maintenance; then
                printf 'Automatic rollback completed. A valid private credential may be reused.\n'
            else
                printf 'Recovery is required. Preserve the guardian and fences; use recover after review.\n' >&2
            fi
        elif ! finish_maintenance; then
            printf 'Maintenance cleanup incomplete; use recover after review.\n' >&2
        fi
    fi
    exit "$status"
}
trap on_exit EXIT
trap 'printf "STOP: line %s, exit %s\n" "$LINENO" "$?" >&2' ERR
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

for directory in /usr/local/libexec /etc/systemd/system /etc/systemd/system/smart-wash-pro.service.d \
    /etc/systemd/system/smart-wash-kiosk.service.d /etc/polkit-1/rules.d; do
    [[ -d "$directory" && ! -L "$directory" && $(stat -c '%u' "$directory") == 0 ]]
    trusted_path "$directory" || die "Unsafe configuration directory: $directory"
done
for dependency in /usr/bin/python3 /usr/bin/systemctl /usr/bin/busctl /usr/bin/sync /usr/bin/findmnt \
    /usr/lib/systemd/systemd /usr/lib/polkit-1/polkitd; do
    trusted_path "$dependency" || die "Unsafe privileged dependency: $dependency"
done
while IFS= read -r dependency; do
    if [[ -e "$dependency" ]]; then
        trusted_path "$dependency" || die "Unsafe root Python import path: $dependency"
        if [[ -d "$dependency" ]]; then
            [[ -z $(find -L "$dependency" \( ! -user root -o -perm /022 \) -print -quit) ]] ||
                die 'Unsafe privileged Python module tree.'
        fi
    fi
done < <(/usr/bin/python3 -I -c 'import sys; print(*sys.path, sep="\n")')

no_pending || die 'A shutdown or backup job is pending.'
if [[ $mode == recover ]]; then
    root_file "$maintenance" 600 || die 'No interrupted maintenance marker.'
    for name in "$dirty" "$replacement"; do
        if [[ -e "$name" || -L "$name" ]]; then root_file "$name" 600 || die 'Unsafe recovery marker.'; fi
    done
else
    for name in "$maintenance" "$dirty" "$replacement" "${fences[@]}"; do
        [[ ! -e "$name" && ! -L "$name" ]] || die 'Unresolved maintenance. Inspect evidence and use recover.'
    done
    if systemctl is-active --quiet "$guardian"; then die 'Unexpected guardian; inspect before continuing.'; fi
    check_idle
    check_db
    check_backups
    if [[ $mode == rollback ]]; then
        verify_project new || die 'Deployment payload does not match live files.'
    else
        ordinary_subject=$(read_subject "$owner_pid")
        verify_project old || die 'Live application differs from verified rollback snapshot.'
        for name in "${system_files[@]}"; do
            [[ ! -e "$name" && ! -L "$name" ]] || die "Target already exists: $name"
        done
        if [[ -e /etc/smart-wash-pro || -L /etc/smart-wash-pro ]]; then
            [[ -d /etc/smart-wash-pro && ! -L /etc/smart-wash-pro &&
                $(stat -c '%u:%g:%a' /etc/smart-wash-pro) == 0:0:700 ]] || die 'Unsafe credential directory.'
            if [[ -e "$key" || -L "$key" ]]; then validate_key || die 'Unsafe retained credential.'; fi
        else
            install -d -o root -g root -m 0700 /etc/smart-wash-pro
        fi
    fi
fi

maintenance_started=1
mark "$maintenance"
prepare_fences
start_guardian
no_pending || die 'A shutdown or backup job appeared while acquiring the shared lock.'
if [[ $mode != deploy ]]; then
    if [[ $mode == rollback ]]; then
        check_idle
        mark "$dirty"
    fi
    if [[ -e "$dirty" ]]; then restore; fi
    finish_maintenance
    maintenance_started=0
    printf 'Recovery complete. A valid root-owned credential remains private for redeployment.\n'
    exit 0
fi

check_idle
since=$(date '+%Y-%m-%d %H:%M:%S')
mark "$dirty"
mark "$replacement"
/usr/bin/sync
systemctl stop "$kiosk" "$backend"
no_shutdown
apply_project new
for i in "${!system_files[@]}"; do
    install_root_file "$run/new/${system_sources[i]}" "${system_files[i]}"
    root_file "${system_files[i]}" 644
    trusted_path "${system_files[i]}"
done
provision_key
systemd-analyze verify --man=no "$backend" "$kiosk" "$handoff"
systemctl daemon-reload
/usr/bin/sync
unlink "$replacement"
systemctl start "$backend"
wait_backend
[[ $(systemctl show -p User --value "$backend") == admin &&
   $(systemctl show -p NoNewPrivileges --value "$backend") == yes ]]
subject=$(read_subject "$(systemctl show -p MainPID --value "$backend")")
allowed=0
for _ in {1..15}; do
    if authorize "$subject" "$handoff" start; then
        allowed=1
        break
    else
        probe_status=$?
        [[ $probe_status == 1 || $probe_status == 2 ]] || die 'Polkit PIDFD inspection failed.'
    fi
    sleep 1
done
((allowed)) || die 'Polkit did not authorize the exact backend handoff action.'
must_deny "$ordinary_subject" "$handoff" start
must_deny "$subject" poweroff.target start
must_deny "$subject" "$backend" restart
must_deny "$subject" "$handoff" stop
printf 'Live Polkit checks: backend scoped start allowed; 4 out-of-scope requests denied.\n'

systemctl start "$kiosk"
kiosk_running || die 'Kiosk exited immediately after start.'
code=$(curl --noproxy '*' -sS -o /dev/null -w '%{http_code}' --max-time 4 -X POST \
    -H 'Origin: http://127.0.0.1:8080' -H 'Sec-Fetch-Site: same-origin' -H 'X-Bravion-Shutdown-Intent: kiosk' \
    http://127.0.0.1:8080/api/v1/system/shutdown/access)
[[ $code == 403 ]]
wait_kiosk_readiness || die 'Kiosk did not reach authenticated readiness.'
kiosk_running || die 'Kiosk exited after the authenticated readiness probe.'
printf 'Production kiosk access probe HTTP 200; ordinary request HTTP 403.\n'
http /touchscreen/ >/dev/null
http /api/v1/simulation/programs >/dev/null
http /api/v1/simulation/custom-wash/limits >/dev/null
check_idle
check_db
check_backups
no_pending

journalctl -u "$backend" -u "$kiosk" --since "$since" -q -o cat --no-pager >"$run/browser-service.log"
main_pid=$(systemctl show -p MainPID --value "$kiosk")
/usr/bin/python3 -I - "$run/browser-service.log" "$main_pid" <<'PY'
import os
import re
from pathlib import Path
import sys
log_file, main_pid = sys.argv[1:3]
# Optional overrides exist only for isolated fixtures; production uses the defaults.
defaults = ['/proc', '/sys/fs/cgroup', '/etc/smart-wash-pro/shutdown.key',
            '/home/admin/projects/smart-wash-pro/scripts/start_shutdown_kiosk.py']
proc_root, cgroup_root, key_file, launcher_script = map(Path, sys.argv[3:7] + defaults[len(sys.argv[3:7]):])
BROWSER = '/usr/lib/chromium/chromium'
PAGE = b'http://127.0.0.1:8080/touchscreen/'
key = key_file.read_bytes().strip()
proof = re.compile(rb'\b[0-9]{1,12}\.[0-9a-f]{32}\.[0-9a-f]{64}\b')
log = Path(log_file).read_bytes()
assert key and key not in log and not proof.search(log)
assert not re.search(rb'"POST /api/v1/system/shutdown(?:\?| )', log), 'Shutdown action appeared in the journal'
main = proc_root / str(int(main_pid))
group, = [line.removeprefix('0::') for line in (main / 'cgroup').read_text().splitlines()
          if line.startswith('0::')]
assert group.startswith('/system.slice/') or re.fullmatch(r'/user.slice/user-[0-9]+.slice/session-[a-z0-9]+.scope', group)
procs = (cgroup_root / group.lstrip('/') / 'cgroup.procs').read_text().split()
assert main_pid in procs

def argv(raw):
    fields = [field for field in raw.split(b'\0') if field]
    # Chromium rewrites its process title into one space-joined field, so exact
    # NUL-separated tokens are not available for the browser or its children.
    if len(fields) == 1 and b' ' in fields[0]:
        fields = fields[0].split(b' ')
    return fields

def descriptors(pid):
    found = {}
    for entry in (proc_root / pid / 'fd').iterdir():
        try:
            found[entry.name] = os.readlink(entry)
        except FileNotFoundError:
            continue
    return found

browsers = []
for pid in procs:
    try:
        raw = (proc_root / pid / 'cmdline').read_bytes()
    except FileNotFoundError:
        continue
    assert key not in raw and not proof.search(raw) and b'--remote-debugging-port' not in raw, pid
    fields = argv(raw)
    if b'--remote-debugging-pipe' in fields and not any(field.startswith(b'--type=') for field in fields):
        browsers.append((pid, fields))
assert len(browsers) == 1, len(browsers)
browser, fields = browsers[0]
assert fields.count(PAGE) == 1, 'Expected one kiosk page argument'
# Identify the enrolled browser independently of its command line.
assert os.readlink(proc_root / browser / 'exe') == BROWSER, 'Unexpected browser executable'
status = (proc_root / browser / 'status').read_text()
launcher = re.search(r'^PPid:\s+([0-9]+)$', status, re.MULTILINE)[1]
assert launcher in procs, 'Browser parent is outside the kiosk cgroup'
# Cage and dbus-run-session also carry the launcher path in argv; require the Python process itself.
assert (re.fullmatch(r'/usr/bin/python3(\.[0-9]+)?', os.readlink(proc_root / launcher / 'exe'))
        and str(launcher_script).encode() in (proc_root / launcher / 'cmdline').read_bytes().split(b'\0')), \
    'Browser parent is not the reviewed launcher'
pipes = descriptors(browser)
command, result = pipes.get('3', ''), pipes.get('4', '')
assert re.fullmatch(r'pipe:\[[0-9]+\]', command) and re.fullmatch(r'pipe:\[[0-9]+\]', result) and command != result, \
    'Browser fd 3/4 are not two anonymous pipes'
held = set(descriptors(launcher).values())
assert command in held and result in held, 'Launcher does not hold the browser pipe peers'
print(f'Kiosk anonymous pipe verified: browser {browser} (exe {BROWSER}) enrolled by launcher {launcher}; '
      'clean current browser argv/service logs verified.')
PY
verify_project new
for name in "${system_files[@]}"; do sha256sum -- "$name"; done
systemctl is-active "$backend" "$kiosk" bravion-backup-daily.timer bravion-backup-weekly.timer
finish_maintenance
maintenance_started=0
printf 'PASS: deployment and non-poweroff machine checks. Owner UI check: open the Power dialog, then press Cancel only.\n'
