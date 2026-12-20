"""One in-memory transfer per receiver. No raw reports enter HA state."""

from __future__ import annotations

import asyncio
import gzip
import io
import json
import zlib
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import date

from homeassistant.util.json import JsonObjectType

from ...codec import cnzxa as codec
from ...codec.cnzxa import Command, Path
from ...errors import invalid
from ..cancellation import settled
from .state import word

type Sender = Callable[[Command, bytes], Coroutine[object, object, None]]
_LIMIT = 2**20


def decode(payload: bytes) -> str:
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(payload)) as source:
            text = source.read(_LIMIT + 1)
        if text and len(text) <= _LIMIT:
            return text.decode()
    except EOFError, ValueError, OSError, zlib.error:
        pass
    raise invalid("cnzxa_report")


def score(text: str) -> int | None:
    try:
        data = json.loads(text)
        for _ in range(10):
            if isinstance(data, str):
                data = json.loads(data)
            elif isinstance(data, dict):
                value = data.get("sleepScore", data.get("averageScore", data.get("score")))
                if isinstance(value, dict):
                    value = value.get("average")
                if type(value) in (int, float) and 0 <= value <= 100:
                    return int(value + 0.5)
                data = next(
                    (
                        data[k]
                        for k in ("reportData", "report", "sleepReport", "payload", "data")
                        if k in data
                    ),
                    None,
                )
            else:
                break
    except ValueError, RecursionError:
        pass
    return None


def summary_slot(packet: bytes, position: int, period: int) -> str | None:
    if len(packet) < 28 or word(packet, 3) != 22:
        return None
    offset = 10 + 6 * (2, 1, 3).index(position) + 2 * (period - 1)
    return packet[offset : offset + 2].hex()


@dataclass(slots=True)
class Transfer:
    path: Path
    inbox: asyncio.Queue[bytes | None] = field(default_factory=lambda: asyncio.Queue(64))
    partial: bytes = b""
    encoded: bytearray = field(default_factory=bytearray)
    total: int = 0
    index: int = 0
    request: tuple[Command, bytes] | None = None

    def arm(self, op: Command, data: bytes) -> None:
        # A delayed packet cannot answer a request still waiting for the write lane.
        self.request = op, data

    def expire(self) -> None:
        # A reply can be queued in the same turn as the deadline. Keep
        # partial package bytes across retries, never a complete late reply.
        self.request = None
        while not self.inbox.empty():
            self.inbox.get_nowait()

    def abort(self) -> None:
        self.expire()
        self.inbox.put_nowait(None)

    def feed(self, raw: bytes, packet: bytes) -> bool:
        if self.request is None:
            return False
        op, body = self.request
        option = int.from_bytes(packet[7:9])
        if op == Command.ARCHIVE:
            if option != Command.ARCHIVE:
                return False
        elif self.partial and (self.path == Path.MONITOR or option != Command.PACKAGE):
            if self.path != Path.MONITOR and packet.startswith(b"\xa6\x11"):
                return False
            packet = self.partial + raw
        elif op == Command.SUMMARY:
            if option not in (Command.SUMMARY, Command.REPORT) or word(packet, 3) != 22:
                return False
        elif op == Command.REPORT:
            if option != Command.REPORT or len(packet) < 18 or word(packet, 3) in (5, 22):
                return False
            if self.path == Path.MONITOR and (packet[13], packet[10]) != (body[0], body[1]):
                return False
        elif option != Command.PACKAGE:
            return False
        # Callbacks for consecutive fragments can run before the waiter resumes.
        if op == Command.PACKAGE and 0 < self.index <= self.total:
            self.partial = b""
            if len(packet) < 6 + word(packet, 3):
                self.partial = packet
                return True
        self.request = None
        if self.inbox.full():
            self.abort()
        else:
            self.inbox.put_nowait(packet)
        return True

    async def receive(self, timeout: float) -> bytes:
        try:
            async with asyncio.timeout(timeout):
                packet = await self.inbox.get()
        except TimeoutError:
            self.expire()
            raise
        if packet is None:
            raise invalid("cnzxa_report")
        return packet

    async def modern(
        self, send: Sender, position: int, period: int, when: date, summary: bool
    ) -> JsonObjectType:
        result: JsonObjectType = {}
        if summary:
            await send(Command.SUMMARY, b"")
            try:
                result["summary"] = summary_slot(await self.receive(15), position, period)
            except TimeoutError:
                pass
        async with asyncio.timeout(180):
            await send(Command.REPORT, codec.report(position, period, when))
            self.total = (await self.receive(15))[17]
            if not self.total:
                return {**result, "available": False}
            self.index = 1
            while True:
                final = self.index > self.total
                await send(Command.PACKAGE, bytes([255 if final else self.index]))
                try:
                    packet = await self.receive(12)
                    if final:
                        return {**result, "available": True, "report": decode(bytes(self.encoded))}
                    size = 6 + word(packet, 3)
                    if len(packet) == size and size >= 11:
                        self.encoded.extend(packet[11:])
                        if len(self.encoded) > _LIMIT:
                            raise invalid("cnzxa_report")
                        self.index += 1
                except TimeoutError:
                    continue

    async def archive(self, send: Sender, stop: Sender, day: int, daily: bool) -> JsonObjectType:
        request = bytes([day]) if daily else bytes((6, day, 26))
        index = 1
        retries = 0
        result: JsonObjectType = {"hours": {}}
        hours: JsonObjectType = {}
        try:
            async with asyncio.timeout(180):
                while True:
                    await send(Command.ARCHIVE, request)
                    try:
                        packet = (await self.receive(5 if daily else 0.5))[:75]
                    except TimeoutError:
                        retries += 1
                        if not daily and retries > 11:
                            if self.path != Path.AIR:
                                await stop(Command.ARCHIVE, bytes([24]))
                            raise invalid("cnzxa_report") from None
                        continue
                    retries = 0
                    if len(packet) < 12:
                        raise invalid("cnzxa_report")
                    kind = packet[10]
                    if kind == 1:
                        index = 1
                        if len(packet) >= 17:
                            result["start"] = int.from_bytes(packet[13:17])
                    elif kind == 2 and (daily or packet[11] == index):
                        hours[str(packet[11] - 1)] = packet[12:].hex()
                        index += 1
                    elif kind == 4:
                        if daily:
                            await send(Command.ARCHIVE, bytes([6]))
                        return {**result, "hours": hours}
                    else:
                        raise invalid("cnzxa_report")
                    request = bytes([6]) if daily else bytes((6, day, index))
        except asyncio.CancelledError, TimeoutError:
            await settled(stop(Command.ARCHIVE, bytes([24])))
            raise
