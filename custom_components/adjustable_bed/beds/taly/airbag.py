"""Profile-gated Trimix and Sealy airbag operations."""

from __future__ import annotations

import math
from dataclasses import dataclass
from struct import pack
from typing import TYPE_CHECKING

from ...codec import taly as wire
from ...codec.ff_frame import bcd
from ...errors import invalid

if TYPE_CHECKING:
    from .controller import TalyController

FAMILY = wire.Family.AIRBAG
TRIAL_ONLY = frozenset(
    {
        "target_pressure",
        "interval",
        "tolerance",
        "reset",
        "autofit_now",
        "read_sequence",
        "save_sequence",
        "run_sequence",
    }
)
MASSAGE_LEVELS = (1.3, 2.1, 2.9, 3.7, 4.5, 5.3, 6.1, 6.9, 7.7)


@dataclass(frozen=True, slots=True)
class AirbagAction:
    operation: str
    side: str = ""
    chamber: int = 1
    pressure: float = 0
    pressures: tuple[float, ...] = ()
    mode: int = 3
    strength: float = 1.3
    duration: int = 0
    pumps: int = 0
    interval: int = 10
    upper: float = 0
    lower: float = 0
    enabled: bool = True
    hour: int = 0
    minute: int = 0
    end_hour: int = 0
    end_minute: int = 0
    weekdays: tuple[int, ...] = ()
    steps: wire.Sequence = ()

    def validate(self, controller: TalyController) -> None:
        controller.target(FAMILY, self.side)
        profile = controller.profile.airbag
        assert profile is not None
        limit = 50 if self.operation == "target_pressure" else profile.autofit_max
        if (
            (self.operation in TRIAL_ONLY and not profile.trial)
            or (self.operation == "pumps" and self.pumps not in profile.pump_counts)
            or (
                self.operation in ("pressure", "target_pressure")
                and not (1 <= self.chamber <= profile.chambers and 0 <= self.pressure <= limit)
            )
            or (
                self.operation == "save_pressures"
                and (
                    len(self.pressures) != profile.chambers
                    or any(not 0 <= pressure <= limit for pressure in self.pressures)
                )
            )
            or (
                self.operation in ("massage", "read_massage")
                and self.mode not in profile.massage_codes
            )
            or (
                self.operation == "massage"
                and not (
                    (
                        self.strength in range(10)
                        if profile.trial
                        else self.strength in MASSAGE_LEVELS
                    )
                    and self.duration < (3 if profile.trial else 6)
                )
            )
        ):
            raise invalid("taly_invalid_setting")

    async def execute(self, controller: TalyController) -> None:
        self.validate(controller)
        target = controller.target(FAMILY, self.side)
        scope = target.scope
        profile = controller.profile.airbag
        assert profile is not None
        async with controller.transaction() as link:

            async def send(frame: bytes) -> None:
                await controller.send_target(link, target, frame)

            async def query(
                frame: bytes,
                query_opcode: int,
                saved_opcode: int,
                minimum: int,
                *,
                mode: int | None = None,
            ) -> None:
                await controller.request_target(
                    link,
                    target,
                    frame,
                    lambda reply: (
                        len(reply.raw) >= minimum
                        and (
                            reply.is_kind(FAMILY, 2, query_opcode)
                            or reply.is_kind(FAMILY, 3, saved_opcode)
                        )
                        and (mode is None or reply.raw[9] == mode)
                    ),
                    timeout=1,
                    attempts=6,
                )

            async def autofit_schedule(frame: bytes) -> None:
                await controller.request_target(
                    link,
                    target,
                    frame,
                    lambda reply: wire.airbag_autofit_schedule(reply) is not None,
                    timeout=1,
                    attempts=6,
                )

            match self.operation:
                case "refresh":
                    await query(wire.airbag(scope, 2, 9, bytes(10)), 9, -1, 12)
                    await query(wire.airbag(scope, 2, 4, b"\0"), 4, 5, 14)
                    await autofit_schedule(wire.airbag(scope, 2, 0x0C, b"\0"))
                    if profile.trial:
                        await query(wire.airbag(scope, 2, 0x0F, bytes(2)), 0x0F, 0x14, 13)
                        await query(wire.airbag(scope, 2, 0x10, bytes(2)), 0x10, 0x15, 13)
                        await send(wire.airbag(scope, 2, 0, b"\0\xff\x0f"))
                case "pumps":
                    await send(wire.airbag(scope, 1, 0x20, bytes((self.pumps,))))
                case "read_massage":
                    await query(
                        wire.airbag(scope, 2, 8, bytes((0, self.mode, 0))),
                        8,
                        0x0E,
                        15,
                        mode=self.mode,
                    )
                case "massage":
                    payload = pack(
                        "<BBHHBBBB",
                        0,
                        self.mode,
                        int(10 * self.strength),
                        1,
                        self.duration,
                        0,
                        0,
                        0,
                    )
                    await query(wire.airbag(scope, 3, 0x0E, payload), 8, 0x0E, 15, mode=self.mode)
                case "pressure" | "target_pressure":
                    await send(wire.airbag_pressure(scope, self.chamber - 1, self.pressure))
                case "save_pressures" | "reset":
                    values = (
                        tuple(map(float, profile.defaults))
                        if self.operation == "reset"
                        else self.pressures
                    )
                    await query(wire.airbag_pressures(scope, values), 4, 5, 14)
                case "interval":
                    await query(
                        wire.airbag(scope, 3, 0x14, pack("<BI", 0, self.interval * 1000)),
                        0x0F,
                        0x14,
                        13,
                    )
                case "tolerance":
                    upper, lower = (
                        math.floor(value * 10 + 0.5) for value in (self.upper, self.lower)
                    )
                    await query(
                        wire.airbag(scope, 3, 0x15, pack("<BHH", 0, upper, lower)), 0x10, 0x15, 13
                    )
                case "timer":
                    days = wire.weekday_mask(self.weekdays)
                    time = tuple(map(bcd, (self.hour, self.minute, self.end_hour, self.end_minute)))
                    data = bytes((0, 1 if self.enabled else 0xA1, *time, days, bool(days), 0, 0))
                    await autofit_schedule(wire.airbag(scope, 3, 0x10, data))
                case "autofit_now":
                    await send(wire.airbag(scope, 1, 9, b"\0"))
                case "read_sequence" | "save_sequence":
                    frame = (
                        wire.airbag(scope, 2, 1, b"\0")
                        if self.operation == "read_sequence"
                        else wire.airbag_sequence(scope, self.steps)
                    )
                    await controller.request_target(
                        link,
                        target,
                        frame,
                        lambda reply: wire.airbag_sequence_reply(reply) is not None,
                    )
                case "run_sequence":
                    await send(wire.airbag(scope, 1, 2))
                case _:
                    raise invalid("taly_invalid_setting")
