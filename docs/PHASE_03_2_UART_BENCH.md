# Phase 03.2 Raspberry Pi UART bench

Status: **Final acceptance approved by the owner on 2026-11-30.** USB and passive live UART passed with 96 consecutive heartbeats. Offline regression passed 14/14 and controlled live fault acceptance passed 4/4. The isolated reader closed cleanly and production remained healthy and simulation-only.

The accepted release `bravion-pi-uart-phase03.2-20261130T115051Z` contains the accepted reader, tests, reproduction instructions, sanitized evidence and `SHA256SUMS`. All 22 payloads passed validation in both the local ZIP and its new `J:\BRAVION-Backups\Pi-UART-Releases` copy. The ZIP SHA-256 is `231bec6fec2bf7c1b8ab7e3dd12562e785e422ef0a9fa1851d65e1931cb2e76c`. The preserved Phase 03.1 release and private factory backups were rehashed locally and on J:.

## Verified pre-connection baseline

- Windows reported the previously accepted CP2102N on `COM6`. The first-boot capture had closed, and the process screen found no active serial monitor or flashing command. All eight accepted A2 artifacts and both private 8,388,608-byte factory backup copies matched their recorded SHA-256 values.
- Pi hostname `bravion-ai-server` was verified by the existing trusted SSH host key at its currently resolved LAN address. The former LAN address timed out. The configured identity and SSH trust settings stayed unchanged.
- Pi USB sysfs listed the WaveShare touchscreen `0eef:0005` and four Linux USB root hubs. A CP2102N, `ttyUSB` node, and `/dev/serial/by-id` link are expected after attachment. Before transfer all three were absent.
- The running Pi kernel `6.18.60+rpt-rpi-2712` has the `cp210x` module available. It was not registered at baseline. The account belongs to `dialout`. Node-specific read access and process holders can only be confirmed after attachment.
- ModemManager was inactive or unavailable. The process-name screen found no serial tool. Both production services were active, backend health was healthy, touchscreen HTTP was reachable, and the GET simulation status reported `mode=simulation` and `hardware_connected=false`.

The staged tools are at `/home/admin/bravion-bench/phase-03.2-20261130T103637Z`. This owner-private directory is outside the production Git tree. Verify its files with `sha256sum -c SHA256SUMS`. The offline tests ran in memory on the Pi and also ran on Windows.

## Verified post-connection results

At 16:48:47 Asia/Dhaka, USB sysfs contained the five baseline entries plus one new CP2102N `10c4:ea60` at bus path `1-2`. No baseline entry disappeared. The kernel attached `cp210x` and created `/dev/ttyUSB0`. Its stable by-id link resolves to that node and has redacted tag `cf16249f2aac7352`. The node is `0660 root:dialout`, and `admin` has effective read and write access.

The staged preflight used a `fuser` form that this Pi version rejected. The Windows helper now uses the supported form and checks diagnostics before accepting the result. The corrected helper and an independent holder check were run over SSH without changing Pi files. `fuser "$target"` reported no holder visible to `admin`. The target serial getty and ModemManager were inactive or unavailable. The production backend and kiosk remained active, the backend health check was healthy, and the touchscreen was reachable. Simulation status remained `mode=simulation` and `hardware_connected=false`. The production checkout remained clean at `46658c9`.

The staged reader and test file matched their original SHA-256 on the Pi and Windows. All 14 offline tests passed on both hosts. Sanitized results are preserved under `.bench-build/phase-03.2-attached-20261130T104847Z`. The serial-bearing by-id basename is private.

## Passive live UART result

After owner approval, the same stable by-id link was reverified with the corrected holder check and opened read-only. The staged reader and tests matched their recorded hashes, and all 14 offline tests passed again on the Pi. The reader's exclusive-access request succeeded. The observer verified 115200 baud, 8 data bits, no parity, one stop bit, and both flow controls disabled from the open file descriptor. The process sent no intentional UART bytes. `fuser` and the process screen were limited to holders visible to `admin`.

| Check | Result |
| --- | --- |
| First acceptance sample | 12 consecutive version-1 heartbeats, sequences 133–144 |
| ESP32 and host timing | Exactly 5,000 ms between ESP32 frames. Host intervals were 4,999.908–5,000.081 ms, and host timestamps did not regress. |
| Entire passive capture | 96 consecutive frames, sequences 133–228, in 484.83 seconds |
| Input and memory | Reader limit 128 bytes per pending line and 512 bytes per read. Observer process peak RSS was 19,248 KiB at baseline and closure. |
| Observed faults | No restart, panic, brownout, watchdog signature, stale event or disconnect in the passive capture. |
| Closure | `stopped` event, native exit 0, observer PID gone, and no serial holder visible to `admin` |

The owner was asked to hold RESET/EN while keeping USB attached, then release it once. No stale heartbeat, reboot, or detach was observed before closure, so the live fault gates remain pending. The USB reconnect instruction was held until the reset result. The offline tests exercise malformed input, duplicate and out-of-order sequences, stale deadlines, reconnect state and reboot detection. No malformed input or commands were injected into the board.

After closure, both production services were active, the backend was healthy, and the touchscreen was reachable. SQLite reported connected with foreign keys enabled. The backup mount and daily/weekly timers were active. The latest already-published backups verified at 2/2 daily, 4/4 weekly, and 4/4 release payloads. Production stayed at `46658c9` in simulation with `hardware_connected=false`. No service restart or backup job was requested.

The sanitized capture, reader and test hashes, closure, and health checks are in `.bench-build/phase-03.2-live-20261130T105500Z`. The reader and test source remain unchanged.

## Controlled live fault observation

On 2026-11-30, a separate observation opened the same CP2102N `10c4:ea60` by-id link, tag `cf16249f2aac7352`, on `/dev/ttyUSB0`. The process verified kernel exclusive mode and read-only 115200 8N1 with both flow controls disabled. The staged reader and test SHA-256 values matched, and all 14 offline tests passed. The configured stale deadline is 15 seconds after the last valid frame. The isolated observer records only sanitized events and timestamps.

The owner was asked to hold RESET/EN with the UART USB cable attached. The hold window lasted 407.177 seconds and recorded uninterrupted heartbeats with the bridge still attached. No RESET/EN effect or stale event was observed. The capture contained 87 consecutive version-1 frames, sequences 333–419, at 5,000 ms on the ESP32 and 4,999.926–5,000.058 ms on the host. Host monotonic timestamps increased across the capture.

| Live gate | Outcome |
| --- | --- |
| RESET hold and stale transition with USB attached | Pending. No heartbeat interruption or stale event was observed. |
| RESET release and normal boot recovery | Pending. The release instruction was held at the stale gate. |
| UART USB detach and offline transition | Pending. The detach instruction was held at the restart recovery gate. |
| USB reattach and 12-frame recovery | Pending. The reattach instruction was held at the offline gate. |

Detection and recovery latencies are unmeasured because the physical transitions were not observed. The observer emitted a clean stop record and returned acceptance exit code 1 for the incomplete run. Its process exited, the stable link remained attached, and no port holder was visible to `admin`. Post-test production checks found the backend healthy, kiosk active, SQLite connected with foreign keys enabled, and simulation mode with `hardware_connected=false`. Daily, weekly and release backup payload verification passed at 2/2, 4/4 and 4/4.

The phase timestamps, zero event counts, hashes and exit status are in `.bench-build/phase-03.2-fault-20261130T111149Z/fault-acceptance.json`. The sanitized UART capture was verified against its Pi SHA-256. The private bench directory retains the Pi capture. The next session below completed all four checks.

## Controlled live fault acceptance

On 2026-11-30, the same CP2102N `10c4:ea60` stable by-id tag `cf16249f2aac7352` was verified and opened at 115200 8N1 with both flow controls disabled. The descriptor was read-only and kernel exclusive mode was verified both before and after the USB cycle. The staged reader and tests matched their recorded SHA-256 values and all 14 offline tests passed. The owner received the RESET instruction after the new session captured valid version-1 heartbeats. The owner reported holding RESET/EN for 25 seconds and then releasing it.

| Live gate | Verified result |
| --- | --- |
| RESET hold and stale | The reader moved from online to stale 15.017 s after the last valid heartbeat with a 15.000 s configured timeout. The USB bridge and stable link remained present. |
| RESET release and recovery | ROM reported `POWERON` and `SPI_FAST_FLASH_BOOT`. BRAVION `0.1.0-bench` started. Sequence changed from 530 to 0, uptime from 2,650,071 ms to 72 ms, and the reader automatically returned online. The ROM line to first accepted heartbeat was 1.055 s. |
| USB detach and offline | The reader went offline and sysfs no longer showed the bridge. The reader recorded offline 21.994 ms before the independent sysfs absence sample. |
| USB reattach and recovery | The same stable identity and `cp210x` driver returned on `/dev/ttyUSB0`. Serial reopened automatically 0.511 s after the sysfs presence sample, and the first accepted heartbeat restored online state after 0.530 s. Sequence changed from 31 to 0 after the power cycle. |

The reader accepted 12 consecutive version-1 frames, sequences 0–11, after each recovery. ESP32 intervals in both series were 4,999–5,000 ms. The Pi's monotonic intervals were 4,988.155–5,000.041 ms after RESET and 4,988.130–5,000.038 ms after USB reattach. The recorded action and state timestamps use the Pi's monotonic clock. Physical button and cable actuation times were not independently instrumented. The USB times use a sysfs sampling interval of 20 ms and the reader event times.

The observer recorded a clean stop and exited 0. Its process was absent and no port holder was visible to `admin`. The backend was healthy, kiosk was active and its page reachable, and SQLite was connected with foreign keys enabled. Simulation mode and `hardware_connected=false` were verified after the test. Published backup payload checks were daily 2/2, weekly 4/4, and release 4/4. The run sent no UART bytes.

The sanitized capture, structured results, reader and test checksums, and production health evidence are in `.bench-build/phase-03.2-reset25-20261130T112723Z`. The capture SHA-256 is `0e23ff202b1f6d350a2d35093c085d0e08c0340f561a4f450ff7239198fdf73b`. The capture and acceptance record are also preserved in the private Pi bench directory.

## Transfer and read-only hardware acceptance

1. The owner removes the board's UART Micro-USB cable from Windows, then connects that same connector to the Pi with a known data cable. Keep native USB, external power, sensors, jumpers, actuators and all washer hardware disconnected.
2. Stream the current Windows `firmware/bench-tools/pi_uart_preflight.sh` to `bash -s -- --attached` on the Pi. This checks sysfs, the stable by-id link, actual node access and visible process holders and reads production GET health endpoints. It does not open the UART. Require exactly one new `10c4:ea60`, a `cp210x` driver, an accessible `/dev/serial/by-id/...` link targeting `/dev/ttyUSBn`, and healthy production services. The older staged helper is retained at its original checksum. Use the current helper or the direct guard below for the holder check.
3. Check the target is free of getty, ModemManager, and observable holders. The unprivileged `fuser` and process screen have account-level visibility, so resolve any known system-owned holder before authorizing a read. Record the same stable link for reconnect, even if its `ttyUSB` number changes.
4. Stop before opening the port and obtain separate approval. USB plugging power-cycles the board if it was unpowered. Opening or closing the CP2102N under Linux can change DTR/RTS and cause an ESP32 reset or bootloader entry. This is possible even when software does not explicitly drive those lines.

## UART acceptance after separate approval

The following capture procedure is prepared for later approval. Run it on the Pi in Bash after refreshing the read-only health checks. It selects the verified stable by-id entry by tag without printing the private basename and rejects an ambiguous link, missing read access, or a holder-check error. The reader opens the port read-only at 115200 8N1 and requests exclusive access. It sends no bytes and has no backend or actuator integration.

```bash
set -euo pipefail
shopt -s nullglob
umask 077
cd /home/admin/bravion-bench/phase-03.2-20261130T103637Z
sha256sum -c SHA256SUMS
links=()
for link in /dev/serial/by-id/*; do
    [[ -L $link ]] || continue
    tag=$(printf '%s' "${link##*/}" | sha256sum)
    if [[ ${tag:0:16} == cf16249f2aac7352 ]]; then
        links+=("$link")
    fi
done
[[ ${#links[@]} -eq 1 ]]
verified_port=${links[0]}
tty=$(readlink -f "$verified_port")
[[ $tty =~ ^/dev/ttyUSB[0-9]+$ && -c $tty && -r $tty ]]
driver=$(readlink -f "/sys/class/tty/${tty##*/}/device/driver")
[[ ${driver##*/} == cp210x ]]
holder_exit=0
holders=$(LC_ALL=C fuser "$tty" 2>&1) || holder_exit=$?
[[ $holder_exit -eq 1 && -z $holders ]]
if systemctl is-active --quiet ModemManager.service ||
   systemctl is-active --quiet "serial-getty@${tty##*/}.service"; then
    printf 'Competing serial service active.\n' >&2
    exit 1
fi
capture=$(mktemp "$PWD/uart-acceptance.XXXXXXXX")
printf 'Private capture: %s\n' "$capture"
python3 -B pi_uart_heartbeat.py "$verified_port" >"$capture"
```

1. Use a second shell to inspect the private capture during the run. Require a `connected` record and at least 12 consecutive accepted version-1 heartbeats on one connection. After the first accepted frame, require `in_order`, sequence increments by one modulo 2^32, and roughly 4,500–5,500 ms between ESP32 uptime values. Confirm `host_monotonic_ns` is nondecreasing and progression continues at approximately five-second intervals.
2. Check `ignored_uart_input` excludes raw input and does not refresh freshness. The reader rejects malformed, unsupported-version and oversized frames and limits each pending line to 128 bytes. The offline tests cover malformed input and the 15-second `missing_heartbeat` and `stale_heartbeat` deadlines. Keep the physical session passive. Record any live timeout or malformed-input event and verify the next valid progression before accepting the stream.
3. After the 12-frame run, perform an owner-supervised USB detach and reconnect. Require `disconnected` and a later `connected` on the same by-id link. The `ttyUSB` number may change. Verify subsequent sequence progression and monotonic host timestamps. A sequence reset and lower uptime, or two progressing lower-uptime frames, produces `unexpected_reboot`. Annotate the planned USB power cycle, and stop on a restart with no corresponding owner action.
4. Press Ctrl-C in the reader's foreground shell. Require a `stopped` event, process exit, and a direct `fuser "$tty"` check with exit `1` and no diagnostics after resolving the current by-id target. Repeat the USB and production health checks. Stop on a wrong device, unsupported protocol, unexplained restart, unhealthy services, or a simulation-mode change.

Tests outside the live UART:

```bash
cd /home/admin/bravion-bench/phase-03.2-20261130T103637Z
sha256sum -c SHA256SUMS
python3 -B -m unittest -v test_pi_uart_heartbeat
```
