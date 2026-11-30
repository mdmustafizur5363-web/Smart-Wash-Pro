#!/usr/bin/env bash
# Read-only snapshot for the physical shutdown acceptance. Usage: physical_snapshot.sh pre|post
# "pre" records the current boot and gates the test; "post" compares the new boot with the recorded one.
set -u
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
phase=${1:?pre or post}
rc=/home/admin/bravion-shutdown-rc.YRBc3g
ev=$rc/evidence/physical-acceptance
api=http://127.0.0.1:8080/api/v1
umask 077
mkdir -p "$ev"
pass=0 fail=0
ok() { printf 'PASS %s\n' "$1"; pass=$((pass + 1)); }
bad() { printf 'FAIL %s\n' "$1"; fail=$((fail + 1)); }
chk() { if eval "$2" >/dev/null 2>&1; then ok "$1"; else bad "$1"; fi; }
boot=$(cat /proc/sys/kernel/random/boot_id)
printf '== physical acceptance %s snapshot %s boot=%s uptime=%ss\n' "$phase" "$(date -u +%FT%TZ)" "$boot" "$(cut -d. -f1 /proc/uptime)"

if [[ $phase == pre ]]; then
    [[ ! -e $ev/pre-boot-id ]] || { echo "A pre snapshot already exists; inspect it instead of overwriting."; exit 1; }
    printf '%s\n' "$boot" >"$ev/pre-boot-id"
    date -u +%s >"$ev/pre-time"
    journalctl -n 0 --show-cursor -q --no-pager | sed -n 's/^-- cursor: //p' >"$ev/pre-journal-cursor"
else
    [[ -f $ev/pre-boot-id ]] || { echo "No pre snapshot recorded."; exit 1; }
    chk "new boot ID (machine actually rebooted)" "[[ \$(cat $ev/pre-boot-id) != $boot ]]"
    prev=$(journalctl --list-boots --no-pager -q | awk -v id="$(cat "$ev/pre-boot-id" | tr -d -)" '$2 == id {print $1}')
    if [[ -n $prev ]]; then
        echo "-- previous boot ($prev): handoff and shutdown sequence"
        journalctl -b "$prev" -q -o short-iso --no-pager -u smart-wash-pro-poweroff.service -u smart-wash-pro.service \
            --since "@$(cat "$ev/pre-time")" | grep -E 'poweroff|handoff|POST /api/v1/system/shutdown|Started|Stopped|Failed' | grep -v 'shutdown/access' | tail -20
        chk "exactly one handoff invocation in previous boot" "[[ \$(journalctl -b $prev -q -o cat --no-pager -u smart-wash-pro-poweroff.service --since @\$(cat $ev/pre-time) | grep -c 'Started smart-wash-pro-poweroff.service') -le 1 ]] && [[ \$(journalctl -b $prev -q -o cat --no-pager --since @\$(cat $ev/pre-time) | grep -c 'Starting smart-wash-pro-poweroff.service') == 1 ]]"
        chk "exactly one accepted shutdown action (HTTP 202)" "[[ \$(journalctl -b $prev -q -o cat --no-pager -u smart-wash-pro.service --since @\$(cat $ev/pre-time) | grep -cE '\"POST /api/v1/system/shutdown HTTP/1.1\" 202') == 1 ]]"
        # journald stops late in shutdown, so the final target may not be persisted; report, do not gate.
        if journalctl -b "$prev" -q -o cat --no-pager --since "@$(cat "$ev/pre-time")" | grep -q 'Reached target poweroff.target\|System Power Off'; then
            echo "INFO previous boot journal records poweroff.target"
        else
            echo "INFO poweroff.target not in persisted journal (normal if journald stopped first); rely on owner's halt observation"
        fi
        chk "orderly service stop recorded before poweroff" "journalctl -b $prev -q -o cat --no-pager --since @\$(cat $ev/pre-time) | grep -q 'Stopped smart-wash-pro.service'"
        chk "no handoff failure message in previous boot" "! journalctl -b $prev -q -o cat --no-pager --since @\$(cat $ev/pre-time) | grep -q 'BRAVION poweroff handoff failed'"
        chk "backup job did not run during the handoff" "! journalctl -b $prev -q -o cat --no-pager --since @\$(cat $ev/pre-time) -u 'bravion-backup@*' | grep -q Started"
    else
        echo "INFO previous boot journal unavailable (journal is volatile); use the live capture taken during the test"
    fi
fi

echo "-- application and machine state"
chk "no stale poweroff inhibit" "[[ ! -e /run/bravion-poweroff/inhibit && ! -L /run/bravion-poweroff/inhibit ]]"
chk "poweroff unit inactive, static, no job" "[[ \$(systemctl show -p ActiveState --value smart-wash-pro-poweroff.service) == inactive && \$(systemctl is-enabled smart-wash-pro-poweroff.service) == static && -z \$(systemctl list-jobs --no-legend --plain) ]]"
chk "backend active, admin, NoNewPrivileges" "systemctl is-active --quiet smart-wash-pro.service && [[ \$(systemctl show -p User --value smart-wash-pro.service) == admin && \$(systemctl show -p NoNewPrivileges --value smart-wash-pro.service) == yes ]]"
s=$(systemctl show -p ActiveState -p SubState -p Result -p MainPID -p NRestarts smart-wash-kiosk.service)
if grep -Fxq ActiveState=active <<<"$s" && grep -Fxq SubState=running <<<"$s" && grep -Fxq Result=success <<<"$s" &&
    grep -Eq '^MainPID=([2-9]|[1-9][0-9]+)$' <<<"$s" && grep -Fxq NRestarts=0 <<<"$s"; then ok "kiosk running, NRestarts 0"; else bad "kiosk running: $(paste -sd' ' <<<"$s")"; fi
chk "kiosk lifecycle Type=simple with chvt pre-start" "[[ \$(systemctl show -p Type --value smart-wash-kiosk.service) == simple ]] && systemctl show -p ExecStartPre --value smart-wash-kiosk.service | grep -q 'argv\[\]=/usr/bin/chvt 2'"
chk "tty2 foreground" "[[ \$(cat /sys/class/tty/tty0/active) == tty2 ]]"
chk "touchscreen HTTP 200" "[[ \$(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 4 http://127.0.0.1:8080/touchscreen/) == 200 ]]"
chk "kiosk authenticated access probe seen this boot" "journalctl -b -u smart-wash-pro.service -q -o cat --no-pager | grep -q 'shutdown/access HTTP/1.1\" 200'"
chk "ordinary access probe HTTP 403" "[[ \$(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 4 -X POST -H 'Origin: http://127.0.0.1:8080' -H 'Sec-Fetch-Site: same-origin' -H 'X-Bravion-Shutdown-Intent: kiosk' http://127.0.0.1:8080/api/v1/system/shutdown/access) == 403 ]]"
curl --noproxy '*' -fsS --max-time 4 "$api/simulation/status" >"$ev/$phase-status.json"
curl --noproxy '*' -fsS --max-time 4 "$api/simulation/persistence" >"$ev/$phase-persistence.json"
chk "simulation-only, idle, safe virtual outputs, queues drained" "python3 -I -S - $ev $phase <<'PY'
import json, sys, pathlib
d, phase = pathlib.Path(sys.argv[1]), sys.argv[2]
s = json.loads((d / f'{phase}-status.json').read_text()); p = json.loads((d / f'{phase}-persistence.json').read_text())
c = s['cycle']; r = c['readings']
assert s['mode'] == 'simulation' and s['hardware_connected'] is False
assert s['session_id'] is None and c['state'] == 'idle' and c['fault'] is None
assert not any(c['outputs'].values()) and not r['door_locked'] and r['spin_speed_rpm'] == 0 and r['water_level_percent'] == 0
assert p['accepting'] and not p['degraded'] and not p['retrying']
assert not any(p[k] for k in ('pending_events','pending_terminal_outcomes','failed_writes','failed_events','dropped_events','capture_failures','unconfirmed_terminal_outcomes'))
PY"
python3 -I -S - "$ev/$phase-counts" <<'PY' && ok "SQLite integrity ok, no FK violations" || bad "SQLite integrity"
import sqlite3, sys
from contextlib import closing
with closing(sqlite3.connect('file:/home/admin/projects/smart-wash-pro/data/smart_wash_pro.db?mode=ro', uri=True, timeout=5)) as db:
    assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
    assert db.execute('PRAGMA foreign_key_check').fetchall() == []
    counts = tuple(db.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ('washing_sessions', 'washing_session_events', 'washing_session_custom_wash'))
    open(sys.argv[1], 'w').write(' '.join(map(str, counts)) + '\n')
    print('counts', counts)
PY
if [[ $phase == post ]]; then
    chk "washing history preserved across shutdown" "cmp -s $ev/pre-counts $ev/post-counts"
fi
chk "backup card mounted with expected identity" "[[ \$(findmnt --mountpoint /mnt/bravion-backup -n -o SOURCE,UUID,FSTYPE) == '/dev/mmcblk0p1 bf4141c2-901d-437e-a1cb-2c71eb373228 ext4' ]]"
chk "protected registry hash e3899e15" "printf '%s  %s\n' e3899e157f6ef643fdba9db3e5dcdde3970b21b11bac12375b37ae46b9ffed3d /mnt/bravion-backup/system-config/protected-backups.json | sha256sum --check --status"
chk "retention dry-run" "systemctl show -p ExecStart --value bravion-backup@daily.service | grep -q -- '--retention dry-run'"
now=$(date +%s)
for t in bravion-backup-daily.timer bravion-backup-weekly.timer; do
    n=$(date -d "$(systemctl show -p NextElapseUSecRealtime --value $t)" +%s)
    if [[ $phase == pre ]]; then
        systemctl is-active --quiet $t && systemctl is-enabled --quiet $t && (( n - now >= 3600 )) \
            && ok "$t active+enabled, next in $(( (n - now) / 60 )) min (>= 60 min required for the test window)" || bad "$t window"
    else
        systemctl is-active --quiet $t && systemctl is-enabled --quiet $t && ok "$t active+enabled, next in $(( (n - now) / 60 )) min" || bad "$t"
    fi
done
chk "no backup job active" "for u in bravion-backup@daily.service bravion-backup@weekly.service bravion-backup@release.service; do s=\$(systemctl show -p ActiveState --value \$u); [[ \$s == inactive || \$s == failed ]] || exit 1; done"
chk "no failed units" "[[ -z \$(systemctl --failed --no-legend --plain) ]]"
chk "credential directory root:root 0700, key unreadable by admin" "[[ \$(stat -c '%u:%g:%a' /etc/smart-wash-pro) == 0:0:700 ]] && ! test -r /etc/smart-wash-pro/shutdown.key"
chk "no proof pattern in this boot's backend/kiosk journal" "! journalctl -b -u smart-wash-pro.service -u smart-wash-kiosk.service -q -o cat --no-pager | grep -Eq '[0-9]{1,12}\.[0-9a-f]{32}\.[0-9a-f]{64}'"
printf '== SUMMARY %s pass=%s fail=%s\n' "$phase" "$pass" "$fail"
((fail == 0))
