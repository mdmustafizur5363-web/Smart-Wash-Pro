/* Host test for the same C encoder used by the ESP32 application. */
#include <stdio.h>
#include <string.h>

#include "telemetry_wire.h"

static int emit(const bravion_telemetry_t *frame)
{
    char wire[BRAVION_MAX_FRAME + 1];
    size_t length = bravion_encode_frame(wire, sizeof(wire), frame);
    return length > 0 && length < BRAVION_MAX_FRAME && wire[length - 1] == '\n' &&
           fwrite(wire, 1, length, stdout) == length;
}

int main(void)
{
    bravion_telemetry_t frame = {
        .session = {0x00, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77,
                    0x88, 0x99, 0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0xff},
        .sequence = 42,
        .uptime_ms = 210072,
        .internal = {320000, 300000, 260000},
        .external_state = BRAVION_MEMORY_AVAILABLE,
        .external = {8388500, 8380000, 8300000},
        .load = BRAVION_SENSOR_NOT_CONNECTED,
        .turbidity = BRAVION_SENSOR_NOT_CONNECTED,
        .water_temperature = BRAVION_SENSOR_NOT_CONNECTED,
        .water_level = BRAVION_SENSOR_NOT_CONNECTED,
    };
    char short_buffer[16];
    memset(short_buffer, '!', sizeof(short_buffer));
    if (bravion_crc32("123456789", 9) != UINT32_C(0xcbf43926) ||
        bravion_encode_frame(short_buffer, 15, &frame) != 0 || short_buffer[15] != '!' ||
        bravion_encode_frame(NULL, 0, &frame) != 0 ||
        bravion_encode_frame(short_buffer, sizeof(short_buffer), NULL) != 0 || !emit(&frame)) {
        return 1;
    }

    memset(frame.session, 0xa5, sizeof(frame.session));
    frame.sequence = 0;
    frame.uptime_ms = 72;
    frame.external_state = BRAVION_MEMORY_UNAVAILABLE;
    frame.turbidity = BRAVION_SENSOR_UNSUPPORTED;
    frame.water_temperature = BRAVION_SENSOR_FAULT;
    if (!emit(&frame)) {
        return 2;
    }

    frame.sequence = 1;
    frame.uptime_ms = 5071;
    frame.external_state = BRAVION_MEMORY_DISABLED;
    frame.internal = (bravion_heap_t){0, 0, 0};
    if (!emit(&frame)) {
        return 3;
    }

    memset(frame.session, 0xff, sizeof(frame.session));
    frame.sequence = UINT32_MAX;
    frame.uptime_ms = INT64_MAX;
    frame.internal = (bravion_heap_t){UINT32_MAX, UINT32_MAX, UINT32_MAX};
    frame.external_state = BRAVION_MEMORY_AVAILABLE;
    frame.external = frame.internal;
    if (!emit(&frame)) {
        return 4;
    }

    char wire[BRAVION_MAX_FRAME + 1];
    if (bravion_encode_frame(wire, sizeof(wire), &frame) == 0) {
        return 5;
    }
    frame.uptime_ms = UINT64_MAX;
    if (bravion_encode_frame(wire, sizeof(wire), &frame) != 0) {
        return 6;
    }
    frame.uptime_ms = 0;
    frame.load = (bravion_sensor_state_t)0;
    if (bravion_encode_frame(wire, sizeof(wire), &frame) != 0) {
        return 7;
    }
    frame.load = BRAVION_SENSOR_NOT_CONNECTED;
    frame.external.largest_free_bytes = 10;
    frame.external.free_bytes = 9;
    if (bravion_encode_frame(wire, sizeof(wire), &frame) != 0) {
        return 8;
    }
    return 0;
}
