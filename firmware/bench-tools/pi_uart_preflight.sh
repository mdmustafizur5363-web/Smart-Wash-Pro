#!/usr/bin/env bash
# Read USB/sysfs, device permissions and production health. Never opens a tty.
set -euo pipefail
shopt -s nullglob

if [[ $# -gt 1 || ( $# -eq 1 && $1 != --attached ) ]]; then
    printf 'Usage: %s [--attached]\n' "$0" >&2
    exit 2
fi
mode=${1:-baseline}
failed=0
bridges=0
verified_links=0
usb_driver_registered=no
printf 'Observed UTC: %s\n' "$(date -u +%FT%TZ)"
printf 'Host: %s\n' "$(hostname)"
printf 'USB sysfs baseline (bus ID, VID, PID):\n'
for device in /sys/bus/usb/devices/*; do
    [[ -r $device/idVendor && -r $device/idProduct ]] || continue
    read -r vid <"$device/idVendor"
    read -r pid <"$device/idProduct"
    printf '  %s %s:%s\n' "${device##*/}" "$vid" "$pid"
    if [[ $vid:$pid == 10c4:ea60 ]]; then
        bridges=$((bridges + 1))
    fi
done
printf 'CP210x 10c4:ea60 bridges: %s\n' "$bridges"
if [[ -d /sys/bus/usb-serial/drivers/cp210x ]]; then
    usb_driver_registered=yes
fi
printf 'CP210x driver registered: %s\n' "$usb_driver_registered"
module_info=$(command -v modinfo || true)
if [[ -z $module_info && -x /usr/sbin/modinfo ]]; then
    module_info=/usr/sbin/modinfo
fi
if [[ -n $module_info ]] && driver_file=$("$module_info" -F filename cp210x 2>/dev/null); then
    printf 'CP210x driver available: %s\n' "$driver_file"
elif [[ $usb_driver_registered == no ]]; then
    printf 'CP210x driver availability could not be established.\n'
    failed=1
fi

printf 'Effective groups: %s\n' "$(id -Gn)"
printf 'Stable serial-by-id links (identifier redacted):\n'
links=(/dev/serial/by-id/*)
if [[ ${#links[@]} -eq 0 ]]; then
    printf '  none\n'
fi
for link in "${links[@]}"; do
    [[ -L $link ]] || continue
    target=$(readlink -f -- "$link") || continue
    tag=$(printf '%s' "${link##*/}" | sha256sum)
    printf '  tag=%s -> %s\n' "${tag:0:16}" "$target"
    [[ $target =~ ^/dev/ttyUSB[0-9]+$ && -c $target ]] || continue
    uart_sysfs=$(readlink -f "/sys/class/tty/${target##*/}/device") || continue
    usb=$uart_sysfs
    for _ in 1 2 3 4 5 6; do
        if [[ -r $usb/idVendor && -r $usb/idProduct ]]; then
            break
        fi
        usb=${usb%/*}
    done
    [[ -r $usb/idVendor && -r $usb/idProduct ]] || continue
    read -r vid <"$usb/idVendor"
    read -r pid <"$usb/idProduct"
    [[ $vid:$pid == 10c4:ea60 ]] || continue
    driver=$(readlink -f "$uart_sysfs/driver") || driver=
    if [[ ${driver##*/} != cp210x || ! -r $target ]] || ! command -v fuser >/dev/null; then
        printf '  candidate driver, read permission, or holder check unavailable\n'
        failed=1
        continue
    fi
    holder_exit=0
    holder_output=$(LC_ALL=C fuser "$target" 2>&1) || holder_exit=$?
    if [[ $holder_exit -eq 0 ]]; then
        printf '  candidate has an observable process holder\n'
        failed=1
        continue
    fi
    if [[ $holder_exit -ne 1 || -n $holder_output ]]; then
        printf '  candidate holder check failed\n'
        failed=1
        continue
    fi
    if systemctl is-active --quiet "serial-getty@${target##*/}.service"; then
        printf '  candidate has an active serial getty\n'
        failed=1
        continue
    fi
    printf '  CP2102N candidate: cp210x, readable, no observable process holder\n'
    verified_links=$((verified_links + 1))
done
printf 'ttyUSB nodes (mode, owner, group, path):\n'
nodes=(/dev/ttyUSB[0-9]*)
if [[ ${#nodes[@]} -eq 0 ]]; then
    printf '  none\n'
else
    stat -c '  %a %U %G %n' -- "${nodes[@]}"
fi

if systemctl is-active --quiet ModemManager.service; then
    printf 'ModemManager: active, may probe a newly attached port\n'
    failed=1
else
    printf 'ModemManager: inactive or unavailable\n'
fi
competing=$(ps -eo comm= | awk '$1 ~ /^(minicom|picocom|tio|screen|esptool|esp_idf_monitor)$/ {print $1}' | sort -u)
printf 'Potential competing serial tools by process name: %s\n' "${competing:-none}"
if [[ -n $competing ]]; then
    failed=1
fi

for service in smart-wash-pro.service smart-wash-kiosk.service; do
    if systemctl is-active --quiet "$service"; then
        printf '%s: active\n' "$service"
    else
        printf '%s: inactive or unavailable\n' "$service"
        failed=1
    fi
done
base=http://127.0.0.1:8080
http() { curl --noproxy '*' --max-time 5 -fsS "$base$1"; }
if http /api/v1/health | python3 -I -c 'import json,sys; sys.exit(json.load(sys.stdin).get("status") != "healthy")'; then
    printf 'Backend HTTP health: healthy\n'
else
    printf 'Backend HTTP health: check failed\n'
    failed=1
fi
if http /touchscreen/ >/dev/null; then
    printf 'Touchscreen HTTP: reachable\n'
else
    printf 'Touchscreen HTTP: check failed\n'
    failed=1
fi
if http /api/v1/simulation/status | python3 -I -c 'import json,sys; s=json.load(sys.stdin); sys.exit(s.get("mode") != "simulation" or s.get("hardware_connected") is not False)'; then
    printf 'Production mode: simulation; hardware_connected=false\n'
else
    printf 'Production simulation-only check: failed\n'
    failed=1
fi

if [[ $mode == --attached ]]; then
    if [[ $bridges -ne 1 || $verified_links -ne 1 ]]; then
        printf 'Attached gate: expected one healthy CP2102N with an accessible stable UART path.\n'
        failed=1
    fi
elif [[ $bridges -ne 0 ]]; then
    printf 'Pre-connection gate: a CP210x bridge is already attached.\n'
    failed=1
fi
exit "$failed"
