import platform
import subprocess
import time
from datetime import datetime, timezone

import psutil

from backend.app.core.config import PROJECT_ROOT


def run_vcgencmd(command: str):
    try:
        result = subprocess.run(
            ["vcgencmd", command],
            capture_output=True,
            text=True,
            check=True,
            timeout=2,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def get_cpu_temperature():
    result = run_vcgencmd("measure_temp")

    if result:
        try:
            return float(
                result.split("=")[1].replace("'C", "")
            )
        except (ValueError, IndexError):
            pass

    return None


def get_power_status():
    result = run_vcgencmd("get_throttled")

    if not result:
        return {
            "status": "unknown",
            "raw": None,
        }

    try:
        flags = int(result.split("=")[1], 16)
    except (ValueError, IndexError):
        return {
            "status": "unknown",
            "raw": result,
        }

    return {
        "status": "normal" if flags == 0 else "warning",
        "raw": hex(flags),
        "undervoltage_now": bool(flags & (1 << 0)),
        "frequency_capped_now": bool(flags & (1 << 1)),
        "throttling_now": bool(flags & (1 << 2)),
        "temperature_limit_now": bool(flags & (1 << 3)),
        "undervoltage_occurred": bool(flags & (1 << 16)),
        "frequency_capped_occurred": bool(flags & (1 << 17)),
        "throttling_occurred": bool(flags & (1 << 18)),
        "temperature_limit_occurred": bool(flags & (1 << 19)),
    }


def get_system_health():
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(str(PROJECT_ROOT))
    gib = 1024 ** 3

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "system": {
            "hostname": platform.node(),
            "architecture": platform.machine(),
            "kernel": platform.release(),
            "uptime_seconds": int(time.time() - psutil.boot_time()),
        },
        "cpu": {
            "usage_percent": psutil.cpu_percent(interval=0.1),
            "cores": psutil.cpu_count(),
            "temperature_c": get_cpu_temperature(),
        },
        "memory": {
            "total_gib": round(memory.total / gib, 2),
            "available_gib": round(memory.available / gib, 2),
            "usage_percent": memory.percent,
        },
        "storage": {
            "total_gib": round(disk.total / gib, 2),
            "used_gib": round(disk.used / gib, 2),
            "free_gib": round(disk.free / gib, 2),
            "usage_percent": disk.percent,
        },
        "power": get_power_status(),
    }
