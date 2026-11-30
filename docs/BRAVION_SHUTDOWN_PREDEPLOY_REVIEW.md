# BRAVION Touchscreen Shutdown Pre-deployment Review

**Decision:** Deployment stopped before any production change. The reviewed candidate in `/tmp/bravion-shutdown-dev.ye77L0` remains isolated. The 17-file diff and reported isolated test evidence are accounted for, but the production gate identified two blocking requirements that the existing tests did not cover.

## Blocking Findings

1. **The browser bootstrap places the credential in a URL.** `scripts/start_shutdown_kiosk.py` constructs the `#bravion-shutdown=<credential>` fragment and navigates Chromium to it. The fragment is normally absent from HTTP request logs, and the application clears it after startup. The credential is still present in the browser navigation URL before that point. This violates the production no-URL credential requirement. The candidate was never deployed, so there is no production shutdown credential to rotate as a result of this review.
2. **The queued privileged action can outlive its guards.** The backend holds the simulator reservation and backup lock. The privileged unit proceeds independently after an intentional delay and filesystem sync. A backend exit or restart in that window releases the lock and resets process-local command admission, but the queued unit is not bound to the reservation's lifetime and may still request poweroff. Static service allowlisting and a successful response do not establish continued safety.

The backend remains an unprivileged `admin` service. The POST uses the kiosk credential, exact Host and Origin, loopback peer and same-origin Fetch Metadata checks. The Polkit rule is scoped to the fixed unit's start action and backend system unit. The privileged unit takes no request-provided command or unit name. These properties remain useful but do not clear the two blockers. No live Polkit rule was installed or exercised and no shutdown was requested.

## Required Corrections Before a New Review

- Deliver a short-lived kiosk capability through a verified private bootstrap channel that never puts it in a navigation URL, command line, file included in Git, persistent browser storage or logs. Test initial navigation, reload, denied origins and error handling with synthetic secrets.
- Use a verified shutdown handoff whose backup lease and command-admission gate survive or safely invalidate a backend restart until the OS accepts poweroff. Require positive coordinator liveness and prerequisite checks at the final handoff, and abort without poweroff if they fail. Exercise backend exit, restart, delayed authorization, a queued backup, and a new wash request in isolated tests with a non-poweroff target.
- Repeat the isolated security and concurrency checks and obtain new approval for the corrected candidate before production installation. Keep the physical poweroff test separately approved.

## Verified Rollback Baseline

Production stayed at commit `291e9acdd969a6be5273b8e015c38fd0e7e39d68` with a clean working tree, unchanged backend and kiosk PIDs, and no shutdown drop-ins or unit installed by this task. No rollback is required. The preserved final Phase 02 release is the recovery reference, with outer manifest SHA-256 `007d2593bd6037f0e1d373fc42de31ea43d27183254f8be9c5c082f6fc3ad5d1`. Its recorded touchscreen provenance matches the four live build files.

| Installed baseline file | SHA-256 |
| --- | --- |
| `/etc/systemd/system/smart-wash-pro.service` | `05fc804c697a3fb3ff78044687c77c9256c07d2419a8f56c34e054b926dc952e` |
| `/etc/systemd/system/smart-wash-pro.service.d/recovery.conf` | `003e1f27e1403e73f89c78737b8693c4bfbd24fc0378d2ea2360de342b2d97fc` |
| `/etc/systemd/system/smart-wash-kiosk.service` | `cd7b16d95662a64f1c19605491ded1f2bb4c899ff32cd6006b0b19a289d71ef8` |
| `/etc/systemd/system/smart-wash-kiosk.service.d/recovery.conf` | `f5bad2343b8ef46226d4a5416a40f325cb0898f2a7dd2202bbd16ac5f02cf705` |

For a future corrected deployment, save the exact approved file set and modes before installing it. Rollback must disable only the introduced authorization and privileged unit after checking for a pending poweroff, restore the verified paired source and touchscreen build, restore the prior credential state without publishing secrets, and preserve the recovery drop-ins, database, backups and timers. Final rollback commands depend on the corrected handoff design.

## Owner Physical Checklist Draft

After a corrected deployment and separate physical approval, verify the top-right button, confirm that Cancel returns to the normal touchscreen without sending a request, and confirm once when the simulator and backup worker are idle. Wait for `Shutting down safely...`, a single accepted request and normal systemd poweroff. Keep power connected until a full halt is confirmed. This checklist was prepared only and is not acceptance evidence.

Scheduled daily backup acceptance is recorded separately from the shutdown feature. The first genuine daily run passed; the first weekly run remains pending.
