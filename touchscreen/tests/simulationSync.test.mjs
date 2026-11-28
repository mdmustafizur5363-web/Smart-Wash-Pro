import assert from 'node:assert/strict'
import test from 'node:test'
import { pathToFileURL } from 'node:url'

const modulePath = process.env.SIMULATION_TEST_MODULE
if (!modulePath) throw new Error('Set SIMULATION_TEST_MODULE to the compiled API module')
const { CommandChannel, HttpError, commandObservation, cycleReadingTargets, matchesWashReview, planWashReview, readSnapshot, shouldPublish, validateCustomWashDraft } = await import(pathToFileURL(modulePath).href)

const current = { generation: 'run-a', revision: 23 }
const intent = { action: 'start' }
const idFactory = () => 'first-intent'
const matchingAck = { command_id: idFactory(), generation: current.generation }

test('out-of-order polling cannot replace a newer revision or runtime generation', () => {
  assert.equal(shouldPublish(2, 2, current, { ...current, revision: 22 }), false)
  assert.equal(shouldPublish(1, 2, { generation: 'run-b', revision: 0 }, current), false)
  assert.equal(shouldPublish(3, 2, current, { ...current, revision: 24 }), true)
  const restarted = { generation: 'run-b', revision: 0 }
  assert.equal(shouldPublish(4, 3, current, restarted), true)
  assert.equal(shouldPublish(5, 4, restarted, current, [current.generation]), false)
})

test('a double tap sends a single command while the first is in flight', async () => {
  const channel = new CommandChannel()
  let release
  let sends = 0
  const transport = {
    send(body) {
      sends += 1
      assert.deepEqual(body, { ...intent, command_id: idFactory(), ...current })
      return new Promise((resolve) => { release = () => resolve(matchingAck) })
    },
    status: async () => current,
    receipt: async () => { assert.fail('No receipt lookup is needed') },
  }
  const pending = channel.issue(intent, current, transport, idFactory)
  assert.deepEqual(await channel.issue(intent, current, transport, idFactory), { kind: 'busy' })
  release()
  assert.deepEqual(await pending, { kind: 'confirmed' })
  assert.equal(sends, 1)
})

test('a lost command response is resolved via the retained receipt without replaying POST', async () => {
  const calls = []
  const transport = {
    send: async () => { calls.push('send'); throw new Error('Network request lost') },
    status: async () => { calls.push('status'); return current },
    receipt: async (id, generation) => {
      calls.push('receipt')
      assert.equal(id, idFactory())
      assert.equal(generation, current.generation)
      return matchingAck
    },
  }
  const result = await new CommandChannel().issue(intent, current, transport, idFactory)
  assert.equal(result.kind, 'confirmed')
  assert.deepEqual(calls, ['send', 'status', 'receipt'])
})

test('disconnection, generation rollover and missing receipts do not trigger automatic replay', async () => {
  for (const snapshot of [null, { generation: 'run-b', revision: 0 }, current]) {
    let sends = 0
    let receiptQueries = 0
    const transport = {
      send: async () => { sends += 1; throw new Error('Timed out') },
      status: async () => {
        if (!snapshot) throw new Error('Disconnected')
        return snapshot
      },
      receipt: async () => { receiptQueries += 1; throw new HttpError(404, 'No retained receipt') },
    }
    const result = await new CommandChannel().issue(intent, current, transport, idFactory)
    assert.equal(result.kind, 'unknown')
    assert.equal(sends, 1)
    assert.equal(receiptQueries, snapshot === current ? 1 : 0)
  }
})

test('a rejected command refreshes status without claiming a successful outcome', async () => {
  const calls = []
  const transport = {
    send: async () => { calls.push('send'); throw new HttpError(409, 'Command unavailable') },
    status: async () => { calls.push('status'); return current },
    receipt: async () => { assert.fail('An explicit rejection needs no receipt lookup') },
  }
  const result = await new CommandChannel().issue(intent, current, transport, idFactory)
  assert.deepEqual(result, { kind: 'rejected', message: 'Command unavailable' })
  assert.deepEqual(calls, ['send', 'status'])
})


test('HTTP 408 checks the receipt rather than assuming the command was rejected', async () => {
  const calls = []
  const transport = {
    send: async () => { calls.push('send'); throw new HttpError(408, 'Request timed out') },
    status: async () => { calls.push('status'); return current },
    receipt: async () => { calls.push('receipt'); return matchingAck },
  }
  const result = await new CommandChannel().issue(intent, current, transport, idFactory)
  assert.deepEqual(result, { kind: 'confirmed' })
  assert.deepEqual(calls, ['send', 'status', 'receipt'])
})

test('a browser abort cannot cause a POST replay or a guessed success', async () => {
  const calls = []
  const transport = {
    send: async () => { calls.push('send'); throw new DOMException('Timed out', 'TimeoutError') },
    status: async () => { calls.push('status'); return current },
    receipt: async () => { calls.push('receipt'); throw new HttpError(404, 'No retained receipt') },
  }
  const result = await new CommandChannel().issue(intent, current, transport, idFactory)
  assert.equal(result.kind, 'unknown')
  assert.deepEqual(calls, ['send', 'status', 'receipt'])
})


test('only a coherent virtual status response may enable controls', () => {
  const snapshot = {
    ...current,
    command_revision: 21,
    accepting_commands: true,
    load_confirmed: true,
    mode: 'simulation',
    hardware_connected: false,
    allowed_commands: ['start'],
    load: { weight_kg: 3, category: 'light' },
    cycle: {
      state: 'idle', stage: 'idle', control_phase: 'none',
      readings: {
        water_temperature_c: 25, water_level_percent: 0, spin_speed_rpm: 0,
        door_closed: true, door_locked: true,
      },
    },
    progress: { estimate_status: 'idle' },
    safety: { state: 'clear', feedback: { samples: [] }, active_hazards: [] },
    selected_program: null,
  }
  assert.equal(readSnapshot(snapshot), snapshot)
  for (const malformed of [
    { mode: 'simulation', hardware_connected: false },
    { ...snapshot, hardware_connected: true },
    { ...snapshot, allowed_commands: null },
    { ...snapshot, command_revision: snapshot.revision + 1 },
    { ...snapshot, cycle: { ...snapshot.cycle, readings: null } },
  ]) {
    assert.throws(() => readSnapshot(malformed), /Authoritative simulation status unavailable/)
  }
})

test('a command is bound to the rendered snapshot across polls and generations', () => {
  const visible = { ...current, accepting_commands: true, allowed_commands: ['start'] }
  const unchangedProgram = { ...visible, revision: 25, command_revision: 21 }
  assert.equal(commandObservation(visible, unchangedProgram, 'start'), visible)
  const newSelection = { ...unchangedProgram, command_revision: 24 }
  assert.equal(commandObservation(visible, newSelection, 'start'), null)
  assert.equal(commandObservation(visible, { ...unchangedProgram, generation: 'run-b' }, 'start'), null)
  assert.equal(commandObservation(visible, { ...unchangedProgram, allowed_commands: [] }, 'start'), null)
  assert.equal(commandObservation(visible, null, 'start'), null)
})


const washSetup = {
  selected_program: { id: 'delicates' },
  load_confirmed: false,
  load: { weight_kg: 0 },
  allowed_commands: ['select_program', 'set_load'],
  start_blocker: { code: 'LOAD_UNCONFIRMED', message: 'Apply the laundry weight before starting.' },
}

test('Review confirms an edited draft without sending Start or requiring a separate Apply tap', () => {
  assert.deepEqual(planWashReview(washSetup, '3.5'), { kind: 'confirm_load', weight_kg: 3.5 })
  const assessed = { ...washSetup, load_confirmed: true, load: { weight_kg: 3.5 }, allowed_commands: ['set_load', 'start'] }
  assert.deepEqual(planWashReview(assessed, '3.5'), { kind: 'ready' })
  assert.deepEqual(planWashReview(assessed, '4'), { kind: 'confirm_load', weight_kg: 4 })
})

test('an applied load without authoritative Start eligibility explains the blocker', () => {
  for (const [weight, code, message] of [
    [0, 'LOAD_EMPTY', 'Enter more than zero.'],
    [11, 'LOAD_OVERLOAD', 'Reduce the laundry weight.'],
    [3.5, 'DOOR_LOCK_UNCONFIRMED', 'The simulated door lock is not confirmed.'],
  ]) {
    const blocked = { ...washSetup, load_confirmed: true, load: { weight_kg: weight }, start_blocker: { code, message } }
    assert.deepEqual(planWashReview(blocked, String(weight)), { kind: 'blocked', message })
  }
})

test('Review stays unavailable without a connected snapshot, program or valid draft', () => {
  assert.equal(planWashReview(null, '3').kind, 'blocked')
  assert.equal(planWashReview({ ...washSetup, selected_program: null }, '3').kind, 'blocked')
  for (const value of ['', 'NaN', '-1', '21']) assert.equal(planWashReview(washSetup, value).kind, 'blocked')
})


const readingExample = {
  selected_program: { program: {
    target_temperature_c: 40, wash_speed_rpm: 55, rinse_speed_rpm: 45, spin_speed_rpm: 800,
  } },
  cycle: { state: 'running', control_phase: 'none', stage: 'wash_fill', water_target_percent: 50,
    readings: { water_temperature_c: 25, water_level_percent: 5, spin_speed_rpm: 0 },
  },
}

test('stage targets use program settings and the backend water target, independently of measured values', () => {
  const snapshot = readingExample
  assert.deepEqual(cycleReadingTargets(snapshot), {
    temperature: 'Wash target 40 °C', water: 'Fill target 50%', motor: null,
  })
  assert.equal(snapshot.cycle.readings.water_level_percent, 5)
  assert.equal(snapshot.cycle.readings.water_temperature_c, 25)
  for (const [stage, motor] of [
    ['wash_agitate', 'Agitation target 55 RPM'], ['rinse_agitate', 'Agitation target 45 RPM'],
    ['spin', 'Spin target 800 RPM'], ['spin_stop', 'Stop target 0 RPM'],
  ]) {
    const targets = cycleReadingTargets({ ...snapshot, cycle: { ...snapshot.cycle, stage } })
    assert.equal(targets.motor, motor)
    assert.equal(targets.water, null)
  }
})

test('a cancellation target overrides the normal stage and disappears in the terminal state', () => {
  const snapshot = readingExample
  const cancelling = { ...snapshot.cycle, state: 'paused', stage: 'wash_agitate', control_phase: 'cancelling_drain', water_target_percent: 0 }
  const targets = cycleReadingTargets({ ...snapshot, cycle: cancelling })
  assert.equal(targets.water, 'Drain target 0%')
  assert.equal(targets.motor, null)
  const terminal = cycleReadingTargets({ ...snapshot, cycle: { ...cancelling, state: 'cancelled', control_phase: 'none' } })
  assert.equal(terminal.water, null)
  assert.equal(terminal.motor, null)
})

test('a cold-wash program does not present ambient measured temperature as a setpoint', () => {
  const snapshot = readingExample
  const cold = { ...snapshot.selected_program.program, target_temperature_c: null }
  assert.equal(cycleReadingTargets({ ...snapshot, selected_program: { program: cold } }).temperature,
    'Cold wash · No heat target')
})


const customLimits = {
  target_temperature_c: [25, 90], wash_duration_seconds: [1, 3600], wash_speed_rpm: [1, 120],
  rinse_count: [0, 5], spin_speed_rpm: [1, 1200], spin_duration_seconds: [1, 3600],
  manual_fill_target_percent: [20, 65],
}
const customDraft = {
  target_temperature_c: '35', wash_duration_seconds: '4', wash_speed_rpm: '55', rinse_count: '2',
  spin_speed_rpm: '300', spin_duration_seconds: '4', manual_fill_target_percent: '28.5',
}

test('Custom Wash sends explicit cold and automatic fill choices without a stale draft target', () => {
  const { config } = validateCustomWashDraft(customDraft, customLimits, true, true)
  assert.equal(config.target_temperature_c, null)
  assert.equal(config.manual_fill_target_percent, null)
  assert.equal(config.rinse_count, 2)
  const manual = validateCustomWashDraft(customDraft, customLimits, false, false).config
  assert.equal(manual.manual_fill_target_percent, 28.5)
  assert.equal(manual.target_temperature_c, 35)
})

test('Custom Wash identifies the invalid field and uses limits supplied by the backend', () => {
  for (const [field, value, label] of [
    ['manual_fill_target_percent', '18', 'Manual fill target'],
    ['spin_speed_rpm', '1201', 'Spin speed'],
    ['wash_speed_rpm', 'NaN', 'Wash agitation'],
    ['rinse_count', '2.5', 'Rinse count'],
    ['wash_duration_seconds', '', 'Wash duration'],
  ]) {
    assert.match(validateCustomWashDraft({ ...customDraft, [field]: value }, customLimits, false, false).error,
      new RegExp(label))
  }
  const tighter = { ...customLimits, target_temperature_c: [25, 30] }
  assert.match(validateCustomWashDraft(customDraft, tighter, false, false).error, /25 to 30/)
})


test('Start review survives harmless ticks and requires another review after setup changes', () => {
  const reviewed = {
    generation: 'run-a', revision: 25, command_revision: 23, load_confirmed: true,
    load: { weight_kg: 5 }, recommended_fill_target_percent: 50,
  }
  assert.equal(matchesWashReview(reviewed, { ...reviewed, revision: 26 }), true)
  assert.equal(matchesWashReview(reviewed, { ...reviewed, revision: 26, command_revision: 26 }), false)
  assert.equal(matchesWashReview(reviewed, { ...reviewed, generation: 'run-b' }), false)
  assert.equal(matchesWashReview(reviewed, { ...reviewed, load_confirmed: false }), false)
  assert.equal(matchesWashReview(reviewed, { ...reviewed, load: { weight_kg: 6 } }), false)
  assert.equal(matchesWashReview(reviewed, null), false)
})
