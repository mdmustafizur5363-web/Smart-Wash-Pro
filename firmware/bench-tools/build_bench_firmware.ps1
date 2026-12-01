[CmdletBinding()]
param(
    [string] $OutputRoot = 'C:\BRAVION-Dev\build'
)

# ESP-IDF writes informational messages to stderr. Windows PowerShell 5.1 can
# turn those into terminating errors under Stop, so check native exit codes.
$ErrorActionPreference = 'Continue'
$env:IDF_TOOLS_PATH = 'C:\BRAVION-Dev\esp\tools'
$env:IDF_PATH = 'C:\BRAVION-Dev\esp\esp-idf-v6.1.1'
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONUTF8 = '1'
$env:IDF_COMPONENT_MANAGER = '0'
$project = Join-Path (Split-Path -Parent $PSScriptRoot) 'bravion_esp32s3_bench'

$out = Join-Path $OutputRoot ('phase-03-1-a2-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ'))
New-Item -ItemType Directory -Path $out -ErrorAction Stop | Out-Null
$report = Join-Path $out 'BUILD-REPORT.txt'
Write-Output "Evidence directory: $out"
. "$env:IDF_PATH\export.ps1" *> "$out\activation.log"

$python = (Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$gcc = (Get-Command xtensa-esp-elf-gcc.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$cmake = (Get-Command cmake.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$ninja = (Get-Command ninja.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
foreach ($tool in $python, $gcc, $cmake, $ninja) {
    if (-not $tool.StartsWith("$env:IDF_TOOLS_PATH\", [StringComparison]::OrdinalIgnoreCase)) {
        throw "ESP-IDF did not activate its isolated tools. See $out\activation.log"
    }
}

$idf = Join-Path $env:IDF_PATH 'tools\idf.py'
$idfVersion = (& $python $idf --version 2>> "$out\activation.log") -join ' '
if ($LASTEXITCODE -ne 0 -or $idfVersion -notmatch '^ESP-IDF v6\.1\.1(-dirty)?$') {
    throw "Expected ESP-IDF v6.1.1. Got '$idfVersion'. See $out\activation.log"
}

$lines = @("BRAVION ESP32-S3 bench build $([DateTime]::UtcNow.ToString('s'))Z", '', '== toolchain')
$lines += "idf.py: $idfVersion"
$lines += "Python: $(& $python --version) ($python)"
$lines += "Compiler: $(& $gcc --version | Select-Object -First 1)"
$lines += "CMake: $(& $cmake --version | Select-Object -First 1)"
$lines += "Ninja: $(& $ninja --version)"
$lines += "esptool: $(& $python -m esptool version | Select-Object -Last 1)"

$configs = [ordered]@{
    'smoke' = 'sdkconfig.defaults'
    'n8r8'  = 'sdkconfig.defaults;sdkconfig.n8r8'
}
$failed = $false
foreach ($name in $configs.Keys) {
    $build = Join-Path $out "bravion_esp32s3_bench-$name"
    $log = "$build.log"
    $lines += '', "== build: $name (defaults: $($configs[$name]))"
    Write-Output "Building $name. See $log."
    & $python $idf -C $project -B $build -D "SDKCONFIG=$build\sdkconfig" -D "SDKCONFIG_DEFAULTS=$($configs[$name])" -D IDF_TARGET=esp32s3 --no-ccache build *>&1 |
        ForEach-Object { [string] $_ } | Set-Content -Encoding utf8 -Path $log -ErrorAction Stop
    $buildExit = $LASTEXITCODE
    $lines += "idf.py build exit code: $buildExit"
    if ($buildExit -ne 0) {
        $lines += "BUILD FAILED. See $log."
        $failed = $true
        continue
    }

    $lines += '-- effective sdkconfig'
    $lines += Select-String -LiteralPath "$build\sdkconfig" -Pattern '^(CONFIG_(IDF_TARGET=|ESPTOOLPY_FLASH(SIZE|MODE|FREQ)=|PARTITION_TABLE_(SINGLE_APP|OFFSET)=|SPIRAM|ESP_CONSOLE_UART_(DEFAULT|BAUDRATE)=|BT_ENABLED=|ESP_WIFI(_REMOTE)?_ENABLED=)|# CONFIG_(SPIRAM|BT_ENABLED|ESP_WIFI(_REMOTE)?_ENABLED) is not set)' |
        ForEach-Object { $_.Line }
    $lines += '-- image capacity checks'
    $lines += Select-String -LiteralPath $log -Pattern '^(Bootloader|bravion_esp32s3_bench\.bin) binary size' |
        ForEach-Object { $_.Line }

    $lines += '-- partition table'
    $lines += & $python "$env:IDF_PATH\components\partition_table\gen_esp32part.py" "$build\partition_table\partition-table.bin" 2>&1 |
        ForEach-Object { [string] $_ }
    $partitionExit = $LASTEXITCODE
    $lines += "partition parser exit code: $partitionExit"
    if ($partitionExit -ne 0) {
        $failed = $true
    }

    foreach ($image in 'bootloader\bootloader.bin', 'bravion_esp32s3_bench.bin') {
        $lines += "-- offline image-info: $image"
        $lines += & $python -m esptool --chip esp32s3 image-info "$build\$image" 2>&1 | ForEach-Object { [string] $_ }
        $imageExit = $LASTEXITCODE
        $lines += "image-info exit code: $imageExit"
        if ($imageExit -ne 0) {
            $failed = $true
        }
    }

    $lines += '-- SHA-256'
    foreach ($file in 'bootloader\bootloader.bin', 'partition_table\partition-table.bin',
                      'bravion_esp32s3_bench.bin', 'bravion_esp32s3_bench.elf') {
        $artifact = Get-Item -LiteralPath "$build\$file" -ErrorAction Stop
        $hash = Get-FileHash -Algorithm SHA256 -LiteralPath $artifact.FullName -ErrorAction Stop
        $lines += '{0}  {1}  ({2} bytes)' -f $hash.Hash.ToLowerInvariant(), $file, $artifact.Length
    }
}
$lines | Set-Content -Encoding utf8 -LiteralPath $report -ErrorAction Stop
Write-Output "Build report: $report"
if ($failed) {
    exit 1
}
exit 0

