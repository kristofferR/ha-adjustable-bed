"""Drive the Ativitá family's single notification channel and click-to-run motor banks."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.util import dt as dt_util

from ...alarm import ALARM_WRITE_ADMISSION, AlarmCapability, AlarmRequest
from ...card import CARD_AUDIO, CARD_MASSAGE, CARD_PRESETS
from ...codec import ativita as wire
from ...command_scheduler import (
    Delivery,
    current_command_context,
    delivered,
    note_frame_skipped,
    note_frame_written,
)
from ...errors import BedNotConnectedError, invalid
from ...execution import LATCHED_HOLD_CEILING_MS
from ...profiles import ativita as app
from ...state_keys import LIGHT_TIMER_OPTION
from ..base import BedController, ProfileExecution, require_controller
from ..cancellation import settled
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..lifecycle import ControllerSession
from . import state

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator


# HA reconnect budget, not a protocol delay or a required configuration ACK.
RECONNECT_GRACE_SECONDS = 1.0


@dataclass(frozen=True, slots=True)
class Link:
    client: BleakClient
    endpoint: BleakGATTCharacteristic


class AtivitaController(ProfileExecution[app.AtivitaProfile], BedController):
    def __init__(self, coordinator: AdjustableBedCoordinator, *, profile: str) -> None:
        super().__init__(coordinator)
        self.profile = app.PROFILES[profile]
        self.status = self.profile.new_status()
        self._audio_points = self.status.selected
        self._link: Link | None = None
        self._failed: Link | None = None
        self._routine: str | None = None
        self._routine_generation = 0
        previous = coordinator.capability_controller
        self._pending_layout = (
            previous._reported_layout | previous._pending_layout
            if isinstance(previous, AtivitaController)
            else set()
        )
        self._reported_layout: set[str] = set()
        self._layout_ready = asyncio.Event()

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.CHARACTERISTIC

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def controller_entity_discovery_complete(self) -> bool:
        # The stream has no end-of-configuration marker.
        return False

    @property
    def stop_session_token(self) -> object | None:
        return self._link

    @property
    def requires_connection_reset(self) -> bool:
        # Cleanup may still clear the failed bank before the next command reconnects.
        return self._failed is not None

    def _live(self, link: Link | None = None) -> Link:
        current = self._link
        if (
            current is None
            or link is not None
            and current is not link
            or self.client is not current.client
            or not current.client.is_connected
        ):
            raise BedNotConnectedError
        return current

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        if self._link is not None and self._link.client is client:
            return
        self.on_disconnect()
        self._pending_layout.update(self._reported_layout)
        self._reported_layout.clear()
        self._layout_ready.clear()
        self.status = self.profile.new_status()
        self._audio_points = self.status.selected
        endpoint = next(
            (
                char
                for service in client.services
                if service.uuid.lower() == wire.SERVICE
                for char in service.characteristics
                if char.uuid.lower() == wire.CHARACTERISTIC
            ),
            None,
        )
        if (
            endpoint is None
            or not {"notify", "indicate"}.intersection(endpoint.properties)
            or "write-without-response" not in endpoint.properties
        ):
            raise BedNotConnectedError("ativita_endpoint")
        self._link = link = Link(client, endpoint)
        try:
            await client.start_notify(
                endpoint, lambda sender, data: self._receive(link, sender, bytes(data))
            )
            self._live(link)
            start = asyncio.get_running_loop().time()
            await self._send(link, wire.clock(dt_util.now()), asyncio.Event(), startup=True)
            # Z1's independent admission delay starts 500 ms after subscription.
            due = start + (self.profile.config_delay_ms + self.profile.write_delay_ms) / 1000
            await self._send(link, wire.CONFIG, asyncio.Event(), startup=True, due=due)
        except BaseException:
            if self._link is link:
                self.on_disconnect()
            raise

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def async_after_connect(self, session: ControllerSession) -> None:
        # Prior reports can request a safety clear, never enable movement
        # or a routine on this link.
        link = self._live()
        if self._pending_layout:
            try:
                async with asyncio.timeout(RECONNECT_GRACE_SECONDS):
                    await self._layout_ready.wait()
            except TimeoutError:
                pass
            self._live(link)
        self._coordinator.cache_capability_controller(allow_partial=True)

    def on_disconnect(self) -> None:
        link = self._link
        self._link = self._failed = None
        self._layout_ready.set()
        # Retain only the control layout for offline entities and preflight.
        # The next subscription starts with fresh state and must prove its own gates.
        old = self.status
        self.status = self.profile.new_status()
        self.status.hidden = old.hidden.copy()
        self.status.directions = old.directions.copy()
        self.status.layout = old.layout
        self.status.limit = old.limit
        self.status.unit = old.unit
        self.status.packages = old.packages
        self.status.values["V"] = old.values["V"]
        self._audio_points = self.status.selected
        self._routine = None
        if link is not None and not self.profile.manual_light:
            self.forward_controller_state_updates(
                state.POWER["O"](None), state.OPTIONS["O"](None), LIGHT_TIMER_OPTION(None)
            )

    async def stop_notify(self) -> None:
        link = self._link
        self.on_disconnect()
        if link is not None and link.client is self.client and link.client.is_connected:
            await link.client.stop_notify(link.endpoint)

    def _receive(self, link: Link, sender: BleakGATTCharacteristic, data: bytes) -> None:
        if (
            self._link is not link
            or self.client is not link.client
            or not link.client.is_connected
            or sender.handle != link.endpoint.handle
        ):
            return
        self.forward_raw_notification(
            wire.CHARACTERISTIC, data, log_payload=not data.startswith(wire.RENAME)
        )
        key = self.status.receive(data)
        if key is None:
            return
        if key in ("M", "ME", "#", "&", "B", "V", "E", "L"):
            # ME identifies the second bank. Only M supplies its direction mask.
            if key == "ME" and "M" not in self._reported_layout:
                self._pending_layout.add("M")
                self._layout_ready.clear()
            self._reported_layout.add(key)
            self._pending_layout.discard(key)
            if not self._pending_layout:
                self._layout_ready.set()
        if key == "E":
            # A report updates both editors. Between reports a tap edits only its own.
            self._audio_points = self.status.selected
        updates = state.changed(self.status, key)
        if key == "O":
            # Re-evaluate light availability even before the first power report.
            updates.append(state.POWER["O"](self.status.enabled.get("O")))
        if key == "#" and not self.status.packages:
            # A later #P1 cannot revive a batch interrupted by #PN.
            self._routine_generation += 1
            self._routine = None
            updates.append(state.ROUTINE(None))
        self.forward_controller_state_updates(
            state.CAPABILITIES(tuple(sorted(self.status.hidden))), *updates
        )

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        if command.startswith(wire.RENAME):
            return {"redacted": True, "length": len(command), "command": "rename"}
        return super()._format_command_trace_payload(command)

    async def _send(
        self,
        link: Link,
        frame: bytes | Callable[[], bytes],
        cancel: asyncio.Event,
        *,
        due: float | None = None,
        startup: bool = False,
        check: Callable[[], None] | None = None,
    ) -> bool:
        """Admit once, on the original link. Only platform completion is expected."""
        delay = (
            self.profile.write_delay_ms / 1000
            if due is None
            else due - asyncio.get_running_loop().time()
        )
        if delay > 0:
            await asyncio.sleep(delay)
        async with self._ble_lock:
            self._live(link)
            if cancel.is_set():
                note_frame_skipped()
                return False
            if check:
                check()
            payload = frame if isinstance(frame, bytes) else frame()
            self._record_command_trace(
                wire.CHARACTERISTIC, payload, response=False, characteristic=link.endpoint
            )

            async def write() -> None:
                async with asyncio.timeout(self.profile.write_timeout):
                    await link.client.write_gatt_char(link.endpoint, payload, response=False)

                if not startup:
                    note_frame_written(cancel)

            try:
                await settled(write(), eager_start=True)
            except Exception:
                if self._link is link:
                    self._failed = link
                raise
            self._live(link)
            return True

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 300,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        for _ in range(repeat_count):
            if not await self._send(
                link, command, cancel_event or self._coordinator.cancel_command
            ):
                return

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        s = self.status
        return {
            "hidden": sorted(s.hidden),
            "dual": "ME" in s.directions,
            "program_limit": app.MODES[s.limit],
            "point_layout": s.layout,
            "audio_mode": s.values["V"],
            "quantum_unit": s.unit,
            "rename": s.rename,
            "routines": s.packages,
            "kenkobio": {
                "visible": "K" not in s.hidden,
                "enabled": s.enabled.get("Q"),
                "minutes": s.values.get("Q"),
            },
        }

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._controls())

    @property
    def held_control_options_require_live(self) -> bool:
        return True

    def _controls(self) -> dict[str, tuple[str, str]]:
        s = self.status
        if "M" in s.hidden or (self._link is not None and "M" in self._pending_layout):
            return {}
        return {
            f"{prefix}{axis}_{direction}": (bank, code)
            for bank, prefix in app.BANKS.items()
            if bank == "M" or bank in s.directions
            for axis, codes in app.AXES.items()
            for direction, code in zip(("up", "down"), codes, strict=True)
            if code in s.directions.get("M", wire.DIRECTIONS)
        }

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._controls():
            raise invalid("option_unavailable")
        if not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=LATCHED_HOLD_CEILING_MS)

    async def _clear(self, link: Link, bank: str) -> None:
        await self._send(link, wire.motion(bank), asyncio.Event())

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._live()
        bank, code = self._controls()[control]
        if self.status.active.get(bank) == code:
            await self._clear(link, bank)
            return
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        delay = self.profile.write_delay_ms / 1000
        deadline: float | None = None

        def start() -> None:
            nonlocal deadline
            self.validate_hold_control(control, duration_ms)
            deadline = loop.time() + self.leased_hold_ms(duration_ms) / 1000

        async def release() -> None:
            # Independent calls can overlap their pre-queue delays. A short tap's
            # clear is due relative to submission, even if the write was slow.
            due = loop.time() + delay
            if deadline is not None:
                due = min(due, deadline)
            await self._send(link, wire.motion(bank), asyncio.Event(), due=due)
            if (context := current_command_context()) is not None:
                context.cleanup_stop_sent = True
                context.cleanup_stop_session = (self._coordinator.connection_generation, link)
                resources = {f"motor:{app.BANKS[bank]}{axis}" for axis in app.AXES}
                context.cleanup_covers_motor = resources.__contains__

        async with self.releasing(release):
            if await self._send(link, wire.motion(bank, code), cancel, check=start):
                assert deadline is not None
                if loop.time() < deadline - delay:
                    try:
                        async with asyncio.timeout_at(deadline - delay):
                            await cancel.wait()
                    except TimeoutError:
                        pass

    async def _tap(self, control: str) -> None:
        count, _ = self.motor_pulse_settings()
        await self.hold_control(
            control, min(max(1, count) * self.profile.write_delay_ms, LATCHED_HOLD_CEILING_MS)
        )

    def _can_clear_left(self) -> bool:
        return "ME" in self.status.directions or "ME" in self._pending_layout

    async def _stop_bank(self, bank: str) -> None:
        if bank == "ME" and not self._can_clear_left():
            raise invalid("option_unavailable")
        await self._clear(self._live(), bank)

    async def stop_all(self) -> None:
        link = self._live()
        try:
            await self._clear(link, "M")
        finally:
            if self._link is link and self._can_clear_left():
                await self._clear(link, "ME")

    async def move_head_up(self) -> None:
        await self._tap("head_up")

    async def move_head_down(self) -> None:
        await self._tap("head_down")

    async def move_head_stop(self) -> None:
        await self._stop_bank("M")

    async def move_legs_up(self) -> None:
        await self._tap("legs_up")

    async def move_legs_down(self) -> None:
        await self._tap("legs_down")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_back_stop = move_head_stop
    move_legs_stop = move_head_stop
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_feet_stop = move_head_stop

    @property
    def supports_preset_flat(self) -> bool:
        return False

    async def preset_flat(self) -> None:
        raise NotImplementedError

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        controls = self._controls()
        specs: list[MotorControlSpec] = []
        for bank, prefix in app.BANKS.items():
            for axis in app.AXES:
                key = prefix + axis
                up, down = f"{key}_up", f"{key}_down"
                if up not in controls and down not in controls:
                    continue
                specs.append(
                    MotorControlSpec(
                        key,
                        f"{axis}_left" if prefix else axis,
                        lambda c, k=up: _bed(c)._tap(k),
                        lambda c, k=down: _bed(c)._tap(k),
                        lambda c, b=bank: _bed(c)._stop_bank(b),
                        available_fn=lambda c, a=up, b=down: (
                            a in c.held_control_options or b in c.held_control_options
                        ),
                        hold=ControllerMotorHoldSpec(up, down, press_hold_ms=None),
                        timed_move_fn=lambda c, upward, ms, a=up, b=down: c.hold_control(
                            a if upward else b, ms
                        ),
                    )
                )
        return tuple(specs)

    def _available(self, key: str) -> bool:
        s = self.status
        visible = s.hidden.isdisjoint
        # Manual light controls have a separate build gate. Routine fields
        # follow the receiver's flags even on Kenko Patto Relax.
        if key in ("WO", "O", "P") and not self.profile.manual_light:
            return False
        if key.startswith("W"):
            return visible(key[1:])
        if key == "F":
            return visible("BF")
        if key == "E":
            return visible("B")
        if key in ("audio_side", "audio_points"):
            return visible("V")
        if key in ("B", "C", "D", "N"):
            return visible("B" if key == "N" else "B" + key)
        if key in ("I", "H", "T", "J"):
            return visible("V" if key == "J" else "V" + key) and (key != "T" or s.values["V"] == 2)
        if key == "L":
            return visible(("L", "LField"))
        if key in ("O", "P"):
            return visible("O" + key)
        if key in ("U", "@U"):
            return visible(("U", key))
        return False

    def _check(self, key: str) -> None:
        if key == "WO" and not self.profile.manual_light:
            raise NotImplementedError
        if not self._available(key):
            raise invalid("option_unavailable")

    async def _set(self, key: str, value: int) -> None:
        self._check(key)
        s = self.status
        if key == "D" and not s.send_power:
            # A feedback echo can re-arm without a write. A changed HA value
            # is explicit input, even if no echo event preceded it.
            s.send_power = True
            if value == s.values["D"]:
                note_frame_skipped()
                return
        unit, modality = s.unit, s.values["V"]

        def check() -> None:
            self._check(key)
            if (
                key == "L"
                and unit != s.unit
                or key == "B"
                and value > app.MODES[s.limit]
                or key in ("H", "T")
                and modality != s.values["V"]
            ):
                raise invalid("option_unavailable")

        await self._send(
            self._live(),
            wire.setting("F" if key == "audio_side" else key, value),
            self._coordinator.cancel_command,
            check=check,
        )

    def _numbers(self) -> dict[str, int]:
        return {"B": app.MODES[self.status.limit], **app.LEVELS}

    async def _set_number(self, key: str, value: float, identity: str) -> None:
        if (
            state.level_key(key, self.status) != identity
            or not 1 <= value <= self._numbers()[key]
            or int(value) != value
        ):
            raise invalid("option_unavailable")
        await self._set(key, int(value))

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs: list[ControllerNumberSpec] = []
        for key, maximum in self._numbers().items():
            if self._available(key):
                identity = state.level_key(key, self.status)
                specs.append(
                    ControllerNumberSpec(
                        identity,
                        identity,
                        identity,
                        1,
                        maximum,
                        1,
                        lambda c, value, k=key, i=identity: _bed(c)._set_number(k, value, i),
                        card=state.CARDS[key],
                    )
                )
        return tuple(specs)

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        available = {spec.key for spec in self.controller_number_specs}
        keys = [f"controller_number_{key}" for key in state.LEVELS.values() if key not in available]
        if not self.supports_lights:
            keys.append("under_bed_lights")
        if not self.supports_massage_timer:
            keys.append("massage_timer")
        return tuple(keys)

    async def _select(self, key: str, option: str) -> None:
        options = state.labels(key, self.status)
        if option not in options:
            raise invalid("option_unavailable")
        value = (
            options.index(option) + 1
            if key in ("O", "F", "@U", "audio_side")
            else int(option.split()[0])
        )
        await self._set(key, value)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            ControllerSelectSpec(
                identity,
                identity,
                identity,
                state.labels(key, self.status),
                lambda c, option, k=key: _bed(c)._select(k, option),
                available_fn=lambda c, k=key: _bed(c)._available(k),
                card=state.CARDS[key],
            )
            for key, identity in state.OPTIONS.items()
            if self._available(key)
        )

    async def _point(self, group: str, index: int, on: bool) -> None:
        s = self.status
        self._check(group)
        layout = s.layout
        if index not in wire.POINTS[layout]:
            raise invalid("option_unavailable")

        def current() -> set[int]:
            return s.selected if group == "E" else self._audio_points

        original = current()
        selected = original | {index} if on else original - {index}
        selected = selected or original  # Clearing the only selected point re-emits it.

        link = self._live()
        submitted: set[int] | None = None

        def check() -> None:
            nonlocal submitted
            self._check(group)
            if layout != s.layout or current() != original:
                raise invalid("option_unavailable")
            # An equal pre-queue report is fine. Any later report wins.
            submitted = current()

        def apply(result: Delivery) -> None:
            if result != Delivery.SENT or self._link is not link or current() is not submitted:
                return
            if group == "E":
                s.selected = selected
                keys = state.POINTS
            else:
                self._audio_points = selected
                keys = state.AUDIO_POINTS
            self.forward_controller_state_updates(
                *(point(i in selected) for i, point in enumerate(keys))
            )

        with delivered(apply):
            await self._send(
                link, wire.points(layout, selected), self._coordinator.cancel_command, check=check
            )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        switches: list[ControllerSwitchSpec] = [
            ControllerSwitchSpec(
                identity,
                identity,
                lambda c, on, k=key: _bed(c)._set("W" + k, on),
                identity,
                available_fn=lambda c, k=key: _bed(c)._available("W" + k),
                card=state.CARDS[key],
            )
            for key, identity in state.POWER.items()
            if key not in ("G", "O") and self._available("W" + key)
        ]
        if self._available("N"):
            switches.append(
                ControllerSwitchSpec(
                    state.AUTOMATIC,
                    state.AUTOMATIC,
                    lambda c, on: _bed(c)._set("N", on),
                    state.AUTOMATIC,
                    available_fn=lambda c: _bed(c)._available("N"),
                    card=CARD_MASSAGE,
                )
            )
        for group, keys, prefix, placement in (
            ("E", state.POINTS, "ativita_", CARD_MASSAGE),
            ("audio_points", state.AUDIO_POINTS, "ativita_audio_", CARD_AUDIO),
        ):
            if not self._available(group):
                continue
            switches.extend(
                ControllerSwitchSpec(
                    identity,
                    identity if self.profile.named_points else f"{prefix}point_{index + 1}",
                    lambda c, on, i=index, k=group: _bed(c)._point(k, i, on),
                    identity,
                    available_fn=lambda c, i=index, k=group: (
                        _bed(c)._available(k) and i in wire.POINTS[_bed(c).status.layout]
                    ),
                    card=placement,
                )
                for index, identity in enumerate(keys)
                if index in wire.POINTS[self.status.layout]
            )
        switches.append(
            ControllerSwitchSpec(
                "ativita_alarm",
                "ativita_alarm",
                lambda c, on: _bed(c)._alarm_switch(on),
                state.POWER["G"],
            )
        )
        switches.extend(
            ControllerSwitchSpec(day, day, lambda c, on, i=i: _bed(c)._day_switch(i, on), day)
            for i, day in enumerate(state.DAYS)
        )
        return tuple(switches)

    @property
    def supports_massage(self) -> bool:
        return self._available("WB")

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_timer(self) -> bool:
        return self._available("C")

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.MINUTES)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in app.MINUTES:
            raise invalid("option_unavailable")
        await self._set("C", minutes)

    @property
    def supports_lights(self) -> bool:
        return self._available("WO")

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_lights

    async def lights_on(self) -> None:
        await self._set("WO", 1)

    async def lights_off(self) -> None:
        await self._set("WO", 0)

    @property
    def supports_light_timer(self) -> bool:
        return self._available("P")

    @property
    def light_timer_options(self) -> list[str]:
        return list(state.labels("P", self.status)) if self.supports_light_timer else []

    @property
    def light_timer_available_fn(self) -> Callable[[BedController], bool]:
        return lambda c: c.supports_light_timer

    async def set_light_timer(self, timer_option: str) -> None:
        await self._select("P", timer_option)

    @property
    def supports_device_rename(self) -> bool:
        return self.status.rename

    @property
    def device_rename_needs_live_validation(self) -> bool:
        return True

    def validate_device_rename(self, name: str) -> None:
        if not self.status.rename:
            raise invalid("option_unavailable")
        if not 1 <= len(wire.low_bytes(name)) <= self.profile.name_limit:
            raise invalid("okin_gateway_name", limit=self.profile.name_limit)

    async def rename_device(self, name: str) -> None:
        self.validate_device_rename(name)
        await self.write_command(wire.rename(name))

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(wire.clock(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(weekdays=True)

    async def _day_switch(self, index: int, on: bool) -> None:
        await self._day(self._live(), index, on)

    async def _day(self, link: Link, index: int, on: bool) -> bool:
        cancel = self._coordinator.cancel_command
        days = self.status.days

        def change() -> None:
            (days.add if on else days.discard)(index)

        if not await self._send(
            link, wire.setting("R" + wire.DAYS[index], on), cancel, check=change
        ):
            return False
        # A time report may clear the weekdays during the second admission delay.
        return await self._send(link, lambda: wire.setting("RRE", bool(days)), cancel)

    async def _alarm_time(self, link: Link, time: str, enable: bool) -> bool:
        if not (
            len(time) == 4
            and time.isascii()
            and time.isdigit()
            and int(time[:2]) < 24
            and int(time[2:]) < 60
        ):
            raise invalid("option_unavailable")
        cancel = self._coordinator.cancel_command
        now = dt_util.now()
        due = asyncio.get_running_loop().time() + self.profile.write_delay_ms / 1000

        if not await self._send(
            link,
            wire.alarm(time, enable=enable),
            cancel,
            due=due,
            check=None if enable else ALARM_WRITE_ADMISSION.get(),
        ):
            return False
        self.status.alarm_time = time
        return await self._send(link, wire.clock(now), cancel, due=due)

    async def _alarm_switch(self, on: bool) -> None:
        if on:
            await self._alarm_time(self._live(), self.status.alarm_time, True)
        else:
            await self._send(
                self._live(),
                wire.setting("WG", 0),
                self._coordinator.cancel_command,
                check=ALARM_WRITE_ADMISSION.get(),
            )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._live()
        time = f"{alarm.hour:02}{alarm.minute:02}"
        if not alarm.enabled:
            # A delayed off report may predate the last enable.
            await self._alarm_switch(False)
            if alarm.time_provided:
                await self._alarm_time(link, time, False)
            return
        if not await self._alarm_time(link, time, False):
            return
        for index in range(7):
            if not await self._day(link, index, index in alarm.weekdays):
                return
        await self._alarm_time(link, time, True)

    def _current_card(self) -> app.Routine:
        """Apply current controls as the app's optional stored overlay."""
        s = self.status

        ranges = {key: range(1, maximum + 1) for key, maximum in self._numbers().items()}
        valid = {
            **ranges,
            **app.TIMERS,
            "N": range(2),
            "O": range(1, len(app.COLORS) + 1),
            # A minute layout can also echo the shipped cards’ raw values.
            "L": (*app.QUANTICA[s.unit], *(r.quantum for r in app.ROUTINES.values() if r.quantum)),
        }

        def value(key: str) -> int:
            v = s.values[key]
            if v is None or v not in valid[key]:
                raise invalid("option_unavailable")
            return v

        return app.Routine(
            (value("N"), value("B"), value("D"), value("C")) if s.enabled.get("B") else None,
            value("L") if s.enabled.get("L") else None,
            (value("O"), value("P")) if s.enabled.get("O") else None,
            value("U") if s.enabled.get("U") else None,
            (value("I"), value("H"), value("J")) if s.enabled.get("V") else None,
        )

    async def _play(self, name: str) -> None:
        link = self._live()
        generation = self._routine_generation

        def current() -> bool:
            return self._link is link and self._routine_generation == generation

        def check() -> None:
            if not current() or not self.controller_button_available(f"ativita_{name}"):
                raise invalid("option_unavailable")

        check()
        stop = name == "free" or name == self._routine
        if stop:
            frames = app.STOP_ROUTINE
        else:
            card = self._current_card() if name == "current" else app.ROUTINES[name]
            frames = app.routine_frames(
                card, self.status.hidden, independent_mode=self.profile.independent_routine_mode
            )
        with self.sent_state(
            state.ROUTINE(None if stop else app.ROUTINE_NAMES[name]),
            is_current=current,
        ):
            self._routine = None
            for frame in frames:
                if not await self._send(link, frame, self._coordinator.cancel_command, check=check):
                    return
            if not stop and current():
                self._routine = name

    def controller_button_available(self, key: str) -> bool:
        if key.startswith("ativita_"):
            return self.status.packages and (key != "ativita_current" or self.profile.apply_current)
        return super().controller_button_available(key)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            ControllerButtonSpec(
                f"ativita_{key}",
                name,
                lambda c, k=key: _bed(c)._play(k),
                translation_key=f"ativita_{key}",
                card=CARD_PRESETS,
            )
            for key, name in app.ROUTINE_NAMES.items()
            if self.controller_button_available(f"ativita_{key}")
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        specs = [
            ControllerStateBinarySensorSpec(
                state.LIGHT_PROMPT, state.LIGHT_PROMPT, state.LIGHT_PROMPT, "mdi:lightbulb-alert"
            ),
            ControllerStateBinarySensorSpec(
                state.INFINITE, state.INFINITE, state.INFINITE, "mdi:infinity"
            ),
        ]
        if not self.profile.manual_light:
            specs.append(
                ControllerStateBinarySensorSpec(
                    "ativita_light",
                    "ativita_light",
                    state.POWER["O"],
                    "mdi:lightbulb",
                    entity_registry_enabled_default=True,
                    entity_category=None,
                )
            )
        return tuple(specs)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        result = [
            ControllerStateSensorSpec(
                key, key, key, icon, entity_registry_enabled_default=True, entity_category=None
            )
            for key, icon in ((state.MOTION["M"], "mdi:bed"), (state.TIME, "mdi:alarm"))
        ]
        if not self.profile.manual_light:
            result.extend(
                ControllerStateSensorSpec(
                    key,
                    key,
                    value,
                    icon,
                    entity_registry_enabled_default=True,
                    entity_category=None,
                )
                for key, value, icon in (
                    ("ativita_color", state.OPTIONS["O"], "mdi:palette"),
                    ("ativita_light_timer", LIGHT_TIMER_OPTION, "mdi:timer-outline"),
                )
            )
        if "ME" in self.status.directions:
            key = state.MOTION["ME"]
            result.append(
                ControllerStateSensorSpec(
                    key,
                    key,
                    key,
                    "mdi:bed",
                    entity_registry_enabled_default=True,
                    entity_category=None,
                )
            )
        if self.status.packages:
            result.append(
                ControllerStateSensorSpec(
                    state.ROUTINE,
                    state.ROUTINE,
                    state.ROUTINE,
                    "mdi:play",
                    entity_registry_enabled_default=True,
                    entity_category=None,
                )
            )
        return tuple(result)


def _bed(controller: BedController) -> AtivitaController:
    return require_controller(controller, AtivitaController)
