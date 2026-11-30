# BRAVION kiosk-only diagnostic procedure

## Unprivileged check

`kiosk_startup_probe.py` runs the original Chromium invocation or instruments the approved shutdown launcher without editing it. It starts an independent synthetic HTTP fixture on an ephemeral loopback port, an isolated browser profile and a headless Cage display with input devices disabled. The fixture serves one page and checks signed access probes using a temporary synthetic credential. Its HTTP handler rejects any action request. It imports the candidate launcher and signing helper only. It has no live application database, poweroff unit or privileged action.

Run from a private test directory as the unprivileged user:

```sh
candidate=/tmp/bravion-shutdown-dev.ye77L0
/usr/bin/python3 -I -B kiosk_startup_probe.py --candidate "$candidate" --work "$PWD/original" --browser original
/usr/bin/python3 -I -B kiosk_startup_probe.py --candidate "$candidate" --work "$PWD/candidate"
/usr/bin/python3 -I -B kiosk_startup_probe.py --candidate "$candidate" --work "$PWD/fault" --fail-enrollment
```

Each process appends allowlisted, fsynced records to `<work>/events.jsonl` (mode `0600`), so stages survive a `RuntimeMaxSec` kill and do not depend on stdout, which systemd routes to the TTY when `TTYPath` is set. The probe prints a sanitized summary at exit. To read a file left by a killed run, use `kiosk_startup_probe.py --summarize <work>/events.jsonl` as the fixture user. `--delay-enrollment 0-10` is headless-only fault injection and is refused with `--tty2`. In tty2 mode the wait loop ends 14 s after fixture entry to leave teardown time inside the 20-second limit.

Each work path must be new. For failure injection, the fixture launches the tab at a different initial path while the launcher still expects the exact kiosk URL. The enrollment restriction should reject it. The diagnostic should preserve both the child failure and the compositor's exit status. The observer outputs fixed stage labels, exception classes, booleans, access counts, PIDs and exit codes. Browser and compositor output is discarded after classification. The probe does not print a raw environment, browser arguments, request headers, CDP messages, cookie values or credentials.

## One tty2 diagnostic, subject to separate owner approval

1. Keep an independent SSH terminal open and have the owner at the touchscreen. Verify application health, simulator standby and an adequate backup window. Record original service status, kiosk PID, tty2 seat state and the checksums of the original unit and recovery drop-in. Preserve the original service files and browser profile.
2. Review a tty2-only variant of the diagnostic harness and the transient unit arguments before executing them. Use the synthetic server and disposable credential inside the diagnostic unit's private network namespace. Confirm the only web server in that namespace is the stub and that an action request receives 405. Run the diagnostic as `admin`, preserve the approved candidate code, capture only allowlisted startup fields, and use a fresh runtime/profile directory. Mirror the original PAM, tty2 input, logind, Wayland and startup settings. Use a distinct diagnostic unit, one attempt, `Restart=no` and a 25-second runtime limit. The shipped headless probe does not claim the production TTY.
3. Arm an independent restore watchdog **before** stopping the original kiosk. The watchdog must stop the named diagnostic unit, then start the unchanged original kiosk. Repeat those same steps from the SSH terminal on any failure, timeout or loss of the diagnostic. Leave the backend and backup timers running. Do not dispatch a shutdown request or expose the production shutdown credential during the diagnostic.
4. Stop the original kiosk only for the approved diagnostic window. Start the transient fixture once, record its initial PAM/seat state and follow the first startup outcome. Capture the compositor and child statuses independently. Compare the observed stages with the headless run. Do not allow a restart loop.
5. Stop the diagnostic, then start the original kiosk. Use `systemctl reset-failed smart-wash-kiosk.service` only if its recorded result is `start-limit-hit`. Verify the original kiosk remains active with a valid MainPID, touchscreen HTTP 200, foreground tty2 and the normal touchscreen view. Confirm backend, SQLite and both backup timers remain healthy. Cancel the restore watchdog after these checks.

For an approved tty2 run, the restore watchdog and the owner terminal should use the same narrowly scoped rollback:

```sh
sudo systemctl stop bravion-kiosk-tty2-probe.service
if [ "$(systemctl show -p Result --value smart-wash-kiosk.service)" = start-limit-hit ]; then
    sudo systemctl reset-failed smart-wash-kiosk.service
fi
sudo systemctl start smart-wash-kiosk.service
systemctl show -p ActiveState -p MainPID -p Result -p NRestarts smart-wash-kiosk.service
curl --noproxy '*' -fsS -o /dev/null -w 'Touchscreen HTTP %{http_code}\n' \
    http://127.0.0.1:8080/touchscreen/
```

The closing historical PAM sessions contained only orphaned session-bus processes during inspection. The active seat0 session still owned tty2. Leave those sessions untouched during this investigation. Their presence does not identify the cause of the candidate's initial exit.
