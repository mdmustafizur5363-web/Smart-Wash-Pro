from dataclasses import dataclass, replace
from enum import StrEnum


@dataclass(frozen=True, slots=True)
class SensorReadings:
    weight_kg: float = 0.0
    water_temperature_c: float = 25.0
    water_level_percent: float = 0.0
    spin_speed_rpm: int = 0
    turbidity_value: float = 0.0
    door_closed: bool = False
    leakage_detected: bool = False
    door_locked: bool = False

    def __post_init__(self):
        limits = {
            "weight_kg": (0.0, 20.0),
            "water_temperature_c": (0.0, 100.0),
            "water_level_percent": (0.0, 100.0),
            "spin_speed_rpm": (0, 2000),
            "turbidity_value": (0.0, 1.0),
        }

        for name, (minimum, maximum) in limits.items():
            value = getattr(self, name)

            if type(value) not in (int, float):
                raise ValueError(
                    f"{name} must be numeric"
                )

            if not minimum <= value <= maximum:
                raise ValueError(
                    f"{name} must be between "
                    f"{minimum} and {maximum}"
                )

        if type(self.spin_speed_rpm) is not int:
            raise ValueError(
                "spin_speed_rpm must be an integer"
            )

        for name in ("door_closed", "leakage_detected", "door_locked"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(
                    f"{name} must be a boolean"
                )


class SensorChannel(StrEnum):
    DOOR_CLOSED = "door_closed"
    DOOR_LOCKED = "door_locked"
    LEAKAGE = "leakage_detected"
    WATER_LEVEL = "water_level_percent"
    WATER_TEMPERATURE = "water_temperature_c"
    DRUM_SPEED = "spin_speed_rpm"
    WEIGHT = "weight_kg"
    TURBIDITY = "turbidity_value"


class SensorHealth(StrEnum):
    HEALTHY = "healthy"
    MISSING = "missing"
    STALE = "stale"
    INVALID = "invalid"
    CONTRADICTORY = "contradictory"
    STUCK = "stuck"
    DISCONNECTED = "disconnected"


class FeedbackMode(StrEnum):
    LIVE = "live"
    MISSING = "missing"
    STALE = "stale"
    INVALID = "invalid"
    CONTRADICTORY = "contradictory"
    HOLD = "hold"
    DISCONNECTED = "disconnected"


MAX_SAMPLE_AGE_TICKS = 2
STUCK_RESPONSE_TICKS = 2


@dataclass(frozen=True, slots=True)
class SensorSample:
    channel: SensorChannel
    health: SensorHealth
    mode: FeedbackMode
    last_fresh_tick: int
    age_ticks: int


@dataclass(frozen=True, slots=True)
class SensorFeedback:
    """One coherent observation with quality separate from last valid values."""

    tick: int
    readings: SensorReadings
    samples: tuple[SensorSample, ...]

    def sample(self, channel: SensorChannel) -> SensorSample:
        return next(sample for sample in self.samples if sample.channel == channel)


class VirtualSensorEngine:
    def __init__(self):
        self._readings = SensorReadings()
        self._tick = 0
        self._processing_tick = False
        self._modes: dict[SensorChannel, FeedbackMode] = {}
        self._overridden: frozenset[SensorChannel] = frozenset()
        self._last_fresh_tick = dict.fromkeys(SensorChannel, 0)
        self._missed_responses: dict[SensorChannel, tuple[int, int]] = {}

    def read(self) -> SensorReadings:
        return self._readings

    @property
    def tick(self) -> int:
        return self._tick

    @property
    def feedback(self) -> SensorFeedback:
        samples = []
        for channel in SensorChannel:
            mode = self._modes.get(channel, FeedbackMode.LIVE)
            last_fresh = self._last_fresh_tick[channel]
            age = self._tick - last_fresh
            if mode in (FeedbackMode.LIVE, FeedbackMode.HOLD):
                missed = self._missed_responses.get(channel, (0, 0))[1]
                health = SensorHealth.STUCK if missed >= STUCK_RESPONSE_TICKS else SensorHealth.HEALTHY
            elif mode == FeedbackMode.STALE:
                health = SensorHealth.STALE if age > MAX_SAMPLE_AGE_TICKS else SensorHealth.HEALTHY
            else:
                health = SensorHealth(mode.value)
            samples.append(SensorSample(channel, health, mode, last_fresh, age))
        return SensorFeedback(self._tick, self._readings, tuple(samples))

    def begin_feedback_tick(
        self,
        tick: int,
        modes: tuple[tuple[SensorChannel, FeedbackMode], ...] = (),
        overrides: tuple[tuple[SensorChannel, float | int | bool], ...] = (),
    ) -> None:
        """Publish one virtual sample at the controller's next tick boundary."""
        if self._processing_tick or tick != self._tick + 1:
            raise RuntimeError("Feedback ticks must be serialized and consecutive")

        updated = self._readings
        if overrides:
            updated = replace(updated, **{channel.value: value for channel, value in overrides})
        self._readings = updated
        self._tick = tick
        self._processing_tick = True
        self._modes = dict(modes)
        self._overridden = frozenset(channel for channel, _ in overrides)
        for channel in SensorChannel:
            mode = self._modes.get(channel, FeedbackMode.LIVE)
            if mode in (FeedbackMode.LIVE, FeedbackMode.HOLD):
                self._last_fresh_tick[channel] = tick
            if mode != FeedbackMode.HOLD:
                self._missed_responses.pop(channel, None)

    def end_feedback_tick(self) -> None:
        self._processing_tick = False

    def can_advance(self, channel: SensorChannel) -> bool:
        """Whether the next modeled change can be observed on this channel."""
        return self._modes.get(channel, FeedbackMode.LIVE) == FeedbackMode.LIVE

    def can_accept_external_update(self, channel: SensorChannel) -> bool:
        return self.can_advance(channel) and channel not in self._overridden

    def operation_can_advance(
        self, channel: SensorChannel, *, available: bool, change_expected: bool,
    ) -> bool:
        """Gate native work on observable feedback and record missed held responses."""
        if not available:
            return False
        if change_expected and self._processing_tick and self._modes.get(channel) == FeedbackMode.HOLD:
            self._mark_missed_response(channel)
        return self.can_advance(channel)

    def update(self, **changes) -> SensorReadings:
        updated = replace(self._readings, **changes)
        if not self._modes and (self._processing_tick or not self._overridden):
            self._readings = updated
            return updated

        applied = {}
        for name, value in changes.items():
            channel = SensorChannel(name)
            mode = self._modes.get(channel, FeedbackMode.LIVE)
            if mode == FeedbackMode.LIVE:
                if self._processing_tick or channel not in self._overridden:
                    applied[name] = value
            elif mode == FeedbackMode.HOLD and self._processing_tick:
                if value != getattr(self._readings, name):
                    self._mark_missed_response(channel)
        if applied:
            self._readings = replace(self._readings, **applied)
        return self._readings

    def _mark_missed_response(self, channel: SensorChannel) -> None:
        last, count = self._missed_responses.get(channel, (-1, 0))
        if last == self._tick or count >= STUCK_RESPONSE_TICKS:
            return
        self._missed_responses[channel] = (self._tick, count + 1 if last == self._tick - 1 else 1)

    def reset(self) -> SensorReadings:
        defaults = SensorReadings()
        return self.update(**{channel.value: getattr(defaults, channel.value) for channel in SensorChannel})
