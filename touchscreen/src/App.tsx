import { useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import './App.css'
import { CustomWashSetup } from './CustomWashSetup'
import { KioskShutdown } from './KioskShutdown'
import { useLiveDashboard } from './hooks/useLiveDashboard'
import { cycleReadingTargets, matchesWashReview, parseWeightDraft, planWashReview, requestJson, simulationPath, startUnavailable } from './simulationApi'
import type {
  Action, CustomWashLimits, HistoryPage, PersistenceHealth, Program, Session, SimulationSnapshot,
} from './simulationApi'

type Screen = 'home' | 'programs' | 'custom' | 'confirm' | 'cycle' | 'history' | 'session' | 'diagnostics'
type Live = ReturnType<typeof useLiveDashboard>

const terminal = ['completed', 'cancelled', 'fault']
const historyLimit = 5

function label(value: string) {
  return value.replaceAll('_', ' ').replace(/^\w/, (letter) => letter.toUpperCase())
}

function time(seconds: number | null | undefined) {
  if (seconds == null) return 'Unavailable'
  const minutes = Math.floor(seconds / 60)
  return String(minutes).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0')
}

function dateTime(utc: string | null | undefined) {
  return utc ? new Date(utc).toLocaleString() : 'Unavailable'
}

function can(live: Live, action: Action) {
  return live.connection === 'online' && !live.pending
    && live.snapshot?.allowed_commands.includes(action) === true
}

function useResource<T>(path: string | null, online: boolean, interval?: number) {
  const [result, setResult] = useState<{ path: string; data?: T; error?: string } | null>(null)
  useEffect(() => {
    if (!path || !online) return
    const controller = new AbortController()
    let timer: number | undefined
    async function read(url: string) {
      try {
        const data = await requestJson<T>(url, { signal: controller.signal })
        if (!controller.signal.aborted) setResult({ path: url, data })
      } catch (error) {
        if (!controller.signal.aborted) setResult({ path: url, error: (error as Error).message })
      } finally {
        if (interval && !controller.signal.aborted) timer = window.setTimeout(() => void read(url), interval)
      }
    }
    void read(path)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [path, online, interval])
  return result?.path === path ? result : null
}

function Metric({ name, children, target }: { name: string; children: ReactNode; target?: string | null }) {
  return <div className="metric">
    <span>{name}</span><strong>{children}</strong>{target && <small>{target}</small>}
  </div>
}

function Tag({ children }: { children: ReactNode }) {
  return <span className="tag">{children}</span>
}

function Home({ snapshot, navigate }: { snapshot: SimulationSnapshot | null; navigate: (next: Screen) => void }) {
  const state = snapshot?.cycle.state
  return (
    <div className="home-grid">
      <section className="panel machine-card">
        <div className="section-label">VISION FLT-90 <span>9 kg front load</span></div>
        <div className="machine-ring">
          <div className="machine-center">
            <span>Machine status</span>
            <strong>{state === 'idle' ? 'Standby' : state ? label(state) : 'Unavailable'}</strong>
          </div>
        </div>
        <div className="metrics two">
          <Metric name="Load">{snapshot ? snapshot.load.weight_kg + ' kg' : '—'}</Metric>
          <Metric name="Door lock">{snapshot ? snapshot.cycle.readings.door_locked ? 'Confirmed' : 'Released' : '—'}</Metric>
        </div>
        <button className="primary" onClick={() => navigate(state && state !== 'idle' ? 'cycle' : 'programs')}>
          {state && state !== 'idle' ? 'View current wash' : 'Set up a wash'}
        </button>
      </section>
      <section className="module-grid" aria-label="Home navigation">
        <button className="module-card" onClick={() => navigate('programs')}>
          <span className="module-icon" aria-hidden="true">◉</span><strong>Washing Programs</strong>
          <span>Choose a cycle and set the load</span>
        </button>
        <button className="module-card" onClick={() => navigate('history')}>
          <span className="module-icon" aria-hidden="true">◷</span><strong>Washing History</strong>
          <span>Review recent sessions</span>
        </button>
        <button className="module-card" onClick={() => navigate('diagnostics')}>
          <span className="module-icon" aria-hidden="true">⚙</span><strong>Diagnostics</strong>
          <span>Virtual sensors, safety and storage</span>
        </button>
        {['AI Garment Scanner', 'Smart Wardrobe', 'Voice Assistant'].map((name, index) => (
          <button key={name} className="module-card unavailable" disabled>
            <span className="module-icon" aria-hidden="true">{['◎', '▤', '♩'][index]}</span>
            <strong>{name}</strong><span>Unavailable</span>
          </button>
        ))}
      </section>
    </div>
  )
}

function ProgramSetup({ live, review, openCustom }: { live: Live; review: (snapshot: SimulationSnapshot) => void; openCustom: () => void }) {
  const programs = useResource<Program[]>(simulationPath + '/programs', live.connection === 'online')
  const [weight, setWeight] = useState(String(live.snapshot?.load_confirmed ? live.snapshot.load.weight_kg : 3))
  const [feedback, setFeedback] = useState<string | null>(null)
  const number = parseWeightDraft(weight)
  const applied = live.snapshot?.load_confirmed && live.snapshot.load.weight_kg === number
  const selected = live.snapshot?.selected_program
  const plan = planWashReview(live.connection === 'online' ? live.snapshot : null, weight)

  async function apply(event: FormEvent) {
    event.preventDefault()
    setFeedback(null)
    if (number !== null) await live.send({ action: 'set_load', weight_kg: number })
  }

  async function openReview() {
    setFeedback(null)
    if (plan.kind === 'ready' && live.snapshot) {
      review(live.snapshot)
    } else if (plan.kind === 'confirm_load') {
      const observed = await live.send({ action: 'set_load', weight_kg: plan.weight_kg })
      if (!observed) return
      const assessed = planWashReview(observed, weight)
      if (assessed.kind === 'ready') review(observed)
      else setFeedback(assessed.kind === 'blocked' ? assessed.message : 'The displayed load was not confirmed. Try again.')
    }
  }

  function updateWeight(draft: string) {
    setFeedback(null)
    setWeight(draft)
  }

  function adjust(delta: number) {
    const value = number ?? 0
    updateWeight(String(Math.min(20, Math.max(0, Math.round((value + delta) * 10) / 10))))
  }

  return (
    <div className="workspace-grid">
      <section className="panel">
        <h2>Washing program</h2>
        {programs?.error && <p className="alert">{programs.error}</p>}
        {!programs?.data && <p className="muted">Program list unavailable until connected.</p>}
        <div className="program-list">
          {programs?.data?.map((option) => (
            <button key={option.id} className="choice" aria-pressed={selected?.id === option.id}
              disabled={!can(live, 'select_program')}
              onClick={() => {
                setFeedback(null)
                void live.send({ action: 'select_program', program_id: option.id })
              }}>
              <strong>{option.name}</strong>
              <span>{option.program.target_temperature_c == null ? 'Unheated' : option.program.target_temperature_c + ' °C'}
                {' · '}{option.program.spin_speed_rpm} RPM · {option.program.rinse_count} rinses</span>
            </button>
          ))}
          <button className="choice" disabled={!can(live, 'configure_custom')} aria-pressed={selected?.id === 'custom'}
            onClick={openCustom}>
            <strong>Custom Wash</strong>
            <span>Configure wash, spin and fill targets</span>
          </button>
        </div>
      </section>
      <section className="panel load-panel">
        <h2>Simulated laundry</h2>
        <p className="muted">Capacity {live.snapshot?.load.capacity_kg ?? 9} kg</p>
        <form onSubmit={(event) => void apply(event)}>
          <label htmlFor="weight">Load weight (kg)</label>
          <div className="stepper">
            <button type="button" aria-label="Decrease weight" disabled={!can(live, 'set_load')} onClick={() => adjust(-0.5)}>−</button>
            <input id="weight" type="number" inputMode="decimal" min="0" max="20" step="any" value={weight}
              disabled={!can(live, 'set_load')} onChange={(event) => updateWeight(event.target.value)} />
            <button type="button" aria-label="Increase weight" disabled={!can(live, 'set_load')} onClick={() => adjust(0.5)}>+</button>
          </div>
          <button type="submit" disabled={number === null || !can(live, 'set_load')}>Apply load</button>
        </form>
        <div className="load-result" aria-live="polite">
          {applied && <Tag>{label(live.snapshot?.load.category ?? '')} · {number} kg</Tag>}
          {selected?.id === 'custom' && <div className="custom-water-summary">
            {selected.manual_fill_target_percent == null ? 'Automatic fill selected' : 'Configured manual fill ' + selected.manual_fill_target_percent + '%'}
            {applied && live.snapshot?.recommended_fill_target_percent != null
              && <div>Automatic recommendation {live.snapshot.recommended_fill_target_percent}%</div>}
          </div>}
          <div>{feedback ?? (plan.kind === 'blocked' ? plan.message
            : plan.kind === 'confirm_load' ? 'Review validates the displayed load. You confirm Start on the next screen.' : null)}</div>
        </div>
        <button className="primary" disabled={live.pending || plan.kind === 'blocked'}
          onClick={() => void openReview()}>Review and start</button>
      </section>
    </div>
  )
}

function ProgramConfirmation({ live, reviewed, start, back }: {
  live: Live; reviewed: SimulationSnapshot; start: () => void; back: () => void
}) {
  const snapshot = reviewed
  const option = snapshot.selected_program
  const changed = !matchesWashReview(reviewed, live.snapshot)
  const startAllowed = !changed && can(live, 'start')
  const unavailable = changed ? 'Setup changed. Return to setup and review before starting.'
    : startUnavailable(live.connection === 'online' ? live.snapshot : null)
  return (
    <section className={option?.id === 'custom' ? 'panel confirmation custom-confirmation' : 'panel confirmation'}>
      <div><h2>Confirm wash</h2><p className="muted">{option?.name ?? 'Choose a program'}</p></div>
      <div className={option?.id === 'custom' ? 'metrics three' : 'metrics two'}>
        <Metric name="Laundry">{snapshot?.load_confirmed ? snapshot.load.weight_kg + ' kg' : 'Unconfirmed'}</Metric>
        <Metric name="Wash temperature target">{!option ? '—' : option.program.target_temperature_c === null ? 'Unheated' : option.program.target_temperature_c + ' °C'}</Metric>
        <Metric name="Rinses">{option?.program.rinse_count ?? '—'}</Metric>
        <Metric name="Door lock">{snapshot?.cycle.readings.door_locked ? 'Confirmed' : 'Unconfirmed'}</Metric>
        {option?.id === 'custom' && <>
          <Metric name="Wash">{option.program.wash_duration_seconds} s · {option.program.wash_speed_rpm} RPM</Metric>
          <Metric name="Spin target">{option.program.spin_speed_rpm} RPM · {option.program.spin_duration_seconds} s</Metric>
          <Metric name="Wash and rinse fill target">
            {option.manual_fill_target_percent != null ? 'Manual ' + option.manual_fill_target_percent + '%'
              : snapshot?.recommended_fill_target_percent != null ? 'Automatic ' + snapshot.recommended_fill_target_percent + '%' : 'Unavailable'}
          </Metric>
        </>}
      </div>
      {!live.pending && !startAllowed && <p className="alert" role="status">{unavailable}</p>}
      <div className="actions">
        <button onClick={back}>Edit setup</button>
        <button className="primary" disabled={!startAllowed} onClick={() => { if (startAllowed) start() }}>Start wash</button>
      </div>
    </section>
  )
}

function FaultDetails({ fault }: { fault: NonNullable<Session['fault']> }) {
  return <div className="alert"><strong>{label(fault.code)}</strong><span>{label(fault.source)} · {label(fault.stage)}{fault.sensor ? ' · ' + label(fault.sensor) : ''}</span></div>
}

function CancelDialog({ live, close, confirm }: { live: Live; close: () => void; confirm: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    ref.current?.showModal()
  }, [])
  return (
    <dialog ref={ref} aria-labelledby="cancel-title" onCancel={close}>
      <h2 id="cancel-title">Cancel this wash?</h2>
      <p>The simulator will stop the drum and check whether the door can be released safely.</p>
      <div className="actions"><button autoFocus onClick={close}>Keep washing</button>
        <button className="danger" disabled={!can(live, 'cancel')} onClick={confirm}>Confirm cancellation</button></div>
    </dialog>
  )
}

function CycleDashboard({ live, setup }: { live: Live; setup: () => void }) {
  const [confirmCancel, setConfirmCancel] = useState(false)
  const snapshot = live.snapshot
  if (!snapshot) return <section className="panel"><h2>Machine status unavailable</h2></section>
  const { cycle, progress } = snapshot
  if (cycle.state === 'idle') {
    return <section className="panel empty"><h2>No active wash</h2><button className="primary" onClick={setup}>Set up a wash</button></section>
  }
  const cancelling = cycle.control_phase.startsWith('cancelling_')
  const pausing = cycle.control_phase === 'pausing'
  const settled = terminal.includes(cycle.state)
  const phase = cancelling ? label(cycle.control_phase) : pausing ? 'Pausing' : label(cycle.stage)
  const percent = cancelling ? progress.shutdown_progress_percent : progress.overall_progress_percent
  const eta = cancelling ? progress.estimated_shutdown_remaining_seconds : progress.estimated_remaining_cycle_seconds
  const reading = cycle.readings
  const targets = cycleReadingTargets(snapshot)
  const heading = cycle.state === 'fault' ? 'Wash faulted' : cycle.state === 'completed' ? 'Wash completed'
    : cycle.state === 'cancelled' ? 'Wash cancelled' : snapshot.selected_program?.name ?? 'Current wash'

  return (
    <div className="workspace-grid cycle-grid">
      <section className="panel cycle-panel">
        <div className="section-label">{settled ? 'Cycle result' : 'Live washing'} <Tag>{label(cycle.state)}</Tag></div>
        <h2>{heading}</h2>
        {cycle.fault && <FaultDetails fault={cycle.fault} />}
        <div className="progress-heading">
          <span>{cancelling ? 'Cancellation progress' : 'Wash progress'}</span>
          <strong>{percent == null ? 'Unavailable' : Math.floor(percent) + '%'}</strong>
        </div>
        {percent != null && <progress value={percent} max={100} aria-label={cancelling ? 'Cancellation progress' : 'Wash progress'} />}
        <div className="eta">
          <span>{settled ? 'Final stage' : cancelling ? 'Cancellation ETA' : 'Estimated time remaining'}</span>
          <strong>{settled ? label(cycle.stage) : cycle.state === 'paused' ? 'Paused' : time(eta)}</strong>
        </div>
        {!settled && <p className="stage">{phase}</p>}
        <div className="actions">
          {settled ? <button className="primary" disabled={!can(live, 'reset')}
            onClick={() => void live.send({ action: 'reset' }).then((accepted) => accepted && setup())}>Reset for new wash</button> :
            <>
              {cycle.state === 'paused'
                ? <button className="primary" disabled={!can(live, 'resume')} onClick={() => void live.send({ action: 'resume' })}>Resume</button>
                : <button className="primary" disabled={!can(live, 'pause')} onClick={() => void live.send({ action: 'pause' })}>Pause</button>}
              <button disabled={!can(live, 'cancel')} onClick={() => setConfirmCancel(true)}>Cancel wash</button>
            </>}
        </div>
        {settled && !snapshot.safety.reset_eligible && <p className="muted">Reset waits for safe simulated readings.</p>}
      </section>
      <section className="panel">
        <h2>Virtual readings</h2>
        <div className="metrics two">
          <Metric name="Measured temperature" target={targets.temperature}>{reading.water_temperature_c.toFixed(1)} °C</Metric>
          <Metric name="Measured water level" target={targets.water}>{reading.water_level_percent.toFixed(0)}%</Metric>
          <Metric name="Measured drum speed" target={targets.motor}>{reading.spin_speed_rpm} RPM</Metric>
          <Metric name="Rinses complete">{progress.rinses_completed} / {progress.total_rinses}</Metric>
          <Metric name="Door">{reading.door_closed ? 'Closed' : 'Open'}</Metric>
          <Metric name="Door lock">{reading.door_locked ? 'Confirmed' : 'Released'}</Metric>
        </div>
      </section>
      {confirmCancel && !settled && !cancelling && <CancelDialog live={live} close={() => setConfirmCancel(false)}
        confirm={() => { setConfirmCancel(false); void live.send({ action: 'cancel' }) }} />}
    </div>
  )
}

function History({ live, open }: { live: Live; open: (id: string) => void }) {
  const [filter, setFilter] = useState('')
  const [offset, setOffset] = useState(0)
  const page = useResource<HistoryPage>(
    simulationPath + '/history?limit=' + historyLimit + '&offset=' + offset + (filter ? '&status=' + filter : ''),
    live.connection === 'online',
  )
  return (
    <section className="panel history-panel">
      <div className="list-header">
        <h2>Washing history</h2>
        <label>Status <select value={filter} onChange={(event) => { setFilter(event.target.value); setOffset(0) }}>
          <option value="">All statuses</option>
          {['completed', 'cancelled', 'faulted', 'interrupted', 'preparing', 'running', 'pausing', 'paused', 'cancelling'].map((status) =>
            <option value={status} key={status}>{label(status)}</option>)}
        </select></label>
      </div>
      {page?.error && <p className="alert">{page.error}</p>}
      {!page && <p className="muted">{live.connection === 'online' ? 'Loading history…' : 'History unavailable while disconnected.'}</p>}
      {page?.data?.items.length === 0 && <p className="muted">No sessions on this page.</p>}
      <div className="history-list">
        {page?.data?.items.map((session) => (
          <button key={session.identity.session_id} className="history-row" onClick={() => open(session.identity.session_id)}>
            <strong>{dateTime(session.identity.started_at_utc)}</strong>
            <span>{session.identity.load.weight_kg} kg</span><Tag>{label(session.status)}</Tag>
          </button>
        ))}
      </div>
      <div className="actions page-actions">
        <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - historyLimit))}>Previous</button>
        <button disabled={page?.data?.items.length !== historyLimit} onClick={() => setOffset(offset + historyLimit)}>Next</button>
      </div>
    </section>
  )
}

function SessionDetail({ live, id }: { live: Live; id: string }) {
  const result = useResource<Session>(simulationPath + '/history/' + id, live.connection === 'online')
  const session = result?.data
  return (
    <section className="panel">
      <h2>Session details {session && <Tag>{label(session.status)}</Tag>}</h2>
      {result?.error && <p className="alert">{result.error}</p>}
      {!result && <p className="muted">Session details unavailable until loaded.</p>}
      {session && <>
        <div className="metrics three">
          <Metric name="Started">{dateTime(session.identity.started_at_utc)}</Metric>
          <Metric name={session.recovered_at_utc ? 'Recovered' : 'Ended'}>{dateTime(session.recovered_at_utc ?? session.terminal_at_utc)}</Metric>
          <Metric name={session.identity.custom_wash ? "Custom Wash" : "Program"}>{session.identity.program.target_temperature_c == null ? 'Unheated' : session.identity.program.target_temperature_c + ' °C'} · {session.identity.program.spin_speed_rpm} RPM</Metric>
          {session.identity.custom_wash && <>
            <Metric name="Configured wash">{session.identity.program.wash_duration_seconds} s · {session.identity.program.wash_speed_rpm} RPM</Metric>
            <Metric name="Configured spin">{session.identity.program.spin_duration_seconds} s · {session.identity.program.spin_speed_rpm} RPM</Metric>
            <Metric name="Wash and rinse fill target">
              {session.identity.custom_wash.manual_fill_target_percent == null ? 'Automatic' : 'Manual'} {session.identity.custom_wash.resolved_fill_target_percent}%
            </Metric>
          </>}
          <Metric name="Load">{session.identity.load.weight_kg} kg · {label(session.identity.load.category)}</Metric>
          <Metric name="Rinses">{session.rinses_completed} / {session.identity.program.rinse_count}</Metric>
          <Metric name="Last stage">{label(session.stage)}</Metric>
          <Metric name="Active">{session.active_seconds} s</Metric>
          <Metric name="Paused">{session.paused_seconds} s</Metric>
          <Metric name="Shutdown">{session.shutdown_seconds} s</Metric>
        </div>
        {session.fault && <FaultDetails fault={session.fault} />}
      </>}
    </section>
  )
}

function Diagnostics({ live }: { live: Live }) {
  const result = useResource<PersistenceHealth>(simulationPath + '/persistence', live.connection === 'online', 2000)
  const health = result?.data
  const safety = live.snapshot?.safety
  return (
    <div className="workspace-grid diagnostics-grid">
      <section className="panel">
        <div className="list-header"><h2>Safety and feedback</h2>{safety && <Tag>{label(safety.state)}</Tag>}</div>
        <div className="sample-list">
          {safety?.feedback.samples.map((sample) => (
            <div key={sample.channel}><span>{label(sample.channel)}</span><strong>{label(sample.health)} · {sample.age_ticks}s</strong></div>
          ))}
        </div>
        {safety?.active_hazards.map((hazard) => <p className="alert" key={hazard.code + '-' + hazard.sensor}>{label(hazard.code)}{hazard.sensor && ' · ' + label(hazard.sensor)}</p>)}
        {!safety && <p className="muted">No safety snapshot available.</p>}
      </section>
      <section className="panel">
        <div className="list-header"><h2>Persistence</h2>{health && <Tag>{health.degraded ? 'Degraded' : 'Operational'}</Tag>}</div>
        {result?.error && <p className="alert">{result.error}</p>}
        {health ? <div className="metrics two">
          <Metric name="Database">{health.database_available == null ? 'Not checked' : health.database_available ? 'Available' : 'Unavailable'}</Metric>
          <Metric name="Retry">{health.retrying ? 'Retry in progress' : 'Idle'}</Metric>
          <Metric name="Pending events">{health.pending_events}</Metric>
          <Metric name="Pending outcomes">{health.pending_terminal_outcomes}</Metric>
          <Metric name="Failed writes">{health.failed_writes}</Metric>
          <Metric name="Dropped events">{health.dropped_events}</Metric>
          <Metric name="Unconfirmed outcomes">{health.unconfirmed_terminal_outcomes}</Metric>
          <Metric name="Last successful write">{dateTime(health.last_success_utc)}</Metric>
        </div> : <p className="muted">Persistence status unavailable until loaded.</p>}
      </section>
    </div>
  )
}

function App() {
  const live = useLiveDashboard()
  const [screen, setScreen] = useState<Screen>('home')
  const [reviewed, setReviewed] = useState<SimulationSnapshot | null>(null)
  const [sessionId, setSessionId] = useState<string | null>(null)
  const customLimits = useResource<CustomWashLimits>(
    screen === 'custom' ? simulationPath + '/custom-wash/limits' : null,
    live.connection === 'online',
  )

  function navigate(next: Screen) {
    live.clearNotice()
    setScreen(next)
  }

  const connection = live.connection === 'online' ? 'Backend online'
    : live.connection === 'connecting' ? 'Connecting' : 'Disconnected · data stale'

  return (
    <div className="app-shell">
      <header className="app-header">
        <div><h1>SMART WASH <span>PRO</span></h1><p>VISION FLT-90</p></div>
        <div className="header-controls">
          <div className="status-stack"><span className="simulation-badge">SIMULATION MODE</span>
            <span className="mode-indicator" data-status={live.connection}><span className="status-dot" />{connection}</span>
          </div>
          <KioskShutdown online={live.connection === 'online'} />
        </div>
      </header>
      <main className="main-screen">
        {screen !== 'home' && <nav aria-label="Kiosk navigation">
          <button onClick={() => navigate(screen === 'session' ? 'history' : screen === 'confirm' || screen === 'custom' ? 'programs' : 'home')}>
            ← {screen === 'session' ? 'History' : screen === 'confirm' || screen === 'custom' ? 'Setup' : 'Home'}
          </button>
          {screen !== 'cycle' && live.snapshot?.cycle.state !== 'idle' && live.snapshot
            && <button onClick={() => navigate('cycle')}>Current wash</button>}
        </nav>}
        {live.notice && <p className="alert notice" role="status">{live.notice}</p>}
        {screen === 'home' && <Home snapshot={live.snapshot} navigate={navigate} />}
        {screen === 'programs' && <ProgramSetup live={live} review={(snapshot) => {
          setReviewed(snapshot)
          navigate('confirm')
        }} openCustom={() => navigate('custom')} />}
        {screen === 'custom' && <CustomWashSetup
          selected={live.snapshot?.selected_program ?? null}
          limits={customLimits?.data ?? null} limitError={customLimits?.error}
          allowed={can(live, 'configure_custom')} recommendation={live.snapshot?.recommended_fill_target_percent ?? null}
          save={async (config) => {
            const saved = await live.send({ action: 'configure_custom', ...config })
            if (saved?.selected_program?.id !== 'custom') return false
            navigate('programs')
            return true
          }} />}
        {screen === 'confirm' && reviewed && <ProgramConfirmation live={live} reviewed={reviewed} back={() => navigate('programs')}
          start={() => void live.send({ action: 'start' }).then((accepted) => accepted && navigate('cycle'))} />}
        {screen === 'cycle' && <CycleDashboard live={live} setup={() => navigate('programs')} />}
        {screen === 'history' && <History live={live} open={(id) => { setSessionId(id); navigate('session') }} />}
        {screen === 'session' && sessionId && <SessionDetail live={live} id={sessionId} />}
        {screen === 'diagnostics' && <Diagnostics live={live} />}
      </main>
      <footer className="app-footer"><span>Virtual washer · Physical hardware disconnected</span>
        <span>{live.pending ? 'Confirming command…' : live.connection !== 'online' || !live.snapshot?.accepting_commands ? 'Controls disabled' : 'Smart Wash Pro'}</span>
      </footer>
    </div>
  )
}

export default App
