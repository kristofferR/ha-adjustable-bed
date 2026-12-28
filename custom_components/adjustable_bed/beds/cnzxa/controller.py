"""众信安智能设备 controls for the explicitly selected bed layout."""

from __future__ import annotations

import asyncio
import struct
from collections.abc import Mapping
from datetime import date
from functools import partial

from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_HIDDEN, CARD_MASSAGE, CARD_UTILITY
from ...codec import cnzxa as codec
from ...codec.cnzxa import Command as Op
from ...codec.cnzxa import Path
from ...command_scheduler import note_frame_skipped
from ...const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE
from ...errors import BedNotConnectedError, invalid
from ...profiles import cnzxa as app
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    POSITION_UNIT_DEGREES,
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    PositionNumberSpec,
    build_position_number_spec,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)
from . import state as st
from .controls import Mattress
from .protocol import Link
from .reports import Transfer, score


async def build_controller(ctx: BuildContext) -> Controller:
    key = ctx.data.get(CONF_PRODUCT_TYPE)
    profile = app.PROFILES.get(key) if isinstance(key, str) else None
    token = ctx.data.get(CONF_BLE_DEVICE_NAME)
    names = (ctx.advertisement_name, ctx.advertisement_local_name, ctx.live_device_name)
    if (
        not profile
        or not isinstance(token, str)
        or not app.matches(profile, token)
        or (any(names) and app.receiver(*names) != token)
    ):
        raise BedNotConnectedError("cnzxa_gatt")
    return Controller(ctx.coordinator, profile, token)


async def _button(key: str, controller: BedController) -> None:
    await require_controller(controller, Controller).press(key)


async def _release(_: BedController) -> None:
    """The release entity cancels the admitted hold, which owns cleanup."""


async def _confirm(controller: BedController) -> None:
    raise invalid("confirmation_required", action="change this bed setting")


async def _choose(key: str, controller: BedController, choice: str) -> None:
    await require_controller(controller, Controller).choose(key, choice)


async def _number(key: str, controller: BedController, value: float) -> None:
    await require_controller(controller, Controller).number(key, value)


async def _switch(key: str, controller: BedController, value: bool) -> None:
    await require_controller(controller, Controller).switch(key, value)


class Controller(Mattress):
    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return self.profile.frame

    @property
    def memory_slot_count(self) -> int:
        return 0

    async def _unsupported(self, memory_num: int = 0) -> None:
        note_frame_skipped()
        raise self.not_supported("relative motor commands or stored positions")

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    preset_memory = program_memory = _unsupported

    @property
    def supports_position_feedback(self) -> bool:
        return self.profile.frame

    @property
    def reports_angles(self) -> bool:
        return self.profile.frame

    @property
    def supports_direct_position_control(self) -> bool:
        return self.profile.frame

    @property
    def supports_combined_position_control(self) -> bool:
        return self.profile.frame

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        if not self.profile.frame:
            return ()
        return tuple(
            build_position_number_spec(axis, max_value=limit, unit=POSITION_UNIT_DEGREES)
            for axis, limit in app.LIMITS.items()
        )

    def validate_position_request(self, motor: str, position: float) -> None:
        if (
            not self.profile.frame
            or motor not in app.LIMITS
            or position not in range(app.LIMITS[motor] + 1)
        ):
            raise invalid("cnzxa_state")

    async def set_motor_position(self, motor: str, position: int) -> None:
        await self.set_motor_positions({motor: position})

    async def set_motor_positions(self, positions: Mapping[str, int]) -> None:
        link = self.live()
        frame = link.frame
        for motor, position in positions.items():
            self.validate_position_request(motor, position)
        if not positions:
            raise invalid("cnzxa_state")
        await self.delay(link, 0.5)
        target: dict[str, int] = {}

        def angles() -> bytes:
            nonlocal target
            # A handset report can change or invalidate the untouched axes while queued.
            target = {**frame.angles, **frame.pending, **positions}
            if target.keys() != app.LIMITS.keys() or (
                len(positions) < 3 and asyncio.get_running_loop().time() - frame.last_angles > 31
            ):
                raise invalid("cnzxa_state")
            for motor, position in target.items():
                self.validate_position_request(motor, position)
            return struct.pack("<3H", *(target[m] for m in app.LIMITS))

        def stage() -> None:
            frame.pressed = asyncio.get_running_loop().time()
            frame.pending = target

        try:
            await self.send(link, Op.ANGLES, build_data=angles, on_submit=stage)
        except BaseException:
            if frame.pending is target:
                frame.invalidate_positions()
            raise

    @property
    def supports_lights(self) -> bool:
        return self.profile.frame

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.profile.frame

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.profile.frame

    def frame_link(self) -> Link:
        if not self.profile.frame:
            raise self.not_supported("frame controls")
        return self.live()

    async def lights_on(self) -> None:
        await self.send(self.frame_link(), Op.LIGHT, bytes((0, 1)))

    async def lights_off(self) -> None:
        await self.send(self.frame_link(), Op.LIGHT, bytes(2))

    def require_frame_state(self, link: Link, *, settings: bool = False) -> None:
        now = asyncio.get_running_loop().time()
        if now - link.last_status > 31 or (settings and now - link.last_settings > 31):
            raise invalid("cnzxa_state")

    async def preset_flat(self) -> None:
        link = self.frame_link()
        self.require_frame_state(link)
        self.throttle(link, "flat", 1)
        if link.frame.scene == 3:
            await self.stop_all()
        else:
            await self.send(link, Op.SCENE, bytes([2]))

    async def scene(self, link: Link, selection: str | None) -> None:
        self.require_frame_state(link)
        frame = link.frame
        if selection is None:
            self.throttle(link, "scene", 1)
            if frame.running:
                await self.stop_all()
                return
            selection = frame.selection
            if selection is None:
                note_frame_skipped()
                return
        elif selection == frame.selection:
            note_frame_skipped()
            return

        def selected() -> None:
            frame.saved = self.saved_scene = selection
            self._coordinator.save_app_state(self)

        # Stop can end this command after its write has reached the bed.
        await self.send(link, Op.SCENE, bytes([app.SCENES[selection][0]]), on_write=selected)

    @property
    def supports_massage(self) -> bool:
        return self.profile.frame

    @property
    def auto_enable_massage(self) -> bool:
        return self.profile.frame

    @property
    def supports_massage_toggle_control(self) -> bool:
        return self.profile.frame

    @property
    def supports_massage_timer(self) -> bool:
        return self.profile.frame

    @property
    def massage_timer_options(self) -> list[int]:
        return [10, 20, 30] if self.profile.frame else []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in self.massage_timer_options:
            raise invalid("cnzxa_state")
        self.duration = minutes // 10
        self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(minutes))

    async def massage_toggle(self) -> None:
        link = self.frame_link()
        self.require_frame_state(link, settings=True)
        active = link.frame.massage_active(self.profile.key == "zxap2")
        if active is None or link.frame.scene is None:
            raise invalid("cnzxa_state")
        await self.send(
            link,
            Op.FRAME_MASSAGE,
            bytes(4)
            if active
            else codec.massage(self.duration, self.intensity, self.area, self.frequency),
        )

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.profile.frame:
            return None
        return AlarmCapability(
            weekdays=True, wake_actions=("wake_up", "wake_mode_1", "wake_mode_2")
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self.frame_link()
        choice = {"none": 0, "wake_up": 0, "wake_mode_1": 1, "wake_mode_2": 2}.get(
            alarm.wake_action
        )
        if choice is None:
            raise invalid("cnzxa_state")
        await self.send(
            link,
            Op.WAKE,
            codec.wake(alarm.enabled, alarm.hour, alarm.minute, alarm.weekdays, choice),
            on_write=lambda: self.refresh_wake(link),
        )

    def refresh_wake(self, link: Link) -> None:
        link.wake_read = False
        link.last_wake = max(link.last_wake, asyncio.get_running_loop().time() - 2)

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {"scene": self.saved_scene, "zone": self.zone}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        zone = state.get("zone")
        if type(zone) is int and zone in range(len(app.ZONES)):
            self.zone = zone
        saved = state.get("scene")
        if isinstance(saved, str) and saved in app.SCENES:
            self.saved_scene = saved

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons: list[ControllerButtonSpec] = []
        profile = self.profile
        key = profile.key

        def add(
            action: str,
            name: str,
            *,
            confirm: bool = False,
            kind: Kind = Kind.PRESET,
            hold: bool = False,
        ) -> None:
            press = partial(_button, action)
            spec = catalog_button(
                f"cnzxa_{action}",
                name,
                _confirm if confirm else press,
                kind=kind,
                requires_confirmation=confirm,
                enforce_confirmation=confirm,
                confirmed_press_fn=press if confirm else None,
                combine_sides=False,
                hold=ControllerHoldSpec(
                    action, start_delay_ms=2000, release_button_key="release_held_control"
                )
                if hold
                else None,
            )
            if spec:
                buttons.append(spec)

        if profile.double_stop:
            add(
                "consent",
                "Allow manual air adjustment for this connection",
                confirm=True,
                kind=Kind.EXTRA,
            )
        if profile.frame:
            for scene in app.SCENES:
                add(f"scene_{scene}", scene.replace("_", " ").capitalize())
            add("toggle", "Start or stop selected preset")
            add("cancel_wake", "Cancel wake-up", kind=Kind.EXTRA)
            if profile.mattress:
                for side in ("left", "right"):
                    for action, label in (
                        ("flat", "flatten mattress"),
                        ("fit", "fit mattress"),
                        ("traction", "waist traction"),
                        ("deep", "deep sleep"),
                        ("keep", "hold adjustment"),
                    ):
                        add(
                            f"{side}_{action}",
                            f"{side.title()} {label}",
                            confirm=action in ("deep", "keep"),
                        )
        elif profile.path in (Path.AIR, Path.HEATED) or profile.side:
            add("flat", "Flatten mattress", confirm=True)
            add("fit", "Fit mattress")
            add("keep", "Hold adjustment", confirm=True)
            if key not in app.LEGACY:
                add("deep", "Deep sleep", confirm=True)
            if key in ("classic", "hotel"):
                add("quick", "Quick fit")
            if key in (*app.LEGACY, "zxab2", "zxan", "zxan2") or profile.side:
                add("traction", "Waist traction", confirm=bool(profile.side))
            if key in app.LEGACY:
                add("massage", "Mattress massage", kind=Kind.MASSAGE)
                for setting in ("up", "down", "restore"):
                    add(
                        f"waist_{setting}_setting" if setting != "restore" else "waist_restore",
                        f"Waist calibration {setting}",
                        confirm=True,
                        kind=Kind.EXTRA,
                    )
            if key in ("classic", "zxah"):
                add("sore", "Pressure sore prevention", confirm=True)
            for action in profile.manual:
                zone, direction = action.split("_")
                add(
                    action,
                    f"{'Inflate' if direction == 'up' else 'Deflate'} {zone}",
                    hold=action in self.held_control_options,
                )
        if self.held_control_options:
            buttons.append(
                ControllerButtonSpec(
                    "release_held_control",
                    "Release",
                    _release,
                    translation_key="release_held_control",
                    combine_sides=False,
                    release_only=True,
                    card=CARD_HIDDEN,
                )
            )
        add("reset", "Reset factory settings", confirm=True, kind=Kind.EXTRA)
        return tuple(buttons)

    async def press(self, key: str) -> None:
        link = self.live()
        if key == "consent":
            link.manual_until = asyncio.get_running_loop().time() + 86400
        elif key == "reset":
            await self.reset(link)
        elif key == "cancel_wake":
            self.require_frame_state(link)
            if not link.frame.waking:
                raise invalid("cnzxa_state")
            await self.send(link, Op.CANCEL_WAKE, bytes([0]))
            self.refresh_wake(link)
        elif key == "toggle" or key.startswith("scene_"):
            await self.scene(link, None if key == "toggle" else key[6:])
        elif self.profile.mattress:
            side, action = key.split("_")
            self.require_frame_state(link, settings=action in ("deep", "keep"))
            status = link.frame.mattress.get(side)
            if status is None:
                raise invalid("cnzxa_state")
            index = 1 if side == "left" else 2
            if action in ("deep", "keep"):
                self.throttle(link, key, 0.8)
                if side not in link.mattress_flags:
                    raise invalid("cnzxa_state")
                deep, keep = link.mattress_flags[side]
                await self.send(
                    link,
                    Op.DEEP if action == "deep" else Op.MATTRESS_KEEP,
                    bytes((index, not (deep if action == "deep" else keep))),
                )
                return
            self.throttle(link, key, 1.1 if action == "flat" else 1.5)
            active = {
                "flat": status[0] == 1,
                "fit": status[0] in (3, 5) and status[1] != 3,
                "traction": status[1] == 3,
            }
            if active[action]:
                await self.send(link, Op.MATTRESS_STOP, bytes([index]))
            elif action == "traction":
                await self.send(link, Op.MATTRESS_TRACTION, bytes((index, 1, 1)))
            else:
                await self.send(
                    link, Op.MATTRESS_FLAT if action == "flat" else Op.MATTRESS_FIT, bytes([index])
                )
        else:
            await self.mattress_action(link, key)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            ControllerSelectSpec(
                st.SELECT[key],
                st.SELECT[key],
                st.SELECT[key],
                options,
                partial(_choose, key),
                card=CARD_MASSAGE if key in ("area", "frequency") else CARD_UTILITY,
            )
            for key, options in self.profile.choices.items()
        )

    async def choose(self, key: str, option: str) -> None:
        options = self.profile.choices.get(key, ())
        if option not in options:
            raise invalid("cnzxa_state")
        link = self.live()
        index = options.index(option)
        if key in ("area", "frequency"):
            if key == "area":
                self.area = option
            else:
                self.frequency = index + 1
            self.forward_controller_state_updates(st.SELECT[key](option))
            return
        with self.sent_state(st.SELECT[key](option), is_current=lambda: self.current(link)):
            if key == "zone":
                path = Path.FRAME if self.profile.frame else Path.HEATED
                await self.send(
                    link, *codec.clock(path, int(dt_util.now().timestamp()), index), path=path
                )
                link.zone = self.zone = index
                self._coordinator.save_app_state(self)
            elif key == "partition":
                await self.send(
                    link,
                    Op.PARTITION,
                    bytes([index + 1]),
                    path=Path.FRAME if self.profile.frame else Path.HEATED,
                )
            elif key == "heat":
                if index and (
                    link.error != 0 or asyncio.get_running_loop().time() - link.last_heat > 31
                ):
                    raise invalid("cnzxa_state")
                await self.send(link, Op.HEAT, codec.heat(index))
            elif key == "automatic":
                await self.automatic(link, option)
            elif key == "activity":
                await self.body(link, index > 0)
                if index:
                    await self.delay(link, 1)
                    await self.body_time(link, {"30": 0, "unlimited": 1, "60": 2}[option])
            elif key == "waist":
                await self.send(link, Op.FIT, bytes((self.profile.side or 0, 0, 4, 2 - index)))
            elif key == "timer":
                await self.flat_timer(link, option)
            elif key == "sore_interval":
                await self.sore_interval(link, int(option))
            elif key.endswith("_timer"):
                await self.send(
                    link, Op.MATTRESS_TIMER, bytes((1 if key == "left_timer" else 2, index, 0))
                )

    @property
    def numbers(self) -> dict[str, int]:
        if self.profile.frame:
            return {"intensity": 3}
        limits = {}
        if self.profile.key in (*app.MODERN, "classic", "zxah", "zxag") or self.profile.side:
            limits["strength"] = 4 if self.profile.side or self.profile.key in app.MODERN else 3
        if self.profile.key in app.LEGACY:
            limits["cycles"] = 3
        return limits

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                st.NUMBER[key],
                st.NUMBER[key],
                st.NUMBER[key],
                1,
                limit,
                1,
                partial(_number, key),
                card=CARD_MASSAGE if key == "intensity" else CARD_UTILITY,
            )
            for key, limit in self.numbers.items()
        )

    async def number(self, key: str, value: float) -> None:
        if value not in range(1, self.numbers.get(key, 0) + 1):
            raise invalid("cnzxa_state")
        link = self.live()
        level = int(value)
        if key == "intensity":
            self.intensity = level
            self.forward_controller_state_updates(st.NUMBER[key](level))
            return
        if key == "cycles":
            value_air = self.feedback(link)
            if not isinstance(value_air, st.Air):
                raise invalid("cnzxa_state")
            if self.profile.key == "hotel" or not value_air.cycles:
                if self.profile.key == "zxah":
                    raise invalid("cnzxa_state")
                self.cycles = level
                self.forward_controller_state_updates(st.NUMBER[key](level))
                return
            self.cycles = None
        with self.sent_state(st.NUMBER[key](level), is_current=lambda: self.current(link)):
            if key == "cycles":
                await self.send(link, Op.TRACTION, bytes((level, 0)))
            else:
                await self.strength(link, level)

    @property
    def switches(self) -> tuple[str, ...]:
        if self.profile.frame:
            return ("snore",)
        if self.profile.key == "zxam":
            return ("realtime",)
        if self.profile.key in app.LEGACY:
            return ("get_up",)
        if self.profile.key in ("zxag", "classic", "zxah") or (
            self.profile.key.startswith("zxai") and self.profile.side
        ):
            return ("automatic_air",)
        return ()

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return tuple(
            ControllerSwitchSpec(
                st.SWITCH[key], st.SWITCH[key], partial(_switch, key), st.SWITCH[key]
            )
            for key in self.switches
        )

    async def switch(self, key: str, enabled: bool) -> None:
        if key not in self.switches:
            raise invalid("cnzxa_state")
        link = self.live()
        with self.sent_state(st.SWITCH[key](enabled), is_current=lambda: self.current(link)):
            if key == "snore":
                await self.send(link, Op.ANTI_SNORE, bytes([enabled]))
            elif key == "get_up":
                await self.send(link, Op.GET_UP, bytes([enabled]))
            elif key == "realtime":
                await self.send(link, Op.REALTIME, bytes((60 if enabled else 0, 0)))
                link.realtime = enabled
                if enabled:
                    self.schedule(link, "realtime", 60, Op.REALTIME, bytes(2))
                elif timer := link.timers.pop("realtime", None):
                    timer.cancel()
            else:
                self.throttle(link, "auto", 1.1 if self.profile.key in app.LEGACY else 0.8)
                await self.auto(link, self.feedback(link), enabled)
                await self.delay(link, 0.5)
                await self.body(link, enabled)

    @property
    def sides(self) -> tuple[st.SleepSide, ...]:
        return (
            ("left", "right")
            if self.profile.frame or self.profile.path == Path.DUAL or self.profile.key == "zxao"
            else (None,)
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            sleep_flag_binary_sensor_spec("bed_presence", st.PRESENCE[s], st.PRESENCE[s], s)
            for s in self.sides
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = []
        if self.profile.key != "zxao":
            specs.append(
                ControllerStateSensorSpec(
                    st.STATUS,
                    st.STATUS,
                    st.STATUS,
                    "mdi:bed",
                    attribute_keys=(st.SETTINGS, st.PRESSURE),
                    entity_registry_enabled_default=True,
                )
            )
        if self.profile.path in (Path.HEATED, Path.MONITOR, Path.FRAME):
            for s in self.sides:
                specs.extend(
                    (
                        sleep_rate_sensor_spec(
                            "heart_rate",
                            st.HEART[s],
                            st.HEART[s],
                            s,
                            has_unit=False,
                            attribute_keys=(st.VITALS[s],),
                        ),
                        sleep_rate_sensor_spec(
                            "breathing_rate", st.BREATH[s], st.BREATH[s], s, has_unit=False
                        ),
                    )
                )
        if self.profile.frame:
            specs.append(
                ControllerStateSensorSpec(
                    st.WAKE,
                    st.WAKE,
                    st.WAKE,
                    "mdi:alarm",
                    attribute_keys=(st.WAKE_DAYS, st.WAKE_KIND),
                )
            )
        if self.profile.path != Path.DUAL:
            specs.append(
                ControllerStateSensorSpec(
                    st.REPORT, st.REPORT, st.REPORT, "mdi:sleep", attribute_keys=(st.SCORE,)
                )
            )
        return tuple(specs)

    async def report(
        self, period: str, sleeper: str, when: date | None, day: int
    ) -> JsonObjectType:
        link = self.live()
        modern = self.profile.reports
        when = when or dt_util.now().date()
        if (
            link.report_interrupted
            or link.transfer
            or link.realtime
            or not 2000 <= when.year <= 2255
        ):
            raise invalid("cnzxa_report")
        if modern:
            if (
                period not in ("day", "week", "month")
                or (link.partition == 1 and sleeper != "single")
                or (link.partition == 2 and sleeper == "single")
            ):
                raise invalid("cnzxa_report")
        elif (
            self.profile.path == Path.DUAL
            or sleeper != "single"
            or period not in ("daily", "hourly")
            or (period == "daily" and self.profile.key not in (*app.LEGACY, "zxag"))
        ):
            raise invalid("cnzxa_report")
        path = Path.HEATED if self.profile.key in ("zxaa", "zxab", "zxab2") else self.profile.path
        job = link.transfer = Transfer(path)

        async def send(op: Op, data: bytes) -> None:
            await self.send(link, op, data, path=path, on_submit=lambda: job.arm(op, data))

        async def stop(op: Op, data: bytes) -> None:
            if self.current(link):
                await self.send(link, op, data, path=path, cleanup=True)

        complete = False
        try:
            if modern:
                left = 1 if self.profile.frame else 2
                position = {"left": left, "right": 3 - left, "single": 3}[sleeper]
                operation = job.modern(
                    send,
                    position,
                    {"day": 1, "month": 2, "week": 3}[period],
                    when,
                    self.token in ("ZXAO", "ZXAP", "ZXAP_ZXAN"),
                )
            else:
                operation = job.archive(send, stop, day, period == "daily")
            result = await cancellable(operation, self._coordinator.cancel_command)
            complete = True
            self.live(link)
            value = result.get("report")
            self.forward_controller_state_updates(
                st.REPORT("Received" if result.get("available", True) else "No data"),
                st.SCORE(score(value) if isinstance(value, str) else None),
            )
            return result
        except TimeoutError:
            raise invalid("cnzxa_report") from None
        finally:
            link.transfer = None
            # Packages have no unique request identifier. A late reply must not
            # become the first packet of a new report on the same subscription.
            if not complete and self.current(link):
                link.report_interrupted = True
                self._coordinator.hass.async_create_task(
                    self._coordinator.async_recover_unresponsive_session(lambda: self.current(link))
                )
