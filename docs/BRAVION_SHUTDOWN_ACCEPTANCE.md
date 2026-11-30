# BRAVION Touchscreen Shutdown - Final Acceptance Record

**Status:** deployed and physically accepted on 2026-11-30. Production remains simulation-only.

## Deployed release

| Item | Value |
| --- | --- |
| Release | RC-YRBc3g revision r2 |
| Deployment helper SHA-256 | `720f1d96ca76c371fd6e5f663154a18e923aed3d09b3bfac511992426184fe9d` |
| Approved payload SHA-256 | `ce4ef75f5c8f72c851742531da8970c9afb9ddf475596428ce83272c6a908971` (32 files) |
| Kiosk drop-in | `714d031d97a192c1f705d03c327c8f82b059da5bc1f3f95483189dacf7e7e8fa` (`Type=simple`, `ExecStartPre=+/usr/bin/chvt 2`, empty `ExecStartPost`) |
| Polkit rule | `32bee569b2b8fb2953233a1b29d263b5b8275a705a8d15c0795c8f974bac0412` (owner-verified) |
| Backup engine | `9d70b39d14fa2b8ec3b01381ceeb101c8726df24ba296c69432515662cd0433d` (adds the poweroff-inhibit check only) |
| Deployed | 2026-11-30 01:53 UTC from Git base `291e9ac` |

## Verification

| Check | Result |
| --- | --- |
| Backend regression (temporary SQLite) | 801 passed, 1 existing warning |
| Shutdown, handoff and backup targeted | 87 passed |
| Frontend | 18 Node tests passed; TypeScript, ESLint passed; isolated Vite build byte-identical to the payload build |
| Chromium UI acceptance (mocked poweroff) | PASS |
| Deployment helper regression | 74 passed (48 original, 26 added for readiness, lifecycle, action-free deployment and the browser verifier) |
| systemd 257 `verify` | kiosk, backend and poweroff units pass |
| 42-file pre-deployment baseline | 42/42 matched (37 backend Python, 4 build, 1 backup engine) |
| Final production preflight | 52/52 passed |
| Live deployment | PIDFD Polkit: 1 allowed, 4 denied; kiosk access 200 and ordinary 403; enrolled browser PID 95826 and launcher PID 95825; anonymous pipe and argv/log exposure checks passed |
| Independent post-deployment verification | Application, system file and unit checksums, effective lifecycle, credential metadata, simulator, persistence, SQLite, backups and maintenance cleanup verified |

## Physical shutdown and boot recovery

| Step | Result |
| --- | --- |
| Pre snapshot (boot `3c360c59-38c1-4a0a-9a1a-757599818a18`) | 20/20 passed; 60-minute backup window enforced |
| Touchscreen Cancel | No shutdown action request, no poweroff unit start, no state change |
| Confirmed touchscreen shutdown | 02:04:41.95 UTC: poweroff handoff started once. 02:04:42.09 UTC: exactly one `POST /api/v1/system/shutdown` with HTTP 202. No handoff failure, no backup job. |
| Hardware halt | Confirmed by owner observation |
| Post-boot acceptance (boot `7e37a239-0d85-4528-aa83-4e0a3c031cf3`) | 22/22 passed. No stale inhibit, the poweroff unit idle, backend and kiosk healthy, kiosk authenticated readiness 1.9 s after kiosk start, ordinary probe 403, simulator idle, persistence drained, SQLite integrity, 7 sessions / 257 events / 2 custom-wash records preserved, card mounted, registry `e3899e15…`, retention dry-run, timers active |

## Known limitations

- **Volatile journal.** `/var/log/journal` holds no persistent journal, so previous-boot logs are lost. Shutdown evidence was captured live over SSH to the workstation and ends when sshd stops. The final hardware halt must be confirmed by physical observation. A persistent journal with bounded storage is a backlog item.
- **RTC without a backup battery.** At boot the kernel clock starts at 1970. systemd then restores the last saved time, and NTP corrects it once the network is available. In this test the clock was about 4 minutes stale until 02:09:09 UTC. An offline boot would schedule backups and timestamp logs on a stale clock. Kiosk proofs use monotonic time and the boot ID and are unaffected. An RTC battery is a backlog item.
- The diagnostic second synthetic authenticated response is inferred, and the probe teardown correction was verified in isolated fixtures only.
- Kiosk processes carry ambient `CAP_WAKE_ALARM`, which prevents an unprivileged account from inspecting their `exe` and `fd` entries. The root deployment helper performs those checks.

## Evidence

Private evidence stays outside Git: `/root/bravion-shutdown-rc2.YRBc3g/run.6eF7ru`, `/home/admin/bravion-shutdown-rc.YRBc3g/evidence/` on the Pi, and the workstation copy of the physical acceptance capture. Sanitized diagnostic evidence for the tty2 investigation is in `/home/admin/smart-wash-pro-backups/bravion-tty2-events-evidence.20261130T001653Z.AXN8/`.
