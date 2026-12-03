"""Garvee's explicit CNRN profile over the Richmat app controller."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import TYPE_CHECKING, Final, cast

from homeassistant.util import dt as dt_util

from ...alarm import WEEKDAYS, AlarmCapability, AlarmRequest
from ...codec import richmat as codec
from ...command_scheduler import capture_caller_cancellation, current_command_context
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles.richmat import GARVEE
from ..cancellation import cancellable, settled
from ..entity_specs import ControllerStateSensorSpec
from ..richmat.transport import select_app_link
from . import controller as richmat_app
from . import protocol as p
from .catalog import ACTIONS
from .controller import Link, RichmatAppController
from .receive import GarveeReceiver, Value
from .requests import CLOCK_SYNC, Request

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator

GARVEE_PRODUCT: Final = "CNRN"
ALARM_ACTIONS: Final = {
    "zero_g": "cafa51",
    "anti_snore": "cafb51",
    "tv": "caf9d1",
    "lounge": "cafad1",
    "memory_1": "caf951",
    "memory_2": "caf8d1",
}
_WAKE_ACTIONS_BY_CODE: Final = {
    ACTIONS[detail]["short"]: action for action, detail in ALARM_ACTIONS.items()
}
HEAD_MASSAGE: Final = StateKey[int | None]("garvee_head_massage")
FOOT_MASSAGE: Final = StateKey[int | None]("garvee_foot_massage")
ALARM_COUNT: Final = StateKey[int | None]("garvee_alarms")
REPORTED_ALARMS: Final = StateKey[list[dict[str, Value]]]("alarms")
CLOCK_REPLY_TIMEOUT: Final = 1.0


def receiver_link(client: BleakClient) -> Link:
    """Resolve both characteristic roles before admitting any bed writes."""
    try:
        selected = select_app_link(client, GARVEE.transports)
    except ValueError as err:
        raise BedNotConnectedError("garvee_receiver_mismatch") from err
    if selected.rx is None:
        raise BedNotConnectedError("garvee_receiver_mismatch")
    return Link(client, selected.tx, selected.rx, selected.query_single)


def clock_frames(now: datetime, zone: datetime) -> tuple[bytes, bytes]:
    # The app takes the first eight padded hexadecimal digits of Unix time.
    return codec.time_sync(now, zone, build=codec.record_20_len, first_hex=True)


class GarveeController(RichmatAppController):
    """Garvee selects one product and derives the carrier from GATT traversal."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, product=GARVEE_PRODUCT)
        self.profile = GARVEE
        self._receiver = GarveeReceiver(self._accept)
        self._clock_reply = asyncio.Event()

    def _select_link(self, client: BleakClient) -> Link:
        return receiver_link(client)

    def _side(self) -> int:
        return 0

    @property
    def persisted_app_state_key(self) -> str:
        return GARVEE.key

    @property
    def _sync_clock_on_connect(self) -> bool:
        return True

    def _clock_frames(self) -> tuple[bytes, bytes]:
        return clock_frames(dt_util.now(), dt_util.now())

    async def _press_motor(self, frame: bytes, link: Link, side: int, duration_ms: int) -> None:
        interval = richmat_app.TICK
        interval_ms = round(interval * 1000)
        tick_count = duration_ms // interval_ms
        start = richmat_app.monotonic()
        end = start + duration_ms / 1000
        # The minimum finite hold ends at its first gesture tick. Give that
        # boundary tick one interval of the app's separate writer timer.
        deadline = end + interval if duration_ms == interval_ms else end
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        caller_is_cancelling = capture_caller_cancellation()
        submitted = False

        def admit() -> bool:
            nonlocal submitted
            if richmat_app.monotonic() > deadline + 1e-9 or caller_is_cancelling():
                return False
            if context is not None and (
                (context.hold_deadline is not None
                 and asyncio.get_running_loop().time() >= context.hold_deadline)
                or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
            ):
                return False
            submitted = True
            return True

        tick = 1
        try:
            while tick <= tick_count:
                if not await self._wait(max(0, start + tick * interval - richmat_app.monotonic()), cancel):
                    break
                if not await self._send(frame, link, cancel, admit=admit):
                    break
                elapsed = richmat_app.monotonic() - start
                tick = max(tick + 1, int((elapsed + 1e-9) / interval) + 1)
        finally:
            if submitted:
                await settled(self._stop_side(link, side))

    def _accept(self, event: str, values: dict[str, Value]) -> None:
        if event == "clock_available":
            self.features.add("alarm")
            self._clock_reply.set()
        if event == "group_2_1":
            self.forward_controller_state_updates(*(
                key(level) for zone, key in (("head", HEAD_MASSAGE), ("foot", FOOT_MASSAGE))
                if type(level := values.get(zone)) is int
            ))
        super()._accept(event, values)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        # Wake anyone waiting on the ended session; another link gets its own event.
        self._clock_reply.set()
        self._clock_reply = asyncio.Event()
        self.events.clear()
        self.features.clear()
        self.alarms.clear()
        self._status = None
        self._motor_values[:] = [None] * 4
        self._massage_values[:] = [0, 0]
        self.forward_controller_state_updates(
            HEAD_MASSAGE(None), FOOT_MASSAGE(None), ALARM_COUNT(None), REPORTED_ALARMS([]),
        )

    def _store_alarm(self, fields: dict[str, Value], direction: Value) -> None:
        slot = fields["7"]
        if direction in (2, 3) and type(slot) is int and 1 <= slot <= 7:
            # Garvee inserts new slots from both the list and update events.
            super()._store_alarm(fields, 2)
            self._publish_alarms()

    def _publish_alarms(self) -> None:
        alarms: list[dict[str, Value]] = []
        for row in sorted(self.alarms, key=lambda record: cast(int, record["7"])):
            mask = cast(int, row["2f"])
            alarms.append({
                "slot": row["7"],
                "time": f"{row['17']:02d}:{row['1f']:02d}",
                "enabled": bool(mask & 1),
                "weekdays": [day for index, day in enumerate(WEEKDAYS) if mask & (1 << (7 - index))],
                "wake_action": _WAKE_ACTIONS_BY_CODE.get(cast(int, row["27"])),
            })
        self.forward_controller_state_updates(ALARM_COUNT(len(alarms)), REPORTED_ALARMS(alarms))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                HEAD_MASSAGE, "massage_head_level", HEAD_MASSAGE, "mdi:vibrate",
            ),
            ControllerStateSensorSpec(
                FOOT_MASSAGE, "massage_foot_level", FOOT_MASSAGE, "mdi:vibrate",
            ),
            ControllerStateSensorSpec(
                ALARM_COUNT, "garvee_alarms", ALARM_COUNT, "mdi:alarm",
                attribute_keys=(REPORTED_ALARMS,), entity_registry_enabled_default=True,
                entity_category=None,
            ),
        )

    @property
    def alarm_capability_requires_live(self) -> bool:
        return True

    async def async_prepare_alarm_capability(self) -> None:
        link = self._current_link()
        reply = self._clock_reply
        if not reply.is_set():
            try:
                async with asyncio.timeout(CLOCK_REPLY_TIMEOUT):
                    await cancellable(reply.wait(), self._coordinator.cancel_command)
            except TimeoutError as err:
                raise invalid("garvee_alarm_unconfirmed") from err
        if self._clock_reply is not reply or self._current_link() is not link:
            raise BedNotConnectedError()
        if "alarm" not in self.features:
            raise invalid("garvee_alarm_unconfirmed")

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if "alarm" not in self.features:
            return None
        actions = tuple(action for action, detail in ALARM_ACTIONS.items() if detail in self.alarm_actions)
        return AlarmCapability(
            wake_actions=actions, weekdays=True, slots=7,
            requires_wake_action=True, requires_slot=True,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if self.alarm_capability is None or (
            alarm.enabled and ALARM_ACTIONS.get(alarm.wake_action) not in self.alarm_actions
        ):
            raise invalid("garvee_alarm_unavailable")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        frame = (
            p.repeat_alarm(
                alarm.slot, 0, alarm.hour, alarm.minute,
                ACTIONS[ALARM_ACTIONS[alarm.wake_action]]["short"], p.repeat_mask(alarm.weekdays),
            ) if alarm.enabled else p.delete_alarm(alarm.slot)
        )
        sent = await self._send(frame, self._current_link(), self._coordinator.cancel_command)
        if sent and not alarm.enabled and any(row["7"] == alarm.slot for row in self.alarms):
            self.alarms[:] = [row for row in self.alarms if row["7"] != alarm.slot]
            self._publish_alarms()
            self._publish()

    def validate_request(self, request: Request) -> None:
        if request.operation in (CLOCK_SYNC, "detection"):
            super().validate_request(request)
        elif "alarm" not in self.features or not (
            (request.operation == "query" and request.query == "alarms")
            or (
                request.operation == "toggle_alarm" and 1 <= request.alarm_id <= 7
                and any(row["7"] == request.alarm_id for row in self.alarms)
            )
        ):
            raise invalid("garvee_operation_unsupported")

    async def prepare_request(self, request: Request) -> None:
        if request.operation == "toggle_alarm" or (
            request.operation == "query" and request.query == "alarms"
        ):
            await self.async_prepare_alarm_capability()
        self.validate_request(request)
