idf_component_register(SRCS "main.c" "telemetry_wire.c"
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES bootloader_support esp_hw_support esp_psram esp_timer heap)
