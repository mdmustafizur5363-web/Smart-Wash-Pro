import { useEffect, useState } from 'react'

interface HardwareStatus {
  mode: string
  hardware_connected: boolean
  state: string
  weight_kg: number | null
  water_temperature_c: number | null
  spin_speed_rpm: number | null
  remaining_time_seconds: number | null
  water_level_percent: number | null
  door_locked: boolean
  error_code: string | null
}

interface SystemHealth {
  cpu: {
    usage_percent: number
    temperature_c: number | null
  }
  memory: {
    usage_percent: number
    available_gib: number
  }
  power: {
    status: string
  }
}

interface Snapshot {
  hardware: HardwareStatus
  system: SystemHealth
}

interface LiveState {
  status: 'connecting' | 'online' | 'offline'
  data: Snapshot | null
}

async function fetchJson<T>(
  url: string,
  signal: AbortSignal,
): Promise<T> {
  const response = await fetch(url, {
    signal,
    cache: 'no-store',
  })

  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`)
  }

  return response.json() as Promise<T>
}

export function useLiveDashboard() {
  const [live, setLive] = useState<LiveState>({
    status: 'connecting',
    data: null,
  })

  useEffect(() => {
    let cancelled = false
    let timer: number | undefined
    let controller: AbortController | undefined

    async function refresh() {
      controller = new AbortController()
      const current = controller

      const timeout = window.setTimeout(
        () => current.abort(),
        5000,
      )

      try {
        const [hardware, system] = await Promise.all([
          fetchJson<HardwareStatus>(
            '/api/v1/hardware/status',
            current.signal,
          ),
          fetchJson<SystemHealth>(
            '/api/v1/system/health',
            current.signal,
          ),
        ])

        if (!cancelled) {
          setLive({
            status: 'online',
            data: { hardware, system },
          })
        }
      } catch {
        if (!cancelled) {
          setLive({
            status: 'offline',
            data: null,
          })
        }
      } finally {
        window.clearTimeout(timeout)
        current.abort()

        if (!cancelled) {
          timer = window.setTimeout(refresh, 2000)
        }
      }
    }

    void refresh()

    return () => {
      cancelled = true
      controller?.abort()
      window.clearTimeout(timer)
    }
  }, [])

  return live
}
