"""A replaceable BlueZ advertisement on an already powered local scanner."""

import asyncio
from collections.abc import Callable

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.constants import PropertyAccess
from dbus_fast.service import ServiceInterface, dbus_method, dbus_property

from ...codec.homelink import COMPANY
from ..cancellation import cancellable

_PATH = "/org/homeassistant/adjustable_bed/homelink"
_MANAGER = "org.bluez.LEAdvertisingManager1"


def _read_only(signature: str) -> Callable[[Callable[..., object]], property]:
    def export(getter: Callable[..., object]) -> property:
        getter.__annotations__ = {"return": signature}
        return dbus_property(access=PropertyAccess.READ)(getter)

    return export


class Advertisement(ServiceInterface):
    def __init__(self, value: bytes, seconds: float) -> None:
        super().__init__("org.bluez.LEAdvertisement1")
        self._value = value
        self._timeout = max(1, int(seconds))
        self.released = False

    @_read_only("s")
    def Type(self) -> str:
        return "peripheral"

    @_read_only("a{qv}")
    def ManufacturerData(self) -> dict[int, Variant]:
        return {COMPANY: Variant("ay", self._value)}

    @_read_only("q")
    def Timeout(self) -> int:
        return self._timeout

    @dbus_method()
    def Release(self):
        self.released = True


class Advertiser:
    """One private bus connection per active advertisement. Disconnect also revokes it."""

    def __init__(self, adapter: str, source: str) -> None:
        self._path = f"/org/bluez/{adapter}"
        self._source = source
        self._bus: MessageBus | None = None
        self._advertisement: Advertisement | None = None
        self._expiry: asyncio.TimerHandle | None = None

    def close(self) -> None:
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        if self._bus is not None:
            self._bus.disconnect()
            self._bus = None
        self._advertisement = None

    async def _call(self, interface: str, member: str, signature: str, body: list[object]) -> list:
        assert self._bus is not None
        reply = await self._bus.call(
            Message(
                destination="org.bluez",
                path=self._path,
                interface=interface,
                member=member,
                signature=signature,
                body=body,
            )
        )
        if reply is None or reply.message_type != MessageType.METHOD_RETURN:
            raise ConnectionError
        return reply.body

    async def withdraw(self) -> None:
        """Release the adapter slot before registering the next packet."""
        if self._expiry is not None:
            self._expiry.cancel()
        try:
            async with asyncio.timeout(2):
                if self._advertisement is not None and not self._advertisement.released:
                    await self._call(_MANAGER, "UnregisterAdvertisement", "o", [_PATH])
        except ConnectionError, TimeoutError, EOFError:
            # Losing the owning bus also revokes the old packet. Still try STOP.
            pass
        finally:
            self.close()

    async def send(
        self,
        value: bytes,
        seconds: float,
        cancel: asyncio.Event | None,
        *,
        on_register: Callable[[], None] | None = None,
    ) -> None:
        if cancel is not None and cancel.is_set():
            raise asyncio.CancelledError
        try:
            await cancellable(self._replace(value, seconds, cancel, on_register), cancel)
        except BaseException:
            self.close()
            raise

    async def _replace(
        self,
        value: bytes,
        seconds: float,
        cancel: asyncio.Event | None,
        on_register: Callable[[], None] | None,
    ) -> None:
        await self.withdraw()
        async with asyncio.timeout(2):
            self._bus = MessageBus(bus_type=BusType.SYSTEM)
            await self._bus.connect()
            (props,) = await self._call(
                "org.freedesktop.DBus.Properties", "GetAll", "s", ["org.bluez.Adapter1"]
            )
            if (
                props["Address"].value.upper() != self._source
                or props["Powered"].value is not True
            ):
                raise ConnectionError
            if cancel is not None and cancel.is_set():
                raise asyncio.CancelledError
            self._advertisement = Advertisement(value, seconds)
            self._bus.export(_PATH, self._advertisement)
            if on_register is not None:
                on_register()
            await self._call(_MANAGER, "RegisterAdvertisement", "oa{sv}", [_PATH, {}])
            self._expiry = asyncio.get_running_loop().call_later(seconds, self.close)
