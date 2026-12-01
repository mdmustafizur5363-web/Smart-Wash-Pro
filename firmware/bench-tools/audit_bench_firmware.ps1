# Audit the built bench images for linked radio/GPIO-output code and record installed tool versions.
# Read-only: inspects build outputs and the isolated toolchain only.
$ErrorActionPreference = 'Continue'
$env:IDF_TOOLS_PATH = 'C:\BRAVION-Dev\esp\tools'
$env:IDF_PATH = 'C:\BRAVION-Dev\esp\esp-idf-v6.1.1'
$env:PYTHONNOUSERSITE = '1'
. "$env:IDF_PATH\export.ps1" 2>&1 | Out-Null
$out = 'C:\BRAVION-Dev\build'
$lines = @("BRAVION bench firmware audit $([DateTime]::UtcNow.ToString('s'))Z")
$nm = (Get-Command xtensa-esp-elf-nm).Source
$forbidden = 'esp_wifi_init|esp_wifi_start|esp_bt_controller_init|esp_bluedroid|nimble_port_init|ble_hs_|gpio_set_level|gpio_config|gpio_set_direction|ledc_|rmt_new|led_strip|uart_write_bytes|esp_flash_write|esp_flash_erase|spi_flash_write|nvs_set|esp_ota_'
foreach ($name in 'smoke', 'n8r8') {
    $elf = "$out\bravion_esp32s3_bench-$name\bravion_esp32s3_bench.elf"
    $symbols = & $nm --defined-only $elf 2>$null
    $hits = $symbols | Select-String -Pattern "\s($forbidden)" | ForEach-Object { ($_.Line -split '\s+')[-1] } | Sort-Object -Unique
    $lines += "== ${name}: defined symbols $($symbols.Count); radio/GPIO-output/flash-write/NVS/OTA symbols linked: $(if ($hits) { $hits -join ', ' } else { 'none' })"
    $psram = $symbols | Select-String -Pattern '\sesp_psram_(init|get_size|is_initialized)$' | ForEach-Object { ($_.Line -split '\s+')[-1] }
    $lines += "   PSRAM driver symbols: $(if ($psram) { $psram -join ', ' } else { 'none' })"
}
$lines += '== installed ESP-IDF tools (isolated IDF_TOOLS_PATH)'
$lines += (& python "$env:IDF_PATH\tools\idf_tools.py" list 2>&1 | Select-String -Pattern 'installed|^\* ' | ForEach-Object { '  ' + $_.Line.Trim() })
$lines += '== idf_tools check'
$lines += (& python "$env:IDF_PATH\tools\idf_tools.py" check 2>&1 | Select-Object -Last 8 | ForEach-Object { '  ' + $_ })
$lines += '== Python environment packages (selected)'
$lines += (& python -m pip list --disable-pip-version-check 2>$null | Select-String -Pattern '^(esptool|esp-idf-kconfig|esp-idf-size|esp-idf-monitor|idf-component-manager|cryptography|pyserial|setuptools)\s' | ForEach-Object { '  ' + $_.Line })
$lines += '== disk usage under C:\BRAVION-Dev'
foreach ($d in 'esp\esp-idf-v6.1.1', 'esp\tools\tools', 'esp\tools\python_env', 'esp\tools\dist', 'esp\downloads', 'build') {
    $p = "C:\BRAVION-Dev\$d"
    if (Test-Path $p) { $lines += "  {0,-22} {1,8:N0} MB" -f $d, ((Get-ChildItem $p -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1MB) }
}
$lines += "  C: free after install: {0:N1} GB" -f ((Get-PSDrive C).Free / 1GB)
$lines += '== system PATH untouched'
$lines += "  user PATH contains BRAVION-Dev: $([bool]([Environment]::GetEnvironmentVariable('Path','User') -match 'BRAVION-Dev'))"
$lines += "  machine PATH contains BRAVION-Dev: $([bool]([Environment]::GetEnvironmentVariable('Path','Machine') -match 'BRAVION-Dev'))"
$lines += "  persistent IDF_PATH/IDF_TOOLS_PATH set for user: $([bool]([Environment]::GetEnvironmentVariable('IDF_PATH','User') -or [Environment]::GetEnvironmentVariable('IDF_TOOLS_PATH','User')))"
$lines | Set-Content -Encoding utf8 "$out\AUDIT-REPORT.txt"
$lines
