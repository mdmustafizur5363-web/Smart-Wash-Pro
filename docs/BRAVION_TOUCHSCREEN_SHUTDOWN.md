# BRAVION Touchscreen System Shutdown

## Scope

This candidate is based on Phase 02 commit `291e9acdd969a6be5273b8e015c38fd0e7e39d68`. Test with a disposable database, a separate HTTP port, and mocked system poweroff. Production deployment and physical poweroff each require owner approval. Production stays in simulation mode, and backup schedules and retention settings stay as installed.

## Kiosk Authentication

Systemd delivers a root-provisioned 256-bit HMAC key to the backend and kiosk launcher through `LoadCredential`. The launcher starts a sandboxed kiosk browser in a private runtime profile with an anonymous Chromium DevTools pipe. Its child command line contains the ordinary touchscreen page URL. Production has no DevTools TCP listener. The launcher removes the credential-directory environment pointer from Chromium's environment.

The launcher enrolls one top-level kiosk tab. It injects a proof only into first-party POSTs to the two exact shutdown URLs with the intent header. Requests from a later tab, subprocess, frame, redirect, alternate port, or alternate URL receive no proof. The frontend sends only a nonsecret intent header. It stores no shutdown proof in JavaScript, cookies, URLs, history, or web storage. Application and kiosk logs omit proof values. Chromium crash diagnostics and normal browser logging are disabled. Keep header logging, traffic capture, NetLog, browser extensions and interactive DevTools access outside the production kiosk.

The API requires the exact loopback peer, Host, Origin, same-origin Fetch Metadata, intent header and a single HMAC proof. Each proof has a random nonce and expires after 15 seconds of monotonic time. Its signature binds the exact endpoint and Linux boot identity. A proof for the status probe cannot authorize shutdown. The API disables Uvicorn proxy header trust for this deployment. Both credential-bearing units request a zero core-size limit. Ordinary localhost browser profiles and unenrolled tabs can still use existing wash features.

A backend restart with the same key accepts fresh proofs from the existing kiosk. The API atomically claims the nonce of each action proof before creating a transaction. The private boot-local runtime directory survives backend restart and stores empty nonce markers until expiration. A previously used proof cannot create another transaction after an abort or backend restart. An actor with OS-account or privileged debugging access can inspect a live request and race the kiosk to be the first caller within the 15-second window. The design trusts root, the kiosk launcher, the browser process, the local OS account and the first-party touchscreen code. A same-origin compromise in the enrolled tab can exercise the feature. Rotate the key by atomically replacing the root-owned file during an approved maintenance window and restarting both services so systemd reloads their credential copies. A mismatch disables shutdown safely.

## Shutdown Handoff

1. The API takes an in-process simulation reservation before checking the idle cycle, safe virtual outputs, persistence worker, in-flight writes and SQLite connectivity. It takes the backup engine's existing nonblocking lock on the verified dedicated mount and opens a private Unix socket. Only a root peer may receive the lock descriptor.
2. Polkit permits only `StartUnit` of `smart-wash-pro-poweroff.service` for `admin` inside `smart-wash-pro.service` with `NoNewPrivileges`. The fixed helper is installed root-owned outside the repository and runs with isolated Python imports. The helper creates an exclusive root-owned inhibit in `/run/bravion-poweroff`. Simulation commands and the backup engine's shared lock path honor that inhibit independently of the old backend process. The backend transfers its locked descriptor via `SCM_RIGHTS`; the helper validates its file identity, type, ownership, mode and backup-device UUID. HTTP 202 is sent only once the helper acknowledges receiving the verified lock.
3. The helper syncs filesystems, then challenges the same live backend over the socket for fresh checks of virtual outputs, the persistence worker, SQLite and backup jobs. The helper checks the peer against systemd's backend MainPID, uses a pidfd to detect exit, and revalidates the lock before queueing fixed systemd poweroff. A backend that exits before a valid final response aborts the handoff. A replacement backend cannot answer the old connection, and its command path honors the inhibit until recovery. After final verification, the marker and transferred lock protect the handoff even if the backend exits.
4. An abort before queueing or a definite systemctl exec failure removes the inhibit. Once the queue call begins, timeout, a nonzero exit, or abrupt helper termination can leave the inhibit in place. That conservative state protects against writing during an unresolved shutdown transaction. The accepted UI can show an abort when the API verifies that coordination has become idle again. UI Cancel and Escape apply before confirmation. There is no application cancellation after confirmation. Boot-local state is held under `/run`, with no saved poweroff requests or enabled poweroff unit.

The backup engine change covers daily, weekly, release and protected-registry mutations at the existing lock. An arriving scheduled job can report an intentional guard failure during handoff. Other timers and registry rules are preserved. With the dedicated card absent, poweroff from the touchscreen fails closed. Use the separately approved owner procedure when necessary. Owner-initiated shell poweroff or raw database/storage writes are external to these application checks.

## Proposed Deployment

1. Confirm the new candidate hashes, current deployed revision and build hashes, root/boot and card identity, simulator idle, persistence drained, no backup jobs, timers active and retention dry-run. Choose a window away from scheduled backups. Verify no shutdown unit or shutdown target has an outstanding job. Take an owner-only, checksum-verified rollback copy of every replaced source file, the current build, service units and drop-ins. Keep the existing Phase 02 release and recovery archives untouched.
2. Provision `/etc/smart-wash-pro/shutdown.key` at mode `0600`, under a root-only directory. Generate it directly using `secrets.token_hex(32)` inside an exclusive open, with the process umask set to `0077`. During an approved rotation, publish a checked replacement atomically in the same directory. Do this without shell tracing or printing the value. Refuse to overwrite an existing key on initial provisioning. The kiosk profile and backend socket directory are created under `/run` with mode `0700` by the units.
3. Deploy the reviewed backup-engine guard in the same change, before exposing the shutdown endpoint. Preserve its installed invocation and `--retention dry-run`. Deploy reviewed backend and launcher files and the matching built frontend. Install the standalone helper as `root:root` mode `0644` at `/usr/local/libexec/bravion-poweroff-handoff.py`, in a root-owned directory that the backend cannot write. Install the reviewed poweroff unit, both drop-ins and the scoped Polkit rule at their reviewed paths. Preserve existing recovery drop-ins. Do not enable the poweroff unit.
4. Validate staged and installed units with `systemd-analyze verify`. Check the effective backend identity, privilege scope, Python command, private runtime paths and Chrome startup flags. Run `systemctl daemon-reload`, then restart the backend and kiosk only. Verify API/touchscreen health, simulation state, SQLite, backup timers and dry-run. Exercise button visibility, Cancel, Escape and unauthorized requests without submitting a valid shutdown confirmation.
5. Inspect actual Polkit authorization with `pkcheck` using the backend subject PID/start-time/UID and the proposed action details `unit=smart-wash-pro-poweroff.service` and `verb=start`. Repeat with the ordinary SSH subject and unrelated units as negative controls. Never use `systemctl start smart-wash-pro-poweroff.service` as a deployment smoke test.

## Recovery and Rollback

If a handoff is unresolved, keep power connected. An owner authorized to operate systemd should inspect:

```sh
systemctl list-jobs --no-pager
systemctl show -p ActiveState -p SubState -p Job -p Result \
  smart-wash-pro-poweroff.service shutdown.target poweroff.target
journalctl -b -u smart-wash-pro-poweroff.service --no-pager
```

When an owner has confirmed that shutdown is not committed and wants recovery, stop the named helper with `sudo systemctl stop smart-wash-pro-poweroff.service`. Recheck the job list, both targets and helper state after it stops. Remove only an orphaned inhibit via `sudo unlink /run/bravion-poweroff/inhibit` when the helper is stopped, no shutdown/poweroff job or target is active, and the owner has resolved all ambiguity. The backup guard and simulator can then recover without restarting the machine. If a poweroff transaction is already underway, allow it to finish.

For deployment rollback, resolve the handoff as above and confirm an idle window. Stop the kiosk and backend, remove the shutdown-specific Polkit rule and both shutdown drop-ins, and restore the exact recorded application files, backup engine and archived touchscreen build from the verified rollback copy. Remove the dedicated systemd unit and the root helper. After both drop-ins are gone, keep the private key protected for investigation or remove it with owner approval. Reload systemd and start the original backend, then kiosk. Verify the original build hashes, HTTP health, SQLite, simulation-only state, the active timers, retention dry-run and registry validity. Do not restore old live database files over current washing history.

After the idle and handoff checks, an approved owner rollback uses these service and configuration commands. Restore the recorded application files and build at the indicated point, verifying their manifest before restarting anything.

```sh
sudo systemctl stop smart-wash-kiosk.service smart-wash-pro.service
sudo unlink /etc/polkit-1/rules.d/49-smart-wash-pro-poweroff.rules
sudo unlink /etc/systemd/system/smart-wash-pro.service.d/shutdown-credential.conf
sudo unlink /etc/systemd/system/smart-wash-kiosk.service.d/shutdown-launcher.conf
sudo unlink /etc/systemd/system/smart-wash-pro-poweroff.service
sudo unlink /usr/local/libexec/bravion-poweroff-handoff.py
# Restore and verify the archived application files, backup engine and touchscreen build here.
sudo systemctl daemon-reload
sudo systemctl start smart-wash-pro.service
sudo systemctl start smart-wash-kiosk.service
```

## Isolated Verification

Run `python -m pytest -q` with `HARDWARE_MODE=simulation` and `DATABASE_URL` pointing to a new temporary SQLite file. The handoff tests use Unix sockets, real advisory locks and a disposable backend peer. They substitute each systemd poweroff call. Run `npm run lint` and `npm run build` in the isolated touchscreen tree, compile `src/simulationApi.ts` to a temporary ES module, and point `SIMULATION_TEST_MODULE` at that module when running `node --test tests/simulationSync.test.mjs`. Run `python touchscreen/tests/shutdown_browser.py` from the candidate with its compiled build. Its headless Chromium TCP inspector is for the test harness only. The browser test uses the anonymous-pipe launcher for authorization and mocks poweroff.

Verify the proposed units and drop-ins with `systemd-analyze verify` in a temporary unit search path. Checking the real Polkit subject boundary, the physical touchscreen, and actual poweroff are production acceptance items.

## Kiosk Lifecycle

The launcher drop-in uses `Type=simple`, appends `ExecStartPre=+/usr/bin/chvt 2` after the recovery drop-in's touchscreen readiness check, and clears the inherited `ExecStartPost`. The earlier `Type=exec` with a post-start VT switch raced `TTYVHangup` and killed the kiosk before readiness. `TTYReset`, `TTYVHangup`, `TTYVTDisallocate`, `StandardInput=tty-fail` and the tty2 PAM session are inherited from the Phase 02 unit. The deployment helper (`deployment/shutdown/`) detects an early kiosk exit or restart on the first 0.5 s sample. It requires the kiosk's own authenticated access probe and never submits a shutdown action. It then verifies the enrolled browser by executable, launcher parent and fd 3/4 pipe peers, because Chromium rewrites its process title into a single command-line field.

## Production Status

Deployed and physically accepted on 2026-11-30 (release RC-YRBc3g r2). See [BRAVION_SHUTDOWN_ACCEPTANCE.md](BRAVION_SHUTDOWN_ACCEPTANCE.md). The system journal is volatile, so confirm the final halt of any touchscreen shutdown by physical observation. The RTC has no backup battery, so the clock is stale after power loss until NTP synchronization.

## Separately Approved Physical Acceptance

- With the owner at the Pi, record the boot ID, verify the idle simulator and safe virtual outputs, confirm persistence is drained and the card mounted, and choose a window with no nearby backup execution.
- Open the power dialog and Cancel; confirm it closes and normal controls return. Only after explicit physical-test approval, confirm Shutdown once. Observe the acceptance message, one helper invocation, and graceful halt. Wait until the Pi has shut down fully before disconnecting power.
- After owner-approved power-on, verify a new boot ID, no stale inhibit, backend and kiosk startup, SQLite integrity, preserved history, enabled and active timers and idle simulation.
