"""Single-tap Smart Mattress Pro controls on the explicitly selected peripheral."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ...card import CARD_FIRMNESS
from ...codec import smart_mattress_pro as codec
from ...command_scheduler import note_frame_skipped
from ...const import CONF_BLE_DEVICE_NAME
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError
from ...profiles import smart_mattress_pro as app
from ..aireloom_adapt.mattress import MattressController
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)
from .state import SENSORS, Feedback

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..lifecycle import ControllerSession

SELECT: Final = {s: StateKey[str | None](f"smart_mattress_{s.key}") for s in app.SETTINGS}
TURNING: Final = StateKey[bool | None]("smart_mattress_turning")


async def build_controller(ctx: BuildContext) -> Controller:
    name = ctx.data.get(CONF_BLE_DEVICE_NAME)
    if (
        not isinstance(name, str)
        or not name.strip()
        or (ctx.client is not None and ctx.live_device_name != name)
    ):
        raise BedNotConnectedError("smart_mattress_pro_gatt")
    return Controller(ctx.coordinator)


def select_channels(
    client: BleakClient, address: str
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic | None]:
    """Use the same live receiver check for setup and every new link."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("smart_mattress_pro_gatt")
    services = [s for s in client.services if s.uuid.lower() == codec.SERVICE]
    if len(services) != 1:
        raise BedNotConnectedError("smart_mattress_pro_gatt")
    chars = services[0].characteristics
    writers = [
        c
        for c in chars
        if c.uuid.lower() == codec.WRITE
        and {"write", "write-without-response"}.intersection(c.properties)
    ]
    readers = [
        c
        for c in chars
        if c.uuid.lower() == codec.NOTIFY and {"notify", "indicate"}.intersection(c.properties)
    ]
    if len(writers) != 1 or len(readers) > 1:
        raise BedNotConnectedError("smart_mattress_pro_gatt")
    return writers[0], readers[0] if readers else None


@dataclass(slots=True)
class Link:
    client: BleakClient
    generation: int
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic | None
    feedback: Feedback = field(default_factory=Feedback)


async def _press(preset: app.Preset, controller: BedController) -> None:
    await require_controller(controller, Controller).send(preset.frame())


async def _select(setting: app.Setting, controller: BedController, choice: str) -> None:
    await require_controller(controller, Controller).send(
        setting.frame(choice), SELECT[setting](choice)
    )


async def _turn(controller: BedController, enabled: bool) -> None:
    await require_controller(controller, Controller).send(
        app.TURN.frame("on" if enabled else "off"), TURNING(enabled)
    )


class Controller(MattressController):
    _link: Link | None = None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            button
            for preset in app.PRESETS
            if (
                button := catalog_button(
                    f"smart_mattress_{preset.key}",
                    preset.name,
                    partial(_press, preset),
                    kind=Kind.PRESET,
                    combine_sides=False,
                    cancel_movement=False,
                )
            )
            is not None
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            ControllerSelectSpec(
                key,
                key,
                key,
                setting.options,
                partial(_select, setting),
                cancel_running=False,
                card=CARD_FIRMNESS,
            )
            for setting, key in SELECT.items()
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                TURNING,
                TURNING,
                _turn,
                TURNING,
                assumed_state=True,
                cancel_running=False,
                card=CARD_FIRMNESS,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return SENSORS

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({codec.NOTIFY})

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    def _current(self, link: Link) -> bool:
        return (
            link is self._link
            and self.client is link.client
            and link.client.is_connected
            and link.generation == self._coordinator.connection_generation
        )

    def _check(self, link: Link) -> None:
        if not self._current(link):
            note_frame_skipped()
            raise BedNotConnectedError

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link and self._current(self._link):
                return
            self.on_disconnect()
            client = self.client
            if client is None:
                raise BedNotConnectedError
            writer, notifier = select_channels(client, self._coordinator.address)
            link = self._link = Link(
                client, self._coordinator.connection_generation, writer, notifier
            )
            if link.notifier is None:
                return

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self._current(link) and link.notifier and sender.handle == link.notifier.handle:
                    payload = bytes(data)
                    self.forward_raw_notification(codec.NOTIFY, payload, log_payload=False)
                    self.forward_controller_state_updates(*link.feedback.receive(payload))

            try:
                await client.start_notify(link.notifier, receive)
            except BleakError, TimeoutError:
                # The app can still send a tap when notification setup fails.
                link.notifier = None
            except BaseException:
                self.on_disconnect()
                raise
            self._check(link)

    def on_disconnect(self) -> None:
        if self._link is None:
            return
        self._link = None
        self.forward_controller_state_updates(
            TURNING(None),
            *(key(None) for key in SELECT.values()),
            *(
                StateUpdate(key, None)
                for spec in SENSORS
                for key in (spec.state_key, *spec.attribute_keys)
            ),
        )

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            link = self._link
            self.on_disconnect()
            if link and link.notifier is not None and link.client.is_connected:
                await link.client.stop_notify(link.notifier)

    async def adjust_cells(self, cells: list[int], direction: str, strength: str) -> None:
        await self.send(codec.adjust(cells, direction, app.STRENGTHS.index(strength)))

    async def send(self, frame: bytes, *updates: StateUpdate) -> None:
        link = self._link
        if link is None:
            note_frame_skipped()
            raise BedNotConnectedError
        self._check(link)
        response = "write" in link.writer.properties
        limit = (
            link.client.mtu_size - 3 if response else link.writer.max_write_without_response_size
        )
        size = limit if limit > 0 else len(frame)
        with self.sent_state(*updates, is_current=lambda: self._current(link)):
            for offset in range(0, len(frame), size):
                await self._write_gatt_with_retry(
                    codec.WRITE,
                    frame[offset : offset + size],
                    response=response,
                    characteristic=link.writer,
                    expected_client=link.client,
                    before_write=partial(self._check, link),
                )
