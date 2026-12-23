"""Actual HA new-install and Configure routes for the fixed ASCII apps."""

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_NAME
from homeassistant.data_entry_flow import FlowResultType

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    AdjustableBedOptionsFlow,
    _bed_type_selector,
)
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.setup_questions import setup_profile_for
from tests.form_helpers import NEW_BED_ROUTES, finish_new_bed, form_fields, start_new_bed, suggested
from tests.test_richmat_family_flow import entry_for

# W.Silver Products lists GV twice, so its name suggests nothing.
PREFIXES = dict.fromkeys(const.RICHMAT_LEGACY_BED_TYPES, "GV") | {"wsilver_legacy": "M4"}


@pytest.mark.parametrize("app", const.RICHMAT_LEGACY_BED_TYPES)
@pytest.mark.parametrize("route", NEW_BED_ROUTES)
async def test_actual_new_install(app, route, hass, mock_bluetooth_service_info):
    prefix = PREFIXES[app]
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    mock_bluetooth_service_info.name = prefix + "123"
    flow._discovery_info = mock_bluetooth_service_info
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=None):
        result = await start_new_bed(flow, route, app)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "profile_questions"
    assert const.CONF_PROTOCOL_VARIANT in form_fields(result["data_schema"])
    if route != "typed":
        assert suggested(result, const.CONF_PROTOCOL_VARIANT) == prefix
    result = await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: prefix})
    assert not result.get("errors")
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await finish_new_bed(flow, result, {CONF_NAME: "Bed"})
    saved = finish.call_args.args[0]
    assert saved[const.CONF_BED_TYPE] == app
    assert saved[const.CONF_PROTOCOL_VARIANT] == prefix
    assert resolve_profile_id(saved) == f"{app}:{prefix}"
    # No position feedback: angle sensing stays off, stored only when it differs.
    assert saved.get(const.CONF_DISABLE_ANGLE_SENSING, True) is True


@pytest.mark.parametrize("app", const.RICHMAT_LEGACY_BED_TYPES)
async def test_configure_keeps_the_app_and_prefix_and_routes_validate(app, hass):
    # The app and prefix change in Reconfigure; Configure keeps them.
    entry = entry_for(
        hass, **{const.CONF_BED_TYPE: app, const.CONF_PROTOCOL_VARIANT: "TH", const.CONF_RMCONTROL_PRODUCT: ""}
    )
    flow = AdjustableBedOptionsFlow(entry)
    flow.hass, flow.handler = hass, entry.entry_id
    result = await flow.async_step_settings()
    assert const.CONF_BED_TYPE not in form_fields(result["data_schema"])
    assert const.CONF_PROTOCOL_VARIANT not in form_fields(result["data_schema"])
    assert _bed_type_selector(app, show_saved_id=True)(app) == app
    profile = setup_profile_for({const.CONF_BED_TYPE: app, const.CONF_PROTOCOL_VARIANT: "TH"})
    assert profile is not None and profile.validate is not None
    assert profile.validate({const.CONF_BED_TYPE: app, const.CONF_PROTOCOL_VARIANT: "Vi"})


@pytest.mark.parametrize("app", const.RICHMAT_LEGACY_BED_TYPES)
def test_a_newly_chosen_app_suggests_the_prefix_from_the_name(app):
    from custom_components.adjustable_bed.config_flow import _apply_route_defaults

    data = {const.CONF_BED_TYPE: const.BED_TYPE_RICHMAT, const.CONF_BLE_DEVICE_NAME: PREFIXES[app] + "123",
            const.CONF_PROTOCOL_VARIANT: "auto"}
    _apply_route_defaults(data, app, None)
    assert data[const.CONF_PROTOCOL_VARIANT] == PREFIXES[app]
    # No matching name: the prefix stays unchosen rather than the catalog's first.
    data = {const.CONF_BED_TYPE: const.BED_TYPE_RICHMAT, const.CONF_BLE_DEVICE_NAME: "Bed"}
    _apply_route_defaults(data, app, None)
    assert const.CONF_PROTOCOL_VARIANT not in data
    title = setup_profile_for({const.CONF_BED_TYPE: app, const.CONF_PROTOCOL_VARIANT: "TH"}).title
    assert title is not None and title({const.CONF_BED_TYPE: app, const.CONF_PROTOCOL_VARIANT: "TH"}).endswith(" TH")


async def test_wsilver_asks_which_version_of_gv_the_app_is(hass, mock_bluetooth_service_info):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    mock_bluetooth_service_info.name = "GV123"
    flow._discovery_info = mock_bluetooth_service_info
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=None):
        result = await start_new_bed(flow, "discovered", "wsilver_legacy")
    assert suggested(result, const.CONF_PROTOCOL_VARIANT) is None
    # The picker submits a row's label.
    rows = form_fields(result["data_schema"])[const.CONF_PROTOCOL_VARIANT].rows()
    assert rows["GV (app 3.3.7)"] == "GV" and rows["GV (app 3.5.6)"] == "GV2"
    assert (await flow.async_step_profile_questions({})).get("errors")
    result = await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: "GV2"})
    assert not result.get("errors")
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await finish_new_bed(flow, result, {CONF_NAME: "Bed"})
    assert resolve_profile_id(finish.call_args.args[0]) == "wsilver_legacy:GV2"
