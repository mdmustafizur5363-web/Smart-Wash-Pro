# BRAVION tty2 event-log diagnostic: run plan

Status: **plan only, nothing staged or executed.** Each privileged step needs separate owner approval. This plan covers one kiosk-only startup diagnostic. It does not deploy the shutdown feature, install a Polkit rule or poweroff unit, touch the live database, or change backup configuration.

## Goal

Find where the corrected tty2 startup stalled before the 20.188 s `RuntimeMaxSec` kill on 2026-11-29 23:16 UTC. The previous run produced no stage records because stdout was routed to `/dev/tty2`. The revised probe writes fsynced records to `<work>/events.jsonl`, so the last completed stage survives a kill.

## Known facts (read-only, 2026-11-29 23:49 UTC)

| Item | Value |
| --- | --- |
| Production | `291e9ac`, backend and kiosk active, NRestarts 0, tty2 foreground |
| Kiosk unit | `Type=simple`, `Restart=always`, `StartLimitBurst=5`; baseline SHA-256 values match the pre-deploy review |
| Candidate launcher | `start_shutdown_kiosk.py` `f39b3f0e…`, `shutdown_credential.py` `c06fc97a…` (Windows, `/tmp` and old run root identical) |
| Revised probe (LF) | `298d9d44d33d8857f5519e8683def0c8a8e7f186bf6a34b7f9b053a356bfd869` |
| xdg-dbus-proxy | `eaa339e0…` from the preserved Debian package in the evidence directory; not installed system-wide |
| Old run root | `/var/tmp/bravion-tty2-corrected-2h1oKm` is consumed (`restored`, `stop-requested`, `attempt-claimed`); leave it untouched as evidence |
| Backup windows to avoid | daily 21:00 UTC (03:00 Asia/Dhaka); weekly Thu 22:00 UTC (Fri 04:00 Asia/Dhaka) |
| Headless revised probe | original, candidate, fail-enrollment, 3 s delay all pass; tty2+delay refused |

## Step 0 - Durable candidate copy (unprivileged, recommended first)

The reviewed candidate `/tmp/bravion-shutdown-dev.ye77L0` (149 MB) is on tmpfs and is not a Git repository. Copy it with `cp -a` into a new owner-only directory under `/home/admin/smart-wash-pro-backups/` and record a SHA-256 manifest of every file. Do not modify or remove the `/tmp` original.

## Step 1 - Local preparation (no Pi changes)

1. In `run_tty2_once.sh` set a fresh root, for example `/var/tmp/bravion-tty2-events-<random>`, and rename the transient units to `bravion-tty2-events-{diagnostic,proxy,restore}` and the SyslogIdentifier to `bravion-tty2-events-probe`. Update the summary path accordingly. No other logic changes.
2. Re-run `bash -n`, the headless matrix, and record LF SHA-256 values of the probe and run script for staging verification.

## Step 0-1 results (2026-11-29 23:51 UTC, unprivileged)

- Candidate copy: `/home/admin/smart-wash-pro-backups/bravion-shutdown-candidate.20261129T235058Z.FD3M/tree`. 5,285 regular files matched the source manifest byte for byte. 18 non-regular entries (links and similar) are listed in `non-regular-entries.txt`. Manifest SHA-256 is `8c7665033a8b63ae865938088a0b1f9e236d7d8205548f96fc9977877acd2c9c`. The `/tmp` source was not modified. `du` reports 97 MB on ext4 versus 149 MB on tmpfs. That is a filesystem accounting difference. The file contents are identical.
- Run root `/var/tmp/bravion-tty2-events-Hw3eNu` (does not exist yet). Units `bravion-tty2-events-{diagnostic,proxy,isolation-check,restore}` with SyslogIdentifier `bravion-tty2-events-probe`. The isolation-check unit was added to the not-found precondition.
- Reviewed LF hashes for staging: `kiosk_startup_probe.py` `298d9d44d33d8857f5519e8683def0c8a8e7f186bf6a34b7f9b053a356bfd869`, `run_tty2_once.sh` `a420e88b17b516723490583f60a2988079abd012b87d9c36f4650fbef2fcb2a9`.
- `bash -n` passed. The headless matrix in `/home/admin/bravion-probe-dev.ecAc2D` passed for original, candidate, fail-enrollment and 3 s delay, and refused tty2 with a delay.

## Post-staging review (2026-11-30 00:00 UTC)

- **Manifest defect confirmed.** `STAGED.sha256` was created by the redirect before `find` ran, so the manifest listed itself with the hash of an incomplete file. The private key was already excluded. The staging script now builds the manifest in memory, excludes `./private` and `./STAGED.sha256`, verifies it with `sha256sum --strict -c` and rejects self or private entries. The new staging script hash is `249e738992d3ed31a143021d8f070c2b3c8af753210041de7c77facc182498c6`. It is for future staging only.
- **Run script gaps fixed** (`run_tty2_once.sh` is now `b563b4e33e1a3a4b388e70a245d43fada261b35eed0477101500d8003be2fcd7`; the previous `a420e88b…` copy remains in `/home/admin/bravion-probe-dev.ecAc2D`):
  1. The script did not check the application, persistence or backup window. `app_preflight` now requires backend healthy, simulation-only hardware, an idle simulator with no session, a fully drained and healthy persistence worker, no running `bravion-backup@*` job, and both backup timers active with the next elapse more than 30 minutes away. It runs in validate and run modes, and again after the watchdog is armed, immediately before `stop-requested`.
  2. `(( EUID == 0 )) && [[ … ]]` did not abort under `set -e` when the left side failed. It is now a separate statement.
  3. The single-attempt claim moved after all read-only preconditions, so a failed preflight does not consume the run root.
- Validate mode exits before the watchdog, `stop-requested` and the kiosk stop. `restore` returns without action unless `stop-requested` exists. Validate therefore has no path that stops or starts the kiosk.
- Unprivileged gate test: the live preflight passed. An injected 30-minute margin violation and an unreachable backend both failed as expected.

## Live tty2 result (2026-11-30 00:08:52-00:09:17 UTC, single attempt, not to be repeated)

- **Kiosk startup and enrollment on the real tty2 seat passed.** The timeline shows the logind seat active at 40 ms, Cage DRM at 63 ms, Wayland at 234 ms and Chromium spawned at 285 ms. The DevTools handshake completed at 774 ms, anonymous fd3/fd4 checked out with no credential pointer in the browser at 776 ms, and tab enrollment completed at 892 ms. Proofs were injected at 1,380 ms and 1,880 ms, and first authenticated readiness came at 1,454 ms.
- **Second authenticated response (inferred).** The wait loop exits only on compositor exit, the deadline, or `authenticated >= 2`. `fixture_wait_complete` at 1,955 ms reported `natural=false` and `deadline_reached=false`, so the fixture counted two authorized requests. The handler increments the counter immediately before sending 200. `fixture_access_counts` was never written because of the teardown hang below.
- **The timeout was a harness defect, not a kiosk defect.** In tty2 mode the probe sent SIGTERM only to `dbus-run-session`. That process exits at once without forwarding the signal. Cage and the launcher stayed alive and held the stdout pipe, so the reader thread blocked in `readline()` and `compositor.stdout.close()` waited on the buffered reader's lock. The unit then ran into `RuntimeMaxSec` at 20.139 s. The same defect explains the 20.188 s run of 2026-11-29.
- **Isolated reproduction.** Under headless Cage with the same Popen shape, the old sequence blocked in `stdout.close()` for more than 6 s and left Cage and its child alive.
- **Fix in `kiosk_startup_probe.py` (`45534994f8f2895f89d4c066bd38017ef70dc66485a20fcf62510f8d91883999`).** The new `stop_compositor()` snapshots the `/proc` descendant tree and sends SIGTERM to the whole tree in tty2 mode (headless still uses `killpg`). It escalates to SIGKILL after 2 s and closes the pipe only when the reader has exited. Fixture results: a clean exit in 74 ms, a SIGTERM-ignoring child killed in about 2 s, and four real-Chromium runs with the tty2 branch forced, each recording `chromium_exit`, `launcher_exit` and `compositor_exit` with authenticated=2. The headless matrix (original, candidate, fault, delay) still passes. Authentication, enrollment and the launcher are unchanged.
- **Restoration was verified independently.** The restore unit logged `Original kiosk restored and stable.` at 00:09:17. Kiosk PID 52275 is active with NRestarts 0 on tty2. Backend PID 38335 is unchanged. Touchscreen returned HTTP 200. The four unit files and the eight archived system-config files match, the four live build files match the pre-deploy archive, and Git is clean at `291e9ac`. SQLite `quick_check` and foreign keys passed through a read-only URI, with 7 sessions, 257 events and 2 custom-wash records. The simulator is idle, persistence is drained, both backup timers are active, and the poweroff unit is absent. No diagnostic unit, proxy, probe process, PAM session or network namespace remains. The stale proxy socket file in the run root is harmless.
- Evidence: `/home/admin/smart-wash-pro-backups/bravion-tty2-events-evidence.20261130T001653Z.AXN8/` (read-only, with SHA256SUMS).

## Step 2 - Staging (requires sudo; owner runs or approves each command)

Run from an independent owner SSH terminal. Abort on any mismatch.

1. Create `$root` as `root:root 0755`. Install as root:
   - `run_tty2_once.sh` mode `0700`, `kiosk_startup_probe.py` mode `0644`, `xdg-dbus-proxy` mode `0755`, `candidate/scripts/{start_shutdown_kiosk,shutdown_credential}.py` mode `0644` (directories `0755`).
   - Convert CRLF to LF before hashing. Each staged hash must equal the reviewed value.
2. Create `$root/bridge` as `admin:admin 0700`. `$root/bridge/test` must **not** exist; the probe creates it.
3. Create `$root/private` as `root:root 0700` and write a fresh synthetic 32-byte hex key to `private/shutdown.key` (mode `0600`) as root. Never print it. It must differ from, and never be, `/etc/smart-wash-pro/shutdown.key`.
4. Read-only pre-flight: backend healthy, simulator idle with no session, persistence queue empty, no backup job running and no backup timer within 30 minutes, kiosk NRestarts 0, tty2 foreground, no pending systemd jobs, poweroff unit `not-found`, no Polkit shutdown rule.

## Step 3 - Sandbox rehearsal, kiosk keeps running (sudo)

`sudo $root/run_tty2_once.sh validate`. It verifies the filtered logind bus, denied systemd/Polkit/power calls, PAM session, synthetic credential, blocked host control sockets and blocked port 8080, then writes `isolation-verified`. Stop if it fails.

## Step 4 - One tty2 diagnostic (sudo, owner at the touchscreen)

1. Keep the independent SSH terminal open with the restore command from `PROCEDURE.md` ready.
2. `sudo $root/run_tty2_once.sh run`. The script arms the 29 s restore watchdog **before** stopping the kiosk, stops it, runs the diagnostic once (`Restart=no`, `RuntimeMaxSec=20s`), restores the original kiosk, then prints the event summary.
3. Expected kiosk outage: about 20-30 s. No restart loop. The backend and backup timers keep running.
4. If anything is uncertain: `sudo $root/run_tty2_once.sh restore`, then the manual rollback in `PROCEDURE.md`.

## Step 5 - Post-run verification and evidence (read-only)

- Kiosk active with a valid MainPID, `Result=success`, touchscreen HTTP 200, tty2 foreground, normal view confirmed by the owner. Backend healthy, timers scheduled, persistence counters zero.
- Copy the sanitized summary, unit result and sanitized journal events into a new owner-only evidence directory beside `bravion-tty2-probe.2h1oKm`. Do not copy the browser profile, credentials directory or synthetic key. Leave the run root in place for review.

## Interpreting the last recorded stage

| Last record | Likely area | Next investigation |
| --- | --- | --- |
| No event file | Unit failed before Python (PAM, `StandardInput=tty-fail`, credential load) | Unit `Result` and sanitized journal |
| `tty_probe_enter` failed | tty2 not foreground or PAM environment missing | VT switch and logind session properties |
| `logind_seat` start without ok | Filtered bus call blocking (up to 4 x 2 s) | Proxy filter rules and logind reachability |
| No `cage_wayland_started`, `compositor_diagnostic` seat/drm/session | libseat/logind seat or DRM acquisition | Seat ownership hand-over from the stopped kiosk |
| `launcher_enter` missing | Cage not starting the child | Cage exit code and environment |
| `devtools_handshake` start without ok | Chromium slow or failing on DRM | Chromium startup time on real display |
| `tab_discovery` start without ok | Page not loaded in the private network namespace | Fixture reachability on loopback |
| `proof_injected` but `authenticated` 0 | Fixture rejected the proof (Origin, Fetch Metadata) | Header handling differences on real display |
| `first_authenticated_readiness` reached | Readiness works; previous timeout was in teardown or later | Production helper readiness timeout and teardown |

## Not in scope

Production shutdown deployment, physical poweroff test, credential provisioning, Polkit installation, ESP32 work, commits and pushes. Each remains separately approved.
