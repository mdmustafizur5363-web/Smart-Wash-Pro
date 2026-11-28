"""Opt-in, tick-indexed faults for in-process washer simulations."""

from dataclasses import dataclass
from enum import StrEnum

from backend.app.machine.sensors import FeedbackMode, SensorChannel, SensorReadings


class VirtualResource(StrEnum):
    FLOW = "flow"
    HEAT = "heat"
    MOTION = "motion"


def _validate_interval(at_tick: int, duration_ticks: int | None) -> None:
    if type(at_tick) is not int or at_tick < 1:
        raise ValueError("at_tick must be a positive integer")
    if duration_ticks is not None and (type(duration_ticks) is not int or duration_ticks < 1):
        raise ValueError("duration_ticks must be a positive integer or None")


@dataclass(frozen=True, slots=True)
class SensorFaultEvent:
    at_tick: int
    channel: SensorChannel
    mode: FeedbackMode
    duration_ticks: int | None = None
    value: float | int | bool | None = None

    def __post_init__(self) -> None:
        _validate_interval(self.at_tick, self.duration_ticks)
        if not isinstance(self.channel, SensorChannel) or not isinstance(self.mode, FeedbackMode):
            raise ValueError("A sensor event requires a typed channel and feedback mode")
        if self.value is not None:
            if self.mode != FeedbackMode.LIVE:
                raise ValueError("A value override requires live feedback")
            SensorReadings(**{self.channel.value: self.value})


@dataclass(frozen=True, slots=True)
class ResourceFaultEvent:
    at_tick: int
    resource: VirtualResource
    duration_ticks: int | None = None
    available: bool = False

    def __post_init__(self) -> None:
        _validate_interval(self.at_tick, self.duration_ticks)
        if not isinstance(self.resource, VirtualResource) or type(self.available) is not bool:
            raise ValueError("A resource event requires a typed resource and boolean availability")


@dataclass(frozen=True, slots=True)
class FaultEffects:
    modes: tuple[tuple[SensorChannel, FeedbackMode], ...] = ()
    overrides: tuple[tuple[SensorChannel, float | int | bool], ...] = ()
    blocked_resources: frozenset[VirtualResource] = frozenset()


@dataclass(frozen=True, slots=True)
class FaultScenario:
    """Resolve immutable events. A later active event takes precedence for its target."""

    events: tuple[SensorFaultEvent | ResourceFaultEvent, ...]

    def __post_init__(self) -> None:
        if type(self.events) is not tuple:
            raise ValueError("events must be an immutable tuple")
        keys = set()
        for event in self.events:
            if type(event) is SensorFaultEvent:
                key = (event.at_tick, event.channel)
            elif type(event) is ResourceFaultEvent:
                key = (event.at_tick, event.resource)
            else:
                raise ValueError("Unsupported simulation fault event")
            if key in keys:
                raise ValueError("Only one event may target a channel or resource at a tick")
            keys.add(key)
        object.__setattr__(self, "events", tuple(sorted(self.events, key=lambda event: event.at_tick)))

    def effects_at(self, tick: int) -> FaultEffects:
        sensors: dict[SensorChannel, SensorFaultEvent] = {}
        resources: dict[VirtualResource, bool] = {}
        for event in self.events:
            if event.at_tick > tick:
                break
            if event.duration_ticks is not None and tick >= event.at_tick + event.duration_ticks:
                continue
            if type(event) is SensorFaultEvent:
                sensors[event.channel] = event
            else:
                resources[event.resource] = event.available
        return FaultEffects(
            modes=tuple(
                (channel, event.mode) for channel, event in sensors.items()
                if event.mode != FeedbackMode.LIVE
            ),
            overrides=tuple(
                (channel, event.value) for channel, event in sensors.items() if event.value is not None
            ),
            blocked_resources=frozenset(resource for resource, available in resources.items() if not available),
        )
