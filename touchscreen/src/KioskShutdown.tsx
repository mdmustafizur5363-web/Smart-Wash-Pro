import { useEffect, useRef, useState } from 'react'
import { requestShutdown, shutdownAccess } from './shutdownApi'
import type { ShutdownResult } from './shutdownApi'

export function KioskShutdown({ online }: { online: boolean }) {
  const [access, setAccess] = useState<boolean | null>(null)
  const [open, setOpen] = useState(false)
  const [pending, setPending] = useState(false)
  const [result, setResult] = useState<ShutdownResult | null>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const locked = useRef(false)
  const canCancel = !pending && (!result || result.status === 'rejected')

  useEffect(() => {
    if (!online) return
    let current = true
    let next: ReturnType<typeof setTimeout>
    async function probe() {
      const state = await shutdownAccess()
      if (!current) return
      setAccess(state)
      next = setTimeout(() => void probe(), 2500)
    }
    void probe()
    return () => { current = false; clearTimeout(next) }
  }, [online])

  useEffect(() => {
    const element = dialog.current
    if (open && element && !element.open) {
      element.showModal()
      cancel.current?.focus()
    } else if (!open && element?.open) {
      element.close()
      trigger.current?.focus()
    }
  }, [open])

  useEffect(() => {
    if (result?.status !== 'accepted') return
    let current = true
    let timer: ReturnType<typeof setTimeout>
    async function checkHandoff() {
      const state = await shutdownAccess()
      if (!current) return
      if (state === false) {
        locked.current = false
        setResult({ status: 'rejected', message: 'Shutdown was safely aborted. You can try again.' })
      } else {
        timer = setTimeout(() => void checkHandoff(), 2000)
      }
    }
    timer = setTimeout(() => void checkHandoff(), 2000)
    return () => { current = false; clearTimeout(timer) }
  }, [result])
  function dismiss() {
    if (!locked.current) setOpen(false)
  }

  async function confirm() {
    if (access !== false || !online || locked.current || !dialog.current?.open) return
    locked.current = true
    setPending(true)
    setResult(null)
    const next = await requestShutdown()
    setResult(next)
    setPending(false)
    if (next.status === 'rejected') locked.current = false
  }

  return <>
    <button type="button" className="shutdown-trigger" ref={trigger} aria-label="Shut down system"
      title={access !== null && online ? 'Shut down system' : 'Shutdown is unavailable from this session'}
      disabled={access !== false || !online || (result !== null && result.status !== 'rejected')}
      onClick={() => { setResult(null); setOpen(true) }}>
      <svg aria-hidden="true" viewBox="0 0 24 24" width="22" height="22" fill="none"
        stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
        <path d="M12 2.75v9.5M6.4 5.5a8.25 8.25 0 1 0 11.2 0" />
      </svg>
    </button>
    <dialog ref={dialog} className="shutdown-dialog" aria-labelledby="shutdown-title" aria-describedby="shutdown-description"
      onCancel={(event) => { event.preventDefault(); dismiss() }}>
      <h2 id="shutdown-title">Shutdown System?</h2>
      <p id="shutdown-description">Are you sure you want to shut down BRAVION Smart Wash Pro?</p>
      {pending && <p role="status">Checking shutdown safety…</p>}
      {result && <p className={result.status === 'accepted' ? 'shutdown-message' : 'alert'} role="status">{result.message}</p>}
      {(!result || result.status === 'rejected') && <div className="actions">
        <button type="button" ref={cancel} disabled={!canCancel} onClick={dismiss}>Cancel</button>
        <button type="button" className="danger" disabled={pending || !online || access !== false} onClick={() => void confirm()}>Shutdown</button>
      </div>}
    </dialog>
  </>
}
