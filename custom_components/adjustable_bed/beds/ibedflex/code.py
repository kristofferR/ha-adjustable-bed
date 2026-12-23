"""The four digit user code: the setup check, the repair issue and the saved value."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from enum import StrEnum
from typing import TYPE_CHECKING

from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers.issue_registry import (
    IssueSeverity,
    async_create_issue,
    async_delete_issue,
)

from ...codec import aireloom_adapt as wire
from ...command_scheduler import note_write_not_counted
from ...const import BED_TYPE_IBEDFLEX, CONF_BED_TYPE, DOMAIN
from ...profiles import ibedflex as app

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.config_entries import ConfigEntry

ISSUE_PREFIX = "ibedflex_code_"


class CodeStatus(StrEnum):
    ACCEPTED = "accepted"
    # The mattress has no code of its own, so there is none to ask for.
    NOT_SET = "not_set"
    REFUSED = "refused"
    INCONCLUSIVE = "inconclusive"


def status(reply: bytes) -> CodeStatus:
    if not reply:
        return CodeStatus.INCONCLUSIVE
    return {1: CodeStatus.ACCEPTED, 0: CodeStatus.REFUSED}.get(reply[0], CodeStatus.NOT_SET)


async def async_check_code(client: BleakClient, address: str, code: str | None) -> CodeStatus:
    """Try the saved or default code on a connection setup owns. Nothing moves."""
    service = client.services.get_service(wire.SERVICES[wire.SERIAL])
    char = service.get_characteristic(wire.SERIAL) if service is not None else None
    if char is None:
        return CodeStatus.INCONCLUSIVE
    reply: asyncio.Future[CodeStatus] = asyncio.get_running_loop().create_future()

    def notified(_char: BleakGATTCharacteristic, data: bytearray) -> None:
        with suppress(ValueError):
            payload = wire.reply_data(wire.CHECK_CODE, bytes(data))
            if payload is not None and not reply.done():
                reply.set_result(status(payload))

    try:
        async with asyncio.timeout(app.FIRST_REPLY):
            await client.start_notify(char, notified)
            await client.write_gatt_char(
                char,
                wire.user_code(wire.CHECK_CODE, code or app.default_code(address)),
                response="write" in char.properties,
            )
            note_write_not_counted()
            return await reply
    except TimeoutError, BleakError, ConnectionError:
        return CodeStatus.INCONCLUSIVE
    finally:
        with suppress(BleakError, ConnectionError, TimeoutError):
            async with asyncio.timeout(3):
                await client.stop_notify(char)


def _issue_id(address: str) -> str:
    return ISSUE_PREFIX + address.replace(":", "_").lower()


def clear_code_issue(hass: HomeAssistant, address: str) -> None:
    async_delete_issue(hass, DOMAIN, _issue_id(address))


async def async_clear_code_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the repair on every setup. A connection that is refused raises it again."""
    if address := entry.data.get(CONF_ADDRESS):
        clear_code_issue(hass, address)


def raise_code_issue(hass: HomeAssistant, address: str, name: str, entry_id: str) -> None:
    """Ask for the code in Repairs while the mattress refuses the saved one."""
    async_create_issue(
        hass,
        DOMAIN,
        _issue_id(address),
        config_entry_id=entry_id,
        is_fixable=True,
        # Raised again on every connection while it applies.
        is_persistent=False,
        severity=IssueSeverity.ERROR,
        data={"entry_id": entry_id},
        translation_key="ibedflex_code",
        translation_placeholders={"name": name},
    )


def save_code(hass: HomeAssistant, entry: ConfigEntry, code: str) -> bool:
    """Save the code. The entry's update listener reloads it, which checks the new code."""
    if entry.data.get(CONF_BED_TYPE) != BED_TYPE_IBEDFLEX:
        return False
    clear_code_issue(hass, entry.data[CONF_ADDRESS])
    hass.config_entries.async_update_entry(entry, data={**entry.data, app.CONF_USER_CODE: code})
    return True
