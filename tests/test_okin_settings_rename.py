"""The shared rename action on the DEWERT, Hästens and HILDING ANDERS settings pages."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds import okin_remote_bts
from custom_components.adjustable_bed.codec import okin_nframe as codec
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.profiles import okin_remote_bts as app
from custom_components.adjustable_bed.services import async_register_services
from scripts.wire_snapshot import virtual_time
from tests.test_okin_family_flow import ADDRESS, entry_for
from tests.test_okin_remote_bts import receiver

ENTRIES = {
    const.BED_TYPE_DEWERT_SMART_REMOTE: {
        const.CONF_PROTOCOL_VARIANT: "bed 4mot 8 buttons",
        const.CONF_DEWERT_SMART_REMOTE_RECEIVER: ADDRESS,
    },
    const.BED_TYPE_HASTENS: {
        const.CONF_PROTOCOL_VARIANT: "HE150",
        const.CONF_HASTENS_RECEIVER_ADDRESS: ADDRESS,
    },
    const.BED_TYPE_HILDING_ANDERS: {const.CONF_HILDING_ANDERS_RECEIVER_ADDRESS: ADDRESS},
}


async def _rename(hass, monkeypatch, bed_type, name, *, css, plain, advertised="Receiver"):
    entry = entry_for(hass, {
        const.CONF_BED_TYPE: bed_type, const.CONF_CONNECTION_MODE: "always", **ENTRIES[bed_type],
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    settings, recorder, clock = receiver(css=css, plain=plain, settings_only=True)
    connections = []

    async def close():
        settings.is_connected = False

    async def connect(*_args, **kwargs):
        assert kwargs["use_services_cache"] is False
        connections.append(settings)
        return settings

    settings.disconnect = AsyncMock(side_effect=close)
    monkeypatch.setattr(okin_remote_bts, "establish_connection", connect)
    monkeypatch.setattr(
        okin_remote_bts, "async_wait_for_advertisement",
        AsyncMock(return_value=(None, SimpleNamespace(address=ADDRESS, name=advertised))),
    )
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    await async_register_services(hass)
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    try:
        with virtual_time(clock):
            await hass.services.async_call(
                const.DOMAIN, "rename", {"device_id": device.id, "name": name}, blocking=True,
            )
        assert not any(client.is_connected for client in connections)
        return [(char, response, data.hex()) for _, char, response, data in recorder.events]
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("bed_type", [const.BED_TYPE_DEWERT_SMART_REMOTE, const.BED_TYPE_HASTENS])
@pytest.mark.parametrize(("css", "target", "frame"), [
    # A CSS service takes precedence: record 04 with the UTF-8 length first.
    (True, codec.SETTINGS_WRITE_UUID, "0804536fc3b861626564"),
    (False, app.NAME_WRITE, "536fc3b861626564"),
])
async def test_settings_page_writes_the_css_record_else_the_plain_name(
    hass, monkeypatch, bed_type, css, target, frame,
):
    events = await _rename(hass, monkeypatch, bed_type, "Soøabed", css=css, plain=True)
    assert events == [(target, True, frame)]


@pytest.mark.parametrize("bed_type", [const.BED_TYPE_DEWERT_SMART_REMOTE, const.BED_TYPE_HASTENS])
async def test_settings_page_limits_the_name_by_role(hass, monkeypatch, bed_type):
    # 19 UTF-8 bytes fit the plain name (20) but not the CSS record (18).
    with pytest.raises(ServiceValidationError) as error:
        await _rename(hass, monkeypatch, bed_type, "x" * 19, css=True, plain=True)
    assert error.value.translation_placeholders == {"limit": "18"}
    with pytest.raises(ServiceValidationError) as error:
        await _rename(hass, monkeypatch, bed_type, "x" * 21, css=False, plain=True)
    assert error.value.translation_placeholders == {"limit": "20"}


async def test_hilding_anders_writes_the_trimmed_name_without_a_record(hass, monkeypatch):
    # The app has no CSS route: it writes the name characteristic's raw UTF-8 bytes.
    events = await _rename(
        hass, monkeypatch, const.BED_TYPE_HILDING_ANDERS, "  Soøabed\t", css=True, plain=True,
    )
    assert events == [(app.NAME_WRITE, True, "536fc3b861626564")]
    # The limit counts 30 UTF-16 units, not bytes or characters: an emoji uses two.
    events = await _rename(hass, monkeypatch, const.BED_TYPE_HILDING_ANDERS, "😀" * 15, css=False, plain=True)
    assert events == [(app.NAME_WRITE, True, "f09f9880" * 15)]
    with pytest.raises(ServiceValidationError) as error:
        await _rename(hass, monkeypatch, const.BED_TYPE_HILDING_ANDERS, "😀" * 16, css=False, plain=True)
    assert error.value.translation_key == "hilding_anders_name"


async def test_hilding_anders_writes_a_name_the_receiver_already_advertises(hass, monkeypatch):
    events = await _rename(
        hass, monkeypatch, const.BED_TYPE_HILDING_ANDERS, "Bed", css=False, plain=True, advertised="Bed",
    )
    assert events == [(app.NAME_WRITE, True, "426564")]


async def test_settings_page_skips_a_name_the_receiver_already_advertises(hass, monkeypatch):
    events = await _rename(
        hass, monkeypatch, const.BED_TYPE_HASTENS, "Bed", css=False, plain=True, advertised="Bed",
    )
    assert events == []
