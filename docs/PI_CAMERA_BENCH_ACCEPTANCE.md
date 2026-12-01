# Raspberry Pi 5 CSI camera inspection and capture acceptance

## Read-only result, 2026-12-01

The owner confirmed Raspberry Pi Camera Module 3 Wide, retail label `RBD-2956`, from the packaging and PCB. It has a Sony IMX708 sensor, 4608 × 2592 resolution, a 120° diagonal field of view, autofocus and HDR support. The Wide label indicates the expected standard IR-cut variant. Optical filtering awaits independent verification. The Pi detected one CSI-2 camera as `imx708_wide`, index 0, with a maximum listed 4608 × 2592 10-bit RGGB mode. Device tree identifies `sony,imx708` at I2C `10-001a`. The sensor and autofocus subdevice are bound to `imx708` and `dw9807`. The `rp1-cfe` media graph at `/dev/media1` links to capture nodes `/dev/video0–7`. The `pispbe` ISP and HEVC decoder supply separate platform nodes. [Camera Module 3 specifications](https://www.raspberrypi.com/documentation/accessories/camera-module-3.html)

Installed tools include `rpicam-hello`, `rpicam-still`, `rpicam-vid`, `v4l2-ctl` and `media-ctl`. The inspected builds reported rpicam-apps v1.13.0 and libcamera v0.7.2+rpt20260817. Read-only enumeration used `rpicam-hello --list-cameras`, `v4l2-ctl --list-devices` and `media-ctl -p`. The selected still options were verified with installed help.

CSI uses the camera frontend separately from the USB devices. CP2102N `10c4:ea60` used USB path `1-1` with `cp210x`. WaveShare touch `0eef:0005` used path `3-2` with `usbhid`. No USB enumeration or driver conflict was observed. Camera-load performance and image quality await capture acceptance. The backend and kiosk services were active, backend health was healthy and the touchscreen route was reachable. Production reported `mode=simulation` and `hardware_connected=false`.

## Approved full-resolution bench capture, 2026-12-01

The owner authorized one still. The capture used a four-second settling interval with display preview disabled and a capture-time autofocus request. The camera log shows it switched from the 2304 × 1296 settling mode to the full 4608 × 2592 sensor mode. `rpicam-still` exited 0 and produced exactly one JPEG, 689,611 bytes. The Pi validated the JPEG structure and dimensions. The SHA-256 matched after a private LAN transfer, and the Windows decoder successfully loaded the full image at 4608 × 2592.

SHA-256: `a5d3f6b6df6d4ff69c6db4f3562f0053a6c5a6a31d5914507ed9430d091df644`.

Captured metadata recorded `AfState=0` (idle), lens position 8.571637 dioptres, focus metric 110, `AeState=1` (searching), exposure 49,977 µs, analogue gain 3.567944 and colour temperature 4325 K. The captured frame metadata did not confirm focus or exposure convergence. HDR performance, optical filtering and visual quality remain outside the verified capture result. The owner has the Windows copy for visual inspection. [libcamera control definitions](https://docs.libcamera.org/master/public-api/control__ids_8h.html)

The capture process closed and the checked CSI nodes had no visible holders afterward. Backend health passed and the kiosk service and touchscreen route remained available. Production reported simulation mode and `hardware_connected=false`. The private frame, metadata and hash sidecar are under `.bench-build/phase-03.3-camera-transfer-1796138141359/owner-private` on Windows. Sanitized capture and closure evidence is in the parent directory.

## Repeatable one-frame procedure after approval

1. Keep this separate from firmware upgrade. Point the camera at a stationary test chart in even light and clear the field of view of private material. Confirm the kiosk responds to touch, its service is active, backend health is healthy and API simulation status has `hardware_connected=false`.
2. Re-enumerate with `rpicam-hello --list-cameras` and verify the `imx708_wide` index and `rp1-cfe` media graph. Check for existing capture processes and user-visible holders with `fuser` on the camera's current media/video nodes. Stop on a competing camera holder. Treat unprivileged process visibility as limited.
3. After approval, run one headless still capture at 4608 × 2592 using the verified camera index. Use a private directory outside the production tree. The preview remains disabled to avoid taking over the kiosk display. Allow an automatic exposure settling interval and use the capture-time autofocus option. [Raspberry Pi camera software options](https://www.raspberrypi.com/documentation/accessories/camera-software.html)

```bash
set -euo pipefail
umask 077
run=$(mktemp -d /home/admin/bravion-bench/camera-still.XXXXXXXX)
camera_index=0   # Set from the reverified imx708_wide enumeration.
image="$run/frame.jpg"
rpicam-still --camera "$camera_index" --nopreview --timeout 4000 --autofocus-on-capture \
    --mode 4608:2592:10:P --width 4608 --height 2592 --encoding jpg \
    --metadata "$run/metadata.json" --metadata-format json --output "$image" \
    >"$run/capture.log" 2>&1
test -s "$image"
file -b -- "$image" | tee "$run/file-type.txt"
grep -q 'JPEG image data' "$run/file-type.txt"
grep -Eq '(^|[^0-9])4608x2592([^0-9]|$)' "$run/file-type.txt"
python3 -B - "$image" <<'PY'
import sys
with open(sys.argv[1], "rb") as image:
    assert image.read(2) == bytes.fromhex("ffd8")
    image.seek(-2, 2)
    assert image.read(2) == bytes.fromhex("ffd9")
PY
sha256sum -- "$image" >"$run/SHA256SUMS"
```

4. Record command exit status, file type and dimensions, SHA-256 and private evidence directory. Retain the image privately. Have the owner inspect the chart for focus, framing, orientation, exposure and visible artifacts using an existing viewer. The header and end-marker checks establish structure. Visual acceptance requires viewing the image.
5. Confirm the capture process exited, no visible camera holder remains, touchscreen touch and kiosk display still work, and backend health and simulation status still pass. If the ESP32 is still attached, repeat USB enumeration and confirm the bridge remains on `cp210x`. Keep capture output outside production storage and leave AI vision disabled.
