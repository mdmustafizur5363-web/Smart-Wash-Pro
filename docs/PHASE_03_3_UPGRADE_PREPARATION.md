# Phase 03.3 controlled Windows firmware upgrade

Status on 2026-12-01: **Windows v2 firmware flash and runtime acceptance passed.** The isolated ESP32 is running `0.2.0-bench` on the verified N8R8 board. COM6 is closed. The original factory images and verified v1 rollback copies are preserved.

## Windows v2 runtime acceptance

After the owner's fresh physical isolation confirmation, Windows reverified the accepted CP2102N `10c4:ea60` on COM6, the seven v2 artifacts, both private v1 rollback copies, the archived v1 releases and both original factory images. The v1 and v2 partition table bytes matched. Fresh ROM entry at 115200 confirmed ESP32-S3 QFN56 rev v0.2, physical 8 MiB quad flash and the unchanged disabled security state.

One ROM-only flash at 115200 used the accepted DIO, 80 MHz, 8 MiB image arguments and the offsets `0x0`, `0x8000` and `0x10000`. Reported sector erase ranges matched the three approved ranges. The write and separate digest verification both exited 0. All three regions passed independent verification. The seven artifact hashes and sizes matched after flashing.

One normal reset started `0.2.0-bench`. Physical flash was 8,388,608 bytes by ROM flash-ID, and the bootloader declared 8 MiB. The Octal build initialized 8,388,608 bytes of PSRAM at 40 MHz, including the startup memory test and allocator registration.

| Check | Observed |
| --- | --- |
| Decoder and session | The accepted v2 decoder validated one boot session. Sanitized session tag `e8f8f25a49d6d7e6`. |
| Frames and timing | 12 consecutive protocol-2 frames, sequence 0–11. ESP32 uptime advanced from 46 to 55,041 ms. ESP32 intervals were 4,995–5,000 ms and Windows monotonic intervals 4,984.616–5,000.299 ms. |
| Wire size | 132–136 bytes including line ending, within the 192-byte limit. |
| Internal heap | 401,519 bytes free, 369,488-byte low-water mark and 303,104-byte largest free block. |
| External heap | 8,386,308 bytes free and low-water mark, with an 8,257,536-byte largest free block. |
| Sensor fields | Load, turbidity, water temperature and water level all reported `N` (not connected). The decoder exposed availability states only. |
| Faults and closure | Zero CRC failures, rejected frames or unexpected observations in the 56.149-second capture. One normal boot marker. The capture exited 0, COM6 closed and no bench serial process remained visible. |

Production backend and kiosk passed read-only checks. The CSI camera remained enumerated and production reported simulation with `hardware_connected=false`. The sanitized flash, digest, boot and telemetry evidence, and post-flash SHA-256 list are in `.bench-build/phase-03.3-v2-windows-acceptance-1796140959647`.

The owner reviewed and accepted this checkpoint on 2026-12-01. The verified v2 release, unique J: copy and separately gated Pi acceptance procedure are recorded in the [Pi v2 acceptance runbook](PHASE_03_3_PI_V2_ACCEPTANCE.md).

## Verified inputs

- Phase 03.1 `0.1.0-bench` firmware release: local and J: ZIPs match the accepted SHA-256, with 23/23 payloads verified per copy.
- Phase 03.2 UART release: local and J: ZIPs match the accepted SHA-256, with 22/22 payloads verified per copy. It preserves the v1 reader and acceptance evidence.
- Both private original factory images are exactly 8,388,608 bytes and match SHA-256 `21bb265bb68556dfb15a1265868ddd8cb6e4233d54729945216aa2c10be6755b`. These backups are separate from the new snapshot of the currently installed v1 firmware.
- All seven accepted v2 build artifacts and all 13 candidate source hashes matched. ESP-IDF v6.1.1 reports `v6.1.1-dirty` from the audited Windows archive. The installed esptool is 5.7.0. Both images passed offline image inspection. The app image is `0.2.0-bench`, ESP32-S3, 8 MiB DIO at 80 MHz. The effective configuration has Octal PSRAM at 40 MHz with startup initialization and memory test. Secure Boot and flash encryption are disabled in the candidate.
- The accepted v1 and v2 partition binaries are byte-identical. The table contains `nvs` at `0x9000` for 24 KiB, `phy_init` at `0xf000` for 4 KiB and a 1 MiB factory app at `0x10000`.

| Region | Offset | Sector-aligned range touched by v2 | Accepted v2 SHA-256 |
| --- | --- | --- | --- |
| Bootloader | `0x0` | `0x000000–0x005fff` | `eb7fe230488e8c2e04aa7592bfdf900e709d14f240d2a750f400f6ce94a36236` |
| Partition table | `0x8000` | `0x008000–0x008fff` | `7f00b6c042a89b15b0cac534f82ed988caf29278ff5700b0c511eb1b5bb7c820` |
| Application | `0x10000` | `0x010000–0x032fff` | `dd9bb7174391a8eb1265df4b09dfaac7e37b40fa75c7ec5a96efb38884b50fb0` |

## Protocol source review

The review covered the firmware application, portable encoder and header, Pi wire decoder, line framer, connection manager and fixtures. Windows and Pi both passed 31/31 offline Python tests. The Pi C encoder reproduced all four shared golden vectors, and an independent CRC calculation checked each frozen vector. The Windows first-boot observer passed a synthetic 12-frame replay and six rejection cases without using serial hardware.

- CRC-32/ISO-HDLC uses reflected polynomial `0xEDB88320`, initialization and final XOR `0xffffffff`, and check `0xcbf43926` for `123456789`. Coverage is the exact ASCII bytes from the initial `B` through the final sensor state. The asterisk, CRC digits and LF or CRLF are outside coverage.
- The maximum wire length is 192 bytes including terminator. The C encoder reserves room for CRLF conversion and returns zero for insufficient output capacity. The host retains at most 191 pending bytes and discards an oversized line through LF.
- Each boot draws a 128-bit session token using the ESP32-S3 hardware random generator with the internal entropy source temporarily enabled. The receiver recognizes a changed token as reboot and rejects the last eight retired tokens. An accidental repeat of the active token cannot be identified from token alone. The same-token sequence and uptime checks still reject duplicate, backwards and regressed samples. CRC and session tokens provide transport integrity and generation tracking. [Espressif random number generation](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-reference/system/random.html)
- Ordering uses uint32 modular differences. Delta zero is duplicate, deltas in the backwards half-range are out of order, and valid wrap advances normally if uptime increases. Invalid wire frames and rejected ordering cannot update freshness. A connection starts waiting and disconnect clears its sample and partial line. The monotonic 15-second deadline also makes `current()` return empty even before the next timer poll.
- Internal and external tuples report current free bytes, aggregate allocator low-water free bytes and largest free block for their byte-addressable heap capabilities. These are allocator counters. PSRAM startup test, installed capacity and exhaustive memory health are distinct checks. With unavailable or disabled external heap the metrics are absent. The four sensors expose availability enums and have no numeric fields or zero substitution.
- Firmware sends only telemetry and boot logs. The application has no UART receive command path, actuator output or washer control. The isolated decoder exposes events and has no production or actuator wiring. The v2 decoder explicitly rejects legacy `BRAVION_HB v=1`, and rollback uses the preserved v1 reader.

## Physical transfer and PnP gate

The Pi currently reports stable by-id tag `cf16249f2aac7352` resolving to `/dev/ttyUSB0`, `cp210x`, and no bench reader or port holder visible to `admin`. Backend and kiosk checks passed, with `mode=simulation` and `hardware_connected=false`. Windows baseline has COM1, zero attached CP210x bridges, and zero visible serial or flashing processes. Driver `oem69.inf` / `silabser.inf` from Silicon Laboratories version `11.6.0.420` remains installed with Microsoft Windows Hardware Compatibility Publisher as signer. Process screens have account-level visibility.

1. The owner transfers only the ESP32 UART Micro-USB data cable from Pi to Windows. Keep native USB, independent power, sensors, jumpers and actuator or washer hardware disconnected.
2. After the move, use PnP alone to require exactly one new `10c4:ea60` CP2102N, matching the accepted Windows instance tag `8812c0f68ff4e369`, PnP OK, problem code 0 and the expected signed driver. Record the current COM number, leaving COM1 alone. Re-run the visible process screen. Retain the sanitized USB delta.
3. Review the plan and obtain explicit authorization before the next step. Opening or closing the serial device can affect DTR/RTS. Entering the ROM bootloader and starting normal boot both reset the bench board.

### Read-only Windows transfer acceptance, 2026-12-01

The owner moved the UART Micro-USB cable from the Pi to Windows. The Windows USB delta contained one new healthy CP2102N `10c4:ea60`. Its masked instance tag matched `8812c0f68ff4e369`, the assigned port was COM6, PnP status was OK and problem code was 0. The signed driver matched `oem69.inf`, Silicon Laboratories 11.6.0.420, and COM1 remained OK. The Windows process screen found no visible competing serial operation.

The Pi showed no CP210x bridge, serial by-id link or ttyUSB node after removal. The CSI camera remained at `imx708_wide` and the USB touchscreen remained present. Backend and kiosk health checks passed and production stayed in simulation with `hardware_connected=false`. Descriptive evidence is preserved under `.bench-build/phase-03.3-camera-transfer-1796138141359`. COM6 remained unopened. The current firmware snapshot and all writes are pending approval.

## Preserve the currently installed 0.1.0-bench image

### First execution stopped at independent chip digest

The owner confirmed UART Micro-USB was the only connection. COM6 PnP identity, the seven accepted v2 hashes, both v1 release copies and both original factory images matched. ROM reported ESP32-S3 v0.2, 8 MiB quad flash with ID `20:4017`, and the accepted disabled security options. Independent checks matched all three installed v1 regions.

The ROM-only read returned 0 and yielded a private local file of 8,388,608 bytes in 976.5 seconds. Its host SHA-256 is `e1599f513164969b01bb63c8299cacb13fa37244935f9278db61591263a4055b`. The next esptool command returned 2 before a connected or digest comparison record appeared. It reopened the port at 115200 without resetting after the 460800-baud read. The installed esptool initially synchronizes at 115200 and its no-reset path leaves the ROM session active. A baud mismatch is the likely cause. The saved transcript does not include a confirmed fatal diagnostic or a chip digest mismatch.

The v1 rollback image was not copied to J:, and no v2 write or runtime capture was initiated. No further ROM commands were sent after the failure. Preserve the existing snapshot and sanitized evidence in `.bench-build/phase-03.3-v2-runtime-1796139033153`. After separate owner authorization, recheck the existing local SHA-256 and perform one verification with a fresh default-reset ROM entry at 115200. The historical successful factory backup used this re-entry when switching back from 460800. Require a successful full-region digest comparison before treating the existing image as a verified rollback backup.

### Resumed read-only backup verification passed

The owner authorized one non-writing verification of the preserved snapshot. PnP confirmed COM6, CP2102N `10c4:ea60`, masked instance tag match and problem code 0. The process screen found no competitor, and the Windows serial open succeeded exclusively. The previous transcript had reached the COM6 banner before exit 2, with no successful ROM connection or digest comparison recorded. This places the failure at serial open or ROM synchronization after the 460800-baud read. Reusing the loader at a different baud without resetting is the likely mechanism. The original fatal diagnostic was not preserved, so a definite underlying cause cannot be assigned retrospectively.

One fresh default-reset ROM entry at a consistent 115200 baud succeeded. esptool 5.7.0 used ROM `verify-flash` with flash settings kept, full range `0x00000000–0x007fffff`, and no flasher stub. Its ROM MD5 matched the host MD5 of the existing bytes, `798e48b19907550ee81e0e528128ad90`. The command exited 0. SHA-256 was used separately to verify host files.

The unchanged private local file and the create-new, flushed J: copy both measured 8,388,608 bytes and matched SHA-256 `e1599f513164969b01bb63c8299cacb13fa37244935f9278db61591263a4055b` before and after the normal boot check. The J: directory is `J:\BRAVION-Backups\ESP32-S3-V1-Rollback\phase-03.3-v1-verification-1796140555501`. Directory and file ACL checks limited access to the owner and SYSTEM. Both previous backup directories remain preserved.

One normal reset then produced `SPI_FAST_FLASH_BOOT`, reset reason `POWERON`, the `0.1.0-bench` startup message and v1 heartbeat sequence 0. The serial process exited. Sanitized ROM, copy and normal-boot receipts are in `.bench-build/phase-03.3-v1-verification-1796140555501`. The v2 write awaits separate approval.

After authorization, create a unique directory outside Git with inherited access removed and verified access limited to the owner and SYSTEM. Use a new file named `pre-v2-0.1.0-bench-8mib.bin`. Set `$snapshot` to that path and `$boardPort` to the reverified PnP COM name. Extract the verified Phase 03.1 ZIP to a new private directory and set `$v1` to its `images/n8r8` subdirectory. Recheck the ZIP and the extracted v1 payload hashes. Commands in this runbook are sequential gates. Capture native exit codes, and retain only sanitized summaries of esptool output. Mask MAC addresses, COM instance identifiers and private paths.

```powershell
$python = 'C:\BRAVION-Dev\esp\tools\python_env\idf6.1_py3.14_env\Scripts\python.exe'
$v2 = (Resolve-Path '.bench-build/phase-03.3-build-46658c9/artifacts').Path
if (-not $snapshot -or (Test-Path -LiteralPath $snapshot)) { throw 'Provide a new private backup path.' }
if (-not $boardPort -or $boardPort -eq 'COM1') { throw 'Reverify the CP2102N COM port.' }
$rom = @('--chip','esp32s3','--port',$boardPort,'--after','no-reset','--connect-attempts','1','--no-stub')

# Enter ROM once and require the known 8 MiB Quad SPI flash ID 20:4017.
& $python -m esptool @rom --before default-reset --baud 115200 flash-id
if ($LASTEXITCODE) { throw 'ROM flash identity check failed.' }
& $python -m esptool @rom --before no-reset --baud 115200 get-security-info
if ($LASTEXITCODE) { throw 'ROM security query failed.' }

# While still in ROM, verify the current accepted v1 build before reading the snapshot.
& $python -m esptool @rom --before no-reset --baud 115200 verify-flash --flash-mode dio --flash-size 8MB --flash-freq 80m 0x0 "$v1/bootloader/bootloader.bin" 0x8000 "$v1/partition_table/partition-table.bin" 0x10000 "$v1/bravion_esp32s3_bench.bin"
if ($LASTEXITCODE) { throw 'Installed image does not match the accepted v1 regions.' }

# ROM-only whole-flash read and a separate on-chip digest comparison.
& $python -m esptool @rom --before no-reset --baud 460800 read-flash --flash-size 8MB --no-progress 0x0 0x800000 $snapshot
if ($LASTEXITCODE -or (Get-Item -LiteralPath $snapshot).Length -ne 8388608) { throw 'Backup read or length failed.' }
$snapshotSha = (Get-FileHash -LiteralPath $snapshot -Algorithm SHA256).Hash.ToLowerInvariant()
# Re-enter ROM at its initial baud after the earlier 460800 baud session.
& $python -m esptool @rom --before default-reset --baud 115200 verify-flash --flash-mode keep --flash-size keep --flash-freq keep 0x0 $snapshot
if ($LASTEXITCODE -or (Get-FileHash -LiteralPath $snapshot -Algorithm SHA256).Hash -ne $snapshotSha) { throw 'Backup digest gate failed.' }
```

Require the expected flash ID and the A4 security state before running region checks. Secure Boot, Flash Encryption and Secure Download were disabled at A4. Record three v1 matched-region digest results, the exact 8 MiB length, a full-region ROM digest match and a repeated host SHA-256. Record the snapshot hash, size, digest-match result and ACL. The accepted historical ROM backup used the same 460800 read rate. Retain the snapshot privately. Stop on unsupported ROM-only operations or on identity, security or backup mismatch. A RAM stub requires separate approval.

## Upgrade and independent region verification

After separate write approval, recheck the existing verified rollback receipts and both private SHA-256 values. Rehash the seven v2 files against the accepted build manifest. The board is in normal v1 boot after backup acceptance, so start a fresh ROM session at 115200 with the read-only flash-ID and security commands above. Confirm the identity and security state before writing. The generated configuration selects a stub and automatic reset by default. Use generated offsets and image settings with explicit ROM-only and no-reset behavior after that fresh entry. The 115200 baud write touches only the three sector ranges listed above.

```powershell
& $python -m esptool @rom --before no-reset --baud 115200 write-flash --flash-mode dio --flash-size 8MB --flash-freq 80m --no-progress 0x0 "$v2/bootloader/bootloader.bin" 0x8000 "$v2/partition_table/partition-table.bin" 0x10000 "$v2/bravion_esp32s3_telemetry_bench.bin"
if ($LASTEXITCODE) { throw 'Write failed. Stop for review.' }
& $python -m esptool @rom --before no-reset --baud 115200 verify-flash --flash-mode dio --flash-size 8MB --flash-freq 80m 0x0 "$v2/bootloader/bootloader.bin" 0x8000 "$v2/partition_table/partition-table.bin" 0x10000 "$v2/bravion_esp32s3_telemetry_bench.bin"
if ($LASTEXITCODE) { throw 'Independent region verification failed.' }
```

Require three independent digest matches with the exact expected addresses and retain the sanitized verification record and native exit codes. Use sector erases implicit in these writes. Keep full-chip erase, force options, security changes and eFuse actions outside the procedure.

## Windows first-boot capture

Run the prepared observer only after independent region verification. It configures 115200 8N1 with flow control disabled. It verifies the accepted decoder hash and records sanitized results, including monotonic host timestamps, decoded heap metrics and a masked session tag. It uses bounded reads and sends no UART data.

```powershell
$bench = '.bench-build/phase-03.3-upgrade-preparation'
$decoder = '.bench-build/source-phase03-20261130T114321Z/firmware/bench-tools/pi_uart_telemetry.py'
$record = '.bench-build/phase-03.3-build-46658c9/BUILD-ACCEPTANCE.json'
& $python -B "$bench/capture_v2_windows.py" --port $boardPort --decoder $decoder --build-record $record --evidence $newRuntimeJson
```

Use a new `$newRuntimeJson` and watch for `CAPTURE_READY`. When the operator confirms capture is active, the owner presses and releases RESET/EN once to boot normally, keeping BOOT released. Serial open can already cause a transition. If the normal boot is already in the capture, allow it to finish before any manual activity. Require one normal SPI flash boot, v2 application startup, the PSRAM startup test, nonzero internal/external byte-addressable free heap with valid tuple bounds, four `N` sensor states, one session, valid CRC on every frame, and sequence 0–11 with increasing uptime and about five seconds between frames. Stop on panic, watchdog, brownout, second boot, version mismatch or timeout. Capture closure and the native exit code are part of the record.

## Rollback to 0.1.0-bench after approval

On a failed upgrade or runtime acceptance, stop and obtain separate rollback approval. Close the monitor, reverify the endpoint and the pre-v2 snapshot size and SHA-256. Restore only the three sector ranges the upgrade can change, using exact data from the snapshot. The following offline split writes new private files and never edits the backup. The ranges are six bootloader sectors, one partition sector and 35 app sectors.

```powershell
@'
import sys
from pathlib import Path

image = Path(sys.argv[1]).read_bytes()
assert len(image) == 8388608
root = Path(sys.argv[2])
for name, start, end in (
    ("boot-sectors.bin", 0x0, 0x6000),
    ("partition-sector.bin", 0x8000, 0x9000),
    ("app-sectors.bin", 0x10000, 0x33000),
):
    with (root / name).open("xb") as output:
        output.write(image[start:end])
'@ | & $python - $snapshot $rollbackPrivateDir
if ($LASTEXITCODE) { throw 'Rollback split failed.' }
```

After rollback approval and re-entry to the verified ROM, write and check the slices with the original headers retained. Use the same read-only ROM flash-ID and security gates before the rollback write.

```powershell
$slices = @('0x0',"$rollbackPrivateDir/boot-sectors.bin",'0x8000',"$rollbackPrivateDir/partition-sector.bin",'0x10000',"$rollbackPrivateDir/app-sectors.bin")
& $python -m esptool @rom --before no-reset --baud 115200 write-flash --flash-mode keep --flash-size keep --flash-freq keep --no-progress @slices
if ($LASTEXITCODE) { throw 'Rollback write failed.' }
& $python -m esptool @rom --before no-reset --baud 115200 verify-flash --flash-mode keep --flash-size keep --flash-freq keep @slices
if ($LASTEXITCODE) { throw 'Rollback slice verification failed.' }
& $python -m esptool @rom --before no-reset --baud 115200 verify-flash --flash-mode keep --flash-size keep --flash-freq keep 0x0 $snapshot
if ($LASTEXITCODE) { throw 'Full pre-upgrade snapshot comparison failed.' }
```

A mismatch outside the verified touched ranges requires diagnosis and separate authorization. Verify one normal boot with the v1 heartbeat format and the preserved v1 reader. The historical original factory image stays in its own private backup and is a separate recovery target.
