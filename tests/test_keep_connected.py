"""The Bluetooth connection mode decides how long a bed keeps its link (issue #700)."""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.base import BedController
from custom_components.adjustable_bed.config_flow import AdjustableBedOptionsFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.services import (
    _capture_command_admission,
    _preflight_and_execute,
)

from .conftest import TEST_ADDRESS, TEST_NAME
from .test_n32_motion_bed import make_bed
from .test_n32_motion_bed_runtime import entry as n32_entry


def _keeson_entry(hass: HomeAssistant, **settings: object) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title=TEST_NAME,
        data={
            CONF_ADDRESS: TEST_ADDRESS,
            CONF_NAME: TEST_NAME,
            const.CONF_BED_TYPE: const.BED_TYPE_KEESON,
            const.CONF_PROTOCOL_VARIANT: const.KEESON_VARIANT_ERGOMOTION,
            const.CONF_MOTOR_COUNT: 2,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_PREFERRED_ADAPTER: "auto",
            **settings,
        },
        unique_id=TEST_ADDRESS,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.mark.parametrize(
    ("mode", "keeps_link", "handoff"),
    [
        (const.CONNECTION_MODE_ALWAYS, True, False),
        (const.CONNECTION_MODE_RELEASE, False, True),
        (const.CONNECTION_MODE_IDLE, False, False),
    ],
)
async def test_connection_mode_sets_the_link_lifetime(
    hass: HomeAssistant,
    mock_coordinator_connected: None,
    mode: str,
    keeps_link: bool,
    handoff: bool,
) -> None:
    del mock_coordinator_connected
    coordinator = AdjustableBedCoordinator(
        hass,
        _keeson_entry(
            hass, **{const.CONF_CONNECTION_MODE: mode, const.CONF_IDLE_DISCONNECT_SECONDS: 25}
        ),
    )

    assert await coordinator.async_connect()
    assert (coordinator._disconnect_timer is None) is keeps_link
    assert coordinator._disconnect_after_operation_enabled() is handoff
    if mode == const.CONNECTION_MODE_IDLE:
        assert coordinator._idle_disconnect_delay() == 25

    # Command completion re-arms the idle timer through the same path.
    coordinator._reset_disconnect_timer()
    assert (coordinator._disconnect_timer is None) is keeps_link
    coordinator._cancel_disconnect_timer()


async def test_kept_link_reconnects_on_demand_after_drop(
    hass: HomeAssistant,
    mock_coordinator_connected: None,
    mock_bleak_client: MagicMock,
) -> None:
    """A dropped kept link waits for the next command, like persistent controllers.

    Some Keeson receivers drop idle links and stop advertising after repeated
    timer reconnects (#369), so no reconnect timer may be scheduled.
    """
    del mock_coordinator_connected
    coordinator = AdjustableBedCoordinator(
        hass, _keeson_entry(hass, **{const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS})
    )
    assert await coordinator.async_connect()
    mock_bleak_client.is_connected = False

    coordinator._on_disconnect(mock_bleak_client)

    assert coordinator._reconnect_timer is None
    assert coordinator.client is None


async def _release_beds(hass: HomeAssistant) -> list[AdjustableBedCoordinator]:
    """Two connected Release-mode beds whose dropped links cannot come back."""
    beds: list[AdjustableBedCoordinator] = []
    for address in ("AA:BB:CC:DD:EE:51", "AA:BB:CC:DD:EE:52"):
        bed = AdjustableBedCoordinator(
            hass,
            n32_entry(
                hass, address=address, **{const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_RELEASE}
            ),
        )
        _, _, client = make_bed()
        client.disconnect.side_effect = lambda client=client: setattr(client, "is_connected", False)
        bed._client = client
        bed._controller = await create_controller(
            bed, const.BED_TYPE_N32_MOTION_BED, "auto", client
        )
        bed._async_connect_locked = AsyncMock(return_value=False)
        beds.append(bed)
    return beds


async def test_a_batch_keeps_each_checked_bed_connected_until_written(
    hass: HomeAssistant,
) -> None:
    """A bed checked early keeps its link while the batch writes the others.

    Release mode drops a link a second after a command. A write that takes
    longer than that used to drop the next bed's checked link, and a failed
    reconnect left the batch half-done.
    """
    beds = await _release_beds(hass)
    written: list[str] = []

    async def write(controller: BedController) -> None:
        written.append(controller._coordinator.address)
        # The write takes longer than the one-second release handoff.
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
        await hass.async_block_till_done(wait_background_tasks=True)

    try:
        await _preflight_and_execute(
            [(bed, const.SIDE_BOTH) for bed in beds], BedController, write, require_live=True
        )
        assert written == [bed.address for bed in beds]
        # A written bed hands its link back at once, freeing its adapter slot.
        first, last = beds
        assert not first.is_connected
        assert last.is_connected and last._disconnect_timer is not None
    finally:
        for bed in beds:
            await bed.async_shutdown()


async def test_a_checked_bed_whose_write_is_skipped_gets_its_timer_back(
    hass: HomeAssistant,
) -> None:
    """A STOP that skips a checked bed's write still releases its link."""
    beds = await _release_beds(hass)
    targets = [(bed, const.SIDE_BOTH) for bed in beds]
    admissions = [_capture_command_admission(bed, side) for bed, side in targets]
    # A STOP after the call started leaves the second bed's admission stale.
    stale = admissions[1]
    admissions[1] = dataclasses.replace(
        stale, expected_stop_epochs={const.SIDE_BOTH: stale.expected_stop_epochs[const.SIDE_BOTH] + 1}
    )
    written: list[str] = []

    async def write(controller: BedController) -> None:
        written.append(controller._coordinator.address)

    try:
        await _preflight_and_execute(
            targets, BedController, write, require_live=True, admissions=admissions
        )
        assert written == [beds[0].address]
        skipped = beds[1]
        assert skipped.is_connected and skipped._disconnect_timer is not None
    finally:
        for bed in beds:
            await bed.async_shutdown()


async def test_options_save_the_connection_mode_and_its_seconds(hass: HomeAssistant) -> None:
    entry = _keeson_entry(hass)
    flow = AdjustableBedOptionsFlow(entry)
    flow.handler, flow.hass = entry.entry_id, hass

    rendered = await flow.async_step_settings()
    fields = {marker.schema for marker in rendered["data_schema"].schema}
    assert {const.CONF_CONNECTION_MODE, const.CONF_IDLE_DISCONNECT_SECONDS} <= fields
    assert "disconnect_after_command" not in fields

    result = await flow.async_step_settings(
        {const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE, const.CONF_IDLE_DISCONNECT_SECONDS: 90.0}
    )

    assert result["type"] == "create_entry"
    assert entry.data[const.CONF_CONNECTION_MODE] == const.CONNECTION_MODE_IDLE
    assert entry.data[const.CONF_IDLE_DISCONNECT_SECONDS] == 90


async def test_options_reject_seconds_out_of_range(hass: HomeAssistant) -> None:
    entry = _keeson_entry(hass)
    flow = AdjustableBedOptionsFlow(entry)
    flow.handler, flow.hass = entry.entry_id, hass

    result = await flow.async_step_settings({const.CONF_IDLE_DISCONNECT_SECONDS: 301})

    assert result["errors"] == {const.CONF_IDLE_DISCONNECT_SECONDS: "invalid_idle_seconds"}


@pytest.mark.parametrize("bed_type", ["doublesleep", "sleep_number_mcr", "okin_rf_eco_bt"])
async def test_beds_that_hold_their_link_hide_the_connection_mode(
    hass: HomeAssistant, bed_type: str
) -> None:
    entry = _keeson_entry(hass, **{const.CONF_BED_TYPE: bed_type})
    flow = AdjustableBedOptionsFlow(entry)
    flow.handler, flow.hass = entry.entry_id, hass

    rendered = await flow.async_step_settings()

    fields = {marker.schema for marker in rendered["data_schema"].schema}
    assert const.CONF_CONNECTION_MODE not in fields
    assert const.CONF_IDLE_DISCONNECT_SECONDS not in fields
