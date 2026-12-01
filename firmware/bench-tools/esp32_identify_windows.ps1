# Read-only ESP32-S3 USB enumeration on the Windows workstation.
# Uses the Plug and Play database only: never opens a COM port, never toggles DTR/RTS, never resets the board.
# Serial numbers are reduced to a short hash so the log can be shared without exposing them.
$ErrorActionPreference = 'Stop'
$stamp = [DateTime]::UtcNow.ToString('s') + 'Z'
"== ESP32-S3 USB enumeration (read-only) $stamp"
$devices = Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match '^USB\\VID_(10C4&PID_EA60|303A&PID_[0-9A-F]{4})' }
if (-not $devices) {
    "No CP210x (10c4:ea60) or Espressif native USB (303a:*) device present."
} else {
    foreach ($d in $devices) {
        $id = $d.InstanceId
        $vidpid = ($id -replace '^USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4}).*', '$1:$2').ToLower()
        $serial = ($id -split '\\')[-1]
        $sha = [System.Security.Cryptography.SHA256]::Create()
        $tag = -join ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($serial))[0..3] | ForEach-Object { $_.ToString('x2') })
        $port = (Get-PnpDeviceProperty -InstanceId $id -KeyName 'DEVPKEY_Device_FriendlyName' -ErrorAction SilentlyContinue).Data
        $driver = (Get-PnpDeviceProperty -InstanceId $id -KeyName 'DEVPKEY_Device_DriverProvider' -ErrorAction SilentlyContinue).Data
        "{0}  status={1}  class={2}  name={3}  driver={4}  serial-tag={5}" -f $vidpid, $d.Status, $d.Class, $port, $driver, $tag
    }
}
"-- COM port children (names only)"
Get-PnpDevice -PresentOnly -Class Ports -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -match 'VID_10C4|VID_303A' } |
    ForEach-Object { "  $($_.FriendlyName)  status=$($_.Status)" }
