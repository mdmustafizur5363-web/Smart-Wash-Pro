# Smart Wash Pro - Development Progress

## Phase 01 - Project Foundation

- [x] 01.1 System Verification
- [x] 01.2 System Update
- [x] 01.3 Development Tools Installation
- [x] 01.4 Python Virtual Environment
- [x] 01.5 GitHub Repository Setup
- [x] 01.6 Project Structure and Documentation
- [x] 01.7 Core Backend Foundation
- [x] 01.8 Touchscreen Kiosk Setup
- [ ] 01.9 Full Washing Machine Simulator (tracked in Phase 02)

## Backend Foundation

- [x] Dependencies Installation
- [x] FastAPI Server
- [x] Application Configuration
- [x] System Health Monitoring
- [x] SQLite Database Foundation
- [x] Hardware Abstraction Layer
- [x] Central Error Handling
- [x] Automated Testing
- [x] Permanent Systemd Service
- [x] Documentation Commit and Push

## Phase 02 - Washing Machine Simulation

- [x] 02.1 Washing Machine State Machine
- [x] 02.2 Virtual Sensors
- [x] 02.3 Load and Overload Detection
- [x] 02.4 Water Filling and Draining
- [x] 02.5 Water Heating and Motor Simulation
- [x] 02.6 Washing, Rinsing, and Spinning Cycle Simulation
- [x] 02.7 Start, Pause, Resume, and Cancel Controls
- [x] 02.8 Live Countdown and Progress
- [x] 02.9 Central Safety Interlocks and Fault Simulation
- [x] 02.10 Washing Session Database
- [x] 02.11 Simulation API and Touchscreen Integration

### Phase 02.5 Implementation

- `WaterHeatingEngine` raises the simulated water temperature in one-second ticks and stops at the requested target. Heat requires a closed door and sufficient water. A leak, overflow, open door, low water level, overtemperature, or a stalled heating timeout disables heating and latches a fault.
- `MotorSimulationEngine` ramps to the requested RPM, corrects speed drift, and brakes to zero when stopped. A closed door and confirmed lock are independent readings. Leakage, an open or unlocked door, overspeed, overload, and ramp or stop timeouts disable the simulated drive and latch a fault. Residual speed coasts down on later ticks. Reset requires standstill and safe readings.
- Both engines use the shared `VirtualSensorEngine`. Each tick advances simulated time by one second. The caller controls tick order and updates the simulated lock confirmation. The engines are ready for cycle orchestration in Phase 02.6.
- The heater uses an experimental minimum water level of 20%, a 90 C target ceiling, a 95 C cutout, and a 60-second timeout. The motor uses an experimental ceiling of 1,200 RPM and 20-second ramp and stop timeouts. All values and rates are simulation parameters. Physical integration requires verified hardware specifications, electrical safety engineering, and owner authorization.

### Verification

- Pi backend status reported simulation mode with `hardware_connected=false`.
- Python 3.13.5 baseline passed 136 tests. Phase 02.5 targeted coverage passed 115 tests. The full regression passed 204 tests. Every run used an isolated SQLite URL. The baseline and full regression created their SQLite files in temporary directories.
- Baseline and full regression each reported one Starlette warning about the `httpx` TestClient integration. All three runs printed the existing pytest-asyncio warning about `asyncio_default_fixture_loop_scope`.
- Both pre-existing Water Management files matched their original SHA-256 checksums at the end of the initial Phase 02.5 implementation.

### Phase 02.4 and 02.5 Checkpoint Review

- The inlet, drain pump, heater, and motor-drive outputs now read the latest virtual sensor snapshot. Unsafe readings suppress the output before the next tick. Outputs also switch off when their relevant endpoint is already observed. Engine transitions and fault latching occur when the operation processes those readings.
- Stopping an active water or heating operation now latches an unsafe reading. The water engine exposes its state, target, fault, and elapsed time as read-only properties. Fill and drain can complete on the timeout tick.
- An idle motor now faults on uncommanded drum motion. Active drive requires separate closed-door and lock feedback, including during controlled braking. Faults disable drive, leaving the drum to coast in subsequent ticks. Motor reset requires standstill and, after a fault, safe interlock readings.
- The review added 19 cases for output inhibition, fault and reset handling, uncommanded motion, water deadlines, and atomic lock-sensor updates. Before the fixes, the four targeted modules reported 15 failed and 119 passed. After the fixes, the full suite on Python 3.13.5 reported 223 passed in 1.12 seconds using an isolated temporary SQLite database.
- The full suite still reports one Starlette warning for the `httpx` TestClient integration and a startup warning for the unset pytest-asyncio fixture loop scope. The running backend reported simulation mode with `hardware_connected=false`.

### Phase 02.6 Washing Cycle Simulation

- Checkpoint `ee1df82b47fb225d3d360e152eb19aa4731c0af8` was verified on local `main`, `origin/main`, and GitHub `main` before Phase 02.6.
- `WashingCycleEngine` owns the water, heating, and motor engines over a shared `VirtualSensorEngine`. The existing machine state machine tracks the lifecycle, while `CycleStage` and immutable status snapshots track the sequence, elapsed time, and rinse progress. Each active tick models one second.
- `WashingProgram` validates heat targets, motor speeds, durations, agitation and spin water limits, release conditions, and the overall deadline. A cold program skips heating. Zero to five rinses are supported. Wash and rinse filling reuse the existing 35%, 50%, and 65% load-based targets.
- A cycle verifies a nonempty in-capacity load, door closure, and independent lock feedback. It fills, optionally heats, agitates at the configured speed, brakes to standstill, and drains, then repeats the fill, agitation, and drain steps for each rinse. Final spin starts after draining and cuts drive if water rises above the configured spin limit. Motor dwell counts full seconds at target speed.
- The controller exposes only the virtual output for the current stage and inhibits outputs when the latest feedback violates interlocks. Child fault details and cycle faults retain the original stage and time until reset. A fault stops water and heat and cuts motor drive so residual speed can coast. Reset requires safe water and temperature, no leak, and zero RPM.
- Normal completion follows controlled braking and passive cooling. The controller releases the simulated lock only at zero RPM with water and temperature within the program's release limits and no leak. Default spin and release water limits are 0%. The cooling model uses 2 C per simulated second down to a 25 C ambient floor. Motor agitation uses unsigned RPM. Water mixing, reversing, and fault recovery actions remain outside this simulation. Fault recovery requires safe virtual feedback from the caller.
- Python 3.13.5 baseline reported 223 passed in 1.11 seconds. The Phase 02.6 targeted suite reported 68 passed in 0.22 seconds. The full regression reported 291 passed in 1.39 seconds. The runs used isolated SQLite URLs, and the baseline and full regression created their databases under temporary directories. The baseline and full regression each reported one existing Starlette TestClient deprecation, and pytest-asyncio printed the existing fixture-loop scope warning at startup.
- The cycle runs as an in-memory backend component. Phase 02.7 covers start, pause, resume, and cancel controls. API, touchscreen, persisted sessions, and hardware integration remain future work.

### Phase 02.6 Final Engineering Review

- The review reproduced eight failures across five defects. Rechecking an initially satisfied fill or temperature target consumed a second without advancing the child timer. The controller now rechecks and rearms before the tick, so fill and heat still finish or fault on their original deadlines.
- Repeated speed drift could keep wash, rinse, or spin active until the overall cycle timeout. Each motor run stage now has its dwell duration plus the existing ramp allowance as its total budget. A native motor fault takes precedence, and dwell completed on the boundary still succeeds.
- The controller now faults in the current stage when the overall deadline expires at a stage boundary. It starts no further stage on that tick. A cycle that reaches safe completion on the deadline still succeeds.
- Start accepts an exact validated `WashingProgram` instance so a subclass cannot bypass validation. Fault reset requires removing a simulated overload in addition to satisfying the existing standstill, water, temperature, and leak checks. An empty load may remain at rest after reset. A subsequent start requires a valid load and fresh door closure and independent lock confirmation.
- Added 35 bounded cases without changing the existing assertions. They cover lock loss in every active stage, original fault retention after a second hazard, independent engines, invalid numeric values, and timing boundaries. Existing coverage also verifies cold wash, zero to five rinses, dry-heat inhibition, mutually exclusive virtual outputs, wet-spin cutoff, coast-down, and safe release.
- The unmodified baseline reported 291 passed and 1 warning in 1.41 seconds. The reproduction run reported 8 failed and 95 passed in 0.45 seconds. After the fixes, the targeted cycle suite reported 103 passed in 0.29 seconds and the full regression reported 326 passed and 1 warning in 1.48 seconds on Python 3.13.5. All runs used isolated temporary SQLite URLs. The baseline and full regression created SQLite files in temporary directories. The existing Starlette TestClient and pytest-asyncio deprecations remain.
- Safety feedback is sampled on ticks, and output snapshots check the latest virtual readings. The lock is virtual feedback supplied by the caller and cleared only on safe completion or reset. Fault recovery depends on safe virtual readings from the caller. The cycle remains in-memory, with unsigned drum speed and a simple cooling model. API, kiosk integration, and physical hardware control remain outside this checkpoint.

### Phase 02.7 Design Notes

- Keep the cycle controller as the sole owner of child engines. Represent pause and cancel as requests that enter bounded shutdown steps. Disable heat and flow, stop the drum while interlocks allow controlled braking, and hold the simulated lock. Store the interrupted lifecycle stage, rinse index, dwell, and remaining operation budgets.
- Enter a settled pause after standstill. Freeze normal progress while continuing safety checks. On resume, validate fresh lock, door, load, water, temperature, and motion feedback, then continue the interrupted stage with its remaining budget. An initial-fill pause needs a way to return to `PREPARING` before `READY`.
- For cancellation, stop and verify standstill, drain only when interlocks allow, then cool and verify release conditions before unlocking and reporting `CANCELLED`. Give shutdown its own bounded deadlines and retain the first fault if any cleanup step fails.

### Phase 02.7 Lifecycle Controls

- Phase 02.6 was committed locally as `88dd44855f1aac55115ddbc7a812abed349ede87` (`Implement complete virtual washing cycle engine`). The push using existing authentication failed with GitHub SSH `Permission denied (publickey)`. The local checkpoint was clean before Phase 02.7. The push remains pending.
- `WashingCycleEngine` remains the owner of all virtual child operations. A separate `ControlPhase` tracks pausing and the stop, drain, and cool portions of cancellation while preserving the interrupted `CycleStage`. Immutable status exposes command availability, active elapsed and remaining time, paused time, shutdown time, outputs, and the first fault.
- Start is available from `IDLE`. It validates the program and load and requires independent simulated door-lock feedback. A normal preparing or running cycle accepts pause or cancel. A pending pause accepts cancel, a settled pause accepts resume or cancel, and cancellation accepts no additional control request. Completed, cancelled, and faulted states offer reset, subject to the existing sensor restrictions. Rejected command states preserve the current controller state.
- Pause inhibits heat and flow immediately. It keeps the lock and uses the motor's existing braking logic and 20-second native stop deadline. A stop already in progress retains its remaining budget. The controller enters `PAUSED` at standstill. The water and heater operations are frozen and cannot emit controller outputs or advance their timers while paused.
- Resume checks fresh door, lock, load, motion, water, temperature, and leak feedback. It resumes the interrupted stage without clearing rinse or dwell progress. A paused initial fill returns to `PREPARING`. A partial motor ramp restores its elapsed ramp time. A new acquisition of target speed after pausing still uses the original stage budget and counts no dwell until at target.
- Cancel inhibits heating and filling, then brakes to standstill, drains when interlocks permit, and cools. An active drain retains its native timeout. A fresh water rise during cooling can send the controller back to drain within the same cancellation deadline. `CANCELLED` and simulated lock release require zero RPM, safe water and temperature readings, and no leak. Cancellation is limited to 60 shutdown ticks. Unsafe feedback or a missed deadline latches the first fault and stops the sequence instead of releasing the lock.
- Each tick counts in exactly one clock while the cycle is active, paused, or shutting down. Active cycle time, stage time, dwell, and suspended child timers freeze. A shutdown tick can spend the remaining stop or drain budget when that operation runs. Safety checks still run. Faulted coast-down can continue with outputs inhibited while the original active and total simulated fault timestamps stay fixed.
- On Python 3.13.5, the clean Phase 02.6 baseline reported 326 passed and 1 warning in 1.45 seconds. The integration and control suite reported 316 passed in 0.78 seconds. The full regression reported 408 passed and 1 warning in 1.75 seconds. The suite adds 68 controller cases and 14 lifecycle transition cases while retaining the existing assertions. Test runs used isolated SQLite URLs. The baseline and full suites created their SQLite files in temporary directories. The existing Starlette TestClient and pytest-asyncio deprecations remain.
- The controller uses synchronous single-caller ticks and virtual feedback only. A settled pause stays in effect until a command or safety fault. Cycle state is in memory. Motor direction, persistence, API, kiosk controls, and physical integration remain outside this phase.

### Phase 02.7 Final Engineering Review

- Four regression failures reproduced two defects. When feedback fell below an already satisfied fill or heat target during pause, resume left the output off until the next tick rearmed the child. Resume now rechecks and rearms the necessary operation before replying. It advances no clock, preserves active child timers, and leaves a satisfied target to finish on the next normal tick.
- Cancellation could advance from draining to cooling, or from cooling back to draining, on the last shutdown tick and then attribute the timeout to the unexecuted phase. A pending phase change now takes effect only within the shutdown budget. On the boundary an observed interlock fault or a native child fault retains priority, and safe completion still succeeds. A shutdown timeout records the phase that processed the final tick.
- Added 11 bounded cases without changing existing assertions. They cover resume with satisfied and unsatisfied targets, pause after braking has begun, repeated ramp interruption, and cancellation deadline and fault precedence. The integration tests verify command rejection, stable terminal states, every active stage, mutually exclusive outputs, lock and standstill checks, immutable snapshots, and independent controller clocks.
- On Python 3.13.5, the baseline reported 408 passed and 1 warning in 1.75 seconds. The reproduction run reported 4 failed and 75 passed in 0.43 seconds. After fixes the targeted integration suite reported 327 passed in 0.87 seconds and the full regression reported 419 passed and 1 warning in 1.82 seconds. All runs used isolated temporary SQLite URLs. Baseline and full regression created their databases in temporary directories. Existing Starlette TestClient and pytest-asyncio deprecations remain.
- The controller uses synchronous virtual sensor samples and one caller. Command availability describes lifecycle eligibility. Accepted commands still validate the latest readings. Terminal progress and fault timestamps stay fixed during simulated coast-down. This review covers virtual safety behavior. Physical actuation, persistence, and frontend controls remain outside this checkpoint.

### Phase 02.8 Countdown Design Notes

- Use the immutable controller snapshot as the only input to a read-only timing projection. Serialize ticks and commands. Freeze the active countdown during pause and show shutdown progress separately. `remaining_cycle_seconds` is the remaining active safety budget. A completion estimate needs additional inputs.
- Expose the selected program's rinse total and the current stage's dwell, native operation, and shutdown deadlines to the projection. Use the current sensor reading and simulation rates for stages whose duration can be estimated. Report remaining time as uncertain when water, heat, or motion is stalled. Keep countdown and progress calculations separate from actuator control.

### Phase 02.8 Countdown and Progress

- The reviewed Phase 02.7 checkpoint was committed locally as `4ccc0303cae9edd99c6f29781fb3bac9888103dd`. A normal push of Phase 02.6 and 02.7 failed with GitHub SSH `Permission denied (publickey)`. Both commits are preserved and still pending push.
- `WashingCycleEngine.progress` yields one frozen, typed `CycleProgress` snapshot. The read-only estimator projects the remaining stage route from one controller status, the program, the current load assessment and sensor readings, and child operation counters. Reading progress advances no timer and runs no child engine. `to_dict()` returns detached, JSON-serializable data with enum values represented as strings by the JSON encoder.
- The snapshot includes lifecycle state, control phase, stage, current and total rinses, completed rinses, and clock fields in simulated seconds. Active, paused, and shutdown clocks come from the controller. Stage elapsed measures active time in the stage. Shutdown elapsed is cumulative, and the optional current shutdown elapsed measures the current interruption.
- Nominal time estimates use remaining water volume, temperature difference, RPM ramp or braking distance, and remaining at-speed dwell with the existing simulation rates. The projection includes remaining rinse routes and cooling, skips heat for cold programs, and includes the controller tick required to accept an already satisfied target. It uses the latest virtual feedback and assumes the last reported resource availability persists until the caller reports a change.
- Current stage ETA and normal cycle ETA are optional. Estimated total active duration is active elapsed plus estimated active time left. The active budget and shutdown budget report hard safety time separately. An unsafe or unavailable operation can make ETA unavailable. A known current-stage estimate may survive an unavailable future stage. A nominal projection that cannot fit a relevant timeout is marked deadline-limited and its affected ETA is absent.
- Overall and stage percentages divide active elapsed time by active elapsed plus estimated remaining time for the same scope. They can move backward when feedback raises the estimate. Active waiting time contributes to elapsed time. No percentage is fabricated when the corresponding estimate is unavailable. Only normal successful completion reports 100 percent washing progress and zero normal time remaining.
- Pause freezes normal estimates and percentages at the accepted request. Resume recalculates from the live readings and retained dwell. Braking during pause and cancellation have separate shutdown estimates and safety budgets. Cancellation preserves the interrupted washing percentages when known and has its own progress. Safe cancellation can complete that shutdown progress without completing washing. Faults retain the original record and clear the completion ETA.
- On Python 3.13.5, the clean checkpoint baseline reported 419 passed and 1 warning in 1.81 seconds. Targeted progress, cycle, and control integration reported 221 passed in 1.00 second. Full regression reported 458 passed and 1 warning in 2.22 seconds, including 39 new bounded progress tests. Runs used isolated temporary SQLite URLs. The baseline and full suites created their databases in temporary directories. Existing Starlette TestClient and pytest-asyncio deprecations remain.
- The estimator is a deterministic nominal forecast for the simulator. It has no model for future injected faults, availability changes, or physical washing rates. For future multi-client synchronization, one serialized owner should process commands and ticks and publish the same immutable snapshot after each update. Client displays can share that snapshot without independent countdown authority. API, WebSocket, and frontend integration remain outside this phase.

### Phase 02.8 Final Engineering Review

- Six regression failures reproduced two precision defects in the elapsed-time projection. A single floating-point subtraction and ceiling disagreed with the simulator's repeated steps near valid fractional fill, heat, and cooling thresholds. A tiny positive drain or heating distance could also underflow to zero when divided by the rate, causing an ETA to appear for a stalled operation.
- The estimator now counts scalar increments with a bound derived from the validated readings and existing rate. It checks the endpoint with the same comparison used by the simulator. Motor calculations still use integer RPM and the existing rates. No controller safety check, actuator operation, or timeout budget changed.
- Added 25 bounded cases without changing existing assertions. Eighteen varied nominal programs covered three load categories, zero through five rinses, cold and heated cycles, fractional temperature targets, distinct dwell durations, and RPM boundaries. Every reported normal remaining tick and stage ETA matched the actual deterministic run for those cases. Tests also cover fractional cancellation cooling, unavailable work at tiny positive readings, and immutable, finite JSON snapshots.
- A separate 4,000-read probe against a five-rinse virtual controller preserved controller state, readings, and progress. After warm-up, trace-tracked live allocations were stable across three 1,000-read batches. Projections have at most 28 scheduled stages and bounded scalar loops. They retain no read history.
- On Python 3.13.5, the baseline reported 458 passed and 1 warning in 2.22 seconds. The reproduction run reported 6 failed and 58 passed in 0.85 seconds. After fixes the targeted integration suite reported 246 passed in 1.37 seconds, and the full regression reported 483 passed and 1 warning in 2.58 seconds. All runs used isolated temporary SQLite URLs, and the baseline and full regression created their databases in temporary directories. Existing Starlette TestClient and pytest-asyncio deprecations remain.
- Estimate percentages and ETAs can change with new readings or resource availability. Paused values freeze at the accepted pause and resume recalculates from the latest feedback. Cancelled snapshots keep washing and shutdown progress distinct. Faulted snapshots retain the first fault and expose no completion ETA. Verified limits apply to the virtual model. Phase 02.8 does not estimate physical machine behavior.

### Phase 02.9 Safety and Fault Injection Design Notes

- Keep one serialized controller as the actuator authority. Evaluate a side-effect-free shared safety policy against one coherent virtual sensor sample plus lifecycle, stage, and control phase. Route decisions through the existing controller, with the water, heater, and motor retaining their local defensive checks and native deadlines. The estimator should consume the resulting read-only status.
- Current cycle invariants include independent door closure and lock confirmation, mutually exclusive outputs, standstill before filling, draining, or heating, and stage-specific water limits. Heater minimum water and overtemperature protection, motor overspeed and stop limits, and water overflow protection remain enforced by the relevant layers. Safe release requires standstill, water and temperature in range, and no leak.
- Add tick-indexed fault scenarios at the virtual sensor or availability input boundary. Cover stale, absent, contradictory, and stuck readings, simultaneous failures, stalled flow, heat or motion, and failures during pause and each shutdown phase. Current samples validate type and range. They have no age or health metadata. Keep missing or invalid feedback explicit so it cannot be mistaken for a benign zero or a confirmed lock.
- Specify deterministic priority for unsafe feedback before actuation, then observed native child faults, then elapsed deadlines when work cannot finish safely. Latch the first source, code, stage, phase, and simulated timestamp. Route detection through one fault boundary and keep later observations separate from that cause. Tests should exercise competing faults on the same tick and at exact deadlines.
- Fault shutdown inhibits water, heat, and drive. Residual RPM coasts with the lock held. Any permitted active recovery must enforce the existing standstill, lock, leak, water, temperature, and budget checks. Keep reset gated on safe water and temperature, standstill, no leak, and a recovered overload. New starts require fresh valid load and independent lock feedback.
- Virtual verification assumes synchronous caller-supplied data. Future hardware integration needs independently verified OEM interlocks, electrical isolation, feedback quality and timeout guarantees, and a fail-safe actuator boundary. GPIO or physical actuation remains outside this phase.

### Phase 02.9 Central Virtual Safety and Fault Simulation

- The reviewed Phase 02.8 checkpoint was committed locally as `c828e1ab873dfd236ea510db8ffeb9392cd482bb`. The authorized normal push of Phase 02.6, 02.7, and 02.8 failed with GitHub SSH `Permission denied (publickey)`. The three clean local checkpoints are preserved. GitHub main remains at `ee1df82`.
- `WashingCycleEngine` remains the sole state and actuator authority. It applies a pure typed safety evaluation to a coherent `SensorFeedback` snapshot on valid commands and controller ticks. It gates virtual outputs before work and checks native requests and published outputs across transitions. Water, heater, and motor retain their original local checks, thresholds, rates, and native timeouts.
- `engine.safety` provides frozen simulation status, sensor health and age, current hazards, the first fault, secondary observations, inhibited operations, and reset eligibility. Automatic release eligibility is separate from the eligibility to request reset. `to_dict()` returns detached JSON-serializable data. Safety, cycle, and progress reads neither tick nor mutate the controller.
- `FaultScenario` is optional and disabled by default. An immutable schedule can provide simultaneous or sequential sensor modes, validated value overrides, or blocked flow, heat, or commanded motion. Effects apply before work on 1-based controller feedback ticks, including pause, idle, and fault ticks. Invalid tick arguments consume no tick. The clock continues across cycle reset. Durations are inclusive at the start and exclusive at the end. The later active event for a target wins, so a later persistent live event can restore feedback. Ending a numeric override leaves its last value until the caller or another event supplies a replacement.
- Live simulated readings publish each tick, including stable values. A stale loss stops publication and prevents updates to the retained reading. Its last valid sample remains usable through age two, and age three is stale. Missing, invalid, disconnected, or injected contradictory samples are untrusted immediately. The retained values stay strictly typed and bounded. The observed raw pair of open door and confirmed lock retains the door-open interlock and is reported as contradictory as well. Turbidity health is observable and does not gate safety-critical work in this phase.
- Holding a value keeps it unchanged while sampling it. It becomes stuck only after the simulator attempts a different validated update on two consecutive ticks. A stable reading, deliberate same-value feedback, or an unavailable resource with no expected response cannot trigger that diagnosis. The detected condition stays untrusted until the held mode ends. A held lock blocks a required simulated release.
- Pre-work priority is untrusted critical feedback in fixed channel order, then door closure, lock confirmation, leak, overflow, excessive temperature, load, stage water limits, and motor conditions. Once work proceeds, an observed native child fault wins over a newly diagnosed missed response or deadline on that tick. Post-work safety faults beat the stage or overall deadline when no child fault already exists. Successful endpoints on a deadline still count. The controller retains the first source, code, stage, phase, active and simulated timestamps, and feedback tick. Secondary observations never overwrite it.
- Fault shutdown inhibits inlet, heat, and drive and stops active draining. A last valid RPM is retained when feedback is untrusted. Passive coast progresses once valid speed feedback returns. Healthy pausing and cancellation use the existing bounded motor and drain behavior. No lock release occurs without valid feedback, zero RPM, safe water and temperature, leak-free conditions, and a coherent door and lock pair.
- Reset requires those same release conditions, an in-capacity load, and a safe simulated lock response. An empty drum and a coherent unlocked resting state are allowed after recovery. Recovery of a resource or input alone does not clear the fault. Explicit reset returns to idle and a new start requires independent lock confirmation.
- On Python 3.13.5, the clean checkpoint baseline reported 483 passed and 1 warning in 2.55 seconds. Safety, sensor, cycle, control, and progress integration reported 351 passed in 3.67 seconds. Full regression reported 564 passed and 1 warning in 4.79 seconds. The suite adds 81 deterministic cases and preserves existing assertions. Runs used isolated temporary SQLite URLs. The baseline and full regression created their SQLite files under temporary directories. Existing Starlette TestClient and pytest-asyncio deprecations remain.

#### Simulation Safety Invariants

| Boundary or phase | Required feedback and permitted virtual work |
| --- | --- |
| Start and active work | All critical samples trusted, nonempty in-capacity load, door closed, independent lock confirmed, no leak, no overflow or overheat. |
| Fill and drain | Standstill and applicable water interlocks. Only the corresponding valve or pump may be enabled. |
| Heat and agitation | Standstill for heating, minimum heater water, and native thermal limits. Agitation enforces its configured minimum water and motor limits. |
| Spin and braking | Confirmed lock, acceptable RPM, no overspeed or unexpected motion, and configured spin water maximum. Braking remains within the native deadline. |
| Pause and resume | No heat or flow while pausing or paused. Pausing can brake, paused requires standstill, and resume rechecks current feedback before restoring work. |
| Cancellation | Stop before drain, permit drain only while the cancellation interlocks hold, and cool before release. Native stop and drain deadlines and the 60-tick cancellation limit remain in effect. |
| Fault and reset | No driven outputs. Coast requires usable RPM feedback. Release and reset require verified standstill, safe water and temperature, no leak, trusted feedback, capacity, and consistent door and lock state. |

The feedback modes, ages, response and timeout thresholds are properties of this serialized virtual model. Physical interlock guarantees require independent electrical safety engineering and verified OEM protections. Actuation, GPIO, mains, persistence, and service or frontend exposure remain outside this phase.

### Phase 02.9 Final Engineering Review

- Ten reproduced failures identified two defect groups. A native child could infer fill, heat, drain, ramp, or stop completion from its proposed last step while held or stale feedback prevented that step from being observed. Persistent value overrides could be overwritten between ticks, and an active scheduled resource block could remain in place while fault reset reported eligible.
- The controller now gates native work on whether the changed sample can be observed. A blocked step still consumes the original native operation tick and preserves native success and deadline rules. A held channel records a missed response only when an enabled operation would change its measured value. The two-consecutive-tick stuck threshold and age-three stale boundary remain in place. Held or stale feedback cannot turn a proposed change into measured progress. The affected completion estimate is unavailable when feedback prevents an observable change.
- Numeric overrides protect their channels against external writes until the schedule changes. The override is reapplied at each active event tick, and a valid modeled operation can still advance the live value within that tick. Scheduled resource blocks stay observable through the safety snapshot. They must recover before fault reset. Reset also checks that an active override permits the simulated lock to acknowledge release. Recovery never clears the first fault or restarts a cycle automatically.
- Added 11 bounded cases without changing existing assertions. The review exercised fractional held endpoints, short stale or held windows, a native ramp deadline, pause and cancellation braking, persistent override and resource reset blockers, and overlapping temporary recovery. The existing integration suite still covers active-stage interlocks, safe release and standstill, deterministic priorities, secondary hazards, immutable JSON snapshots, progress invalidation, and independent controllers. Water, heating, motor, lifecycle and progress engine files and safety thresholds are unchanged.
- On Python 3.13.5, the baseline reported 564 passed and 1 warning in 4.81 seconds. The reproduction run reported 10 failed and 82 passed in 1.06 seconds. After the fixes, targeted integration reported 362 passed in 3.82 seconds and full regression reported 575 passed and 1 warning in 4.93 seconds. All runs used isolated temporary SQLite URLs. Baseline and full regression created temporary database files. The existing pytest-asyncio and Starlette TestClient deprecations remain.
- Safety assurance applies to synchronous virtual sensor feedback. Freshness, response, and shutdown thresholds belong to the simulator. Physical standstill and OEM interlock performance require independent verification.

### Phase 02.10 Washing Session Persistence Design Notes

- Reuse the existing asynchronous SQLAlchemy engine and session factory. The SQLite connection enables foreign keys and a busy timeout. Add a versioned washing-session schema and use a separate persistence worker with one short transaction per accepted update. Keep database awaits, busy waits and retries outside the serialized tick and command boundary.
- Generate one stable session identifier at an accepted start. Capture an immutable versioned program snapshot, load assessment, and UTC start timestamp. Preserve simulated active, paused, and shutdown durations separately from wall-clock timestamps. At completion, cancellation, or fault, persist the terminal outcome, UTC end timestamp and original fault identity and timestamps.
- Make the session identifier unique and use a monotonic revision or a unique session and event key for retry safety. Apply conditional inserts or updates in an atomic transaction. Reject duplicates and stale revisions so a late progress write cannot replace terminal state or the first fault. Test transaction rollback, retries, reordered writes, and concurrent duplicate submissions against isolated SQLite.
- Publish immutable persistence events outside protective actions. Keep handoff capacity and retries bounded and expose pending or failed persistence separately. If a process exits before durability, loss of the undelivered event remains possible. On restart, reconcile saved nonterminal sessions as interrupted with a recorded recovery timestamp and last durable state. Require a new explicit start for subsequent washing. Do not restore actuator state from database records.

### Phase 02.10 Washing Session Database

- Local main, origin/main, and GitHub main all resolved to Phase 02.9 checkpoint `1d52ef349e75d6bb1119ea4c6550140db9551c30` before development resumed. The owner completed the GitHub push manually. The initial worktree was clean.
- The `backend.app.wash_sessions` package reuses the existing async SQLAlchemy session factory, aiosqlite, foreign-key enforcement, and SQLite busy timeout. The explicit `initialize_session_schema(bind)` function adds only the phase's two tables to the selected SQLite database. Schema initialization and recovery are available as explicit calls. The existing service startup path and production database were left untouched.
- `washing_sessions` holds the UUID, schema version, simulation mode, current revision and indexed lifecycle status, UTC start and terminal or recovery times, and creation and update times. `washing_session_events` has a foreign key to the session and uses the session UUID and revision as its primary key. Its immutable versioned payload holds the accepted program and load snapshots, wash/rinse/spin configuration, target temperature, rinse counts, latest available progress, separate simulated active/paused/shutdown seconds, and the first fault's source, code, stage, control phase, and simulated clocks. History reads preserve the original load assessment if the current load policy changes.
- `RecordedWashingCycle` delegates commands and ticks to the existing `WashingCycleEngine` and observes its result. An accepted start creates a UUID and captures the initial snapshot. Invalid or rejected starts have no session. The recorder captures preparation, active stage changes, pause, resume, cancellation and shutdown, and the actual final controller outcome. Periodic observations are sampled every five simulated seconds by default between transitions. Terminal records are emitted once. Only a controller-reported completion is stored as completed. Persistence health is separate from the machine's safety status.
- The recorder hands off immutable events with a synchronous nonblocking offer after the controller processes the command or tick. A separate FIFO async worker defaults to 64 queued events plus one in-flight write. A full queue retains pending work and drops the incoming event. It reports pending events and outcomes, failed writes, retry state, database availability, the last successful write confirmation, and dropped or unconfirmed terminal events. Defaults allow up to three attempts for transient write errors, with a six-second timeout per attempt and a 100-millisecond retry delay. A conflicting event fails without retry. Safe shutdown of the worker tries to drain pending work within the provided timeout and reports any events it cannot confirm.
- Each repository write atomically appends the event and applies any head update under one SQLite writer transaction. An identical session UUID/revision and payload is an idempotent duplicate. An incompatible payload at the same revision or a conflicting terminal outcome is rejected. A delayed nonterminal observation can be kept in the event history without replacing newer progress or a terminal result. A later observation includes the complete session identity, so a missing initial event does not prevent that observation from establishing the row. The repository retrieves sessions by UUID, lists by UTC start time and UUID with optional typed status filtering, and pages session and event history in bounded batches.
- The boot reconciliation routine is intended to run before accepting commands and before starting the worker. Call it in batches until it reports zero changes. It marks durable unfinished sessions as interrupted and appends a recovery observation with a separate UTC time. It preserves prior events, elapsed time, progress, and the last observed stage. It does not manufacture a terminal timestamp or instantiate, restore, or start a controller. A subsequent wash requires a new explicit valid start and UUID.
- Pending events and worker health counters are process-local. A crash, storage outage, exhausted retries, or queue overflow may leave records missing even when virtual control finishes. The worker only acknowledges successful or idempotently confirmed writes. Shutdown and recovery cannot restore observations that never reached SQLite. This phase adds no durable retry spool, retention policy, migration framework for future schema versions, or production wiring.

### Phase 02.10 Verification

- Python 3.13.5 baseline at the clean Phase 02.9 checkpoint reported 575 passed and 1 warning in 4.97 seconds. Phase 02.10 adds 54 cases and leaves the existing test files unchanged.
- A focused regression reproduced a history read failure after a change to live load capacity, with 1 failed and 45 deselected in 0.64 seconds. The fix validates the stored load snapshot against its recorded capacity and preserves its original classification.
- The final persistence suite reported 54 passed in 1.29 seconds. The targeted persistence, cycle safety, and backend integration run reported 161 passed and 1 warning in 2.65 seconds. The full regression reported 629 passed and 1 warning in 5.94 seconds. Each run used an isolated temporary SQLite URL, and the persistence fixture used a separate SQLite file for each database test. The existing Starlette TestClient deprecation and pytest-asyncio startup warning remain.
- Read-only checks found both systemd services active and running, a healthy backend, touchscreen HTTP 200, and machine info reporting `simulation_only` with `hardware_connected=false`. Phase 02.10 remains uncommitted pending owner review.


### Phase 02.10 Final Engineering Review

- The review started from synchronized checkpoint `1d52ef349e75d6bb1119ea4c6550140db9551c30` with eight Phase 02.10 files awaiting review. The unchanged baseline reported 629 passed and 1 warning in 5.93 seconds on Python 3.13.5.
- SQLAlchemy pool acquisition timeouts were reported as database failures without retry. The worker now treats them as transient and applies the configured attempt budget. Regression cases cover recovery after a pool timeout and attempt exhaustion without a false success timestamp.
- Cancelling a caller awaiting worker shutdown could cancel a healthy in-flight write and discard the terminal record. Shutdown now uses one shared drain task. A cancelled caller can stop waiting without cancelling the drain, and overlapping callers join the same shutdown. The first caller sets the drain deadline. Deadline expiry still cancels pending processing and accounts for unconfirmed events.
- Session and event history now reject pagination offsets outside SQLite's signed integer range before issuing a query. Both tables enforce integer revisions. An unfinished session reserves one revision for recovery. A boundary test verifies that boot reconciliation can persist the final representable revision and remain idempotent.
- Existing tests still verify accepted-only session creation, immutable program and load snapshots, UTC timestamps, separate simulated durations, transaction rollback, duplicate and conflict handling, and terminal outcome protection. Added overlapping SQLite writers and recovery calls confirm that late progress cannot displace a terminal head, independent sessions remain isolated, and concurrent recovery appends one observation to a partial durable history. Slow or failed persistence does not suppress a machine fault. Recovery preserves the last observation, leaves terminal time empty for interrupted sessions, and never restarts washing.
- The regression runs before the fixes reported 4 failed and 57 passed in 2.22 seconds, then 3 failed and 61 deselected in 0.70 seconds for the SQLite revision cases. The new boundary test fixture initially derived a UTC timestamp from the extreme revision. It now varies the revision independently. The final persistence suite reported 65 passed in 1.61 seconds, the targeted persistence, cycle safety, and backend integration run reported 172 passed and 1 warning in 3.09 seconds, and the full regression reported 640 passed and 1 warning in 6.53 seconds. All runs used isolated temporary SQLite. The review adds 11 cases without changing any existing assertions. The Starlette TestClient and pytest-asyncio deprecations remain.
- The bounded queue and health counters remain process-local. Crashes, queue pressure, exhausted retries, and uncertain commit acknowledgments may leave missing or unconfirmed outcomes. The worker cannot guarantee a hard cancellation deadline during driver cleanup. Recovery handles only rows that reached SQLite. History remains on schema version 1, whose program decoder uses the current validated program model. Future incompatible program or schema changes need explicit versioned readers and migration support. Additive table creation does not retrofit constraints on existing tables. Production startup and the running database were untouched.
- Read-only checks found the backend and kiosk active and running, backend health reported healthy, and touchscreen returned HTTP 200. The hardware status endpoint reported simulation mode and `hardware_connected=false`.

### Phase 02.11 Runtime, API, and Touchscreen Design

- Use one simulation runtime in a single owning server process. Serialize commands, virtual sensor updates, and ticks through the same runtime. Use a monotonic tick scheduler and one immutable snapshot per publish that contains the runtime generation and sequence, simulated lifecycle and stage, allowed commands, interlocks, fault details, and authoritative countdown and progress. Reads return the last published snapshot without ticking the controller.
- Use typed FastAPI command endpoints for program selection, simulated load setup, and Start, Pause, Resume, and Cancel. Resolve program IDs to validated server-owned configurations. Keep door closure and independent virtual lock feedback in the controller's interlock checks. Read-only endpoints should expose the snapshot, program choices, bounded session history, and persistence health. History queries run independently of the command and tick path.
- In the existing FastAPI lifespan, explicitly initialize the persistence schema, reconcile unfinished sessions in bounded transactions, and start the worker before admitting commands. On shutdown, stop admission and ticks in an orderly runtime shutdown, then join the worker drain before disposing the existing database engine. Keep persistence health separate from safety and keep database waits out of ongoing control.
- Extend the existing React dashboard polling hook to consume the runtime snapshot. Use the server's allowed commands and countdown, and display program selection, simulated load, control state, and history from APIs. On disconnect, mark the snapshot stale, disable commands until a fresh snapshot arrives, and reconnect with bounded backoff. After reconnect, fetch current state and resolve any uncertain command before allowing another action.
- Submit each user intent with a command identifier and the observed runtime generation and sequence. Keep bounded server-side receipts for retries within the same runtime generation. An identical retry returns its receipt, and a reused identifier with a different payload or a stale generation is rejected. The touchscreen should avoid automatic replay of unresolved commands across process restarts. This prevents a dropped response or repeated tap from issuing a second Start.


### Phase 02.11 Implementation

- The reviewed Phase 02.10 checkpoint was committed locally as `45e1412721215b6f70dc229b77dbc605277903d1`. The normal push to origin/main returned GitHub SSH public-key authentication failure. The local checkpoint is one commit ahead of the last synchronized commit `1d52ef349e75d6bb1119ea4c6550140db9551c30`. Authentication was left unchanged.
- The runtime serializes controller operations and virtual load setup under one async lock. The existing cycle controller, progress estimator, safety supervisor, virtual sensors, and session recorder remain authoritative. One normal tick advances one simulated second. The monotonic production clock skips catch-up bursts after overruns. Tests drive the same one-second tick directly. Status is an immutable snapshot and reads never tick the runtime.
- The normal idle fixture models the door as closed and confirms the lock on its independent virtual feedback channel when a valid load is applied. The load command accepts an observed weight for validation. Empty and overloaded weights cannot start a cycle. Start and permitted Reset are checked against current controller interlocks. Setup is idle-only and there is no HTTP fault-injection or arbitrary sensor write.
- The existing hardware adapter endpoint remains a compatibility status route. All cycle controls and live snapshots use the loopback-only `/api/v1/simulation` prefix. The server checks the local peer and Host and requires a matching Origin when supplied. `GET /programs` lists server-owned presets. `GET /status` returns the generation, revision, program, load, session identifier, allowed actions, controller state, progress, and safety. `GET /persistence` returns independent worker health. `GET /history` supports typed status filtering and bounded limit/offset pagination. `GET /history/{session_id}` returns persistent session details.
- `POST /commands` accepts a discriminated JSON body with action, command UUID, generation UUID, observed revision, and any typed action-specific value. The actions are select_program, set_load, start, pause, resume, cancel, and reset. An accepted receipt contains the command ID, generation, resulting revision and lifecycle state. `GET /commands/{command_id}?generation=…` retrieves a retained receipt. Conflicts, rejected transitions, old generation and stale command revisions use 409. Errors also use 403 for boundary rejection, 404 for missing resources, 422 for malformed input, and 503 for unavailable runtime or history.
- The latest 128 accepted receipts are kept in FIFO order for each process generation. An exact retry returns the same receipt while retained and a conflicting retained ID is rejected. Every accepted mutation raises the command revision floor, so an exact retry still cannot execute again after eviction. Ticks alone do not invalidate a previously observed revision. Payload-conflict detection by command ID ends when that receipt is evicted. A new process generation rejects all previous-generation commands.
- FastAPI lifespan holds an exclusive lock beside the file-backed SQLite database and refuses another runtime on that database. It initializes the additive schema, reconciles durable unfinished sessions in batches, starts the persistence worker, and then publishes the runtime. Shutdown closes command admission, stops the clock, gives the existing cancellation controller at most 61 virtual ticks to reach its actual safe outcome, and drains persistence within its configured limit before disposing the database. In-flight SQL driver cleanup can extend the wall-clock drain deadline. A crash leaves only durable rows for the next boot to reconcile. Restart always creates an idle controller.
- The React kiosk reuses same-origin polling and the navy/teal layout. It renders program and load setup, confirmation, live wash and cancellation progress, terminal results, history and session details, and diagnostics. It retains stale data with controls disabled, backs off on connection failure, and checks current status and retained receipts when a command response is ambiguous. It does not replay machine commands on reconnect or compute a local countdown. AI, voice, and wardrobe modules are unavailable.
- Backend changes are confined to the FastAPI entry point, simulation router, runtime/lifespan services, and the new runtime integration suite. Touchscreen changes cover the app, styles, polling hook, typed API/command transport, and Node synchronization tests. The engine, persistence internals, system service definitions, and deployed touchscreen assets are unchanged.

### Phase 02.11 Verification and Deployment Boundary

- The Phase 02.10 checkpoint baseline was 640 passing tests. The isolated backend targeted run reported 194 passed and 1 warning in 7.23 seconds. The full regression reported 662 passed and 1 warning in 11.23 seconds, with 22 new cases. Coverage includes concurrent commands and ticks, snapshot coherence, frontend-facing validation, duplicate and stale requests, normal and paused/resumed completion, cancellation, fault isolation during unavailable persistence, loopback checks, ownership, startup failure, and interrupted-session recovery. The existing Starlette TestClient and pytest-asyncio warnings remain.
- Touchscreen TypeScript app and Vite configuration checks, ESLint, and 5 Node synchronization tests passed on the installed toolchain. Vite 7.3.8 built successfully in 1.76 seconds using an isolated output directory. A temporary loopback application and isolated SQLite passed headless Chromium at 1024×600. The browser exercised setup, start, pause/resume, connection loss and recovery, cancellation, history and detail navigation, and diagnostics. Home and live wash screenshots were captured. The physical kiosk was not used for this preview.
- Read-only checks found the existing backend healthy, both backend and kiosk active/running, the deployed touchscreen returning HTTP 200, and the existing hardware status returning simulation mode with `hardware_connected=false`. No production schema or database change, service restart, frontend replacement, external bind, or deployment was performed.
- The persistence queue, delivery health, and command receipts are process-local. Queue pressure and outages may leave missing or unconfirmed records. Schema version 1 and its migration limitations remain. Fault reset is available only when the existing simulated interlocks permit it. The current UI serves the single local kiosk and has no multi-user authorization or remote controls.
- For an approved later rollout, back up the production SQLite file and confirm it has no incompatible pre-release session tables. Build and inspect a fresh touchscreen bundle in a separate directory. Use the existing loopback bind with one Uvicorn worker and no trusted external proxy. Roll out matching backend and touchscreen assets together, allow startup reconciliation to finish before the first command, and run read-only health and simulation checks plus a short simulated kiosk acceptance run. Retain the previous application and bundle for rollback and preserve the database backup.


### Phase 02.11 Final Engineering Review

- Verified local checkpoint 45e1412721215b6f70dc229b77dbc605277903d1, published checkpoint 1d52ef349e75d6bb1119ea4c6550140db9551c30, and the eleven-file scope. The unmodified backend baseline reported 662 passed and 1 warning in 7.76 seconds.
- Cancelling the lifespan while waiting for persistence could release SQLite ownership and dispose the pool before a terminal write finished. Cleanup now retains ownership through clock stop, safe simulated shutdown, worker drain, and database disposal. A regression holds the terminal write, cancels the owner task twice, and verifies that another runtime cannot acquire the database until the actual cancelled event is durable.
- The kiosk treated HTTP 408 as an explicit command rejection. A request timeout now triggers authoritative status and receipt lookup without replaying the POST. Commands are bound to the snapshot rendered to the operator and withheld if a newer command or generation supersedes it. Malformed authority responses mark controls stale.
- While a Cancel confirmation was open, a natural completion could leave the modal covering the completed result. Chromium reproduced this before the fix. The dialog now disappears when the backend reports a terminal result or cancellation in progress.
- Added loopback-browser regressions for foreign, null, and different-port Origins on a valid Start request, and for an unauthorized preflight. The controller remains idle for all rejected starts. A same-origin request succeeds. Existing tests continue to verify typed setup and start, independent lock confirmation, no arbitrary safety feedback endpoints, concurrent ticks and commands, receipt replay and eviction, startup failure, crash recovery, and fault isolation during persistence delays or outages.
- Targeted reproduction reported 1 failed, 5 passed, 22 deselected and 1 warning in 1.10 seconds on the backend. Frontend reproduction reported 6 passed and 1 failed. The final targeted backend run reported 200 passed and 1 warning in 7.83 seconds, and the full backend regression reported 668 passed and 1 warning in 12.14 seconds. All backend tests used temporary SQLite. Nine Node synchronization tests passed, including four added in the review. TypeScript app and Vite config checks, ESLint, and the isolated Vite 7.3.8 build passed. The build took 1.80 seconds. Existing Starlette TestClient and pytest-asyncio warnings remain.
- Headless Chromium at 1024×600 passed fourteen layouts, including setup, confirmation, live wash, Pausing, Paused, the Cancel dialog, all three terminal outcomes, history, session details, and diagnostics. No page overflow or visible control smaller than 44×44 pixels was detected. Verified keyboard focus within the Cancel dialog, overload rejection, backend-only countdown, unknown ETA, one POST after a double tap and lost response, malformed and disconnected stale state, reconnect without replay, and durable filtered history.
- The 128 command receipts and asynchronous persistence queue remain process-local. Expired receipts may leave a command outcome uncertain. Crashes or exhausted retries can leave history incomplete. Recovery reconciles durable unfinished records as interrupted and opens an idle controller. Review covered the kiosk layout in headless Chromium. Physical capacitive input remains a separately approved acceptance step.
- Read-only checks confirmed both existing services active/running, backend healthy, touchscreen HTTP 200, virtual hardware status simulation with hardware_connected=false, and the listener bound only to 127.0.0.1:8080. Production database, service configuration, and deployed frontend remain unchanged.

### Deployment and Rollback Plan for Separate Approval

1. Record the actual service configuration and known-good backend revision before the maintenance window. Back up the last known-good backend source, the currently served touchscreen dist directory, and their checksums in a restricted release backup. Preserve the service definitions, virtual environment, and application settings. Build the frontend from the same approved revision as the backend into a separate directory and verify its manifest, index, and touchscreen asset paths. Keep the old and new backend/frontend pairs together.
2. Confirm the kiosk is idle with no pending commands or unconfirmed terminal records. During the authorized window, stop the kiosk first and the backend second. With both stopped, use SQLite's backup API against the configured database file to make a consistent standalone snapshot. Verify the backup with PRAGMA integrity_check and PRAGMA foreign_key_check, protect it with owner-only permissions, and retain its checksum. Exercise additive schema initialization and reconciliation on a disposable copy. If pre-existing session tables differ from version 1, resolve the migration on the copy before proceeding.
3. Preserve the existing working directory and configuration. With the old pair and the database snapshot secured, install the reviewed backend code and replace touchscreen/dist with the tested bundle by a same-filesystem directory rename. Keep the previous bundle intact for paired rollback. Verify the effective Uvicorn configuration binds 127.0.0.1:8080 with one worker and no external proxy or forwarded access. The database-adjacent ownership lock provides a second check against duplicate runtimes.
4. Start the backend first and keep the kiosk stopped until readiness passes. The lifespan creates missing tables additively and reconciles durable unfinished sessions before it admits commands. Verify backend health, the loopback socket, /api/v1/simulation/status, /programs, /history, /persistence, touchscreen HTTP 200 and asset responses. Require an idle runtime with mode=simulation, hardware_connected=false, and no startup or schema errors. Then start the kiosk and verify navigation at 1024×600.
5. Run an authorized simulator-only acceptance cycle through valid program and load setup, Start confirmation, Pause/Resume, Cancel confirmation or normal completion, safe Reset, history, and diagnostics. Verify backend ETA and progress, disabled controls on connection loss, and reconnect without replay. If service readiness or kiosk acceptance fails, stop the kiosk then the backend and retain the relevant logs and failed release artifacts before rollback.
6. Restore the previous backend and frontend together and start the backend before the kiosk. Keep the current database when it is healthy and the previous backend remains compatible with the additive tables. This preserves records written after deployment. If the database is damaged or incompatible, keep both services stopped, securely archive the failed database and its WAL/SHM together, and restore the verified standalone backup only under the separately authorized rollback. Restore ownership and permissions and verify integrity before starting services. Leave failed WAL or SHM files out of the restored database directory. Restoring the backup may lose activity after the backup point. Repeat health, loopback, simulation and kiosk checks. Leave services stopped for operator review if the paired rollback fails.


### Phase 02.12 Live Touchscreen Start Investigation

- The live Raspberry Pi ran commit 7c9226553b139993f5d8e080779165a52b4c1982 on 127.0.0.1:8080 in simulation mode with hardware_connected=false. The idle snapshot showed a selected program, no confirmed laundry load, 0 kg at the backend, a closed virtual door, no lock confirmation, and no session. Only program selection and load setup were allowed. The command log showed three successful POSTs and no rejected POSTs during the observed acceptance attempt. The access log did not include command bodies.
- A byte-for-byte copy of the deployed frontend reproduced the failure using touch events against an isolated backend and temporary SQLite. Editing the displayed weight left it local to the browser. Review and start stayed disabled until the separate Apply load action. The browser could not reach Start confirmation and sent neither a load nor a Start command. The control run used Apply load, obtained independent virtual lock confirmation, and accepted Start.
- Review and start now submits an unapplied draft through the existing set_load command, then opens the separate confirmation only when a fresh authoritative status permits Start. The existing Apply load action remains available. Start is still explicit. The runtime publishes start_blocker from the same predicates that gate Start. A rejected Start reports its program, load, door, lock or interlock reason while preserving the existing HTTP 409 and error code contract. Door closure, independent lock feedback, controller safety, and generation, revision and command ID protections are unchanged.
- The four new backend explanation/interlock cases failed against the original code. The final targeted backend suite reported 32 passed and 1 warning in 4.81 seconds. The full regression reported 672 passed and 1 warning in 12.29 seconds. All tests used temporary SQLite. The 12 frontend synchronization and setup tests passed. TypeScript, ESLint and an isolated Vite production build passed. The build took 1.68 seconds.
- A 1024×600 Chromium touch-emulated run with the candidate assets covered an overload explanation, correcting and confirming the weight without a separate Apply, explicit Start confirmation, an HTTP 409 with a visible independent-lock reason, normal load reapplication to recover lock confirmation, backend-only ETA, Pause, Resume, confirmed cancellation, and durable history. The physical kiosk was used only by the owner for the reported acceptance attempt. The live services, served assets and database were left untouched.
- The candidate backend and touchscreen must be rolled out together after approval. Preserve the deployed 7c92265 pair for rollback, make a fresh consistent SQLite backup after both services stop, and follow the verified backend-first readiness gate before starting the kiosk. Retain a healthy database on rollback. AI, wardrobe and voice availability are unchanged.


### Phase 02.12 Final Functional Review

- The live e392096 deployment was healthy on loopback in simulation mode with hardware_connected=false. The read-only snapshot was idle at 0% water, 25 °C, and 0 RPM. Recent history included a cancellation from rinse agitation after 45 active simulated seconds. Recent journal entries showed successful command responses. The available live history does not include a per-tick sensor trace for the owner's 0% observation.
- The dashboard already sourced measured water, temperature and RPM from cycle.readings and the stage from cycle.stage. The confirmed presentation issue was the absence of explicit measured-versus-target labels. The isolated touchscreen candidate now shows measured values separately from the configured wash temperature and applicable fill, drain, agitation, stop or spin targets. It does not show inactive water or motor targets.
- With a 5 kg virtual load and temporary SQLite, Quick Cold completed in 91 ticks with a 25 °C measured peak, 500 RPM and one rinse. Daily completed in 334 ticks with a 40 °C peak, 800 RPM and two rinses. Delicates completed in 237 ticks with a 30 °C peak, 400 RPM and two rinses. Each filled to 50% for wash and rinses, drained before spin, and completed at zero water and RPM, with safe measured temperature and released virtual lock. Live fill samples were not captured during the owner's acceptance run. No engine or sensor-binding failure reproduced.
- The isolated Daily cancellation stopped motion and drained safely. All three completed sessions and the cancelled session were retrieved after reopening their dedicated SQLite databases. Stage summaries and raw per-tick evidence are stored with the isolated review. The existing temperature model omits inlet-water mixing and may retain the simulated sensor temperature across drain and refill.
- Added three full preset backend cases and three frontend target-label cases. Targeted backend passed 127 tests in 10.54 s. The full backend suite passed 675 tests in 15.95 s. The 15 frontend tests, TypeScript and ESLint passed. The isolated Vite build took 2.05 s. Chromium touch emulation at 1024×600 verified the separate measured and target values through a complete Daily cycle. The existing backend warning remains.
- The live services, supported presets, safety checks and independent lock feedback were unchanged. No live command, deployment or production database modification was performed. The separate Custom Wash design describes a validated idle-only draft, automatic or bounded manual targets, safe confirmation, and compatible history. No Custom Wash implementation was added.


### Phase 02.13 Custom Wash

- The approved measured-versus-target display checkpoint is `9ed2000e1757659ff5340a9de72d5c4cc37e240b`. Custom Wash was developed in an isolated worktree from that checkpoint. The three existing presets, explicit Start confirmation, simulated door closure, independent virtual lock feedback, and controller interlocks remain in place.
- The loopback simulation API publishes its Custom Wash limits and accepts a validated, idle-only configuration through the existing revision and command receipt protections. It reuses simulated load confirmation, the water and cycle engines, and backend progress estimation. The load sensor accepts 0–20 kg for assessment. Start requires more than 0 kg and no more than 9 kg.
- Custom simulation settings are unheated or 25–90 °C, 1–3,600 seconds of wash, 1–120 RPM wash agitation, 0–5 rinses, 1–1,200 RPM spin, and 1–3,600 seconds of spin. The existing load categories recommend 35%, 50%, or 65% fill. Manual fill is bounded to 20–65%, above or at the simulated wash safety floor and below the overflow threshold. The accepted target applies to the wash and all rinses. These values are software simulation bounds. Real equipment limits require separate validation.
- The kiosk uses backend limits for editing hints. It distinguishes simulated readings, configured targets, and the automatic recommendation. Configuration changes are blocked during a cycle. An accepted Start freezes the program, confirmed load, manual or automatic mode, and resolved fill target. The existing v1 history record retains the program settings. The new additive, versioned table stores the water configuration atomically with the history record. An isolated rollback smoke test confirmed the previous backend can read core terminal history and preserves the custom water metadata for the new backend.
- Backend integration tests with temporary SQLite reported 58 passed and 1 warning in 7.56 seconds. Full backend regression reported 698 passed and 1 warning in 17.96 seconds. The suite covers bounds, invalid input, empty and overloaded loads, independent lock, safe completion, Pause/Resume, Cancel, and reopened history. The existing Starlette and pytest-asyncio deprecation notices remain.
- All 17 frontend tests passed. TypeScript and ESLint passed, and the final isolated Vite build for `/touchscreen/` took 1.68 seconds. At 1024×600, Chromium touch emulation verified editing and invalid input, separate Start confirmation, distinct live readings and targets, Pause/Resume, safe completion, and history. Verified screens fit the viewport with visible input and button targets of at least 44×44 CSS pixels.
- The thermal model omits inlet-water mixing. A simulated sensor can retain temperature across a drain and refill. Custom Wash uses a shared wash and rinse fill target. The previous interface displays core history without the new water metadata. Physical touch acceptance and deployment are pending separate owner approval.


### Phase 02.13 Final Engineering Review

- Reproduced a Start confirmation that silently adopted another client's load change. Confirmation now retains the reviewed settings and requires a new review after a command or runtime generation change. Polling ticks do not invalidate the review. The runtime rejects a Start request sent with a superseded revision. A read of event history could also straddle the first custom transaction and omit its water metadata. Events and the metadata now come from the same SQLite query, covered by a controlled concurrent-write regression.
- Minimum and maximum configurations completed on temporary SQLite, including the combined 9 kg, 90 °C, 65% fill, 3,600-second wash and spin, 120 RPM agitation, 1,200 RPM spin and five rinses. The backend's active-cycle deadline for this combination is 8,069 simulated seconds. It is computed from bounded program settings and actuator and cooling allowances. The estimated countdown is computed separately, and pause, safe stopping and cancellation retain their existing accounting and interlocks.
- The 20% manual target was verified with a 9 kg heated simulation. It meets the existing agitation and heating floors. Conditions above the existing 80% overflow threshold, lost virtual lock, unavailable flow, heat and motion all shut off incompatible outputs and persist the original fault. The three presets and disabled AI, wardrobe and voice controls are preserved.
- Disposable SQLite rehearsal started the e392096 backend, seeded preset history, initialized the additive schema with this release, and rolled back to e392096. Legacy completed history remained readable and unfinished custom history was reconciled as interrupted without a fabricated completion time or a resumed cycle. Reopening with the new release restored the custom metadata. SQLite integrity and foreign keys passed throughout.
- Final isolated backend runs reported 74 targeted tests in 19.41 seconds and 714 full regression tests in 25.81 seconds, each with one existing warning. All 18 frontend tests, TypeScript and ESLint passed. The isolated Vite production build took 1.72 seconds. At 1024×600, Chromium touch emulation verified validation, a superseded Start confirmation, a fresh confirmation, the Cancel dialog, pause/resume, normal completion and history. Checked controls were at least 44×44 CSS pixels without viewport overflow.
- Thermal mixing during inlet fill remains unmodeled. Wash and rinses share one fill target. All parameter and timing limits are simulation-only. Physical touchscreen acceptance remains part of a separately approved deployment.

## Historical Next Target - Before Live Acceptance

Obtain separate approval to deploy the combined measured-versus-target and Custom Wash release. Use the prepared release and e392096 rollback pair, make a fresh offline SQLite backup, then perform the documented backend and kiosk acceptance checks. The live deployment remains at `e392096751a568b93c1e7a1adf103b20e432833b`.

## Phase 02.13 Live Acceptance and NVMe Migration

### 2026-11-29 Engineering Verification

- Migrated Raspberry Pi OS and Smart Wash Pro from
  the original 64GB microSD to KIOXIA 256GB NVMe SSD.
- Successfully verified NVMe root and boot partitions.
- EEPROM boot order configured to 0xf416.
- Original microSD preserved as a recovery backup.
- NVMe root filesystem: 234 GiB.
- Available storage at verification: 215 GiB.
- Backend and touchscreen kiosk automatically start
  after reboot.
- Backend remains bound to 127.0.0.1:8080.
- SQLite integrity check returned ok.
- Persistence health reported zero failed writes,
  dropped events and unconfirmed terminal outcomes.
- Backend regression: 714 passed, 1 existing warning.
- Backend tests used an isolated temporary SQLite database.
- Frontend regression: 18 passed, zero failures.
- Application and Vite TypeScript checks passed.
- ESLint passed.
- Basic physical touchscreen acceptance: 8/8 passed.
- Custom Wash physical touchscreen acceptance: 16/16 passed.
- Verified custom program configuration, load confirmation,
  measured and target values, pause/resume, cycle completion,
  virtual door release and persisted custom water metadata.
- Restored the live repository to the main branch at
  4aa38ca184d4a2410a3516e6aefa8d10f78b1961.
- Preserved all previous deployment worktrees.
- Backend and kiosk services remained active.

### Remaining Limitations

- All machine-control verification is simulation-only.
- Physical washing machine hardware remains disconnected.
- AI, camera, voice and automatic dosing are not implemented.
- Existing dependency deprecation warnings remain.
- Exact deployed frontend build provenance has not been
  independently verified against the source revision.
- A verified external backup was required at this migration checkpoint. Its later verification is recorded below.

## Phase 02 Closure Review

### Completed Acceptance

- Application implementation remains deployed at `4aa38ca184d4a2410a3516e6aefa8d10f78b1961`. Previous physical touchscreen checks passed 24/24 (8 basic and 16 Custom Wash). At final closure review, backend regression on disposable SQLite passed 740 tests with one existing warning, including 26 backup tests. The retention and failure subset passed 6 tests on disposable fixtures. Frontend passed 18 tests, TypeScript and ESLint passed, and systemd templates validated on version 257.
- A controlled Quick Cold write persisted engineering session `f0173fa7-ce1c-40f4-87ba-aeb3dbf97ec4`, now completed with 23 applied events. SQLite holds 7 sessions, 257 events and 2 custom-wash records. Integrity and foreign keys passed. The worker reported `database_available=true` after the write with all queues and failure counters at zero. After a later reboot the flag returned to its unset value until another write, while SQLite health remained connected.
- The Pi booted from NVMe with the optional card absent; normal backend and kiosk startup was verified. The one missing-card service test stopped on the five-second UUID device dependency timeout before engine start. The protected NVMe fallback directory stayed empty and non-writable. After reinsertion, systemd mounted the original `BRAVION_BACKUP` card automatically. See [optional-mount evidence](BRAVION_OPTIONAL_MOUNT_ACCEPTANCE.md).
- Production manual daily, weekly and release backups were restored in isolation, including Git bundles, live touchscreen assets, source, configuration and rollback artifacts. The isolated restored backend passed 15 tests with one existing warning. The later manual daily recovery backup independently passed journal, manifest, SQLite and ownership checks and contains the engineering session. Earlier backup manifests and the Pi and Windows recovery image hashes still match.
- Persistent timers are enabled for daily 03:00 and Friday 04:00 `Asia/Dhaka`. Installation and calendar mapping passed. The verified manual recovery run is separate from scheduled acceptance.
- The registry engine passed 39 backup tests, including an 18-test protection and retention subset, and the complete isolated backend suite passed 753 tests with one existing warning. The three approved checkpoints were then protected in production under the shared backup lock. Registry permissions and hashes and read-only dry-run previews passed. The installed unit remains dry-run and no production job was started for this deployment. See the [registry deployment and rollback evidence](BRAVION_BACKUP_ENGINE.md#protected-checkpoint-registry).

### Pending Sign-off and Risks

- Verify the first genuine scheduled daily and weekly invocations using timer, journal and published snapshot evidence. Leave retention in dry-run. The protected registry is deployed and excludes the three engineering checkpoints from the existing 30-day daily and 56-day weekly policy. Review genuine scheduled dry-run evidence and the exact remaining candidates before requesting approval to enable deletion.
- The original OS image was verified for compressed checksum, decompressed byte count and source hash, MBR layout and independent Windows copy. No restoration to a physical card or boot of a reimaged card was tested. Test that only with a separately approved spare destination and explicit device identity checks.
- The external copy covers the earlier verified Phase 02 and OS-image checkpoints. Refresh the external release backup after the reviewed closure commit. SD capacity and errors require monitoring. Production build bytes match the archived release and live service, but source rebuild reproducibility is not an acceptance claim. Dependency warnings and simulation-only hardware limits remain.
- The card-absent boot log also contained unrelated wireless, udev and netplan file-permission warnings. No failed systemd units or application health failures were recorded. Review host warning remediation separately from this checkpoint.
- Phase 02 is ready for owner review, with scheduled execution, final Git checkpoint and external refresh still open. It is not signed off as closed.

### Proposed Git and External Backup Checkpoint

1. After reviewing scheduled execution evidence, obtain approval to stage only the four edited project documents, five BRAVION acceptance/runbook documents, backup engine and automated tests (with the reviewed registry candidate), and the three reviewed unit templates. The proposed set remains 14 paths. Review `git diff --cached --check` and the staged files, excluding private settings, the runtime registry and its draft, databases, archives, generated builds, runtime logs and owner-terminal helpers. Proposed commit subject: `Add BRAVION backup automation and Phase 02 acceptance evidence`.
2. Create one separately approved final release checkpoint tied to the resulting commit. Verify its manifest, SQLite records, Git recovery, source and production build in isolation. Copy that checkpoint to an owner-approved independent Windows destination and compare every SHA-256. Keep the existing verified external backups. Request separate approval before pushing to GitHub.

### First Scheduled Daily Backup

- The first genuine scheduled daily backup ran at 2026-11-30 03:00:18 Asia/Dhaka (`daily-20261129T210018Z-f4587dcf4628468f8e262afc21653272`). Manifest, payload, snapshot integrity, foreign keys, the 7/257/2 rows, private permissions and all three protected checkpoints verified. Retention reported dry-run with no candidates. The first scheduled weekly run remains pending for 2026-12-04 04:00 Asia/Dhaka.

## BRAVION Touchscreen Shutdown Feature

### Design and Hardening

- The kiosk authenticates shutdown requests with a root-provisioned HMAC key delivered by `LoadCredential`. The launcher enrolls one kiosk tab over Chromium's anonymous DevTools pipe and injects short-lived, endpoint- and boot-bound proofs. No credential appears in a URL, command line, browser storage or log. Action proofs are claimed once, so a used proof is rejected even after a backend restart.
- The backend takes the simulation reservation and the shared backup lock, then hands the verified lock to a fixed root helper through `smart-wash-pro-poweroff.service`, which Polkit allows only for the backend unit. The helper creates a boot-local inhibit, rechecks the live backend through a pidfd, syncs, and queues poweroff only after a fresh safe response. The simulator and backup engine honor the inhibit independently of the backend process.
- The backup engine change (`9d70b39d…`) adds only the poweroff-inhibit check to the shared lock and preserves registry enforcement and dry-run retention.

### Kiosk Startup Investigation

- The first production deployment rolled back because the kiosk session exited before authenticated readiness. Disposable PTY fixtures reproduced the cause: `Type=exec` combined with the inherited `ExecStartPost` VT switch and `TTYVHangup` killed the main process (exec-post 0/4 completed; simple-pre 4/4).
- The corrected drop-in uses `Type=simple`, `ExecStartPre=+/usr/bin/chvt 2` and an empty `ExecStartPost`, and inherits the Phase 02 TTY protections.
- A single watchdog-protected live tty2 diagnostic with a synthetic server and credential observed seat, DRM, Wayland, the DevTools pipe and tab enrollment, with first authenticated readiness at 1,454 ms. The second authenticated response is inferred from the wait-loop exit rather than directly observed. The run ended in a harness teardown timeout: `dbus-run-session` exits on SIGTERM without forwarding it, and the probe's pipe close then blocked. The probe teardown was corrected and verified in isolated fixtures, and the original kiosk was restored automatically.

### Production Deployment

- Release candidate RC-YRBc3g changed only the kiosk drop-in relative to the reviewed PIDFD candidate.
- Deployment attempt 1 passed archive validation, the SQLite checks, the guardian flock, the PIDFD Polkit checks (1 allowed, 4 denied) and the kiosk access probe (200, and 403 for an ordinary request). It then rolled back automatically at the final browser verifier with `AssertionError: 0`. Chromium rewrites its process title into one space-joined `/proc/<pid>/cmdline` field, so the exact NUL-separated token search found no browser.
- Revision r2 corrected only that verifier. It tokenizes rewritten titles and independently requires:
  - the `/usr/lib/chromium/chromium` executable;
  - a `/usr/bin/python3*` launcher parent inside the kiosk cgroup;
  - fd 3/4 anonymous pipe peers held by the launcher.

  All previous assertions are retained.
- r2 (helper `720f1d96…`, payload `ce4ef75f…`, unchanged from attempt 1) deployed on 2026-11-30 at 01:53 UTC. It verified browser PID 95826, enrolled by launcher PID 95825.

### Verification and Acceptance

- The backend regression passed 801 tests with one existing warning. The shutdown, handoff and backup targeted suite passed 87 tests. Frontend checks passed: 18 Node tests, TypeScript, ESLint, an isolated Vite build byte-identical to the payload build, and Chromium UI acceptance. The deployment helper suite passed 74 tests. systemd 257 `verify` passed. The 42-file pre-deployment baseline (37 backend Python files, 4 build files, 1 backup engine) matched 42/42.
- The final production preflight passed 52/52. Independent post-deployment verification confirmed the application and system file checksums, the effective lifecycle, credential metadata, the idle simulator, drained persistence, the backup mount, the registry, dry-run retention and complete maintenance cleanup.
- Physical acceptance:
  - pre snapshot 20/20;
  - touchscreen Cancel sent no action request;
  - the confirmed touchscreen shutdown produced exactly one `POST /api/v1/system/shutdown` (HTTP 202) and one poweroff handoff, with no handoff failure and no backup job;
  - after power-on, post-boot acceptance passed 22/22 on new boot `7e37a239-0d85-4528-aa83-4e0a3c031cf3`, with no stale inhibit, healthy backend and kiosk, kiosk authenticated readiness 1.9 s after kiosk start, SQLite integrity with history preserved (7/257/2), card, registry, dry-run and active timers.
- Limitations:
  - The journal is volatile. The shutdown sequence after sshd stopped is not in the evidence, and the final hardware halt was confirmed by owner observation.
  - The Pi 5 RTC has no backup battery. The clock was about 4 minutes stale until NTP synchronization, so offline boots run on a stale clock.
  - Production remains simulation-only.
- See [BRAVION_TOUCHSCREEN_SHUTDOWN.md](BRAVION_TOUCHSCREEN_SHUTDOWN.md) and [BRAVION_SHUTDOWN_ACCEPTANCE.md](BRAVION_SHUTDOWN_ACCEPTANCE.md). Private evidence remains outside Git.

## Upcoming Phase 03 - ESP32 and Sensor Integration

Begin with isolated low-voltage bench testing,
sensor calibration and communication design.
This requires Phase 02 sign-off, final verified recovery checkpoint,
an agreed ESP32 and sensor bench test checklist, and explicit owner approval.
Preserve original factory safety mechanisms.
No physical washing machine actuator control
without separate engineering verification and approval.

## Phase 03.1 - A2 build-only acceptance

On 2026-11-30, the ESP32-S3 smoke and N8R8 firmware builds passed with native exit codes `0`. Offline image inspection, partition parsing, SHA-256 and ELF checks passed for both profiles. The bench firmware reports physical flash capacity separately from the image setting. A3 is ready for supervised Windows USB enumeration and A4 remains subject to separate owner approval. See the [A2 build record](PHASE_03_1_CHECKPOINT_A2.md) and the [A3 and A4 runbook](PHASE_03_1_CHECKPOINT_A3_A4.md).

## Phase 03.1 - A3 Windows USB enumeration

On 2026-11-30, the owner attached the ESP32-S3 board through its UART connector. Windows initially reported Code `28` for the CP2102N bridge `10c4:ea60`. The owner installed the signed Silicon Labs VCP driver `11.6.0.420` as `oem69.inf`. A3 then passed with the same bridge on `COM6`, status `OK`, problem code `0`, and an unchanged `COM1`. The installed package matched the verified files, and all eight accepted A2 firmware sizes and SHA-256 digests matched. A4 awaits separate owner approval. See the [A3 and A4 runbook](PHASE_03_1_CHECKPOINT_A3_A4.md).

## Phase 03.1 - A4 non-writing chip identification

On 2026-11-30, the approved ROM-only chip ID, flash ID and selected eFuse summary each exited 0 on COM6, with an RTS hard reset reported after each. A4 passed. The board reported ESP32-S3 QFN56 revision v0.2, 8 MiB Quad SPI flash and 8 MiB AP_3v3 PSRAM capability metadata, consistent with the ESP32-S3-WROOM-1-N8R8 marking. Secure Boot, Flash Encryption and Secure Download were disabled. All eight A2 artifact hashes matched before and after. Runtime PSRAM testing and the first write await separate approval. See the [A4 results](PHASE_03_1_CHECKPOINT_A3_A4.md) and [first flash procedure](PHASE_03_1_FIRST_FIRMWARE_FLASH.md).

## Phase 03.1 - First N8R8 bench flash and runtime acceptance

On 2026-11-30, the owner confirmed UART-only isolation and approved the first flash. The full 8,388,608-byte original flash was acquired ROM-only and matched the chip digest. The private local and new J: copies matched SHA-256 before writing and after runtime acceptance. The three accepted N8R8 regions were programmed once at 115200 baud and independently verified. One normal boot reported ESP32-S3 v0.2, 8 MiB physical flash, and 8 MiB Octal PSRAM at 40 MHz. The startup SRAM memory test and 12 consecutive five-second heartbeats passed with no faults in the observed window. All eight A2 artifact hashes matched. See the [first flash and runtime acceptance record](PHASE_03_1_FIRST_FIRMWARE_FLASH.md).

## Phase 03.1 - Owner acceptance and release preservation

The owner accepted BRAVION 0.1.0-bench on ESP32-S3 revision v0.2. Physical flash was 8,388,608 bytes. Octal PSRAM initialized at 40 MHz with 8,388,608 bytes and passed the ESP-IDF startup SRAM test. Region verification was 3/3, accepted artifact integrity 8/8, and the 56.17-second capture observed 12 consecutive version-1 heartbeats, sequences 0–11 at 4,999–5,000 ms, with no unexpected reset or panic. Both private original-flash copies still match the recorded SHA-256. The 23-payload release ZIP was verified locally and on J:. See the [release record](PHASE_03_1_FIRST_FIRMWARE_FLASH.md#preserved-firmware-release).

## Phase 03.2 - UART bench preparation

The Windows screen found no serial monitor or flashing task. The read-only Pi baseline found no attached CP2102N, an available cp210x module, dialout membership, no competing serial tool, and healthy production services in simulation mode with hardware disconnected. The standalone UART reader and preflight script were staged outside the production worktree. Fourteen offline tests passed on Windows and on the Pi. The Pi UART remained unopened. The Pi and GitHub main commit is 46658c9, and the Windows workspace has no Git metadata. See the [UART acceptance plan](PHASE_03_2_UART_BENCH.md) and [source synchronization plan](PHASE_03_SOURCE_SYNC_PLAN.md).

## Phase 03.2 - Pi post-connection USB acceptance

On 2026-11-30, the owner transferred the isolated ESP32-S3 from Windows to the Pi. Read-only enumeration added one CP2102N 10c4:ea60 and removed no baseline entry. The kernel bound cp210x and assigned /dev/ttyUSB0 with mode 0660 and ownership root:dialout. The stable by-id link resolved correctly and admin had effective read and write permissions. A corrected fuser probe found no holder visible to admin, and the competing serial services were inactive or unavailable. Backend and kiosk remained healthy in simulation with hardware_connected=false. The staged reader and tests retained their hashes and all 14 tests passed again on the Pi and Windows. UART open remains gated by separate owner approval. See the [UART runbook](PHASE_03_2_UART_BENCH.md).

## Phase 03.2 - Passive live UART acceptance

On 2026-11-30, the approved isolated Pi reader opened the verified CP2102N by-id link read-only at 115200 8N1 with flow control disabled and exclusive access requested. The first 12 version-1 frames were sequences 133–144 at 5,000 ms device intervals. The full passive capture observed 96 consecutive frames with no unexpected reset, panic, brownout or watchdog signature. The reader and test hashes matched and 14/14 offline tests passed. The owner-assisted RESET hold and USB reconnect had no observed transition before the reader closed, so the live fault gates remain pending. The process exited cleanly, SQLite stayed connected, and latest daily, weekly and release backup payloads verified. Backend and kiosk remained active with mode=simulation and hardware_connected=false. See the [live UART record](PHASE_03_2_UART_BENCH.md#passive-live-uart-result).

## Phase 03.2 - Controlled live fault observation

The separate owner-approved capture verified the same bridge identity, kernel exclusive access, the staged file hashes and 14/14 offline tests. The configured stale timeout was 15 seconds. After the RESET/EN hold instruction, the capture showed continuous heartbeats and retained USB presence, with no observed stale or reset event. The 87-frame capture ended cleanly with live fault acceptance pending. RESET release and USB detach/reconnect instructions were held at the unfulfilled stale gate. Production services, SQLite, simulation status and existing backup payload checks passed. See the [controlled fault observation record](PHASE_03_2_UART_BENCH.md#controlled-live-fault-observation).

## Phase 03.2 - Controlled live fault acceptance

On 2026-11-30, the owner-assisted live UART test passed all four gates in a fresh isolated session. Holding RESET/EN caused a stale event at 15.017 s after the last frame while USB remained attached. RESET release produced a normal SPI flash boot, BRAVION 0.1.0-bench startup, sequence reset and automatic online recovery. The subsequent USB detach produced offline state, and reattaching the same bridge restored the exclusive read-only port and online state automatically. Both recoveries produced 12 consecutive version-1 frames. Staged file hashes and 14/14 offline tests passed. The reader closed with exit 0, and production health and published backup checks passed with simulation mode and hardware_connected=false. See the [controlled live fault acceptance record](PHASE_03_2_UART_BENCH.md#controlled-live-fault-acceptance).

## Phase 03.2 - Final owner acceptance

The owner accepted the 96-frame passive capture, 14/14 offline regression and 4/4 live fault checks. Observed stale latency was 15.017 s after the last frame, and restart recovery was 1.055 s after the ROM boot log. USB port reconnection took 0.511 s and heartbeat online recovery took 0.530 s after sysfs presence. Each recovery yielded 12 consecutive valid heartbeats. Production remained healthy, in simulation mode, with `hardware_connected=false`. See the [final UART acceptance documentation](PHASE_03_2_UART_BENCH.md).

The Phase 03.2 ZIP and its unique J: copy each verified 22 payloads against the package manifest. Both earlier Phase 03.1 release copies and both private factory images retained their recorded hashes.

## Phase 03.3 - Controlled upgrade preparation

The Phase 03.3 v2 build-only checkpoint was owner accepted. Both copies of each prior release and the private factory images were reverified. The current v2 candidate matched all seven artifact and 13 source hashes. Windows and Pi passed all 31 offline tests. Read-only Pi and Windows transfer checks passed. The current v1 flash snapshot, controlled v2 write, Windows first boot and rollback procedures are prepared for separate execution approval. See the [upgrade runbook](PHASE_03_3_UPGRADE_PREPARATION.md).

The separately connected Pi camera enumerated as CSI `imx708_wide` with the Sony IMX708 driver. Camera enumeration, USB coexistence and production health checks passed. A one-frame capture procedure is prepared for separate approval. See the [camera acceptance procedure](PI_CAMERA_BENCH_ACCEPTANCE.md).

## Camera still and Phase 03.3 read-only transfer

On 2026-12-01, the owner confirmed Camera Module 3 Wide retail label RBD-2956 from the packaging and PCB. The approved single 4608 × 2592 JPEG passed integrity checks and was copied privately to Windows. Metadata recorded autofocus idle and auto-exposure searching. Visual quality and convergence remain unverified. The capture process closed and backend and kiosk health checks passed. See the [camera bench record](PI_CAMERA_BENCH_ACCEPTANCE.md).

The Pi serial reader was closed and the owner transferred the ESP32 through its UART Micro-USB cable. Windows read-only enumeration matched CP2102N 10c4:ea60 on COM6 with PnP OK, problem code 0 and the accepted signed driver. COM1 remained healthy. The Pi showed the expected USB removal and retained the CSI camera, kiosk and simulation-only production state. The accepted v2 hashes and both preserved rollback releases and factory image copies matched. The current firmware snapshot and upgrade write remain pending approval. See the [Windows transfer record](PHASE_03_3_UPGRADE_PREPARATION.md#read-only-windows-transfer-acceptance-2026-12-01).

## Phase 03.3 - Upgrade stopped at v1 backup digest gate

On 2026-12-01, the owner confirmed UART-only isolation. Flash ID and security matched A4, all three installed v1 regions verified, and a ROM-only read produced a private 8,388,608-byte snapshot with host SHA-256 `e1599f513164969b01bb63c8299cacb13fa37244935f9278db61591263a4055b`. A separate chip-side digest command exited 2 without recording a comparison. The session stopped before creating the J: snapshot copy, writing v2 or starting runtime capture. Preserve the local snapshot. The updated runbook records the likely baud transition issue and the separately authorized recovery gate. See the [upgrade stop record](PHASE_03_3_UPGRADE_PREPARATION.md#first-execution-stopped-at-independent-chip-digest).

## Phase 03.3 - Read-only v1 rollback verification accepted

The approved fresh ROM session at 115200 compared all 8,388,608 bytes of the existing snapshot by MD5, with a match and exit 0. The create-new private J: copy matched the preserved local SHA-256. One reset returned the board to normal `0.1.0-bench` and v1 sequence 0, and the serial session closed. The v2 write awaits separate approval. See the [resumed verification record](PHASE_03_3_UPGRADE_PREPARATION.md#resumed-read-only-backup-verification-passed).

## Phase 03.3 - Windows v2 runtime acceptance

The owner approved the isolated N8R8 upgrade and confirmed physical isolation again. Both rollback copies, both factory backups and seven v2 artifacts reverified before the write. The controlled ROM-only write and independent 3/3 region verification each exited 0. Normal boot started `0.2.0-bench`, with 8 MiB physical flash confirmed in ROM and 8 MiB Octal PSRAM initialized at 40 MHz with the startup memory test passing. The accepted decoder validated 12 consecutive CRC-correct protocol-2 frames, sequences 0–11, at 4,995–5,000 ms ESP32 intervals. Each disconnected sensor reported availability `N`. Capture recorded zero rejected frames or faults. COM6 closed, all seven artifact hashes matched again and production stayed healthy in simulation. See the [Windows v2 runtime acceptance](PHASE_03_3_UPGRADE_PREPARATION.md#windows-v2-runtime-acceptance).

## Phase 03.3 - Windows release and Pi transfer readiness

On 2026-12-01, the owner accepted the Windows v2 runtime checkpoint. The release ZIP and unique J: copy verified 43/43 payload checksums. Earlier releases, both original factory images and both full v1 rollback snapshots matched their recorded hashes.

Windows COM6 closure, no visible competing process, the CP2102N baseline and seven accepted artifact hashes were rechecked. The Pi baseline found no CP210x bridge, ttyUSB node or active bench reader, with the CSI camera and simulation-only production healthy. The private Pi stage verified 19/19 checksums. All 31 offline tests, four shared golden vectors and synthetic bench-runner acceptance paths passed. The live observer and 100-frame and fault procedures are prepared. Read-only USB verification is pending owner transfer, and UART open requires separate approval. See the [Pi v2 acceptance runbook](PHASE_03_3_PI_V2_ACCEPTANCE.md).

## Phase 03.3 - Pi v2 read-only post-connection acceptance

The owner completed the UART cable transfer. Windows showed CP2102N removal and healthy COM1. The Pi added CP2102N 10c4:ea60 on bus port 1-2, bound cp210x and matched the expected stable by-id tag on /dev/ttyUSB0 with root:dialout 0660 permissions. No holder was visible to admin. All 19 staged checksums, 31 offline tests and four golden vectors passed again. The CSI camera and simulation-only production remained healthy with hardware_connected=false. UART stayed closed. See the [post-connection and live procedure](PHASE_03_3_PI_V2_ACCEPTANCE.md#verified-post-connection-results).

## Phase 03.3 - Live Pi v2 telemetry acceptance

On 2026-12-01, the unmodified staged runner passed all four live gates on the Pi in run 3. It held exclusive, read-only access at 115200 8N1 and wrote no UART bytes.

| Gate | Result |
|---|---|
| Passive | At least 100 consecutive CRC-valid frames. Earlier runs added 300 and 100 more. |
| RESET stale | Detected 15.03 s after the last frame, with USB present and current telemetry invalidated. |
| Restart recovery | Normal ROM boot, new session at sequence 0. First valid frame 1.037 s after the ROM boot record, then 12 recovered frames. |
| USB disconnect and reconnect | The reader went offline 200.5 ms before the sampled USB removal. The same tag returned. Port reopened 35.8 ms after USB presence, and the first valid frame arrived 272.5 ms after it, in a new session. 12 recovered frames followed. |

Two runs ended before completing:

- **Run 1** timed out before the USB step.
- **Run 2** was stopped by the runner's phase guard after an operator quoting error.

Both were retained as evidence. Both were retried without separate owner review. Future unexpected failures require review before any retry.

After a clean Ctrl-C close:

- 19/19 staged checksums, 31/31 offline tests and 4/4 golden vectors passed.
- Production stayed healthy and simulation-only.
- SQLite integrity passed with 7 sessions, 257 events and 2 custom-wash records.
- The backups were healthy, and the camera still enumerated as `imx708_wide`.

The owner accepted the result. Release `bravion-pi-v2-telemetry-phase03.3-20261201T190136Z` verified 59/59 payloads locally and on J:. See the [live acceptance results](PHASE_03_3_PI_V2_ACCEPTANCE.md#live-acceptance-results-2026-12-01-utc).

## Phase 03.4 - HX711 and load-cell planning

The bench plan has been prepared, and nothing is connected. See the [Phase 03.4 plan](PHASE_03_4_HX711_LOAD_CELL_PLAN.md).
