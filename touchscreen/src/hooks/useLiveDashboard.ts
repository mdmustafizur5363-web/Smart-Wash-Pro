import { useCallback, useEffect, useRef, useState } from 'react'
import { CommandChannel, commandObservation, readSnapshot, requestJson, shouldPublish, simulationPath, startUnavailable } from '../simulationApi'
import type { Intent, SimulationSnapshot } from '../simulationApi'

type Connection = 'connecting' | 'online' | 'stale'
interface LiveState {
  connection: Connection
  snapshot: SimulationSnapshot | null
}

export function useLiveDashboard() {
  const [live, setLive] = useState<LiveState>({ connection: 'connecting', snapshot: null })
  const [pending, setPending] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const current = useRef<LiveState>(live)
  const sequence = useRef(0)
  const publishedSequence = useRef(0)
  const retiredGenerations = useRef<string[]>([])
  const channel = useRef(new CommandChannel())
  const submitting = useRef(false)

  const refresh = useCallback(async (signal?: AbortSignal) => {
    const requestSequence = ++sequence.current
    try {
      const snapshot = readSnapshot(await requestJson<unknown>(simulationPath + '/status', { signal }))
      if (!signal?.aborted && shouldPublish(
        requestSequence, publishedSequence.current, current.current.snapshot, snapshot, retiredGenerations.current,
      )) {
        const previous = current.current.snapshot
        if (previous && previous.generation !== snapshot.generation) {
          retiredGenerations.current = [...retiredGenerations.current.slice(-7), previous.generation]
        }
        publishedSequence.current = requestSequence
        current.current = { connection: 'online', snapshot }
        setLive(current.current)
      }
      return current.current.snapshot ?? snapshot
    } catch (error) {
      if (!signal?.aborted && requestSequence >= publishedSequence.current) {
        publishedSequence.current = requestSequence
        current.current = { ...current.current, connection: 'stale' }
        setLive(current.current)
      }
      throw error
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    let delay = 1000
    async function poll() {
      try {
        await refresh(controller.signal)
        delay = 1000
      } catch {
        delay = Math.min(delay * 2, 8000)
      }
      if (!controller.signal.aborted) timer = window.setTimeout(poll, delay)
    }
    void poll()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [refresh])

  async function send(intent: Intent) {
    if (submitting.current) return null
    if (live.connection !== 'online' || current.current.connection !== 'online') {
      setNotice('Wait for the simulation to reconnect before sending a command.')
      return null
    }
    // An action belongs to the state shown to the operator, even before a poll has rendered.
    const latest = current.current.snapshot
    const snapshot = commandObservation(live.snapshot, latest, intent.action)
    if (!snapshot) {
      setNotice(intent.action === 'start' && latest?.start_blocker
        ? startUnavailable(latest)
        : 'The current simulation state changed. Review the displayed values and try again.')
      return null
    }
    submitting.current = true
    setPending(true)
    setNotice(null)
    try {
      const result = await channel.current.issue(intent, snapshot, {
        send: (body) => requestJson(simulationPath + '/commands', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        }),
        status: refresh,
        receipt: (id, generation) => requestJson(simulationPath + '/commands/' + id + '?generation=' + generation),
      })
      if (result.kind === 'rejected' || result.kind === 'unknown') setNotice(result.message)
      if (result.kind !== 'confirmed') return null
      if (current.current.connection !== 'online') {
        setNotice('The command was acknowledged. Wait for live status before continuing.')
        return null
      }
      return current.current.snapshot
    } catch {
      setNotice('Could not issue the command. Check the current machine state.')
      return null
    } finally {
      submitting.current = false
      setPending(false)
    }
  }

  return { ...live, pending, notice, send, clearNotice: () => setNotice(null) }
}
