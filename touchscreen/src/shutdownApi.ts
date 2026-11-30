export const shutdownPath = '/api/v1/system/shutdown'
const brokerRejections = new Set([
  'SHUTDOWN_FORBIDDEN', 'SHUTDOWN_UNAVAILABLE', 'WASH_ACTIVE', 'UNSAFE_OUTPUTS',
  'PERSISTENCE_UNSAFE', 'DATABASE_UNAVAILABLE', 'BACKUP_UNAVAILABLE', 'BACKUP_ACTIVE',
])

function options(timeout: number): RequestInit {
  return {
    method: 'POST', mode: 'same-origin', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
    headers: { 'X-Bravion-Shutdown-Intent': 'kiosk' }, signal: AbortSignal.timeout(timeout),
  }
}

export async function shutdownAccess(): Promise<boolean | null> {
  try {
    const response = await fetch(shutdownPath + '/access', options(3000))
    if (response.ok) {
      const value = (await response.json()).in_progress
      if (typeof value === 'boolean') return value
    }
  } catch {
    // Treat a failed probe as unavailable.
  }
  return null
}

export type ShutdownResult = { status: 'accepted' | 'rejected' | 'uncertain'; message: string }

export async function requestShutdown(send: typeof fetch = fetch): Promise<ShutdownResult> {
  const uncertain: ShutdownResult = { status: 'uncertain', message: 'Shutdown status is uncertain. Do not repeat the request.' }
  try {
    const response = await send(shutdownPath, options(16000))
    const data = await response.json()
    if (response.status === 202 && data.status === 'accepted') {
      return { status: 'accepted', message: 'Shutting down safely...' }
    }
    if (response.status === 409 && data.error?.code === 'SHUTDOWN_IN_PROGRESS') {
      return { status: 'uncertain', message: 'Shutdown is already in progress. Do not repeat the request.' }
    }
    if (!response.ok && brokerRejections.has(data.error?.code) && typeof data.error?.message === 'string') {
      return { status: 'rejected', message: data.error.message }
    }
    return uncertain
  } catch {
    return uncertain
  }
}
