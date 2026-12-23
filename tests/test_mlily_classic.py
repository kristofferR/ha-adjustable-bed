"""MLILY 1.0.3 literal parity, selected faceplates and link-owned writes."""

import asyncio
import json
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const, services
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.mlily_classic.controller import MlilyClassicController
from custom_components.adjustable_bed.beds.mlily_classic.receive import SettingsReplies
from custom_components.adjustable_bed.beds.richmat_classic import protocol
from custom_components.adjustable_bed.beds.richmat_classic.transport import ROUTES
from custom_components.adjustable_bed.button import BUTTON_DESCRIPTIONS, _should_add_button
from custom_components.adjustable_bed.codec import richmat
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
    HoldLease,
)
from custom_components.adjustable_bed.command_target import command_targets_allowed
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles.mlily_classic import (
    FACEPLATES,
    LEGACY_FACEPLATES,
    Action,
    advertised_faceplate,
)
from custom_components.adjustable_bed.profiles.mlily_classic_data import LAYOUT_CODES
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES, SYNCHRO_MODE
from tests.error_helpers import raises_key
from tests.form_helpers import marker_default
from tests.hold_lease_wire import virtual_clock
from tests.test_detection import _make_service_info
from tests.test_richmat_classic_transport import Service, Services, channel, route
from tests.test_richmat_family_flow import ADDRESS, setup_flow
from tests.test_vibradorm_family_flow import bluetooth_patches

ROOT = Path(__file__).parent / "fixtures/mlily_classic"
ORDINARY = json.loads((ROOT / "ordinary.json").read_text())
BINDINGS = json.loads((ROOT / "faceplates.json").read_text())
SETTINGS = json.loads((ROOT / "settings.json").read_text())
EXPECTED = {row[0]: bytes.fromhex(row[-1]) for row in ORDINARY}


@pytest.fixture
async def clock():
    with virtual_clock() as value:
        yield value


def make_client(*services):
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=Services(services),
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        disconnect=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    return client


def make(code="Y6RM", *services, name=None, third_service=False):
    client = make_client(*(services or (route(2),)))
    c = SimpleNamespace(
        client=client, cancel_command=asyncio.Event(), motor_pulse_count=3, motor_count=2,
        position_started_at=None, position_side=None,
        name="Bed", address="AA:BB:CC:DD:EE:FF", record_command_trace=Mock(),
        handle_controller_state_updates=Mock(),
    )
    return MlilyClassicController(c, faceplate=code, device_name=name, third_service=third_service), c


def frames(client):
    return [bytes(call.args[1]).hex() for call in client.write_gatt_char.call_args_list]


@pytest.mark.parametrize("id,encoding,mode,operand,expected", ORDINARY, ids=[r[0] for r in ORDINARY])
def test_existing_codec_replays_every_ordinary_literal(id, encoding, mode, operand, expected):
    wire = "FRAMED" if encoding == "P1" else "RAW"
    assert protocol.control(bytes.fromhex(operand), wire, mode) == bytes.fromhex(expected)


@pytest.mark.parametrize("faceplate", BINDINGS)
def test_admitted_faceplate_replays_its_own_widget_bindings(faceplate):
    profile = FACEPLATES[faceplate]
    for key, (p1, p2) in BINDINGS[faceplate].items():
        action: object = profile
        for part in key.split("."):
            if part.isdigit():
                assert isinstance(action, tuple)
                action = action[int(part)]
            else:
                action = getattr(action, part)
        assert isinstance(action, Action)
        assert protocol.control(action.payload(raw=False), "FRAMED") == EXPECTED[p1], key
        assert protocol.control(action.payload(raw=True), "RAW") == EXPECTED[p2], key


def test_the_bed_catalog_covers_the_admitted_layout_inventory():
    assert LEGACY_FACEPLATES.keys() == BINDINGS.keys()
    assert len(LAYOUT_CODES) == 558
    assert LAYOUT_CODES - FACEPLATES.keys() == {
        "6HRM", "FWRM", "QRRM", "RMCS", "TEST", "WFRM", "ZRS0", "ZRS1", "ZRS2", "ZRS3",
    }


@pytest.mark.parametrize("id,inputs,expected", SETTINGS, ids=[r[0] for r in SETTINGS])
def test_frozen_settings_builders_and_checksum(id, inputs, expected):
    match inputs["kind"]:
        case "additive" if "-massage-popup-" in id:
            actual = protocol.massage_popup(id.rsplit("-", 1)[-1])
        case "additive":
            actual = richmat.frame(*bytes.fromhex(inputs["prefix"]))
        case "raw":
            actual = next(
                packet for name, packet in (
                    ("alarm", protocol.ALARM_QUERY), ("led", protocol.LAMP_QUERY),
                    ("aroma", protocol.AROMA_QUERY),
                ) if f"-{name}-probe" in id
            )
        case "alarm":
            actual = b"".join(richmat.countdown(inputs["minutes"], inputs["action"]))
        case "rgb":
            actual = richmat.rgb(*inputs["rgb"])
        case "group":
            actual = richmat.local_group(inputs["group"])
        case "rebind":
            actual = richmat.local_group(None)
        case "notify":
            actual = bytes.fromhex(inputs["packet"])
            assert richmat.is_valid(actual) is inputs["valid"]
        case _:
            pytest.fail(f"Missing proof for {id}")
    assert actual == bytes.fromhex(expected)


def test_fragmented_settings_reject_corruption_and_recover():
    parser = SettingsReplies()
    assert not parser.feed(bytes.fromhex("6e 09 01"))
    assert parser.feed(bytes.fromhex("00 79 6e 0e 00 03 7f 6e 07")) == ["led_on"]
    assert parser.feed(bytes.fromhex("01 01 77 6e 1a 00 02 8a 6e 09 01 00 78")) == [
        "alarm_set_ack", "alarm_capable",
    ]


@pytest.mark.parametrize("index", range(4))
async def test_fixed_routes_use_distinct_current_handles(index, clock):
    controller, c = make("6BRM", route(index))
    session = c.client.services[0]
    await controller.start_notify()
    await controller.start_notify()
    c.client.start_notify.assert_awaited_once()
    assert c.client.start_notify.call_args.args[0] is session.characteristics[1]
    await controller.move_back_up()
    expected = ["34"] * 3 + ["6e"] if index == 2 else [
        "6e02010071", "6e01002493", "6e01002493", "6e01002493", "6e01006edd",
    ]
    assert frames(c.client) == expected
    assert all(call.args[0] is session.characteristics[0] for call in c.client.write_gatt_char.call_args_list)
    assert all(call.kwargs["response"] is True for call in c.client.write_gatt_char.call_args_list)


async def test_property_fallback_is_opt_in_and_excludes_the_group_service(clock):
    tx = channel("tx", "write-without-response")
    rx = channel("rx", "read")
    third = Service("third", [channel("first-tx", "write"), channel("first-rx", "notify"), tx, rx])
    table = [Service("one", []), Service("two", []), third]
    controller, _ = make("Y6RM", *table)
    with raises_key("mlily_classic_gatt"):
        await controller.start_notify()
    controller, c = make("Y6RM", *table, third_service=True)
    await controller.start_notify()
    c.client.start_notify.assert_not_awaited()
    await controller.preset_flat()
    assert frames(c.client) == ["31", "6e"]
    assert all(call.args[0] is tx and call.kwargs["response"] is False
               for call in c.client.write_gatt_char.call_args_list)
    third.uuid = richmat.TRANSPORTS["w3"].service_uuid
    with raises_key("mlily_classic_gatt"):
        await make("Y6RM", *table, third_service=True)[0].start_notify()


async def test_first_incomplete_fixed_service_refuses_a_lower_priority_route(clock):
    controller, c = make("Y6RM", route(2), Service(ROUTES[0][0], []), third_service=True)
    with raises_key("mlily_classic_gatt"):
        await controller.start_notify()
    c.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("faceplate", "device_name", "route_index", "tick"),
    [("Y6RM", " MLRM019", 0, 110), ("6BRM", "alias", 2, 150), ("Y6RM", "6brm001", 2, 170)],
)
async def test_worker_cadence_uses_the_device_name_independently_of_faceplate(
    faceplate, device_name, route_index, tick, clock,
):
    controller, c = make(faceplate, route(route_index), name=device_name)
    await controller.start_notify()
    started = asyncio.get_running_loop().time()
    times = []

    async def record(*args, **kwargs):
        times.append(round((asyncio.get_running_loop().time() - started) * 1000))

    c.client.write_gatt_char.side_effect = record
    await controller.move_back_up()
    assert times == [0, tick, 2 * tick, 2 * tick + 50]


@pytest.mark.parametrize("cancel_task", [True, False])
async def test_in_flight_write_settles_before_release(cancel_task, clock):
    controller, c = make()
    await controller.start_notify()
    entered, finish = asyncio.Event(), asyncio.Event()

    async def write(_char, packet, **kwargs):
        if packet == b"\x24":
            entered.set()
            await finish.wait()

    c.client.write_gatt_char.side_effect = write
    task = asyncio.create_task(controller.move_back_up())
    await entered.wait()
    c.cancel_command.set()
    if cancel_task:
        task.cancel()
    await asyncio.sleep(0)
    assert frames(c.client) == ["24"]
    finish.set()
    if cancel_task:
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await task
    assert frames(c.client) == ["24", "6e"]


async def test_reconnect_drops_stale_callbacks_and_never_receives_an_old_release(clock):
    controller, c = make()
    await controller.start_notify()
    original = c.client
    rx, callback = original.start_notify.call_args.args
    first_write, drained = asyncio.Event(), asyncio.Event()

    async def write(*args, **kwargs):
        first_write.set()
        await drained.wait()

    original.write_gatt_char.side_effect = write
    movement = asyncio.create_task(controller.move_back_up())
    await first_write.wait()
    c.cancel_command.set()
    controller.on_disconnect()
    c.client = make_client(route(0))
    callback(rx, bytearray.fromhex("6e09010078"))
    drained.set()
    await controller.start_notify()
    await movement
    assert controller.protocol_diagnostics["settings_replies"] == []
    assert frames(original) == ["24"]
    assert frames(c.client) == ["6e02010071"]


async def test_stream_lease_outlasts_tap_budget_without_duplicate_release(clock):
    controller, c = make()
    await controller.start_notify()
    context = CommandContext(
        scheduler_token=object(), cancel_event=c.cancel_command, admitted_stop_epoch=0,
        intent_id="press", kind=CommandKind.HOLD, group_id=None, resources=frozenset({"motor:back"}),
        lease=HoldLease(owner="card", generation=1, action="up", duration_s=1),
    )
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        asyncio.get_running_loop().call_later(0.76, c.cancel_command.set)
        await controller.move_back_up()
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    assert frames(c.client) == ["24"] * 6 + ["6e"]
    assert context.cleanup_stop_sent


async def test_standard_actions_and_direct_popup_keep_their_own_framing(clock):
    controller, c = make()
    await controller.start_notify()
    assert [axis.key for axis in controller.motor_control_specs] == ["back", "legs", "motor_3"]
    assert controller.memory_slot_count == 2
    assert controller.supports_massage_timer
    await controller.preset_memory(1)
    await controller.program_memory(2)
    await controller.lights_toggle()
    await controller.massage_toggle()
    with controller.side_scope("right"), raises_key("side_not_supported"):
        await controller.preset_flat()
    assert frames(c.client) == ["2e", "6e", "2c", "6e", "3c", "6e", "6e01005ecd"]


async def test_live_alarm_and_led_gate_direct_writes_on_p2(clock):
    controller, c = make()
    await controller.start_notify()
    rx, callback = c.client.start_notify.call_args.args
    alarm = AlarmRequest(
        enabled=True, hour=1, minute=30, wake_action="memory_1",
        reference_time=datetime(2026, 12, 1, tzinfo=UTC),
    )
    with raises_key("alarm_not_supported"):
        await controller.configure_alarm(alarm)
    assert frames(c.client) == ["6e08010178"]
    callback(rx, bytearray.fromhex("6e09010078 6e0e00017d"))
    with patch("homeassistant.util.dt.now", return_value=alarm.reference_time):
        await controller.configure_alarm(alarm)
    await controller.controller_number_specs[0].set_fn(controller, 300)
    assert frames(c.client)[1:] == ["6e055a00cd", "6e06002ea2", "6e0b012ca6"]


async def test_fnrm_right_owns_its_framed_release_and_raw_has_no_side(clock):
    controller, c = make("FNRM", route(0))
    await controller.start_notify()
    (side,) = controller.controller_select_specs
    assert side.options == ("left", "right")
    await side.select_fn(controller, "right")
    first = c.client

    async def cancel_after_press(_, packet, **kwargs):
        if packet == EXPECTED["P1-mode1-head"]:
            c.cancel_command.set()
            await side.select_fn(controller, "left")

    first.write_gatt_char.side_effect = cancel_after_press
    await controller.move_back_up()
    assert frames(first) == ["6e02010071", "6e01012494", "6e01016ede"]

    await side.select_fn(controller, "right")
    saved = controller.persisted_app_state
    assert saved == {"side": "right"}
    replacement, other = make("FNRM", route(2))
    replacement.restore_persisted_app_state(saved)
    await replacement.start_notify()
    assert side.available_fn is not None
    assert not side.available_fn(replacement)
    with raises_key("option_unavailable"):
        await side.select_fn(replacement, "right")
    await replacement.move_back_up()
    assert frames(other.client) == ["24", "24", "24", "6e"]


async def test_mlrm_reset_is_confirmed_and_distinct_from_flat(clock):
    controller, c = make("MLRM", route(0))
    await controller.start_notify()
    reset = next(s for s in controller.controller_button_specs if s.key == "mlily_classic_reset")
    assert reset.requires_confirmation and reset.enforce_confirmation and reset.hold is None
    await controller.preset_flat()
    await reset.press_fn(controller)
    assert frames(c.client) == [
        "6e02010071", "6e010031a0", "6e01006edd", "6e010062d1", "6e01006edd",
    ]


@pytest.mark.parametrize("index", [0, 2], ids=["framed", "raw"])
async def test_led_color_and_aroma_require_current_link_capabilities(index, clock):
    controller, c = make("MLRM", route(index))
    await controller.start_notify()
    old = c.client
    sender, old_notify = old.start_notify.call_args.args
    old_notify(sender, bytearray.fromhex("6e0e00017d 6e1a000189"))
    await controller.set_led_color((0x12, 0x34, 0x56))
    await controller.set_aroma_timers((60, 1, 12))
    assert frames(old)[-4:] == [
        "6e0cff128b6e0d345605", "6e1b003cc5", "6e1c00018b", "6e1d000c97",
    ]

    controller.on_disconnect()
    c.client = make_client(route(index))
    await controller.start_notify()
    c.client.write_gatt_char.reset_mock()
    old_notify(sender, bytearray.fromhex("6e0e00037f 6e1a000189"))
    with raises_key("mlily_classic_led_missing"):
        await controller.set_led_color((0x12, 0x34, 0x56))
    with raises_key("mlily_classic_aroma_missing"):
        await controller.set_aroma_timers((60, 1, 12))
    assert frames(c.client) == ["6e0a000179", "6e1a000088"]


def test_shared_discovery_names_only_suggest_the_app():
    detected = detect_bed_type_detailed(_make_service_info("MPE_HJ002-123"))
    assert (
        detected.bed_type == const.BED_TYPE_MLILY_CLASSIC
        or const.BED_TYPE_MLILY_CLASSIC in detected.ambiguous_types
    )
    assert "name:mlily_classic_app_candidate" in detected.signals
    with raises_key("mlily_classic_faceplate"):
        make("QRRM")


@pytest.mark.parametrize(("name", "russian", "expected"), (
    ("200IV2 Bed", False, "A8RM"), ("200U&I Bed", False, "A0RM"),
    ("MPE_HJ010-123", False, "ZRA2"), ("MPE_HJ006-1", False, "BNRM"),
    ("OTRM Bed", False, "OTRM"), ("OTRM Bed", True, "O0RM"), ("O0RM Bed", False, "O0RM"),
    ("U3RM001", False, "U3RM"), ("COOL TOUCH", False, None), ("QRRM001", False, None),
    ("A8RM209A05", False, "A8RM"), ("B6RU", False, None), ("L&P-ADJBED", False, None),
))
def test_scanned_faceplate_resolution(name, russian, expected):
    assert advertised_faceplate(name, russian=russian) == expected


async def test_release_hold_rebinds_ygrm_memory_without_changing_save_frame(clock):
    controller, c = make("YGRM")
    await controller.start_notify()
    assert controller.standard_button_hold_spec("preset_memory_1") is None
    await controller.preset_memory(1)
    gesture = next(spec for spec in controller.controller_select_specs if spec.key.endswith("preset_gesture"))
    await gesture.select_fn(controller, "hold")
    assert controller.standard_button_hold_spec("preset_memory_1") is not None
    await controller.hold_control("memory_1", 350)
    await controller.program_memory(1)
    assert frames(c.client) == ["2e", "6e", "22", "6e", "2e", "2e", "2e", "6e", "2b", "6e"]


async def test_e3rm_explicit_save_uses_the_armed_memory_slot_and_release(clock):
    controller, c = make("E3RM")
    await controller.start_notify()
    await controller.preset_memory(4)
    await controller.program_memory(4)
    assert frames(c.client) == ["b2", "b2", "b2", "6e", "b3", "6e"]


async def test_u3rm_presets_route_the_shared_arrows(clock):
    controller, c = make("U3RM", route(0))
    await controller.start_notify()
    c.client.write_gatt_char.reset_mock()
    await controller.hold_control("selected_up", 50)
    await controller.preset_zero_g()
    await controller.hold_control("selected_down", 50)
    await controller.preset_lounge()
    await controller.hold_control("selected_up", 50)
    head_lumbar = next(spec for spec in controller.controller_button_specs if spec.key == "mlily_classic_head_lumbar")
    await head_lumbar.press_fn(controller)
    await controller.hold_control("selected_down", 50)
    assert frames(c.client) == [
        frame for move in ("6e01003fae", "6e010045b4", "6e010042b1", "6e010059c8",
                           "6e010071e0", "6e01006bda", "6e010040af")
        for frame in (move, "6e01006edd")
    ]


async def test_gvrm_head_bank_uses_both_links_and_untagged_keys_need_p2(clock):
    controller, c = make("GVRM")
    await controller.start_notify()
    assert [axis.key for axis in controller.motor_control_specs] == ["back"]
    await controller.preset_tv()
    await controller.preset_flat()
    await controller.lights_toggle()
    await controller.massage_off()
    await controller.move_back_up()
    await controller.massage_head_up()
    await controller.massage_head_toggle()
    assert frames(c.client) == [
        frame for key in ("42", "45", "46", "47", "31", "37", "35") for frame in (key, key, key, "6e")
    ]

    framed, c = make("GVRM", route(0))
    await framed.start_notify()
    c.client.write_gatt_char.reset_mock()
    await framed.move_back_down()
    await framed.massage_head_down()
    with raises_key("feature_not_supported"):
        await framed.preset_flat()
    assert frames(c.client) == ["6e010032a1"] * 3 + ["6e01006edd"] + ["6e010038a7"] * 3 + ["6e01006edd"]


async def test_a3rm_separates_old_massage_start_from_the_matching_timer_byte(clock):
    controller, c = make("A3RM")
    await controller.start_notify()
    assert not controller.controller_switch_specs
    start = next(spec for spec in controller.controller_button_specs if spec.key == "mlily_classic_massage_on")
    await start.press_fn(controller)
    await controller.set_massage_timer(10)
    assert frames(c.client) == ["4c", "6e", "5f", "6e"]


async def test_only_lumbar_down_is_available_as_a_held_button_on_unrm(clock):
    controller, c = make("UNRM", route(0))
    await controller.start_notify()
    c.client.write_gatt_char.reset_mock()
    assert all(axis.key != "lumbar" for axis in controller.motor_control_specs)
    (button,) = [spec for spec in controller.controller_button_specs if "lumbar_" in spec.key]
    assert button.key == "mlily_classic_lumbar_down"
    assert button.hold is not None
    await button.press_fn(controller)
    await controller.hold_control(button.hold.control, 200)
    assert frames(c.client) == ["6e010040af"] * 3 + ["6e01006edd"] + ["6e010040af"] * 2 + ["6e01006edd"]


@pytest.mark.parametrize(("faceplate", "off"), (("FCRM", "61"), ("IERM", "5e"), ("O5RM", "5f")))
async def test_paired_massage_controls_are_one_switch(faceplate, off, clock):
    controller, c = make(faceplate)
    await controller.start_notify()
    assert not controller.supports_massage_off_control
    assert not any(spec.key == "mlily_classic_massage_on" for spec in controller.controller_button_specs)
    (power,) = controller.controller_switch_specs
    assert power.key == "mlily_classic_massage"
    await power.set_fn(controller, True)
    await power.set_fn(controller, False)
    assert frames(c.client) == ["5d", "6e", off, "6e"]


async def test_third_p1_mode_is_local_until_a_command_then_uses_the_same_end(clock):
    controller, c = make("BTRM", route(0))
    await controller.start_notify()
    c.client.write_gatt_char.reset_mock()
    (mode,) = controller.controller_select_specs
    await mode.select_fn(controller, "mode_3")
    assert not frames(c.client)
    await controller.move_back_up()
    assert frames(c.client) == ["6e01022495"] * 3 + ["6e01026edf"]


async def test_tagged_alarm_combines_zero_gravity_and_head_massage(clock):
    controller, c = make("A9RM")
    await controller.start_notify()
    rx, callback = c.client.start_notify.call_args.args
    callback(rx, bytearray.fromhex("6e09010078"))
    now = datetime(2026, 12, 1, tzinfo=UTC)
    alarm = AlarmRequest(
        enabled=True, hour=1, minute=0, wake_action="zero_g", massage=True,
        massage_zone="head", reference_time=now,
    )
    with patch("homeassistant.util.dt.now", return_value=now):
        await controller.configure_alarm(alarm)
    callback(rx, bytearray.fromhex("6e07010177"))
    assert frames(c.client) == ["6e053c00af", "6e06007cf0"]
    assert "alarm_set_ack" in controller.protocol_diagnostics["settings_replies"]


async def test_alarm_shortcut_admits_only_the_layouts_wake_choice_without_a_probe(clock):
    controller, c = make("BCRM")
    await controller.start_notify()
    now = datetime(2026, 12, 1, tzinfo=UTC)
    with raises_key("mlily_classic_alarm_action"):
        await controller.configure_alarm(AlarmRequest(enabled=True, wake_action="anti_snore", reference_time=now))
    assert not frames(c.client)
    with patch("homeassistant.util.dt.now", return_value=now):
        await controller.configure_alarm(AlarmRequest(
            enabled=True, hour=1, minute=0, wake_action="zero_g", reference_time=now,
        ))
    assert frames(c.client) == ["6e053c00af", "6e060045b9"]


@pytest.mark.parametrize(("layout", "minutes", "opcode"), (
    ("BGRM", 30, "a3"), ("ILRM", 30, "90"), ("D0RM", 120, "5f"), ("YGRM", 15, "5f"),
))
async def test_faceplate_timers_use_their_artwork_and_worker_release(layout, minutes, opcode, clock):
    controller, c = make(layout)
    await controller.start_notify()
    await controller.set_massage_timer(minutes)
    assert frames(c.client) == [opcode, "6e"]
    c.handle_controller_state_updates.assert_called_with(MASSAGE_TIMER_MINUTES(minutes))


async def test_setup_suggests_the_advertised_layout_inside_the_chosen_app(hass):
    flow = setup_flow(hass)
    flow._discovery_info = _make_service_info("200IV2 Bed")
    result = await flow.async_step_richmat_family({"choice": "mlily_classic"})
    assert result["step_id"] == "profile_questions"
    layout = next(field for field in result["data_schema"].schema if field == const.CONF_PROTOCOL_VARIANT)
    assert marker_default(layout) == "A8RM (200I)"


@pytest.mark.parametrize("faceplate", ["Y6RM", "DGRM", "FNRM"])
async def test_richmat_flow_requires_the_exact_faceplate(hass, faceplate):
    flow = setup_flow(hass)
    flow._discovery_info = None
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await flow.async_step_richmat_family({"choice": "mlily_classic"})
        assert result["step_id"] == "profile_questions"
        schema = result["data_schema"]
        assert schema is not None
        assert (await flow.async_step_profile_questions({}))["errors"] == {
            const.CONF_PROTOCOL_VARIANT: "mlily_classic_faceplate"
        }
        for data in ({const.CONF_PROTOCOL_VARIANT: "auto"}, {const.CONF_PROTOCOL_VARIANT: "QRRM"}):
            with pytest.raises(vol.Invalid):
                schema(data)
        with ExitStack() as stack:
            client = make_client(route(2))
            bluetooth_patches(stack, client)
            result = await flow.async_step_profile_questions(
                schema({const.CONF_PROTOCOL_VARIANT: faceplate})
            )
            assert result["type"] is FlowResultType.SHOW_PROGRESS
            await hass.async_block_till_done()
            await flow.async_step_setup_progress()
            result = await flow.async_step_verify_connection()
            assert result["step_id"] == "verify_connection"
            result = await flow.async_step_verify_connection({})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][const.CONF_BED_TYPE] == const.BED_TYPE_MLILY_CLASSIC
    assert result["data"][const.CONF_PROTOCOL_VARIANT] == faceplate
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_factory_preserves_profile_and_rejects_multi_receiver_targets(hass, clock):
    _, coordinator = make()
    coordinator.hass = hass
    coordinator.entry = SimpleNamespace(data={})
    controller = await create_controller(
        coordinator, const.BED_TYPE_MLILY_CLASSIC, "6BRM", coordinator.client, "Y6RM001",
    )
    assert isinstance(controller, MlilyClassicController)
    assert [axis.key for axis in controller.motor_control_specs] == ["back", "legs", "back_legs"]
    assert controller.requires_single_command_target
    selection = [SimpleNamespace(operation_identity=i, capability_controller=controller) for i in (1, 2)]
    assert command_targets_allowed(selection[:1])
    assert not command_targets_allowed(selection)
    await controller.start_notify()
    await controller.motor_control_specs[-1].open_fn(controller)
    assert frames(coordinator.client) == ["38", "38", "38", "6e"]


@pytest.mark.parametrize("slow_ms", [80, 220])
async def test_movement_paces_from_each_submission_after_queueing(slow_ms, clock):
    controller, coordinator = make()
    await controller.start_notify()
    started = asyncio.get_running_loop().time()
    times = []

    async def record(_char, packet, **_kwargs):
        times.append(round((asyncio.get_running_loop().time() - started) * 1000))
        if packet == b"\x24":
            await asyncio.sleep(slow_ms / 1000)

    coordinator.client.write_gatt_char.side_effect = record
    async with controller._ble_lock:
        movement = asyncio.create_task(controller.move_back_up())
        await asyncio.sleep(0.34)
        assert not times
    await movement

    tick = max(150, slow_ms)
    assert times == [340, 340 + tick, 340 + 2 * tick, 390 + 2 * tick + slow_ms]


@pytest.mark.parametrize(
    ("call_time", "dispatch_time", "hour", "minute", "low_word"),
    [
        (
            datetime(2026, 12, 1, 12, 55, tzinfo=UTC),
            datetime(2026, 12, 1, 13, 6, tzinfo=UTC),
            17, 20, "6e05fe0071",
        ),
        (
            datetime(2026, 3, 29, 0, 30, tzinfo=ZoneInfo("Europe/London")),
            datetime(2026, 3, 29, 0, 30, tzinfo=ZoneInfo("Europe/London")),
            2, 30, "6e053c00af",
        ),
        (
            datetime(2026, 12, 1, 12, 55, tzinfo=UTC),
            datetime(2026, 12, 1, 13, 6, tzinfo=UTC),
            13, 0, "6e05010074",
        ),
    ],
    ids=("queued", "spring-forward", "occurrence-passed"),
)
async def test_alarm_countdown_uses_dispatch_time_for_both_words(
    clock, call_time, dispatch_time, hour, minute, low_word,
):
    controller, coordinator = make()
    await controller.start_notify()
    rx, callback = coordinator.client.start_notify.call_args.args
    callback(rx, bytearray.fromhex("6e09010078"))
    alarm = AlarmRequest(
        enabled=True, hour=hour, minute=minute, wake_action="memory_1", reference_time=call_time,
    )
    with patch("homeassistant.util.dt.now", return_value=call_time) as now:
        async with controller._ble_lock:
            pending = asyncio.create_task(controller.configure_alarm(alarm))
            await asyncio.sleep(0)
            now.assert_not_called()
            assert frames(coordinator.client) == []
            now.return_value = dispatch_time

        async def write(_char, _packet, **_kwargs):
            # Even a clock change between the two writes keeps the high and low words paired.
            now.return_value = call_time

        coordinator.client.write_gatt_char.side_effect = write
        await pending
        now.assert_called_once()
    assert frames(coordinator.client) == [low_word, "6e06002ea2"]


@pytest.mark.parametrize("code", BINDINGS)
async def test_selected_faceplate_exposes_only_its_standard_massage_keys(code, clock):
    controller, coordinator = make(code)
    await controller.start_notify()
    # The P2 fixture identifies the gesture bound for each zone and direction.
    expected = {
        f"massage_{zone}_{direction}": EXPECTED[pair[1]].hex()
        for direction in ("up", "down")
        for index, zone in enumerate(("head", "foot"))
        if (pair := BINDINGS[code].get(f"massage_{direction}.{index}")) is not None
    }
    controls = {
        spec.key: spec for spec in BUTTON_DESCRIPTIONS
        if spec.key.startswith(("massage_head_", "massage_foot_"))
        and _should_add_button(spec, controller, controller.auto_enable_massage)
    }
    assert expected.keys() <= controls.keys()
    for key in sorted(expected):
        press = controls[key].press_fn
        assert press is not None
        await press(controller)
    assert frames(coordinator.client) == [
        packet for key in sorted(expected) for packet in (expected[key], "6e")
    ]


@pytest.mark.parametrize("route_index", [0, 2])
async def test_y6rm_massage_timer_tracks_delivered_popup_choices(route_index, clock):
    controller, c = make("Y6RM", route(route_index))
    await controller.start_notify()
    c.client.write_gatt_char.reset_mock()

    assert controller.massage_timer_options == [10, 20, 30]
    assert controller.massage_timer_is_assumed
    assert not controller.massage_timer_can_turn_off
    for minutes in controller.massage_timer_options:
        await controller.set_massage_timer(minutes)
        c.handle_controller_state_updates.assert_called_with(MASSAGE_TIMER_MINUTES(minutes))
    await controller.massage_toggle()
    c.handle_controller_state_updates.assert_called_with(MASSAGE_TIMER_MINUTES(None))
    assert frames(c.client) == ["6e01005fce", "6e010063d2", "6e010061d0", "6e01005ecd"]

    for minutes in (0, 15, 45):
        with raises_key("option_unavailable"):
            await controller.set_massage_timer(minutes)
    assert c.client.write_gatt_char.await_count == 4


async def test_y6rm_timer_state_clears_before_reconnect(clock):
    controller, c = make("Y6RM", route(0))
    await controller.start_notify()
    startup = list(c.client.write_gatt_char.await_args_list)
    await controller.set_massage_timer(20)
    c.handle_controller_state_updates.assert_called_with(MASSAGE_TIMER_MINUTES(20))

    controller.on_disconnect()
    c.handle_controller_state_updates.assert_called_with(MASSAGE_TIMER_MINUTES(None))
    c.client.write_gatt_char.reset_mock()
    await controller.start_notify()
    assert c.client.write_gatt_char.await_args_list == startup


async def test_other_layouts_do_not_send_the_y6rm_timer(clock):
    controller, c = make("AJRM")
    await controller.start_notify()
    assert not controller.supports_massage_timer
    with raises_key("option_unavailable"):
        await controller.set_massage_timer(10)
    c.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("code", "off"), [("D1RM", "6e01005ecd"), ("D9RM", "6e01008bfa")])
async def test_timer_slider_stops_send_framed_commands_without_end(code, off, clock):
    controller, c = make(code)
    await controller.start_notify()
    assert controller.massage_timer_options == [120, 180, 300]
    assert controller.massage_timer_can_turn_off
    for minutes in (120, 180, 300, 0):
        await controller.set_massage_timer(minutes)
        c.handle_controller_state_updates.assert_called_with(MASSAGE_TIMER_MINUTES(minutes))
    assert frames(c.client) == ["6e01005fce", "6e010063d2", "6e010061d0", off]
    with raises_key("option_unavailable"):
        await controller.set_massage_timer(10)
    # A running stop is not reported as Off after the link drops.
    await controller.set_massage_timer(120)
    controller.on_disconnect()
    assert MASSAGE_TIMER_MINUTES(None) not in [
        update for call in c.handle_controller_state_updates.call_args_list for update in call.args
    ]


async def test_sparse_memory_slot_is_not_renumbered(clock):
    controller, c = make("DGRM")
    await controller.start_notify()
    assert [n for n in range(1, 4) if controller.is_memory_slot_recallable(n)] == [3]
    assert [n for n in range(1, 4) if controller.is_memory_slot_programmable(n)] == [3]
    with pytest.raises(ValueError, match="memory slot"):
        await controller.program_memory(1)
    await controller.preset_memory(3)
    await controller.program_memory(3)
    assert frames(c.client) == ["30", "6e", "2d", "6e"]


async def test_one_way_combined_movement_keeps_its_frozen_release(clock):
    controller, c = make("6CRM")
    await controller.start_notify()
    assert [spec.key for spec in controller.motor_control_specs] == ["back", "legs"]
    controls = {spec.key: spec for spec in controller.controller_button_specs}
    assert "mlily_classic_back_legs_down" not in controls
    await controls["mlily_classic_back_legs_up"].press_fn(controller)
    assert frames(c.client) == ["38", "38", "38", "6e"]


def fallback_service(uuid="third"):
    return Service(uuid, [channel("tx", "write-without-response"), channel("rx", "notify")])


@pytest.mark.parametrize(
    ("gatt_services", "opt_in", "qualified"),
    [
        ((route(0), route(2)), False, True),
        ((Service("one", []), Service("two", []), fallback_service()), False, False),
        ((Service("one", []), Service("two", []), fallback_service()), True, True),
        ((
            Service("one", []), Service("two", []),
            fallback_service(richmat.TRANSPORTS["w3"].service_uuid),
        ), True, False),
        ((Service(ROUTES[0][0], []), route(2), fallback_service()), True, False),
    ],
    ids=("fixed", "fallback_disabled", "fallback_enabled", "group", "broken_first_fixed"),
)
async def test_setup_qualifies_only_the_selected_ordinary_transport(hass, gatt_services, opt_in, qualified):
    flow = setup_flow(hass)
    flow._discovery_info = None
    client = make_client(*gatt_services)
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, client)
        await flow.async_step_richmat_family({"choice": "mlily_classic"})
        result = await flow.async_step_profile_questions({
            const.CONF_PROTOCOL_VARIANT: "6BRM",
            "advanced": {const.CONF_RICHMAT_CLASSIC_THIRD_SERVICE: opt_in},
        })
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        await hass.async_block_till_done()
        await flow.async_step_setup_progress()
        result = await flow.async_step_verify_connection()
        assert result["step_id"] == ("verify_connection" if qualified else "retry_mlily_classic_receiver")
        result = await flow.async_step_verify_connection({"action": "finish"})
    if qualified:
        assert result["type"] is FlowResultType.CREATE_ENTRY
    else:
        assert result["step_id"] == "retry_mlily_classic_receiver"
    assert connect.call_args.kwargs["use_services_cache"] is False
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("fixed", "opt_in"), [(False, False), (False, True), (True, False)],
    ids=["foreign_opt_in", "explicit_opt_in", "fixed_route"],
)
async def test_reconfigure_drops_avocado_fallback_before_qualification(
    hass, enable_custom_integrations, fixed, opt_in,
):
    fallback = const.CONF_RICHMAT_CLASSIC_THIRD_SERVICE
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Bed", unique_id=ADDRESS, version=5,
        data={
            CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_RICHMAT_CLASSIC_APPS,
            const.CONF_PROTOCOL_VARIANT: "avocadoecobase", fallback: True,
        },
        options={fallback: True},
    )
    entry.add_to_hass(hass)
    saved = dict(entry.data)
    manager = hass.config_entries.flow
    gatt_services = (route(2),) if fixed else (Service("one", []), Service("two", []), fallback_service())
    client = make_client(*gatt_services)
    with ExitStack() as stack:
        bluetooth_patches(stack, client)
        result = await manager.async_init(
            const.DOMAIN, context=reconfigure_context(entry, const.BED_TYPE_MLILY_CLASSIC)
        )
        assert result["step_id"] == "reconfigure_bed_type"
        result = await manager.async_configure(result["flow_id"], {
            const.CONF_BED_TYPE: const.BED_TYPE_MLILY_CLASSIC,
        })
        assert result["step_id"] == "profile_questions"
        advanced = result["data_schema"].schema["advanced"].schema.schema
        assert marker_default(next(marker for marker in advanced if marker == fallback)) is False
        answers = {const.CONF_PROTOCOL_VARIANT: "D1RM"}
        if opt_in:
            answers["advanced"] = {fallback: True}
        result = await manager.async_configure(result["flow_id"], answers)
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        await hass.async_block_till_done()
        result = await manager.async_configure(result["flow_id"])
        assert entry.data == saved
        assert entry.options == {fallback: True}
        if fixed or opt_in:
            assert result["step_id"] == "migration_confirm"
            result = await manager.async_configure(result["flow_id"], {"action": "apply"})
            assert result["reason"] == "migration_applied"
            assert entry.data[const.CONF_BED_TYPE] == const.BED_TYPE_MLILY_CLASSIC
            assert entry.data[fallback] is opt_in
            assert fallback not in entry.options
        else:
            assert result["step_id"] == "migration_check_failed"
            manager.async_abort(result["flow_id"])
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.fixture
def runtime(hass):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS,
        const.CONF_BED_TYPE: const.BED_TYPE_MLILY_CLASSIC,
        const.CONF_PROTOCOL_VARIANT: "Y6RM",
        const.CONF_DISABLE_ANGLE_SENSING: True,
    })
    entry.add_to_hass(hass)
    runtime = AdjustableBedCoordinator(hass, entry)
    controller = MlilyClassicController(runtime, faceplate="Y6RM")
    runtime._controller = controller
    return runtime, controller


async def attach(runtime, controller, client):
    runtime._client = client
    runtime._position_connection_generation += 1
    await controller.start_notify()


async def test_mlily_accessory_actions_send_the_settings_packets(hass, runtime, clock):
    from custom_components.adjustable_bed.beds.mlily_classic.services import (
        async_register_mlily_classic_settings,
    )

    coordinator, controller = runtime
    client = make_client(route(2))
    await attach(coordinator, controller, client)
    sender, notify = client.start_notify.call_args.args

    async def report_capability(_, packet, **kwargs):
        reply = {"6e0a000179": "6e0e00017d", "6e1a000088": "6e1a000189"}.get(packet.hex())
        if reply:
            notify(sender, bytearray.fromhex(reply))

    client.write_gatt_char.side_effect = report_capability
    async_register_mlily_classic_settings(hass)
    with (
        patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)),
        patch.object(services, "_resolve_sided_target", return_value=(coordinator, None)),
    ):
        await hass.services.async_call(
            const.DOMAIN, "mlily_classic_set_led_color",
            {"device_id": "bed", "rgb_color": [0x12, 0x34, 0x56]}, blocking=True,
        )
        await hass.services.async_call(
            const.DOMAIN, "mlily_classic_set_aroma_timers",
            {"device_id": "bed", "mode_2_minutes": 60, "mode_3_minutes": 1, "pause_hours": 12},
            blocking=True,
        )
    assert frames(client) == [
        "6e0a000179", "6e0cff128b6e0d345605", "6e1a000088", "6e1b003cc5", "6e1c00018b", "6e1d000c97",
    ]


@pytest.mark.parametrize("cover_stop", [False, True], ids=["public_stop", "cover_stop"])
@pytest.mark.parametrize("replace_link", [False, True], ids=["same_link", "replacement_link"])
async def test_stop_settles_the_movement_release_on_its_original_link(
    hass, runtime, cover_stop, replace_link, clock,
):
    coordinator, controller = runtime
    old, replacement = make_client(route(2)), make_client(route(2))
    await attach(coordinator, controller, old)
    submitted, settle = asyncio.Event(), asyncio.Event()

    async def write(_char, packet, **_kwargs):
        if packet == b"\x24":
            submitted.set()
            await settle.wait()

    old.write_gatt_char.side_effect = write
    cover = AdjustableBedCover(coordinator, _build_cover_description(controller.motor_control_specs[0]))
    cover.async_write_ha_state = Mock()

    async def stop():
        if cover_stop:
            await cover.async_stop_cover()
        else:
            call = ServiceCall(hass, const.DOMAIN, services.SERVICE_STOP_ALL, {"device_id": ["bed"]})
            await services.handle_stop_all(call)

    with (
        patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)) as ensure,
        patch.object(services, "_resolve_sided_target", return_value=(coordinator, None)),
    ):
        active = asyncio.create_task(cover.async_open_cover())
        await submitted.wait()
        ensure.reset_mock()
        previous = coordinator.cancel_counter
        pending = asyncio.create_task(stop())
        while coordinator.cancel_counter == previous and not pending.done():
            await asyncio.sleep(0)
        assert coordinator.cancel_counter > previous
        if replace_link:
            old.is_connected = False
            controller.on_disconnect()
            await attach(coordinator, controller, replacement)
        settle.set()
        await active
        await pending
        ensure.assert_not_awaited()

    # The movement's own release, then the Stop.
    assert frames(old) == (["24"] if replace_link else ["24", "6e", "47", "6e"])
    assert frames(replacement) == []
    await coordinator.async_shutdown()


@pytest.mark.parametrize("cover_stop", [False, True], ids=["public_stop", "cover_stop"])
async def test_paired_stop_also_captures_its_link_before_waiting(hass, runtime, cover_stop, clock):
    coordinator, controller = runtime
    entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "mlily-test"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(hass, entry, {const.SIDE_LEFT: coordinator})

    async def stop():
        if cover_stop:
            spec = controller.motor_control_specs[0]
            await pair.async_stop_motor(spec.stop_fn, "motor:*", side=const.SIDE_LEFT)
        else:
            await pair.async_stop_command(side=const.SIDE_LEFT)

    old, replacement = make_client(route(2)), make_client(route(2))
    await attach(coordinator, controller, old)
    with patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)) as ensure:
        async with pair._connection_mode_transition_lock, coordinator._command_lock:
            pending = asyncio.create_task(stop())
            while coordinator.cancel_counter == 0 and not pending.done():
                await asyncio.sleep(0)
            assert coordinator.cancel_counter > 0
            old.is_connected = False
            controller.on_disconnect()
            await attach(coordinator, controller, replacement)
        await pending
        ensure.assert_not_awaited()

    assert frames(old) == frames(replacement) == []
    await pair.async_shutdown()


@pytest.mark.parametrize(("code", "axis", "raw", "framed"), [
    ("AARM", "motor_3", ("3f", "40"), ("6e01003fae", "6e010040af")),
    ("AARM", "motor_4", ("41", "42"), ("6e010041b0", "6e010042b1")),
    ("AARM", "motors_3_4", ("43", "44"), ("6e010043b2", "6e010044b3")),
    ("C2RM", "motor_5", ("71", "72"), ("6e010071e0", "6e010072e1")),
    ("E6RM", "motor_6", ("73", "74"), ("6e010073e2", "6e010074e3")),
    ("EURM", "motor_7", ("d0", "d1"), ("6e0100d03f", "6e0100d140")),
    ("ZORM", "motors_2_3", ("96", "97"), ("6e01009605", "6e01009706")),
    ("P2RM", "motors_3_4_tilt", ("5b", "5c"), ("6e01005bca", "6e01005ccb")),
    ("BORM", "tilt", ("22", "21"), ("6e01002291", "6e01002190")),
    ("D6RM", "motor_3", ("3f", "40"), ("6e01003fae", "6e010040af")),
    # BERM's fourth motor raises with its own key and lowers with an old-short byte.
    ("BERM", "motor_4", ("44", "45"), ("6e010044b3", "6e010042b1")),
])
@pytest.mark.parametrize("route_index", [0, 2])
async def test_numbered_handset_motors_are_held_covers(code, axis, raw, framed, route_index, clock):
    controller, c = make(code, route(route_index))
    await controller.start_notify()
    c.client.write_gatt_char.reset_mock()
    spec = next(spec for spec in controller.motor_control_specs if spec.key == axis)
    await spec.open_fn(controller)
    await spec.close_fn(controller)
    up, down = framed if route_index == 0 else raw
    end = "6e01006edd" if route_index == 0 else "6e"
    assert frames(c.client) == [up] * 3 + [end] + [down] * 3 + [end]


@pytest.mark.parametrize(("code", "key", "raw", "framed"), [
    ("DJRM", "mlily_classic_get_up_assist", "3d", "6e01003dac"),
    ("XFRM", "mlily_classic_wake_up_once", "3d", "6e01003dac"),
    ("OWRM", "mlily_classic_foot_up_once", "3e", "6e01003ead"),
    ("OWRM", "mlily_classic_head_down_once", "22", "6e01002291"),
    ("AERM", "mlily_classic_head_foot_up_once", "23", "6e01002392"),
    ("OORM", "mlily_classic_position_3", "23", "6e01002392"),
    ("DYRM", "mlily_classic_head_up_legs_down", "21", "6e01002190"),
    ("APRM", "mlily_classic_synced_operation", "23", "6e01002392"),
    ("C7RM", "mlily_classic_flat_2", "6c", "6e01006cdb"),
    ("ONRM", "mlily_classic_position_1", "31", "6e010031a0"),
    ("FIRM", "mlily_classic_recline", "f6", "6e0100f665"),
    ("FIRM", "mlily_classic_save_recline", "f7", "6e0100f766"),
    ("FRRM", "mlily_classic_save_relax", "f7", "6e0100f766"),
    ("THRM", "mlily_classic_speed_up", "48", "6e010036a5"),
    ("A2RM", "mlily_classic_constant", "3a", "6e01003aa9"),
    ("R2RM", "mlily_classic_intensity_2", "4d", "6e01004dbc"),
    ("R2RM", "mlily_classic_intensity_3", "4e", "6e010068d7"),
    ("B8RM", "mlily_classic_wave_3", "4b", "6e01004bba"),
    ("F4RM", "mlily_classic_vibration", "d6", "6e0100d645"),
    ("AURM", "mlily_classic_motion_massage_15", "76", "6e010076e5"),
    ("UYRM", "mlily_classic_aroma", "3b", "6e01003baa"),
    ("CZRM", "mlily_classic_light_off", "75", "6e010075e4"),
    ("F4RM", "mlily_classic_play_pause", "d7", "6e0100d746"),
    ("G7RM", "mlily_classic_speaker_power", "d8", "6e0100d847"),
    ("CWRM", "mlily_classic_music_track", "b8", "6e0100b827"),
])
@pytest.mark.parametrize("route_index", [0, 2])
async def test_other_handset_buttons_send_their_own_key(code, key, raw, framed, route_index, clock):
    controller, c = make(code, route(route_index))
    await controller.start_notify()
    c.client.write_gatt_char.reset_mock()
    spec = next(spec for spec in controller.controller_button_specs if spec.key == key)
    await spec.press_fn(controller)
    expected = [framed, "6e01006edd"] if route_index == 0 else [raw, "6e"]
    assert frames(c.client) == expected


@pytest.mark.parametrize(("code", "keys", "sent"), [
    ("O6RM", ("massage_all_up", "massage_all_down", "massage_head_toggle", "massage_foot_toggle"),
     ("34", "35", "32", "33")),
    ("Y2RM", ("massage_all_toggle",), ("6f",)),
    ("ZHRM", ("massage_all_off",), ("47",)),
    ("B1RM", ("massage_all_off",), ("5a",)),
    ("DSRM", ("massage_all_off", "child_lock_toggle"), ("5e", "84")),
])
async def test_handset_massage_and_lock_keys_use_the_shared_buttons(code, keys, sent, clock):
    controller, c = make(code)
    await controller.start_notify()
    controls = {
        spec.key: spec for spec in BUTTON_DESCRIPTIONS
        if _should_add_button(spec, controller, controller.auto_enable_massage)
    }
    # The lock asks first, so the controller supplies that shared button.
    assert "child_lock_toggle" not in controls
    supplied = {spec.key: spec for spec in controller.controller_button_specs}
    for key in keys:
        press = (controls.get(key) or supplied[key]).press_fn
        assert press is not None
        await press(controller)
    assert frames(c.client) == [frame for byte in sent for frame in (byte, "6e")]


async def test_massage_wave_tap_and_long_press_off_are_separate_controls(clock):
    controller, c = make("I0RM")
    await controller.start_notify()
    wave = next(spec for spec in controller.controller_button_specs if spec.key == "mlily_classic_wave")
    await wave.press_fn(controller)
    await controller.massage_off()
    assert frames(c.client) == ["39", "6e", "47", "6e"]


@pytest.mark.parametrize(("route_index", "expected"), [
    (0, [("6e010084f3", 0), ("6e01006edd", 50)]),
    (2, [("84", 0)]),
])
async def test_long_press_only_lock_ends_like_the_app(route_index, expected, clock):
    controller, c = make("AORM", route(route_index))
    await controller.start_notify()
    c.client.write_gatt_char.reset_mock()
    loop = asyncio.get_running_loop()
    times = []
    c.client.write_gatt_char.side_effect = lambda *args, **kwargs: times.append(loop.time())
    await controller.child_lock_toggle()
    sent = [(frame, round((at - times[0]) * 1000)) for frame, at in zip(frames(c.client), times, strict=True)]
    assert sent == expected


@pytest.mark.parametrize(("code", "route_index", "expected"), [
    ("DXRM", 0, ["6e0100bc2b", "6e01006edd", "6e0100bd2c", "6e01006edd"]),
    ("DXRM", 2, ["bc", "bd"]),
    ("E3RM", 2, ["bc", "6e", "bd", "6e"]),
])
async def test_sync_keys_are_the_synchro_switch(code, route_index, expected, clock):
    controller, c = make(code, route(route_index))
    await controller.start_notify()
    c.client.write_gatt_char.reset_mock()
    assert controller.supports_synchro
    await controller.set_synchro(True)
    c.handle_controller_state_updates.assert_called_with(SYNCHRO_MODE(True))
    await controller.set_synchro(False)
    c.handle_controller_state_updates.assert_called_with(SYNCHRO_MODE(False))
    assert frames(c.client) == expected


async def test_c2rm_mode_keys_are_the_preset_gesture_select(clock):
    controller, c = make("C2RM")
    await controller.start_notify()
    (gesture,) = controller.controller_select_specs
    await gesture.select_fn(controller, "hold")
    await gesture.select_fn(controller, "release")
    assert frames(c.client) == ["22", "6e", "21", "6e"]


@pytest.mark.parametrize(("code", "save_1", "save_2"), [
    ("A3RM", "2b", "2c"),
    ("MMRM", "43", "45"),
    ("R2RM", "43", "45"),
])
async def test_bare_memory_buttons_use_the_loaded_short_and_long_bindings(code, save_1, save_2, clock):
    # A3RM saves on long press (P2-layout-042/050). MMRM and R2RM have
    # separate short-press save buttons (P2-layout-383/385).
    controller, c = make(code)
    await controller.start_notify()
    for slot in (1, 2):
        await controller.preset_memory(slot)
        await controller.program_memory(slot)
    assert frames(c.client) == ["42", "6e", save_1, "6e", "44", "6e", save_2, "6e"]


async def test_onrm_bare_flat_uses_the_widgets_old_short_byte(clock):
    controller, c = make("ONRM")
    await controller.start_notify()
    await controller.preset_flat()
    assert frames(c.client) == ["38", "6e"]
