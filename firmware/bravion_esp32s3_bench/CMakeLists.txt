# BRAVION ESP32-S3 bench firmware foundation (Phase 03.1). Build-only until flashing is approved.
cmake_minimum_required(VERSION 3.22)

set(PROJECT_VER "0.1.0-bench")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
idf_build_set_property(MINIMAL_BUILD ON)
project(bravion_esp32s3_bench)
