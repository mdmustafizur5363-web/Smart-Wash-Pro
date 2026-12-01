#include "telemetry_wire.h"

#include <stdbool.h>
#include <inttypes.h>
#include <stdio.h>

#define CRC_SUFFIX_BYTES 10U

uint32_t bravion_crc32(const void *data, size_t length)
{
    const uint8_t *bytes = data;
    uint32_t crc = UINT32_MAX;
    for (size_t index = 0; index < length; ++index) {
        crc ^= bytes[index];
        for (unsigned bit = 0; bit < 8; ++bit) {
            crc = (crc >> 1) ^ ((crc & 1U) ? UINT32_C(0xedb88320) : 0U);
        }
    }
    return crc ^ UINT32_MAX;
}

static bool valid_heap(const bravion_heap_t *heap)
{
    return heap->min_free_bytes <= heap->free_bytes && heap->largest_free_bytes <= heap->free_bytes;
}

static bool valid_sensor(bravion_sensor_state_t state)
{
    return state == BRAVION_SENSOR_NOT_CONNECTED || state == BRAVION_SENSOR_UNSUPPORTED ||
           state == BRAVION_SENSOR_FAULT;
}

size_t bravion_encode_frame(char *buffer, size_t capacity, const bravion_telemetry_t *frame)
{
    if (buffer == NULL || frame == NULL || frame->uptime_ms > INT64_MAX ||
        !valid_heap(&frame->internal) || !valid_sensor(frame->load) || !valid_sensor(frame->turbidity) ||
        !valid_sensor(frame->water_temperature) || !valid_sensor(frame->water_level)) {
        return 0;
    }

    static const char hex[] = "0123456789abcdef";
    char session[2 * BRAVION_SESSION_BYTES + 1];
    for (size_t index = 0; index < BRAVION_SESSION_BYTES; ++index) {
        session[2 * index] = hex[frame->session[index] >> 4];
        session[2 * index + 1] = hex[frame->session[index] & 0xfU];
    }
    session[sizeof(session) - 1] = '\0';

    char external[33] = "-|-|-";
    if (frame->external_state == BRAVION_MEMORY_AVAILABLE) {
        if (!valid_heap(&frame->external)) {
            return 0;
        }
        const int length = snprintf(external, sizeof(external), "%" PRIu32 "|%" PRIu32 "|%" PRIu32,
                                    frame->external.free_bytes, frame->external.min_free_bytes,
                                    frame->external.largest_free_bytes);
        if (length < 0 || (size_t)length >= sizeof(external)) {
            return 0;
        }
    } else if (frame->external_state != BRAVION_MEMORY_DISABLED &&
               frame->external_state != BRAVION_MEMORY_UNAVAILABLE) {
        return 0;
    }

    int payload_length = snprintf(buffer, capacity,
        "BRAVION_TLM|%d|" BRAVION_FIRMWARE_VERSION "|%s|%" PRIu32 "|%" PRIu64
        "|HB|%" PRIu32 "|%" PRIu32 "|%" PRIu32 "|%c|%s|%c|%c|%c|%c",
        BRAVION_PROTOCOL_VERSION, session, frame->sequence, frame->uptime_ms,
        frame->internal.free_bytes, frame->internal.min_free_bytes, frame->internal.largest_free_bytes,
        frame->external_state, external, frame->load, frame->turbidity, frame->water_temperature,
        frame->water_level);
    if (payload_length < 0 || (size_t)payload_length + CRC_SUFFIX_BYTES >= capacity ||
        (size_t)payload_length + CRC_SUFFIX_BYTES + 1U > BRAVION_MAX_FRAME) {
        return 0;
    }

    size_t used = (size_t)payload_length;
    int suffix_length = snprintf(buffer + used, capacity - used, "*%08" PRIx32 "\n",
                                 bravion_crc32(buffer, used));
    return suffix_length == (int)CRC_SUFFIX_BYTES ? used + CRC_SUFFIX_BYTES : 0;
}
