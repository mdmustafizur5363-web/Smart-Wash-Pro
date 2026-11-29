# BRAVION Automatic Backup and Recovery Engine

The reviewed engine, service and timers are deployed. Manual daily, weekly and release backups and an isolated restore passed, followed by a verified reinsertion recovery backup. The dedicated mount and its rollback are documented in [BRAVION Backup Storage](BRAVION_BACKUP_STORAGE.md). First scheduled runs, final release refresh and production deletion are separate pending acceptance items.

## Contents and boundaries

| Backup | Files |
| --- | --- |
| Daily | `database.sqlite3`, `metadata.json`, `SHA256SUMS` |
| Weekly and manual release | Daily payload plus `project.tar.gz` and `repository.bundle` |

SQLite is opened with `mode=ro` and `query_only`. The online SQLite Backup API copies committed data into an in-memory snapshot, including committed WAL transactions. The engine verifies SQLite integrity, foreign keys, and application-table counts before and after writing the snapshot. No raw production database, WAL or SHM files are archived. The 128 MiB database limit and two-minute snapshot deadline are deliberate safety bounds. An oversized database requires a reviewed replacement snapshot strategy.

The weekly archive contains these paths:

- `project/`: current contents of Git-tracked files and nonignored untracked files under `docs`, `scripts`, `tests`, and `deployment`, subject to the secret and generated-file exclusions. It includes modified tracked documentation, the mount runbook, Python requirements, and frontend dependency manifests. A tracked input missing from the working tree fails the backup so that deletions are reviewed explicitly.
- `touchscreen-dist/`: current production build, including the index and its regular assets. It preserves served production bytes; the archive alone does not prove a reproducible build or identify the commit that originally produced it.
- `system-config/`: `/etc/fstab`, the selected backend and kiosk systemd units and their `recovery.conf` drop-ins when present, and `/boot/firmware/config.txt` and `cmdline.txt`. Configuration may be private. Archive contents are owner-only and are not logged.
- `deployment-provenance/`: release and rollback commit markers, runbooks, package manifests, and allowlisted backend and touchscreen release/rollback tarballs in timestamped deployment directories. Worktree metadata and `sqlite-final` are omitted. An archived historical deployment manifest can refer to files outside the allowlist. Use the enclosing backup's `SHA256SUMS` for the complete backup payload and the historical manifest selectively during rollback.

The file archive excludes the live `.env` (the example is included), private-key extensions, application databases, private backup archives, caches, virtual environments, `node_modules`, models, datasets and logs. Review intended source paths for secrets before committing them. The bundle preserves Git refs and history, including anything already tracked in those refs. Treat the bundle and archive as private. Rebuild Python dependencies in a fresh `.venv` with `python -m pip install -r backend/requirements.txt`; restore frontend dependencies with `npm ci` in `touchscreen`. Supply private `.env` settings from the owner's separate secured configuration store.

## Publication and retention

The CLI requires the expected ext4 UUID, source device number and kernel mount ID. It holds a verified mount directory descriptor, checks child mount IDs, opens private directories and files without following symlinks, and performs destination operations relative to those descriptors. The nonblocking lock is shared by all backup types. The engine reserves 256 MiB of free space and checks capacity before large inputs. Files are mode `0600`; directories are mode `0700`. The mount's underlying NVMe directory is non-writable by `admin`.

Backups stage and publish inside `<category>/bravion-engine-v1` on the same filesystem. The engine synchronizes and verifies payloads before rename and checks the published bytes again. An interrupted staging directory is ignored and reported, never treated as a valid backup or automatically removed. Investigate and clean abandoned staging only after owner review. Git verification imports the bundle into an isolated temporary bare repository and runs `git fsck --full --strict`; allow scratch space in the service's private temporary directory.

The installed service uses `--retention dry-run`. Applying retention requires explicit owner approval. It considers only verified engine-managed backups of that kind, after successful verification of the new backup. Daily expiry is 30 days and weekly expiry is 56 days. It preserves the most recent previous valid backup in addition to the new one. Release checkpoints, unverifiable items, backups outside the managed namespace, and the original recovery images remain untouched. A manual daily or weekly backup inside the managed namespace can qualify by age. Any such checkpoint that must be kept indefinitely must be excluded from the approved candidate set or preserved and verified outside that namespace before authorizing deletion. The final review exercised retention and failure handling on disposable fixtures only (6 passed).

## Isolated recovery

Copy the selected backup into a private temporary directory. From that directory run `sha256sum --check --strict SHA256SUMS`. Open `database.sqlite3` read-only and confirm `PRAGMA integrity_check` returns `ok`, `PRAGMA foreign_key_check` returns no rows, and table counts match `metadata.json`. Clone `repository.bundle` into a separate directory, run `git fsck --full --strict`, and compare HEAD against `metadata.json`. Inspect the tar member list, then extract into an empty directory with Python `tarfile.extractall(..., filter='data')`. Use the `project/` overlay to recover uncommitted documentation. Verify the production build separately. Do not apply archived system configuration to the live Pi during a restore test.

## Protected Checkpoint Registry

The reviewed protection change was deployed under separate approval on 2026-11-30 (Asia/Dhaka). Production remains in `--retention dry-run`. The runtime registry is `/mnt/bravion-backup/system-config/protected-backups.json`, owned by `admin:admin` with mode `0600`. Keep the actual registry and its independent copy outside Git; the engine code, tests and this schema description belong in Git.

Schema version 1 contains `schema_version: 1` and a nonempty `checkpoints` list. Each entry contains the exact `backup_id`, `category` (`daily` or `weekly`), lowercase `manifest_sha256` of the `SHA256SUMS` file, and a short `reason`. The owner provides an absolute path to an owner-only JSON input. The `protect` command validates the draft and the existing registry, verifies the exact backup IDs, categories, manifest hashes, and payloads for every entry, then uses the shared backup lock and an atomic replacement to publish the merged registry. Existing protection records cannot be changed by this command.

The candidate checks the registry and all referenced backups before reporting any deletion eligibility, including on dry-run. Missing, unreadable, malformed or unsafe registry inputs, missing checkpoints, and manifest or payload mismatches block deletion. A blocked dry-run publishes the backup, reports the blocked condition, and emits `Retention dry-run: []`. An explicitly requested apply, if ever approved, fails with an error and retains a successfully published backup. Protected records are excluded from candidates. Keep 30 days for daily and 56 days for weekly, preserve the newest previous valid backup, and keep release and original recovery backups outside this deletion policy.

### Deployment and Rollback Plan

1. After approval, choose an idle window outside the daily or weekly run. Confirm the installed unit still uses `--retention dry-run`, there are no active backup jobs, and the card UUID, mount identity and private directory modes match. Save and verify a private copy of the current production engine for rollback. Preserve every existing backup and registry copy.
2. Revalidate the owner-approved private draft against the three exact current manifests. As `admin`, run `/usr/bin/python3 -B /absolute/path/to/reviewed/bravion_backup.py protect --registry-file /absolute/path/to/private-draft.json` using the reviewed candidate and approved mount. Verify the published registry's permissions, record count and digest. Keep a separately verified owner-only registry copy outside the card so the protection set can be reinstated if it is lost.
3. After separate approval to switch the live engine, install the reviewed file with an atomic replacement in the repository, verify its digest, and preserve the installed unit and timer schedules. Observe a successful `dry-run` and journal evidence before considering any future approval for deletion. Do not use the manual test as scheduled-execution acceptance.
4. On rollback, wait for any backup to finish and atomically restore the verified prior engine. Preserve the registry and all backups. Confirm the old engine checksum, timer status and installed `--retention dry-run` argument. The prior engine lacks registry enforcement and must remain in dry-run mode.

### Production Acceptance Record

The three approved registry entries matched their existing manifest hashes and payloads. The production read-only daily and weekly retention previews returned `[]` at current time and with a 90-day test horizon. The four existing backup manifests matched before and after deployment. No service start or deletion was used to test protection. Backend and kiosk retained their running processes, and live SQLite integrity, foreign keys, and all 7 sessions, 257 events, and 2 custom-wash records passed.

The installed engine SHA-256 is `025181f3ba01ee4de9552e4b6b5770dd93a20191a734ad4a425eaae2f9e4fd52`. The previous engine SHA-256 is `b8f448d95f2863f21e15c54c373682f427070ef579bc5f7928f3982f001c8710`. Deployment evidence is in `/home/admin/smart-wash-pro-backups/bravion-registry-deployment.X7QDsi.log`. The first scheduled run with the registry-enabled engine is pending separately.

For an independently approved engine rollback, run as `admin` in an idle window:

```bash
/usr/bin/python3 -IB /home/admin/smart-wash-pro-backups/bravion-registry-operator.ACwQTU/deploy-bravion-protected-registry.py --rollback-engine /home/admin/smart-wash-pro-backups/bravion-registry-rollback.3i25ffy6
```

The operator helper checks the current and saved engine hashes, verifies the unchanged dry-run service, and takes the shared lock before replacing the engine. The private rollback rehearsal restored the exact previous bytes without changing production. The command keeps the registry and all backup directories intact.

## Approved Deployment Reference

The original deployment installed and validated the reviewed service, ran manual backups, and enabled timers only after owner approval. The commands below are a deployment reference for a future, separately approved reinstallation; do not rerun the manual jobs to substitute for scheduled acceptance.

```bash
cd /home/admin/projects/smart-wash-pro
sudo install -o root -g root -m 0644 deployment/systemd/bravion-backup@.service /etc/systemd/system/
sudo install -o root -g root -m 0644 deployment/systemd/bravion-backup-{daily,weekly}.timer /etc/systemd/system/
sudo systemd-analyze verify --man=no /etc/systemd/system/bravion-backup-{daily,weekly}.timer
sudo systemctl daemon-reload
sudo systemctl start bravion-backup@daily.service
sudo systemctl start bravion-backup@weekly.service
sudo journalctl -u bravion-backup@daily.service -u bravion-backup@weekly.service
```

After verified manual restores and explicit scheduling approval, `sudo systemctl enable --now bravion-backup-daily.timer bravion-backup-weekly.timer` activates the reviewed timers. Verify with `systemctl list-timers 'bravion-backup-*'`. The persistent timers use 03:00 daily and Friday 04:00 in `Asia/Dhaka` and catch up on missed runs. The service runs as `admin`, requires the mount, and has a read-only system view apart from the dedicated backup mount and private temporary handling. To stop future runs, use `sudo systemctl disable --now bravion-backup-daily.timer bravion-backup-weekly.timer`; let any active backup job finish and retain the existing backup directories.
