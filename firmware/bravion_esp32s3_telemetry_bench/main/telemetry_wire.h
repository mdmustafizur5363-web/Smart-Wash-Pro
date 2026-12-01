#ifndef BRAVION_TELEMETRY_WIRE_H
#define BRAVION_TELEMETRY_WIRE_H

#include <stddef.h>
#include <stdint.h>

#define BRAVION_PROTOCOL_VERSION 2
#define BRAVION_FIRMWARE_VERSION "0.2.0-bench"
#define BRAVION_SESSION_BYTES 16
#define BRAVION_MAX_FRAME 192

typedef enum {
    BRAVION_MEMORY_AVAILABLE = 'A',
    BRAVION_MEMORY_DISABLED = 'D',
    BRAVION_MEMORY_UNAVAILABLE = 'U',
} bravion_memory_state_t;

typedef enum {
    BRAVION_SENSOR_NOT_CONNECTED = 'N',
    BRAVION_SENSOR_UNSUPPORTED = 'U',
    BRAVION_SENSOR_FAULT = 'F',
} bravion_sensor_state_t;

typedef struct {
    uint32_t free_bytes;
    uint32_t min_free_bytes;
    uint32_t largest_free_bytes;
} bravion_heap_t;

typedef struct {
    uint8_t session[BRAVION_SESSION_BYTES];
    uint32_t sequence;
    uint64_t uptime_ms;
    bravion_heap_t internal;
    bravion_memory_state_t external_state;
    bravion_heap_t external;
    bravion_sensor_state_t load;
    bravion_sensor_state_t turbidity;
    bravion_sensor_state_t water_temperature;
    bravion_sensor_state_t water_level;
} bravion_telemetry_t;

uint32_t bravion_crc32(const void *data, size_t length);

/* Return the number of wire bytes, including LF, or zero if nothing can be sent. */
size_t bravion_encode_frame(char *buffer, size_t capacity, const bravion_telemetry_t *frame);

#endif
