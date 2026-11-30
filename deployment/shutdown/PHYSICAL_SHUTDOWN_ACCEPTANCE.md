# BRAVION Physical Touchscreen Shutdown and Boot Recovery Acceptance

Status: **prepared only. Requires separate explicit owner approval. Not executed.**
Deployed release: RC-YRBc3g r2 (helper `720f1d96…`, payload `ce4ef75f…`), deployed 2026-11-30 01:53 UTC, uncommitted.

This is the first real execution of the poweroff path. All earlier poweroff tests were mocked. The handoff queues `systemctl --no-ask-password --no-block poweroff` from the root `smart-wash-pro-poweroff.service`.

## Preconditions (all required)

- Owner physically at the Pi and touchscreen, with an independent SSH terminal open on Windows. Power stays connected until the halt is confirmed.
- No wash activity. Do not start a cycle before or during the test.
- Window: the read-only `pre` snapshot requires both backup timers to be at least **60 minutes** away. The timers are `Persistent=yes`, so a scheduled time missed while powered off runs immediately after boot. Plan to power on promptly.
- The backup card `/mnt/bravion-backup` must be mounted. Without it the touchscreen shutdown fails closed by design.
- The journal is volatile: `/var/log/journal` is empty and only the current boot is listed. Evidence from the shutdown boot therefore comes from a live capture taken over SSH during the test. Enabling a persistent journal is a configuration change and is not part of this procedure.

## Procedure

1. **Pre snapshot (Claude, read-only).** Run
   `bash /home/admin/bravion-shutdown-rc.YRBc3g/evidence/physical_snapshot.sh pre`
   (script SHA-256 is recorded in the evidence directory). It records the boot ID, time and journal cursor and gates on:
   - no inhibit and no pending job; the poweroff unit inactive and static;
   - backend and kiosk running and the kiosk lifecycle correct;
   - an authenticated access probe seen this boot, and the ordinary probe returning 403;
   - the simulator idle with safe virtual outputs and drained queues;
   - SQLite integrity, the card identity, the registry hash and dry-run retention;
   - timers at least 60 minutes away, no backup job, no failed units, and credential metadata.

   Proceed only on `fail=0`.
2. **Live evidence capture (Claude, read-only).** Start in the background from Windows:
   `ssh … admin@<pi-host> "journalctl -f -o short-iso -u smart-wash-pro.service -u smart-wash-pro-poweroff.service -u smart-wash-kiosk.service -u 'bravion-backup@*'"`
   with the output saved to a local evidence file. The capture ends when networking stops.
3. **Cancel check (owner).** Tap the top-right Power button, then **Cancel**. The dialog must close and normal controls must return. Claude confirms that no `POST /api/v1/system/shutdown` (action) appears.
4. **Single confirmed shutdown (owner, only after explicit approval).** Tap Power, then confirm **once**. Expected sequence:
   - `Shutting down safely...` appears on screen;
   - the backend logs exactly one `POST /api/v1/system/shutdown` with HTTP 202;
   - the poweroff unit starts once;
   - services stop in order, then the display goes dark.

   Do not tap again, and do not run any command.
5. **Confirm full halt (owner).** Wait until the Pi has fully shut down: the screen is off and the activity LED has stopped. Allow at least 30 seconds. Only then disconnect power, if desired.
6. **Power on (owner).** Reconnect or press power. Wait for the kiosk to show the normal touchscreen view, usually 1–2 minutes.
7. **Post-boot verification (Claude, read-only).** Run `physical_snapshot.sh post`. It requires:
   - a **new boot ID** and no stale inhibit;
   - the poweroff unit inactive with no job;
   - backend and kiosk running (NRestarts 0) with the corrected lifecycle, tty2 foreground and touchscreen HTTP 200;
   - a fresh authenticated access probe and the ordinary probe returning 403;
   - the simulator idle with drained queues;
   - SQLite integrity, with counts identical to the pre snapshot;
   - the card mounted, the registry hash and dry-run retention;
   - both timers active, no failed units, and no proof pattern in the journal.

   Claude also reviews the live capture for exactly one accepted action, one handoff invocation, no `BRAVION poweroff handoff failed`, and no backup job during the handoff.

## Failure handling (keep power connected)

- **Shutdown rejected or the UI shows an abort, and the Pi stays up.** Do not retry. Claude inspects read-only:
  `systemctl list-jobs`;
  `systemctl show -p ActiveState -p SubState -p Job -p Result smart-wash-pro-poweroff.service shutdown.target poweroff.target`;
  and the inhibit marker.
  - If the inhibit is absent and nothing is pending, the system is already safe.
  - If an orphaned inhibit remains, the owner follows *Recovery and Rollback* in `BRAVION_TOUCHSCREEN_SHUTDOWN.md`: stop only `smart-wash-pro-poweroff.service`, recheck, then `sudo unlink /run/bravion-poweroff/inhibit` only when no shutdown job or target is active.
- **Poweroff underway but slow.** Let it finish. Do not cut power until the halt is confirmed.
- **After power-on, a check fails.** Keep the machine up and do not redeploy. Claude diagnoses read-only. The release rollback is available with `sudo /root/bravion-shutdown-rc2.YRBc3g/deploy-hardened-shutdown.sh rollback "$$"` under separate approval. The boot-local inhibit and proof claims live under `/run` and cannot survive a reboot.
- **Kiosk not visible after boot.** Check `systemctl show -p ActiveState -p SubState -p Result -p NRestarts smart-wash-kiosk.service`. Use `sudo systemctl reset-failed smart-wash-kiosk.service` only for a confirmed `start-limit-hit`, then `sudo systemctl start smart-wash-kiosk.service`.

## Acceptance record

Executed 2026-11-30. Evidence is kept on Windows in `shutdown-production/evidence/physical-acceptance/` and mirrored on the Pi.

| Item | Result |
| --- | --- |
| Pre snapshot `fail=0` | PASS, 20/20 at 02:01:05 UTC, boot `3c360c59-38c1-4a0a-9a1a-757599818a18`. The installed Polkit rule checksum `32bee569…` was confirmed by the owner. |
| Cancel closes the dialog with no action request | PASS. No action POST, no poweroff unit start, no state change (journal and live capture). The dialog behaviour itself was observed by the owner. |
| One accepted action (202), one handoff, graceful halt | PASS on the captured part. At 02:04:41.95 the poweroff unit started once, and at 02:04:42.09 there was exactly one `POST /api/v1/system/shutdown` with 202. No handoff failure or backup job appeared. The capture ended when sshd stopped. The halt itself was observed by the owner. The later shutdown sequence is not in the evidence because the journal is volatile. |
| New boot ID, no inhibit, services healthy | PASS, 22/22. New boot `7e37a239-0d85-4528-aa83-4e0a3c031cf3`, no inhibit, poweroff unit inactive with no job. Backend and kiosk are running (NRestarts 0) with the corrected lifecycle. The kiosk started at 6.3 s of monotonic boot time and its authenticated access probe returned 200 at 8.2 s. The ordinary probe returns 403. |
| SQLite integrity and preserved counts | PASS. integrity and FK checks pass, counts are (7, 257, 2) and equal to the pre snapshot. |
| Timers, card, registry, dry-run | PASS. Card mounted with the expected UUID, registry `e3899e15…`, dry-run retention, both timers active and enabled, no backup job this boot. |

Observation: the Pi 5 RTC has no backup battery. At boot the kernel set the clock to 1970, systemd then restored the last saved time, and NTP corrected it at 02:09:09 UTC. Until NTP synchronised, the clock ran about 4 minutes behind, and the first post snapshot was taken on that clock. It was repeated after synchronisation with the same 22/22 result. Kiosk proofs use monotonic time and the boot ID, so they are unaffected. An offline boot would run on a stale clock for backup scheduling and log timestamps.
