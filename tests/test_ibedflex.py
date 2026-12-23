"""iBedFLEX, BlueTec, Rezet and NGmatt: every type and arrangement, the user code, and work no frame stops."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError, BleakGATTProtocolError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.ibedflex import controller as module
from custom_components.adjustable_bed.beds.ibedflex.code import CodeStatus, async_check_code
from custom_components.adjustable_bed.codec import aireloom_adapt as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow, CapabilityReport
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import ibedflex as app
from custom_components.adjustable_bed.profiles.aireloom_adapt import PREFIX, clock_frame
from custom_components.adjustable_bed.redaction import REDACTED, redact_data
from custom_components.adjustable_bed.repairs import async_create_fix_flow
from custom_components.adjustable_bed.setup_questions import SETUP_PROFILES
from scripts.wire_beds.ibedflex import Mattress
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests import ibedflex_vectors as v
from tests.fake_mattress import ADDRESS, Setup, skip_waits
from tests.form_helpers import past_fitting_apps, select_options, suggested

pytestmark = pytest.mark.usefixtures("mock_coordinator_connected", "enable_custom_integrations")
LEVELS = app.LEVELS


@pytest.fixture
def setup(hass, mock_bleak_client, monkeypatch):
    async def start(
        model: str = "NGmatt", layout: str = "two_sleepers", *, own: str = "5566", saved: str = "",
        variant: str = "auto",
    ) -> Setup:
        skip_waits(monkeypatch, 1, 1.5)
        data = {
            "bed_type": "ibedflex", "product_type": model, "ibedflex_layout": layout,
            "protocol_variant": variant,
        }
        if saved:
            data["ibedflex_user_code"] = saved
        bed = Mattress(model, layout, own, variant)
        return await Setup(hass, mock_bleak_client, bed, "ibedflex", data).start()

    return start


def answer(setup: Setup, *replies: str) -> None:
    """Accept firmness frames with these reports only."""
    respond = setup.bed.respond

    def only(action, uuid, data, now_ms, notify):
        if action == "write" and uuid == wire.PROFILE:
            for reply in replies:
                notify(uuid, bytes.fromhex(reply))
            return b""
        return respond(action, uuid, data, now_ms, notify)

    setup.bed.respond = only


# Codec and profile


@pytest.mark.parametrize(("model", "side", "mode", "levels", "frame"), v.FIRMNESS)
def test_firmness_frames(model, side, mode, levels, frame):
    layout = app.LAYOUTS["one_sleeper" if mode == 0xBF else "two_sleepers"]
    assert app.Mattress(app.MODELS[model], layout).firmness(side, levels).hex() == frame


def test_other_frames_come_from_the_shared_codec():
    assert app.default_code(ADDRESS) == "5566"
    assert wire.user_code(wire.CHECK_CODE, "5566").hex() == v.CHECK_DEFAULT
    assert wire.user_code(wire.CHECK_CODE, "1234").hex() == v.CHECK_1234
    assert wire.user_code(wire.SET_CODE, "1234").hex() == v.SET_1234
    assert wire.serial(wire.RESET_CODE).hex() == v.RESET
    assert clock_frame(v.CLOCK[0]).hex() == v.CLOCK[1]
    assert wire.calibration("left", 75, 255).hex() == v.BODY_255
    assert {side: frame.hex() for side, frame in wire.STOPS.items()} == v.SESSIONS
    assert wire.stored_profile(bytes.fromhex(v.STORED))[:4] == (
        wire.Value(10, "mb"), wire.Value(-10, "s"), wire.Value(5, "s"), wire.Value(0, "mb"),
    )
    assert app.firmware(bytes.fromhex("200a05")) == ("2.0.10", "5")
    assert app.firmware(bytes.fromhex("01013f")) == ("1.1.63", "-")


def test_refill_and_copy():
    bed = app.Mattress(app.MODELS["NGmatt"], app.LAYOUTS["one_sleeper"])
    medium = (wire.Value(30, "mb"),) * 12
    low = (30, 30, 10, *([30] * 9))
    assert bed.refill(medium, low).hex() == v.REFILL_ZONE_3
    assert bed.refill(medium, (22,) * 12) is None
    assert bed.refill((wire.Value(-10, "s"),) * 12, (0,) * 12) is None
    assert bed.copied("left", medium).hex() == v.COPY_LEFT
    # The app only looks at the sides and tubes this mattress has.
    right = app.Mattress(app.MODELS["NGM-LC"], app.LAYOUTS["right"])
    assert right.refill(medium, (0,) * 12).hex()[8:] == "0000" * 6 + "001e001e" + "0000" * 4


@pytest.mark.parametrize(
    ("variant", "name", "model", "side", "mode", "levels", "frame"),
    [("rezet", *row) for row in v.REZET] + [("ngmatt", *row) for row in v.NGMATT],
)
def test_rezet_and_ngmatt_firmness_frames(variant, name, model, side, mode, levels, frame):
    models = app.APPS[variant].models
    assert app.model_for(name, models) == model
    layout = app.LAYOUTS["one_sleeper" if mode == 0xBF else "two_sleepers"]
    assert app.Mattress(models[model], layout).firmness(side, levels).hex() == frame


def test_rezet_frames_and_reports_are_the_shared_ones():
    address, code, check = v.REZET_KEY
    assert app.default_code(address) == code
    assert wire.user_code(wire.CHECK_CODE, code).hex() == check
    stored = wire.stored_profile(bytes.fromhex(v.REZET_STORED))
    assert [target.value for target in stored] == [-10, -6, 10, 30, 70, 127] * 2
    bed = app.Mattress(app.APPS["rezet"].models["NGM-WF"], app.LAYOUTS["one_sleeper"])
    assert bed.copied("left", stored).hex() == v.REZET_COPY
    for model, layout, targets, pressures, frame in v.REZET_REFILL:
        values = tuple(wire.Value(x, "s" if x < 0 else "mb") for x in targets)
        mattress = app.Mattress(app.MODELS[model], app.LAYOUTS[layout])
        assert mattress.refill(values, pressures).hex() == frame


def test_ngmatt_frames_and_reports_are_the_shared_ones():
    assert tuple(wire.calibration(side, 70, 170).hex() for side in ("left", "right")) == v.NGMATT_BODY
    for epoch, frame in v.NGMATT_CLOCK:
        assert clock_frame(epoch).hex() == frame
    soft = (wire.Value(15, "mb"),) * 12
    lc = app.Mattress(app.APPS["ngmatt"].models["NGM-LC"], app.LAYOUTS["two_sleepers"])
    assert lc.refill(soft, (0,) * 12).hex() == v.NGMATT_REFILL_LC
    stored = wire.stored_profile(bytes.fromhex(v.NGMATT_STORED))
    assert [target.value for target in stored] == [10, 30, 70, 127, -10, -6, -3, 5, 0, 15, 126, 10]
    assert [target.unit for target in stored] == ["mb"] * 4 + ["s"] * 4 + ["mb"] * 4
    for data, versions in v.NGMATT_VERSIONS:
        assert app.firmware(bytes.fromhex(data)) == versions


@pytest.mark.parametrize(
    ("zones", "result"),
    ((bytes(12), "passed"), (b"\0\4", "leak"), (b"\x08", "sensor_fault"), (b"\1", "fault"), (b"\2", "fault")),
)
def test_leak_verdict(zones, result):
    assert app.leak_result(zones) == result


# Detection and setup


@pytest.mark.parametrize(
    ("name", "first", "seed"),
    (
        ("NGM-LC", "ibedflex", "NGM-LC"),
        ("NGmatt", "ibedflex", "NGmatt"),
        ("ERA-TP", "ibedflex", "NGmatt"),
        ("WTC-02", "ibedflex", "NGM-WF"),
        ("Mattress", "aireloom_adapt", "NGmatt"),
        ("NGM-WF", "ibedflex", "NGM-WF"),
        ("RZT-TP", "ibedflex", "NGM-WF"),
    ),
)
def test_new_setup_offers_both_apps(mock_bluetooth_service_info, name, first, seed):
    info = mock_bluetooth_service_info
    info.name, info.manufacturer_data, info.raw = name, {}, b""
    info.service_uuids = [PREFIX + "ffeeddccbbaa"]
    result = detect_new_bed(info)
    assert result.bed_type == first and result.confidence < 0.5
    shared = {"auto_pilot_2"} if name.startswith(("WTC-", "RZT-")) else set()
    assert {result.bed_type, *(result.ambiguous_types or ())} == {"ibedflex", "aireloom_adapt"} | shared
    # A mattress already set up on Aireloom Adapt is not asked about it.
    assert detect_bed_type_detailed(info).bed_type == "aireloom_adapt"
    assert not detect_bed_type_detailed(info).ambiguous_types
    seeded = SETUP_PROFILES["ibedflex"].seed
    assert seeded is not None and seeded(MagicMock(), {}, info)["product_type"] == seed


@pytest.mark.parametrize(
    ("name", "offered", "seed"),
    (
        ("WTC-X5", ["auto_pilot_2", "ibedflex"], "wtc_x"),
        ("WTC-X3", ["auto_pilot_2", "ibedflex"], "wtc_x_readings"),
        ("WTC-X61B", ["auto_pilot_2", "ibedflex"], "wtc_x"),
        ("BCG", ["auto_pilot_2", "ibedflex"], "NGmatt"),
        ("wtc-x5", ["ibedflex"], "NGmatt"),
        ("WTC-X5 2", ["auto_pilot_2"], None),
        ("IoT-Mattress", ["auto_pilot_2"], None),
        ("IoT-X1", ["auto_pilot_2"], None),
    ),
)
def test_names_bluetec_finds_without_the_service(mock_bluetooth_service_info, name, offered, seed):
    info = mock_bluetooth_service_info
    info.name, info.manufacturer_data, info.raw, info.service_uuids = name, {}, b"", []
    result = detect_new_bed(info)
    assert [result.bed_type, *(result.ambiguous_types or ())] == offered
    assert result.confidence < 0.5
    configured = detect_bed_type_detailed(info)
    assert configured.bed_type != "ibedflex" and not configured.ambiguous_types
    seeded = SETUP_PROFILES["ibedflex"].seed
    if seed and seeded:
        assert seeded(MagicMock(), {}, info)["product_type"] == seed


@pytest.mark.parametrize(("name", "model", "frame"), v.NAMES)
def test_bluetec_names_get_the_frame_their_type_takes(name, model, frame):
    assert app.model_for(name) == model
    bed = app.Mattress(app.MODELS[model], app.LAYOUTS["left"])
    if frame is not None:
        assert bed.firmness("left", (2,) * 6).hex() == frame
    assert bed.model.firmness is (frame is not None)


def test_odd_stored_words():
    values = wire.stored_profile(bytes.fromhex(v.STORED_ODD))
    assert [value.value for value in values] == [-10, 10, 10, -6, -3, 63, 64, 127, -128, 0, -1, 0]
    assert [value.unit for value in values] == ["s"] * 7 + ["mb"] * 3 + ["s", "mb"]


def test_the_advertised_name_beats_an_older_one(mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name, info.manufacturer_data, info.service_uuids = "NGmatt", {}, []
    info.raw = b"\x07\x09WTC-X3"
    result = detect_new_bed(info)
    assert [result.bed_type, *(result.ambiguous_types or ())] == ["auto_pilot_2", "ibedflex"]
    seeded = SETUP_PROFILES["ibedflex"].seed
    assert seeded and seeded(MagicMock(), {}, info)["product_type"] == "wtc_x_readings"


@pytest.mark.parametrize(
    ("name", "app_row", "model"),
    (
        ("RZT-TP", "ibedflex", "NGM-WF"),
        ("NGM-WF", "ibedflex", "NGM-WF"),
        ("RZT-TP", "ibedflex:rezet", "RZT-TP"),
        ("NGM-WF", "ibedflex:rezet", "NGM-WF"),
        ("RZT-TP", "ibedflex:ngmatt", "NGM-WF"),
        ("NGM-LC", "ibedflex:rezet", "NGM-LC"),
        ("WTC-02", "ibedflex:rezet", "NGmatt"),
    ),
)
async def test_the_chosen_app_preselects_its_own_type(
    hass, mock_bluetooth_service_info, mock_establish_connection, name, app_row, model
):
    """The app row is on a step every discovered mattress already has, with iBedFLEX suggested."""
    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = name
    info.manufacturer_data, info.raw, info.service_uuids = {}, b"", [PREFIX + "ffeeddccbbaa"]
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    label = select_options(flow, "bed_type_choice")["ibedflex"]
    assert "Rezet" in label and "NGmatt" in label
    configure = hass.config_entries.flow.async_configure
    flow = await configure(flow["flow_id"], {"bed_type_choice": "ibedflex"})
    assert flow["step_id"] == "bluetooth_confirm"
    assert set(select_options(flow, "bed_type")) == {
        "ibedflex", "ibedflex:rezet", "ibedflex:ngmatt", "another",
    }
    assert suggested(flow, "bed_type") == "ibedflex"
    flow = await configure(flow["flow_id"], {"bed_type": app_row})
    assert flow["step_id"] == "profile_questions"
    assert suggested(flow, "product_type") == model


@pytest.mark.parametrize(
    ("saved", "model", "row", "shown"),
    (
        # The same name is another type in Rezet, so its question starts empty.
        ("auto", "NGM-WF", "ibedflex:rezet", None),
        (None, "NGM-WF", "ibedflex:rezet", None),
        ("rezet", "NGM-WF", "ibedflex", None),
        ("ngmatt", "NGM-WF", "ibedflex", None),
        ("rezet", "NGM-WF", "ibedflex:rezet", "NGM-WF"),
        ("auto", "NGM-WF", "ibedflex", "NGM-WF"),
        (None, "NGM-WF", "ibedflex", "NGM-WF"),
    ),
)
async def test_reconfigure_changes_the_app(hass, saved, model, row, shown):
    data = {
        "address": ADDRESS, "name": "Bed", "bed_type": "ibedflex",
        "product_type": model, "ibedflex_layout": "two_sleepers",
    }
    if saved:
        data["protocol_variant"] = saved
    entry = MockConfigEntry(domain=DOMAIN, title="Bed", unique_id=ADDRESS, data=data)
    entry.add_to_hass(hass)
    manager = hass.config_entries.flow
    flow = await manager.async_init(DOMAIN, context=reconfigure_context(entry))
    flow = await past_fitting_apps(hass, flow)
    flow = await manager.async_configure(flow["flow_id"], {"bed_type": row})
    assert flow["step_id"] == "profile_questions"
    assert suggested(flow, "product_type") == shown
    staged = manager._progress[flow["flow_id"]]._manual_data
    assert (staged.get("protocol_variant") or "auto") == (row.partition(":")[2] or "auto")
    manager.async_abort(flow["flow_id"])


async def test_setup_asks_for_the_code_only_when_the_default_is_refused(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow._pending_entry = {"address": ADDRESS, "bed_type": "ibedflex", "name": "Bed"}
    flow._operation = MagicMock()
    flow._operation.result.payload = CapabilityReport(ibedflex_code_status=CodeStatus.ACCEPTED)
    verified = AsyncMock(return_value={"step_id": "verify_connection"})
    with patch.object(flow, "async_step_verify_connection", verified):
        assert (await flow.async_step_verify_ibedflex_code())["step_id"] == "verify_connection"
        flow._operation.result.payload.ibedflex_code_status = CodeStatus.REFUSED
        form = await flow.async_step_verify_ibedflex_code()
    assert form["step_id"] == "verify_ibedflex_code" and not form["errors"]
    form = await flow.async_step_verify_ibedflex_code({"ibedflex_user_code": "12a4"})
    assert form["errors"] == {"ibedflex_user_code": "invalid_pin"}
    with (
        patch.object(flow, "_async_start_probe_operation") as probe,
        patch.object(flow, "async_step_setup_progress", AsyncMock(return_value={})),
    ):
        await flow.async_step_verify_ibedflex_code({"ibedflex_user_code": "1234"})
    probe.assert_called_once()
    assert flow._pending_entry["ibedflex_user_code"] == "1234"
    # The same refusal again names the user's own code.
    form = await flow.async_step_verify_ibedflex_code()
    assert form["errors"] == {"base": "ibedflex_code"}


@pytest.mark.parametrize(
    ("own", "code", "expected"),
    (("5566", None, CodeStatus.ACCEPTED), ("1234", None, CodeStatus.REFUSED), ("1234", "1234", CodeStatus.ACCEPTED)),
)
async def test_setup_check_sends_the_default_or_saved_code(own, code, expected):
    client, bed = MagicMock(), Mattress("NGmatt", "single", own)
    client.services = FakeServices(case("ibedflex")[1])
    callbacks = {}

    async def subscribe(char, callback):
        callbacks[char.uuid] = callback
        bed.respond("subscribe", char.uuid, b"", 0, lambda *_: None)

    async def write(char, data, response):
        assert response
        bed.respond("write", char.uuid, data, 0, lambda uuid, reply: callbacks[uuid](char, bytearray(reply)))

    client.start_notify, client.stop_notify = subscribe, AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=write)
    assert await async_check_code(client, ADDRESS, code) is expected
    sent = client.write_gatt_char.await_args.args[1].hex()
    assert sent == (v.CHECK_1234 if code else v.CHECK_DEFAULT)
    client.stop_notify.assert_awaited_once()


async def test_refused_code_blocks_controls_and_asks_in_repairs(hass, setup):
    bed = await setup(own="1234")
    assert bed.writes == [v.CHECK_DEFAULT]
    issue_id = f"ibedflex_code_{ADDRESS.replace(':', '_').lower()}"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.is_fixable
    with pytest.raises(ServiceValidationError, match="refused the bed key"):
        await bed.call("select", "select_option", "ibedflex_firmness", option="soft")
    assert bed.writes == []

    flow = await async_create_fix_flow(hass, issue_id, issue.data)
    flow.hass = hass
    assert (await flow.async_step_init({"issue_id": issue_id}))["type"] == "form"
    assert (await flow.async_step_init({"ibedflex_user_code": "12"}))["errors"]
    bed.client.write_gatt_char.reset_mock()
    assert (await flow.async_step_init({"ibedflex_user_code": "1234"}))["type"] == "create_entry"
    await hass.async_block_till_done()
    assert await bed.coordinator.async_connect()
    assert v.CHECK_1234 in bed.writes
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert (await bed.call("select", "select_option", "ibedflex_firmness", option="soft"))
    assert redact_data(dict(bed.entry.data))["ibedflex_user_code"] == REDACTED


async def test_code_actions_save_the_code_and_keep_it_private(hass, setup):
    bed = await setup()
    events = []
    hass.bus.async_listen(EVENT_CALL_SERVICE, lambda event: events.append(event.data))
    options = {"operation": "set_user_code", "settings": {"user_code": "1234"}}
    with pytest.raises(ServiceValidationError):
        await bed.action("ibedflex_mattress", **options)
    assert bed.writes == []
    for bad in ("5566", "123", "12a4"):
        with pytest.raises(ServiceValidationError):
            await bed.action(
                "ibedflex_mattress", operation="set_user_code", confirmed=True, settings={"user_code": bad}
            )
        assert bed.writes == []
    assert v.SET_1234 in await bed.action("ibedflex_mattress", confirmed=True, **options)
    assert "1234" not in str(events)
    assert bed.entry.data["ibedflex_user_code"] == "1234"
    await hass.async_block_till_done()
    assert await bed.coordinator.async_connect()
    assert not bed.coordinator.controller.refused
    sent = await bed.action("ibedflex_mattress", operation="reset_user_code", confirmed=True)
    assert sent[0] == v.RESET
    assert bed.entry.data["ibedflex_user_code"] == ""
    await hass.async_block_till_done()


# Every type and arrangement


@pytest.mark.parametrize(
    ("variant", "model"), [(key, model) for key, row in app.APPS.items() for model in row.models]
)
@pytest.mark.parametrize("layout", app.LAYOUTS)
async def test_every_type_and_arrangement(setup, variant, model, layout):
    bed = await setup(model, layout, variant=variant)
    mode = "bf" if layout == "one_sleeper" else "af"
    assert bed.writes[0] == v.CHECK_DEFAULT and bed.writes[1].startswith("0f0f")
    assert len(bed.writes) == 2
    selects = {
        "one_sleeper": {"ibedflex_firmness": "both"},
        "left": {"ibedflex_firmness": "left"},
        "right": {"ibedflex_firmness": "right"},
        "single": {"ibedflex_firmness": "left"},
        "two_sleepers": {
            "ibedflex_firmness": "both", "ibedflex_firmness_left": "left", "ibedflex_firmness_right": "right",
        },
    }[layout]
    if model == "wtc_x_readings":
        selects = {}
    assert bed.keys("select") == selects.keys()
    for key, side in selects.items():
        for number, level in enumerate(LEVELS):
            frames = await bed.call("select", "select_option", key, option=level)
            assert frames == ["0f" + mode + v.levels(variant, model, side)[number][4:]]
            # The fake bed refuses tubes and pressures its type does not have.
            assert bed.state("select", key).state == level
            assert bed.state("sensor", "ibedflex_activity").state == "idle"
    sessions = {
        "one_sleeper": {"": "both"}, "single": {"": "both"}, "left": {"": "left"}, "right": {"": "right"},
        "two_sleepers": {"": "both", "_left": "left", "_right": "right"},
    }[layout]
    for suffix, side in sessions.items():
        assert await bed.call("button", "press", "ibedflex_end_session" + suffix) == [v.SESSIONS[side]]
    arrangement = v.ONE_SLEEPER if layout == "one_sleeper" else v.TWO_SLEEPERS
    if model == "wtc_x_readings":
        arrangement = v.SHORT["one_sleeper" if layout == "one_sleeper" else "two_sleepers"]
    assert await bed.call("button", "press", "ibedflex_send_layout") == [arrangement]
    assert bed.state("sensor", "ibedflex_activity").state == "idle"
    zones = {"NGmatt": 6, "NGM-LC": 2, "NGM-WF": 0 if variant == "auto" else 6}.get(model, 0)
    halves = {"left": (0,), "single": (0,), "right": (6,)}.get(layout, (0, 6))
    shown = {f"aireloom_adapt_pressure_{half + zone + 1}" for half in halves for zone in range(zones)}
    assert {key for key in bed.keys("sensor") if "pressure" in key} == shown
    assert ("ibedflex_refill" in bed.keys("button")) == (model in ("NGmatt", "NGM-LC"))
    # NGmatt cannot start the leak test.
    assert ("ibedflex_leak_test" in bed.keys("button")) == (variant != "ngmatt")
    assert ("ibedflex_leak_test" in bed.keys("sensor")) == (variant != "ngmatt")
    sides = {"left": {"bed_presence", "body_movement"}}
    sides["single"] = sides["right"] = sides["left"]
    expected = sides.get(layout) or {f"{k}_{s}" for k in ("bed_presence", "body_movement") for s in ("left", "right")}
    assert expected <= bed.keys("binary_sensor")
    assert not any(row.domain == "cover" for row in bed.rows())


async def test_live_status_and_stored_firmness(setup):
    bed = await setup()
    assert bed.state("select", "ibedflex_firmness").state == "soft"
    bed.notify(wire.STATUS, bytes.fromhex(v.STATUS))
    await bed.hass.async_block_till_done()
    state = bed.coordinator.controller_state
    assert [state[key] for key in module.PRESSURES] == [10, 10, 30, 30, 70, 127, 0, 0, 5, 5, 5, 5]
    assert [state[key] for key in module.RECORDING] == ["recording", "standby"]
    assert bed.state("binary_sensor", "bed_presence_left").state == "on"
    assert bed.state("binary_sensor", "bed_presence_right").state == "off"
    assert bed.state("binary_sensor", "body_movement_left").state == "on"
    assert bed.state("binary_sensor", "body_movement_right").state == "off"
    # Sides set apart have no common firmness.
    await bed.call("select", "select_option", "ibedflex_firmness_left", option="firm")
    assert bed.state("select", "ibedflex_firmness").state == "unknown"
    assert bed.state("select", "ibedflex_firmness_right").state == "soft"


@pytest.mark.parametrize(("data", "flags", "sessions"), v.NGMATT_STATUS)
@pytest.mark.parametrize("model", ("NGmatt", "NGM-WF"))
async def test_both_status_layouts(setup, model, data, flags, sessions):
    """The bytes that change meaning with byte 13 bit 5 feed no entity."""
    bed = await setup(model, variant="ngmatt")
    bed.notify(wire.STATUS, bytes.fromhex(data))
    await bed.hass.async_block_till_done()
    state = bed.coordinator.controller_state
    assert [state[key] for key in module.PRESSURES] == list(bytes.fromhex(data)[:12])
    assert tuple(state[key] for key in module.RECORDING) == sessions
    assert tuple(
        bed.state("binary_sensor", key).state
        for key in ("bed_presence_left", "bed_presence_right", "body_movement_left", "body_movement_right")
    ) == flags


async def test_rezet_live_status(setup):
    bed = await setup("NGM-WF", variant="rezet")
    bed.notify(wire.STATUS, bytes.fromhex(v.REZET_STATUS))
    await bed.hass.async_block_till_done()
    state = bed.coordinator.controller_state
    assert [state[key] for key in module.PRESSURES] == [10, 10, 30, 70, 127, 127] * 2
    assert [state[key] for key in module.RECORDING] == ["recording", "standby"]
    shown = {
        key: bed.state("binary_sensor", key).state
        for key in ("bed_presence_left", "bed_presence_right", "body_movement_left", "body_movement_right")
    }
    assert list(shown.values()) == ["on", "off", "on", "off"]


@pytest.mark.parametrize("model", ("wtc_x", "wtc_x_readings"))
async def test_sensor_status(setup, model):
    bed = await setup(model)
    bed.notify(wire.STATUS, bytes.fromhex(v.SENSOR_STATUS))
    await bed.hass.async_block_till_done()
    for key in ("bed_presence_left", "bed_presence_right", "body_movement_left", "body_movement_right"):
        assert bed.state("binary_sensor", key).state == "on"
    state = bed.coordinator.controller_state
    assert [state[key] for key in module.RECORDING] == ["recording", "standby"]
    # Someone is on it.
    bed.bed.status = lambda: bytes.fromhex(v.SENSOR_STATUS)
    with pytest.raises(ServiceValidationError, match="Get off"):
        await bed.coordinator.async_execute_controller_command(module.IBedFlex.test_leaks)
    # An unreadable status does not leave an older empty one to go by.
    bed.notify(wire.STATUS, bytes(20))
    bed.bed.status = lambda: bytes(5)
    with pytest.raises(ServiceValidationError, match="Get off"):
        await bed.coordinator.async_execute_controller_command(module.IBedFlex.test_leaks)


async def test_readings_only_mattress_never_gets_a_firmness_frame(setup):
    bed = await setup("wtc_x_readings")
    for operation, settings in (
        ("set_zones", {"mattress_side": "left", "levels": list(LEVELS)}),
        ("copy_side", {"mattress_side": "left"}),
    ):
        with pytest.raises(ServiceValidationError):
            await bed.action("ibedflex_mattress", operation=operation, settings=settings)
        assert bed.writes == []
    answer(bed, v.SHORT_FAILED)
    with pytest.raises(HomeAssistantError):
        await bed.call("button", "press", "ibedflex_send_layout")
    assert bed.state("sensor", "ibedflex_activity").state == "failed"
    answer(bed, v.SHORT_DONE)
    assert await bed.call("button", "press", "ibedflex_send_layout") == [v.SHORT["two_sleepers"]]
    assert bed.state("sensor", "ibedflex_activity").state == "idle"


async def test_zone_action(setup):
    bed = await setup()
    levels = list(LEVELS)
    frames = await bed.action(
        "ibedflex_mattress", operation="set_zones",
        settings={"mattress_side": "left", "levels": levels, "weight": 75, "height": 180},
    )
    assert frames == [v.BODY_LEFT, v.FIRMNESS[2][4]]
    frames = await bed.action(
        "ibedflex_mattress", operation="set_zones",
        settings={"mattress_side": "both", "levels": levels, "weight": 75, "height": 180},
    )
    assert frames[:2] == [v.BODY_LEFT, v.BODY_RIGHT]
    for settings in ({"levels": levels}, {"mattress_side": "left", "levels": levels[:2]},
                     {"mattress_side": "left", "levels": levels, "weight": 75}, {}):
        with pytest.raises(ServiceValidationError):
            await bed.action("ibedflex_mattress", operation="set_zones", settings=settings)
        assert bed.writes == []
    with pytest.raises(ServiceValidationError):
        await bed.action("ibedflex_mattress", operation="copy_side", settings={"mattress_side": "left"})


@pytest.mark.parametrize(("variant", "model"), (("auto", "NGM-LC"), ("rezet", "RZT-TP"), ("ngmatt", "NGM-LC")))
async def test_four_tubes_take_two_zones_and_copy_needs_one_sleeper(setup, variant, model):
    bed = await setup(model, variant=variant)
    assert await bed.action(
        "ibedflex_mattress", operation="set_zones",
        settings={"mattress_side": "both", "levels": ["firm", "soft"]},
    ) == [v.FIRMNESS[5][4]]


@pytest.mark.parametrize(("variant", "model"), (("auto", "NGmatt"), ("rezet", "NGM-WF"), ("ngmatt", "NGmatt")))
async def test_copy_side(setup, variant, model):
    bed = await setup(model, "one_sleeper", variant=variant)
    await bed.call("select", "select_option", "ibedflex_firmness", option="medium")
    assert await bed.action(
        "ibedflex_mattress", operation="copy_side", settings={"mattress_side": "left"}
    ) == [v.COPY_LEFT]


# Work the mattress does by itself


async def test_second_change_is_refused_until_the_first_ends(setup):
    bed = await setup()
    answer(bed, "fff00000" + "46" * 12, "ffe50000" + "10" * 12)
    frames = await bed.call("select", "select_option", "ibedflex_firmness", option="firm")
    assert len(frames) == 1
    assert bed.state("sensor", "ibedflex_activity").state == "adjusting"
    assert bed.state("sensor", "ibedflex_progress").state == "6"
    assert bed.state("select", "ibedflex_firmness").state == "firm"
    with pytest.raises(ServiceValidationError, match="still changing"):
        await bed.call("select", "select_option", "ibedflex_firmness_left", option="soft")
    assert bed.writes == []
    # There is nothing to stop it with, and no button that claims to.
    assert "stop" not in bed.keys("button")
    bed.notify(wire.PROFILE, bytes.fromhex("ffe50000" + "20" * 12))
    bed.notify(wire.PROFILE, bytes.fromhex("ffe50000" + "30" * 12))
    await bed.hass.async_block_till_done()
    assert bed.state("sensor", "ibedflex_progress").state == "98"

    # A new connection still knows, because the mattress goes on by itself.
    await bed.coordinator.async_disconnect("test")
    assert await bed.coordinator.async_connect()
    await bed.hass.async_block_till_done()
    assert bed.state("sensor", "ibedflex_activity").state == "adjusting"
    with pytest.raises(ServiceValidationError, match="still changing"):
        await bed.call("select", "select_option", "ibedflex_firmness_left", option="soft")
    bed.notify(wire.PROFILE, bytes.fromhex("ff010000" + "46" * 12))
    await bed.hass.async_block_till_done()
    assert bed.state("sensor", "ibedflex_activity").state == "idle"
    assert bed.state("select", "ibedflex_firmness").state == "firm"


@pytest.mark.parametrize("variant", app.APPS)
async def test_stop_all_never_claims_to_stop_a_running_change(setup, variant):
    bed = await setup(variant=variant)
    answer(bed, "fff00000" + "46" * 12)
    await bed.call("select", "select_option", "ibedflex_firmness", option="firm")
    bed.client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError, match="no stop command"):
        await bed.action("stop_all")
    assert bed.writes == []
    assert bed.state("sensor", "ibedflex_activity").state == "adjusting"


@pytest.mark.parametrize(
    ("reply", "problem", "error"),
    (("fff80000", "busy", ServiceValidationError), ("fff30000", "mode", HomeAssistantError),
     ("fff10000", "checksum", HomeAssistantError)),
)
async def test_refused_change_is_an_error_and_not_a_finished_one(setup, reply, problem, error):
    bed = await setup()
    answer(bed, reply + "00" * 12)
    with pytest.raises(error):
        await bed.call("select", "select_option", "ibedflex_firmness", option="firm")
    state = bed.state("sensor", "ibedflex_activity")
    assert state.state == "failed" and state.attributes["ibedflex_problem"] == problem
    assert bed.state("select", "ibedflex_firmness").state == "soft"


async def test_failure_after_the_start_names_the_zones(setup):
    bed = await setup()
    answer(bed, "fff00000" + "46" * 12)
    await bed.call("select", "select_option", "ibedflex_firmness", option="firm")
    for report in ("fff50000" + "04" + "00" * 11, "ffe20000" + "10" + "00" * 11, "ffe30000" + "0a" * 13):
        bed.notify(wire.PROFILE, bytes.fromhex(report))
    await bed.hass.async_block_till_done()
    state = bed.state("sensor", "ibedflex_activity")
    assert state.state == "failed" and state.attributes["ibedflex_problem"] == "errors"
    assert state.attributes["ibedflex_zone_problems"][0] == ["inflation", "unknown"]


async def test_silent_mattress_and_work_that_never_ends(setup, monkeypatch):
    bed = await setup()
    answer(bed)
    monkeypatch.setattr(app, "FIRST_REPLY", 0.01)
    with pytest.raises(HomeAssistantError):
        await bed.call("select", "select_option", "ibedflex_firmness", option="firm")
    # It may be working on the change all the same, so no second one is sent.
    assert bed.state("sensor", "ibedflex_activity").state == "adjusting"
    with pytest.raises(ServiceValidationError, match="still changing"):
        await bed.call("select", "select_option", "ibedflex_firmness", option="soft")
    assert bed.writes == []
    bed.notify(wire.PROFILE, bytes.fromhex("ff010000" + "46" * 12))
    answer(bed, "fff00000" + "46" * 12)
    monkeypatch.setattr(app, "FIRST_REPLY", 5)
    monkeypatch.setattr(app, "WORKING", 0.05)
    await bed.call("select", "select_option", "ibedflex_firmness", option="firm")
    async with asyncio.timeout(2):
        while bed.state("sensor", "ibedflex_activity").state != "failed":
            await asyncio.sleep(0.01)
    assert bed.state("sensor", "ibedflex_activity").attributes["ibedflex_problem"] == "timeout"


async def test_a_write_the_mattress_rejects_does_not_block_the_next(setup):
    bed = await setup()
    write = bed.client.write_gatt_char.side_effect
    for error, blocked in ((BleakGATTProtocolError(3), False), (BleakError("reply lost"), True)):
        bed.client.write_gatt_char.side_effect = error
        with pytest.raises((BleakError, HomeAssistantError)):
            await bed.call("select", "select_option", "ibedflex_firmness", option="firm")
        bed.client.write_gatt_char.side_effect = write
        # It keeps the link while the mattress may be working, to see how it ends.
        assert bed.coordinator.controller.requests_connection_recovery is blocked
        if blocked:
            with pytest.raises(ServiceValidationError, match="still changing"):
                await bed.call("select", "select_option", "ibedflex_firmness", option="firm")
        else:
            assert await bed.call("select", "select_option", "ibedflex_firmness", option="firm")
    # It stops trying at the deadline, connected or not.
    work, controller = module._WORK[bed.coordinator], bed.coordinator.controller
    deadline, work.deadline = work.deadline, 0
    assert not controller.requests_connection_recovery
    work.deadline = deadline
    bed.notify(wire.PROFILE, bytes.fromhex("ff010000" + "46" * 12))
    assert not controller.requests_connection_recovery


async def test_short_packets_need_an_acknowledged_write(setup):
    bed = await setup()
    char = bed.coordinator.controller.live().channels[wire.PROFILE]
    await bed.call("select", "select_option", "ibedflex_firmness", option="firm")
    assert bed.client.write_gatt_char.await_args.kwargs["response"] is True
    char.properties, char.max_write_without_response_size = ["write-without-response", "notify"], 20
    with pytest.raises(HomeAssistantError, match="cannot carry"):
        await bed.call("select", "select_option", "ibedflex_firmness", option="soft")
    assert bed.writes == []


async def test_refill_and_leak_test_need_confirmation_and_an_empty_mattress(hass, setup):
    bed = await setup()

    async def confirmed(key: str) -> list[str]:
        bed.client.write_gatt_char.reset_mock()
        controller = bed.coordinator.controller
        spec = next(s for s in controller.controller_button_specs if s.key == key)
        await bed.coordinator.async_execute_controller_command(spec.press_fn)
        await hass.async_block_till_done()
        return bed.writes

    for key in ("ibedflex_refill", "ibedflex_leak_test"):
        with pytest.raises(ServiceValidationError):
            await bed.call("button", "press", key)
        assert bed.writes == []
    pressures, status = list(bed.bed.pressures), bed.bed.status
    bed.bed.status = lambda: bytes([*pressures, 1, 0]) + bytes(6)
    for key in ("ibedflex_refill", "ibedflex_leak_test"):
        with pytest.raises(ServiceValidationError, match="Get off"):
            await confirmed(key)
        assert bed.writes == []
    bed.bed.status = status
    assert await confirmed("ibedflex_refill") == ["0f0f1400" + ("000a" + "0000" * 5) * 2]
    with pytest.raises(ServiceValidationError, match="No zone"):
        await confirmed("ibedflex_refill")
    assert await confirmed("ibedflex_leak_test") == [v.LEAK_TWO_SIDES]
    state = bed.coordinator.controller_state
    assert state[module.LEAK_TEST] == "leak" and state[module.LEAK_ZONES] == [4]


async def test_single_mattress_leak_frame_and_no_excluded_frame(setup):
    bed = await setup("NGmatt", "single")
    controller = bed.coordinator.controller
    bed.client.write_gatt_char.reset_mock()
    for spec in controller.controller_button_specs:
        await bed.coordinator.async_execute_controller_command(spec.press_fn)
    assert v.LEAK_SINGLE in bed.writes
    assert not set(v.EXCLUDED) & set(bed.writes)
