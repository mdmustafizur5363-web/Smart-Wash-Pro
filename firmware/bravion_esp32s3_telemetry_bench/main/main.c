#include <stdio.h>

#include "bootloader_random.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_psram.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"
#include "telemetry_wire.h"

static bravion_heap_t read_heap(uint32_t capabilities)
{
    multi_heap_info_t info;
    heap_caps_get_info(&info, capabilities);
    return (bravion_heap_t) {
        .free_bytes = info.total_free_bytes,
        .min_free_bytes = info.minimum_free_bytes,
        .largest_free_bytes = info.largest_free_block,
    };
}

void app_main(void)
{
    bravion_telemetry_t frame = {
        .external_state = BRAVION_MEMORY_DISABLED,
        .load = BRAVION_SENSOR_NOT_CONNECTED,
        .turbidity = BRAVION_SENSOR_NOT_CONNECTED,
        .water_temperature = BRAVION_SENSOR_NOT_CONNECTED,
        .water_level = BRAVION_SENSOR_NOT_CONNECTED,
    };

    /* Generate a new ephemeral identity from the internal entropy source before any peripheral use. */
    bootloader_random_enable();
    esp_fill_random(frame.session, sizeof(frame.session));
    bootloader_random_disable();

#if CONFIG_SPIRAM
    frame.external_state = esp_psram_is_initialized() && heap_caps_get_total_size(MALLOC_CAP_SPIRAM)
                               ? BRAVION_MEMORY_AVAILABLE : BRAVION_MEMORY_UNAVAILABLE;
#endif

    ESP_LOGI("bravion", "BRAVION telemetry bench %s, protocol %d",
             BRAVION_FIRMWARE_VERSION, BRAVION_PROTOCOL_VERSION);
    TickType_t next = xTaskGetTickCount();
    while (true) {
        frame.uptime_ms = (uint64_t)(esp_timer_get_time() / 1000);
        frame.internal = read_heap(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
        if (frame.external_state == BRAVION_MEMORY_AVAILABLE) {
            frame.external = read_heap(MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        }
        char wire[BRAVION_MAX_FRAME + 1];
        size_t length = bravion_encode_frame(wire, sizeof(wire), &frame);
        if (length != 0) {
            fwrite(wire, 1, length, stdout);
            fflush(stdout);
        }
        ++frame.sequence;
        vTaskDelayUntil(&next, pdMS_TO_TICKS(5000));
    }
}
