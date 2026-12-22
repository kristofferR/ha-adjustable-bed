"""A passive Malouf receiver's state is learned over links an action already opened."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.malouf.state import MASSAGE_REMAINING_MINUTES
from custom_components.adjustable_bed.codec.malouf import TRANSPORTS
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator

pytestmark = pytest.mark.usefixtures("mock_coordinator_connected")

_NOTIFY = TRANSPORTS["okin_legacy"].notify_characteristic
_LIGHT_ON_20_MIN = bytearray.fromhex("f4fe160000000000000000100000000000004002")
_FIRST_REPORT = "custom_components.adjustable_bed.beds.malouf.first_report"
_RELEASE = 0.05
_WAIT = 2.0


def _client() -> MagicMock:
    characteristic = MagicMock(uuid=_NOTIFY, properties=["notify"])
    service = MagicMock(uuid=TRANSPORTS["okin_legacy"].notify_service)
    service.get_characteristic.side_effect = lambda uuid: (
        characteristic if uuid == _NOTIFY else None
    )
    client = MagicMock(is_connected=False, services=[service])
    for method in ("start_notify", "stop_notify", "write_gatt_char", "pair"):
        setattr(client, method, AsyncMock())

    async def disconnect() -> None:
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


@pytest.fixture
def links(monkeypatch: pytest.MonkeyPatch) -> list[MagicMock]:
    """Every connection opened, in order."""
    opened: list[MagicMock] = []

    async def establish(*_args: object, **_kwargs: object) -> MagicMock:
        client = _client()
        client.is_connected = True
        client.others_open = [link for link in opened if link.is_connected]
        opened.append(client)
        return client

    package = "custom_components.adjustable_bed"
    monkeypatch.setattr(f"{package}.coordinator_connection.establish_connection", establish)
    monkeypatch.setattr(f"{package}.coordinator_connection._COMMAND_BURST_GRACE_SECONDS", _RELEASE)
    monkeypatch.setattr(f"{_FIRST_REPORT}.LEGACY_LIGHT_REPORT_WAIT_SECONDS", _WAIT)
    return opened


def _bed(hass, address: str = "AA:BB:CC:DD:EE:FF") -> AdjustableBedCoordinator:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={
            "address": address,
            "name": "Bed",
            const.CONF_BED_TYPE: const.BED_TYPE_MALOUF_LEGACY_OKIN,
            const.CONF_MOTOR_COUNT: 2,
            const.CONF_HAS_MASSAGE: True,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_RELEASE,
        },
    )
    entry.add_to_hass(hass)
    return AdjustableBedCoordinator(hass, entry)


async def _toggle_light(controller) -> None:
    await controller.lights_toggle()


async def _step_massage(controller) -> None:
    await controller.massage_toggle()


@pytest.mark.parametrize("press", [_toggle_light, _step_massage])
async def test_press_keeps_its_link_until_the_first_report(hass, links, press) -> None:
    bed = _bed(hass)
    await bed.async_execute_controller_command(press)
    await asyncio.sleep(5 * _RELEASE)
    assert links[0].is_connected

    # The wait does not occupy the command lane.
    async with asyncio.timeout(_WAIT / 2):
        await bed.async_execute_controller_command(_step_massage, cancel_running=False)
    assert links[0].write_gatt_char.await_count == 2
    assert links[0].is_connected

    bed.controller._notification_handler(MagicMock(uuid=_NOTIFY), _LIGHT_ON_20_MIN)
    assert bed.controller_state[MASSAGE_REMAINING_MINUTES] == 20
    await asyncio.sleep(5 * _RELEASE)
    assert not links[0].is_connected and len(links) == 1
    await bed.async_shutdown()


async def test_link_is_released_when_no_report_arrives(hass, links, monkeypatch) -> None:
    monkeypatch.setattr(f"{_FIRST_REPORT}.LEGACY_LIGHT_REPORT_WAIT_SECONDS", 0.2)
    bed = _bed(hass)
    await bed.async_execute_controller_command(_toggle_light)
    await asyncio.sleep(0.2 + 5 * _RELEASE)
    assert not links[0].is_connected and len(links) == 1
    await bed.async_shutdown()


async def test_sequential_pair_never_waits_for_a_report_or_opens_a_second_link(
    hass, links
) -> None:
    left, right = _bed(hass, "AA:BB:CC:DD:EE:01"), _bed(hass, "AA:BB:CC:DD:EE:02")
    entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "malouf"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass,
        entry,
        {const.SIDE_LEFT: left, const.SIDE_RIGHT: right},
        connection_mode=const.PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    async with asyncio.timeout(_WAIT / 2):
        await pair.async_execute_controller_command(_toggle_light, side=const.SIDE_BOTH)
    assert not any(link.is_connected for link in links)

    await asyncio.sleep(5 * _RELEASE)
    assert [link.others_open for link in links] == [[], []]
    # A wait left behind would also keep the next link open.
    assert left._command_connection_holds == right._command_connection_holds == 0
    await left.async_shutdown()
    await right.async_shutdown()
