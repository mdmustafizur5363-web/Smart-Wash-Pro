# BRAVION Touchscreen Shutdown - Final Release Candidate RC-YRBc3g

## Revision r2 (supersedes the helper below; payload unchanged)

- **Deployment attempt 1** (2026-11-30 01:37 UTC, evidence `/root/bravion-shutdown-rc.YRBc3g/run.sGX8hp`):
  - Archive validation, SQLite, the guardian flock and the PIDFD Polkit checks passed (1 allowed, 4 denied).
  - The kiosk access probe returned HTTP 200 and the ordinary probe 403.
  - The final browser verifier (helper line 734, embedded line 26 `assert enrolled == 1`) failed with `AssertionError: 0`. Automatic rollback completed.
  - Independent read-only checks confirmed the Phase 02 baseline: 42/42 files, units, Git, SQLite (7, 257, 2), idle simulator, drained persistence, released guardian, no fences, timers active, retention dry-run.
- **Root cause.** Chromium rewrites its process title, so the browser's `/proc/<pid>/cmdline` is a single space-joined field with no NUL separators. The verifier split on NUL and looked for an exact `--remote-debugging-pipe` element, which therefore never matched. Process discovery itself was correct: the kiosk runs in its PAM `session-cNN.scope`, which the verifier already accepted. Authentication and enrollment were not at fault.
- **Correction (verifier only).**
  - The verifier now parses a rewritten title into tokens and still requires exactly one non-`--type` browser carrying `--remote-debugging-pipe` and a single kiosk page argument.
  - It then identifies the browser independently: its exe must be `/usr/lib/chromium/chromium`, and its parent must be a `/usr/bin/python3*` process running the reviewed launcher inside the same cgroup.
  - fd 3 and fd 4 must be two distinct anonymous pipes whose peers the launcher holds.
  - The key, proof, `--remote-debugging-port` and shutdown-action checks are unchanged.
- **Tests.**
  - 74 helper tests passed: the previous 57, plus 17 new. The new ones are a reproduction of the deployed check returning `AssertionError: 0`, two acceptance shapes, and 14 fail-closed cases.
  - Real headless Chromium, 3 of 3 runs: the deployed check returned `AssertionError: 0` and the corrected check identified the browser and its launcher pipes.
- **r2 package** (`/home/admin/bravion-shutdown-rc.YRBc3g/package-r2`):
  - helper `720f1d96ca76c371fd6e5f663154a18e923aed3d09b3bfac511992426184fe9d`, pinned to `/root/bravion-shutdown-rc2.YRBc3g`;
  - payload unchanged, `ce4ef75f5c8f72c851742531da8970c9afb9ddf475596428ce83272c6a908971`;
  - tests `f3e739201e0ece25af634728543e02a8fe965daecfd7271c1568c0b6ea585ad3`.
- The first root directory and its evidence remain untouched. The failed helper is preserved read-only in `evidence/deploy-hardened-shutdown.rc1-failed-verifier.sh`.

Status: **prepared, not deployed. Awaiting owner approval.** Production stays at `291e9ac`, simulation-only.

## Package (Pi: `/home/admin/bravion-shutdown-rc.YRBc3g/package`)

| File | SHA-256 |
| --- | --- |
| `deploy-hardened-shutdown.sh` (helper) | `7b46e7fe90f29d31ca0a3332d4245c5a202ed5b9f9c9889535593d276e07a2bc` |
| `approved-payload.tar` (payload, 32 regular files) | `ce4ef75f5c8f72c851742531da8970c9afb9ddf475596428ce83272c6a908971` |
| `test_deployment_helper.py` | `78bb97a5041079a6217bc74a3da402cbcc80dec6e1e20fc7122415ac6ac328fa` |
| `reviewed-candidate.sha256` (21 reviewed files) | `2c04fa0505deb166da24035379a7df98e6904929cd3ede37b4dd0d9556c053d8` |
| `systemd_pty_fixture.py` (optional root lifecycle fixture) | `38ea07df709e969d7b45e21e7916c6fc11e47942ebf1bbc98d6db0bbebfe16bc` |

The helper is pinned to the root staging directory `/root/bravion-shutdown-rc.YRBc3g` and to the payload hash above.

## Changed-file inventory relative to the PIDFD candidate (`a7a7ceee…` payload)

1. `deployment/systemd/smart-wash-kiosk.service.d/shutdown-launcher.conf` changed from `7f510910…` to `714d031d…`. `Type=exec` became `Type=simple`, `ExecStartPre=+/usr/bin/chvt 2` was added (it runs after the recovery drop-in's touchscreen check), and `ExecStartPost=` now clears the inherited `+/bin/sh -c 'exec chvt 2'`. `TTYReset`, `TTYVHangup`, `TTYVTDisallocate`, `StandardInput=tty-fail` and the tty2 PAM session are inherited unchanged from the Phase 02 unit. `LoadCredential`, `LimitCORE=0`, `RuntimeDirectory=smart-wash-kiosk-control` (0700) and the launcher `ExecStart` are unchanged.
2. `deploy-hardened-shutdown.sh`:
   - New root path and payload hash.
   - The new `wait_kiosk_readiness()` samples every 0.5 s for up to 35 s. It fails on the first sample that shows an exit, an auto-restart, a missing MainPID or an `NRestarts` change, and it requires the kiosk's own `POST /api/v1/system/shutdown/access` HTTP 200.
   - `kiosk_running` is now checked immediately after `systemctl start`.
   - The backup-window guard moved from 900 s to 1800 s.
   - Everything else is unchanged: the PIDFD Polkit probe, guardian flock, persistent fences, archive validator, credential provisioning, restore with `start-limit-hit` handling, rollback and recover.
3. `test_deployment_helper.py`: the original 48 tests are unchanged, and 9 were added. Seven cover readiness sampling and early-exit detection, one shows the helper never sends a shutdown action, and one checks the payload kiosk drop-in for the exact lifecycle and the absence of diagnostic-only content.

All other 20 reviewed files and the payload's `old/` rollback set are byte-identical to the previous candidate and to the live baseline respectively.

## Test results (2026-11-30, Pi, Python 3.13.5, temporary SQLite, poweroff mocked)

| Suite | Result |
| --- | --- |
| Backend full regression | 801 passed, 1 existing warning |
| Shutdown + handoff + backup targeted | 87 passed, 1 warning |
| Credential/proof/replay subset | 6 passed |
| Shutdown handoff (backend crash/restart, delayed authorization, queued backup) | 9 passed |
| Deployment helper (rollback, recovery, start-limit, Polkit PIDFD, archive, credential) | 57 passed (48 previous + 9 new) |
| Frontend ESLint / TypeScript | pass / pass |
| Frontend Node tests | 18 pass, 0 fail |
| Isolated Vite build | identical bytes to the payload build (4 files) |
| Chromium UI acceptance (headless, mocked poweroff) | PASS: private pipe, ordinary tab denied, clean URL/history/argv/logs/storage, reload, two layouts, confirmation, cancellation, duplicate suppression, abort recovery |
| systemd 257 `verify` (kiosk, backend, poweroff on copies) | exit 0 for each |
| Lifecycle PTY fixture (prior root run, 4 trials per case) | `exec-post` never completed (the reproduced failure); `simple-pre` completed 4/4 |
| Live tty2 diagnostic (2026-11-30 00:08:52 UTC) | Startup, DRM seat, DevTools pipe, enrollment and first authenticated readiness at 1,454 ms were observed. The second authenticated response is **inferred** from the wait-loop exit, not directly observed. The run ended in a harness teardown timeout, so the complete diagnostic did **not** pass. The teardown fix was verified only in isolated fixtures. |
| 42-file baseline (37 backend `.py`, 4 build, 1 backup engine) vs the PIDFD rollback archive | 42 compared, 42 matching |

## Owner-terminal commands

Stage (no service changes):

```sh
sudo install -d -o root -g root -m 0700 /root/bravion-shutdown-rc.YRBc3g
sudo install -o root -g root -m 0700 /home/admin/bravion-shutdown-rc.YRBc3g/package/deploy-hardened-shutdown.sh /root/bravion-shutdown-rc.YRBc3g/
sudo install -o root -g root -m 0600 /home/admin/bravion-shutdown-rc.YRBc3g/package/approved-payload.tar /root/bravion-shutdown-rc.YRBc3g/
sudo sh -c 'cd /root/bravion-shutdown-rc.YRBc3g && printf "%s\n" "7b46e7fe90f29d31ca0a3332d4245c5a202ed5b9f9c9889535593d276e07a2bc  deploy-hardened-shutdown.sh" "ce4ef75f5c8f72c851742531da8970c9afb9ddf475596428ce83272c6a908971  approved-payload.tar" | sha256sum --strict -c'
```

Optional root lifecycle fixture (disposable PTYs only, production kiosk untouched):

```sh
sudo install -o root -g root -m 0600 /home/admin/bravion-shutdown-rc.YRBc3g/package/systemd_pty_fixture.py /root/bravion-shutdown-rc.YRBc3g/
sudo /usr/bin/python3 -I -B /root/bravion-shutdown-rc.YRBc3g/systemd_pty_fixture.py --trials 3
```

Deploy (only after separate approval; owner at the touchscreen; simulator idle; more than 30 minutes from a backup):

```sh
sudo /root/bravion-shutdown-rc.YRBc3g/deploy-hardened-shutdown.sh deploy "$$"
```

Rollback of a healthy installed release: `sudo /root/bravion-shutdown-rc.YRBc3g/deploy-hardened-shutdown.sh rollback "$$"`.
Recovery after an interrupted run, once the printed evidence has been reviewed and no poweroff is pending: `sudo /root/bravion-shutdown-rc.YRBc3g/deploy-hardened-shutdown.sh recover "$$"`.

## Readiness acceptance

The helper aborts before mutation unless:

- the simulator is idle with drained persistence;
- SQLite integrity passes with exactly 7/257/2 rows;
- the backup mount, registry hash and dry-run retention are verified;
- both timers are at least 30 minutes away;
- no shutdown or backup job is pending;
- the live files equal the `old/` snapshot.

After installation the helper requires:

- `systemd-analyze verify`;
- the backend running as `admin` with `NoNewPrivileges`;
- one allowed and four denied PIDFD Polkit decisions;
- an ordinary access probe returning 403;
- the kiosk's authenticated access probe returning 200;
- no key or proof in browser argv or service logs;
- exactly one enrolled pipe tab;
- `old/` replaced by `new/` byte for byte;
- healthy DB, backups and timers.

It prints `PASS: …` only when all of these hold. Owner UI check: open the Power dialog, then press **Cancel only**. Claude then performs independent read-only verification. Any failure after mutation triggers automatic paired rollback, including confirmed `start-limit-hit` reset of the baseline kiosk.

## Remaining limitations

- The corrected lifecycle reached authenticated readiness on real tty2 only in the diagnostic harness, with a synthetic server and credential. The production endpoint, the production credential and the `RuntimeDirectory` profile are exercised first by the deployment itself, which rolls back automatically on failure.
- The second synthetic authenticated response is inferred. The teardown correction is isolated-fixture verified only.
- A physical poweroff has never been executed and needs separate approval.
- The lifecycle PTY fixture needs root; its last run predates this package.
- The synthetic diagnostic key remains in `/var/tmp/bravion-tty2-events-Hw3eNu/private/` pending owner-approved removal.
- Existing Starlette and pytest-asyncio deprecation warnings remain. Simulation-only hardware limits apply.
