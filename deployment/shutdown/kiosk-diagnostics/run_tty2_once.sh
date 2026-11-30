#!/usr/bin/env bash
# Root-owned one-shot diagnostic driver. Never installs an application unit or rule.
set -Eeuo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
root=/var/tmp/bravion-tty2-events-Hw3eNu
kiosk=smart-wash-kiosk.service
diag=bravion-tty2-events-diagnostic.service
proxy=bravion-tty2-events-proxy.service
watch=bravion-tty2-events-restore
check=bravion-tty2-events-isolation-check.service
ident=bravion-tty2-events-probe

# Separate statements: set -e ignores a failure on the left side of &&.
((EUID == 0)) || exit 1
[[ $(readlink -f -- "$0") == "$root/run_tty2_once.sh" ]]
[[ $(stat -c '%u:%a' "$root") == 0:755 && $(stat -c '%u:%a' "$0") == 0:700 ]]
exec 9>"$root/operations.lock"

# Read-only application and backup gate. Any failure aborts before the kiosk is touched.
app_preflight() {
    local api=http://127.0.0.1:8080/api/v1 margin=1800 now next timer
    curl --noproxy '*' -fsS --max-time 4 "$api/health" | /usr/bin/python3 -I -S -c '
import json, sys
assert json.load(sys.stdin)["status"] == "healthy"' || { printf 'Preflight: backend not healthy.\n' >&2; return 1; }
    curl --noproxy '*' -fsS --max-time 4 "$api/hardware/status" | /usr/bin/python3 -I -S -c '
import json, sys
s = json.load(sys.stdin)
assert s["mode"] == "simulation" and s["hardware_connected"] is False' ||
        { printf 'Preflight: hardware is not simulation-only.\n' >&2; return 1; }
    curl --noproxy '*' -fsS --max-time 4 "$api/simulation/status" | /usr/bin/python3 -I -S -c '
import json, sys
s = json.load(sys.stdin)
assert s["cycle"]["state"] == "idle" and s["session_id"] is None' ||
        { printf 'Preflight: simulator is not idle or a session exists.\n' >&2; return 1; }
    curl --noproxy '*' -fsS --max-time 4 "$api/simulation/persistence" | /usr/bin/python3 -I -S -c '
import json, sys
p = json.load(sys.stdin)
zero = ("pending_events", "pending_terminal_outcomes", "failed_writes", "failed_events", "dropped_events",
        "capture_failures", "unconfirmed_terminal_outcomes")
assert all(p[name] == 0 for name in zero) and p["degraded"] is False and p["retrying"] is False' ||
        { printf 'Preflight: persistence queue is not drained and healthy.\n' >&2; return 1; }
    if [[ -n $(systemctl list-units --no-legend --plain --state=active,activating,deactivating 'bravion-backup@*') ]]; then
        printf 'Preflight: a backup job is running.\n' >&2
        return 1
    fi
    now=$(date +%s)
    for timer in bravion-backup-daily.timer bravion-backup-weekly.timer; do
        systemctl is-active --quiet "$timer" || { printf 'Preflight: %s is not active.\n' "$timer" >&2; return 1; }
        next=$(date -d "$(systemctl show -p NextElapseUSecRealtime --value "$timer")" +%s) ||
            { printf 'Preflight: %s has no parseable next elapse.\n' "$timer" >&2; return 1; }
        ((next - now > margin)) || { printf 'Preflight: %s fires within 30 minutes.\n' "$timer" >&2; return 1; }
    done
    printf 'Application, persistence and backup-window preflight passed.\n'
}

restore() {
    flock 9
    [[ ! -e "$root/restored" ]] || return 0
    [[ -f "$root/stop-requested" ]] || return 0
    if [[ $(systemctl show -p LoadState --value "$diag") != not-found ]]; then
        systemctl stop "$diag" || :
    fi
    local session props pid cwd count=0
    local -a candidates=()
    pid=$(systemctl show -p MainPID --value "$kiosk")
    cwd=$(cat "/proc/$pid/cgroup" 2>/dev/null || :)
    while read -r session _; do
        [[ $session =~ ^[a-zA-Z0-9]+$ ]] || continue
        grep -Fxq -- "$session" "$root/sessions-before" && continue
        [[ $cwd != *"/session-$session.scope" ]] || continue
        props=$(loginctl show-session "$session" -p TTY -p Seat -p User -p Service -p Type 2>/dev/null) || continue
        if grep -Fxq 'TTY=tty2' <<<"$props" && grep -Fxq 'Seat=seat0' <<<"$props" &&
            grep -Fxq "User=$(id -u admin)" <<<"$props" && grep -Fxq 'Service=smart-wash-kiosk' <<<"$props" &&
            grep -Fxq 'Type=wayland' <<<"$props"; then
            candidates+=("$session")
        fi
    done < <(loginctl list-sessions --no-legend)
    if (("${#candidates[@]}" == 1)); then
        loginctl terminate-session "${candidates[0]}" || :
        printf 'Diagnostic PAM session cleanup requested.\n'
    elif (("${#candidates[@]}" > 1)); then
        printf 'Diagnostic PAM session identity is ambiguous. No session termination issued.\n' >&2
        count=1
    fi
    systemctl stop "$proxy" || :
    if [[ $(systemctl show -p Result --value "$kiosk") == start-limit-hit ]]; then
        systemctl reset-failed "$kiosk" || return 1
        printf 'Original kiosk start-limit cleared.\n'
    fi
    systemctl start "$kiosk" || return 1
    for _ in {1..4}; do
        systemctl is-active --quiet "$kiosk" || return 1
        pid=$(systemctl show -p MainPID --value "$kiosk") || return 1
        ((pid > 1)) || return 1
        sleep 1
    done
    curl --noproxy '*' -fsS --max-time 3 -o /dev/null http://127.0.0.1:8080/touchscreen/ || return 1
    ((count == 0)) || return 1
    : >"$root/restored"
    printf 'Original kiosk restored and stable.\n'
}

if [[ ${1:-} == restore ]]; then
    restore
    exit
fi
mode=${1:-}
[[ ( $mode == run || $mode == validate ) && ! -e "$root/stop-requested" && ! -e "$root/restored" ]]
[[ $mode == validate || -f "$root/isolation-verified" ]]
app_preflight
systemctl is-active --quiet "$kiosk"
[[ $(systemctl show -p NRestarts --value "$kiosk") == 0 ]]
[[ $(cat /sys/class/tty/tty0/active) == tty2 ]]
[[ -z $(systemctl list-jobs --no-legend --plain) ]]
[[ $(systemctl show -p LoadState --value smart-wash-pro-poweroff.service) == not-found ]]
[[ ! -e /etc/polkit-1/rules.d/49-smart-wash-pro-poweroff.rules && ! -e /run/bravion-poweroff/inhibit ]]
for unit in "$diag" "$proxy" "$check" "$watch.service" "$watch.timer"; do
    [[ $(systemctl show -p LoadState --value "$unit") == not-found ]]
done
# Claim the single attempt only after every read-only precondition passed, so a
# failed preflight does not consume the staged run root.
if [[ $mode == run ]]; then
    (set -o noclobber; : >"$root/attempt-claimed")
fi
loginctl list-sessions --no-legend | awk '{print $1}' >"$root/sessions-before"

cleanup() {
    local status=$?
    trap - EXIT
    if [[ -f "$root/stop-requested" ]]; then
        systemctl start "$watch.service" || /usr/bin/bash "$0" restore || :
        if [[ -e "$root/restored" ]]; then systemctl stop "$watch.timer" || :; fi
    elif systemctl is-active --quiet "$watch.timer"; then
        systemctl stop "$watch.timer" || :
        if systemctl is-active --quiet "$proxy"; then systemctl stop "$proxy" || :; fi
    else
        if systemctl is-active --quiet "$proxy"; then systemctl stop "$proxy" || :; fi
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

address="unix:path=$root/bridge/logind-bus"
login=org.freedesktop.login1
manager=/org/freedesktop/login1
session_path=/org/freedesktop/login1/session
seat_path=/org/freedesktop/login1/seat
calls=(
    "--call=$login=$login.Manager.GetSession@$manager"
    "--call=$login=$login.Manager.GetSessionByPID@$manager"
    "--call=$login=$login.Manager.GetSeat@$manager"
    "--call=$login=org.freedesktop.DBus.Properties.Get@$session_path/*"
    "--call=$login=org.freedesktop.DBus.Properties.GetAll@$session_path/*"
    "--call=$login=org.freedesktop.DBus.Properties.Get@$seat_path/*"
    "--broadcast=$login=org.freedesktop.DBus.Properties.PropertiesChanged@$session_path/*"
    "--broadcast=$login=org.freedesktop.DBus.Properties.PropertiesChanged@$seat_path/*"
)
for method in Activate TakeControl ReleaseControl TakeDevice ReleaseDevice PauseDeviceComplete; do
    calls+=("--call=$login=$login.Session.$method@$session_path/*")
done
for event in PauseDevice ResumeDevice; do
    calls+=("--broadcast=$login=$login.Session.$event@$session_path/*")
done
if [[ -S "$root/bridge/logind-bus" && ! -L "$root/bridge/logind-bus" ]]; then
    /usr/sbin/runuser -u admin -- unlink "$root/bridge/logind-bus"
fi
systemd-run --quiet --collect --unit="$proxy" -p User=admin -p NoNewPrivileges=yes -p Restart=no \
    "$root/xdg-dbus-proxy" unix:path=/run/dbus/system_bus_socket "$root/bridge/logind-bus" --filter "${calls[@]}"
for _ in {1..16}; do [[ -S "$root/bridge/logind-bus" ]] && break; sleep .15; done
[[ -S "$root/bridge/logind-bus" ]]
as_admin() { /usr/sbin/runuser -u admin -- "$@"; }
prod_id=$(loginctl list-sessions --no-legend | awk -v pid="$(systemctl show -p MainPID --value "$kiosk")" '$5==pid {print $1}')
[[ $prod_id =~ ^[a-zA-Z0-9]+$ ]]
as_admin busctl --address="$address" --timeout=3s call "$login" "$manager" "$login.Manager" GetSession s "$prod_id" >/dev/null
if as_admin busctl --address="$address" --timeout=3s call "$login" "$manager" "$login.Manager" CanPowerOff >/dev/null 2>&1; then exit 10; fi
owner=$(as_admin busctl --address="$address" --timeout=3s call org.freedesktop.DBus /org/freedesktop/DBus \
    org.freedesktop.DBus GetNameOwner s "$login" | tr -d '"' | awk '{print $2}')
[[ $owner =~ ^:[0-9]+\.[0-9]+$ ]]
if as_admin busctl --address="$address" --timeout=3s call "$owner" "$manager" "$login.Manager" CanPowerOff >/dev/null 2>&1; then exit 10; fi
for name in org.freedesktop.systemd1 org.freedesktop.PolicyKit1; do
    if as_admin busctl --address="$address" --timeout=3s call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus GetNameOwner s "$name" >/dev/null 2>&1; then exit 11; fi
done
printf 'Filtered seat bus verified; systemd, Polkit and login1 power inspection denied.\n'

isolation=(
    -p PrivateNetwork=yes -p NoNewPrivileges=yes -p LimitCORE=0 -p UMask=0077
    -p "LoadCredential=shutdown-key:$root/private/shutdown.key"
    -p 'InaccessiblePaths=-/run/dbus/system_bus_socket -/run/systemd/private -/run/systemd/io.systemd.Login -/etc/smart-wash-pro -/run/credentials/smart-wash-pro.service -/run/credentials/smart-wash-kiosk.service'
)
if [[ $mode == validate ]]; then
    code=$(cat <<'PY'
import os, socket, subprocess
from pathlib import Path
assert os.geteuid() != 0 and os.environ.get('XDG_SESSION_ID')
assert len(bytes.fromhex((Path(os.environ['CREDENTIALS_DIRECTORY'])/'shutdown-key').read_text().strip()))==32
try:
    Path('/etc/smart-wash-pro/shutdown.key').stat()
except (PermissionError, FileNotFoundError):
    pass
else:
    raise SystemExit('Production credential path is exposed')
for address in ('/run/dbus/system_bus_socket','/run/systemd/private','/run/systemd/io.systemd.Login'):
    with socket.socket(socket.AF_UNIX) as gate:
        assert gate.connect_ex(address) != 0
with socket.socket(socket.AF_INET) as gate:
    assert gate.connect_ex(('127.0.0.1', 8080)) != 0
subprocess.run(['/usr/bin/busctl','--address='+os.environ['DBUS_SYSTEM_BUS_ADDRESS'],'--timeout=3s',
                'call','org.freedesktop.login1','/org/freedesktop/login1','org.freedesktop.login1.Manager',
                'GetSession','s',os.environ['XDG_SESSION_ID']],check=True,capture_output=True)
print('PAM, synthetic credential and private network isolation verified; no TTY taken.',flush=True)
PY
)
    systemd-run --quiet --wait --collect --unit="$check" \
        -p User=admin -p Type=exec -p PAMName=smart-wash-kiosk -p StandardInput=null -p Restart=no \
        -p TimeoutStartSec=4s -p RuntimeMaxSec=8s -p TimeoutStopSec=1s -p 'ExecStartPost=+/usr/bin/true' \
        "${isolation[@]}" --setenv="DBUS_SYSTEM_BUS_ADDRESS=$address" --setenv=XDG_SESSION_TYPE=wayland \
        /usr/bin/python3 -I -S -c "$code"
    : >"$root/isolation-verified"
    printf 'Sandbox rehearsal passed before any production kiosk stop.\n'
    exit 0
fi

systemd-run --quiet --collect --on-active=29s --timer-property=AccuracySec=100ms --unit="$watch" \
    -p Type=oneshot -p TimeoutStartSec=18s \
    /usr/bin/bash "$root/run_tty2_once.sh" restore
systemctl is-active --quiet "$watch.timer"
[[ $(systemctl show -p Unit --value "$watch.timer") == "$watch.service" ]]
next=$(systemctl show -p NextElapseUSecMonotonic --value "$watch.timer")
[[ -n $next && $next != 0 && $next != n/a ]]
systemctl show -p ExecStart --value "$watch.service" | grep -Fq "$root/run_tty2_once.sh restore"
printf 'Independent restoration watchdog armed and verified.\n'

# Re-check immediately before the only production-affecting step. A failure here
# exits through cleanup, which stops the unused watchdog and proxy; the kiosk is untouched.
app_preflight
[[ $(systemctl show -p NRestarts --value "$kiosk") == 0 && $(cat /sys/class/tty/tty0/active) == tty2 ]]
(set -o noclobber; : >"$root/stop-requested")
timeout 4s systemctl stop "$kiosk"
[[ $(systemctl show -p ActiveState --value "$kiosk") == inactive ]]
since=$(date '+%Y-%m-%d %H:%M:%S')
started_ns=$(date +%s%N)
set +e
systemd-run --wait --collect --unit="$diag" \
    -p User=admin -p Type=simple -p PAMName=smart-wash-kiosk -p Restart=no -p SyslogIdentifier="$ident" \
    -p TimeoutStartSec=4s -p RuntimeMaxSec=20s -p TimeoutStopSec=1s \
    -p StandardInput=tty-fail -p StandardOutput=journal -p StandardError=journal \
    -p TTYPath=/dev/tty2 -p TTYReset=yes -p TTYVHangup=yes \
    -p TTYVTDisallocate=yes -p UtmpIdentifier=tty2 -p UtmpMode=user \
    -p 'ExecStartPre=+/usr/bin/chvt 2' \
    "${isolation[@]}" \
    --setenv="DBUS_SYSTEM_BUS_ADDRESS=$address" --setenv=XDG_SESSION_TYPE=wayland --setenv=LIBSEAT_BACKEND=logind \
    /usr/bin/python3 -I -B "$root/kiosk_startup_probe.py" --candidate "$root/candidate" --work "$root/bridge/test" --tty2
result=$?
set -e
elapsed_ms=$(( ($(date +%s%N) - started_ns) / 1000000 ))
printf 'One diagnostic job completed with status %s in %s ms.\n' "$result" "$elapsed_ms"
# Stage records are fsynced to a private file by each process, so they survive a
# RuntimeMaxSec kill. Read them back through the probe's allowlist as the fixture user.
events="$root/bridge/test/events.jsonl"
if [[ -f $events && ! -L $events ]]; then
    as_admin /usr/bin/python3 -I -B "$root/kiosk_startup_probe.py" --summarize "$events" || :
else
    printf 'No diagnostic event file was created.\n'
fi
journalctl -q -t "$ident" --since "$since" -o cat --no-pager | grep '^BRAVION_PROBE ' || :
exit "$result"
