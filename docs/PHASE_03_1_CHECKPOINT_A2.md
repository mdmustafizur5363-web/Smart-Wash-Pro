# Phase 03.1 Checkpoint A2 - ESP32-S3 build-only acceptance

Date: 2026-11-30 (Asia/Dhaka)

## Takeover and corrections

The initial Windows PowerShell 5.1 attempt stopped when ESP-IDF informational stderr was treated as a terminating error. The existing corrected build completed both profiles. Its outputs and reports are preserved under `C:\BRAVION-Dev\build`. The initial attempt's process exit code was not captured in the retained evidence. The corrected run's report shows success for both profiles and only records success after checking the native exit code.

Source review found that `esp_flash_get_size()` returns the configured image size for the initialized default chip. The bench now uses `esp_flash_get_physical_size()` for detected capacity and logs the configured size separately. ESP-IDF minimal build mode selects the components required by the bench application. The software console stays on UART0 at 115200 baud. The N8R8 build logs PSRAM size when initialized and emits an explicit warning when initialization is unavailable.

The build runner keeps each invocation in a fresh timestamped directory. It records per-profile native exit codes, effective settings, partition parsing, complete offline image metadata, and SHA-256 digests. Its process exit is nonzero if a build, partition parsing, or image inspection fails.

## Toolchain and extracted source

| Tool | Verified version |
| --- | --- |
| ESP-IDF | v6.1.1, source revision `051e4c4eb20346e043cdd47bc388fde75ff8af63` |
| Xtensa GCC | 15.2.0, crosstool-NG `esp-15.2.0_20251204` |
| Isolated Python | 3.14.5, `idf6.1_py3.14_env` |
| CMake | 4.0.3 |
| Ninja | 1.12.1 |
| esptool | 5.7.0 |
| Windows PowerShell | 5.1.19041.6456 |

The retained release ZIP's SHA-256 is `07572e75dd4ea96aea493af1614f3314ea90c5e205259b485d2c809e8d45986d`. It matches the retained checksum file and the [published release asset digest](https://github.com/espressif/esp-idf/releases/expanded_assets/v6.1.1).

The ZIP has exactly 16 POSIX symlink entries and no duplicate member names. The extracted tree has 16 matching ordinary files containing the link target strings. The target files exist. Fifteen entries are shell aliases for the IDF-as-library examples, and one is the NimBLE RIOT `npl_sycfg.h` alias. The archive and extraction inventory contain no seventeenth symlink entry. The handover count of 17 creation failures cannot be reproduced from the retained evidence. A size and ZIP CRC audit found zero mismatches in all 31,794 regular files outside `.git` and the 16 symlink placeholders. The clean builds establish that this extracted tree is sufficient for both bench profiles. The example and NimBLE RIOT aliases still require a symlink-capable extraction if those targets are needed.

The prior owner-context tool audit detected the bundled `esp-clangd`. The sandbox account could not read its executable directory. The acceptance run used Espressif's process-local `IDF_SKIP_TOOLS_CHECK=1` setting and verified that Python, GCC, CMake and Ninja resolved under the isolated installation. clangd is an editor language server and was not used by either firmware build. No installation, download, or persistent toolchain settings change was required.

## Reproduce on Windows

From the workspace root with the existing `C:\BRAVION-Dev\esp` installation, run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\firmware\bench-tools\build_bench_firmware.ps1
```

The default output parent is `C:\BRAVION-Dev\build`. Supply `-OutputRoot` for a different writable parent. The accepted sandbox run used `.bench-build` in the workspace. It also set `IDF_SKIP_CHECK_SUBMODULES=1` for the verified release archive and permitted Git to read that exact archive tree via the process-level `safe.directory` option. Environment changes stayed in the process. The script uses pinned tools, fresh configurations, the existing release source, and no compiler cache. Compiler inputs and configuration can be reproduced. Image hashes identify the recorded artifacts and may differ on rebuilds with different embedded build timestamps.

## Accepted outputs

The PowerShell runner returned `0`. Both profiles returned `0` from `idf.py build` and the partition parser. All four offline `image-info` calls returned `0`.

| Profile | Flash image settings | PSRAM | Bootloader | App binary | Factory partition free |
| --- | --- | --- | ---: | ---: | ---: |
| Smoke | 2 MiB, DIO, 80 MHz | Disabled | 20,656 bytes | 133,856 bytes | 914,720 bytes (87.23%) |
| N8R8 | 8 MiB, DIO, 80 MHz | Octal, 40 MHz, boot init, warn if unavailable | 20,656 bytes | 140,592 bytes | 907,984 bytes (86.59%) |

Both profiles use the same partition table.

| Entry | Offset | Size |
| --- | ---: | ---: |
| Partition table image | `0x8000` | 3,072-byte binary |
| NVS data | `0x9000` | 24 KiB |
| PHY initialization data | `0xF000` | 4 KiB |
| Factory application | `0x10000` | 1 MiB |

The bootloader starts at `0x0` and fits with 12,112 bytes remaining before the partition table. The application and bootloader headers agree with their profile's flash settings. Offline esptool confirmed chip ID 9 (ESP32-S3), valid checksums and valid validation hashes for all four images. Both applications identify themselves as `bravion_esp32s3_bench` version `0.1.0-bench`.

An independent offline pass cross-checked both sdkconfig files, generated flash arguments, partition tables, image headers and digests. It checked the application ELF files for the physical flash query and heartbeat markers, expected PSRAM symbols and the failure message in N8R8, and the absence of selected radio initialization, GPIO output, flash write, NVS write and OTA write symbols. Runtime behavior and installed memory capacity remain pending hardware verification.

Each final build logged zero compiler warnings and zero compiler errors, one upstream CMake object-path length warning in the ESP-IDF mbedTLS component, and 14 occurrences of upstream Kconfig hex-literal deprecation notices. PowerShell also logged ESP-IDF's informational stderr during activation. The ESP-IDF version in the accepted images is `v6.1.1-dirty`. The top-level SDK Git diff listed 101 Windows executable-mode differences and zero tracked changes when Unix file-mode detection was disabled. No persistent Git setting was changed.

## SHA-256 and paths

Evidence root: `C:\Users\Moin\Smart-Wash-Pro-Codex\.bench-build\phase-03-1-a2-20261130T032209961Z`. Each profile has its own `bravion_esp32s3_bench-<profile>` directory and sibling log. `BUILD-REPORT.txt` contains effective sdkconfig excerpts and full esptool output. `INDEPENDENT-VERIFY.txt` records the cross-check.

| Profile | Artifact | SHA-256 |
| --- | --- | --- |
| smoke | `bravion_esp32s3_bench.bin` | `775e097994b307bea9b69abef5e3a14589a62694cf6c1709ad06d8a964c0425d` |
| smoke | `bootloader/bootloader.bin` | `f17bc3e70c5d245564f9e667e246b2c76f1300ec55efe29096fffecf3047b64e` |
| smoke | `partition_table/partition-table.bin` | `7f00b6c042a89b15b0cac534f82ed988caf29278ff5700b0c511eb1b5bb7c820` |
| smoke | `bravion_esp32s3_bench.elf` | `50eb825f9be1ca88a483adc6a56e175c8f1179e851e044b27bafddf24f854b89` |
| n8r8 | `bravion_esp32s3_bench.bin` | `e93ea6f13d54ae36154a62506481d29d0b8beb559aeea212a0fd8bcfb1134f5c` |
| n8r8 | `bootloader/bootloader.bin` | `177487295e59ccb1a174bb6791189b56b8113aa8323aeafa76c80263cbf3cdc8` |
| n8r8 | `partition_table/partition-table.bin` | `7f00b6c042a89b15b0cac534f82ed988caf29278ff5700b0c511eb1b5bb7c820` |
| n8r8 | `bravion_esp32s3_bench.elf` | `8acea466445f146c564533d2e75b62e563cb9d110e7a79c1a103dc13112fa5c0` |

A3 Windows Plug and Play enumeration and the separately approved A4 ROM bootloader identification are prepared in the [A3 and A4 runbook](PHASE_03_1_CHECKPOINT_A3_A4.md). Neither hardware gate was executed.
