"""The separately selected HJ_Bed receiver on the Thomas OLD Settings route."""

import json

from homeassistant.const import CONF_ADDRESS

from ...errors import BedNotConnectedError, invalid
from ..entity_specs import ControllerStateSensorSpec
from ..ruf_richmat.protocol import crc8, sleep_frame
from ..ruf_richmat.sleep import (
    CHARACTERISTIC,
    SERVICE,
    _setting_key,
)
from .app_sleep import RichmatMHAppSleepController


class ThomasSleepController(RichmatMHAppSleepController):
    app_labels = {"thomas": "Thomas Cole Sleep"}

    @property
    def _subscription_attempts(self) -> int:
        # FastBle counts the first subscription in the three-attempt budget.
        return 3

    @property
    def _sleep_write_response(self) -> bool:
        return self._char is not None and "write-without-response" not in self._char.properties

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            spec
            for spec in super().controller_state_sensor_specs
            if not spec.key.endswith("_state")
        )

    async def async_discover_capabilities(self) -> None:
        client = self.client
        selected = self._coordinator.entry.data.get(CONF_ADDRESS)
        if (
            client is None
            or not client.is_connected
            or not isinstance(selected, str)
            or not selected
            or client.address.casefold() != selected.casefold()
            or self._coordinator.address.casefold() != selected.casefold()
        ):
            raise BedNotConnectedError("richmat_thomas_sleep")
        table = client.services
        services = [service for service in table if service.uuid.lower() == SERVICE]
        if len(services) != 1:
            raise BedNotConnectedError("richmat_thomas_sleep")
        chars = [
            char for char in services[0].characteristics if char.uuid.lower() == CHARACTERISTIC
        ]
        if len(chars) != 1 or table.get_characteristic(chars[0].handle) is not chars[0]:
            raise BedNotConnectedError("richmat_thomas_sleep")
        await super().async_discover_capabilities()

    async def set_sleep_option(self, setting: str, option: str) -> None:
        if self._attributes is None:
            raise invalid("richmat_thomas_sleep_attributes")
        if (
            setting == "right_intervention"
            and self._coordinator.controller_state.get(_setting_key("mode")) != "double"
        ):
            raise invalid("richmat_thomas_sleep_right")
        await super().set_sleep_option(setting, option)

    def _notify(self, sender: object, data: bytearray, /) -> None:
        if sender is not self._char or not data:
            return
        self.forward_raw_notification(CHARACTERISTIC, bytes(data))
        if data[0] == 0xFA:
            if len(data) < 4:
                return
            self._buffer.clear()
            if 18 < data[1] < 128 and len(data) < data[1] + 2:
                self._buffer.extend(data)
                return
            frame = bytes(data)
        elif self._buffer:
            self._buffer.extend(data)
            if len(self._buffer) < self._buffer[1] + 2:
                return
            frame = bytes(self._buffer)
            self._buffer.clear()
        else:
            return
        if crc8(frame[3:]) == frame[2]:
            self._apply_frame(frame)

    def _apply_frame(self, frame: bytes) -> None:
        if frame[3] == 0x12:
            # The app acknowledges valid framing before parsing attributes.
            try:
                value = json.loads(frame[4:])
            except ValueError, UnicodeError:
                value = None
            if not isinstance(value, dict):
                self._attributes = None
                self._queue_reply(sleep_frame(0xA5, b"\x12"))
                return
        super()._apply_frame(frame)
