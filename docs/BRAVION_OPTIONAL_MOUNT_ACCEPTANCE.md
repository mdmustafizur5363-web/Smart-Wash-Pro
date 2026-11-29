# BRAVION Optional Mount and Missing-Card Recovery Acceptance

## Card-Absent Boot

With the optional fstab entry in place and the backup microSD physically removed, the Pi booted on 2026-11-30 with boot ID `f5514599-b523-43ab-afdf-3482cf3032b8`. The root filesystem was `/dev/nvme0n1p2` and `/boot/firmware` was `/dev/nvme0n1p1`. The absent backup UUID caused the expected five-second device timeout and a mount dependency rejection. The system reached `running` with no failed units. Backend and kiosk started automatically, SQLite was connected, and the touchscreen returned HTTP 200. The simulator was idle with `hardware_connected=false`.

Read-only SQLite snapshot analysis returned `integrity_check=ok`, zero foreign-key violations, 7 washing sessions, 257 events, and 2 custom-wash records. Engineering acceptance session `f0173fa7-ce1c-40f4-87ba-aeb3dbf97ec4` remained completed with 23 events. All older history rows matched the verified checkpoint. Boot evidence is in `/home/admin/smart-wash-pro-backups/bravion-nvme-with-optional-mount.VPdUDl.log`.

## Missing-Card Backup Rejection

The one approved manual `bravion-backup@daily.service` test returned exit 1. The systemd journal records the device job timing out after five seconds and the mount and service jobs failing their dependency. The backup engine did not start. `/mnt/bravion-backup` on NVMe was empty before and after, remained `root:root` mode `0555`, and was not writable by `admin`. No backup or staging entry was published. The application remained healthy. The separately preserved log is `/home/admin/smart-wash-pro-backups/bravion-missing-card-test.HYkQoN.log`. This expected failure is not an open service defect or an automatic backup result.

## Card Reinsertion

After a controlled shutdown and physical reinsertion, the Pi booted with ID `3c360c59-38c1-4a0a-9a1a-757599818a18`. NVMe root and boot partitions were unchanged. Systemd recorded automatic mounting of `/dev/mmcblk0p1` at `/mnt/bravion-backup`.

| Identity | Result |
| --- | --- |
| CID | `03534453443634478524fe415c019400` |
| Card bytes | `63864569856` |
| Filesystem and label | ext4, `BRAVION_BACKUP` |
| Filesystem UUID | `bf4141c2-901d-437e-a1cb-2c71eb373228` |
| PARTUUID | `da54f2fc-1b6a-42fa-b985-1972e6668341` |
| Available bytes | `59322167296` before the recovery backup |

The four backup data directories remained `admin:admin` mode `0700`. The pre-existing daily, weekly, and release manifests and payloads passed verification. The Pi Phase 02 recovery checkpoint and both Pi and Windows recovery images also passed verification. Backend, kiosk, touchscreen HTTP, live SQLite integrity and foreign keys, record counts, and the completed engineering session passed again after reinsertion. After the reboot, the persistence worker was healthy with empty queues and its write-specific `database_available` state was unset. No additional simulation write was performed in this acceptance step.

Both timers were enabled and active. The next daily window was 03:00 Asia/Dhaka on 2026-11-30 and the next weekly window 04:00 on 2026-12-04. No scheduled execution was present at closure review. The first remote attempt stopped at interactive authentication before a job was created. The owner then ran the guarded helper once successfully.

## Verified Manual Recovery Snapshot

- Systemd service `bravion-backup@daily.service` returned exit 0. Journal invocation `379742f86d714891bbc468c02864f2b9` independently matched the published backup, `Retention dry-run: []`, and systemd's successful completion. Evidence is saved in `/home/admin/smart-wash-pro-backups/bravion-card-recovery-backup.7QQ3fu.log`.
- Published at 01:03:09 Asia/Dhaka on 2026-11-30 (2026-11-29 19:03:09 UTC), path `/mnt/bravion-backup/database/bravion-engine-v1/daily-20261129T190309Z-bfd3da5cb3654a2f8378ab620376d385`. Payload is 315,848 bytes and `database.sqlite3` is 315,392 bytes. Snapshot SHA-256 is `38df49b1d79eb08b0d309b08150f8fcb2a2f587f7c8ea247a539e3d9dbf9fb37`.
- Manifest, SQLite integrity, foreign keys and private permissions independently passed. The snapshot contains 7 sessions, 257 events, 2 custom-wash records, and the completed engineering session with all 23 events. No staging directories remained. Previous backup manifests and recovery images were verified again. Mounted available space was 59,321,839,616 bytes.
- This passes card-reinsertion recovery. It was a manual backup; scheduled daily and weekly acceptance remain pending. The original OS recovery image has not been restored to a physical spare card and boot-tested.
