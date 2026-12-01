# BRAVION Hardware Inventory

Serial numbers, MAC addresses and photographs are kept in the owner's private inventory, not in Git.

| Item | Identity | Status | Evidence |
| --- | --- | --- | --- |
| Raspberry Pi 5 8 GB | Raspberry Pi 5 Model B Rev 1.0, KIOXIA 256 GB NVMe boot, 64 GB microSD backup card (`bf4141c2…`, ext4) | Production host, simulation-only | Phase 02 records |
| Touchscreen | WaveShare 7-inch capacitive, USB touch `0eef:0005` | In service | `lsusb` 2026-11-30 |
| RTC | Pi 5 on-board RTC, **no backup battery** | Clock stale after power loss until NTP | Shutdown acceptance 2026-11-30 |
| ESP32-S3 development board | ESP32-S3-DevKitC-1 **V1.1** | Owner accepted bench firmware `0.1.0-bench`, Pi UART heartbeat capture and all four live fault checks. Both private original flash copies passed their checksum recheck. | [First flash](PHASE_03_1_FIRST_FIRMWARE_FLASH.md) and [Pi UART acceptance](PHASE_03_2_UART_BENCH.md#controlled-live-fault-acceptance), 2026-11-30 |
| ESP32-S3 module | **ESP32-S3-WROOM-1-N8R8**. The shield marking reads `ESPRESSIF`, `ESP32-S3-WROOM-1`, `MCN8R8`. | A4 identified ESP32-S3 QFN56 rev v0.2 and memory metadata consistent with the marking. | Owner close-up and [A4 results](PHASE_03_1_CHECKPOINT_A3_A4.md) |
| ESP32-S3 flash | **8,388,608 bytes Quad SPI** (N8) | Physically detected by `flash-id` and confirmed at runtime by `0.1.0-bench`. JEDEC manufacturer `0x20` and device `0x4017` match XMC's published identification. | [A4 results](PHASE_03_1_CHECKPOINT_A3_A4.md) and [first boot](PHASE_03_1_FIRST_FIRMWARE_FLASH.md) |
| ESP32-S3 PSRAM | **8 MiB Octal SPI** (R8), `AP_3v3` capability metadata | Runtime initialized 8,388,608 bytes at 40 MHz and the ESP-IDF startup SRAM memory test passed. | Module marking and [first boot results](PHASE_03_1_FIRST_FIRMWARE_FLASH.md) |
| Reserved GPIOs | **GPIO35, GPIO36, GPIO37** are used by the Octal PSRAM interface and are reserved from all external use | Design constraint for every future pin assignment | ESP32-S3-WROOM-1 datasheet (octal PSRAM variants) |
| ESP32-S3 board LED | Addressable RGB LED on **GPIO38** (V1.1) | Unused. Firmware drives no GPIO. | DevKitC-1 V1.1 user guide |
| ESP32-S3 USB ports | `UART` port: **CP2102N** USB-to-UART bridge `10c4:ea60`. `USB` port: native ESP32-S3 USB (Espressif `303a:*` when active). | Windows A3 used `COM6`. Pi bound `cp210x` to `/dev/ttyUSB0`, owner `root:dialout`, mode `0660`, with a verified stable by-id link. The accepted Pi reader closed cleanly after the live tests. | [A3 evidence](PHASE_03_1_CHECKPOINT_A3_A4.md) and [Pi UART acceptance](PHASE_03_2_UART_BENCH.md#controlled-live-fault-acceptance), 2026-11-30 |
| Load cell + HX711 | 10 kg, module revision to be recorded | Not connected | — |
| VL53L1X distance sensor | Breakout SKU to be recorded | Not connected | — |
| Turbidity sensor | Probe and conditioning module SKU still required | Not connected | — |
| VISION FLT-90 washer | Original OEM controller and safety interlocks | **No connection.** Simulation only. | — |
