/*
 * BRAVION ESP32-S3 bench firmware foundation (Phase 03.1).
 *
 * Purpose: identify the board and report a bounded heartbeat over the default console.
 * The application uses the default console and memory interfaces for diagnostics only.
 * It has no application GPIO, flash writes, washer, sensor or actuator code.
 */
#include <inttypes.h>
#include <stdio.h>

#include "esp_app_desc.h"
#include "esp_chip_info.h"
#include "esp_flash.h"
#include "esp_idf_version.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"
#if CONFIG_SPIRAM
#include "esp_psram.h"
#endif

static const char *TAG = "bravion";

/* Frame format version for the future host parser; bump on any field change. */
#define BRAVION_FRAME_VERSION 1
#define HEARTBEAT_PERIOD_MS 5000

static void report_identity(void)
{
    const esp_app_desc_t *app = esp_app_get_description();
    esp_chip_info_t chip;
    esp_chip_info(&chip);

    uint32_t flash_bytes = 0;
    esp_err_t flash_err = esp_flash_get_physical_size(NULL, &flash_bytes);

    ESP_LOGI(TAG, "BRAVION bench firmware %s (%s), ESP-IDF %s", app->version, app->project_name,
             esp_get_idf_version());
    ESP_LOGI(TAG, "chip model %d, revision v%d.%d, %d core(s), features 0x%08" PRIx32,
             (int)chip.model, chip.revision / 100, chip.revision % 100, chip.cores, chip.features);
    if (flash_err == ESP_OK) {
        ESP_LOGI(TAG, "detected SPI flash size: %" PRIu32 " bytes (image configured for %s)", flash_bytes,
                 CONFIG_ESPTOOLPY_FLASHSIZE);
    } else {
        ESP_LOGW(TAG, "flash size detection failed: %s", esp_err_to_name(flash_err));
    }
#if CONFIG_SPIRAM
    if (esp_psram_is_initialized()) {
        ESP_LOGI(TAG, "PSRAM initialized: %u bytes (octal mode build)", (unsigned)esp_psram_get_size());
    } else {
        ESP_LOGW(TAG, "PSRAM enabled in this build but not detected");
    }
#else
    ESP_LOGI(TAG, "PSRAM support is disabled in this build (conservative smoke configuration)");
#endif
    ESP_LOGI(TAG, "reset reason: %d", (int)esp_reset_reason());
}

void app_main(void)
{
    report_identity();

    uint32_t sequence = 0;
    while (true) {
        /* Bounded, versioned, single-line heartbeat; no identifiers beyond the frame. */
        printf("BRAVION_HB v=%d seq=%" PRIu32 " uptime_ms=%" PRId64 " heap_free=%" PRIu32 "\n",
               BRAVION_FRAME_VERSION, sequence++, esp_timer_get_time() / 1000,
               (uint32_t)esp_get_free_heap_size());
        vTaskDelay(pdMS_TO_TICKS(HEARTBEAT_PERIOD_MS));
    }
}
