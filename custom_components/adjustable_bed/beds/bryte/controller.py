"""Bryte Balance mattress controls over the validated local session."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from typing import TYPE_CHECKING, Any

from homeassistant.const import PERCENTAGE
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from ...card import CARD_FIRMNESS
from ...codec import bryte as wire
from ...codec.bryte import Side
from ...command_scheduler import copy_context_without_command, note_frame_skipped
from ...errors import BedNotConnectedError, invalid
from ...profiles import bryte as app
from ..base import BedController, require_controller
from ..cancellation import cancellable, settled
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from .operations import Activity, Operations, Playback, StopTarget
from .services import preview_resource
from .session import Link
from .state import PACKAGE, REACHABLE, RECOVERY, REPORTING, SENSORS, SURFACES

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession


def _bed(ctrl: BedController) -> BryteController:
    return require_controller(ctrl, BryteController)


def _sides(side: Side) -> tuple[Side, ...]:
    return (Side.LEFT, Side.RIGHT) if side == Side.BOTH else (side,)


def _percent(values: Sequence[int]) -> int:
    return (sum(values) // 8 + 2) // 5 * 5


class BryteController(BedController):
    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: Link | None = None
        self._broadcasts = wire.Receiver()
        self._ops = Operations()
        self._saved: dict[Side, tuple[int, ...]] = {}
        self._preview: dict[Side, tuple[int, ...]] = {}
        self._waiting: dict[tuple[Side, int], Callable[[wire.Operation], None]] = {}
        self._timers: dict[tuple[Side, int], tuple[Playback | None, asyncio.TimerHandle]] = {}
        self._premium = False
        self._details: dict[str, object] = {}

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_clock_sync(self) -> bool:
        return True

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.route.writer if self._link else app.V4.writer

    @property
    def stop_session_token(self) -> object | None:
        return self._link

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return dict(self._details)

    def _format_command_trace_payload(self, command: bytes) -> None:
        return None

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        return {side.name: list(row) for side, row in self._saved.items()}

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        for side in SURFACES:
            row = state.get(side.name)
            if (
                isinstance(row, list)
                and len(row) == 8
                and all(type(x) is int and 0 <= x <= 100 for x in row)
            ):
                self._saved[side] = tuple(row)

    def _live(self) -> Link:
        if not self._link or not self._link.ready:
            raise BedNotConnectedError()
        self._link.check()
        return self._link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if not client:
            raise BedNotConnectedError()
        if self._link:
            self._live()
            return
        data = self._coordinator.entry.data
        if data.get("product_type") not in app.MODELS or not data.get("bryte_serial"):
            raise invalid("bryte_receiver")
        link = Link(
            client,
            self.ble_lock,
            lambda: self._link is link and self.client is client,
            self._broadcast,
        )
        self._link = link
        try:
            await link.open(
                data["bryte_serial"],
                data.get("bryte_license", ""),
                data.get("bryte_environment", "prod"),
            )
            self.forward_controller_state_updates(
                RECOVERY(link.recovery), REACHABLE(link.reachable)
            )
        except BaseException as err:
            if self._link is link:
                self.on_disconnect()
                await settled(link.close())
            if isinstance(err, ValueError):
                raise invalid("bryte_reply") from None
            raise

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self._live()
        session.store_device_info("Bryte", self._coordinator.entry.data["product_type"])
        ids = (30, 32) if link.firmware >= (3, 6) else (30,)
        info = wire.fields(await link.exchange(wire.information(*ids)))
        self._package(info)
        if (clock := info.get(30)) is not None:
            if len(clock) != 4:
                raise invalid("bryte_reply")
            now = int(dt_util.utcnow().timestamp())
            if abs(now - int.from_bytes(clock)) > 30:
                await link.exchange(wire.clock(now))

    async def async_after_connect(self, session: ControllerSession) -> None:
        # The session is already validated. A missing or corrupt activity list
        # can be retried with Refresh without reopening the channel.
        try:
            await self.refresh(startup=True)
        except ServiceValidationError:
            self._live()
            self._details["activity_refresh_failed"] = True

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    def _package(self, info: dict[int, bytes]) -> None:
        name = info.get(32, b"").decode("latin1")
        known = self._coordinator.entry.data.get("bryte_registered", False)
        self._premium = known and name != "standard"
        self.forward_controller_state_updates(
            PACKAGE(("premium" if self._premium else "standard") if known else None)
        )

    async def stop_notify(self) -> None:
        link = self._link
        self.on_disconnect()
        if link:
            await link.close()

    def on_disconnect(self) -> None:
        if self._link:
            self._link.invalidate()
        self._link = None
        self._premium = False
        self._clear_operations()
        self._broadcasts = wire.Receiver()
        self._details.clear()

    def _clear_operations(self) -> None:
        self._ops.clear()
        self._preview.clear()
        for _, timer in self._timers.values():
            timer.cancel()
        self._timers.clear()
        self._waiting.clear()

    async def _confirmed_exchange(
        self,
        side: Side,
        code: int,
        request: wire.Request,
        cancel: asyncio.Event,
        *,
        timeout: float = app.RESPONSE_TIMEOUT,
        playback: tuple[str | None, str | None] | None = None,
    ) -> bytes:
        # Only the ACK tells us the numeric ID. Retain the latest matching
        # report per ID so a late completion for old content cannot replace it.
        seen: dict[int, wire.Operation] = {}

        def observe(row: wire.Operation) -> None:
            if playback and Playback(row.identifier, side, *playback).matches(row):
                seen[row.identifier] = row

        key = side, code

        def acknowledged(data: bytes) -> None:
            # Install the assigned ID before a following report can reuse it.
            if not data or self._waiting.get(key) is not observe:
                return
            expected = None
            if playback:
                identifier = data[0]
                expected = Playback(identifier, side, *playback)
                # A one-sided start can receive a report covering both surfaces.
                previous = {target: self._ops.motion(target) for target in SURFACES}
                self._ops.acknowledge_player(expected, seen.get(identifier))
                for target, motion in previous.items():
                    if motion != self._ops.motion(target):
                        self._publish_motion(target)
                if identifier in seen:
                    return
            self._confirmation(side, code, start=True, expected=expected)

        self._confirmation(side, code, start=False)
        self._waiting[key] = observe
        try:
            data = await self._live().exchange(request, cancel, timeout=timeout, on_ack=acknowledged)
            if not data:
                raise invalid("bryte_reply")
            return data
        finally:
            if self._waiting.get(key) is observe:
                del self._waiting[key]

    def _confirmation(
        self, side: Side, code: int, *, start: bool, expected: Playback | None = None
    ) -> None:
        key = side, code
        if timer := self._timers.pop(key, None):
            timer[1].cancel()
        if not start:
            self._waiting.pop(key, None)
            return

        def expired() -> None:
            self._timers.pop(key, None)
            for target in _sides(side):
                surface = SURFACES[target]
                self.forward_controller_state_updates(
                    (surface.adjustment if code == wire.QUICK else surface.motion)("unconfirmed")
                )

        self._timers[key] = (
            expected,
            asyncio.get_running_loop().call_later(app.CONFIRM_TIMEOUT, expired),
        )

    def _publish_motion(self, side: Side) -> None:
        surface = SURFACES[side]
        motion = self._ops.motion(side)
        if motion is None:
            name = "idle"
        elif motion.state == wire.STOPPING:
            name = "stopping"
        else:
            name = {
                wire.WAVE: "wake_wave",
                wire.TIMELINE: "timeline",
                wire.WAKE: "wake_motion",
            }[motion.code]
        self.forward_controller_state_updates(
            surface.motion(name),
            surface.remaining(motion.remaining if motion else None),
            surface.duration(motion.duration if motion else None),
        )

    def _update(self, reports: list[wire.Operation], *, broadcast: bool) -> list[Activity]:
        if broadcast and not reports:
            return []
        stops = self._ops.update(reports)
        both_requested = (Side.BOTH, wire.QUICK) in self._waiting or (
            Side.BOTH,
            wire.QUICK,
        ) in self._timers
        for side in Side:
            # A broadcast must match the requested side exactly. A refresh consults
            # the surviving cache (including BOTH), even on a missing record.
            quick = (
                next(
                    (
                        row
                        for row in reports
                        if row.code == wire.QUICK
                        and (row.side == side or (both_requested and row.side == Side.BOTH))
                    ),
                    None,
                )
                if broadcast
                else self._ops.first(side, wire.QUICK)
            )
            if quick or not broadcast:
                self._confirmation(side, wire.QUICK, start=False)
            key = side, wire.TIMELINE
            for row in reports:
                if row.code != wire.TIMELINE:
                    continue
                if row.side in (side, Side.BOTH) and (observe := self._waiting.get(key)):
                    observe(row)
                if (timer := self._timers.get(key)) and (expected := timer[0]):
                    # A new owner of the ID also retires the earlier timeout.
                    if expected.matches(row) or (
                        expected.identifier == row.identifier
                        and row.state in (wire.STARTING, wire.RUNNING)
                    ):
                        self._confirmation(side, wire.TIMELINE, start=False)
            if side == Side.BOTH:
                continue
            surface = SURFACES[side]
            self._publish_motion(side)
            if quick and (adj := quick.adjustment):
                status = {
                    1: "waiting",
                    2: "starting",
                    3: "adjusting",
                    4: "stopping",
                    5: "completed",
                }.get(quick.state, "error")
                self.forward_controller_state_updates(
                    surface.adjustment(status),
                    surface.estimate(adj.estimate),
                    surface.start(adj.start),
                    surface.end(adj.end),
                    surface.targets(adj.targets),
                    surface.saved(adj.saved),
                )
            elif not broadcast:
                self.forward_controller_state_updates(
                    surface.adjustment("idle"),
                    surface.estimate(None),
                    surface.start(None),
                    surface.end(None),
                    surface.targets(None),
                    surface.saved(None),
                )
        return stops

    def _broadcast(self, data: bytes) -> None:
        link = self._live()
        kind = data[0]
        if kind in (16, 19, 20):
            if not (reply := self._broadcasts.feed(data)):
                return
            if kind == 16:
                self._settings_report(wire.fields(reply.data))
            elif kind == 19:
                self._details["sensor_count"] = len(wire.sensor_values(reply.data))
            else:
                for activity in self._update(wire.operations(reply.data), broadcast=True):
                    self._queue(link, partial(self._release_marked, link, activity))
        elif kind in (2, 5) and len(data) >= 3:
            surface = SURFACES[Side.LEFT if data[1] == 0 else Side.RIGHT]
            if kind == 2:
                self.forward_controller_state_updates(
                    *(
                        key(value)
                        for key, value in zip(surface.pressures, wire.pressure(data), strict=True)
                    )
                )
            else:
                self.forward_controller_state_updates(surface.occupancy(wire.surface(data[2])))
        elif kind == 28:
            system, left, lt, right, rt = wire.climate(data)
            self._details["climate_level"] = system
            for side, mode, temp in ((Side.LEFT, left, lt), (Side.RIGHT, right, rt)):
                surface = SURFACES[side]
                self.forward_controller_state_updates(surface.mode(mode), surface.temperature(temp))
        elif kind == 25 and data[1:2] == b"\x01":
            self._clear_operations()
            self._queue(link, self.refresh)
        elif kind in (18, 22):
            self._details["last_event"] = "restart" if kind == 18 else "reset"
            self._clear_operations()
            if kind == 22:
                self._saved.clear()
                self._coordinator.save_app_state(self)
        elif kind == 34 and len(data) >= 5:
            self._details["service_lifecycle"] = list(data[1:5])

    def _settings_report(self, settings: dict[int, bytes]) -> None:
        if 10 in settings:
            self.forward_controller_state_updates(RECOVERY(settings[10].lower() == b"yes"))
        if 6 in settings:
            self._details["environment"] = app.environment(settings)[0]
        if 5 in settings:
            self._details["firmware_tag"] = settings[5].decode("latin1")

    def _queue(self, link: Link, action: Callable[[], Any]) -> None:
        async def run(ctrl: BedController) -> None:
            if ctrl is self and self._link is link:
                await action()

        async def ordered() -> None:
            await self._coordinator.async_execute_controller_command(
                run,
                cancel_running=False,
                resource="configuration",
                admit_if=lambda: self._link is link,
            )

        copy_context_without_command().run(self._coordinator.hass.async_create_task, ordered())

    async def _release_marked(self, link: Link, activity: Activity) -> None:
        key = activity.row.key
        await link.exchange(
            wire.stop(*key), asyncio.Event(), admit=lambda: self._ops.active.get(key) is activity
        )

    async def refresh(self, *, startup: bool = False) -> None:
        link = self._live()
        data = await link.exchange(
            wire.REFRESH, None if startup else self._coordinator.cancel_command
        )
        try:
            reports = wire.operations(data)
        except ValueError:
            raise invalid("bryte_reply") from None
        self._details.pop("activity_refresh_failed", None)
        for activity in self._update(reports, broadcast=False):
            await self._release_marked(link, activity)

    async def sync_clock(self) -> None:
        await self._live().exchange(
            wire.clock(int(dt_util.utcnow().timestamp())), self._coordinator.cancel_command
        )

    async def _stop_surface(self, side: Side) -> None:
        def acknowledged(_: bytes) -> None:
            self._ops.retire_surface(side)
            for target in Side if side == Side.BOTH else (side,):
                self._confirmation(target, wire.TIMELINE, start=False)
            for target in _sides(side):
                self._publish_motion(target)

        await self._live().exchange(wire.surface_stop(side), asyncio.Event(), on_ack=acknowledged)

    async def stop_all(self) -> None:
        await self._stop_surface(Side.BOTH)

    async def stop_motion(
        self, side: Side, *, wake_only: bool = False, device: str | None = None
    ) -> None:
        link = self._live()
        # Select each surface before sending anything. Both can refer to the
        # same whole-bed operation, and the first ACK can change the cache.
        selected: dict[tuple[int, int], StopTarget] = {}
        for target in _sides(side):
            if device is not None:
                op = self._ops.player(target, device or link.serial)
            elif wake_only:
                op = self._ops.motion(target, wake_only=True)
            else:
                op = (
                    self._ops.first(target, wire.WAVE)
                    or self._ops.player(target)
                    or self._ops.first(target, wire.WAKE)
                )
            if op and (isinstance(op, Playback) or op.state in (wire.STARTING, wire.RUNNING)):
                selected[op.key] = op if isinstance(op, Playback) else self._ops.active[op.key]
        if not selected:
            raise invalid("bryte_no_motion")
        for target_op in selected.values():
            if self._live() is not link:
                raise invalid("bryte_no_motion")
            await self._stop_operation(link, target_op)

    async def _stop_operation(self, link: Link, target: StopTarget) -> None:
        op = target.row if isinstance(target, Activity) else target
        request = wire.stop(*op.key)
        if op.key[1] != wire.TIMELINE:
            await link.exchange(
                request, asyncio.Event(), admit=partial(self._ops.should_stop, target)
            )
            return

        # Match completion on the acknowledged side, but time out every reported surface.
        expected = target.start if isinstance(target, Activity) else target
        if expected is None:
            expected = Playback(op.identifier, op.side, op.content, op.device)
        key = op.side, wire.TIMELINE
        seen = False

        def observe(row: wire.Operation) -> None:
            nonlocal seen
            if expected.matches(row):
                seen = True

        def admit() -> bool:
            if not self._ops.should_stop(target):
                return False
            self._confirmation(*key, start=False)
            self._waiting[key] = observe
            return True

        def acknowledged(_: bytes) -> None:
            if self._waiting.get(key) is observe and self._ops.current(target):
                self._ops.retire_player(op.identifier)
                if not seen:
                    self._confirmation(*key, start=True, expected=expected)

        try:
            await link.exchange(request, asyncio.Event(), admit=admit, on_ack=acknowledged)
        finally:
            if self._waiting.get(key) is observe:
                del self._waiting[key]

    async def play(
        self, side: Side, content_id: str, duration: int, timeline: str, device: str = ""
    ) -> None:
        link = self._live()
        identity = device or link.serial
        previous = self._ops.player(side, identity)
        if previous and previous.content == content_id:
            return
        if not timeline.strip() and not link.reachable:
            raise invalid("bryte_content")
        try:
            request = wire.timeline(
                side,
                duration,
                content_id,
                identity,
                None if link.reachable else timeline,
                compress=link.firmware >= (2, 3, 6),
            )
        except ValueError, OverflowError:
            raise invalid("bryte_content") from None
        if previous:
            if isinstance(previous, wire.Operation) and previous.state != wire.RUNNING:
                raise invalid("bryte_timeline_busy")
            await self.stop_motion(side, device=identity)
        data = await self._confirmed_exchange(
            side,
            wire.TIMELINE,
            request,
            self._coordinator.cancel_command,
            timeout=app.TIMELINE_TIMEOUT,
            playback=(content_id, identity),
        )
        self._details["timeline_operation"] = data[0]

    def _check_firmness(self, side: Side, values: Sequence[int]) -> None:
        self._live()
        if len(values) != 8 or not all(
            type(value) is int and 0 <= value <= 100 for value in values
        ):
            raise invalid("bryte_firmness")
        if len(set(values)) > 1 and not self._premium:
            raise invalid("bryte_feature")
        if any(self._ops.motion(target) or self._ops.player(target) for target in _sides(side)):
            raise invalid("bryte_busy")

    async def adjust(
        self, side: Side, values: Sequence[int], *, restore: bool = False, code: str = "default"
    ) -> None:
        link = self._live()
        self._check_firmness(side, values)
        if not restore and link.firmware < (2, 3):
            raise invalid("bryte_feature")
        cancel = self._coordinator.cancel_command
        if not restore:
            await cancellable(asyncio.sleep(app.PREVIEW_DELAY), cancel)
            self._check_firmness(side, values)
        request = wire.quick(side, values, code, restore=restore)
        with self.sent_state(
            *(SURFACES[key].firmness(_percent(values)) for key in _sides(side)),
            is_current=lambda: self._link is link,
        ):
            data = await self._confirmed_exchange(side, wire.QUICK, request, cancel)
        self._details["firmness_operation"] = data[0]
        for target in _sides(side):
            self._preview[target] = tuple(values)

    async def set_level(self, side: Side, value: float) -> None:
        current = self._preview.get(side, self._saved.get(side, (50,) * 8))
        change = min(100 - max(current), max(-min(current), int(value) - _percent(current)))
        await self.adjust(side, [v + change for v in current])

    async def firmness(
        self,
        side: Side,
        mode: str,
        values: Sequence[int] = (),
        *,
        target: int = 50,
        level: float | None = None,
        code: str = "default",
    ) -> None:
        if mode in ("preview", "restore"):
            if mode == "restore" and not values:
                saved = {self._saved.get(key) for key in _sides(side)}
                if len(saved) != 1 or None in saved:
                    raise invalid("bryte_no_saved")
                values = self._saved[_sides(side)[0]]
            await self.adjust(side, values, restore=mode == "restore", code=code)
            return
        link = self._live()
        targets = (target,) * 8 if mode in ("equalize", "accentuate") else values
        self._check_firmness(side, targets)
        if link.reachable:
            await cancellable(asyncio.sleep(app.SAVE_DELAY), self._coordinator.cancel_command)
            self._check_firmness(side, targets)
        if mode in ("equalize", "accentuate"):
            await link.exchange(
                wire.adaptive(side, target, level), self._coordinator.cancel_command
            )
        else:
            with self.sent_state(
                *(SURFACES[key].firmness(_percent(values)) for key in _sides(side)),
                is_current=lambda: self._link is link,
            ):
                await link.exchange(wire.zones(side, values), self._coordinator.cancel_command)
            for key in _sides(side):
                self._preview[key] = self._saved[key] = tuple(values)
            self._coordinator.save_app_state(self)

    def _wake_supported(self, *, offset: bool = False) -> bool:
        return self._premium and (not offset or self._live().firmware >= (3, 8))

    async def preferences(self, side: Side, settings: Mapping[str, Any]) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        system = [
            wire.setting(key, settings[name])
            for key, name in ((4, "bed_name"), (2, "time_zone"))
            if name in settings
        ]
        rows: list[bytes] = []
        if "profile" in settings:
            rows.append(wire.setting(6, settings["profile"]))
        for name, value in settings.items():
            if name in ("wake_assist", "wake_surface", "offset") and not self._wake_supported(
                offset=name == "offset"
            ):
                raise invalid("bryte_feature")
            if name == "offset":
                rows.append(wire.wake_offset(value * 60))
            elif name == "wake_assist":
                rows.append(wire.setting(15, value))
            elif name == "wake_surface":
                rows.append(wire.setting(10, 2 if value == "wave" else 1))
            elif name == "adaptive":
                rows.append(wire.setting(1, value))
            elif name == "mode":
                rows.append(wire.setting(19, ("zones", "equalize", "accentuate").index(value) + 1))
        if "days" in settings:
            rows.extend(wire.schedule([(v["day"], v["wake"], v["bed"]) for v in settings["days"]]))
        if "privacy" in settings:
            rows.append(wire.setting(2, settings["privacy"]))
        if "country" in settings or "profile" in settings:
            rows.append(wire.setting(22, settings.get("country", "US")))
        if not system and not rows:
            raise invalid("bryte_preferences")
        if link.reachable or set(settings) != {"days"}:
            await cancellable(asyncio.sleep(app.SAVE_DELAY), cancel)
        if system:
            await link.exchange(
                wire.Request(wire.Command.SYSTEM_SETTINGS, b"".join(system)), cancel
            )
        if rows:
            updates = []
            for key in _sides(side):
                if "offset" in settings:
                    updates.append(SURFACES[key].offset(str(settings["offset"])))
                if "wake_assist" in settings:
                    updates.append(SURFACES[key].wake(settings["wake_assist"]))
            if "profile" in settings:
                await self.stop_all()
            with self.sent_state(*updates, is_current=lambda: self._link is link):
                await link.exchange(wire.side_settings(side, rows), cancel)
            if "profile" in settings:
                self._clear_operations()
                await self.refresh()

    @property
    def _developer(self) -> bool:
        return self._coordinator.entry.data.get("bryte_developer") is True

    async def reporting(self, enabled: bool) -> None:
        if not self._developer:
            raise invalid("bryte_feature")
        link = self._live()
        with self.sent_state(REPORTING(enabled), is_current=lambda: self._link is link):
            await link.exchange(wire.reporting(enabled), self._coordinator.cancel_command)

    async def control(self, side: Side, action: str) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        if action == "stop_motion" or action == "stop_wake":
            await self.stop_motion(side, wake_only=action == "stop_wake")
        elif action == "stop_surface":
            await self._stop_surface(side)
        elif action == "refresh":
            await self.refresh()
        elif action == "package" and link.firmware >= (3, 6):
            self._package(wire.fields(await link.exchange(wire.information(32), cancel)))
        elif action == "restart":
            await link.exchange(wire.RESTART, cancel)
        elif action in ("reset_side", "reset"):
            await self.stop_all()
            await link.exchange(wire.RESET if action == "reset" else wire.reset_side(side), cancel)
            self._clear_operations()
            for target in _sides(Side.BOTH if action == "reset" else side):
                self._saved.pop(target, None)
            self._coordinator.save_app_state(self)
        elif self._developer and action == "bed_info":
            self._settings_report(
                wire.fields(await link.exchange(wire.read_settings(6, 5), cancel))
            )
        elif self._developer and action in ("occupied", "empty"):
            await link.exchange(wire.occupancy(side, action == "occupied"), cancel)
        elif (
            self._developer and action in ("rebalance", "disable_rebalancing") and side != Side.BOTH
        ):
            await link.exchange(
                wire.side_settings(side, [wire.setting(1, action == "rebalance")]), cancel
            )
        else:
            raise invalid("bryte_feature")

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return SENSORS

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        async def adjust(side: Side, ctrl: BedController, value: float) -> None:
            await _bed(ctrl).set_level(side, value)

        return tuple(
            ControllerNumberSpec(
                s.firmness,
                s.firmness,
                s.firmness,
                0,
                100,
                5,
                partial(adjust, side),
                PERCENTAGE,
                assumed_state=True,
                scheduler_resource=preview_resource(side),
                card=CARD_FIRMNESS,
            )
            for side, s in SURFACES.items()
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons(
            (
                catalog_button(
                    "bryte_refresh",
                    "Refresh mattress activity",
                    lambda ctrl: _bed(ctrl).refresh(),
                    kind=Kind.EXTRA,
                    diagnostic=True,
                    inspection=True,
                ),
            )
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        async def offset(side: Side, ctrl: BedController, value: str) -> None:
            await _bed(ctrl).preferences(side, {"offset": int(value)})

        return tuple(
            ControllerSelectSpec(
                s.offset,
                s.offset,
                s.offset,
                ("0", "5", "10"),
                partial(offset, side),
                cancel_running=False,
                scheduler_resource="configuration",
                available_fn=lambda ctrl: _bed(ctrl)._wake_supported(offset=True),
            )
            for side, s in SURFACES.items()
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        async def wake(side: Side, ctrl: BedController, enabled: bool) -> None:
            await _bed(ctrl).preferences(side, {"wake_assist": enabled})

        specs = tuple(
            ControllerSwitchSpec(
                s.wake,
                s.wake,
                partial(wake, side),
                s.wake,
                assumed_state=True,
                cancel_running=False,
                scheduler_resource="configuration",
                available_fn=lambda ctrl: _bed(ctrl)._wake_supported(),
            )
            for side, s in SURFACES.items()
        )
        if self._developer:
            return (
                *specs,
                ControllerSwitchSpec(
                    REPORTING,
                    REPORTING,
                    lambda ctrl, value: _bed(ctrl).reporting(value),
                    REPORTING,
                    assumed_state=True,
                    cancel_running=False,
                    scheduler_resource="configuration",
                    entity_registry_enabled_default=False,
                ),
            )
        return specs

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._unsupported()

    async def _unsupported(self, memory_num: int | None = None) -> None:
        note_frame_skipped()
        raise self.not_supported("adjustable base motors or position presets")

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    preset_flat = preset_memory = program_memory = _unsupported
