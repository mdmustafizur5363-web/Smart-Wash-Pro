# BRAVION Dedicated Backup Storage

## Permanent Mount Checkpoint

Verified on 2026-11-29 (Asia/Dhaka). The original microSD was converted to GPT with one Linux data partition under separate owner approval. The formatting log confirms an unmounted `e2fsck -fn` pass. The permanent mount was then configured and independently tested without rebooting or remounting the NVMe filesystems.

| Item | Verified value |
| --- | --- |
| Card | `/dev/mmcblk0`, 63,864,569,856 bytes |
| Card CID | `03534453443634478524fe415c019400` |
| Partition | `/dev/mmcblk0p1`, GPT Linux data |
| Partition UUID | `da54f2fc-1b6a-42fa-b985-1972e6668341` |
| Filesystem | ext4, label `BRAVION_BACKUP` |
| Filesystem UUID | `bf4141c2-901d-437e-a1cb-2c71eb373228` |
| Mount point | `/mnt/bravion-backup` |
| Mounted capacity | 62,536,888,320 bytes total, 59,324,850,176 bytes available at verification |
| NVMe mounts | `/` on `/dev/nvme0n1p2`; `/boot/firmware` on `/dev/nvme0n1p1` |

The original fstab is saved root-only at `/etc/fstab.bravion-20261129T175430Z.j9frK5`. The candidate fstab passed `findmnt --verify --tab-file` before installation. The installed fstab also passed `findmnt --verify` with zero errors or warnings. The mount unit is wanted by `local-fs.target` and has no `RequiredBy` dependency.

```fstab
UUID=bf4141c2-901d-437e-a1cb-2c71eb373228 /mnt/bravion-backup ext4 defaults,nofail,nodev,nosuid,noexec,x-systemd.device-timeout=5s 0 2
```

- The underlying NVMe directory is `root:root` with mode `0555`. An `admin` write was denied before mounting and again after intentionally unmounting the card. The mount was restored after the test.
- `database`, `projects`, `releases`, and `system-config` are `admin:admin` with mode `0700` on the mounted card. An `admin` temporary write/read matched SHA-256 and the probe was removed.
- Backend and kiosk services stayed active. Backend health reported `healthy`, touchscreen returned HTTP 200, and SQLite health reported `connected`. The persistence queue was empty with zero failed writes and dropped events. The worker's `database_available` remained unset because no live simulation write was exercised at this checkpoint.
- The original Pi and Windows recovery images remain outside this mount and outside future retention. No existing backup was deleted. The previous independent NVMe-only boot passed before the fstab change. At the mount configuration checkpoint, the new optional mount dependency had been inspected and its card-absent boot test was still pending. The later physical test result is recorded under Follow-up Acceptance.
- Owner-only logs on the Pi are `/home/admin/smart-wash-pro-backups/format-bravion-backup-card.JzXwFy.log` and `/home/admin/smart-wash-pro-backups/configure-bravion-backup-mount.txJRBK.log`.

## Mount Configuration Rollback

Obtain approval for the system configuration change. Ensure no backup job or shell is using the mount. Verify the exact mount source and UUID with `findmnt --mountpoint /mnt/bravion-backup -o SOURCE,UUID,TARGET`. The expected values are `/dev/mmcblk0p1` and `bf4141c2-901d-437e-a1cb-2c71eb373228`.

If the only fstab change since the saved copy is the BRAVION entry, stage the saved copy as shown. If other edits exist, stage a copy of the current fstab and remove only the BRAVION entry. Validate the staged file before installation. Stop if verification or a normal unmount fails.

```bash
set -euo pipefail
backup=/etc/fstab.bravion-20261129T175430Z.j9frK5
candidate=$(sudo mktemp /etc/.fstab.bravion-rollback.XXXXXX)
sudo install -o root -g root -m 0644 -- "$backup" "$candidate"
sudo findmnt --verify --tab-file "$candidate"
sudo umount -- /mnt/bravion-backup
sudo mv -T -- "$candidate" /etc/fstab
sudo systemctl daemon-reload
sudo findmnt --verify
```

Verify that the dedicated mount is absent and that `/` and `/boot/firmware` still point to the NVMe partitions. Leave the root-owned mount-point directory and all storage contents in place. No backup service or timer requires rollback at this checkpoint.

## Automatic Backup Implementation Plan

1. Use an unprivileged backup service and a common nonblocking lock for daily, weekly, and release jobs. Pin the open destination directory on the approved ext4 mount, verify its device identity and UUID, and perform file creation and publication relative to that directory. Reject missing or incorrect mounts and low space before writing. Keep the underlying NVMe directory unwritable.
2. Schedule SQLite Backup API snapshots daily at 03:00 `Asia/Dhaka`. Schedule project source, Git bundle, production touchscreen assets, and approved system configuration exports Friday at 04:00 `Asia/Dhaka`. Put owner-triggered release checkpoints under `releases`. Use systemd oneshot services, explicit time zones, and journal logs. Keep the existing deployment and rollback files intact.
3. Stage each backup inside its target filesystem using directory mode `0700` and file mode `0600`. Record source revision and build provenance, verify SQLite integrity and foreign keys where applicable, validate archive or bundle contents, and check a SHA-256 manifest. Synchronize staged data, publish with an atomic rename, and confirm the published backup before retention. Restrict configuration exports to an approved inventory and protect archives containing private settings.
4. Run retention only after a new verified backup of that class has been published. Retain daily backups for 30 days and weekly backups for 8 weeks. Leave release checkpoints, original recovery images, manually managed backups, and every existing backup outside approved retention scope. Failed backup runs perform no retention cleanup.
5. Use isolated restores and fault tests for missing and wrong mounts, low space, concurrency, interruption, corruption, and retention scope. Before enabling timers, verify that backup failures reach the journal and that no test payload reaches the underlying NVMe directory. Recheck the production persistence worker after a separately approved simulation write test.

## Follow-up Acceptance

The automatic backup engine and timers are deployed. The Pi subsequently booted from NVMe with the card absent and this optional fstab entry in place. The expected device timeout did not block the OS, backend or kiosk. The one controlled missing-card backup service job failed its mount dependency before engine start. The underlying NVMe directory stayed empty and non-writable by `admin`.

Systemd mounted the original ext4 card automatically after reinsertion. The original UUID, CID, PARTUUID and private modes matched, and all previous manifests passed. A manual daily backup then passed recovery verification with 7 sessions, 257 events and 2 custom-wash records. The original image remains verified on Pi and Windows; writing it back to a spare card and booting from that card have not been tested. See [optional mount acceptance](BRAVION_OPTIONAL_MOUNT_ACCEPTANCE.md) and [timer acceptance](BRAVION_BACKUP_TIMER_ACCEPTANCE.md). Production deletion and first scheduled execution acceptance remain pending.
