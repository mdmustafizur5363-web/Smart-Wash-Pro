idf_component_register(SRCS "main.c"
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES esp_system spi_flash esp_app_format esp_timer esp_psram)
