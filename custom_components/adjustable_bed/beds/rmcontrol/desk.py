"""The two dedicated desk controls on RMControl 21.4.1."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Final

from ...bed_traits import DeviceKind
from ...codec import richmat as codec
from ...controller_state import StateKey
from ...execution import ExecutionCapabilities
from ...state_keys import DESK_HEIGHT
from ..base import require_controller
from ..entity_specs import (
    DESK_HEIGHT_SENSOR,
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
)
from ..gmmotor.protocol import Material, desk_packet
from .current import Rmcontrol2141Controller
from .profiles import RichmatProductProfile, RichmatProductSettings
from .protocol import Notification
from .protocol_2141 import Notifications2141, action_frame

if TYPE_CHECKING:
    from bleak import BleakClient

    from ..base import BedController
    from ..builder import BuildContext
    from .current import Transport

_DESK_SETTINGS = RichmatProductSettings(
    "deviceSleepMonitoringNone",
    False,
    False,
    False,
    False,
    False,
    False,
    False,
    False,
    False,
    False,
    False,
    "deviceBedLightDisplayCirclePanchromaticGamut",
    False,
    "deviceSleepMonitoringNone",
    False,
)
_HELD = {
    "desk_up": Material("deviceFunctionItemDeskUp", 1),
    "desk_down": Material("deviceFunctionItemDeskDown", 2),
    "desk_reset": Material("deviceFunctionItemDeskReset", 0),
}
_RECALL = {
    "desk_memory_1": Material("deviceFunctionItemDeskMemory1", 4),
    "desk_memory_2": Material("deviceFunctionItemDeskMemory2", 8),
    "desk_memory_3": Material("deviceFunctionItemDeskMemory3", 16),
}
_QUERY = Material("deviceFunctionItemDeskRequestData", 0)
_UNIT = StateKey[str | None]("rmcontrol_desk_unit")
_TARGET = StateKey[float | None]("rmcontrol_desk_target_height")
_DEFAULT_BOUNDS: Final = (60.0, 125.0)
_DESK_EXECUTION = ExecutionCapabilities(hold="stream", hold_controls=frozenset(_HELD))


def _decimal(frame: bytes, index: int) -> float:
    return (100 * frame[index] + frame[index + 1]) / 10


def _height_report(frame: bytes, inch: bool, index: int) -> Notification:
    return Notification(
        "desk_height",
        {
            "inch": inch,
            "inch_height": _decimal(frame, index + 4),
            "cm_height": _decimal(frame, index + 6),
            "minimum": _decimal(frame, index),
            "maximum": _decimal(frame, index + 2),
        },
    )


class DeskNotifications(Notifications2141):
    """The dedicated desk page's two full reports and incremental height."""

    def _frame_length(self) -> int:
        header = self._buffer[1]
        if header == 0x21:
            return self._buffer[2] if self._buffer[2] >= 9 else 0
        if header == 0x90:
            return 7
        if header == 0x94:
            return 16
        if (
            self._buffer[2] != 0x20
            and len(self._buffer) == 16
            and codec.is_valid(bytes(self._buffer))
        ):
            # The common receiver dispatches an intact full report by length.
            return 16
        return super()._frame_length()

    def decode(self, frame: bytes) -> Notification | None:
        header = frame[1]
        if len(frame) == 16 and header != 0x21 and (header == 0x94 or frame[2] != 0x20):
            return _height_report(frame, frame[2] != 0, 7)
        if header == 0x90 and len(frame) == 7:
            return Notification(
                "desk_height",
                {
                    "inch": frame[3] != 0,
                    "inch_height": _decimal(frame, 4),
                    "cm_height": _decimal(frame, 4),
                },
            )
        if frame[2] == 0x20 and len(frame) >= 20 and frame[3] == 0x0F and frame[5] in (2, 3):
            return _height_report(frame, bool(frame[6] & 1), 11)
        if header == 0x21 and frame[3] == 0x0F and frame[5] in (2, 3):
            desk_code = int.from_bytes(frame[-5:-1], "big")
            if frame[4] == 1 and len(frame) >= 10:
                return Notification(
                    "desk_motor_height",
                    {
                        "height": int.from_bytes(frame[6:8], "big") / 10,
                        "desk_code": desk_code,
                    },
                )
            if frame[4] == 6 and len(frame) >= 18:
                return Notification(
                    "desk_pair_status",
                    {
                        "online": frame[-12] == 1,
                        "height": int.from_bytes(frame[-11:-9], "big") / 10,
                        "sedentary_setting": int.from_bytes(frame[-9:-7], "big"),
                        "sedentary_countdown": int.from_bytes(frame[-7:-5], "big"),
                        "desk_code": desk_code,
                    },
                )
        return None


class RmcontrolDeskController(Rmcontrol2141Controller):
    """The desk's one motor, display units and memory use their own wire fields."""

    _desk_route = True
    detected_device_kind = DeviceKind.DESK

    def __init__(
        self, ctx: BuildContext, code: str, client: BleakClient, transport: Transport
    ) -> None:
        super().__init__(ctx, RichmatProductProfile(code, (), _DESK_SETTINGS), client, transport)
        self._bounds = _DEFAULT_BOUNDS

    @property
    def _side_value(self) -> int:
        return 0

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (*_HELD, *_RECALL)

    @property
    def execution(self) -> ExecutionCapabilities:
        return _DESK_EXECUTION

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or not 0 <= duration_ms <= 60000:
            raise self.not_supported("desk control")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        if control in _HELD:
            if duration_ms < 100 and not self.leased_hold_refreshes(100):
                return
            await self._send_gesture(desk_packet(_HELD[control]), True, duration_ms)
        elif duration_ms < 3000:
            await asyncio.sleep(duration_ms / 1000)
            await self.write_command(desk_packet(_RECALL[control]))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *(
                ControllerButtonSpec(
                    key,
                    key.replace("_", " ").capitalize(),
                    lambda ctrl, key=key: ctrl.hold_control(key, 1000 if key in _HELD else 0),
                    hold=ControllerHoldSpec(key, start_delay_ms=100) if key in _HELD else None,
                )
                for key in self.held_control_options
            ),
            ControllerButtonSpec(
                "desk_refresh",
                "Refresh desk height",
                _query_desk,
                diagnostic=True,
                cancel_movement=False,
                inspection=True,
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (
            ControllerNumberSpec(
                "desk_target_height",
                "rmcontrol_desk_target_height",
                _TARGET,
                *self._bounds,
                0.1,
                _set_height,
                native_unit_of_measurement="cm",
                scheduler_resource="movement",
                assumed_state=True,
                target_identity=self._bounds,
            ),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                "desk_height_unit",
                "rmcontrol_desk_unit",
                _UNIT,
                ("cm", "inch"),
                _set_unit,
                cancel_running=False,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (DESK_HEIGHT_SENSOR,)

    def _accept_notification(self, notification: Notification) -> None:
        if notification.kind != "desk_height":
            # These auxiliary reports carry diagnostics; the desk ruler uses
            # only the full and incremental height events.
            from .controller import RmcontrolController

            RmcontrolController._accept_notification(self, notification)
            return
        values = notification.values
        inch = values["inch"] is True
        height = values["inch_height" if inch else "cm_height"]
        minimum, maximum = values.get("minimum"), values.get("maximum")
        if isinstance(minimum, float) and isinstance(maximum, float) and 0 < minimum < maximum:
            self._bounds = minimum, maximum
        if isinstance(height, float):
            self.forward_controller_state_updates(
                _UNIT("inch" if inch else "cm"),
                DESK_HEIGHT(round(height * 2.54, 2) if inch else height),
            )

    def _reset_session(self) -> None:
        super()._reset_session()
        self._bounds = _DEFAULT_BOUNDS
        self.forward_controller_state_updates(_UNIT(None), _TARGET(None), DESK_HEIGHT(None))

    def _new_notification_buffer(self) -> Notifications2141:
        return DeskNotifications()

    async def _startup_frames(self) -> AsyncIterator[bytes]:
        yield action_frame(0, 0, self._nordic, "deviceFunctionItemExitLimit")
        await asyncio.sleep(0.3)
        yield desk_packet(_QUERY)


async def _query_desk(controller: BedController) -> None:
    desk = require_controller(controller, RmcontrolDeskController)
    await desk.write_command(desk_packet(_QUERY))


async def _set_unit(controller: BedController, unit: str) -> None:
    desk = require_controller(controller, RmcontrolDeskController)
    if unit not in {"cm", "inch"}:
        raise desk.not_supported("desk height unit")
    material = Material(
        "deviceFunctionItemDeskChangeInch"
        if unit == "inch"
        else "deviceFunctionItemDeskChangeCentimetre",
        int(unit == "inch"),
    )
    with desk.sent_state(_UNIT(unit)):
        await desk.write_command(desk_packet(material))


async def _set_height(controller: BedController, height: float) -> None:
    desk = require_controller(controller, RmcontrolDeskController)

    def check_bounds() -> None:
        lower, upper = desk._bounds
        if not lower <= height <= upper:
            raise desk.not_supported("desk height")

    check_bounds()
    with desk.sent_state(_TARGET(height)):
        await desk._write_series(
            desk_packet(Material("deviceFunctionItemDeskSetHeight", 0), height=height * 10),
            1,
            before_submit=check_bounds,
        )
