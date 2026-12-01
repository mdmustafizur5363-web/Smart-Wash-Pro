# Phase 03.3 ESP32-to-Pi bench telemetry

The ESP32-S3 N8R8 candidate is firmware `0.2.0-bench` with wire protocol version 2. The protocol is one way. The isolated Pi decoder accepts bytes and explicit connection notifications from a caller. The offline replay entry point reads stdin. No serial transport or production integration is included in this checkpoint.

## Wire format

The UART profile is 115200 8N1 with hardware and software flow control disabled. The ESP32 emits an immediate heartbeat after startup and schedules subsequent heartbeats every five seconds. A frame is one ASCII line in this field order:

```text
BRAVION_TLM|2|firmware|session|seq|uptime_ms|HB|int_free|int_min|int_largest|ext_state|ext_free|ext_min|ext_largest|load|turbidity|water_temperature|water_level*crc32<LF>
```

| Field | Encoding and meaning |
| --- | --- |
| Prefix, version, type | Literal `BRAVION_TLM`, decimal `2`, and `HB`. |
| Firmware | Three canonical decimal components, each 0–999, separated by dots and followed by `-bench`. The first encoder uses `0.2.0-bench`. |
| Session | 32 lowercase hex characters encoding 128 hardware-RNG bits drawn once per boot. The bench briefly enables ESP32-S3 internal entropy before using other peripherals. No MAC or persistent board identifier enters the frame. |
| Sequence and uptime | Unsigned decimal sequence in 0–4,294,967,295 and boot-relative millisecond uptime in 0–9,223,372,036,854,775,807. Decimal fields use no sign, whitespace or leading zeros except the literal `0`. Sequence starts at zero and wraps modulo 2^32. |
| Internal heap | Free bytes, allocator low-water bytes and largest free block for internal byte-addressable heap. Each is uint32. Low-water and largest block values must not exceed current free bytes. |
| External heap | `A` for available, `D` for disabled, `U` for PSRAM or its byte-addressable heap unavailable. With `A`, the three external metrics have the same form as internal heap. With `D` or `U`, all three fields are `-` and the decoder exposes `None`. |
| Sensor status | Each named sensor uses `N` (not connected), `U` (unsupported), or `F` (fault). This schema has no sensor reading fields. An availability state cannot be interpreted as a numeric reading. The bench encoder reports all four as `N`. |
| CRC and terminator | `*`, eight lowercase hex digits of CRC-32/ISO-HDLC, then LF. The receiver also accepts CRLF. |

CRC coverage starts with the `B` in `BRAVION_TLM` and ends with the last sensor status byte. The delimiter `*`, CRC digits and line ending are excluded. Parameters are reflected polynomial `0xEDB88320` (canonical `0x04C11DB7`), initial value `0xffffffff`, and final XOR `0xffffffff`. The reference check for ASCII `123456789` is `0xcbf43926`. The receiver rejects unsupported wire versions, invalid field counts or values, and CRC failures. CRC detects transport corruption. An authenticated transport would require its own design.

The absolute wire limit is **192 bytes**, including LF or CRLF. The 0.2.0-bench encoder's longest canonical LF form is 178 bytes. The parser uses a 191-byte pending-line buffer and can keep a single partial line. Oversized data is discarded through LF. The offline replay reads at most 512 bytes per iteration and emits one event at a time. Unknown console lines are rejected with a reason code that contains no raw UART input.

Heap metrics describe allocator availability. PSRAM initialization and its startup check are separate boot-time observations. The frame does not claim comprehensive memory integrity or publish sensor values.

## Connection and freshness

- On transport attach, call `connect()`. Require a valid accepted heartbeat before exposing a sample. Reattachments produce a separate `reconnected` event. On detach, call `disconnect()` to clear freshness and partial input immediately.
- Call `poll()` from a monotonic scheduling loop even during silence. At 15 seconds from the last accepted frame, or from attach before the first accepted frame, waiting/online transitions to stale and its current sample is invalidated. Pending partial data is abandoned through the next LF at that transition. `current()` also enforces freshness. Consume the `feed()` iterator before handling further transport events.
- For the same session, sequence delta is calculated modulo 2^32. A zero delta is duplicate. A delta at least 2^31 or a non-increasing uptime is out of order. Forward gaps are counted and a subsequent valid frame can restore coverage. Invalid frames cannot refresh freshness.
- A valid frame with a new session is recognized as a new boot. The decoder may join after sequence zero. It remembers the most recent eight retired sessions and rejects those identifiers if replayed. Ordering metadata survives detach within the same receiver instance. This fixed history handles common stale buffered generations. The session mechanism is a generation marker, not sender authentication.

## Compatibility and rollback

Version 2 uses a distinct prefix and intentionally rejects legacy `BRAVION_HB v=1` frames. The board currently runs accepted `0.1.0-bench`. Its Phase 03.1 release and Phase 03.2 `pi_uart_heartbeat.py` are the preserved rollback pair. Select the expected firmware/reader pair before any future separately authorized physical test.

## Offline reproduction

On a Linux host, run `bash firmware/bench-tools/run_telemetry_offline_tests.sh` from the repository root. The script uses Python, the system C compiler and four immutable shared golden frame lines. It tests the same C encoder used by the ESP32 build and byte-compares its output against the frames consumed by the Pi tests. Replay from an ordinary fixture using `python3 -B firmware/bench-tools/pi_uart_telemetry.py < firmware/bench-tools/telemetry_golden.txt`.

On Windows, activate the installed ESP-IDF v6.1.1 toolchain and use `idf.py -C <telemetry-project> -B <new-build> -D SDKCONFIG=<new-build>/sdkconfig -D IDF_TARGET=esp32s3 --no-ccache build`. Work under a new build directory. Preserve the generated sdkconfig, flash argument files, image metadata, binary hashes and test reports as build evidence. Hardware behavior requires a later separately authorized test.

ESP32-S3 internal entropy source reference. [Espressif ESP-IDF Programming Guide](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-reference/system/random.html)

## Build-only acceptance, 2026-11-30

The N8R8 build exited 0. Tool versions were ESP-IDF `v6.1.1-dirty` from the previously audited Windows archive extraction, Python 3.14.5, Xtensa GCC 15.2.0, CMake 4.0.3, Ninja 1.12.1 and esptool 5.7.0. The prior archive inventory accounts for 16 symlink placeholders in unused paths. [ESP-IDF archive audit](PHASE_03_1_CHECKPOINT_A2.md).

Effective settings are ESP32-S3, 8 MiB DIO flash at 80 MHz, factory application partition, UART0 at 115200, and Octal PSRAM at 40 MHz with boot initialization and memory test enabled. Secure Boot and flash encryption are disabled in the build. Partition parsing, esptool image checks and the selected ELF symbol checks passed. The app image reports `0.2.0-bench` and a valid image checksum and validation hash.

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| Bootloader, offset `0x0` | 20,656 | `eb7fe230488e8c2e04aa7592bfdf900e709d14f240d2a750f400f6ce94a36236` |
| Partition table, offset `0x8000` | 3,072 | `7f00b6c042a89b15b0cac534f82ed988caf29278ff5700b0c511eb1b5bb7c820` |
| Application, offset `0x10000` | 142,880 | `dd9bb7174391a8eb1265df4b09dfaac7e37b40fa75c7ec5a96efb38884b50fb0` |
| Application ELF | 3,385,228 | `bc964b2d01a29a44d2b611f4e6ba252bd71aa9e8750cd2dd38604b5fb4886480` |

On the Pi, Python 3.13.5 passed 31/31 tests, comprising 14 v1 regression tests and 17 v2 tests. Debian GCC 14.2.0 compiled the portable C encoder with warnings treated as errors. Its CRC and bounds checks passed and its four frames matched the shared golden vectors byte for byte. Production service status was active and the API still reported simulation with `hardware_connected=false`.

The full sdkconfig, flash arguments, image metadata, build and test logs and their digests are preserved in the Windows bench build evidence directory. This checkpoint ends at build-only acceptance.
