import { useState } from 'react'
import './App.css'
import { useLiveDashboard } from './hooks/useLiveDashboard'

const modules = [
  {
    id: 'scanner',
    icon: '◎',
    title: 'AI Garment Scanner',
    description: 'Scan garments and care labels',
    detail: 'Garment recognition, color detection and care label analysis.',
  },
  {
    id: 'wardrobe',
    icon: '▤',
    title: 'Smart Wardrobe',
    description: 'Saved garment profiles',
    detail: 'Save, organize and select previously scanned garments.',
  },
  {
    id: 'programs',
    icon: '◉',
    title: 'Washing Programs',
    description: 'Choose a washing cycle',
    detail: 'Select wash programs, temperature and spin speed.',
  },
  {
    id: 'voice',
    icon: '♩',
    title: 'Voice Assistant',
    description: 'Bangla and English',
    detail: 'Voice commands, scanning guidance and announcements.',
  },
  {
    id: 'history',
    icon: '◷',
    title: 'Washing History',
    description: 'Previous washing sessions',
    detail: 'Review completed washing cycles and usage history.',
  },
  {
    id: 'settings',
    icon: '⚙',
    title: 'System Settings',
    description: 'Device and preferences',
    detail: 'Manage language, connectivity, calibration and diagnostics.',
  },
]

function formatReading(
  value: number | null | undefined,
  unit: string,
) {
  return typeof value === 'number'
    ? `${value} ${unit}`
    : `— ${unit}`
}

function formatTime(seconds: number | null | undefined) {
  if (typeof seconds !== 'number' || seconds < 0) {
    return '--:--'
  }

  const minutes = Math.floor(seconds / 60)
  const remainder = Math.floor(seconds % 60)

  return `${String(minutes).padStart(2, '0')}:${String(remainder).padStart(2, '0')}`
}

function App() {
  const live = useLiveDashboard()
  const hardware = live.data?.hardware
  const system = live.data?.system

  const simulation =
    hardware?.mode === 'simulation' &&
    hardware.hardware_connected === false

  const machine = simulation ? hardware : undefined

  const connectionLabel =
    live.status === 'online'
      ? 'Backend Online'
      : live.status === 'connecting'
        ? 'Connecting'
        : 'Data Unavailable'

  const machineState =
    machine?.state === 'idle'
      ? 'Standby'
      : machine?.state ?? 'Unavailable'

  const [selected, setSelected] = useState<string | null>(null)

  const activeModule = modules.find(
    (module) => module.id === selected,
  )

  return (
    <main className="app-shell">
      <header className="app-header">
        <div>
          <h1>SMART WASH <span>PRO</span></h1>
          <p>AI VISION &amp; VOICE EDITION</p>
        </div>

        <div className="mode-indicator" data-status={live.status}>
          <span className="status-dot" />
          {connectionLabel}
        </div>
      </header>

      <section className="dashboard">
        <article className="machine-panel">
          <div className="section-label">
            MACHINE STATUS
          </div>

          <div className="machine-ring">
            <div className="ring-content">
              <span className="machine-state">
                {machineState}
              </span>
              <span className="machine-model">
                VISION FLT-90
              </span>
              <span className="machine-capacity">
                9 kg · Front Load
              </span>
            </div>
          </div>

          <div className="sensor-grid">
            <div className="sensor-item">
              <span>Load Weight</span>
              <strong>{formatReading(machine?.weight_kg, 'kg')}</strong>
            </div>
            <div className="sensor-item">
              <span>Temperature</span>
              <strong>{formatReading(machine?.water_temperature_c, '°C')}</strong>
            </div>
            <div className="sensor-item">
              <span>Spin Speed</span>
              <strong>{formatReading(machine?.spin_speed_rpm, 'RPM')}</strong>
            </div>
            <div className="sensor-item">
              <span>Remaining Time</span>
              <strong>{formatTime(machine?.remaining_time_seconds)}</strong>
            </div>
          </div>

          <div className="safety-notice">
            Physical control disabled
          </div>
        </article>

        <div className="module-grid">
          {modules.map((module) => (
            <button
              key={module.id}
              className="module-card"
              onClick={() => setSelected(module.id)}
            >
              <span className="module-icon">
                {module.icon}
              </span>
              <strong>{module.title}</strong>
              <span className="module-description">
                {module.description}
              </span>
            </button>
          ))}
        </div>
      </section>

      <footer className="app-footer">
        <span>
          {simulation
            ? 'SIMULATION MODE · HARDWARE DISCONNECTED'
            : 'MACHINE DATA UNAVAILABLE · CONTROL DISABLED'}
        </span>
        <span className="system-summary">
          CPU {formatReading(system?.cpu.temperature_c, '°C')}
          {' · '}
          RAM {formatReading(system?.memory.usage_percent, '%')}
          {' · v0.1.0'}
        </span>
      </footer>

      {activeModule && (
        <div className="modal-overlay">
          <section
            className="module-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="module-title"
          >
            <span className="module-icon">
              {activeModule.icon}
            </span>

            <h2 id="module-title">
              {activeModule.title}
            </h2>

            <p>{activeModule.detail}</p>

            <div className="development-notice">
              This feature is under development.
            </div>

            <button
              className="back-button"
              onClick={() => setSelected(null)}
            >
              Back to Dashboard
            </button>
          </section>
        </div>
      )}
    </main>
  )
}

export default App
