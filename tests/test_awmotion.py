"""AW MOTION literals and native Home Assistant admission paths."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const, services
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.dreamsense import protocol
from custom_components.adjustable_bed.beds.dreamsense.awmotion import (
    REPORTS,
    ZEN_MODE,
    AwMotionController,
)
from custom_components.adjustable_bed.beds.dreamsense.awmotion_receive import (
    AwMotionReceive,
    common,
    extra,
)
from custom_components.adjustable_bed.beds.dreamsense.transport import select
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.profiles.awmotion import CHOICES, PROFILES
from tests.error_helpers import raises_key
from tests.test_dreamsense import make_client, written

FIXTURES = Path(__file__).parent / "fixtures/awmotion"
VECTORS = json.loads((FIXTURES / "vectors.json").read_text())
PARSERS = json.loads((FIXTURES / "parser-vectors.json").read_text())
PRODUCTS = json.loads((FIXTURES / "products.json").read_text())
COMMANDS = json.loads((FIXTURES / "commands.json").read_text())


@pytest.mark.parametrize("row", VECTORS, ids=lambda r: r["id"])
def test_codec_matches_all_72_accepted_literals(row):
    x = row["inputs"]
    match row["builder"]:
        case "action":
            result = codec.function(x["opcode"], x["side"], single=x["nordic"])
        case "frame":
            result = codec.frame(*x["data"])
        case "countdown":
            result = codec.countdown(x["minutes"], x["mode"])
        case "light_timer":
            result = protocol.light_seconds(x["seconds"])
        case "color":
            result = codec.rgb(x["red"], x["green"], x["blue"])
        case "extended":
            result = codec.record_20_len(x["domain"], x["subtype"], x["kind"], x["payload"])
        case _:
            pytest.fail(row["builder"])
    frames = result if isinstance(result, tuple) else (result,)
    assert " / ".join(f.hex() for f in frames) == row["expected_bytes"]


@pytest.mark.parametrize("row", PARSERS, ids=lambda r: r["id"])
def test_all_20_accepted_parser_vectors(row):
    assert (common if row["parser"] == "common" else extra)(bytes.fromhex(row["input"])) == row[
        "expected"
    ]


def test_profiles_use_only_current_product_menus_and_program_values():
    assert set(PROFILES) == set(CHOICES) == {"SN300", "SN500", "HC800"}
    by_detail = {c["detail_id"]: c for c in COMMANDS}
    for row in PRODUCTS:
        p = PROFILES[row["fields"]["14"].strip('"')]
        menus = row["menus"]
        expected = [
            by_detail[d]
            for d in dict.fromkeys(menus["motor"] + menus["massage"] + menus["presets"])
        ]
        assert [(a.action, a.code, a.save) for a in p.controls] == [
            (c["action"], c["opcode"], c["program_opcode"]) for c in expected
        ]
        assert p.alarm == {
            by_detail[d]["action"]: by_detail[d]["opcode"] for d in menus["alarm_modes"]
        }
        assert not any((p.repeat, p.side, p.split))
        # The product record's audio flag shows the music page (and its vibration mode key).
        assert p.vibration is (row["fields"]["34"] == "true")
        reset = next(a for a in p.controls if a.action == "MotorReset")
        assert not reset.held and reset.release


async def runtime(hass, model="SN300", layout=1):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="AW MOTION",
        data={
            CONF_ADDRESS: "11:22:33:44:55:79",
            CONF_NAME: "AW MOTION",
            const.CONF_BED_TYPE: "awmotion",
            const.CONF_PROTOCOL_VARIANT: model,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_HAS_MASSAGE: True,
        },
    )
    entry.add_to_hass(hass)
    c = AdjustableBedCoordinator(hass, entry)
    c._client = make_client(layout)
    ctrl = await create_controller(c, "awmotion", model, c._client)
    assert isinstance(ctrl, AwMotionController)
    c._controller = ctrl
    ctrl._wait = AsyncMock()
    await ctrl.start_notify()
    return c, ctrl


@pytest.mark.parametrize("layout", range(6))
@pytest.mark.parametrize("model", PROFILES)
async def test_startup_notify_and_wire_shape(hass, layout, model):
    c, ctrl = await runtime(hass, model, layout)
    assert written(c) == (
        ["00", "01", "01", "01"]
        if layout == 0
        else ["6e02010071", "6e08010178", "6e0a000179", "6e15010185"]
    )
    assert not ctrl.supports_clock_sync and not ctrl.supports_single_address_pairing
    assert c.client.start_notify.call_args.args[0] is c.client.services[0].characteristics[1]
    assert all(
        call.args[0] is c.client.services[0].characteristics[0] and call.kwargs["response"] is False
        for call in c.client.write_gatt_char.await_args_list
    )
    await ctrl.start_notify()
    assert c.client.start_notify.await_count == 1


def test_independent_first_handles_and_last_route_enum():
    client = make_client(1, without_response=False)
    client.services[0].characteristics.pop()  # first service has only write
    client.services += make_client(0).services
    chosen = select(client, 1, "SN300", routes=AwMotionController._routes)
    assert chosen.write is client.services[0].characteristics[0]
    assert chosen.notify is client.services[1].characteristics[1]
    assert chosen.single and chosen.response
    client.services.reverse()
    assert not select(client, 1, "SN300", routes=AwMotionController._routes).single
    for svc in client.services:
        svc.characteristics[0].properties = ["write-without-response"]
    with raises_key("dreamsense_transport"):
        select(client, 1, "SN300", routes=AwMotionController._routes)


@pytest.mark.parametrize("model", PROFILES)
async def test_every_product_control_native_button_timer_and_save(hass, model):
    c, ctrl = await runtime(hass, model)
    buttons = {s.key: s for s in ctrl.controller_button_specs}
    for action in ctrl.profile.controls:
        c.client.write_gatt_char.reset_mock()
        if "MinuteTimer" in action.action:
            await c.async_execute_controller_command(
                lambda _ctrl, action=action: ctrl.set_massage_timer(int(action.action[7:9]))
            )
        elif action.held:
            # Use the finite public hold action, retaining its first tick and release.
            await c.async_execute_controller_command(
                lambda _ctrl, action=action: ctrl.hold_control(action.action, 100)
            )
            assert buttons[action.action].hold is not None
        else:
            await c.async_execute_controller_command(
                lambda _ctrl, action=action: buttons[action.action].press_fn(ctrl)
            )
        assert written(c) == [codec.command(action.code).hex()] + (
            [codec.command(codec.STOP).hex()] if action.release else []
        )
        if action.save is not None:
            c.client.write_gatt_char.reset_mock()
            await c.async_execute_controller_command(
                lambda _ctrl, action=action: buttons["save_" + action.action].press_fn(ctrl)
            )
            assert written(c) == [codec.command(action.save).hex()]
            assert any(call.args[0] == 3000 for call in ctrl._wait.await_args_list)


async def test_failure_has_no_command_retry_or_stale_state(hass):
    c, ctrl = await runtime(hass)
    c.client.write_gatt_char.reset_mock()
    c.client.write_gatt_char.side_effect = RuntimeError("failed")
    with pytest.raises(RuntimeError, match="failed"):
        await c.async_execute_controller_command(lambda _ctrl: ctrl.press("MotorReset"))
    assert written(c) == ["6e010031a0"]


async def test_cancelled_movement_releases_on_original_session_and_no_new_model_write(hass):
    c, ctrl = await runtime(hass)
    c.client.write_gatt_char.reset_mock()

    async def cancel_after_write(*_args, **_kwargs):
        c.cancel_command.set()

    c.client.write_gatt_char.side_effect = cancel_after_write
    await c.async_execute_controller_command(lambda _ctrl: ctrl.hold_control("HeadUp", 500))
    assert written(c) == ["6e01002493", "6e01006edd"]
    c.cancel_command.clear()
    hass.config_entries.async_update_entry(
        c.entry, data={**c.entry.data, const.CONF_PROTOCOL_VARIANT: "SN500"}
    )
    with raises_key("dreamsense_session"):
        await ctrl.press("HeadUp")
    assert len(written(c)) == 2


async def test_capability_gates_light_alarm_reports_and_disconnect(hass):
    c, ctrl = await runtime(hass, layout=0)
    c.client.write_gatt_char.reset_mock()
    with raises_key("dreamsense_capability"):
        await ctrl.light_settings(color=(18, 52, 86))
    notify = c.client.start_notify.call_args.args[1]
    notify(None, bytearray.fromhex("6e090100786e0e00037f6e90351e00"))
    reports = c.controller_state.get(REPORTS)
    assert isinstance(reports, dict)
    motor = reports["motor_1"]
    assert isinstance(motor, dict)
    assert motor["angle"] == 30
    assert ctrl.protocol_diagnostics["reports"] == reports
    assert "awmotion_status" not in {spec.key for spec in ctrl.controller_state_sensor_specs}
    await c.async_execute_controller_command(
        lambda _ctrl: ctrl.light_settings(color=(18, 52, 86), seconds=0)
    )
    await c.async_execute_controller_command(lambda _ctrl: ctrl.close_light())
    assert written(c) == ["6e0bffff77", "6e0cff128b6e0d345605", "75"]
    assert ctrl.controller_number_specs[0].native_max_value == 900
    c.client.write_gatt_char.reset_mock()
    await c.async_execute_controller_command(
        lambda _ctrl: ctrl.configure_alarm(
            AlarmRequest(enabled=False, reference_time=datetime.now(UTC))
        )
    )
    assert written(c) == ["6e05000073", "6e06000074"]
    with ctrl.side_scope(const.SIDE_RIGHT), raises_key("dreamsense_physical"):
        ctrl.validate_light(seconds=30)
    ctrl.on_disconnect()
    notify(None, bytearray.fromhex("6e90351e51"))
    assert c.controller_state.get(REPORTS) is None
    with raises_key("dreamsense_capability"):
        await ctrl.light_settings(seconds=30)


def test_stream_extended_fragmentation_and_common_early_consumption():
    r = AwMotionReceive()
    r.feed(bytes.fromhex("996e200c0102"))
    assert r.last_event is None
    r.feed(bytes.fromhex("0200012c052dfe6e0e00037f"))
    motor = r.values["motor_extended"]
    assert isinstance(motor, dict)
    assert motor["height"] == 30
    assert r.capabilities == {"light"}
    r.feed(bytes.fromhex("6e0901"))
    r.feed(bytes.fromhex("0078"))
    assert "clock" not in r.capabilities
    r.feed(bytes.fromhex("6e2000"))
    assert not r.pending


@pytest.mark.parametrize("model", PROFILES)
async def test_setup_profile_id_and_card_shapes(hass, model):
    from custom_components.adjustable_bed import _async_sync_profile_ids
    from custom_components.adjustable_bed.app_profiles import per_side_profile
    from tests.form_helpers import finish_new_bed
    from tests.test_richmat_family_flow import setup_flow

    flow = setup_flow(hass, **{const.CONF_BED_TYPE: "awmotion"})
    flow._discovery_info = None
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: model})
        result = await finish_new_bed(flow, result)
    entry = MockConfigEntry(domain=const.DOMAIN, data=result["data"])
    entry.add_to_hass(hass)
    _async_sync_profile_ids(hass, entry)
    assert entry.data[const.CONF_PROFILE_ID] == f"awmotion:{model}"
    assert const.CONF_PROTOCOL_VARIANT in per_side_profile("awmotion", model).keys
    c = AdjustableBedCoordinator(hass, entry)
    await c.async_prime_offline_controller()
    ctrl = c.capability_controller
    assert ctrl.profile == PROFILES[model]
    for spec in ctrl.controller_button_specs:
        if spec.hold is not None:
            assert spec.card.section == "motors"
        if spec.key.startswith("save_"):
            assert spec.card.role == "save"


async def test_native_service_preflights_all_targets_before_any_write(hass):
    first, enabled = await runtime(hass)
    second, unsupported = await runtime(hass, "SN500")
    enabled._receive.capabilities.update({"clock", "light"})
    await services.async_register_services(hass)
    first.client.write_gatt_char.reset_mock()
    second.client.write_gatt_char.reset_mock()
    with patch.object(
        services,
        "_resolve_sided_targets",
        return_value=([(first, const.SIDE_BOTH), (second, const.SIDE_BOTH)], []),
    ):
        # Live capability preflight must reject the second physical bed before
        # the first one's settings change.
        with raises_key("dreamsense_capability"):
            await hass.services.async_call(
                const.DOMAIN,
                "dreamsense_light",
                {"device_id": ["a", "b"], "rgb_color": [18, 52, 86]},
                blocking=True,
            )
        assert not written(first) and not written(second)
    with patch.object(
        services, "_resolve_sided_targets", return_value=([(first, const.SIDE_BOTH)], [])
    ):
        await hass.services.async_call(
            const.DOMAIN,
            "dreamsense_light",
            {"device_id": "a", "rgb_color": [18, 52, 86]},
            blocking=True,
        )
        assert written(first) == ["6e0cff128b6e0d345605"]
        first.client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {"device_id": "a", "enabled": False}, blocking=True
        )
        assert written(first) == ["6e05000073", "6e06000074"]


async def test_held_execution_is_scoped_to_this_products_axes(hass):
    _, ctrl = await runtime(hass, "SN500")
    assert set(ctrl.execution.hold_controls) == {
        "HeadUp",
        "HeadDown",
        "FootUp",
        "FootDown",
        "LumberUp",
        "LumberDown",
        "PillowUp",
        "PillowDown",
    }
    assert not ctrl.execution.concurrent
    with raises_key("dreamsense_action"):
        ctrl.validate_hold_control("MotorReset", 100)
    with raises_key("dreamsense_action"):
        ctrl.validate_hold_control("HeadAndFootUp", 100)


@pytest.mark.parametrize("model", PROFILES)
async def test_hc800_music_page_follows_the_music_reply(hass, model):
    """HC800's product flag plus the bed's music reply show the page; SN300/SN500 never do."""
    c, ctrl = await runtime(hass, model)
    assert not {"music_play_pause", "dreamsense_vibration"} & {s.key for s in ctrl.controller_button_specs}
    notify = c.client.start_notify.call_args.args[1]
    notify(None, bytearray.fromhex("6e16010186"))
    buttons = {s.key: s for s in ctrl.controller_button_specs}
    switches = {s.key: s for s in ctrl.controller_switch_specs}
    if model != "HC800":
        assert "music_play_pause" not in buttons and "awmotion_zen_mode" not in switches
        assert not ctrl.has_dynamic_buttons
        return
    # The reply can come after setup; each receiver keeps its own page.
    assert ctrl.has_dynamic_buttons
    assert not buttons["music_play_pause"].combine_sides
    assert not buttons["dreamsense_vibration"].combine_sides
    # Unknown until the bed reports the switch.
    assert c.controller_state.get(ZEN_MODE) is None
    taps = {
        "music_previous": 0xD2,
        "music_next": 0xD3,
        "music_volume_up": 0xD4,
        "music_volume_down": 0xD5,
        "music_play_pause": 0xD7,
        "dreamsense_vibration": 0xD6,
        "music_bluetooth": 0xD8,
    }
    for key, opcode in taps.items():
        assert ctrl.controller_button_available(key)
        c.client.write_gatt_char.reset_mock()
        await c.async_execute_controller_command(
            lambda _ctrl, key=key: buttons[key].press_fn(ctrl)
        )
        # One frame on tap, with no release.
        assert written(c) == [codec.command(opcode).hex()]
    zen = switches["awmotion_zen_mode"]
    # The Bluetooth press above turned the page's Bluetooth state on: only the source toggles.
    c.client.write_gatt_char.reset_mock()
    await c.async_execute_controller_command(lambda _ctrl: zen.set_fn(ctrl, True))
    assert written(c) == [codec.command(0xC4).hex()]
    assert any(call.args[0] == 900 for call in ctrl._wait.await_args_list)
    assert c.controller_state.get(ZEN_MODE) is True
    # A status report with the switch and Bluetooth off: the switch turns Bluetooth on first.
    notify(None, bytearray.fromhex("6e90b00000"))
    assert c.controller_state.get(ZEN_MODE) is False
    c.client.write_gatt_char.reset_mock()
    await c.async_execute_controller_command(lambda _ctrl: zen.set_fn(ctrl, True))
    assert written(c) == [codec.command(0xD8).hex(), codec.command(0xC4).hex()]
    c.client.write_gatt_char.reset_mock()
    await c.async_execute_controller_command(lambda _ctrl: zen.set_fn(ctrl, True))
    assert written(c) == []
    ctrl.on_disconnect()
    assert c.controller_state.get(ZEN_MODE) is None
    # Idle, the proven reply still offers the page; a press reconnects first.
    assert ctrl.controller_button_available("music_play_pause")
    assert ctrl.controller_button_available("dreamsense_vibration")
    assert zen.available_fn is not None and zen.available_fn(ctrl)


async def test_hc800_music_waits_for_a_fresh_reply_and_keeps_failed_flips_out(hass):
    c, ctrl = await runtime(hass, "HC800")
    notify = c.client.start_notify.call_args.args[1]
    notify(None, bytearray.fromhex("6e16010186"))
    page = ctrl._receive
    assert isinstance(page, AwMotionReceive)
    # A fresh link whose reply trails the press: the press waits for it.
    page.capabilities.discard("music")
    c.client.write_gatt_char.reset_mock()
    press = asyncio.create_task(ctrl.press_music("music_next"))
    await asyncio.sleep(0.06)
    assert written(c) == []
    notify(None, bytearray.fromhex("6e16010186"))
    await press
    assert written(c) == [codec.command(0xD3).hex()]
    # A failed Bluetooth write leaves the page's Bluetooth state as it was.
    c.client.write_gatt_char.side_effect = BleakError("lost")
    with pytest.raises((BleakError, HomeAssistantError)):
        await ctrl.press_music("music_bluetooth")
    assert page.music_bluetooth is False


async def test_zen_mode_leaves_a_state_the_bed_reported_during_the_delay(hass):
    c, ctrl = await runtime(hass, "HC800")
    notify = c.client.start_notify.call_args.args[1]
    notify(None, bytearray.fromhex("6e16010186"))
    # Switch off, Bluetooth on.
    notify(None, bytearray.fromhex("6e90b02000"))

    async def report_on(_ms, _event=None):
        notify(None, bytearray.fromhex("6e90b12000"))

    ctrl._wait.side_effect = report_on
    c.client.write_gatt_char.reset_mock()
    await c.async_execute_controller_command(lambda _ctrl: ctrl.set_zen_mode(True))
    # The bed already shows Zen mode on: the toggle would turn it off again.
    assert written(c) == []
    assert c.controller_state.get(ZEN_MODE) is True


async def test_a_switch_report_before_the_music_reply_shows_once_the_page_appears(hass):
    c, ctrl = await runtime(hass, "HC800")
    notify = c.client.start_notify.call_args.args[1]
    notify(None, bytearray.fromhex("6e90b12000"))
    assert c.controller_state.get(ZEN_MODE) is None
    notify(None, bytearray.fromhex("6e16010186"))
    assert c.controller_state.get(ZEN_MODE) is True


async def test_a_report_before_the_toggle_does_not_hide_its_result(hass):
    c, ctrl = await runtime(hass, "HC800")
    notify = c.client.start_notify.call_args.args[1]
    notify(None, bytearray.fromhex("6e16010186"))
    notify(None, bytearray.fromhex("6e90b02000"))

    async def report_off(_ms, _event=None):
        notify(None, bytearray.fromhex("6e90b02000"))

    ctrl._wait.side_effect = report_off
    c.client.write_gatt_char.reset_mock()
    await c.async_execute_controller_command(lambda _ctrl: ctrl.set_zen_mode(True))
    assert written(c) == [codec.command(0xC4).hex()]
    # The off report came before the toggle: the toggle's result stands.
    assert c.controller_state.get(ZEN_MODE) is True
