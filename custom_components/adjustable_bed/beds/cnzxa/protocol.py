"""Bind ZXA messages, timers and report fragments to their originating link."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from ...alarm import WEEKDAYS
from ...codec import cnzxa as codec
from ...codec.cnzxa import Command as Op
from ...codec.cnzxa import Path
from ...command_scheduler import note_frame_skipped
from ...controller_state import StateUpdate
from ...errors import BedNotConnectedError, invalid
from ...profiles import cnzxa as app
from ...state_keys import MASSAGE_ACTIVE, UNDER_BED_LIGHTS_ON
from ..base import BedController, ProfileExecution
from . import state as st
from .reports import Transfer

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession


@dataclass(slots=True)
class Link:
    client: BleakClient
    generation: int
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic
    sequence: dict[Path, int] = field(default_factory=dict)
    timers: dict[str, asyncio.TimerHandle] = field(default_factory=dict)
    transfer: Transfer | None = None
    report_interrupted: bool = False
    air: st.Air | None = None
    sides: dict[int, st.Dual] = field(default_factory=dict)
    queue: tuple[int, str | None] = (0, None)
    frame: st.Frame = field(default_factory=st.Frame)
    sleepers: dict[st.SleepSide, st.Sleeper] = field(default_factory=dict)
    partition: int | None = None
    zone: int | None = None
    calibrated: bool = False
    wake_read: bool = False
    last_wake: float = float("-inf")
    left_status: float = float("-inf")
    last_heat: float = float("-inf")
    last_settings: float = float("-inf")
    last_status: float = float("-inf")
    manual_until: float = 0
    explicit_strength: int | None = None
    mattress_flags: dict[str, tuple[bool, bool]] = field(default_factory=dict)
    realtime: bool = False
    error: int | None = None
    last_press: dict[str, float] = field(default_factory=dict)


class Receiver(ProfileExecution[app.Profile], BedController):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: app.Profile, token: str
    ) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self.token = token
        self.link: Link | None = None
        self.zone: int | None = None
        self.saved_scene = "sleep"
        self.area = "both"
        self.intensity = 2
        self.frequency = 3
        self.duration = 1
        self.interval = 60
        self.cycles: int | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_clock_sync(self) -> bool:
        return True

    @property
    def stop_session_token(self) -> object | None:
        return self.link

    def current(self, link: Link) -> bool:
        return (
            self.link is link
            and self.client is link.client
            and link.client.is_connected
            and link.generation == self._coordinator.connection_generation
        )

    def live(self, expected: Link | None = None) -> Link:
        link = self.link
        if (
            link is None
            or (expected is not None and expected is not link)
            or not self.current(link)
        ):
            note_frame_skipped()
            raise BedNotConnectedError()
        return link

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            self._notify_callback = callback
            if self.link and self.current(self.link):
                return
            self.on_disconnect()
            client = self.client
            if not client or client.address.casefold() != self._coordinator.address.casefold():
                raise BedNotConnectedError()
            services = [s for s in client.services if s.uuid == codec.SERVICE]
            roles = [
                c
                for s in services
                for c in s.characteristics
                if c.uuid in (codec.NOTIFY, codec.WRITE)
            ]
            by_id = {c.uuid: c for c in roles}
            if (
                len(services) != 1
                or len(roles) != 2
                or len(by_id) != 2
                or not {"write", "write-without-response"}.intersection(
                    by_id[codec.WRITE].properties
                )
                or not {"notify", "indicate"}.intersection(by_id[codec.NOTIFY].properties)
            ):
                raise BedNotConnectedError("cnzxa_gatt")
            link = self.link = Link(
                client,
                self._coordinator.connection_generation,
                by_id[codec.WRITE],
                by_id[codec.NOTIFY],
            )
            link.frame.saved = self.saved_scene
            try:
                await client.start_notify(link.notifier, partial(self.receive, link))
                self.live(link)
                if self.profile.path == Path.MONITOR:
                    self.schedule(link, "partition", 2, Op.READ_PARTITION, attempts=3)
                if self.profile.frame:
                    self.schedule(link, "partition", 6, Op.READ_PARTITION)
                self.schedule(link, "health", 10 if self.profile.frame else 5)
            except BaseException:
                if self.link is link:
                    self.on_disconnect()
                raise

        if self.profile.path == Path.MONITOR:
            await self.clock(link, automatic=True)

    def on_disconnect(self) -> None:
        if self.link:
            for handle in self.link.timers.values():
                handle.cancel()
            if self.link.transfer:
                self.link.transfer.abort()
            self.link = None

    async def stop_notify(self) -> None:
        link = self.link
        if link and self.current(link) and link.realtime:
            await self.send(link, Op.REALTIME, bytes(2), cleanup=True)
        async with self.ble_lock:
            if link and self.current(link):
                self.on_disconnect()
                await link.client.stop_notify(link.notifier)
            elif link is self.link:
                self.on_disconnect()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw commands")

    async def send(
        self,
        link: Link,
        op: Op,
        data: bytes = b"",
        *,
        path: Path | None = None,
        cleanup: bool = False,
        automatic: bool = False,
        build_data: Callable[[], bytes] | None = None,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        self.live(link)
        path = path or self.profile.path
        cancel = asyncio.Event() if cleanup or automatic else self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            raise asyncio.CancelledError

        def build() -> bytes:
            nonlocal data
            self.live(link)
            if build_data is not None:
                data = build_data()
            seq = link.sequence.get(path, 0) % 100 + 1
            if path == Path.MONITOR and op in (Op.REPORT, Op.SUMMARY):
                seq = 42
            if op in (Op.MOTOR_STOP, Op.SCENE, Op.FRAME_RESET):
                link.frame.invalidate_positions()
            packet = codec.frame(path, seq, op, data)
            link.sequence[path] = seq
            return packet

        written = False

        def completed() -> None:
            nonlocal written
            written = True
            if op == Op.PARTITION:
                link.partition = data[0]
            if on_write is not None:
                on_write()

        await self._write_gatt_with_retry(
            codec.WRITE,
            b"",
            command_factory=build,
            characteristic=link.writer,
            expected_client=link.client,
            response="write" in link.writer.properties,
            cancel_event=cancel,
            settle_write=True,
            track_command_write=not (automatic or cleanup),
            on_submit=on_submit,
            on_write=completed,
        )
        if not written:
            # STOP can cancel a write while it waits for the BLE lock.
            raise asyncio.CancelledError
        self.live(link)

    async def clock(self, link: Link, *, automatic: bool = False) -> None:
        path = self.profile.path
        zone = None
        if self.profile.reports:
            zone = link.zone if link.zone is not None else self.zone
            if zone is None:
                if path != Path.MONITOR:
                    raise invalid("cnzxa_state")
                zone = 8
        await self.send(
            link, *codec.clock(path, int(dt_util.now().timestamp()), zone), automatic=automatic
        )

    async def sync_clock(self) -> None:
        await self.clock(self.live())

    def schedule(
        self,
        link: Link,
        key: str,
        delay: float,
        op: Op | None = None,
        data: bytes = b"",
        *,
        attempts: int = 1,
    ) -> None:
        if old := link.timers.pop(key, None):
            old.cancel()
        started = False

        def current() -> bool:
            return self.current(link) and link.timers.get(key) is timer

        async def run(controller: BedController) -> None:
            nonlocal started
            started = True
            if controller is not self or not current():
                return
            if link.transfer:
                if key in ("partition", "health"):
                    self.schedule(link, key, 1, op, data, attempts=attempts)
                return
            if key == "health":
                self.schedule(link, key, 10 if self.profile.frame else 5)
                if self.profile.frame or self.profile.key == "zxan2":
                    await self.send(link, Op.READ_CLOCK, automatic=True)
                else:
                    await self.clock(link, automatic=True)
            elif key == "calibrate":
                await self.clock(link, automatic=True)
            elif op is not None:
                if key == "realtime":
                    link.realtime = False
                    self.forward_controller_state_updates(st.SWITCH["realtime"](False))
                await self.send(link, op, data, automatic=True)
                if attempts > 1 and current() and link.partition is None:
                    self.schedule(link, key, 5, op, attempts=attempts - 1)

        async def submit() -> None:
            await self._coordinator.async_execute_controller_command(
                run,
                admit_if=current,
                cancel_running=False,
                read_positions_after_operation=False,
            )
            # Stop or a newer command drops a queued job before it runs.
            if not started and current():
                self.schedule(link, key, 1, op, data, attempts=attempts)

        def fire() -> None:
            if current():
                self._coordinator.hass.async_create_task(submit())

        timer = link.timers[key] = asyncio.get_running_loop().call_later(delay, fire)

    def receive(self, link: Link, sender: BleakGATTCharacteristic, raw: bytearray) -> None:
        if not self.current(link) or sender.handle != link.notifier.handle:
            return
        self.forward_raw_notification(codec.NOTIFY, bytes(raw), log_payload=False)
        path = self.profile.path
        data = codec.normalize(path, bytes(raw))
        if link.transfer and link.transfer.feed(bytes(raw), data):
            return
        if len(data) < 10:
            return
        option = int.from_bytes(data[7:9])
        now = asyncio.get_running_loop().time()
        updates: list[StateUpdate] = []
        if self.profile.reports:
            if option == Op.READ_CLOCK and len(data) >= 14 and path != Path.MONITOR:
                zone = data[14:].partition(b"\0")
                name = (zone[2] if zone[1] else zone[0]).decode("latin1")
                if name in app.ZONES:
                    link.zone = app.ZONES.index(name)
                    updates.append(st.SELECT["zone"](name))
                    if not link.calibrated:
                        link.calibrated = True
                        self.schedule(link, "calibrate", 0)
            if (
                (
                    option == Op.READ_PARTITION
                    or (option == Op.REPORT and path == Path.MONITOR and st.word(data, 3) == 5)
                )
                and len(data) > 10
                and data[10] in (1, 2)
            ):
                link.partition = data[10]
                if handle := link.timers.pop("partition", None):
                    handle.cancel()
                updates.append(st.SELECT["partition"](("single", "double")[data[10] - 1]))
            if option == Op.PARTITION and path in (Path.FRAME, Path.MONITOR):
                link.partition = None
                self.schedule(
                    link,
                    "partition",
                    2,
                    Op.READ_PARTITION,
                    attempts=3 if path == Path.MONITOR else 1,
                )
        if path == Path.FRAME:
            self.frame_state(link, option, data, now, updates)
        elif path == Path.DUAL:
            self.dual_state(link, option, data, now, updates)
        else:
            self.air_state(link, option, data, now, updates)
        if updates:
            self.forward_controller_state_updates(*updates)

    def air_state(
        self, link: Link, option: int, data: bytes, now: float, updates: list[StateUpdate]
    ) -> None:
        path = self.profile.path
        if option == 0x01A4 and self.profile.key == "zxao":
            if len(data) >= 21:
                start = 102 if len(data) >= 126 else 10
                for side in ("left", "right"):
                    updates.extend(
                        link.sleepers.setdefault(side, st.Sleeper()).read(
                            data[start : start + 12], side, now, debounce=True
                        )
                    )
                    start += 12
        elif option == 0x01A4 and len(data) >= 61:
            old = link.air
            air = link.air = st.Air.parse(data, old.waist if old and path == Path.HEATED else 0)
            link.last_status = now
            if air.status in (2, 3) and not link.transfer:
                if air.mode in range(2, 6) and (not old or old.mode != air.mode):
                    self.schedule(link, "mode", 0.5, Op.HISTORY)
                if not old or old.status != air.status:
                    self.schedule(link, "status", 0.7, Op.HISTORY)
            updates.extend(
                (
                    st.STATUS(air.label),
                    st.PRESSURE(air.pressure),
                    st.NUMBER["strength"](air.strength),
                    st.SETTINGS(
                        {
                            **air.settings,
                            "progress": air.progress,
                            "before_sleep": air.before,
                            "automatic": air.auto,
                            "keep": air.keep,
                            "body_activity": air.activity,
                            "activity_interval": air.interval,
                            "flat_seconds": air.flat_time if air.flat else 0,
                        }
                    ),
                    st.NUMBER["cycles"](self.cycles or air.cycles or None),
                    st.SWITCH["get_up"](data[64] == 1 if len(data) > 64 else None),
                    st.SELECT["timer"](str(air.flat_time // 60) if air.flat else "off"),
                    st.SWITCH["automatic_air"](air.auto),
                )
            )
            if self.profile.key == "zxam" and len(data) >= 113:
                updates.extend(
                    link.sleepers.setdefault(None, st.Sleeper()).read(
                        data[102:113], None, now, big=True
                    )
                )
            else:
                updates.append(st.PRESENCE[None](air.occupied))
        elif option == Op.HISTORY and len(data) >= 46:
            updates.append(st.PRESSURE(st.history(data, link.air.waist if link.air else 0)))
        elif (
            option == 0x0AA4
            and path in (Path.HEATED, Path.MONITOR)
            and len(data) >= (48 if path == Path.MONITOR else 62)
        ):
            level, minutes, values = st.heat(data, path == Path.MONITOR)
            updates.append(st.PRESSURE({**values, "heat": level, "remaining": minutes}))
            if path == Path.HEATED:
                link.error = data[61]
                link.last_heat = now
                updates.append(st.SELECT["heat"](app.SETTINGS["heat"][level]))
                updates.extend(
                    link.sleepers.setdefault(None, st.Sleeper()).read(data[48:60], None, now)
                )

    def dual_state(
        self, link: Link, option: int, data: bytes, now: float, updates: list[StateUpdate]
    ) -> None:
        if option == 0x01A4 and len(data) >= 46:
            link.queue = st.queue(data)
        if option != 0x02A4 or len(data) < 33 or data[10] not in (1, 2):
            return
        side = data[10]
        if side == 2:
            link.left_status = now
        value = link.sides[side] = st.Dual.parse(data)
        updates.append(st.PRESENCE["right" if side == 1 else "left"](value.occupied))
        selected = self.profile.side
        if selected is None:
            updates.append(st.STATUS(value.label))
            return
        # ZXAI displays the left queue even when a retained numeric 1 addresses right.
        displayed = 2 if self.profile.key.startswith("zxai") else selected
        if link.queue[0] == displayed and displayed in link.sides and link.queue[1]:
            link.sides[displayed].queued = link.queue[1]
        if selected == side:
            link.last_status = now
            updates.extend(
                (
                    st.STATUS(value.label),
                    st.PRESSURE(value.pressure),
                    st.NUMBER["strength"](value.strength),
                    st.SETTINGS(
                        {
                            "progress": value.progress,
                            "keep": value.keep,
                            "automatic": value.auto,
                            "body_activity": value.activity,
                            "activity_interval": value.interval,
                            "queued": value.queued,
                            "selection": {1: "fit", 3: "traction"}.get(value.selected),
                            "waist": value.waist,
                            "flat_seconds": value.flat_time if value.flat else 0,
                        }
                    ),
                    st.SELECT["timer"](str(value.flat_time // 60) if value.flat else "off"),
                )
            )

    def frame_state(
        self, link: Link, option: int, data: bytes, now: float, updates: list[StateUpdate]
    ) -> None:
        frame = link.frame
        if option == 0x0180:
            for side, start in (("left", 10), ("right", 22)):
                updates.extend(
                    link.sleepers.setdefault(side, st.Sleeper()).read(
                        data[start : start + 12], side, now
                    )
                )
        elif option == 0x0580 and len(data) >= 61:
            link.last_settings = now
            frame.massage = bool(data[13] or data[14])
            link.mattress_flags = {
                s: (data[i + 9] == 1, data[i + 8] == 1) for s, i in (("left", 15), ("right", 25))
            }
            updates.extend(
                (
                    UNDER_BED_LIGHTS_ON(data[10] == 1),
                    st.SWITCH["snore"](data[11] == 1),
                    st.SETTINGS(
                        {
                            "massage_mode": data[12],
                            "back_strength": data[13],
                            "leg_strength": data[14],
                            **{
                                side: {
                                    "temperature": data[i],
                                    "adaptive": data[i + 6],
                                    "strength": data[i + 7],
                                    "keep": data[i + 8] == 1,
                                    "deep": data[i + 9] == 1,
                                }
                                for side, i in (("left", 15), ("right", 25))
                            },
                        }
                    ),
                )
            )
            for side, index in (("left", 55), ("right", 56)):
                if data[index] < 4:
                    updates.append(
                        st.SELECT[f"{side}_timer"](app.SETTINGS["mattress_timer"][data[index]])
                    )
        elif option == 0x0680 and len(data) >= 76:
            link.last_status = now
            updates.append(st.PRESSURE(frame.read(data, now)))
            updates.append(
                st.STATUS(
                    f"{(frame.selection or 'massage').replace('_', ' ').capitalize()} {'running' if frame.running else 'stopped'}"
                )
            )
            if not link.wake_read and now - link.last_wake > 3:
                link.last_wake = now
                self.schedule(link, "wake", 0, Op.READ_WAKE, bytes([0]))
            if self._notify_callback and not data[69] and now - frame.pressed >= 3:
                for key, value in frame.angles.items():
                    if value <= app.LIMITS[key]:
                        self._notify_callback(key, value)
        elif option == Op.READ_WAKE and (len(data) == 10 or len(data) >= 18):
            link.wake_read = True
            if len(data) == 10:
                updates.extend((st.WAKE("Off"), st.WAKE_DAYS(()), st.WAKE_KIND(None)))
            else:
                choice = (
                    "Single" if data[17] == 4 else {5: "5 minutes", 15: "10 minutes"}.get(data[16])
                )
                updates.extend(
                    (
                        st.WAKE(f"{data[12]:02d}:{data[13]:02d}" if data[11] else "Off"),
                        st.WAKE_DAYS(
                            tuple(
                                day
                                for i, day in enumerate(WEEKDAYS)
                                if data[15] and data[14] & (1 << i)
                            )
                        ),
                        st.WAKE_KIND(choice),
                    )
                )
        if option in (0x0580, 0x0680):
            updates.append(MASSAGE_ACTIVE(frame.massage_active(self.profile.key == "zxap2")))
