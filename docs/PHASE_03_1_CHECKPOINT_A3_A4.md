# Phase 03.1 Gates A3 and A4

Both gates use the Windows workstation. The production Pi stays simulation-only. Keep the bench board disconnected from sensors and the washer.

## A3 - Windows USB enumeration

Status: **PASS** on 2026-11-30. The CP2102N is present on `COM6` with PnP status `OK` and problem code `0`. The board remains connected through the UART Micro-USB connector.

1. With the board disconnected, run the enumeration script from the Windows workspace root and retain its output.
2. The owner connects only the board's `UART` Micro-USB connector with a known data cable. Leave the `USB` connector unconnected and leave BOOT and RESET untouched.
3. Run the script again. Expect exactly one new `10c4:ea60` CP2102N device with status `OK`, class `Ports` and a `COMn` name. Record its port designation and hashed instance tag. A native Espressif `303a:*` device appearing instead does not satisfy the UART gate.
4. If the owner disconnects the cable, run the script again to confirm the identified instance disappears. Final acceptance below records the attached device.

```powershell
powershell.exe -NoProfile -File .\firmware\bench-tools\esp32_identify_windows.ps1
```

The script reads Windows Plug and Play records. It does not open a COM or ttyUSB port. The CP2102N's DTR and RTS lines can drive ESP32-S3 EN (reset) and GPIO0 (boot) through the auto-program circuit, so keep terminal and serial tools closed during A3.

### 2026-11-30 pre-connection evidence

- At 09:40:50 Asia/Dhaka, Windows reported 19 present USB entries in the snapshot scope, one present port (`COM1`, Microsoft driver, `OK`, PnP problem code `0`), and zero `10c4:ea60` or `303a:*` devices. The process scan checked 338 process names and 183 readable command lines and found zero matches for active serial monitors or flashing tools. The standard sandbox denied WMI access, so the read-only snapshot used the authorized Windows user context.
- All eight accepted A2 artifacts matched their recorded sizes and SHA-256 digests. The enumeration script passed source and PowerShell AST review. It queries PnP records, hashes instance information, and formats output. It contains no serial calls, DTR/RTS operations, reset logic, or firmware tool invocation.
- Evidence is under `.bench-build\phase-03-1-a3-20261130T034050454Z`. `usb-com-before.json` retains only masked instance tags, safe metadata, and process match results. `accepted-firmware-hashes-before.txt` and `script-review.txt` record the remaining preflight checks.
- The Windows project workspace has no Git metadata. Working-tree and branch status cannot be established from this copy. The ESP-IDF source is a separate extracted release. The pinned ZIP checksum and all 16 symlink placeholders match A2. Each placeholder contains the target path, and the archive has no seventeenth symlink entry. See the [A2 acceptance record](PHASE_03_1_CHECKPOINT_A2.md).

### 2026-11-30 post-connection evidence

| Check | Before | After at 09:46:31 Asia/Dhaka |
| --- | --- | --- |
| Windows present PnP devices | 177 | 178 |
| Present USB entries | 19 | 20 |
| CP2102N bridge | Absent | Exactly one new `10c4:ea60`, reported as CP2102N |
| Present COM ports | `COM1` | `COM1` only, the pre-existing Microsoft serial port |
| Bridge driver and health | N/A | `Error`, PnP Code `28`, problem status `0xC0000490`, no driver provider, INF, service or assigned COM port |

The snapshot diff added one USB entry and removed none. A read-only recheck at 09:47:20 Asia/Dhaka found the same bridge status. The third-party driver inventory returned no Silicon Labs or CP210x metadata match. Windows problem status `0xC0000490` identifies a missing compatible driver, and Silicon Labs documents the VCP driver requirement. [Microsoft Code 28](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/cm-prob-failed-install) and [Silicon Labs CP210x VCP driver](https://www.silabs.com/software-and-tools/usb-to-uart-bridge-vcp-drivers).

The evidence directory contains `usb-com-after.json`, `usb-com-diff.json`, `usb-com-recheck.json` and `accepted-firmware-hashes-after.txt`. Shared records contain hashed instance tags and redact raw serial identifiers. All eight accepted A2 files matched the pre-connection SHA-256 and size. The reviewed enumeration script also matched its baseline SHA-256. The board remained attached for read-only PnP enumeration. Serial access, control-line operations and device reset were outside this run.

### 2026-11-30 approved VCP driver package

The owner approved the Silicon Labs CP210x Universal Windows VCP driver. The official download lists release `v11.6.0`. Its INF reports driver version `11.6.0.420` and provider `Silicon Laboratories Inc.`. The amd64 INF entry includes `10c4:ea60` and supports Windows 10 build 17134 and later. The target host is Windows 10 Pro 22H2 x64, build `19045.6466`. [Silicon Labs driver download page](https://www.silabs.com/software-and-tools/usb-to-uart-bridge-vcp-drivers?tab=downloads) and [official ZIP](https://www.silabs.com/documents/public/software/CP210x_Universal_Windows_Driver.zip).

The ZIP SHA-256 is `6d9259475219c8c6cc19512053e96d435ebbada3d90457fba7d49ee8d524ba98`. Windows Authenticode reported `Valid` for the timestamped catalog signed by `Microsoft Windows Hardware Compatibility Publisher`. SignTool kernel-policy verification passed for the catalog and for the catalog entries covering `silabser.inf` and `x64\silabser.sys`. Evidence is in `silicon-labs-vcp\driver-source-sha256.txt` and `silicon-labs-vcp\catalog-signature-verification.txt` under the A3 evidence directory.

The owner installed the verified INF in Administrator PowerShell. The owner reported PnPUtil exit code `0`, one package added, and published INF `oem69.inf`. Windows SetupAPI independently recorded a successful driver install for `10c4:ea60` and `oem69.inf` at 09:58:35 Asia/Dhaka.

### 2026-11-30 final acceptance

The 10:00:14 Asia/Dhaka read-only snapshot identified the same CP2102N instance as the initial USB snapshot. USB entries went from 19 to 20 and the port list went from `COM1` to `COM1` and `COM6`. The original `COM1` record matches the baseline, and `COM6` is unique.

| Check | Verified result |
| --- | --- |
| Bridge identity | CP2102N, VID/PID `10c4:ea60`, class `Ports` |
| Windows health | Status `OK`, problem code `0` |
| COM assignment | `COM6` |
| Installed driver | `Silicon Laboratories Inc.`, version `11.6.0.420`, published INF `oem69.inf` |
| Digital signature | Windows reports `IsSigned=True`. The installed catalog validates as `Microsoft Windows Hardware Compatibility Publisher`. |
| Exact installed package | The published INF and the Driver Store INF, catalog, and x64 binary match the verified package SHA-256 values. |
| Accepted A2 firmware | All eight sizes and SHA-256 digests match the original baseline. |

The evidence folder `silicon-labs-vcp` contains `driver-install-sanitized.json`, `usb-com-post-driver.json`, `a3-final-acceptance.json` and `accepted-firmware-hashes-post-driver.txt`. The install record separates the owner-reported PnPUtil exit code from the independent SetupAPI success record and omits raw hardware serial identifiers.

Final A3 verification used Windows PnP and driver metadata. It involved no serial port access, DTR/RTS operation, or reset. The board remains attached. A4 awaits separate owner approval.

## A4 - Chip, flash and eFuse identification

Status: **PASS** on 2026-11-30. The owner approved opening `COM6`, toggling DTR/RTS for ROM bootloader entry, the three read-only queries, and the normal-boot reset afterward.

### Execution and verification

The preflight matched the healthy CP2102N instance `10c4:ea60` on `COM6` to A3. The process screen found no active serial monitor or flashing tool. The installed Windows serial implementation opens ports exclusively, so the successful connections also confirmed the port was available before each reset. The eight A2 artifact sizes and SHA-256 digests matched before and after the run. The installed esptool and espefuse 5.7.0 help confirmed the command syntax.

| Operation | Execution | Native exit |
| --- | --- | ---: |
| `chip-id` | esptool with `--no-stub` | 0 |
| `flash-id` | esptool with `--no-stub` | 0 |
| `summary` | espefuse direct ROM access with 28 allowlisted memory and configuration fields | 0 |

Each operation used the explicitly selected `esp32s3` and `COM6` at 115200 baud, with `--before default-reset --after hard-reset`. The tools reported the RTS hard reset after each query. No RAM stub was uploaded. The post-reset PnP snapshot matched the original healthy `COM6` bridge. Application startup was outside this verification.

### Results against the N8R8 marking

| Check | Observed |
| --- | --- |
| Chip | ESP32-S3, QFN56, silicon revision v0.2 |
| CPU and features | Two primary Xtensa LX7 cores up to 240 MHz, low-power core, Wi-Fi, Bluetooth 5 LE, 40 MHz crystal |
| Physical flash | 8 MiB Quad SPI. Manufacturer ID `0x20` and device ID `0x4017` match XMC's XM25QH64C JEDEC entry. The ID does not distinguish all XMC part variants. |
| Memory supply | eFuse enables and forces the 3.3 V SPI supply |
| PSRAM metadata | Chip reports 8 MiB embedded PSRAM (`AP_3v3`). The eFuse capacity code is `1`, vendor `AP_3v3`, and temperature grade 85 °C. Octal SPI is specified for the N8R8 module. Runtime initialization and the startup memory test remain pending. |
| Secure Boot and Flash Encryption | Both disabled. The flash encryption counter and secure version are zero. |
| ROM download restrictions | Secure Download disabled. ROM download, USB Serial/JTAG download, and USB-OTG download are not disabled by their eFuses. Cache and manual-encryption disable flags are clear. |
| Other configuration | Hard and soft JTAG disable fields are clear, flash ECC is disabled, and the chip's embedded-flash capability and vendor fields are unpopulated. The external flash was identified separately by JEDEC. |

The observed memory capacity and flash type are consistent with the owner's ESP32-S3-WROOM-1-N8R8 marking. No unexpected security or memory configuration was found in the checked fields. [Espressif board and module table](https://docs.espressif.com/projects/esp-idf/en/v5.1/esp32s3/hw-reference/esp32s3/user-guide-devkitc-1.html) · [ESP32-S3 datasheet](https://documentation.espressif.com/esp32-s3_datasheet_en.pdf) · [XMC flash datasheet](https://www.xmcwh.com/uploads/800/XM25QH64C_Ver1.8.pdf) · [Espressif flash encryption reference](https://docs.espressif.com/projects/esp-idf/en/latest/esp32s3/security/flash-encryption.html).

Evidence is under `.bench-build\phase-03-1-a4-20261130T040801136Z`. `a4-acceptance.json` summarizes the result. The three `.sanitized.json` command records preserve exact arguments, timestamps, native exit codes, reset output and approved fields. The capture redacts MAC and device identifiers and excludes key blocks and other sensitive eFuse values. The raw eFuse output was held in memory. The bench remains disconnected from sensors and washer hardware.

A4 did not write or erase flash, modify eFuses, or change host or board security configuration. The separately approved backup, flash and runtime results are recorded in the [first firmware flash procedure](PHASE_03_1_FIRST_FIRMWARE_FLASH.md).
