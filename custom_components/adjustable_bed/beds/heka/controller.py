"""Connection-local HEKA mattress queries, work switches and waist support."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from homeassistant.exceptions import ServiceValidationError

from ...codec import heka as wire
from ...codec import heka_report as report
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import heka as app
from ..base import BedController, require_controller
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)
from . import reports, setup
from .electric import Electric
from .reports import reset_clock
from .transport import Link, Receiver

if TYPE_CHECKING:
    from ..builder import BuildContext

_VERSION: Final = StateKey[str | None]("heka_version")
_ACTIVATION: Final = StateKey[str | None]("heka_activation")
_WORK: Final = (StateKey[bool | None]("heka_work"), StateKey[bool | None]("heka_other_work"))
_WAIST: Final = StateKey[str | None]("heka_waist")
_MODES: Final = ("gentle", "balanced", "power")
_ACTIVATIONS: Final = ("inactive", "active", "closed", "locked")


async def build_controller(ctx: BuildContext) -> Receiver:
    key = ctx.variant
    if not key or key not in app.CHOICES:
        raise BedNotConnectedError("heka_receiver")
    model, _, role = key.partition("_")
    for name in (ctx.advertisement_local_name, ctx.advertisement_name, ctx.live_device_name):
        if name and (observed := app.advertised(name)) and observed != model:
            raise BedNotConnectedError("heka_receiver")
    if key in app.BASES:
        return Electric(ctx.coordinator, key)
    return Mattress(ctx, app.Mattress(model, role == "secondary"))


class Mattress(Receiver):
    def __init__(self, ctx: BuildContext, profile: app.Mattress) -> None:
        super().__init__(ctx.coordinator)
        self.profile = profile
        self.firmware: app.Firmware | None = None
        self.activation: int | None = None
        self.work: dict[int, bool] = {}
        self.waist: int | None = None
        self._tab: int | None = None
        self._last_toggle = float("-inf")
        self._diagnostics: dict[str, object] = {}
        self.clock_anomaly = False

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self.activation = self.firmware = self.waist = self._tab = None
        self.clock_anomaly = False
        self._last_toggle = float("-inf")
        self.work.clear()
        self._diagnostics.clear()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return dict(self._diagnostics)

    def receive(self, link: Link, data: bytes) -> None:
        head, payload = data[:3], data[3:]
        if self._link is not link or not self.owns(link):
            return
        if wire.accepts(data, self.profile.secondary):
            if head in (wire.PRESENCE, wire.OCCUPANCY) and payload[:1] == b"\x01":
                link.occupied = True
            elif head == wire.ACTIVATION and payload and payload[0] < 4:
                self.activation = payload[0]
                if self.activation != 1:
                    for tab in tuple(self.work):
                        self.forget_work(tab)
                self.forward_controller_state_update(_ACTIVATION, _ACTIVATIONS[self.activation])
            elif head == wire.VERSION and len(payload) >= 3:
                self.firmware = app.Firmware(*payload[:3])
                self.forward_controller_state_update(_VERSION, str(self.firmware))
            elif (
                head == wire.WORK
                and self.activation == 1
                and payload
                and (not self.profile.shared or self._tab is not None)
            ):
                tab = self._tab or 0
                self.work[tab] = payload[0] == 1
                self.forward_controller_state_update(_WORK[tab], self.work[tab])
            elif head == wire.WAIST and payload and 1 <= payload[0] <= 3:
                self.waist = payload[0]
                self.forward_controller_state_update(_WAIST, _MODES[self.waist - 1])
            elif head in (wire.MODE, wire.COLUMN, wire.TEMPERATURE) and payload:
                key = {
                    wire.MODE: "sleep_mode",
                    wire.COLUMN: "column",
                    wire.TEMPERATURE: "temperature_flag",
                }[head]
                self._diagnostics[key] = payload[0]
        elif not data.startswith((report.PREFIX, b"\xee\xee")):
            return
        if not link.replies.full():
            link.replies.put_nowait(data)

    async def wait(
        self,
        link: Link,
        match: Callable[[bytes], bool],
        timeout: float,
        *,
        cleanup: bool = False,
    ) -> bytes:
        """Filter in the receiving session, under the original deadline."""

        async def receive_matching() -> bytes:
            while True:
                data = await link.replies.get()
                self.check(link)
                if match(data):
                    return data

        async with asyncio.timeout(timeout):
            if cleanup:
                return await receive_matching()
            self.check_cancel(link)
            reply = asyncio.create_task(receive_matching())
            cancel = asyncio.create_task(self._coordinator.cancel_command.wait())
            try:
                await asyncio.wait((reply, cancel), return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in (reply, cancel):
                    task.cancel()
                await asyncio.gather(reply, cancel, return_exceptions=True)
            self.check_cancel(link)
            return reply.result()

    async def request(
        self,
        link: Link,
        frame: bytes,
        *,
        timeout: float = 2,
        attempts: int = 1,
        accept: Callable[[bytes], bool] | None = None,
        delay: float = 0,
        track: bool = True,
        tab: int | None = None,
        before_submit: Callable[[], None] | None = None,
    ) -> bytes:
        def match(data: bytes) -> bool:
            return data[:3] == frame[:3] and (accept is None or accept(data))

        def submitted() -> None:
            if before_submit:
                before_submit()
            self._tab = tab

        for attempt in range(attempts):
            if not attempt or frame.startswith(report.PREFIX):
                await self.pause(link, delay)
            if tab is not None and self.activation != 1:
                raise invalid("heka_settings")
            if frame.startswith(wire.WAIST) and not (self.firmware and self.firmware.waist):
                raise invalid("heka_settings")
            link.clear()
            try:
                await self.send(link, frame, track=track, on_submit=submitted)
                return await self.wait(link, match, timeout)
            except TimeoutError:
                continue
            finally:
                self._tab = None
        raise invalid("heka_reply")

    async def startup(self, link: Link) -> None:
        try:
            await self.refresh(link, startup=True)
        except ServiceValidationError as err:
            # A silent optional status query must not prevent a manual refresh or binding.
            if err.translation_key != "heka_reply":
                raise

    async def refresh(self, link: Link, *, startup: bool = False) -> None:
        profile = self.profile

        async def query(head: bytes, *args: int, length: int = 1) -> bytes:
            return await self.request(
                link,
                wire.frame(head, *args),
                delay=0.2,
                attempts=3,
                accept=lambda data: len(data) >= 3 + length,
                track=not startup,
            )

        if startup and profile.ordinary and app.home_address(link.client.address) in app.COLUMN_IDS:
            await self.pause(link, 0.2)
            await self.send(link, wire.frame(wire.COLUMN, 1, 1), track=False)
        status = await query(wire.ACTIVATION, 0)
        if not profile.ordinary and status[3] != 1:
            return
        await query(wire.VERSION, profile.version_side, length=3)
        version = self.firmware
        if not version or not profile.ordinary:
            return
        if not profile.secondary and version.temperature(profile.model):
            await self.send(link, wire.frame(wire.TEMPERATURE, 0, 0), track=False)
        if self.activation == 1:
            for tab in range(2 if profile.shared else 1):
                dedicated, side = version.mode(profile.model, tab)
                await query(
                    wire.MODE if dedicated else wire.VERSION, side, length=1 if dedicated else 3
                )
                await self.read_work(link, tab, track=not startup)
            if version.waist:
                await self.query_waist(link)
        if profile.secondary or version.v7:
            await query(wire.COLUMN, 0)

    def forget_work(self, tab: int) -> None:
        if self.work.pop(tab, None) is not None:
            self.forward_controller_state_update(_WORK[tab], None)

    async def read_work(self, link: Link, tab: int, *, track: bool = True) -> None:
        if self.activation != 1 or not self.profile.ordinary:
            raise invalid("heka_settings")
        await self.request(
            link,
            wire.frame(wire.WORK, 0, self.profile.work_side(tab, write=False)),
            delay=0.2,
            attempts=3,
            accept=lambda d: len(d) >= 4,
            track=track,
            tab=tab,
        )

    async def refresh_open_work(self, link: Link) -> None:
        if self.activation == 1 and self.profile.ordinary:
            for tab in range(2 if self.profile.shared else 1):
                try:
                    await self.read_work(link, tab, track=False)
                except ServiceValidationError as err:
                    if err.translation_key != "heka_reply":
                        raise

    async def set_work(self, tab: int, on: bool) -> None:
        link = self.live()
        if not self.can_work() or not self.profile.ordinary:
            raise invalid("heka_settings")
        if tab not in self.work:
            await self.read_work(link, tab, track=False)
        if not self.can_work() or tab not in self.work:
            raise invalid("heka_settings")
        if self.work[tab] == on:
            return
        now = asyncio.get_running_loop().time()
        await self.pause(link, max(0, 0.5 - (now - self._last_toggle)))
        self._last_toggle = asyncio.get_running_loop().time()
        await self.pause(link, 0.2)
        if not self.can_work():
            raise invalid("heka_settings")
        frame = wire.frame(wire.WORK, 1, on, self.profile.work_side(tab, write=True))
        if self.profile.shared:
            await self.request(
                link, frame, delay=0.2, attempts=3, accept=lambda d: len(d) >= 4, tab=tab
            )
        else:
            await self.send(link, frame)

    async def query_waist(self, link: Link, mode: str | None = None) -> None:
        if not self.firmware or not self.firmware.waist or not self.profile.ordinary:
            raise invalid("heka_settings")
        value = _MODES.index(mode) + 1 if mode else None
        if value and value == self.waist:
            return
        args = (1, value) if value else (0,)
        await self.request(
            link,
            wire.frame(wire.WAIST, *args),
            timeout=1,
            attempts=3,
            accept=lambda d: len(d) >= 4 and 1 <= d[3] <= 3,
        )

    def can_work(self) -> bool:
        return bool(self.firmware and self.firmware.eligible(45) and self.activation == 1)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self.profile.ordinary:
            return ()
        return tuple(
            ControllerSwitchSpec(
                str(key),
                str(key) if not self.profile.shared else f"heka_side_{tab + 1}",
                lambda ctrl, on, index=tab: require_controller(ctrl, Mattress).set_work(index, on),
                state_key=key,
                cancel_running=False,
                available_fn=lambda ctrl: require_controller(ctrl, Mattress).can_work(),
            )
            for tab, key in enumerate(_WORK)
            if not tab or self.profile.shared
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self.profile.ordinary:
            return ()

        async def change(controller: BedController, mode: str) -> None:
            bed = require_controller(controller, Mattress)
            await bed.query_waist(bed.live(), mode)

        return (
            ControllerSelectSpec(
                str(_WAIST),
                str(_WAIST),
                _WAIST,
                _MODES,
                change,
                available_fn=lambda ctrl: bool(
                    (v := require_controller(ctrl, Mattress).firmware) and v.waist
                ),
                cancel_running=False,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(str(_VERSION), str(_VERSION), _VERSION, "mdi:chip"),
            ControllerStateSensorSpec(str(_ACTIVATION), str(_ACTIVATION), _ACTIVATION, "mdi:lock"),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def refresh(controller: BedController) -> None:
            bed = require_controller(controller, Mattress)
            await bed.refresh(bed.live())

        return (
            ControllerButtonSpec(
                "heka_refresh",
                "Refresh mattress",
                refresh,
                translation_key="heka_refresh",
                diagnostic=True,
                inspection=True,
                cancel_movement=False,
            ),
        )

    @property
    def supports_clock_sync(self) -> bool:
        return bool(self.firmware and self.firmware.binding and self.activation == 1)

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise invalid("heka_binding")
        with self.finish_on_stop():
            await reset_clock(self, self.live())

    async def operation(
        self,
        action: str,
        options: setup.Options,
        *,
        paired: bool = False,
        v7: bool | None = None,
        ready: asyncio.Barrier | None = None,
        links: tuple[Link, ...] = (),
    ) -> dict[str, object]:
        link = self.live()
        if v7 is None:
            v7 = bool(self.firmware and self.firmware.v7)
        match action:
            case "bind":
                await reports.bind(self, link)
            case "check_clock":
                return {"valid": await reports.check_clock(self, link)}
            case "read_report":
                rows = await reports.read(self, link, options.get("allow_invalid_clock", False))
                return {
                    "records": [row._asdict() for row in rows],
                    "clock_valid": not self.clock_anomaly,
                }
            case "clear_report":
                await reports.clear(self, link, options.get("calibrate_before_clear", False))
            case "monitor":
                samples = await reports.monitor(self, link, options.get("samples", 1))
                return {"samples": [sample._asdict() for sample in samples]}
            case "scene" | "profile" | "exchange":
                await setup.settings(self, link, action, options, paired=paired)
            case "lock" | "unlock":
                await setup.lock(self, link, action == "lock")
                if action == "unlock":
                    await self.refresh_open_work(link)
            case "activate" | "prepare" | "calibrate":
                metrics = await setup.activate(
                    self, link, action, options, paired=paired, v7=v7, ready=ready, links=links
                )
                if action == "activate":
                    await self.refresh_open_work(link)
                return {"measurements": metrics}
            case "study":
                values = await setup.study(
                    self, link, options["study_side"], options.get("confirm_adjustment", False)
                )
                return {"measurements": values}
            case "lumbar":
                await self.send(
                    link,
                    wire.frame(wire.LUMBAR, 1, *(min(value, 255) for value in options["lumbar"])),
                )
            case "temperature":
                reply = await self.request(
                    link, wire.frame(wire.TEMPERATURE, 0, 0), accept=lambda d: len(d) >= 4
                )
                if reply[3] == 0:
                    await self.send(link, wire.frame(wire.TEMPERATURE, 1, 1))
            case "status":
                data = await self.request(
                    link, wire.frame(wire.STATUS), accept=lambda d: len(d) >= 7
                )
                return {"ready": data[6] == 1}
            case "resume":
                start = asyncio.get_running_loop().time()
                await self.pause(link, 0.2)
                await self.send(link, wire.frame(wire.STATUS))
                await setup.resume(self, link, start + 0.4 - asyncio.get_running_loop().time())
                await self.refresh_open_work(link)
            case _:
                raise invalid("heka_settings")
        return {"sent": True}
