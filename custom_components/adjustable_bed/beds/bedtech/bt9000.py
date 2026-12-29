"""BT9000 movement, lighting and the bed's own audio controls."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak import BleakError

from ...card import CARD_AUDIO, CARD_MASSAGE
from ...codec import cheerssleep as wire
from ...controller_state import AnyStateKey, StateKey, StateUpdate
from ...errors import invalid
from ...execution import STREAM_HOLD, ExecutionCapabilities
from ...profiles import bedtech as app
from ...state_keys import LIGHT_LEVEL, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMediaPlayerSpec,
    ControllerNumberSpec,
    MotorControlSpec,
)
from .routing import MEMORY_SAVE_KEYS, memory_save_buttons, test_movement

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

MUSIC: Final = StateKey[int | None]("bt9000_music_volume")
BASS: Final = StateKey[int | None]("bt9000_bass")
SONIC_MASSAGE: Final = StateKey[int | None]("bt9000_sonic_massage")
_CHANNEL_STATE: Final[dict[app.AudioChannel, StateKey[int | None]]] = {
    "music": MUSIC,
    "bass": BASS,
    "massage": SONIC_MASSAGE,
}
_SWITCH_AUDIO: Final = "bt9000_switch_audio"


@dataclass(slots=True)
class _StatusLink:
    client: BleakClient
    subscribed: bool = False
    hydrated: bool = False
    commanded: set[AnyStateKey] = field(default_factory=set)


async def _press(controller: BedController, action: str) -> None:
    await require_controller(controller, BT9000Controller).app_action(action)


async def _media(controller: BedController, key: str) -> None:
    await require_controller(controller, BT9000Controller).send_media(key)


async def _level(controller: BedController, level: float, channel: app.AudioChannel) -> None:
    await require_controller(controller, BT9000Controller).set_audio_level(channel, level)


async def _stop(controller: BedController) -> None:
    await controller.stop_all()


class BT9000Controller(BedController):
    """One physical base. The paired runtime owns the left and right connections."""

    model = app.BT9000
    app_model = True

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._status_link: _StatusLink | None = None
        self._music_mode: int | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.WRITE

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def auto_stops_on_idle(self) -> bool:
        return True

    @property
    def requires_notification_channel(self) -> bool:
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or self._status_link is not None and client is self._status_link.client:
            return
        self._status_link = link = _StatusLink(client)

        def receive(_sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if self._status_link is not link or self.client is not client or not link.subscribed:
                return
            data = bytes(payload)
            self.forward_raw_notification(wire.NOTIFY, data)
            if link.hydrated or (status := wire.bt9000_status(data)) is None:
                return
            link.hydrated = True
            self._music_mode = status.music_mode
            initial = (
                UNDER_BED_LIGHTS_RGB(status.rgb),
                LIGHT_LEVEL(status.brightness),
                UNDER_BED_LIGHTS_ON(status.light_on),
                MUSIC(app.audio_percent(status.music)),
                BASS(app.audio_percent(status.bass)),
                SONIC_MASSAGE(app.audio_percent(status.massage)),
            )
            self.forward_controller_state_updates(
                *(update for update in initial if update.key not in link.commanded)
            )

        async def subscribe() -> None:
            try:
                await client.start_notify(wire.NOTIFY, receive)
                link.subscribed = True
            except (BleakError, OSError) as err:
                _LOGGER.debug("BT9000 status subscription failed: %s", err)

        async def request() -> None:
            try:
                await self._write_gatt_with_retry(
                    wire.WRITE,
                    wire.query(music=True),
                    expected_client=client,
                    response=True,
                    track_command_write=False,
                    log_errors=False,
                )
            except (BleakError, OSError) as err:
                _LOGGER.debug("BT9000 status request failed: %s", err)

        # The request is independent of descriptor completion. A missed early
        # notification is not replayed and does not affect the bed controls.
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(subscribe())
            tasks.create_task(request())

    async def stop_notify(self) -> None:
        link = self._status_link
        self.on_disconnect()
        if (
            link is not None
            and link.subscribed
            and link.client is self.client
            and link.client.is_connected
        ):
            await link.client.stop_notify(wire.NOTIFY)

    def on_disconnect(self) -> None:
        self._status_link = None
        self._music_mode = None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"music_mode": self._music_mode}

    def validate_app_action(self, action: str) -> None:
        if (
            action not in app.KEYS
            and action not in app.MOTION
            and action not in app.AUDIO_ACTIONS
            and action not in ("stop", "connectionTest")
        ):
            raise NotImplementedError(f"{action} is unavailable for this bed model")

    async def app_action(self, action: str) -> None:
        self.validate_app_action(action)
        if action == "stop":
            await self.stop_all()
        elif action == "lightToggle":
            await self.lights_toggle()
        elif action == "connectionTest":
            await test_movement(
                self._write_gatt_with_retry(
                    wire.WRITE,
                    app.command(app.MOTION["headUp"]),
                    repeat_count=21,
                    repeat_delay_ms=app.REFRESH_MS,
                    expected_client=self.client,
                    response=False,
                )
            )
        elif action in app.MOTION:
            await self._refresh(app.MOTION[action])
        elif action in app.AUDIO_ACTIONS:
            await self.send_media(app.AUDIO_ACTIONS[action])
        elif action.endswith("Save"):
            await self.program_memory_confirmed(int(action[6]))
        else:
            await self.write_command(app.command(app.KEYS[action]))

    async def _refresh(self, token: str, duration_ms: int | None = None) -> None:
        repeat_count = self.leased_hold_refreshes(app.REFRESH_MS) or (
            self._coordinator.motor_pulse_count
            if duration_ms is None
            else (duration_ms + app.REFRESH_MS - 1) // app.REFRESH_MS
        )
        await self._write_gatt_with_retry(
            wire.WRITE,
            app.command(token),
            repeat_count,
            app.REFRESH_MS,
            response=True,
            wall_clock_pacing=True,
            expected_client=self.client,
            settle_write=True,
        )

    async def stop_all(self) -> None:
        """The scheduler ends the refresh. The BT9000 has no release packet."""

    async def _write_state(
        self, frame: bytes, *updates: StateUpdate, client: BleakClient | None = None,
    ) -> None:
        client = client or self.client
        link = self._status_link

        def is_current() -> bool:
            return client is not None and self.client is client and client.is_connected

        def written() -> None:
            # Startup status may arrive after a local command. It can still
            # initialize the other fields on this connection.
            if link is not None and link is self._status_link and link.client is client:
                link.commanded.update(update.key for update in updates)

        with self.sent_state(*updates, is_current=is_current):
            await self._write_gatt_with_retry(
                wire.WRITE, frame, expected_client=client, response=True, on_write=written,
            )

    async def move_back_up(self) -> None:
        await self.app_action("headUp")

    async def move_back_down(self) -> None:
        await self.app_action("headDown")

    async def move_legs_up(self) -> None:
        await self.app_action("footUp")

    async def move_legs_down(self) -> None:
        await self.app_action("footDown")

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                key,
                key,
                partial(_press, action=f"{action}Up"),
                partial(_press, action=f"{action}Down"),
                _stop,
            )
            for key, action in (
                ("back", "head"),
                ("legs", "foot"),
                ("pillow", "pillow"),
                ("lumbar", "lumbar"),
                ("bt9000_frame_front", "frameFront"),
                ("bt9000_frame_rear", "frameRear"),
                ("bt9000_frame", "frameBoth"),
            )
        )

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return MEMORY_SAVE_KEYS

    async def preset_flat(self) -> None:
        await self.app_action("presetFlat")

    async def preset_zero_g(self) -> None:
        await self.app_action("presetZeroG")

    async def preset_anti_snore(self) -> None:
        await self.app_action("presetAntiSnore")

    async def preset_memory(self, memory_num: int) -> None:
        await self.app_action(f"memory{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self.write_command(app.command(app.KEYS[f"memory{memory_num}Save"]))

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_toggle_control(self) -> bool:
        return True

    async def massage_toggle(self) -> None:
        await self.app_action("massageOn")

    async def massage_head_toggle(self) -> None:
        await self.app_action("headMassageUp")

    async def massage_foot_toggle(self) -> None:
        await self.app_action("footMassageUp")

    async def massage_mode_step(self) -> None:
        await self.app_action("massageMode")

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_light_toggle_control(self) -> bool:
        return True

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        return True

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return True

    @property
    def preserves_unknown_rgb_power(self) -> bool:
        return True

    @property
    def supports_light_color_control(self) -> bool:
        return True

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    @property
    def uses_native_rgb_power(self) -> bool:
        return True

    @property
    def supports_light_level_control(self) -> bool:
        return True

    @property
    def light_level_max(self) -> int:
        return 100

    async def lights_on(self) -> None:
        await self.set_light_level(100)

    async def lights_off(self) -> None:
        await self.set_light_level(0)

    async def lights_toggle(self) -> None:
        state = self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON)
        await self._write_state(
            app.command(app.KEYS["lightToggle"]), UNDER_BED_LIGHTS_ON(None if state is None else not state),
        )

    async def set_light_level(self, level: int, *, client: BleakClient | None = None) -> None:
        await self._write_state(
            app.brightness(level), LIGHT_LEVEL(level), UNDER_BED_LIGHTS_ON(level > 0), client=client,
        )

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        client = self.client
        await self._write_state(app.rgb(*rgb_color), UNDER_BED_LIGHTS_RGB(rgb_color), client=client)
        if self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is not True:
            await self.set_light_level(100, client=client)

    async def set_light_color_with_level(self, rgb_color: tuple[int, int, int], level: int) -> None:
        client = self.client
        await self._write_state(app.rgb(*rgb_color), UNDER_BED_LIGHTS_RGB(rgb_color), client=client)
        await self.set_light_level(level, client=client)

    async def send_media(self, key: str) -> None:
        await self.write_command(app.command(app.MEDIA_KEYS[key]))

    async def set_audio_level(self, channel: app.AudioChannel, percent: float) -> None:
        frame = app.audio_level(channel, percent)
        await self._write_state(frame, _CHANNEL_STATE[channel](app.audio_percent(app.audio_step(percent))))

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        return (
            ControllerMediaPlayerSpec(
                "speaker",
                volume_key=MUSIC,
                volume_max=100,
                set_volume_fn=partial(_level, channel="music"),
                previous_fn=partial(_media, key="prev"),
                next_fn=partial(_media, key="next"),
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (
            ControllerNumberSpec(
                "bt9000_bass",
                "bt9000_bass",
                BASS,
                0,
                100,
                1,
                partial(_level, channel="bass"),
                "%",
                cancel_running=False,
                card=CARD_AUDIO,
            ),
            ControllerNumberSpec(
                "bt9000_sonic_massage",
                "bt9000_sonic_massage",
                SONIC_MASSAGE,
                0,
                100,
                1,
                partial(_level, channel="massage"),
                "%",
                cancel_running=False,
                card=CARD_MASSAGE,
            ),
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (_SWITCH_AUDIO,)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control != _SWITCH_AUDIO:
            await super().hold_control(control, duration_ms)
            return
        await self._refresh(app.SWITCH_AUDIO, duration_ms)

    async def _tap_audio_switch(self, controller: BedController) -> None:
        await require_controller(controller, BT9000Controller).hold_control(
            _SWITCH_AUDIO, app.REFRESH_MS
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return memory_save_buttons() + tuple(
            spec
            for spec in (
                catalog_button(
                    "bt9000_play_pause",
                    "Play or pause music",
                    partial(_media, key="playPause"),
                    kind=Kind.AUDIO,
                    enabled=True,
                ),
                catalog_button(
                    _SWITCH_AUDIO,
                    "Switch Bluetooth audio",
                    self._tap_audio_switch,
                    kind=Kind.AUDIO,
                    enabled=True,
                    hold=ControllerHoldSpec(_SWITCH_AUDIO),
                ),
            )
            if spec is not None
        )
