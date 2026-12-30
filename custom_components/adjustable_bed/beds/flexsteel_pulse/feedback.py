"""Connection-scoped passive receiver state for Flexsteel Pulse."""

from collections.abc import Callable
from typing import Final

from ...codec import okin_flexsteel_feedback as codec
from ...codec import smartoffice_desk, smartoffice_tv
from ...controller_state import StateKey, StateUpdate
from ...profiles.flexsteel_pulse import CB24_COUNTS, Model, Wire
from ...state_keys import DESK_HEIGHT
from ..entity_specs import (
    DESK_HEIGHT_SENSOR,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
)

_DESK_STATUS: Final = StateKey[str | None]("smartoffice_desk_status")
_TV_STATUS: Final = StateKey[str | None]("smartoffice_tv_status")
_TV_MODE: Final = StateKey[str | None]("smartoffice_tv_mode")
_TV_VERTICAL: Final = StateKey[str | None]("flexsteel_tv_vertical")
_TV_HORIZONTAL: Final = StateKey[str | None]("flexsteel_tv_horizontal")
_MODEL: Final = StateKey[str | None]("flexsteel_receiver_model")
_POSITION: Final = tuple(
    StateKey[int | None](f"flexsteel_{axis}_position") for axis in ("head", "foot", "lumbar")
)
_MOVING: Final = StateKey[bool | None]("flexsteel_moving")
_MOTOR_COUNT: Final = StateKey[int | None]("flexsteel_receiver_motor_count")
_DIAGNOSTIC_GROUPS: Final = (
    "light",
    "cup_light",
    "rgb_light",
    "leg_massage",
    "heat",
    "massage",
    "sonic",
    "kneading",
)
_ON: Final = {
    name: StateKey[bool | None](f"flexsteel_{name}_active") for name in _DIAGNOSTIC_GROUPS
}
_DETAILS: Final = {
    name: StateKey[codec.Fields | None](f"flexsteel_{name}_details") for name in _DIAGNOSTIC_GROUPS
}
_READABLE_FIELDS: Final = {
    "duration",
    "remaining",
    "remaining_seconds",
    "brightness",
    "rgb",
    "intensity",
    "level",
    "head",
    "foot",
    "frequency",
    "online",
}


class ReceiverFeedback:
    def __init__(self, model: Model, publish: Callable[..., None]) -> None:
        self.model = model
        self._publish: Callable[..., None] = publish
        self.reset()

    def reset(self) -> None:
        self.desk = smartoffice_desk.DeskParser()
        self.tv = smartoffice_tv.TvParser()
        self.details: codec.Feedback = {}
        self.by_seat: dict[int, codec.Feedback] = {}
        self._last = b""
        self._last_at = 0.0
        self.star_code = False
        self.version = 0

    def _set(self, feedback: codec.Feedback) -> None:
        self.details.update(feedback)
        self._publish(*self._updates(feedback))

    def _updates(self, values: codec.Feedback) -> tuple[StateUpdate, ...]:
        updates = []
        for group, fields in values.items():
            if group not in _ON:
                continue
            on = fields.get("on")
            updates.extend(
                (
                    _ON[group](on if isinstance(on, bool) else None),
                    _DETAILS[group](
                        {k: v for k, v in fields.items() if k in _READABLE_FIELDS} or None
                    ),
                )
            )
        return tuple(updates)

    def connected(self) -> None:
        if (counts := CB24_COUNTS.get(self.model.key)) is not None:
            motors, massage = counts
            self.details["capabilities"] = {"motors": motors, "massage_count": massage}
            self._publish(_MOTOR_COUNT(motors))

    def seating(self, address: int, active: int, name: str, fields: codec.Fields) -> None:
        fields = {**fields, "online": True}
        self.by_seat.setdefault(address, {})[name] = fields
        if active == address:
            self._publish(*self._updates({name: fields}))

    def finish_seating_broadcast(self, address: int, active: int, reported: set[str]) -> None:
        for name, fields in self.by_seat.get(address, {}).items():
            if name not in reported and fields.get("online") is True:
                fields["online"] = False
                if address == active:
                    self._publish(*self._updates({name: fields}))

    def for_seat(self, address: int) -> tuple[StateUpdate, ...]:
        if self.model.key != "dot_air":
            return ()
        values = self.by_seat.get(address, {})
        groups = ("light", "cup_light", "rgb_light", "leg_massage")
        return self._updates({group: values.get(group, {}) for group in groups})

    def palliser(self, raw: bytes) -> None:
        if len(raw) >= 6 and raw[4] <= 2:
            self._set({"heat": {"on": bool(raw[4]), "level": raw[4]}})
        previous = self.details.get("rgb_light", {}).get("preset", 0)
        if (fields := codec.palliser_rgb(raw, previous)) is not None:
            self._set({"rgb_light": fields})

    def bedding(self, raw: bytes, now: float) -> None:
        duplicate = raw == self._last and now - self._last_at < 0.2
        if not duplicate:
            self._last, self._last_at = raw, now
        if self.model.wire == Wire.CB24:
            if not duplicate:
                fields = codec.cb24(raw)
                if not CB24_COUNTS[self.model.key][1]:
                    fields.pop("massage", None)
                self._set(fields)
            return
        if self.model.wire not in (Wire.CB25, Wire.F23):
            return
        self._set(
            codec.cb25(
                raw,
                model=self.model.key,
                f23=self.model.wire == Wire.F23,
                star_code=self.star_code,
                version=self.version,
                duplicate=duplicate,
            )
        )
        if self.model.key == "cb254257" and "model" in self.details:
            name = self.details["model"].get("name")
            count = self.details["model"].get("motors")
            self._publish(
                _MODEL(name if isinstance(name, str) and name else None),
                _MOTOR_COUNT(count if isinstance(count, int) else None),
            )
        if not duplicate and (positions := codec.cb25_positions(raw)) is not None:
            self.details["positions"] = {"values": positions.values, "stopped": positions.stopped}
            self._publish(
                _MOVING(not positions.stopped),
                *(key(value) for key, value in zip(_POSITION, positions.values, strict=False)),
            )

    def cb37(self, raw: bytes, capabilities: codec.Fields) -> None:
        self._set(codec.cb37_optional(raw, capabilities))

    def office(self, raw: bytes, now: float) -> None:
        if self.model.wire == Wire.DESK:
            notice = self.desk.feed(raw, now)
            if notice is None:
                return
            if notice.status is not None:
                self._publish(_DESK_STATUS(notice.status))
            if notice.height is not None:
                height = round(notice.height * 2.54, 2) if notice.unit == "inch" else notice.height
                self._publish(DESK_HEIGHT(height))
        elif (notice := self.tv.feed(raw, now)) is not None:
            horizontal = {"opening": "right", "closing": "left"}.get(notice.rotation, "stopped")
            vertical = {"opening": "up", "closing": "down"}.get(notice.tilt, "stopped")
            self._publish(
                _TV_STATUS(notice.status), _TV_HORIZONTAL(horizontal), _TV_VERTICAL(vertical)
            )
            if notice.mode is not None:
                self._publish(_TV_MODE(notice.mode))

    @property
    def sensors(self) -> tuple[ControllerStateSensorSpec, ...]:
        match self.model.wire:
            case Wire.DESK:
                return (
                    DESK_HEIGHT_SENSOR,
                    ControllerStateSensorSpec(
                        _DESK_STATUS, _DESK_STATUS, _DESK_STATUS, "mdi:information"
                    ),
                )
            case Wire.TV:
                return tuple(
                    ControllerStateSensorSpec(key, key, key, "mdi:television")
                    for key in (_TV_STATUS, _TV_MODE, _TV_VERTICAL, _TV_HORIZONTAL)
                )
            case Wire.CB24:
                return (
                    ControllerStateSensorSpec(
                        _MOTOR_COUNT, _MOTOR_COUNT, _MOTOR_COUNT, "mdi:engine"
                    ),
                )
            case Wire.CB25 | Wire.F23:
                specs = tuple(
                    ControllerStateSensorSpec(key, key, key, "mdi:arrow-expand-vertical", "%")
                    for key in _POSITION
                )
                if self.model.key == "cb254257":
                    specs += (
                        ControllerStateSensorSpec(_MODEL, _MODEL, _MODEL, "mdi:chip"),
                        ControllerStateSensorSpec(
                            _MOTOR_COUNT, _MOTOR_COUNT, _MOTOR_COUNT, "mdi:engine"
                        ),
                    )
                return specs
        return ()

    @property
    def binary_sensors(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        groups: tuple[str, ...] = ()
        if self.model.key == "dot_air":
            groups = ("light", "cup_light", "rgb_light", "leg_massage")
        elif self.model.key == "palliser":
            groups = ("heat", "rgb_light")
        elif self.model.wire == Wire.CB24:
            groups = ("light", "massage") if CB24_COUNTS[self.model.key][1] else ("light",)
        elif self.model.wire == Wire.CB37:
            groups = ("light", "massage")
        elif self.model.wire in (Wire.CB25, Wire.F23):
            groups = ("light", "massage", "sonic")
            if self.model.key == "kneading":
                groups = (*groups, "kneading")
        specs = tuple(
            ControllerStateBinarySensorSpec(
                _ON[group],
                _ON[group],
                _ON[group],
                "mdi:information",
                attribute_keys=(_DETAILS[group],),
            )
            for group in groups
        )
        if self.model.wire in (Wire.CB25, Wire.F23):
            specs += (
                ControllerStateBinarySensorSpec(_MOVING, _MOVING, _MOVING, "mdi:information"),
            )
        return specs
