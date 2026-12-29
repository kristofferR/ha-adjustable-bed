"""Flexsteel Pulse locks, heat, air massage, ventilation and speaker controls."""

from __future__ import annotations

import asyncio
from abc import abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.const import PERCENTAGE, UnitOfTime

from ...card import CARD_AUDIO, CARD_MASSAGE, CARD_UTILITY
from ...codec import okin_seating as codec
from ...codec.okin_seating import Group
from ...command_scheduler import Delivery, delivered
from ...controller_state import AnyStateKey, StateKey, StateUpdate
from ...errors import failed
from ...profiles import flexsteel_pulse as app
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController, require_controller
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMediaPlayerSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)

if TYPE_CHECKING:
    from .controller import Link

SIDE: Final = StateKey[str | None]("flexsteel_side")
CHILD_LOCK: Final = StateKey[bool | None]("flexsteel_child_lock")
SONIC_ONLINE: Final = StateKey[bool | None]("flexsteel_sonic_online")
STEREO_PEER_CONNECTED: Final = StateKey[bool | None]("flexsteel_stereo_peer_connected")
SONIC_POWER: Final = StateKey[bool | None]("flexsteel_sonic_power")
SPEAKER: Final = StateKey[bool | None]("flexsteel_bluetooth")
PLAYING: Final = StateKey[bool | None]("flexsteel_playing")
VOLUME: Final = StateKey[int | None]("flexsteel_volume")
BASS: Final = StateKey[int | None]("flexsteel_bass")
TREBLE: Final = StateKey[int | None]("flexsteel_treble")
MODE: Final = StateKey[str | None]("flexsteel_playback_mode")
TWS: Final = StateKey[str | None]("flexsteel_stereo_role")
SONIC_ALL: Final = StateKey[int | None]("flexsteel_sonic_intensity")
AIR_MODE: Final = StateKey[str | None]("flexsteel_air_mode")
_PLAYBACK: Final = ("music", "movie", "game")
_STEREO: Final = ("primary", "secondary", "single")
_AIR_MODES: Final = tuple(f"mode_{index}" for index in range(1, 4))
_GROUP_NAMES: Final = {
    Group.HEAT: "heating_pad",
    Group.AIR: "air_massage",
    Group.COOL: "ventilation",
}
_POWER: Final = {group: StateKey[bool | None](name) for group, name in _GROUP_NAMES.items()}
_LEVEL: Final = {
    group: StateKey[int | None](f"{name}_level") for group, name in _GROUP_NAMES.items()
}
_TIMER: Final = {
    group: StateKey[int | None](f"{name}_timer") for group, name in _GROUP_NAMES.items()
}
_REMAINING: Final = {
    group: StateKey[int | None](f"{name}_remaining") for group, name in _GROUP_NAMES.items()
}


def _channel(index: int) -> StateKey[int | None]:
    return StateKey(f"flexsteel_sonic_channel_{index + 1}")


class Accessories(BedController):
    """The accessory interfaces shared by the Pulse receivers."""

    model: app.Model
    layout: str
    address_byte: int
    _sonic_count: int
    _link: Link | None

    @abstractmethod
    def _frame(
        self, group: Group, opcode: int, payload: bytes = b"", *, address: int | None = None
    ) -> bytes: ...

    @abstractmethod
    def _live(self) -> Link: ...

    @abstractmethod
    async def _send(
        self,
        link: Link,
        data: bytes,
        *,
        cancel: asyncio.Event | None = None,
        track: bool = True,
        on_submit: Callable[[], None] | None = None,
    ) -> None: ...

    @abstractmethod
    async def _startup(self, link: Link, data: bytes) -> None: ...

    @abstractmethod
    def _channels_changed(self, count: int) -> None: ...

    @abstractmethod
    def _seat_feedback_updates(self, address: int) -> tuple[StateUpdate, ...]: ...

    def _startup_accessories(self) -> None:
        self._power: dict[Group, bool] = {}
        self._accessory_changed = asyncio.Event()
        self._locked: bool | None = None
        self._intensities: dict[int, tuple[int, ...]] = {}
        self._sonic_states: dict[int, codec.Sonic] = {}
        self._reported_online: dict[int, dict[Group, bool]] = {}
        # A complete report supersedes settings it can resolve for its seat.
        self._sonic_settings: dict[int, dict[AnyStateKey, StateUpdate]] = {}
        self._sonic_may_be_on: set[int] = set()
        self._sonic_writes: dict[int, float] = {}

    async def _refresh_accessories(self, link: Link, *, startup: bool = False) -> None:
        if link.writer is None:
            return
        frames: list[bytes] = []
        if self.model.wire == app.Wire.LEGACY:
            if self.model.lock:
                frames.append(codec.LEGACY_QUERY)
        elif self.model.wire in (app.Wire.SEATING, app.Wire.SONIC):
            if self.model.lock:
                frames.append(self._frame(Group.INFO, 1))
            frames.extend(self._frame(group, 1) for group in self.model.accessories)
        for frame in frames:
            if startup:
                await self._startup(link, frame)
            else:
                await self._send(link, frame)
                await asyncio.sleep(app.TICK_MS / 1000)

    async def _query_accessories(self) -> None:
        await self._refresh_accessories(self._live())

    async def _select_side(self, side: str) -> None:
        if side not in ("left", "right"):
            raise self.not_supported("seat side")
        self.address_byte = 1 if side == "left" else 2
        self._power.clear()
        self._locked = None
        updates = {update.key: update for update in self._unknown_accessories()}
        online = self._reported_online.get(self.address_byte, {}).get(Group.SONIC)
        updates[SONIC_ONLINE] = SONIC_ONLINE(online)
        if (state := self._sonic_states.get(self.address_byte)) is not None:
            self._channels_changed(len(self._intensities.get(self.address_byte, ())))
            updates.update((update.key, update) for update in self._apply_sonic_report(state))
        elif settings := self._sonic_settings.get(self.address_byte):
            updates.update(settings)
        self.forward_controller_state_updates(
            SIDE(side), *updates.values(), *self._seat_feedback_updates(self.address_byte)
        )
        await self._query_accessories()

    def _unknown_accessories(self) -> tuple[StateUpdate, ...]:
        return (
            CHILD_LOCK(None),
            SONIC_ONLINE(None),
            STEREO_PEER_CONNECTED(None),
            SONIC_POWER(None),
            SPEAKER(None),
            PLAYING(None),
            VOLUME(None),
            BASS(None),
            TREBLE(None),
            MODE(None),
            TWS(None),
            SONIC_ALL(None),
            AIR_MODE(None),
            MASSAGE_TIMER_MINUTES(None),
            *(key(None) for keys in (_POWER, _LEVEL, _TIMER, _REMAINING) for key in keys.values()),
            *(_channel(index)(None) for index in range(self._sonic_count)),
        )

    def _lock_report(self, value: bool) -> None:
        self._locked = value
        self.forward_controller_state_updates(CHILD_LOCK(value))

    def _legacy_report(self, raw: bytes) -> None:
        if not self.model.lock:
            return
        if self.model.key != "palliser":
            if len(raw) >= 8 and raw[:2] == b"\xa5\x0b":
                self._lock_report(raw[3] == 1)
            return
        if len(raw) < 6:
            return
        self._lock_report(raw[3] == 1)
        if raw[4] < 3:
            self.forward_controller_state_updates(_LEVEL[Group.HEAT](raw[4]))
        mode = raw[5]
        if mode < 4:
            self.forward_controller_state_updates(
                _POWER[Group.AIR](mode != 0),
                AIR_MODE(_AIR_MODES[mode - 1] if mode else None),
            )

    def _accessory_report(self, address: int, group: int, payload: bytes) -> None:
        active = address == self.address_byte
        if group == Group.INFO and self.model.lock and payload:
            self._set_reported_online(address, Group.INFO, True)
            if active:
                self._lock_report(payload[0] == 1)
        elif group in self.model.feedback_accessories and group in _POWER:
            accessory = Group(group)
            if (reported := codec.countdown(payload, air=accessory == Group.AIR)) is not None:
                self._set_reported_online(address, accessory, True)
                if active:
                    self._power[accessory] = reported.on
                    self._accessory_changed.set()
                    self._publish_countdown(accessory, reported)

    def _set_reported_online(self, address: int, group: Group, online: bool) -> None:
        states = self._reported_online.setdefault(address, {})
        if states.get(group) is online:
            return
        states[group] = online
        if address == self.address_byte and group == Group.SONIC:
            self.forward_controller_state_updates(SONIC_ONLINE(online))

    def _publish_countdown(self, group: Group, report: codec.Countdown) -> None:
        self.forward_controller_state_updates(
            _POWER[group](report.on),
            _LEVEL[group](report.intensity),
            _TIMER[group](report.duration),
            _REMAINING[group](report.remaining),
        )
        if group == Group.AIR:
            self.forward_controller_state_updates(
                MASSAGE_TIMER_MINUTES(report.duration),
                AIR_MODE(_AIR_MODES[report.mode - 1] if report.mode in (1, 2, 3) else None),
            )

    async def _set_lock(self, enabled: bool) -> None:
        link = self._live()
        frames: tuple[bytes, ...]
        if self.model.wire == app.Wire.LEGACY and self.model.key != "palliser":
            frames = (codec.legacy(0x20000000, int(enabled)), codec.LEGACY_QUERY)
        else:
            if self._locked is None:
                query = (
                    codec.LEGACY_QUERY
                    if self.model.key == "palliser"
                    else self._frame(Group.INFO, 1)
                )
                await self._send(link, query, track=False)
                deadline = asyncio.get_running_loop().time() + 1
                while self._locked is None and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(app.TICK_MS / 1000)
            if self._locked is None:
                raise failed("flexsteel_lock_unknown")
            if enabled == self._locked:
                return
            frames = (
                (codec.legacy(0x20000002), codec.LEGACY_QUERY)
                if self.model.key == "palliser"
                else (self._frame(Group.INFO, 4), self._frame(Group.INFO, 1))
            )
        await self._gesture(link, frames)

    async def _gesture(self, link: Link, frames: tuple[bytes, ...]) -> None:
        for index, frame in enumerate(frames):
            if index:
                await asyncio.sleep(app.TICK_MS / 1000)
            await self._send(link, frame)

    async def _accessory(self, group: Group, opcode: int, payload: bytes = b"") -> None:
        await self._gesture(
            self._live(), (self._frame(group, opcode, payload), self._frame(group, 1))
        )

    async def _off(self, group: Group, *, query: bool) -> None:
        if group == Group.SONIC:
            await self._set_sonic_power(False)
            return
        frame = self._frame(group, 3)
        frames = (frame, frame) if group in (Group.HEAT, Group.COOL) else (frame,)
        if query:
            frames = (*frames, self._frame(group, 1))
        await self._gesture(self._live(), frames)

    def _accessory_active(self, group: Group) -> bool:
        # Keep a possible Sonic ON in the interlock until the seat reports OFF.
        return self._power.get(group, False) or (
            group == Group.SONIC and self.address_byte in self._sonic_may_be_on
        )

    async def _wait_off(self, groups: tuple[Group, ...]) -> None:
        try:
            async with asyncio.timeout(1):
                while any(self._accessory_active(group) for group in groups):
                    self._accessory_changed.clear()
                    await self._accessory_changed.wait()
        except TimeoutError:
            pass

    async def _home_accessories(self) -> None:
        groups = tuple(group for group in self.model.accessories if self._accessory_active(group))
        for group in groups:
            await self._off(group, query=False)
        await self._wait_off(groups)

    async def _thermal(self, group: Group, opcode: int, payload: bytes = b"") -> None:
        opposite = Group.COOL if group == Group.HEAT else Group.HEAT
        if self.model.key == "rush" and self._power.get(opposite):
            # The user's follow-up query can drain while the setter awaits the other pad.
            await self._off(opposite, query=False)
            await self._send(self._live(), self._frame(group, 1))
            await self._wait_off((opposite,))
            await self._send(self._live(), self._frame(group, opcode, payload))
        else:
            await self._accessory(group, opcode, payload)

    async def _set_power(self, group: Group, enabled: bool) -> None:
        if self.model.key == "palliser":
            if enabled:
                mode = self._coordinator.controller_state.get(AIR_MODE)
                await self._set_air_mode(mode or _AIR_MODES[0])
            else:
                await self._gesture(
                    self._live(),
                    (codec.legacy(app.PALLISER_AIR[0]), codec.LEGACY_QUERY),
                )
        elif group == Group.SONIC:
            await self._set_sonic_power(enabled)
        elif not enabled:
            await self._off(group, query=True)
        elif group in (Group.HEAT, Group.COOL):
            await self._thermal(group, 2)
        else:
            await self._accessory(group, 2)

    async def _set_level(self, group: Group, level: float) -> None:
        value = bytes((int(level),))
        if level > 0 and group in (Group.HEAT, Group.COOL):
            await self._thermal(group, 6, value)
        else:
            await self._accessory(group, 6, value)

    async def _set_timer(self, group: Group, minutes: float) -> None:
        await self._accessory(group, 5, bytes((int(minutes),)))

    async def _set_air_mode(self, mode: str) -> None:
        value = _AIR_MODES.index(mode) + 1
        if self.model.key == "palliser":
            await self._gesture(
                self._live(),
                (codec.legacy(app.PALLISER_AIR[value]), codec.LEGACY_QUERY),
            )
        else:
            await self._accessory(Group.AIR, 7, bytes((value,)))

    @property
    def supports_massage_timer(self) -> bool:
        return Group.AIR in self.model.accessories and self.model.key != "palliser"

    @property
    def massage_timer_options(self) -> list[int]:
        return list(range(1, 256))

    async def set_massage_timer(self, minutes: int) -> None:
        await self._set_timer(Group.AIR, minutes)

    def _sonic_report(self, row: codec.Report) -> None:
        if Group.SONIC not in self.model.accessories:
            return
        standalone = self.model.wire == app.Wire.SONIC
        direct = standalone and not row.nested and row.opcode != 0x1F and row.mode == 1
        if not direct and (row.opcode != 1 or standalone and not row.nested):
            return
        last = self._sonic_writes.get(row.address, float("-inf"))
        elapsed = (asyncio.get_running_loop().time() - last) * 1000
        report = codec.sonic(
            row.payload,
            resolved=row.address in (1, 2, 0xFF),
            elapsed_ms=float("inf") if direct else elapsed,
            tone_minimum=0 if self.model.key == "kuka" else 1,
        )
        active = row.address == self.address_byte
        if report.online:
            self._set_reported_online(row.address, Group.SONIC, True)
        if report.cache is not None and (not standalone or row.address == 1):
            self._intensities[row.address] = report.cache
            if active:
                self._channels_changed(len(report.cache))
        if report.state is not None:
            self._sonic_states[row.address] = report.state
            self._sonic_settings.pop(row.address, None)
            self._sonic_may_be_on.discard(row.address)
            if active:
                self.forward_controller_state_updates(*self._apply_sonic_report(report.state))

    def _apply_sonic_report(self, state: codec.Sonic) -> tuple[StateUpdate, ...]:
        self._power[Group.SONIC] = state.on
        self._accessory_changed.set()
        values = state.intensities
        reported = (
            SONIC_POWER(state.on),
            SPEAKER(state.bluetooth != 0),
            PLAYING(state.playing),
            VOLUME(state.volume),
            BASS(state.bass),
            TREBLE(state.treble),
            MODE(_PLAYBACK[state.mode]),
            TWS(state.stereo_role),
            STEREO_PEER_CONNECTED(state.stereo_peer_connected),
            SONIC_ALL(values[0] if values and len(set(values)) == 1 else None),
            *(
                _channel(index)(values[index] if index < len(values) else None)
                for index in range(self._sonic_count)
            ),
        )
        updates = {update.key: update for update in reported}
        updates.update(self._sonic_settings.get(self.address_byte, {}))
        return tuple(updates.values())

    @property
    def _sonic_diagnostics(self) -> dict[int, dict[str, object]]:
        diagnostics = {}
        for seat, states in self._reported_online.items():
            if Group.SONIC not in states:
                continue
            state = self._sonic_states.get(seat)
            fields = asdict(state) if state is not None else {}
            fields["online"] = states[Group.SONIC]
            if state is not None:
                fields["stereo_role"] = state.stereo_role
                fields["stereo_peer_connected"] = state.stereo_peer_connected
            diagnostics[seat] = fields
        return diagnostics

    async def _sonic(
        self,
        opcode: int,
        payload: bytes = b"",
        *,
        updates: tuple[StateUpdate, ...] = (),
        levels: tuple[int, ...] | None = None,
    ) -> None:
        link, address = self._live(), self.address_byte
        frame = self._frame(Group.SONIC, opcode, payload)
        report: codec.Sonic | None = None

        def submitted() -> None:
            nonlocal report
            report = self._sonic_states.get(address)
            self._sonic_writes[address] = asyncio.get_running_loop().time()

        if not updates:
            await self._send(link, frame, on_submit=submitted)
            return

        def current() -> bool:
            return (
                self._link is link
                and self._coordinator.controller is self
                and self.client is link.client
                and link.client.is_connected
                and self._sonic_states.get(address) is report
            )

        def record(delivery: Delivery) -> None:
            if delivery is Delivery.NONE or not current():
                return
            if opcode == 6:
                # An ON that reached the link may still be active after an unconfirmed OFF.
                self._sonic_may_be_on.add(address)
            settings = self._sonic_settings.setdefault(address, {})
            if delivery is Delivery.SENT:
                settings.update((update.key, update) for update in updates)
                if levels is not None:
                    self._intensities[address] = levels
            else:
                settings.update((update.key, StateUpdate(update.key, None)) for update in updates)
                if levels is not None:
                    self._intensities.pop(address, None)

        with self.sent_state(
            *updates, is_current=lambda: current() and self.address_byte == address
        ), delivered(record):
            await self._send(link, frame, on_submit=submitted)

    async def _set_sonic_power(self, enabled: bool) -> None:
        await self._sonic(6 if enabled else 7, updates=(SONIC_POWER(enabled),))

    async def _speaker_power(self, enabled: bool) -> None:
        await self._sonic(2 if enabled else 3, updates=(SPEAKER(enabled),))

    async def _volume(self, level: int) -> None:
        await self._sonic(0x17, bytes((level,)), updates=(VOLUME(level),))

    async def _tone(self, opcode: int, level: float) -> None:
        key = BASS if opcode == 0x19 else TREBLE
        await self._sonic(opcode, bytes((int(level),)), updates=(key(int(level)),))

    async def _playback_key(self, opcode: int) -> None:
        updates = (PLAYING(opcode == 0x12),) if opcode in (0x12, 0x13) else ()
        await self._sonic(opcode, updates=updates)

    async def _set_stereo(self, role: str) -> None:
        await self._sonic(8 + _STEREO.index(role), updates=(TWS(role),))

    async def _sonic_intensity(self, channel: int | None, level: float) -> None:
        address = self.address_byte
        values = list(self._intensities.get(address, ()))
        if not values or channel is not None and channel >= len(values):
            raise failed("flexsteel_sonic_channels_unknown")
        number = int(level)
        if channel is None:
            values[:] = [number] * len(values)
        else:
            values[channel] = number

        await self._send_sonic_levels(0x1E, bytes((len(values), *values)), tuple(values))

    async def _send_sonic_levels(
        self,
        opcode: int,
        payload: bytes,
        values: tuple[int, ...],
        *,
        mode: int | None = None,
        bass: int | None = None,
        treble: int | None = None,
    ) -> None:
        updates = []
        if mode is not None and bass is not None and treble is not None:
            updates.extend((MODE(_PLAYBACK[mode]), BASS(bass), TREBLE(treble)))
        await self._sonic(
            opcode,
            payload,
            updates=(
                *updates,
                SONIC_ALL(values[0] if values and len(set(values)) == 1 else None),
                *(_channel(index)(value) for index, value in enumerate(values)),
            ),
            levels=values,
        )

    async def _set_playback(self, mode: str) -> None:
        index = _PLAYBACK.index(mode)
        if self.model.key != "kuka":
            await self._sonic(0x21, bytes((index,)), updates=(MODE(mode),))
            return
        if self._coordinator.controller_state.get(MODE) == mode:
            return
        address = self.address_byte
        state = self._sonic_states.get(address)
        channels = self._intensities.get(address)
        if state is None or not channels:
            raise failed("flexsteel_sonic_channels_unknown")
        volume = self._coordinator.controller_state.get(VOLUME)
        intensity, treble, bass = app.KUKA_TONES[index]
        values = (intensity,) * len(channels)
        await self._send_sonic_levels(
            0x23,
            bytes(
                (
                    index,
                    state.volume if volume is None else volume,
                    treble,
                    bass,
                    len(values),
                    *values,
                )
            ),
            values,
            mode=index,
            bass=bass,
            treble=treble,
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self.model.lock and not self.model.accessories:
            return ()
        return (
            ControllerButtonSpec(
                "flexsteel_refresh",
                "Refresh settings",
                _refresh,
                translation_key="flexsteel_refresh",
                diagnostic=True,
                cancel_movement=False,
                inspection=True,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        specs = [
            ControllerSwitchSpec(
                _GROUP_NAMES[group],
                _GROUP_NAMES[group],
                partial(_set_power, group),
                _POWER[group],
                card=CARD_MASSAGE if group == Group.AIR else CARD_UTILITY,
            )
            for group in self.model.accessories
            if group in _POWER
        ]
        if Group.SONIC in self.model.accessories:
            specs.append(
                ControllerSwitchSpec(
                    "sonic_massage",
                    "sonic_massage",
                    partial(_set_power, Group.SONIC),
                    SONIC_POWER,
                    card=CARD_MASSAGE,
                )
            )
        if self.model.lock:
            specs.append(ControllerSwitchSpec("child_lock", "child_lock", _set_lock, CHILD_LOCK))
        return tuple(specs)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs: list[ControllerSelectSpec] = []
        if self.model.sided and self.layout != "single":
            specs.append(
                ControllerSelectSpec("seat_side", "seat_side", SIDE, ("left", "right"), _side)
            )
        if Group.AIR in self.model.accessories:
            specs.append(
                ControllerSelectSpec(
                    "flexsteel_air_mode",
                    "flexsteel_air_mode" if self.model.key == "palliser" else "flexsteel_air_pattern",
                    AIR_MODE,
                    _AIR_MODES,
                    _air_mode,
                )
            )
        if Group.SONIC in self.model.accessories:
            specs.extend(
                (
                    ControllerSelectSpec(
                        "flexsteel_stereo_role",
                        "flexsteel_stereo_role",
                        TWS,
                        _STEREO,
                        _stereo,
                        card=CARD_AUDIO,
                    ),
                    ControllerSelectSpec(
                        "flexsteel_playback_mode",
                        "flexsteel_playback_mode",
                        MODE,
                        _PLAYBACK,
                        _playback_mode,
                        card=CARD_AUDIO,
                    ),
                )
            )
        return tuple(specs)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs: list[ControllerNumberSpec] = []
        for group in (Group.HEAT, Group.COOL):
            if group not in self.model.accessories:
                continue
            name = _GROUP_NAMES[group]
            specs.extend(
                (
                    _number(f"{name}_level", _LEVEL[group], partial(_set_level, group), PERCENTAGE),
                    _number(
                        f"{name}_timer",
                        _TIMER[group],
                        partial(_set_timer, group),
                        UnitOfTime.MINUTES,
                        maximum=255,
                    ),
                )
            )
        if Group.SONIC in self.model.accessories:
            specs.extend(
                (
                    _number("flexsteel_bass", BASS, partial(_tone, 0x19), PERCENTAGE, audio=True),
                    _number(
                        "flexsteel_treble", TREBLE, partial(_tone, 0x1A), PERCENTAGE, audio=True
                    ),
                    _number(
                        "flexsteel_sonic_intensity",
                        SONIC_ALL,
                        partial(_intensity, None),
                        PERCENTAGE,
                        audio=True,
                    ),
                )
            )
            specs.extend(
                _number(
                    f"flexsteel_sonic_channel_{i + 1}",
                    _channel(i),
                    partial(_intensity, i),
                    PERCENTAGE,
                    audio=True,
                )
                for i in range(self._sonic_count)
            )
        return tuple(specs)

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        if Group.SONIC not in self.model.accessories:
            return ()
        return (
            ControllerMediaPlayerSpec(
                "speaker",
                power_key=SPEAKER,
                playing_key=PLAYING,
                volume_key=VOLUME,
                volume_max=16,
                set_power_fn=_speaker_power,
                set_volume_fn=_volume,
                previous_fn=partial(_key, 0x10),
                next_fn=partial(_key, 0x11),
                play_fn=partial(_key, 0x12),
                pause_fn=partial(_key, 0x13),
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            ControllerStateSensorSpec(
                f"{_GROUP_NAMES[group]}_remaining",
                f"{_GROUP_NAMES[group]}_remaining",
                _REMAINING[group],
                "mdi:timer-outline",
                UnitOfTime.MINUTES,
            )
            for group in (Group.HEAT, Group.AIR, Group.COOL)
            if group in self.model.feedback_accessories and self.model.key != "palliser"
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if self.model.key == "yoga_5":
            return (
                ControllerStateBinarySensorSpec(
                    "flexsteel_heat_active", "flexsteel_heat_active", _POWER[Group.HEAT],
                    "mdi:heating-coil", attribute_keys=(_LEVEL[Group.HEAT], _TIMER[Group.HEAT]),
                ),
                ControllerStateBinarySensorSpec(
                    "flexsteel_massage_active", "flexsteel_massage_active", _POWER[Group.AIR],
                    "mdi:massage", attribute_keys=(AIR_MODE, _LEVEL[Group.AIR], _TIMER[Group.AIR]),
                ),
            )
        if Group.SONIC not in self.model.accessories:
            return ()
        return (
            ControllerStateBinarySensorSpec(
                "flexsteel_sonic_online", "flexsteel_sonic_online", SONIC_ONLINE, "mdi:speaker",
                attribute_keys=(STEREO_PEER_CONNECTED,),
            ),
        )


def _number(
    key: str,
    state: StateKey[int | None],
    setter: Callable[[BedController, float], Awaitable[None]],
    unit: str,
    *,
    maximum: int = 100,
    audio: bool = False,
) -> ControllerNumberSpec:
    translation = "flexsteel_sonic_channel" if key.startswith("flexsteel_sonic_channel_") else key
    return ControllerNumberSpec(
        key,
        translation,
        state,
        0,
        maximum,
        1,
        setter,
        native_unit_of_measurement=unit,
        card=CARD_AUDIO if audio else CARD_UTILITY,
        translation_placeholders={"channel": key.rsplit("_", 1)[1]} if translation != key else None,
    )


async def _refresh(bed: BedController) -> None:
    await require_controller(bed, Accessories)._query_accessories()


async def _set_lock(bed: BedController, enabled: bool) -> None:
    await require_controller(bed, Accessories)._set_lock(enabled)


async def _set_power(group: Group, bed: BedController, enabled: bool) -> None:
    await require_controller(bed, Accessories)._set_power(group, enabled)


async def _set_level(group: Group, bed: BedController, level: float) -> None:
    await require_controller(bed, Accessories)._set_level(group, level)


async def _set_timer(group: Group, bed: BedController, minutes: float) -> None:
    await require_controller(bed, Accessories)._set_timer(group, minutes)


async def _side(bed: BedController, side: str) -> None:
    await require_controller(bed, Accessories)._select_side(side)


async def _air_mode(bed: BedController, mode: str) -> None:
    await require_controller(bed, Accessories)._set_air_mode(mode)


async def _stereo(bed: BedController, role: str) -> None:
    await require_controller(bed, Accessories)._set_stereo(role)


async def _playback_mode(bed: BedController, mode: str) -> None:
    await require_controller(bed, Accessories)._set_playback(mode)


async def _tone(opcode: int, bed: BedController, level: float) -> None:
    await require_controller(bed, Accessories)._tone(opcode, level)


async def _intensity(channel: int | None, bed: BedController, level: float) -> None:
    await require_controller(bed, Accessories)._sonic_intensity(channel, level)


async def _key(opcode: int, bed: BedController) -> None:
    await require_controller(bed, Accessories)._playback_key(opcode)


async def _speaker_power(bed: BedController, enabled: bool) -> None:
    await require_controller(bed, Accessories)._speaker_power(enabled)


async def _volume(bed: BedController, level: int) -> None:
    await require_controller(bed, Accessories)._volume(level)
