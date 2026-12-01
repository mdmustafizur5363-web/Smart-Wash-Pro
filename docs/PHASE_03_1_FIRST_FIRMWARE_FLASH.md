# Phase 03.1 First Firmware Flash Procedure

Status: **PASS**, reviewed and accepted by the owner on 2026-11-30. The original backup, J: copy, first N8R8 flash and first boot verified successfully. Recovery remains an unexecuted, separately authorized operation.

The 2026-11-30 preflight matched the healthy CP2102N at `10c4:ea60` on `COM6` to A4, found no active serial or flashing process in the process screen, and matched all eight A2 SHA-256 digests. Offline inspection confirmed the accepted N8R8 bootloader, partition table and application, including offsets, image metadata and effective sdkconfig. The owner confirmed that UART Micro-USB to Windows is the board's only connection. The live ROM flash ID matched A4 at 8 MiB Quad SPI.

Preflight evidence is in `.bench-build\phase-03-1-first-flash-20261130T084551122Z`.

## Acceptance results

The ROM-only backup covered the entire 8 MiB original flash. The private local image is exactly 8,388,608 bytes and matched the chip ROM digest. Its SHA-256 is `21bb265bb68556dfb15a1265868ddd8cb6e4233d54729945216aa2c10be6755b`. The flushed copy in a new private `J:\BRAVION-Backups\ESP32-S3-Original-Firmware` child directory matched the length and SHA-256 before the write and after runtime acceptance. Both files are outside Git with owner and SYSTEM access. No prior backup was overwritten.

One ROM-only write at 115200 baud was performed with the accepted N8R8 image. The write and the independent ROM verification each exited `0`. Both verified the bootloader at `0x0000`, partition table at `0x8000` and application at `0x10000`. The actual sector erases were `0x00000000–0x00005FFF`, `0x00008000–0x00008FFF` and `0x00010000–0x00032FFF`. All eight A2 artifact sizes and digests still matched.

| Runtime check | Observed at 115200 baud |
| --- | --- |
| Normal boot and application | One `SPI_FAST_FLASH_BOOT` followed by `bravion_esp32s3_bench` version `0.1.0-bench` |
| Chip and physical flash | ESP32-S3 revision v0.2, two CPU cores, 8,388,608-byte flash |
| Octal PSRAM | Initialized at 40 MHz, 8,388,608 detected bytes, IDF startup SRAM memory test passed |
| Heap | 418,908 bytes of logged internal boot regions, 8,388,608-byte external pool, and 8,787,843 bytes of aggregate free heap in every heartbeat |
| Heartbeat | 12 consecutive `v=1` frames, sequences `0–11`, 4,999–5,000 ms between frames |
| Faults | No panic, watchdog reset, brownout, boot loop, unexpected restart or PSRAM initialization failure in the 56.17-second capture |

The PSRAM startup test and capacity report are runtime acceptance evidence. Long-duration stress, retention and thermal testing remain outside this checkpoint. The final read-only PnP check confirmed the original bridge was still healthy on `COM6`. UART capture was closed. The firmware remains isolated and bench-only.

The evidence directory contains `first-flash-acceptance.json`, `factory-backup-verification.json`, `factory-backup-j-verification.json`, `bench-write-commands-sanitized.txt` and `uart-first-boot-sanitized.txt`. Backup manifests give the exact owner-private paths. Shared records contain no raw factory firmware contents.

## Preserved firmware release

Release `bravion-esp32s3-n8r8-0.1.0-bench-20261130T103637Z` contains the reviewed firmware source, both accepted configurations, only the tested N8R8 binaries, generated flash arguments, toolchain metadata, redacted evidence, recovery instructions, and `SHA256SUMS`. All 23 payload files were verified inside the ZIP. The verified release ZIP and sidecar were copied to a new directory beneath `J:\BRAVION-Backups\ESP32-S3-Firmware-Releases` and rehashed there.

ZIP SHA-256 `e9c975db33af4d2c78d12315ef04098918a8dd0d95d80384bc4f8a8084f23500`. The verified factory firmware remains in the separately protected local and J: copies.

The next stage is the [Phase 03.2 UART bench](PHASE_03_2_UART_BENCH.md).

## Selected hardware and build

Use the isolated ESP32-S3-WROOM-1-N8R8 board already identified through the UART Micro-USB connector. A4 confirmed the ESP32-S3 QFN56 revision v0.2, 8 MiB Quad SPI flash and 8 MiB PSRAM capability metadata. Runtime PSRAM acceptance occurs during this procedure. Reconfirm that the Windows CP2102N instance matches A3/A4 `10c4:ea60`, PnP `OK` with problem code `0`, and the current `COM6` assignment. Screen for serial monitors and require esptool's exclusive port open. Keep the bench disconnected from sensors, the washer and production equipment. [A3 and A4 record](PHASE_03_1_CHECKPOINT_A3_A4.md).

Use the accepted A2 **N8R8** directory `.bench-build\phase-03-1-a2-20261130T032209961Z\bravion_esp32s3_bench-n8r8`. The generated flash arguments specify 8 MiB flash, DIO at 80 MHz, and a single factory application. This image enables Octal PSRAM at 40 MHz, PSRAM boot initialization and the startup memory test. Its effective configuration disables secure boot, flash encryption and the factory-reset feature.

| Offset | Accepted binary | Size in bytes | SHA-256 |
| --- | --- | ---: | --- |
| `0x0000` | `bootloader\bootloader.bin` | 20,656 | `177487295e59ccb1a174bb6791189b56b8113aa8323aeafa76c80263cbf3cdc8` |
| `0x8000` | `partition_table\partition-table.bin` | 3,072 | `7f00b6c042a89b15b0cac534f82ed988caf29278ff5700b0c511eb1b5bb7c820` |
| `0x10000` | `bravion_esp32s3_bench.bin` | 140,592 | `e93ea6f13d54ae36154a62506481d29d0b8beb559aeea212a0fd8bcfb1134f5c` |

## Flash procedure after approval

1. Verify all eight A2 artifact sizes and SHA-256 digests against the acceptance record. Check the target image headers offline and compare the three offsets and flash settings with the saved `flasher_args.json`.
2. Confirm the expected A4 security state and current physical isolation. Read and verify the full original flash using the backup gate below. Create and verify the private J: copy before writing. Stop on a failed backup or copy, or on a memory, security, or port mismatch.
3. From the Windows workspace root, run the following once with the reverified port. Use the installed esptool 5.7.0, ROM-only mode and the specified three binaries. Keep the full flash erase, force override, encryption switches and security or eFuse operations outside the command. The write erases the necessary sectors for these three binaries.
4. Record both native exit codes and the sanitized transcript. Require successful digest verification at all three offsets. Leave the ROM bootloader active until the UART capture is ready for the normal boot reset. If any write, digest check or reset fails, stop for review before attempting a recovery.

```powershell
$python = 'C:\BRAVION-Dev\esp\tools\python_env\idf6.1_py3.14_env\Scripts\python.exe'
$boardPort = 'COM6'
$build = (Resolve-Path -LiteralPath '.bench-build\phase-03-1-a2-20261130T032209961Z\bravion_esp32s3_bench-n8r8').Path

& $python -m esptool --chip esp32s3 --port $boardPort --baud 115200 --before default-reset --after no-reset --connect-attempts 1 --no-stub write-flash --flash-mode dio --flash-size 8MB --flash-freq 80m --no-progress 0x0000 "$build\bootloader\bootloader.bin" 0x8000 "$build\partition_table\partition-table.bin" 0x10000 "$build\bravion_esp32s3_bench.bin"
$flashExit = $LASTEXITCODE
if ($flashExit -ne 0) { throw "First flash failed (exit $flashExit). Stop for review." }

& $python -m esptool --chip esp32s3 --port $boardPort --baud 115200 --before default-reset --after no-reset --connect-attempts 1 --no-stub verify-flash --flash-mode dio --flash-size 8MB --flash-freq 80m 0x0000 "$build\bootloader\bootloader.bin" 0x8000 "$build\partition_table\partition-table.bin" 0x10000 "$build\bravion_esp32s3_bench.bin"
$verifyExit = $LASTEXITCODE
if ($verifyExit -ne 0) { throw "Flash verification failed (exit $verifyExit). Stop for review." }
```

## First boot and runtime acceptance after approval

Open the approved UART console only after the flash tool releases it. With the capture active, issue one normal reset to start the app and capture its startup. The monitor's `--no-reset` option allows the reset to be timed after the capture starts. Windows serial open can still affect modem-control lines. Preserve a sanitized log and close the monitor after sampling.

```powershell
& $python -m esp_idf_monitor --port $boardPort --baud 115200 --no-reset "$build\bravion_esp32s3_bench.elf"
```

Require the following:

- The firmware identifies itself as `bravion_esp32s3_bench` version `0.1.0-bench` and reports the same chip revision and two CPU cores.
- The application reports physical flash of `8388608` bytes and an image setting of `8MB`.
- Startup reports `SPI SRAM memory test OK` and the application reports `PSRAM initialized: 8388608 bytes (octal mode build)`. A PSRAM warning, absent initialization, a different capacity, or a memory-test failure blocks acceptance. The startup test provides a boot-time check. Comprehensive memory stress, retention, temperature and long-duration tests are separate.
- Capture at least 12 consecutive `BRAVION_HB v=1` frames with incrementing sequence numbers and roughly five seconds between uptime readings. A panic, watchdog reset, brownout, unexpected restart, or non-consecutive frame blocks acceptance.
- Report the internal heap regions and the external heap pool registered at boot when logged. The accepted heartbeat exposes aggregate free heap. Allocator pool sizes at boot and aggregate free heap have different meanings.

The A4 eFuse report establishes the PSRAM capability. These boot and heartbeat checks establish acceptance of the actual flashed N8R8 image. [A2 build record](PHASE_03_1_CHECKPOINT_A2.md).

## Original factory backup gate

Use esptool 5.7.0 in ROM-only mode. ESP32-S3 inherits the 64-byte ROM flash reader, and the read can take several minutes. Recheck the physical 8 MiB flash ID before acquiring `0x0` through `0x7FFFFF`. Keep the ROM loader active until the private file is verified. An unsupported ROM read stops the procedure pending separate approval for a RAM-resident stub.

Store the binary in an owner-private, ACL-restricted directory outside Git. Verify that the file is exactly 8,388,608 bytes and that the full-region ROM digest matches it. Record and recheck SHA-256. Copy the verified binary into a new owner-private directory under `J:\BRAVION-Backups\ESP32-S3-Original-Firmware` using create-new semantics. Flush the copy and re-read it to verify its length and SHA-256. The write gate requires fresh confirmation of both copies. Shared evidence contains size, digests, and sanitized tool status. Keep the binary and its contents private. [Espressif ROM read options](https://docs.espressif.com/projects/esptool/en/latest/esp32s3/esptool/basic-commands.html#read-flash-contents-read-flash).

## Original firmware recovery plan

This is a documented recovery procedure. Obtain separate explicit approval before any recovery write.

1. Reconfirm the same isolated board, current CP2102N port, physical flash ID and capacity, and the original A4 security state. Close UART monitors.
2. Verify that the private image is exactly 8,388,608 bytes and matches the recorded SHA-256. Keep the backup and the recovery transcript in private storage.
3. For an approved full restore, use esptool 5.7.0 in ROM-only mode at 115200 on the reverified port. Write that single image at `0x0` with `--flash-mode keep --flash-size keep --flash-freq keep`, retaining the image headers. This replaces the whole represented flash region through normal sector writes. Keep standalone erase, force, and encryption overrides out of the procedure.
4. Verify the full range with `verify-flash` at `0x0` and the same `keep` settings. Reset into normal boot after verification. Check the original boot behavior without sharing raw UART data. Stop on any mismatch or write, digest, or boot error.
