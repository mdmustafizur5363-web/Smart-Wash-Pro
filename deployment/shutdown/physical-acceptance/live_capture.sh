#!/usr/bin/env bash
# Read-only live journal stream for the physical shutdown acceptance. Proof-shaped values are redacted.
# Status polling lines are dropped to keep the capture focused; access probes are kept.
export PATH=/usr/bin:/bin LC_ALL=C
printf 'CAPTURE_START %s boot=%s\n' "$(date -u +%FT%TZ)" "$(cat /proc/sys/kernel/random/boot_id)"
exec journalctl -f -n 0 -o short-iso-precise --no-pager \
    -u smart-wash-pro.service -u smart-wash-kiosk.service -u smart-wash-pro-poweroff.service \
    -u 'bravion-backup@*' -u systemd-logind.service -u poweroff.target -u shutdown.target -u final.target \
    | stdbuf -oL grep --line-buffered -v -E 'GET /api/v1/simulation/(status|persistence|history)' \
    | stdbuf -oL sed -E 's/[0-9]{1,12}\.[0-9a-f]{32}\.[0-9a-f]{64}/<proof-redacted>/g'
