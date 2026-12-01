# Phase 03.3 Raspberry Pi v2 telemetry acceptance

Status on 2026-12-01: **Live Raspberry Pi v2 telemetry acceptance passed** for all four gates (passive, RESET stale, restart recovery, USB disconnect and reconnect). Results are in "Live acceptance results" below. The release archive is preserved locally and on J: (see "Preserved Phase 03.3 release"). Commit and push await separate owner approval.

## Preserved Phase 03.3 release

The release `bravion-pi-v2-telemetry-phase03.3-20261201T190136Z` contains:

- the 19 verified staged sources;
- this document at its live-results version (before this section was added);
- the Phase 03.4 plan;
- the attached, Codex-passive and physical-run evidence;
- the final checks and the operator helper scripts.

| Check | Result |
|---|---|
| ZIP SHA-256 | `5ec5f5ee8556b7c04774eb4f3def4bf41b769d4374aa67a916218cc05a5a8813` (109,755 bytes) |
| Payloads, local and J: copies | 59/59 each verified against the release `SHA256SUMS` |
| Nested source manifest | 19/19 |
| Nested physical-evidence manifest | 13/13 |
| Sanitization scan | No LAN address, raw by-id serial, e-mail, key material or password |

- **Local copy:** `.bench-build\releases\bravion-pi-v2-telemetry-phase03.3-20261201T190136Z`, together with `VERIFICATION.json`.
- **J: copy:** created new at `J:\BRAVION-Backups\Pi-UART-Releases\bravion-pi-v2-telemetry-phase03.3-20261201T190136Z`.
- The Phase 03.2 release still matches its recorded hash, locally and on J:.

## Preserved release and baselines

The accepted release `bravion-esp32s3-n8r8-0.2.0-bench-20261201T161107Z` verified 43/43 payloads in both local and unique J: ZIPs. Archive SHA-256 is `ca8d0338635eb37c1e0e4c0ae15ed963c3fab7a311dfcc270a7ce9abf8728ce7`. Earlier releases, both factory images and both full v1 rollback snapshots matched their recorded hashes.

Windows COM6 closure was recorded by the completed runtime capture. A fresh process screen found no visible serial or flashing process. PnP showed healthy CP2102N `10c4:ea60`, masked Windows tag `8812c0f68ff4e369`, on COM6 and healthy COM1. The seven accepted artifacts matched again. The Pi baseline had the WaveShare USB touchscreen `0eef:0005`, root hubs, an available `cp210x` driver, and no CP210x bridge, serial node or active bench reader visible to `admin`. Both production services were healthy, with simulation mode and `hardware_connected=false`. The CSI camera remained enumerated. Sanitized baselines are under `.bench-build/phase-03.3-v2-pi-prep-1796141358535`.

The stage is `/home/admin/bravion-bench/phase-03.3-v2-pi-prep-1796141358535`, outside production. It retains the accepted v2 decoder and connection manager, v1 regression sources, golden fixtures, C encoder, offline tests and separate read-only serial bench runner. Validate all staged files with `sha256sum -c SHA256SUMS`.

## Read-only USB verification after transfer

1. The owner moves only the board's UART Micro-USB cable from Windows to the Pi. Keep the CSI camera attached. Keep the ESP32 native USB, external supply, sensors and actuators disconnected.
2. From the stage, run `bash firmware/bench-tools/pi_uart_preflight.sh --attached` and record the output. Compare it with the Pi baseline. Require a single new CP2102N `10c4:ea60`, `cp210x`, the accepted masked stable by-id tag `cf16249f2aac7352`, and the existing touchscreen. Check the link resolves to the assigned character device and records the permissions and effective `dialout` access. Record the assigned node without hardcoding it. Check no visible port holder, serial getty or ModemManager, and verify production health and simulation flags.
3. Confirm the corresponding USB removal on Windows by read-only PnP if still available. Keep the Windows COM1 baseline. Save both evidence snapshots with the by-id basename and USB serial redacted. End read-only acceptance before UART open.

### Verified post-connection results

At 22:23 Asia/Dhaka, Windows PnP confirmed the CP2102N removal and healthy COM1. The Pi USB delta contained exactly one addition, CP2102N `10c4:ea60` at bus port `1-2`, and no removals. The WaveShare touchscreen remained present. Kernel `cp210x` attached and the expected stable by-id tag `cf16249f2aac7352` resolved to `/dev/ttyUSB0`. Its ownership and mode were `root:dialout` and `0660`. The effective `admin` group list includes `dialout`, with read and write access verified from permissions.

The read-only holder probe returned `fuser` exit 1 with no diagnostics and no competing reader was visible to `admin`. ModemManager was inactive or unavailable, and the attached preflight found no active serial getty. This process check has unprivileged visibility. Kernel exclusive access will be verified when separately approved live open occurs.

The original staged manifest matched its recorded digest and all 19 staged files verified. The 31 offline tests and four shared C golden vectors passed again. The synthetic runner fixture also passed. The CSI Camera Module 3 Wide still reported `imx708_wide`, backend health was healthy, the kiosk service and touchscreen route passed, and production remained `mode=simulation` with `hardware_connected=false`. No UART open or camera image capture occurred. Sanitized evidence is in `.bench-build/phase-03.3-v2-pi-attached-1796142012411`.

## Live procedure, only after separate approval

Linux UART open or close may affect DTR/RTS and reset the ESP32. The runner requests kernel exclusive access, verifies it with `TIOCGEXCL`, and opens read-only at 115200 8N1 with software and hardware flow control disabled. It sends no UART bytes or reset commands. The operator handles each planned physical action in order. It records monotonic timestamps, sanitized events, frame byte lengths, per-frame CRC and masked boot session IDs. The accepted decoder remains unchanged.

### Start and passive capture

After approval and a fresh attached USB preflight, run the following on the Pi from the private staged files. Keep the terminal active so the serial session can be closed with Ctrl-C.

```bash
set -euo pipefail
umask 077
cd /home/admin/bravion-bench/phase-03.3-v2-pi-prep-1796141358535
sha256sum -c SHA256SUMS
bash firmware/bench-tools/pi_uart_preflight.sh --attached
run=$(mktemp -d "$PWD/live.XXXXXXXX")
printf 'passive\n' > "$run/phase"
printf 'Private active capture: %s\n' "$run"
timeout --signal=INT 25m python3 -B firmware/bench-tools/pi_v2_serial_bench.py --run-directory "$run"
```

Use a second terminal to watch `v2-uart-sanitized.jsonl`. Confirm a `port_opened` record for the verified tag, with exclusive read-only settings, and accepted protocol-2 frames. Require 12 consecutive frames for initial acceptance and continue uninterrupted to 100 consecutive frames. The first 100 frames take about 8 minutes 15 seconds from first to last. Each frame must pass CRC, fit within 192 bytes, retain one boot session, and advance sequence modulo uint32 with strictly increasing ESP32 uptime and host time. Require ESP32 intervals 4,500–5,500 ms and host intervals 4,000–6,000 ms. Verify four `N` sensor states and bounded internal/external heap tuples, including low-water and largest-free values at most current free. Treat missing, duplicate, malformed, unsupported or CRC-rejected telemetry as a stop during positive live acceptance. Use offline tests for negative inputs.

### RESET, stale and restart recovery

After recording `passive_frame_checkpoint` with count 100, set the active window from the second terminal. Set `run` to the printed private path first.

```bash
printf 'reset\n' > "$run/phase.next"
mv -- "$run/phase.next" "$run/phase"
```

Wait for `owner_action_window` with phase `reset`. Ask the owner to hold RESET/EN with the UART USB cable attached for 25 seconds, then release it. Confirm one stale state after the configured 15-second deadline and require `usb_present=true` and `current_invalidated=true`. Measure from the last valid frame to stale via `last_frame_to_stale_ns`. On release require a normal ROM boot, changed decoded boot-session identity, sequence zero and automatic online recovery. Measure from the observed ROM boot record to the first accepted heartbeat via `online_recovery.recovery_ns`. Require a 12-frame recovery checkpoint. The host observations timestamp the ROM log and decoded frames. They do not timestamp physical button movement.

### USB disconnect and reconnect

After the RESET recovery checkpoint, update the window to `usb_cycle` with the same atomic method. Wait for `owner_action_window`, then ask the owner to unplug the UART data cable from the Pi. Require `usb_removed` and `disconnected` with state offline before instructing the next action. Record their monotonic timestamps and the signed reader-offline minus sampled-sysfs-removal delta. The USB observation is sampled, so the signed delta represents ordering of the observed layers.

Ask the owner to reconnect the same UART cable to the same Pi USB port. Require the expected USB bridge to be observed on that bus port, the exact stable by-id tag, a fresh exclusive port open, a reconnected event and online recovery with a different boot session. The accepted decoder can join after sequence zero if boot frames were emitted before serial re-open. Require 12 consecutive recovered frames. Measure the observed USB-presence-to-port-open and USB-presence-to-first-valid-frame intervals using the monotonic records. Stop on unexpected physical events, inability to verify identity, faults or failed data acceptance.

### Close and preserve

After both recovery checkpoints, stop with Ctrl-C. Require `port_closed`, `operator_stopped` and absence of a bench process or a visible holder. A timeout is incomplete acceptance even if the port closed. Repeat production health and simulation GET checks, verify the CSI camera still enumerates and preserve the sanitized JSONL, checksums and results outside production. A partially executed or unexpected test is retained as evidence and requires review before any retry.

Malformed frames, CRC corruption, duplicate and wraparound are exercised by the offline fixtures only. The runner has no production connections.

## Live acceptance results (2026-12-01 UTC)

All live captures used the unmodified staged runner, with kernel exclusive read-only access at 115200 8N1 on stable tag `cf16249f2aac7352` (`/dev/ttyUSB0`, `root:dialout 0660`). No UART bytes were written. No firmware, eFuse, sensor, actuator, camera or production change occurred. Every value below comes from the sanitized monotonic records.

### Capture runs

| Run | Window (UTC) | Outcome | JSONL SHA-256 |
|---|---|---|---|
| Codex passive | ends 16:52:26 | Timeout with `port_closed` and `operator_stopped`. 300 consecutive frames, sequence 45–344, CRC 300/300. | `25d5cdcc6cc73eb7df31e9165b5cef4ead0912f79f466d1d246f49e7bf41ca27` |
| Run 1 | 16:52:40–17:37:50 | Passive and RESET gates passed. The usb_cycle window opened at 17:08:51, but the 45-minute timeout closed the port cleanly before the owner unplugged. USB gate **not captured**, so this run is incomplete. | `34412992a3613951f65b1878bf7ecd4e4ec731545320fbe8dcdae62209466626` |
| Run 2 | 18:30:22–18:40:20 | Passive 100 frames passed (sequence 3–102, no problems). An operator quoting error wrote `resetn` to the phase file. The runner's progression guard stopped with `acceptance_stop` after `port_closed`. No physical action had occurred. | `dc7b2fbacff08cd9bb40be5ed933cf678a56d483f7d889eca7b55572abe8262a` |
| Run 3 | 18:40:49–18:57:31 | All gates passed. Stopped by SIGINT (Ctrl-C equivalent) with `port_closed` and `operator_stopped`. No bench process or port holder remained. | `040a8f7915d0437b610f79ea4169b069446f65127a37ae08cfad70090be3cfc4` |

Opening and closing the port between runs 2 and 3 did not reset the ESP32. Session `686e9e67…` continued from sequence 121 to 129. After the run 2 incident, phase changes were made only through an uploaded script that validates the phase name and prints the file bytes.

### Gate A: passive capture

- **Codex run:** 300 consecutive CRC-valid frames.
- **Run 1:** reached the 100-frame checkpoint.
- **Runs 2 and 3:** each reached 100 consecutive frames. Run 2 spans sequence 3–102 over 495.0 s.
- **Frame checks:** ESP32 interval 5000 ms. Host interval 4999.9–5000.2 ms. Wire 132–139 bytes, at most 192. Four `N` sensor states. External state `A`. Internal heap 401519/369488/303104. External heap 8386308/8386308/8257536.

### Gates B and C: RESET stale detection and restart recovery

| Measure | Run 1 | Run 3 |
|---|---|---|
| Last valid frame to stale | 15.0316 s | 15.0319 s |
| `usb_present`, `current_invalidated` | true, true | true, true |
| ROM boot | `POWERON`, `SPI_FAST_FLASH_BOOT` | `POWERON`, `SPI_FAST_FLASH_BOOT` |
| New session, first sequence and uptime | `5a6dee24…`, 0, 46 ms | `2242c55b…`, 0, 46 ms |
| ROM boot to first accepted frame | 1.0371 s | 1.0372 s |
| 12-frame recovery checkpoint | yes (380 frames, CRC 380/380) | yes |

### Gate D: USB disconnect and reconnect (run 3)

| Record | Host monotonic (s) | Note |
|---|---|---|
| Last valid frame | 14550.4949 | session `2242c55b…`, sequence 24 |
| `disconnected` (state offline) | 14550.7844 | reader EIO/EOF |
| `usb_removed` | 14550.9849 | sampled sysfs presence |
| `usb_added` | 14599.0310 | same bus port, identity `10c4:ea60` |
| `port_opened` (fresh exclusive, read-only) | 14599.0668 | exact tag `cf16249f2aac7352` |
| `reconnected` | 14599.0669 | |
| First valid frame (`reboot`, online) | 14599.3035 | new session `9a9f057f…`, sequence 0, uptime 46 ms |
| 12-frame recovery checkpoint | 14654.2879 | sequence 0–36 before stop. CRC verified 33/33 on frames 0–32. |

- **Signed delta, reader-offline minus sampled-sysfs-removal:** −200.5 ms. The reader saw offline before the sampled removal.
- **USB presence to port open:** 35.8 ms.
- **USB presence to first valid frame:** 272.5 ms.
- USB power returning booted the ESP32 into a new session, so the decoder joined at sequence 0.

### Final checks after close (18:58Z)

- **Integrity:** 19/19 staged files verified. 31/31 offline tests and 4/4 C golden vectors passed. The synthetic adapter paths also passed.
- **Production services:** backend `/api/v1/health` healthy. Touchscreen HTTP 200. Kiosk active. Hardware status `mode=simulation`, `hardware_connected=false`.
- **Database:** live SQLite `data/smart_wash_pro.db` checked through a read-only snapshot: `integrity_check=ok`, 0 foreign-key violations, 7 sessions, 257 events, 2 custom-wash records.
- **Backups:** daily and weekly backup services last succeeded (exit 0). Timers are scheduled.
- **Camera:** still reports `imx708_wide`. No image was captured.
- **Production repository:** `main...origin/main` at `46658c9`, clean.

### Evidence and open items

Sanitized evidence is in `.bench-build/phase-03.3-v2-pi-physical-acceptance`:

- the three run JSONLs, gate reports, preflights and final checks;
- `SHA256SUMS` covering 13 files, verified again on Windows (13/13).

The Pi originals remain under the stage. The bundle contains no LAN address and no raw by-id serial.

### Procedural deviations (owner reviewed 2026-12-02)

| Item | Record |
|---|---|
| Run 1 timeout | The operator chose a 45-minute runner timeout. It elapsed while waiting for the owner's USB action. The port closed cleanly. The USB gate was not captured and run 1 counts as incomplete. Later runs used 120 minutes. |
| Run 2 phase-file quoting | PowerShell-to-SSH quoting turned `printf 'reset\n'` into the bytes `resetn`. The runner's progression guard stopped with `acceptance_stop` before any physical action. Phase changes afterwards used an uploaded script that validates the phase name and prints the file bytes. |
| Missing separate retry approval | Runs 2 and 3 started without the separate review this runbook requires after an incomplete or unexpected test. Run 2 followed the owner's cable reconnection. Run 3 followed directly after run 2. |
| Successful run 3 | Passed all four gates (see above) and was accepted by the owner. |

Evidence from all runs, including the failed ones, is kept. **For future tests, an unexpected failure or incomplete run must be reviewed by the owner before any retry.**

### Kiosk restart observation

The kiosk showed `NRestarts=1` for boot `e56a37fe…`. A read-only investigation found the following:

- The first instance exited 10.44 s after start with the shutdown launcher's generic `Kiosk enrollment unavailable`. This is consistent with its 10-second DevTools-pipe deadline, but the exact exception is unproven.
- Systemd restarted it within 5.3 s and it has been stable since.
- The clock-change evidence does not support an RTC cause. The NTP step came at 34.7 s, after both starts.

The details and recommendations are in `.bench-build/phase-03.3-v2-pi-physical-acceptance/kiosk-restart-investigation.md`. Nothing was changed.
