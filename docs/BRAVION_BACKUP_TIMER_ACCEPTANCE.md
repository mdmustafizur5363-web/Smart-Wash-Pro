# BRAVION Backup Timer Activation and Acceptance

## Activation Record

The reviewed production timers were enabled on 2026-11-30 at 00:26:50 Asia/Dhaka. The installed systemd version is 257. Calendar validation and `systemd-analyze verify` passed for the reviewed and installed timer files. Both units are enabled, active, and waiting.

| Installed timer | Service instance | Next Asia/Dhaka | Next UTC |
| --- | --- | --- | --- |
| `/etc/systemd/system/bravion-backup-daily.timer` | `bravion-backup@daily.service` | 2026-11-30 03:00 | 2026-11-29 21:00 |
| `/etc/systemd/system/bravion-backup-weekly.timer` | `bravion-backup@weekly.service` | 2026-12-04 04:00 | 2026-12-03 22:00 |

- Daily installed SHA-256: `f950d585c3d66c7d7646c3edac31220d468cf1656b4b158f607b3f97d323478e`.
- Weekly installed SHA-256: `e405f8acb1c2886cfd660064f6f016a180d67f7e2a7b5b3279647bfbfa481844`.
- Both timers use `Persistent=true` and the systemd default one-minute accuracy window. No prior timer stamps existed; both stamps were initialized during activation. No immediate catch-up service invocation or new backup was observed.
- The reviewed service and engine hashes matched their approved versions. Effective service execution remains `admin:admin` with `NoNewPrivileges`, a read-only system view, a dedicated writable mount, and `--retention dry-run`. The shared backup lock prevents overlapping writes. Release checkpoints have no timer and no automatic retention.
- The previous three manual backups passed verification and were the only published backups at activation. The mount was the expected ext4 UUID. Both original recovery copies were unchanged and verified. Backend, kiosk, SQLite, and touchscreen health passed; no systemd service was failed.
- Owner-only Pi log: `/home/admin/smart-wash-pro-backups/bravion-backup-timer-deployment.I5cgqN.log`.

Timer activation passed. At closure review on 2026-11-30 at 01:05 Asia/Dhaka, both timers were enabled and waiting, with the same next windows shown above. Their `LastTriggerUSec` after reboot reflected the initialization stamps, and no matching scheduled work appeared in the journal. The post-reinsertion daily service invocation was manually started and is classified only as recovery evidence. Successful scheduled execution remains a separate pending acceptance result for both timers.

## Rollback

Disable and stop the timers only. This prevents future triggers without stopping an already-started backup service or deleting backup files or Persistent stamps.

```bash
sudo systemctl disable --now bravion-backup-daily.timer bravion-backup-weekly.timer
systemctl list-timers --all 'bravion-backup*'
systemctl show -p ActiveState -p SubState -p Result bravion-backup@daily.service bravion-backup@weekly.service
```

Allow any running service to finish. Verify completion in the journal and check its output as usual. Review Persistent stamps before re-enabling, since a missed calendar event may trigger a catch-up run. Unit removal is unnecessary for normal rollback.

## Acceptance Status and Remaining Plans

1. **First scheduled daily and weekly backups.** After their expected windows, confirm `LastTriggerUSec` and the new directory. Correlate the engine's publication and dry-run messages with systemd's successful job completion for the same journal invocation. Verify manifest, SQLite integrity and foreign keys, counts, modes, and absence of staging. For weekly, also check the repository bundle, production build, configuration, and rollback artifacts. A successful timer state alone does not verify a backup.
2. **Post-boot persistence write completed.** The owner-approved simulation session reached `completed`, the worker reported `database_available=true`, and queues drained without errors. See [persistence acceptance](BRAVION_PERSISTENCE_ACCEPTANCE.md).
3. **NVMe-only boot with optional fstab completed.** The card-absent boot kept the NVMe mounts and application healthy. See [optional mount acceptance](BRAVION_OPTIONAL_MOUNT_ACCEPTANCE.md).
4. **Missing-card behavior and recovery completed.** The missing mount blocked the service before engine start. Reinserted storage mounted automatically and one manual recovery backup passed all checks. This is separate from scheduled execution.
5. **Production retention.** Review dry-run candidates and test interruption and last-known-good protection on disposable fixtures. Obtain separate approval before any production deletion. Keep manual/legacy backups, release checkpoints, and both OS recovery copies outside automatic retention.
6. **Phase 02 closure documentation.** Reconcile the acceptance matrix, remaining limitations, deployment and rollback runbooks, and manual versus scheduled evidence. Review working-tree changes and run final regressions before sign-off.
7. **Git checkpoint.** Obtain explicit commit approval, audit the staged diff for credentials, private configuration, databases, archives and generated files, and record the approved revision. Obtain separate approval before pushing.
8. **Final release checkpoint and external refresh.** Under approval, create a new release backup tied to the approved revision, restore it independently, then copy it to the approved external destination and verify every SHA-256. Preserve the existing recovery images and checkpoint backups.
