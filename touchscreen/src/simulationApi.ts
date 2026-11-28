export const simulationPath = '/api/v1/simulation'

export type Action = 'select_program' | 'set_load' | 'configure_custom' | 'start' | 'pause' | 'resume' | 'cancel' | 'reset'
export type Intent =
  | { action: 'select_program'; program_id: string }
  | { action: 'set_load'; weight_kg: number }
  | ({ action: 'configure_custom' } & CustomWashConfig)
  | { action: Exclude<Action, 'select_program' | 'set_load' | 'configure_custom'> }

export interface CustomWashConfig {
  target_temperature_c: number | null
  wash_duration_seconds: number
  wash_speed_rpm: number
  rinse_count: number
  spin_speed_rpm: number
  spin_duration_seconds: number
  manual_fill_target_percent: number | null
}

type CustomWashField = keyof CustomWashConfig
export type CustomWashDraft = Record<CustomWashField, string>
export type CustomWashLimits = Record<CustomWashField, [number, number]>

export const customWashLabels: Record<CustomWashField, string> = {
  target_temperature_c: 'Wash temperature (°C)',
  wash_duration_seconds: 'Wash duration (seconds)',
  wash_speed_rpm: 'Wash agitation (RPM)',
  rinse_count: 'Rinse count',
  spin_speed_rpm: 'Spin speed (RPM)',
  spin_duration_seconds: 'Spin duration (seconds)',
  manual_fill_target_percent: 'Manual fill target (%)',
}

export function validateCustomWashDraft(
  draft: CustomWashDraft, limits: CustomWashLimits, cold: boolean, automaticFill: boolean,
): { config: CustomWashConfig } | { error: string } {
  const values: Partial<Record<CustomWashField, number | null>> = {}
  for (const field of Object.keys(customWashLabels) as CustomWashField[]) {
    if ((field === 'target_temperature_c' && cold) || (field === 'manual_fill_target_percent' && automaticFill)) {
      values[field] = null
      continue
    }
    const [min, max] = limits[field]
    const value = Number(draft[field])
    const integer = field !== 'target_temperature_c' && field !== 'manual_fill_target_percent'
    if (!draft[field].trim() || !Number.isFinite(value) || value < min || value > max
        || (integer && !Number.isInteger(value))) {
      const precision = integer ? 'a whole number' : 'a number'
      return { error: customWashLabels[field] + ' must be ' + precision + ' from ' + min + ' to ' + max + '.' }
    }
    values[field] = value
  }
  return { config: values as CustomWashConfig }
}

export interface Program {
  id: string
  name: string
  manual_fill_target_percent?: number | null
  program: {
    target_temperature_c: number | null
    spin_speed_rpm: number
    wash_speed_rpm: number
    rinse_speed_rpm: number
    rinse_count: number
    wash_duration_seconds: number
    spin_duration_seconds: number
  }
}

export interface Fault {
  code: string
  source: string
  stage: string
  control_phase: string
  simulated_elapsed_seconds: number
  sensor: string | null
}

interface Hazard {
  code: string
  source: string
  sensor: string | null
}

export interface SimulationSnapshot {
  generation: string
  revision: number
  command_revision: number
  accepting_commands: boolean
  start_blocker?: { code: string; message: string } | null
  recommended_fill_target_percent: number | null
  mode: 'simulation'
  hardware_connected: false
  selected_program: Program | null
  load_confirmed: boolean
  load: { weight_kg: number; capacity_kg: number; category: string }
  allowed_commands: Action[]
  session_id: string | null
  cycle: {
    state: string
    stage: string
    control_phase: string
    water_target_percent: number
    readings: {
      water_temperature_c: number
      water_level_percent: number
      spin_speed_rpm: number
      door_closed: boolean
      door_locked: boolean
    }
    fault: Fault | null
  }
  progress: {
    estimate_status: string
    estimated_remaining_cycle_seconds: number | null
    overall_progress_percent: number | null
    estimated_shutdown_remaining_seconds: number | null
    shutdown_progress_percent: number | null
    current_rinse_number: number | null
    rinses_completed: number
    total_rinses: number
  }
  safety: {
    state: string
    reset_eligible: boolean
    active_hazards: Hazard[]
    secondary_hazards: Hazard[]
    blocked_resources: string[]
    feedback: { samples: { channel: string; health: string; mode: string; age_ticks: number }[] }
  }
}

export interface PersistenceHealth {
  database_available: boolean | null
  degraded: boolean
  pending_events: number
  pending_terminal_outcomes: number
  dropped_events: number
  failed_writes: number
  unconfirmed_terminal_outcomes: number
  retrying: boolean
  last_success_utc: string | null
}

export interface Session {
  identity: {
    session_id: string
    started_at_utc: string
    program: Program['program']
    custom_wash?: {
      version: number
      resolved_fill_target_percent: number
      manual_fill_target_percent: number | null
    }
    load: SimulationSnapshot['load']
  }
  status: string
  stage: string
  active_seconds: number
  paused_seconds: number
  shutdown_seconds: number
  latest_progress_percent: number | null
  rinses_completed: number
  terminal_at_utc: string | null
  recovered_at_utc: string | null
  fault: Fault | null
}

export interface HistoryPage {
  items: Session[]
  limit: number
  offset: number
}

interface CommandReceipt {
  command_id: string
  generation: string
  revision: number
  state: string
}

export class HttpError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export async function requestJson<T>(path: string, options: RequestInit = {}): Promise<T> {
  const timeout = AbortSignal.timeout(4000)
  const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout
  const response = await fetch(path, { ...options, signal, cache: 'no-store' })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new HttpError(response.status, body?.error?.message ?? ('HTTP ' + response.status))
  }
  return response.json()
}

type WashReview =
  | { kind: 'ready' }
  | { kind: 'confirm_load'; weight_kg: number }
  | { kind: 'blocked'; message: string }

export function parseWeightDraft(draft: string): number | null {
  const weight = Number(draft)
  return draft.trim() && Number.isFinite(weight) && weight >= 0 && weight <= 20 ? weight : null
}

export function startUnavailable(snapshot: SimulationSnapshot | null): string {
  return snapshot?.start_blocker?.message ?? 'Wait for current simulation status before starting.'
}

export function planWashReview(snapshot: SimulationSnapshot | null, draft: string): WashReview {
  if (!snapshot || !snapshot.selected_program) return { kind: 'blocked', message: startUnavailable(snapshot) }
  const weight = parseWeightDraft(draft)
  if (weight === null) return { kind: 'blocked', message: 'Enter a simulated laundry weight between 0 and 20 kg.' }
  if (!snapshot.load_confirmed || snapshot.load.weight_kg !== weight) {
    return snapshot.allowed_commands.includes('set_load')
      ? { kind: 'confirm_load', weight_kg: weight }
      : { kind: 'blocked', message: startUnavailable(snapshot) }
  }
  return snapshot.allowed_commands.includes('start')
    ? { kind: 'ready' }
    : { kind: 'blocked', message: startUnavailable(snapshot) }
}

export function matchesWashReview(reviewed: SimulationSnapshot, current: SimulationSnapshot | null): boolean {
  return current !== null && reviewed.generation === current.generation
    && reviewed.command_revision === current.command_revision
    && reviewed.load_confirmed === current.load_confirmed
    && reviewed.load.weight_kg === current.load.weight_kg
    && reviewed.recommended_fill_target_percent === current.recommended_fill_target_percent
}

export function cycleReadingTargets(snapshot: Pick<SimulationSnapshot, 'cycle' | 'selected_program'>) {
  const { cycle } = snapshot
  const program = snapshot.selected_program?.program
  const temperature = program
    ? program.target_temperature_c === null ? 'Cold wash · No heat target' : 'Wash target ' + program.target_temperature_c + ' °C'
    : null
  const active = cycle.state === 'preparing' || cycle.state === 'running'
  const normal = active && cycle.control_phase === 'none'
  const fill = normal && (cycle.stage === 'wash_fill' || cycle.stage === 'rinse_fill')
  const drain = cycle.control_phase === 'cancelling_drain'
    || normal && (cycle.stage === 'wash_drain' || cycle.stage === 'rinse_drain')
  const water = (fill || drain) && Number.isFinite(cycle.water_target_percent)
    ? (fill ? 'Fill target ' : 'Drain target ') + cycle.water_target_percent + '%'
    : null
  let motor: string | null = null
  if (cycle.control_phase === 'pausing' || cycle.control_phase === 'cancelling_stop'
      || (normal && ['wash_stop', 'rinse_stop', 'spin_stop'].includes(cycle.stage))) {
    motor = 'Stop target 0 RPM'
  } else if (normal && program) {
    if (cycle.stage === 'wash_agitate') motor = 'Agitation target ' + program.wash_speed_rpm + ' RPM'
    else if (cycle.stage === 'rinse_agitate') motor = 'Agitation target ' + program.rinse_speed_rpm + ' RPM'
    else if (cycle.stage === 'spin') motor = 'Spin target ' + program.spin_speed_rpm + ' RPM'
  }
  return { temperature, water, motor }
}

export function readSnapshot(payload: unknown): SimulationSnapshot {
  const value = payload as SimulationSnapshot | null
  if (
    !value || value.mode !== 'simulation' || value.hardware_connected !== false
    || typeof value.generation !== 'string' || value.generation.length === 0
    || !Number.isSafeInteger(value.revision) || !Number.isSafeInteger(value.command_revision)
    || value.command_revision < 0 || value.command_revision > value.revision
    || typeof value.accepting_commands !== 'boolean' || typeof value.load_confirmed !== 'boolean'
    || !Array.isArray(value.allowed_commands)
    || typeof value.load?.weight_kg !== 'number' || typeof value.load.category !== 'string'
    || typeof value.cycle?.state !== 'string' || typeof value.cycle.stage !== 'string'
    || typeof value.cycle.control_phase !== 'string'
    || typeof value.cycle.readings?.water_temperature_c !== 'number'
    || typeof value.cycle.readings.water_level_percent !== 'number'
    || typeof value.cycle.readings.spin_speed_rpm !== 'number'
    || typeof value.cycle.readings.door_closed !== 'boolean' || typeof value.cycle.readings.door_locked !== 'boolean'
    || typeof value.progress?.estimate_status !== 'string' || typeof value.safety?.state !== 'string'
    || !Array.isArray(value.safety.feedback?.samples) || !Array.isArray(value.safety.active_hazards)
    || (value.selected_program !== null && (
      typeof value.selected_program?.name !== 'string' || !value.selected_program.program
    ))
  ) {
    throw new Error('Authoritative simulation status unavailable')
  }
  return value
}

export function commandObservation(
  visible: SimulationSnapshot | null,
  latest: SimulationSnapshot | null,
  action: Action,
): SimulationSnapshot | null {
  if (
    visible && latest && visible.generation === latest.generation
    && visible.revision >= latest.command_revision
    && visible.accepting_commands && latest.accepting_commands
    && visible.allowed_commands.includes(action) && latest.allowed_commands.includes(action)
  ) {
    return visible
  }
  return null
}

export function shouldPublish(
  receivedSequence: number,
  publishedSequence: number,
  current: SimulationSnapshot | null,
  incoming: SimulationSnapshot,
  retiredGenerations: readonly string[] = [],
) {
  return receivedSequence >= publishedSequence && !retiredGenerations.includes(incoming.generation) && (
    current?.generation !== incoming.generation || incoming.revision >= current.revision
  )
}

interface CommandTransport {
  send: (body: Intent & { command_id: string; generation: string; revision: number }) => Promise<CommandReceipt>
  status: () => Promise<SimulationSnapshot>
  receipt: (id: string, generation: string) => Promise<CommandReceipt>
}

type CommandResult =
  | { kind: 'busy' }
  | { kind: 'confirmed' }
  | { kind: 'rejected' | 'unknown'; message: string }

export class CommandChannel {
  private inFlight = false

  async issue(
    intent: Intent,
    snapshot: SimulationSnapshot,
    transport: CommandTransport,
    makeId = () => crypto.randomUUID(),
  ): Promise<CommandResult> {
    if (this.inFlight) return { kind: 'busy' }
    this.inFlight = true
    try {
      const { generation, revision } = snapshot
      const commandId = makeId()
      let result: CommandResult
      try {
        const ack = await transport.send({ ...intent, command_id: commandId, generation, revision })
        result = ack.command_id === commandId && ack.generation === generation
          ? { kind: 'confirmed' }
          : { kind: 'unknown', message: 'Command outcome could not be confirmed.' }
      } catch (error) {
        result = error instanceof HttpError && error.status >= 400 && error.status < 500 && error.status !== 408
          ? { kind: 'rejected', message: error.message }
          : { kind: 'unknown', message: 'Command outcome is unknown. Check the current machine state.' }
      }

      const latest = await transport.status().catch(() => null)
      if (result.kind === 'unknown' && latest?.generation === generation) {
        const ack = await transport.receipt(commandId, generation).catch(() => null)
        if (ack?.command_id === commandId && ack.generation === generation) {
          result = { kind: 'confirmed' }
        }
      }
      return result
    } finally {
      this.inFlight = false
    }
  }
}
