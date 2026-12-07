"""MLILY 3.1.1's accepted direct BED subset over the shared product runtime."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_AUDIO_VOLUME, CARD_MASSAGE
from ...codec import richmat as codec
from ...controller_state import StateKey, StateUpdate
from ...errors import invalid
from ...profiles.mlily0 import (
    ACTIONS,
    ALARM_PRESETS,
    MUSIC_KEYS,
    MUSIC_SETTING,
    MUSIC_SYNC,
    MUSIC_SYNC_LEVELS,
    MUSIC_VOLUME,
    MUSIC_VOLUME_MAX,
    PROFILES,
)
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..casper_base.protocol import Request
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
)
from ..goodvibe.controller import Link
from ..mlily_remote.controller import LABELS, MlilyRemoteController
from .receive import Receiver

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

REAPPLY_ALARM: Final = "mlily0_reapply_alarm"
SAVED_ALARM_AVAILABLE: Final = StateKey[bool]("mlily0_saved_alarm_available")
# The music card's settings as last sent; the bed's own reports are not read.
MUSIC_VOLUME_LEVEL: Final = StateKey[int | None]("mlily0_music_volume")
MUSIC_SYNC_LEVEL: Final = StateKey[str | None]("mlily0_music_sync")


@dataclass(slots=True)
class _AlarmChange:
    request: AlarmRequest
    last_packet: bytes  # The exact packet object passed to the final write.
    acknowledged: bool = False
    delivered: bool = False


class MlilyController(MlilyRemoteController):
    """Keep product opcodes, alarm targets and session ownership app-specific."""

    profiles = PROFILES
    action_catalog = ACTIONS
    action_prefix = "mlily0_"
    button_labels = {
        **LABELS, "ReadingPosition": "Reading", "YogaPosition": "Yoga",
        "HelpGetUp": "Get Up", "SleepPosition": "Sleep",
    }

    def __init__(self, coordinator: AdjustableBedCoordinator, *, product: str) -> None:
        super().__init__(coordinator, product=product)
        self._receiver = Receiver(self._event)
        self._alarm_change: _AlarmChange | None = None
        self._alarm_replies: dict[str, _AlarmChange | None] = {}

    @property
    def cooling(self) -> bool:
        return False  # No timer/strength semantics borrowed from other PowerCool apps.

    @property
    def actions(self) -> dict[str, tuple[int, int | None]]:
        # Custom/alarm entries are short-only; they cannot erase the mode menu's
        # verified save opcode or introduce a dormant long opcode as a control.
        actions: dict[str, tuple[int, int | None]] = {}
        for group in self.product[1:6]:
            for i in group:
                name, short, save = self.action_catalog[i]
                previous = actions.get(name)
                if previous is not None and previous[0] != short:
                    raise ValueError("Conflicting product action opcodes")
                actions[name] = (short, save if save is not None else previous[1] if previous else None)
        return actions

    @property
    def supports_single_address_pairing(self) -> bool:
        return False  # The accepted builder has no side operand.

    def _side(self, link: Link) -> int:
        if self.command_side is not None:
            raise invalid("side_not_supported")
        return 0

    @property
    def persisted_app_state_key(self) -> str:
        return "mlily0:" + self.model

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return dict(self._alarm)

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        if state:
            hour, minute = state.get("hour"), state.get("minute")
            action, daily = state.get("wake_action"), state.get("daily")
            if (
                state.keys() != {"hour", "minute", "wake_action", "daily"}
                or type(hour) is not int
                or not 0 <= hour < 24
                or type(minute) is not int
                or not 0 <= minute < 60
                or not isinstance(action, str)
                or (preset := ALARM_PRESETS.get(action)) is None
                or preset[0] not in self.alarm_modes
                or type(daily) is not bool
                or (daily and not self.product[10])
            ):
                raise ValueError("Invalid saved MLILY 3.1.1 alarm")
        had_alarm = bool(self._alarm)
        self._alarm = dict(state)
        if had_alarm != bool(self._alarm):
            self.forward_controller_state_update(SAVED_ALARM_AVAILABLE, bool(self._alarm))

    @property
    def retain_live_controller_offline(self) -> bool:
        return bool(self.alarm_modes)

    def on_app_state_replaced(self) -> None:
        self._alarm_change = None

    def on_disconnect(self) -> None:
        self._alarm_change = None
        self._alarm_replies.clear()
        super().on_disconnect()

    async def _write_packet(
        self, link: Link, packet: bytes, *, response: bool,
        cleanup: bool, cancel_event: asyncio.Event,
    ) -> None:
        write_packet = super()._write_packet
        change = self._alarm_change

        async def write() -> None:
            await write_packet(
                link, packet, response=response, cleanup=cleanup, cancel_event=cancel_event,
            )
            if change is not None and packet is change.last_packet:
                change.delivered = True
                self._save_acknowledged_alarm(change)

        # A submitted write settles before cancellation releases the command lane.
        await settled(write(), eager_start=True)

    def _can_release_link(self, link: Link) -> bool:
        # The original client still owns any movement that reached it. Never
        # substitute the controller's replacement link for its release.
        return link.client.is_connected

    async def _release_link(self, link: Link, side: int) -> None:
        await settled(super()._release_link(link, side))

    async def _initialize_link(self, link: Link) -> None:
        # ExitLimit is conditional in the app. Expose that proven operation as
        # an explicit button, rather than unconditionally unlocking on connect.
        return

    async def exit_limit(self) -> None:
        link = self._current()
        await self._write(codec.function(0, action="deviceFunctionItemExitLimit", single=link.legacy), link)

    @property
    def _released_presets(self) -> tuple[str, ...]:
        """The Mode card's press-only presets: the app sends STOP when they are released."""
        return PROFILES[self.model].released_presets

    async def async_perform_casper_base_action(
        self, action: str, *, save: bool = False, music_page: bool = False,
    ) -> None:
        if save or music_page or action not in self._released_presets:
            await super().async_perform_casper_base_action(action, save=save, music_page=music_page)
            return
        # A press is the app's tap: the code, then STOP one tick later.
        await self._press(self.actions[action][0], release_after=0)

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        if key == "preset_flat" and "MotorReset" in self._released_presets:
            return ControllerHoldSpec(self.action_prefix + "MotorReset")
        return None

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (
            *super().held_control_options,
            *(self.action_prefix + name for name in self._released_presets),
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        action = control.removeprefix(self.action_prefix)
        if action not in self._released_presets:
            await super().hold_control(control, duration_ms)
            return
        # Held as in the app: the code once at touch-down, with no refresh,
        # then STOP at release.
        await self._press(
            self.actions[action][0], release_after=self.leased_hold_ms(duration_ms) / 1000
        )

    async def _press(
        self, code: int, *, release_after: float | None, sent: tuple[StateUpdate, ...] = (),
    ) -> None:
        """Send one remote-page key; with ``release_after``, STOP that many seconds later.

        The app's press-only control sends STOP when it is released. STOP follows
        every key that reached the bed, also when a replacing command cancels the
        press meanwhile, and the writer's pacing keeps it a tick behind the key.
        """
        link = self._current()
        side = self._side(link)
        loop = asyncio.get_running_loop()
        started = loop.time()
        submitted = False

        def submit() -> None:
            nonlocal submitted
            submitted = True

        try:
            with self.sent_state(*sent):
                pressed = await self._write(
                    codec.function(code, side, single=link.legacy), link, submitted=submit
                )
            if pressed and release_after:
                await self._wait(started + release_after - loop.time())
        finally:
            if release_after is not None and submitted and self._can_release_link(link):
                await self._release_link(link, side)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def initialize(controller: BedController) -> None:
            await require_controller(controller, MlilyController).exit_limit()

        spec = catalog_button("mlily0_exit_limit", "Exit Limit", initialize)
        assert spec is not None
        # The press-only presets hold as in the app; Flat is the standard button.
        held = {self.action_prefix + name.lower(): name for name in self._released_presets}
        presets = tuple(
            replace(s, hold=ControllerHoldSpec(self.action_prefix + held[s.key]))
            if s.key in held else s
            for s in super().controller_button_specs
        )
        buttons = (*presets, spec, *self._music_button_specs)
        if not self.alarm_modes:
            return buttons
        return (*buttons, ControllerButtonSpec(
            REAPPLY_ALARM,
            "Reapply saved alarm",
            lambda controller: require_controller(controller, MlilyController)._reapply_alarm(),
            "mdi:alarm-check",
            translation_key="mlily0_reapply_alarm",
            cancel_movement=False,
            scheduler_resource="configuration",
            combine_sides=False,
        ))

    def controller_button_available(self, key: str) -> bool:
        if key == REAPPLY_ALARM:
            return bool(self._alarm)
        return super().controller_button_available(key)

    @property
    def music(self) -> bool:
        """Whether the product shows the music card for the bed's speaker."""
        return PROFILES[self.model].music

    @property
    def _music_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self.music:
            return ()
        specs = tuple(
            catalog_button(
                key, label, partial(_music_key, key=key), kind=Kind.EXTRA, cancel_movement=False
            )
            for key, (label, _, _) in MUSIC_KEYS.items()
        )
        return tuple(spec for spec in specs if spec is not None)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if not self.music:
            return ()
        return (
            ControllerNumberSpec(
                "mlily0_music_volume",
                "mlily0_music_volume",
                MUSIC_VOLUME_LEVEL,
                0,
                MUSIC_VOLUME_MAX,
                1,
                lambda controller, level: require_controller(
                    controller, MlilyController
                ).set_music_volume(level),
                cancel_running=False,
                assumed_state=True,
                entity_registry_enabled_default=False,
                card=CARD_AUDIO_VOLUME,
            ),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self.music:
            return ()
        return (
            ControllerSelectSpec(
                "mlily0_music_sync",
                "mlily0_music_sync",
                MUSIC_SYNC_LEVEL,
                MUSIC_SYNC_LEVELS,
                lambda controller, option: require_controller(
                    controller, MlilyController
                ).set_music_sync(option),
                cancel_running=False,
                entity_registry_enabled_default=False,
                card=CARD_MASSAGE,
            ),
        )

    async def music_key(self, key: str) -> None:
        """Send one of the music card's speaker keys, as the card does."""
        if not self.music or key not in MUSIC_KEYS:
            raise invalid("option_unavailable")
        _, code, releases = MUSIC_KEYS[key]
        # The volume keys step a level the bed does not report.
        steps = key in ("music_volume_up", "music_volume_down")
        await self._press(
            code,
            release_after=0 if releases else None,
            sent=(MUSIC_VOLUME_LEVEL(None),) if steps else (),
        )

    async def set_music_volume(self, level: float) -> None:
        if not self.music:
            raise invalid("option_unavailable")
        if not (0 <= level <= MUSIC_VOLUME_MAX and level == int(level)):
            raise invalid("value_out_of_range", min=0, max=MUSIC_VOLUME_MAX, step=1)
        link = self._current()
        self._side(link)
        with self.sent_state(MUSIC_VOLUME_LEVEL(int(level))):
            await self._write(codec.frame(codec.BED, MUSIC_SETTING, MUSIC_VOLUME, int(level)), link)

    async def set_music_sync(self, option: str) -> None:
        if not self.music or option not in MUSIC_SYNC_LEVELS:
            raise invalid("option_unavailable")
        link = self._current()
        self._side(link)
        level = MUSIC_SYNC_LEVELS.index(option)
        with self.sent_state(MUSIC_SYNC_LEVEL(option)):
            await self._write(codec.frame(codec.BED, MUSIC_SETTING, MUSIC_SYNC, level), link)

    @property
    def alarm_modes(self) -> tuple[str, ...]:
        return tuple(self.action_catalog[i][0] for i in self.product[4])

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        modes = tuple(key for key, (name, _) in ALARM_PRESETS.items() if name in self.alarm_modes)
        if not modes:
            return None
        return AlarmCapability(wake_actions=modes, weekdays=self.product[10], requires_wake_action=True)

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if not self.alarm_modes:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)
        preset = ALARM_PRESETS.get(alarm.wake_action)
        if alarm.enabled and (preset is None or preset[0] not in self.alarm_modes):
            raise invalid("alarm_wake_action_not_supported", device_name=self._coordinator.name,
                          wake_action=alarm.wake_action,
                          wake_actions=", ".join(key for key, (name, _) in ALARM_PRESETS.items() if name in self.alarm_modes))
        if alarm.weekdays and (not self.product[10] or alarm.weekdays != tuple(range(7))):
            raise invalid("mlily0_alarm_repeat")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        code = 0
        if alarm.enabled:
            name, _ = ALARM_PRESETS[alarm.wake_action]
            code = next(self.action_catalog[i][1] for i in self.product[4] if self.action_catalog[i][0] == name)
        await self._write_alarm(alarm, code)

    async def _reapply_alarm(self) -> None:
        if not self._alarm:
            raise invalid("mlily0_alarm_not_saved")
        hour, minute = self._alarm["hour"], self._alarm["minute"]
        action = self._alarm["wake_action"]
        assert type(hour) is int and type(minute) is int and isinstance(action, str)
        request = AlarmRequest(
            enabled=True, hour=hour, minute=minute, wake_action=action,
            weekdays=tuple(range(7)) if self._alarm["daily"] else (),
            reference_time=dt_util.now(),
        )
        self.validate_alarm(request)
        await self._write_alarm(request, ALARM_PRESETS[action][1])

    async def _write_alarm(self, alarm: AlarmRequest, code: int) -> None:
        link = self._current()
        minutes = alarm.minutes_until(dt_util.now()) if alarm.enabled else 0
        low, high = codec.countdown(minutes, code)
        if not await self._write(low, link):
            return
        repeat = (
            codec.frame(codec.BED, 0x14, int(bool(alarm.weekdays)), 0xFE)
            if alarm.enabled and self.product[10] else None
        )
        change = _AlarmChange(alarm, high if repeat is None else repeat)
        reply = "alarm_added" if alarm.enabled else "alarm_cancelled"

        def submitted() -> None:
            # Multiple unanswered requests of this reply type make it ambiguous
            # until reconnect. The other reply type can still be correlated.
            self._alarm_replies[reply] = None if reply in self._alarm_replies else change
            self._alarm_change = change

        try:
            if not await self._write(high, link, submitted=submitted):
                return
            if repeat is not None and await self._wait(0.1):
                await self._write(repeat, link)
        finally:
            if not change.delivered and self._alarm_change is change:
                self._alarm_change = None

    def _save_acknowledged_alarm(self, change: _AlarmChange) -> None:
        if self._alarm_change is not change or not (change.delivered and change.acknowledged):
            return
        alarm = change.request
        self._alarm_change = None
        had_alarm = bool(self._alarm)
        self._alarm = (
            {
                "hour": alarm.hour,
                "minute": alarm.minute,
                "wake_action": alarm.wake_action,
                "daily": bool(alarm.weekdays),
            }
            if alarm.enabled else {}
        )
        self._coordinator.save_app_state(self)
        if had_alarm != bool(self._alarm):
            self.forward_controller_state_update(SAVED_ALARM_AVAILABLE, bool(self._alarm))

    async def stop_all(self) -> None:
        await settled(super().stop_all())

    move_head_stop = stop_all
    move_back_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all

    async def sync_clock(self) -> None:
        link = self._current()
        now = dt_util.now()
        for packet in (
            codec.frame(codec.BED, 0x13, now.hour, now.minute),
            codec.frame(codec.BED, 0x14, now.second, 0xFF),
        ):
            if not await self._write(packet, link):
                return

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return ()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "product": self.model,
            "events": deepcopy(self.events),
            "last_acknowledged_alarm": dict(self._alarm),
            "product_flags_3c_40_44": list(PROFILES[self.model].raw_flags),
            "notification_rejection": self._error,
        }

    def _publish(self) -> None:
        # The shared lifecycle calls this hook; protocol fields are diagnostics only.
        return

    def validate_casper_base_request(self, request: Request) -> None:
        raise invalid("mlily0_native_actions")

    def _event(self, name: str, value: object) -> None:
        # Parsed values never select a product, infer a motor axis or enable a command.
        self.events[name] = value
        if (change := self._alarm_replies.get(name)) is not None:
            del self._alarm_replies[name]
            change.acknowledged = True
            self._save_acknowledged_alarm(change)


async def _music_key(controller: BedController, key: str) -> None:
    await require_controller(controller, MlilyController).music_key(key)


async def build_controller(ctx: BuildContext) -> MlilyController:
    return MlilyController(ctx.coordinator, product=ctx.variant or "")
