#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
encoder=../bravion_esp32s3_telemetry_bench/main
temporary=$(mktemp -d)
trap 'rm -f -- "$temporary/encoder-test" "$temporary/wire"; rmdir -- "$temporary"' EXIT

python3 -B -m unittest -v test_pi_uart_heartbeat test_pi_uart_telemetry
"${CC:-cc}" -std=c17 -Wall -Wextra -Werror -pedantic -I "$encoder" \
    "$encoder/telemetry_wire.c" test_telemetry_wire.c -o "$temporary/encoder-test"
"$temporary/encoder-test" > "$temporary/wire"
cmp -- telemetry_golden.txt "$temporary/wire"
printf 'Portable C encoder and four shared golden wire vectors passed.\n'
