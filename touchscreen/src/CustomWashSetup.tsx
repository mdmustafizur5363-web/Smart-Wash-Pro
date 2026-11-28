import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { customWashLabels, validateCustomWashDraft } from './simulationApi'
import type { CustomWashConfig, CustomWashDraft, CustomWashLimits, Program } from './simulationApi'

const fields = {
  target_temperature_c: { initial: '40', step: 5 },
  wash_duration_seconds: { initial: '120', step: 10 },
  wash_speed_rpm: { initial: '55', step: 5 },
  rinse_count: { initial: '2', step: 1 },
  spin_speed_rpm: { initial: '800', step: 50 },
  spin_duration_seconds: { initial: '60', step: 5 },
  manual_fill_target_percent: { initial: '50', step: 5 },
} satisfies Record<keyof CustomWashDraft, { initial: string; step: number }>

type Field = keyof CustomWashDraft

interface Props {
  selected: Program | null
  limits: CustomWashLimits | null
  limitError?: string
  allowed: boolean
  recommendation: number | null
  save: (config: CustomWashConfig) => Promise<boolean>
}

export function CustomWashSetup({ selected, limits, limitError, allowed, recommendation, save }: Props) {
  const custom = selected?.id === 'custom' ? selected : null
  const [draft, setDraft] = useState<CustomWashDraft>(() => {
    return Object.fromEntries((Object.keys(fields) as Field[]).map((key) => {
      const saved = key === 'manual_fill_target_percent' ? custom?.manual_fill_target_percent : custom?.program[key]
      return [key, saved == null ? fields[key].initial : String(saved)]
    })) as CustomWashDraft
  })
  const [cold, setCold] = useState(custom?.program.target_temperature_c === null)
  const [automaticFill, setAutomaticFill] = useState(custom?.manual_fill_target_percent == null)
  const [error, setError] = useState<string | null>(null)

  function update(field: Field, value: string) {
    setDraft((old) => ({ ...old, [field]: value }))
    setError(null)
  }

  function input(field: Field, disabled = false, extra?: ReactNode) {
    const title = customWashLabels[field]
    const range = limits?.[field]
    function adjust(direction: -1 | 1) {
      if (!range) return
      const [min, max] = range
      const current = draft[field].trim() === '' ? min : Number(draft[field])
      const next = Math.min(max, Math.max(min, (Number.isFinite(current) ? current : min) + direction * fields[field].step))
      update(field, String(next))
    }
    return (
      <div className="custom-field">
        <label htmlFor={field}>{title}</label>
        <div className={extra ? 'stepper custom-stepper' : 'stepper'}>
          <button type="button" disabled={disabled} aria-label={'Decrease ' + title}
            onClick={() => adjust(-1)}>−</button>
          <input id={field} type="number" inputMode="decimal" step="any" min={range?.[0]} max={range?.[1]}
            value={disabled ? '' : draft[field]} disabled={disabled} placeholder={disabled ? 'Unheated' : undefined}
            onChange={(event) => update(field, event.target.value)} />
          <button type="button" disabled={disabled} aria-label={'Increase ' + title}
            onClick={() => adjust(1)}>+</button>
          {extra}
        </div>
      </div>
    )
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!limits || !allowed) return
    const result = validateCustomWashDraft(draft, limits, cold, automaticFill)
    if ('error' in result) {
      setError(result.error)
      return
    }
    setError(null)
    await save(result.config)
  }

  return (
    <form className="custom-form" noValidate onSubmit={(event) => void submit(event)}>
      <fieldset className="workspace-grid" disabled={!allowed || !limits}>
        <legend className="custom-legend">Custom Wash</legend>
        <section className="panel custom-panel">
          {input('target_temperature_c', cold, <button type="button" aria-pressed={cold} onClick={() => {
            setCold(!cold)
            setError(null)
          }}>Cold</button>)}
          {input('wash_duration_seconds')}
          {input('wash_speed_rpm')}
          {input('rinse_count')}
        </section>
        <section className="panel custom-panel">
          {input('spin_speed_rpm')}
          {input('spin_duration_seconds')}
          <div className="custom-field">
            <span>Wash and rinse fill</span>
            <div className="water-mode">
              <button type="button" aria-pressed={automaticFill} onClick={() => { setAutomaticFill(true); setError(null) }}>Automatic</button>
              <button type="button" aria-pressed={!automaticFill} onClick={() => { setAutomaticFill(false); setError(null) }}>Manual</button>
            </div>
          </div>
          {!automaticFill && input('manual_fill_target_percent')}
        </section>
      </fieldset>
      <div className="custom-actions">
        <p className={error || limitError ? 'alert' : 'muted'} role="status">
          {error || limitError || (!limits ? 'Waiting for simulation limits.'
            : recommendation == null ? 'Apply the laundry weight in setup to see the automatic recommendation.'
              : 'Automatic recommendation ' + recommendation + '% for the confirmed load.')}
        </p>
        <button type="submit" className="primary" disabled={!allowed || !limits}>Use custom program</button>
      </div>
    </form>
  )
}
