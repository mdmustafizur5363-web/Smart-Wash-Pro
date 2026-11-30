#!/usr/bin/env bash
# Root-only staging for one tty2 event-log diagnostic. Installs files under a new
# /var/tmp run root only. Never stops or starts a service, installs a unit or rule,
# or reads the production credential's contents.
set -Eeuo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C

src=/home/admin/bravion-probe-dev.ecAc2D
cand=/home/admin/smart-wash-pro-backups/bravion-shutdown-candidate.20261129T235058Z.FD3M/tree/scripts
proxy=/home/admin/smart-wash-pro-backups/bravion-tty2-probe.2h1oKm/proxy/usr/bin/xdg-dbus-proxy
root=/var/tmp/bravion-tty2-events-Hw3eNu

die() { printf 'STAGING ABORTED: %s\n' "$1" >&2; exit 1; }
((EUID == 0)) || die "run with sudo"
[[ ! -e $root && ! -L $root ]] || die "run root already exists; do not reuse it"

# Install first, then verify the root-owned destination so a later source change cannot matter.
put() {  # mode source destination expected-sha256
    [[ -f $2 && ! -L $2 ]] || die "missing source $2"
    install -o root -g root -m "$1" -T -- "$2" "$3"
    [[ $(sha256sum <"$3" | cut -d' ' -f1) == "$4" ]] || die "hash mismatch for $3"
    printf 'verified %s %s\n' "$1" "$3"
}

install -d -o root -g root -m 0755 "$root"
trap 'status=$?; ((status == 0)) || printf "Partial run root left for review: %s\n" "$root" >&2' EXIT
put 0700 "$src/run_tty2_once.sh" "$root/run_tty2_once.sh" \
    b563b4e33e1a3a4b388e70a245d43fada261b35eed0477101500d8003be2fcd7
put 0644 "$src/kiosk_startup_probe.py" "$root/kiosk_startup_probe.py" \
    298d9d44d33d8857f5519e8683def0c8a8e7f186bf6a34b7f9b053a356bfd869
put 0755 "$proxy" "$root/xdg-dbus-proxy" \
    eaa339e0e851dd37ad5370dd93c6db1f5acb2168a8f8a96e91ec30d175f4090b
install -d -o root -g root -m 0755 "$root/candidate" "$root/candidate/scripts"
put 0644 "$cand/start_shutdown_kiosk.py" "$root/candidate/scripts/start_shutdown_kiosk.py" \
    f39b3f0ea26a6b72fdbf0807dea796d3d8a73fe9654e218b0451e9bba6ffe76a
put 0644 "$cand/shutdown_credential.py" "$root/candidate/scripts/shutdown_credential.py" \
    c06fc97a0080088a938f53754c214f878bd2d27865f38f1a4d9520e9548b1f9d

# The probe creates bridge/test itself, so only the parent is created here.
install -d -o admin -g admin -m 0700 "$root/bridge"

# Fresh synthetic key. It is never printed and must not equal any production credential.
install -d -o root -g root -m 0700 "$root/private"
key=$root/private/shutdown.key
(set -o noclobber; /usr/bin/python3 -I -S -c 'import secrets; print(secrets.token_hex(32))' >"$key")
chmod 0600 "$key"
[[ $(tr -d '\n' <"$key" | wc -c) == 64 ]] && tr -d '\n' <"$key" | grep -Eqx '[0-9a-f]{64}' \
    || die "synthetic key has an unexpected format"
if [[ -e /etc/smart-wash-pro/shutdown.key ]]; then
    ! cmp -s -- "$key" /etc/smart-wash-pro/shutdown.key || die "synthetic key equals the production key"
    printf 'synthetic key differs from the existing production credential (contents not read out)\n'
else
    printf 'no production credential present\n'
fi

# Record what was staged (paths, owners, modes, hashes; never the key's contents or hash).
# The manifest is built in memory first: redirecting into $root before find runs
# would make the manifest list itself. private/ and the manifest are excluded.
manifest=$(
    cd "$root"
    find . \( -path ./private -o -path ./STAGED.sha256 \) -prune -o -type f -print0 |
        LC_ALL=C sort -z | xargs -0 sha256sum
)
(set -o noclobber; printf '%s\n' "$manifest" >"$root/STAGED.sha256")
chmod 0400 "$root/STAGED.sha256"
(cd "$root" && sha256sum --quiet --strict -c STAGED.sha256) || die "staged manifest does not verify"
! grep -Eq '  \./(STAGED\.sha256|private/)' "$root/STAGED.sha256" || die "manifest lists itself or private files"
find "$root" -printf '%M %u:%g %p\n' | LC_ALL=C sort -k3

# Read-only pre-flight. A failure here leaves the staged root for review; nothing else changes.
printf '\n== pre-flight\n'
ok=1
check() { if eval "$2"; then printf 'PASS %s\n' "$1"; else printf 'FAIL %s\n' "$1"; ok=0; fi; }
status=$(curl --noproxy '*' -fsS --max-time 4 http://127.0.0.1:8080/api/v1/simulation/status || :)
persist=$(curl --noproxy '*' -fsS --max-time 4 http://127.0.0.1:8080/api/v1/simulation/persistence || :)
check "backend healthy" "curl --noproxy '*' -fsS --max-time 4 http://127.0.0.1:8080/api/v1/health | grep -q '\"healthy\"'"
check "hardware simulation only" "curl --noproxy '*' -fsS --max-time 4 http://127.0.0.1:8080/api/v1/hardware/status | grep -q '\"hardware_connected\":false'"
check "simulator idle, no session" "grep -q '\"state\":\"idle\"' <<<\"\$status\" && grep -q '\"session_id\":null' <<<\"\$status\""
check "persistence queue empty" "grep -q '\"pending_events\":0' <<<\"\$persist\" && grep -q '\"degraded\":false' <<<\"\$persist\""
check "kiosk active, no restarts" "systemctl is-active --quiet smart-wash-kiosk.service && [[ \$(systemctl show -p NRestarts --value smart-wash-kiosk.service) == 0 ]]"
check "tty2 foreground" "[[ \$(cat /sys/class/tty/tty0/active) == tty2 ]]"
check "no pending systemd jobs" "[[ -z \$(systemctl list-jobs --no-legend --plain) ]]"
check "no backup job running" "! systemctl is-active --quiet 'bravion-backup@daily.service' && ! systemctl is-active --quiet 'bravion-backup@weekly.service'"
check "poweroff unit absent" "[[ \$(systemctl show -p LoadState --value smart-wash-pro-poweroff.service) == not-found ]]"
check "shutdown Polkit rule absent" "[[ ! -e /etc/polkit-1/rules.d/49-smart-wash-pro-poweroff.rules && ! -e /run/bravion-poweroff/inhibit ]]"
printf 'next backup timers (must be >30 min away at run time):\n'
systemctl list-timers --no-legend bravion-backup-daily.timer bravion-backup-weekly.timer | awk '{print "  " $1, $2, $3, $4, $NF}'
((ok)) && printf '\nSTAGING COMPLETE. Nothing was stopped or started.\n' || die "pre-flight failed; do not run validate"
