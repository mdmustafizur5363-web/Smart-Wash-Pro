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

## Next Target

Approve the staged Phase 02.9 checkpoint. Earlier GitHub pushes remain pending. Phase 02.10 covers washing session persistence, transaction safety, and interrupted-session recovery.
