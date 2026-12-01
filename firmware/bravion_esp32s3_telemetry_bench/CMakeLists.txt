cmake_minimum_required(VERSION 3.22)

set(PROJECT_VER "0.2.0-bench")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
idf_build_set_property(MINIMAL_BUILD ON)
project(bravion_esp32s3_telemetry_bench)
