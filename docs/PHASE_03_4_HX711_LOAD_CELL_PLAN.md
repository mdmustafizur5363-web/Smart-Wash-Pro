# Phase 03.4 HX711 and load-cell bench plan

Status on 2026-12-01: **Planning only.** Nothing is connected. The 10 kg load cell and HX711 module remain disconnected, as recorded in `HARDWARE_INVENTORY.md`. The ESP32-S3 keeps running the accepted `0.2.0-bench` telemetry firmware, which drives no GPIO. Each stage below needs separate owner approval before it starts.

## Preconditions

- Phase 03.3 finalization is reviewed by the owner (release archive, commit, push).
- The open Phase 03.3 review items are resolved or accepted:
  - the retry procedure;
  - the kiosk `NRestarts=1`.
- Production stays `mode=simulation`, `hardware_connected=false`. Phase 03.4 is bench-only. Washer integration belongs to Phase 08.

## Stage 03.4.0: identification (no wiring)

Record these items in `HARDWARE_INVENTORY.md`, using photos or the owner's readings:

- **HX711 breakout:** board revision and marking, on-board regulator if any, the RATE pin strap (10 or 80 SPS) and any E− grounding jumper.
- **Load cell:** rated capacity, rated output (mV/V), excitation range, wire-colour mapping from the manufacturer's sheet, and mechanical mounting.
- **Reference masses:** at least three known masses spanning 0–10 kg, with their uncertainty.

## Stage 03.4.1: pin and electrical plan (document only)

- **Supply:** power the HX711 module from the DevKit **3.3 V** rail, so that DOUT logic stays within ESP32-S3 input limits. Never use 5 V logic on ESP32 GPIO. Check the excitation voltage against the load-cell rating.
- **Interface:** HX711 is a two-wire serial interface, DOUT and PD_SCK. It is not I2C. PD_SCK held high for more than 60 µs powers the chip down, so the clock must stay low between reads and default low at boot.
- **Excluded pins:**

  | GPIO | Reason |
  |---|---|
  | 35, 36, 37 | Octal PSRAM, reserved |
  | 0, 3, 45, 46 | Strapping pins |
  | 19, 20 | Native USB |
  | 43, 44 | UART0 telemetry |
  | 38 | RGB LED |

- **Candidate pins:** one plain input for DOUT and one plain output for PD_SCK from the remaining general-purpose pins, for example GPIO4 (DOUT) and GPIO5 (PD_SCK). Confirm against the DevKitC-1 V1.1 pin header before approval.
- **Wiring:** short, twisted or shielded, with a common ground. No connection to the washer chassis, mains or any OEM controller.

## Stage 03.4.2: offline firmware and host software

- **Firmware driver:** a portable C HX711 reader behind an injectable pin and clock HAL.
  - 24-bit two's-complement sign extension.
  - Gain and channel selected by pulse count (25, 26 or 27). Start with channel A, gain 128.
  - Bounded wait for DOUT ready, which yields a timeout fault instead of blocking.
  - Clock pulses with interrupts masked only for each bit, keeping PD_SCK high well under 60 µs.
  - Saturation codes `0x7FFFFF` and `0x800000` reported as a fault, never as a weight.
- **Host-side tests (no hardware):**
  - sign extension and saturation;
  - ready timeout;
  - pulse-count gain selection;
  - median and outlier filtering;
  - tare and linear calibration maths;
  - overload thresholds;
  - stuck-value and stale detection.
- **Telemetry:** carry load state through the existing sensor-state slot defined by the v2 telemetry spec (`docs/PHASE_03_3_TELEMETRY.md` in the stage) if it already covers load. Otherwise define a new protocol version with golden vectors and decoder tests. The v2 decoder must keep rejecting unknown versions.
- **Raw data rule:** raw counts and a "calibrated" flag stay separate. An uncalibrated reading can never become a numeric weight. This mirrors the v2 rule "availability cannot become numeric zero".
- **Scope:** no change to the production backend's simulated load detection (Phase 02.3) in this phase.

## Stage 03.4.3: bench wiring (owner action, power off)

With the ESP32 unpowered and the UART cable removed, the owner wires the HX711 to the load cell and the DevKit as approved in 03.4.1. Then:

1. Photograph the wiring and run an independent visual check.
2. Power the board through the UART cable only.
3. Keep the camera, touchscreen and production untouched.

## Stage 03.4.4: flash and raw-read acceptance

This stage needs separate approval for the firmware build, flash and rollback plan, following the Phase 03.3 upgrade procedure with preserved rollback images.

- **Passive read-only Pi capture:**
  - the existing frame checks, plus raw-count stability at no load;
  - ready-timeout count 0;
  - no saturation.
- **Noise:** record no-load noise (standard deviation, peak-to-peak) over at least 100 samples, and the warm-up drift over 15 minutes.

## Stage 03.4.5: calibration

1. Tare at no load.
2. Use at least three reference masses, loading up and then down, to obtain the scale factor, linearity error, hysteresis and repeatability.
3. Store the calibration only as a versioned bench artefact. No NVS or eFuse write without separate approval.
4. Define overload and fault thresholds as experimental software parameters.

## Stage 03.4.6: Pi-side isolated integration

Extend the isolated decoder and connection manager under the stage, not production, to expose load telemetry with stale and fault invalidation. Production integration is a later, separately approved phase.

## Safety limits

- Bench-only. No washer, drum, mains, motor, heater or OEM controller connection.
- The load cell and HX711 are sensors. Driving PD_SCK is the only GPIO output, and it goes only to the HX711.
- Do not modify original washer safety interlocks. Real installation needs separate mechanical and electrical safety engineering (Phase 08 and 11).
