"""Ativitá family setup, changing layouts and live HA operations."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError

from custom_components.adjustable_bed import const, coordinator_connection
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.beds.ativita.controller import AtivitaController
from custom_components.adjustable_bed.binary_sensor import AdjustableBedControllerStateBinarySensor
from custom_components.adjustable_bed.ble_diagnostics import REDACTED, BLEDiagnosticRunner
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import ativita as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles import ativita as app
from custom_components.adjustable_bed.select import (
    AdjustableBedControllerSelect,
    _select_entities_for,
)
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch
from tests.entity_sends import _Runtime
from tests.test_config_flow import _advance_progress, form_fields
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info

CONTROLLER = "custom_components.adjustable_bed.beds.ativita.controller"
DRAWN_APPS = {
    "vida_mais": "Vida Mais",
    "haiflex": "Haiflex",
    "damie": "Damie",
    "plenosono": "Plenosono",
    "seven_connect": "7Connect",
    "baroni": "Baroni",
}
INDEPENDENT_MODE_APPS = {
    "fisiosonno": "Fisiosonno",
    "bell_arte": "Bell’Arte",
    "takeda_colchoes": "Takeda Colchões",
    "relaxmag_infinity": "RelaxMag Infinity",
    **DRAWN_APPS,
}
APPS = {
    "ativita": "Ativitá",
    "sono_quality": "Sono Quality",
    "kenko_light": "Kenko Light",
    "nippon_brasil": "NipponBrasil",
    "probel_controle": "Probel Controle",
    "kenko_patto_relax": "Kenko Patto Relax",
    **INDEPENDENT_MODE_APPS,
}
# These lack sections the shared tests use. They have their own tests below.
ALL_APPS = {
    **APPS,
    "sleep_az": "Sleep AZ",
    "trinomio": "Trinomio",
    "ativita_lite": "Ativitá Lite",
}
# A full Ativitá Lite status: every section, four points and no motor running.
LITE_STATUS = [
    "MCC0CB0PC0PB0",
    "B1",
    "WB0",
    "C15",
    "D1",
    "F1",
    "N0",
    "G1500",
    "WG0",
    "RDO1",
    "RRE1",
    "L2",
    "Y1",
    "WL0",
    "V1",
    "WV0",
    "I1",
    "H8",
    "J15",
    "O1",
    "P15",
    "WO0",
    "U15",
    "WU0",
    "ES1L1C1P1",
    "ZM",
]


@pytest.mark.parametrize("profile", ALL_APPS)
async def test_choose_by_app_and_address(hass, enable_custom_integrations, profile):
    name = ALL_APPS[profile]
    info = _make_service_info(name=name, service_uuids=[wire.SERVICE])
    assert detect_bed_type_detailed(info).bed_type not in ALL_APPS
    flow = hass.config_entries.flow
    with patch(
        "custom_components.adjustable_bed.config_flow.get_discovered_service_info", return_value=[]
    ):
        result = await flow.async_init(const.DOMAIN, context={"source": SOURCE_USER})
        step = result["flow_id"]
        result = await flow.async_configure(step, {CONF_ADDRESS: "select_by_app"})
        choice = name + " app"
        assert choice in result["data_schema"].schema[const.CONF_BED_TYPE].rows()
        result = await flow.async_configure(step, {const.CONF_BED_TYPE: choice})
    assert result["step_id"] == "manual_entry"
    result = await flow.async_configure(step, {CONF_ADDRESS: "11:22:33:44:55:68"})
    assert result["step_id"] == "finish_settings"
    fields = {m.schema for m in form_fields(result["data_schema"])}
    assert fields.isdisjoint(
        {const.CONF_HAS_MASSAGE, const.CONF_DISABLE_ANGLE_SENSING, const.CONF_MOTOR_COUNT}
    )
    with patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False):
        result = await flow.async_configure(step, {"name": name, "preferred_adapter": "auto"})
        result = await _advance_progress(hass, result)
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert resolve_profile_id(result["data"]) == profile
    assert result["data"][const.CONF_HAS_MASSAGE]


@pytest.fixture(params=APPS)
async def bed(request, monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    coordinator = _FactoryCoordinator()
    coordinator.bed_type = request.param
    coordinator.position_data = {}
    coordinator.connection_generation = 1
    coordinator.motor_pulse_count = 1
    coordinator.record_command_trace = Mock()
    endpoint = SimpleNamespace(
        uuid=wire.CHARACTERISTIC, handle=4, properties=["indicate", "write-without-response"]
    )
    client = coordinator.client = SimpleNamespace(
        services=[SimpleNamespace(uuid=wire.SERVICE, characteristics=[endpoint])],
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
        is_connected=True,
    )
    ctrl = await create_controller(coordinator, request.param, None, client)
    assert isinstance(ctrl, AtivitaController)
    assert ctrl.profile.name == ALL_APPS[request.param]
    runtime = _Runtime(ctrl)

    def receive(*frames):
        for frame in frames:
            # Always the first subscription, so a later one can prove it is stale.
            notify = client.start_notify.await_args_list[0].args[1]
            notify(endpoint, bytearray(frame.encode("latin1")))

    lite = request.param == "ativita_lite"
    if lite:  # Its clock waits for the end of the status.
        client.write_gatt_char.side_effect = lambda _char, frame, **_kw: (
            receive(*LITE_STATUS) if frame == b"Z1" else None
        )
    await ctrl.start_notify()
    client.write_gatt_char.side_effect = None

    def sent():
        writes = client.write_gatt_char.await_args_list
        assert all(w.args[0] is endpoint and w.kwargs["response"] is False for w in writes)
        result = [w.args[1] for w in writes]
        client.write_gatt_char.reset_mock()
        return result

    clock, config = reversed(sent()) if lite else sent()
    assert clock.startswith(b"WT") and config == b"Z1"

    def entities(platform, cls):
        return {
            spec.key.removeprefix("ativita_"): cls(runtime, spec)
            for spec in getattr(ctrl, f"controller_{platform}_specs")
        }

    return SimpleNamespace(
        profile=request.param,
        runtime=runtime,
        ctrl=ctrl,
        client=client,
        coord=coordinator,
        endpoint=endpoint,
        receive=receive,
        sent=sent,
        values=runtime.controller_state,
        sensors=lambda: entities("state_sensor", AdjustableBedControllerStateSensor),
        binary_sensors=lambda: entities(
            "state_binary_sensor", AdjustableBedControllerStateBinarySensor
        ),
        switches=lambda: entities("switch", AdjustableBedControllerSwitch),
        buttons=lambda: entities("button", ControllerActionButton),
        numbers=lambda: entities("number", AdjustableBedControllerNumber),
        selects=lambda: entities("select", AdjustableBedControllerSelect),
    )


async def test_banks_share_primary_mask_but_stop_independently(bed):
    c = bed.ctrl
    assert len(c.motor_control_specs) == 2 and not c.supports_position_feedback
    bed.receive("MECCNCBNPCNPB1", "MCC1CBNPC1PB1")
    assert set(c.held_control_options) == {
        "head_up",
        "legs_up",
        "legs_down",
        "left_head_up",
        "left_legs_up",
        "left_legs_down",
    }
    assert bed.values["ativita_movement"] == "Head up"
    assert bed.values["ativita_left_movement"] == "Legs down"
    await c.hold_control("left_legs_down", 200)
    await c.move_head_up()
    assert bed.sent() == [b"MECC0CB0PC0PB0", b"MCC0CB0PC0PB0"]
    bed.receive("MECCNCBNPCNPB0", "MCC0CBNPC0PB0")
    with pytest.raises(HomeAssistantError):
        await c.hold_control("left_head_down", 200)
    await c.hold_control("left_head_up", 200)
    assert bed.sent() == [b"MECC1CB0PC0PB0", b"MECC0CB0PC0PB0"]
    bed.receive("MN")
    assert not c.motor_control_specs
    await c.stop_all()
    assert bed.sent() == [b"MCC0CB0PC0PB0", b"MECC0CB0PC0PB0"]


@pytest.mark.parametrize(
    ("layout", "indexes"), [("S", [0, 1, 2, 3]), ("$", [0, 2, 3]), ("s", [0, 3])]
)
async def test_every_mask_and_last_point_in_each_editor(bed, layout, indexes):
    zones = ("neck", "lumbar", "thighs", "calves")
    if bed.profile in DRAWN_APPS:
        zones = app.DRAWN_ZONES[layout]
    for prefix, hide, restore in [("", "VN", "V1"), ("audio_", "BN", "B1")]:
        bed.receive(hide)
        for mask in range(1, 1 << len(indexes)):
            bits = [int(i in indexes and mask & 1 << indexes.index(i) != 0) for i in range(4)]
            frame = f"E{layout}{bits[0]}L{bits[1]}C{bits[2]}P{bits[3]}"
            active = bits.index(1)
            bed.receive(frame)
            switches = bed.switches()
            places = [prefix + zone if zone else None for zone in zones]
            assert [i for i, place in enumerate(places) if place in switches] == indexes
            switch = switches[prefix + zones[active]]
            assert switch.is_on
            if mask.bit_count() == 1:
                await switch.async_turn_off()
            else:
                bed.receive(frame[: 2 + active * 2] + "0" + frame[3 + active * 2 :])
                await switch.async_turn_on()
            assert bed.sent() == [frame.encode()]
        select = bed.selects()[prefix + "side"]
        for n, option in enumerate(("Both", "Right", "Left"), 1):
            await select.async_select_option(option)
            assert bed.sent() == [f"F{n}".encode()]
        bed.receive(restore)


async def test_feedback_fans_out_but_edits_are_local(bed):
    bed.receive("F3", "ES1L1C1P1")
    switches = bed.switches()
    await switches["neck"].async_turn_off()
    assert not switches["neck"].is_on and switches["audio_neck"].is_on
    await switches["audio_lumbar"].async_turn_off()
    assert switches["lumbar"].is_on and not switches["audio_lumbar"].is_on
    assert bed.sent() == [b"ES0L1C1P1", b"ES1L0C1P1"]
    assert (
        bed.selects()["side"].current_option == bed.selects()["audio_side"].current_option == "Left"
    )
    bed.receive("H9", "V2")
    assert bed.numbers()["sensitivity"].native_value == 9
    bed.receive("H6", "V1")
    assert bed.numbers()["intensity"].native_value == 6
    bed.receive("FN", "JN", "NN", "V2", "I0", "H9", "H0", "T2", "T0", "N1I", "N0")
    assert "side" not in bed.selects()
    assert bed.selects()["audio_side"].available
    assert bed.values["ativita_infinite"] and not bed.switches()["automatic"].is_on
    assert bed.numbers()["sensitivity"].native_value == 9
    assert bed.numbers()["channel"].native_value == 1
    assert bed.numbers()["audio_power"].native_value == 2
    await bed.selects()["audio_timer"].async_select_option("99 min")
    bed.receive("NN")
    await bed.switches()["automatic"].async_turn_on()
    assert bed.sent() == [b"J99", b"N1"]
    bed.receive("IN", "TN", "HN", "DN", "CN", "@UN", "PN", "Y", "L10M")
    assert set(bed.numbers()) == {"program"}
    expected = {"audio_side", "audio_timer", "heat_timer"}
    if bed.profile != "kenko_patto_relax":
        expected.add("color")
    assert set(bed.selects()) == expected
    assert not bed.ctrl.supports_light_timer and not bed.ctrl.supports_massage_timer
    bed.receive("BN", "VN", "ON", "UN", "LN", "WM0", "KN", "WQ1", "Q20")
    assert not bed.numbers() and not bed.selects() and not switches["neck"].available
    assert not bed.ctrl.supports_lights and not bed.ctrl.supports_massage
    assert bed.values["ativita_light_prompt"]
    assert bed.ctrl.protocol_diagnostics["kenkobio"] == {
        "visible": False,
        "enabled": True,
        "minutes": 20,
    }
    with pytest.raises(HomeAssistantError):
        await switches["neck"].async_turn_on()
    assert not bed.sent()


async def test_point_labels_follow_app(bed):
    zones = ("neck", "lumbar", "thighs", "calves")
    drawn = {
        "ES1L1C1P1": dict(zip(zones, zones, strict=True)),
        "E$1L0C1P1": {"neck": "back", "thighs": "thighs", "calves": "calves"},
        "Es1L0C0P1": {"neck": "back", "calves": "legs"},
    }
    for report, places in drawn.items():
        bed.receive(report)
        labels = {spec.key: spec.translation_key for spec in bed.ctrl.controller_switch_specs}
        for prefix in ("ativita_", "ativita_audio_"):
            for point, place in places.items():
                if bed.profile in DRAWN_APPS:
                    point = place
                elif bed.profile not in ("sono_quality", "nippon_brasil"):
                    place = f"point_{zones.index(point) + 1}"
                else:
                    place = point
                assert labels[prefix + point] == prefix + place


@pytest.mark.parametrize("bed", DRAWN_APPS, indirect=True)
async def test_later_layout_report_retires_the_old_zone(bed):
    neck = bed.switches()["neck"]
    assert neck.available
    bed.receive("Es1L0C0P1")
    assert not neck.available and bed.switches()["back"].is_on
    with pytest.raises(HomeAssistantError):
        await neck.async_turn_off()
    assert not bed.sent()
    await bed.switches()["legs"].async_turn_off()
    assert bed.sent() == [b"Es1L0C0P0"]


async def test_light_feedback_and_manual_controls(bed):
    bed.receive("#P1", "WO1", "O13", "P45", "O0")
    runtime = bed.runtime
    lights = _light_entities_for(runtime.hass, runtime)
    timers = [
        s for s in _select_entities_for(runtime.hass, runtime) if s.translation_key == "light_timer"
    ]
    if bed.profile != "kenko_patto_relax":
        assert len(lights) == len(timers) == 1
        lights[0].async_write_ha_state = Mock()
        lights[0]._handle_controller_state_update(bed.values)
        assert lights[0].is_on and bed.selects()["color"].current_option == "F4"
        assert timers[0].current_option == "45 min"
        await bed.selects()["color"].async_select_option("Blue")
        await timers[0].async_select_option("20 min")
        assert bed.sent() == [b"O5", b"P20"]
        return

    assert not lights and not timers and "color" not in bed.selects()
    assert not bed.ctrl.supports_lights and not bed.ctrl.light_timer_options
    power = bed.binary_sensors()["light"]
    sensors = bed.sensors()
    assert power.is_on
    assert sensors["color"].native_value == "F4"
    assert sensors["light_timer"].native_value == "45 min"
    for change in (bed.ctrl.lights_on, bed.ctrl.lights_off):
        with pytest.raises(NotImplementedError):
            await change()
    with pytest.raises(HomeAssistantError):
        await bed.ctrl.set_light_timer("20 min")
    assert not bed.sent()
    bed.receive("PN")
    await bed.buttons()["despertar"].async_press()
    assert bed.sent() == b"WB1 WL0 WO1 WU0 N0 B10 D1 C5 O5".split()
    bed.receive("WO0", "O5", "P5")
    assert not power.is_on
    assert sensors["color"].native_value == "Blue"
    assert sensors["light_timer"].native_value == "5 min"


@pytest.mark.parametrize("bed", ["kenko_patto_relax"], indirect=True)
async def test_read_only_light_reports_belong_to_one_subscription(bed):
    power = bed.binary_sensors()["light"]
    sensors = bed.sensors()
    bed.receive("ON", "PN", "O0")
    assert sensors["color"].native_value is sensors["light_timer"].native_value is None
    bed.receive("WO0", "O5", "P5")
    assert power.is_on is False
    assert sensors["color"].native_value == "Blue"
    assert sensors["light_timer"].native_value == "5 min"
    await bed.ctrl.stop_notify()
    assert power.is_on is None
    assert sensors["color"].native_value is sensors["light_timer"].native_value is None
    await bed.ctrl.start_notify()
    bed.receive("WO1", "O7", "P25")  # Old subscription.
    notify = bed.client.start_notify.await_args.args[1]
    notify(bed.endpoint, bytearray(b"O3"))
    assert sensors["color"].native_value == "Green"
    assert power.is_on is None and sensors["light_timer"].native_value is None
    notify(bed.endpoint, bytearray(b"WO1"))
    assert power.is_on and sensors["light_timer"].native_value is None
    notify(bed.endpoint, bytearray(b"P20"))
    assert sensors["light_timer"].native_value == "20 min"


async def test_live_program_limit_and_echo_suppression(bed):
    number = bed.numbers()["program"]
    number.async_write_ha_state = Mock()
    for suffix, limit in (("", 20), ("X", 50), ("Y", 65000), ("", 20)):
        bed.receive("B0" + suffix)
        number._handle_controller_state_update(bed.values)
        assert number.native_max_value == limit and number.native_value == 1
        await number.async_set_native_value(limit)
        with pytest.raises(HomeAssistantError):
            await number.async_set_native_value(limit + 1)
        assert bed.sent() == [f"B{limit}".encode()]
    bed.receive("D6", "D0")
    level = bed.numbers()["massage_power"]
    assert level.native_value == 6
    await level.async_set_native_value(6)
    assert not bed.sent()
    bed.receive("D6")
    await level.async_set_native_value(7)
    assert bed.sent() == [b"D7"]


async def test_number_reacts_to_availability_without_a_level_report(bed):
    bed.receive("V1", "H6")
    level = bed.numbers()["intensity"]
    level.async_write_ha_state = Mock()
    for mode, visible in (("V2", False), ("V1", True)):
        bed.receive(mode)
        level._handle_controller_state_update({"ativita_controls": bed.values["ativita_controls"]})
        assert level.available is visible
        level.async_write_ha_state.assert_called_once()
        level.async_write_ha_state.reset_mock()
        level._handle_controller_state_update({"unrelated": 1})
        level.async_write_ha_state.assert_not_called()


async def test_card_visibility_and_independent_detail_gates(bed):
    assert not bed.buttons()
    bed.receive("#P1", "NN", "DN", "LN", "ON", "UN", "D6")
    card = bed.buttons()["dormir_bem"]
    await card.async_press()
    assert bed.sent() == b"WB1 B1 D1 C15 L8 O2 P15".split()
    await card.async_press()
    assert bed.sent() == b"WB0 WL0 WU0 WO0".split()
    bed.receive("#PN")
    assert not card.available
    with pytest.raises(HomeAssistantError):
        await card.async_press()
    assert not bed.sent()


@pytest.mark.parametrize("bed", INDEPENDENT_MODE_APPS, indirect=True)
async def test_hidden_home_tiles_leave_routine_program_and_color_available(bed):
    program, color = bed.numbers()["program"], bed.selects()["color"]
    bed.receive("#P1", "BN", "LN", "ON", "UN", "NN", "DN", "Y", "PN")
    with pytest.raises(HomeAssistantError):
        await program.async_set_native_value(1)
    with pytest.raises(HomeAssistantError):
        await color.async_select_option("Yellow")
    await bed.buttons()["dormir_bem"].async_press()
    assert bed.sent() == b"WB1 B1 C15 O2".split()


async def test_cancelled_routine_does_not_continue_or_latch(bed):
    bed.receive("#P1")
    card = bed.buttons()["meditacao"]
    bed.client.write_gatt_char.side_effect = lambda *_a, **_kw: bed.coord.cancel_command.set()
    await card.async_press()
    assert bed.sent() == [b"WB1"]
    bed.coord.cancel_command.clear()
    bed.client.write_gatt_char.side_effect = None
    await card.async_press()
    assert bed.sent() == b"WB1 WL1 WO0 WU0 N1 B1 D1 C20 L1".split()


async def test_withdrawn_routine_stays_clear_after_final_write(bed):
    bed.receive("#P1")
    card = bed.buttons()["dormir_bem"]

    def withdraw(_endpoint, frame, **_kwargs):
        if frame == b"P15":
            bed.receive("#PN", "#P1")

    bed.client.write_gatt_char.side_effect = withdraw
    await card.async_press()
    assert bed.values["ativita_routine"] is None
    first = bed.sent()
    bed.client.write_gatt_char.side_effect = None
    await card.async_press()
    assert bed.sent() == first
    assert bed.values["ativita_routine"] == "Dormir bem"


async def test_late_layout_reports_invalidate_pending_edits(bed):
    bed.receive("V2", "B1X", "L2H")
    for report, edit in (
        ("V1", bed.numbers()["sensitivity"].async_set_native_value(5)),
        ("B1", bed.numbers()["program"].async_set_native_value(50)),
        ("L15M", bed.selects()["quantum_timer"].async_select_option("2 h")),
    ):
        with (
            patch.object(asyncio, "sleep", side_effect=lambda _, r=report: bed.receive(r)),
            pytest.raises(HomeAssistantError),
        ):
            await edit
    assert not bed.sent()


async def test_conditional_heat_and_audio_settings(bed):
    heat, channel, timer = (30, 2, 15) if bed.profile == "sono_quality" else (90, 4, 99)
    bed.receive("#P1", "WU1", "WV1", f"U{heat}", f"I{channel}", "H8", f"J{timer}")
    if bed.profile not in ("ativita", "sono_quality"):
        assert set(bed.buttons()) == {"dormir_bem", "despertar", "meditacao", "anti_stress", "free"}
        assert not bed.ctrl.controller_button_available("ativita_current")
        await bed.buttons()["free"].async_press()
        assert bed.sent() == b"WB0 WL0 WU0 WO0".split()
        return
    card = bed.buttons()["current"]
    await card.async_press()
    assert bed.sent() == f"WB0 WL0 WO0 WU1 WV1 U{heat} I{channel} H8 J{timer}".encode().split()
    await bed.buttons()["free"].async_press()
    bed.sent()
    bed.receive("UN", "JN", "HN")
    await card.async_press()
    assert bed.sent() == f"WB0 WL0 WO0 WV1 U{heat} I{channel}".encode().split()


async def test_alarm_days_recheck_after_first_write_and_time_validation(bed):
    bed.receive("G0730", "RSI1", "RDO1", "RRE0", "WG1")
    assert bed.values["ativita_alarm_time"] == "07:30"
    switches = bed.switches()
    assert switches["alarm_monday"].is_on and switches["alarm"].is_on
    await switches["alarm_monday"].async_turn_off()
    assert bed.sent() == [b"RSI0", b"RRE1"]

    def reset(*args, **kwargs):
        if args[1] == b"RTE1":
            bed.receive("GN")

    bed.client.write_gatt_char.side_effect = reset
    await switches["alarm_tuesday"].async_turn_on()
    assert bed.sent() == [b"RTE1", b"RRE0"]
    assert not switches["alarm_sunday"].is_on and bed.values["ativita_alarm_time"] is None
    with pytest.raises(HomeAssistantError):
        await switches["alarm"].async_turn_on()
    assert not bed.sent()
    bed.receive("G0710")
    await switches["alarm"].async_turn_on()
    enable, clock = bed.sent()
    assert enable == b"G0710WG1" and clock.startswith(b"WT")
    await switches["alarm"].async_turn_off()
    assert bed.sent() == [b"WG0"]


@pytest.mark.parametrize(("report", "enabled"), [("G0800", False), ("RDO1", True)])
async def test_alarm_repeat_uses_reports_during_second_write_delay(bed, report, enabled):
    bed.receive("G0730", "RSI1")

    async def on_delay(_delay):
        if bed.client.write_gatt_char.await_count == 1:
            bed.receive(report)

    with patch.object(asyncio, "sleep", on_delay):
        if enabled:
            await bed.switches()["alarm_monday"].async_turn_off()
        else:
            await bed.switches()["alarm_tuesday"].async_turn_on()
    assert bed.sent() == ([b"RSI0", b"RRE1"] if enabled else [b"RTE1", b"RRE0"])


async def test_rename_gate_length_low_bytes_and_capture(bed, hass, caplog):
    with pytest.raises(HomeAssistantError):
        await bed.ctrl.rename_device("Secret")
    bed.receive("&RNSecret")
    for name in ("", "a" * 12 + "🛏"):
        with pytest.raises(HomeAssistantError):
            await bed.ctrl.rename_device(name)
    await bed.ctrl.rename_device("Secretá")
    assert bed.sent() == [b"&RNSecret\xe1\r"]
    trace = bed.coord.record_command_trace.call_args.kwargs["payload"]
    assert trace["redacted"] and "Secret" not in str(trace)
    capture = BLEDiagnosticRunner(hass, bed.coord.address)
    await capture._handle_notification(wire.CHARACTERISTIC, b"&RNSecret")
    assert capture._notifications[-1].data_hex == REDACTED
    assert not any(capture._notification_payloads[wire.CHARACTERISTIC][-1])
    assert "Secret" not in caplog.text


async def test_stale_callback_and_delayed_write_do_not_cross_subscriptions(bed, monkeypatch):
    async def reconnect(delay):
        monkeypatch.setattr(asyncio, "sleep", AsyncMock())
        await bed.ctrl.stop_notify()
        await bed.ctrl.start_notify()

    monkeypatch.setattr(asyncio, "sleep", reconnect)
    with pytest.raises(BedNotConnectedError):
        await bed.switches()["audiovibe"].async_turn_on()
    bed.receive("MECC1CB0PC0PB0", "#P1", "&RN")
    assert len(bed.ctrl.motor_control_specs) == 2
    assert not bed.buttons() and not bed.ctrl.supports_device_rename
    assert len(bed.sent()) == 2
    await bed.ctrl.stop_notify()
    bed.endpoint.properties = ["write", "notify"]
    with pytest.raises(BedNotConnectedError):
        await bed.ctrl.start_notify()
    assert not bed.sent()


@pytest.fixture(params=APPS)
async def live(hass, monkeypatch, mock_bleak_client, mock_coordinator_connected, request):
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
    from custom_components.adjustable_bed.services import async_register_services

    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
            const.CONF_BED_TYPE: request.param,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_HAS_MASSAGE: True,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    endpoint = SimpleNamespace(
        uuid=wire.CHARACTERISTIC,
        handle=5,
        descriptors=[],
        description="Test control",
        properties=["write-without-response", "notify"],
    )
    service = SimpleNamespace(uuid=wire.SERVICE, characteristics=[endpoint])
    mock_bleak_client.services.__iter__ = lambda _: iter([service])
    mock_bleak_client.start_notify = AsyncMock()
    mock_bleak_client.stop_notify = AsyncMock()
    writes = mock_bleak_client.write_gatt_char = AsyncMock()
    sleep = asyncio.sleep

    async def fast(delay):
        await sleep(0 if 0.0 < delay <= 0.8 else delay)

    monkeypatch.setattr(asyncio, "sleep", fast)
    monkeypatch.setattr(f"{CONTROLLER}.FIRST_REPORT_SECONDS", 0)
    await async_register_services(hass)
    if request.param == "ativita_lite":

        async def answer(_char, frame, **_kwargs):
            if frame == b"Z1":
                for report in LITE_STATUS:
                    mock_bleak_client.start_notify.await_args.args[1](
                        endpoint, bytearray(report.encode())
                    )

        writes.side_effect = answer
    try:
        assert await coordinator.async_connect()
        notify = mock_bleak_client.start_notify.await_args.args[1]
        notify(endpoint, bytearray(b"&RN"))
        notify(endpoint, bytearray(b"MCC0CB0PC0PB0"))
        notify(endpoint, bytearray(b"MECC0CB0PC0PB0"))
        notify(endpoint, bytearray(b"#P1"))
        controller = coordinator.controller
        assert isinstance(controller, AtivitaController)
        left = next(
            (spec for spec in controller.motor_control_specs if spec.key == "left_head"),
            controller.motor_control_specs[0],
        )
        cover = AdjustableBedCover(coordinator, _build_cover_description(left))
        cover.hass = hass
        monkeypatch.setattr(cover, "async_write_ha_state", Mock())
        buttons = controller.controller_button_specs
        card = ControllerActionButton(coordinator, buttons[0]) if buttons else None
        writes.reset_mock()
        with patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(coordinator, const.SIDE_BOTH)], []),
        ):
            yield SimpleNamespace(
                coordinator=coordinator,
                cover=cover,
                card=card,
                client=mock_bleak_client,
                writes=writes,
                sent=lambda: [w.args[1] for w in writes.await_args_list],
                receive=lambda data: notify(endpoint, bytearray(data)),
            )
    finally:
        await coordinator.async_disconnect()


async def test_left_cover_stop_during_primary_hold(live):
    coordinator, cover, writes = live.coordinator, live.cover, live.writes
    started = asyncio.Event()
    writes.side_effect = lambda *_args, **_kwargs: started.set()
    hold = asyncio.create_task(
        coordinator.async_execute_controller_command(
            lambda c: c.hold_control("head_up", 3000),
            resource="motor:head",
        )
    )
    await asyncio.wait_for(started.wait(), timeout=1)
    await cover.async_stop_cover()
    await hold
    assert [w.args[1] for w in writes.await_args_list] == [
        b"MCC1CB0PC0PB0",
        b"MCC0CB0PC0PB0",
        b"MECC0CB0PC0PB0",
    ]


async def test_shared_actions_on_live_coordinator(hass, live):
    for name, fields in [
        ("rename", {"name": "Cama"}),
        ("sync_clock", {}),
        ("hold_control", {"control": "left_head_down", "duration": 0.2}),
        ("set_alarm", {"enabled": True, "time": "06:05:00", "weekdays": ["wednesday"]}),
        ("set_alarm", {"enabled": False}),
    ]:
        await hass.services.async_call(
            const.DOMAIN, name, {"device_id": "bed", **fields}, blocking=True
        )
    frames = live.sent()
    assert frames[0] == b"&RNCama\r" and frames[1].startswith(b"WT")
    assert frames[2:5] == [b"MECC0CB1PC0PB0", b"MECC0CB0PC0PB0", b"G0605"]
    assert frames[6:12] == b"RSI0 RRE0 RTE0 RRE0 RQA1 RRE1".split()
    assert frames[-3] == b"G0605WG1" and frames[-2].startswith(b"WT") and frames[-1] == b"WG0"
    for report in (b"WG0", b"WG1"):
        live.receive(report)
        live.writes.reset_mock()
        await hass.services.async_call(
            const.DOMAIN,
            "set_alarm",
            {"device_id": "bed", "enabled": False, "time": "00:00:00"},
            blocking=True,
        )
        *edit, clock = live.sent()
        assert edit == [b"WG0", b"G0000"] and clock.startswith(b"WT")


async def test_idle_layout_can_reconnect_but_cannot_authorize_a_new_link(hass, live, monkeypatch):
    monkeypatch.setattr(f"{CONTROLLER}.RECONNECT_GRACE_SECONDS", 0)
    assert await live.coordinator.async_disconnect(reason="idle_timeout")
    assert live.cover.available and live.card.available
    assert "left_head_down" in live.coordinator.capability_controller.held_control_options
    live.client.is_connected = True
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            const.DOMAIN,
            "timed_move",
            {"device_id": "bed", "motor": "left_head", "direction": "down", "duration_ms": 100},
            blocking=True,
        )
    assert live.client.start_notify.await_count == 2
    assert not live.cover.available and not live.card.available
    assert [frame[:2] for frame in live.sent()] == [b"WT", b"Z1"]


@pytest.mark.parametrize("delayed", [True, False])
async def test_reconnect_requires_primary_mask_for_left_motion(hass, live, monkeypatch, delayed):
    after_connect = AtivitaController.async_after_connect

    async def finish(controller, session):
        endpoint, notify = live.client.start_notify.await_args.args
        for frame in (b"&RN", b"#P1", b"MECC0CB0PC0PB0"):
            notify(endpoint, bytearray(frame))
        if delayed:
            asyncio.get_running_loop().call_soon(notify, endpoint, bytearray(b"MN"))
        await after_connect(controller, session)
        assert ("M" in controller.status.hidden) is delayed
        assert not controller.held_control_options

    if not delayed:
        monkeypatch.setattr(f"{CONTROLLER}.RECONNECT_GRACE_SECONDS", 0)
    monkeypatch.setattr(AtivitaController, "async_after_connect", finish)
    assert await live.coordinator.async_disconnect(reason="idle_timeout")
    live.client.is_connected = True
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            const.DOMAIN,
            "timed_move",
            {"device_id": "bed", "motor": "left_head", "direction": "down", "duration_ms": 100},
            blocking=True,
        )
    assert [frame[:2] for frame in live.sent()] == [b"WT", b"Z1"]


async def test_stop_all_remembers_left_bank_before_reconnect_reports(bed):
    await bed.ctrl.stop_all()
    assert bed.sent() == [b"MCC0CB0PC0PB0"]
    bed.receive("MCC0CB0PC0PB0", "MECC0CB0PC0PB0")
    await bed.ctrl.stop_notify()
    await bed.ctrl.start_notify()
    assert [frame[:2] for frame in bed.sent()] == [b"WT", b"Z1"]
    with pytest.raises(HomeAssistantError):
        await bed.ctrl.hold_control("left_head_down", 100)
    await bed.ctrl.stop_all()
    assert bed.sent() == [b"MCC0CB0PC0PB0", b"MECC0CB0PC0PB0"]


async def test_left_only_report_still_needs_primary_mask_on_reconnect(bed):
    bed.receive("MECC0CB0PC0PB0")
    assert "left_head_down" not in bed.ctrl.held_control_options
    await bed.ctrl.stop_notify()
    await bed.ctrl.start_notify()
    notify = bed.client.start_notify.await_args.args[1]
    notify(bed.endpoint, bytearray(b"MECC0CB0PC0PB0"))
    with pytest.raises(HomeAssistantError):
        await bed.ctrl.hold_control("left_head_down", 100)
    await bed.ctrl.stop_all()
    assert bed.sent()[2:] == [b"MCC0CB0PC0PB0", b"MECC0CB0PC0PB0"]
    notify(bed.endpoint, bytearray(b"MCC0CB0PC0PB0"))
    await bed.ctrl.hold_control("left_head_down", 100)
    assert bed.sent() == [b"MECC0CB1PC0PB0", b"MECC0CB0PC0PB0"]


async def test_failed_write_still_clears_and_requires_a_new_session(bed):
    bed.client.write_gatt_char.side_effect = [TimeoutError, None]
    with pytest.raises(TimeoutError):
        await bed.ctrl.move_legs_down()
    assert bed.sent() == [b"MCC0CB0PC0PB1", b"MCC0CB0PC0PB0"]
    assert bed.ctrl.requires_connection_reset
    bed.receive("MECC0CB0PC0PB0")
    bed.client.write_gatt_char.side_effect = [TimeoutError, None]
    with pytest.raises(TimeoutError):
        await bed.ctrl.stop_all()
    assert bed.sent() == [b"MCC0CB0PC0PB0", b"MECC0CB0PC0PB0"]
    await bed.ctrl.stop_notify()
    assert not bed.ctrl.requires_connection_reset


@pytest.mark.parametrize("command", ["left", "routine"])
async def test_idle_command_waits_for_fresh_layout_after_z1(live, monkeypatch, command):
    after_connect = AtivitaController.async_after_connect

    async def finish(controller, session):
        assert live.sent()[-1] == b"Z1"
        endpoint, notify = live.client.start_notify.await_args.args
        for frame in (b"&RN", b"#P1", b"MECC0CB0PC0PB0", b"MCC0CB0PC0PB0"):
            asyncio.get_running_loop().call_soon(notify, endpoint, bytearray(frame))
        await after_connect(controller, session)
        assert controller.status.packages and "left_head_up" in controller.held_control_options

    monkeypatch.setattr(AtivitaController, "async_after_connect", finish)
    assert await live.coordinator.async_disconnect(reason="idle_timeout")
    live.client.is_connected = True
    if command == "left":
        await live.cover.async_open_cover()
        assert live.sent()[2:] == [b"MECC1CB0PC0PB0", b"MECC0CB0PC0PB0"]
    else:
        await live.card.async_press()
        assert live.sent()[2:] == b"WB1 WL1 WO1 WU0 N1 B1 D1 C15 L8 O2 P15".split()


async def test_report_before_and_after_point_submission(bed, monkeypatch):
    switches = bed.switches()
    bed.receive("ES1L1C1P1")

    async def duplicate(_delay):
        bed.receive("ES1L1C1P1")

    with monkeypatch.context() as patcher:
        patcher.setattr(asyncio, "sleep", duplicate)
        await switches["neck"].async_turn_off()
    assert not switches["neck"].is_on
    await switches["lumbar"].async_turn_off()
    assert bed.sent() == [b"ES0L1C1P1", b"ES0L0C1P1"]

    bed.client.write_gatt_char.side_effect = lambda *_args, **_kw: bed.receive("ES1L0C0P0")
    await switches["thighs"].async_turn_off()
    assert switches["neck"].is_on and not switches["calves"].is_on


async def test_preempted_point_write_settles_mask_and_display_together(bed):
    from custom_components.adjustable_bed.command_scheduler import (
        _CURRENT_COMMAND_CONTEXT,
        CommandContext,
        CommandKind,
    )

    bed.receive("ES1L1C1P1")
    switches = bed.switches()
    started, finish = asyncio.Event(), asyncio.Event()

    async def write(*args, **kwargs):
        started.set()
        await finish.wait()

    bed.client.write_gatt_char.side_effect = write
    context = CommandContext(
        object(),
        bed.coord.cancel_command,
        0,
        "edit",
        CommandKind.COMMAND,
        None,
        frozenset({"configuration"}),
    )
    with _CURRENT_COMMAND_CONTEXT.set(context):
        edit = asyncio.create_task(switches["audio_neck"].async_turn_off())
        await asyncio.wait_for(started.wait(), 1)
        edit.cancel()
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await edit
    assert not switches["audio_neck"].is_on and switches["neck"].is_on
    await switches["audio_lumbar"].async_turn_off()
    assert bed.sent() == [b"ES0L1C1P1", b"ES0L0C1P1"]


@pytest.mark.parametrize("late_report", ["WG0", "WG1"])
async def test_inactive_time_edit_disables_despite_late_feedback(bed, monkeypatch, late_report):
    bed.receive("G0730", "WG0")
    await bed.switches()["alarm"].async_turn_on()
    assert bed.sent()[0] == b"G0730WG1"

    async def change(_delay):
        monkeypatch.setattr(asyncio, "sleep", AsyncMock())
        bed.receive(late_report)

    monkeypatch.setattr(asyncio, "sleep", change)
    await bed.ctrl.configure_alarm(
        AlarmRequest(
            enabled=False,
            hour=6,
            minute=5,
            time_provided=True,
            reference_time=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )
    off, edit, clock = bed.sent()
    assert (off, edit) == (b"WG0", b"G0605") and clock.startswith(b"WT")


SETTLED_APPS = [*DRAWN_APPS, "trinomio"]


@pytest.mark.parametrize("bed", [*SETTLED_APPS, "ativita_lite"], indirect=True)
async def test_running_motor_stops_before_another_direction(bed):
    stop = b"MCC0CB0PC0PB0"
    bed.receive("MCC1CB0PC0PB0")
    await bed.ctrl.hold_control("head_down", 200)
    assert bed.sent() == [stop, b"MCC0CB1PC0PB0", stop]
    # The bed never reported that stop, and the next start still starts.
    await bed.ctrl.hold_control("head_up", 200)
    assert bed.sent() == [b"MCC1CB0PC0PB0", stop]
    # The same direction toggles off, as a second tap in the app does.
    bed.receive("MCC1CB0PC0PB0")
    await bed.ctrl.hold_control("head_up", 200)
    assert bed.sent() == [stop]
    bed.receive("MCC0CB0PC0PB0")
    await bed.ctrl.move_head_up()
    assert bed.sent() == [b"MCC1CB0PC0PB0", stop]


@pytest.mark.parametrize("bed", SETTLED_APPS, indirect=True)
async def test_direction_reported_while_a_start_waits_is_stopped_first(bed, monkeypatch):
    stop = b"MCC0CB0PC0PB0"
    reports = ["MCC0CB1PC0PB0"]

    async def delay(_seconds):
        if reports:
            bed.receive(reports.pop())

    monkeypatch.setattr(asyncio, "sleep", delay)
    await bed.ctrl.hold_control("head_up", 200)
    assert bed.sent() == [stop, b"MCC1CB0PC0PB0", stop]


@pytest.mark.parametrize("bed", SETTLED_APPS, indirect=True)
@pytest.mark.parametrize("failures", [1, 2])
async def test_failed_stop_is_retried_and_then_ends_the_link(bed, failures):
    stop = b"MCC0CB0PC0PB0"
    left = [TimeoutError] * failures
    bed.coord.async_disconnect = AsyncMock()

    def write(_endpoint, frame, **_kwargs):
        if frame == stop and left:
            raise left.pop()

    bed.client.write_gatt_char.side_effect = write
    if failures == 1:
        await bed.ctrl.hold_control("head_up", 100)
        assert not bed.ctrl.owes_stop
        bed.coord.async_disconnect.assert_not_awaited()
    else:
        with pytest.raises(TimeoutError):
            await bed.ctrl.hold_control("head_up", 100)
        assert bed.ctrl.owes_stop and bed.ctrl.requests_connection_recovery
        bed.coord.async_disconnect.assert_awaited_once()
    assert bed.sent() == [b"MCC1CB0PC0PB0", stop, stop]


@pytest.mark.parametrize("bed", ["ativita"], indirect=True)
@pytest.mark.parametrize("bank", ["M", "ME"])
async def test_stop_retries_for_motion_reported_by_the_bed(bed, bank):
    bed.receive(f"{bank}CC1CB0PC0PB0")
    stop = f"{bank}CC0CB0PC0PB0".encode()
    attempts = 0

    def write(_endpoint, frame, **_kwargs):
        nonlocal attempts
        if frame == stop:
            attempts += 1
            if attempts == 1:
                raise TimeoutError

    bed.client.write_gatt_char.side_effect = write
    await bed.ctrl.stop_all()

    assert attempts == 2
    assert not bed.ctrl.owes_stop


@pytest.mark.parametrize("live", [*SETTLED_APPS, "ativita_lite"], indirect=True)
async def test_next_link_sends_the_stop_a_lost_link_could_not(live, monkeypatch):
    monkeypatch.setattr(coordinator_connection, "_AUTO_RECONNECT_DELAY_SECONDS", 0)
    coordinator = live.coordinator
    if coordinator.bed_type == "ativita_lite":
        live.receive(b"MCC0CB0PCNPBN")
    hold = asyncio.create_task(
        coordinator.async_execute_controller_command(lambda c: c.hold_control("head_up", 50))
    )
    async with asyncio.timeout(2):
        while not live.sent():
            await asyncio.sleep(0)
    live.client.is_connected = False
    coordinator._on_disconnect(live.client)
    assert coordinator.capability_controller.requests_connection_recovery
    live.client.is_connected = True
    with pytest.raises(HomeAssistantError):
        await hold
    async with asyncio.timeout(2):
        while coordinator.capability_controller.owes_stop:
            await asyncio.sleep(0)
    start, stop = live.sent()[:2]
    assert (start, stop) == (
        (b"MCC1CB0PCNPBN", b"MCC0CB0PCNPBN")
        if coordinator.bed_type == "ativita_lite"
        else (b"MCC1CB0PC0PB0", b"MCC0CB0PC0PB0")
    )


@pytest.mark.parametrize("live", ["haiflex"], indirect=True)
async def test_refused_stop_reaches_the_next_link_without_a_disconnect_callback(live, monkeypatch):
    monkeypatch.setattr(coordinator_connection, "_AUTO_RECONNECT_DELAY_SECONDS", 0)
    coordinator, stop = live.coordinator, b"MCC0CB0PC0PB0"
    left = [TimeoutError] * 2

    async def write(_endpoint, frame, **_kwargs):
        if frame == stop and left:
            raise left.pop()

    live.writes.side_effect = write

    async def disconnect():  # This backend never reports the end of the link.
        live.client.is_connected = False

    live.client.disconnect = AsyncMock(side_effect=disconnect)
    connects = live.client.start_notify.await_count
    with pytest.raises(HomeAssistantError):
        await coordinator.async_execute_controller_command(lambda c: c.hold_control("head_up", 50))
    live.client.is_connected = True
    async with asyncio.timeout(2):
        while coordinator.capability_controller.owes_stop:
            await asyncio.sleep(0)
    assert live.client.start_notify.await_count == connects + 1
    assert live.sent()[:4] == [b"MCC1CB0PC0PB0", stop, stop, stop]


@pytest.mark.parametrize("bed", [*SETTLED_APPS, "sleep_az"], indirect=True)
async def test_first_layout_arrives_before_entities_are_built(bed, monkeypatch):
    monkeypatch.setattr(f"{CONTROLLER}.QUIET_SECONDS", 0.02)
    bed.coord.cache_capability_controller = Mock()
    loop = asyncio.get_running_loop()
    loop.call_later(0.01, bed.receive, "BN")
    loop.call_later(0.02, bed.receive, "B1", "Es1L0C0P1")
    await bed.ctrl.async_after_connect(Mock())
    labels = {spec.translation_key for spec in bed.ctrl.controller_switch_specs}
    assert {"ativita_back", "ativita_legs"} <= labels
    assert not labels & {"ativita_neck", "ativita_calves"}


@pytest.mark.parametrize("bed", ["sleep_az"], indirect=True)
async def test_sleep_az_offers_massage_alarm_and_routines_only(bed):
    ctrl = bed.ctrl
    bed.receive(
        "MCC0CB0PC0PB0",
        "MECC0CB0PC0PB0",
        "V2",
        "H5",
        "T5",
        "O3",
        "P20",
        "WO1",
        "L2H",
        "U20",
        "@U2",
        "#P1",
        "RSI1",
        "WG1",
    )
    assert not ctrl.supports_motor_control and not ctrl.supports_stop_all
    assert not ctrl.motor_control_specs and not ctrl.held_control_options
    assert not ctrl.supports_lights and not ctrl.supports_light_timer
    for command in (ctrl.stop_all, ctrl.move_head_stop, ctrl.lights_on):
        with pytest.raises(NotImplementedError):
            await command()
    assert set(bed.numbers()) == {"program", "massage_power"}
    assert set(bed.selects()) == {"side"}
    switches = bed.switches()
    assert {"massage", "automatic", "neck", "lumbar", "thighs", "calves", "alarm"} < set(switches)
    assert not {"audiovibe", "heat", "quantica", "audio_neck"} & set(switches)
    assert set(bed.sensors()) == {"alarm_time", "routine"}
    assert bed_traits("sleep_az").kind is DeviceKind.MATTRESS
    # The bed reports Portuguese day codes and the app sends English ones.
    assert switches["alarm_monday"].is_on
    days = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    for day, code in zip(days, b"MO TU WE TH FR SA SU".split(), strict=True):
        await switches["alarm_" + day].async_turn_on()
        assert bed.sent() == [b"R" + code + b"1", b"RRE1"]
    # The sections it hides still take part in its routines.
    for routine, frames in {
        "dormir_bem": b"WB1 WL1 WO1 WU0 N1 B1 D1 C15 L8 O2 P15",
        "despertar": b"WB1 WL0 WO1 WU0 N0 B10 D1 C5 O5 P5",
        "meditacao": b"WB1 WL1 WO0 WU0 N1 B1 D1 C20 L1",
        "anti_stress": b"WB1 WL1 WO1 WU0 N1 B1 D5 C20 L1 O3 P20",
        "free": b"WB0 WL0 WU0 WO0",
    }.items():
        await bed.buttons()[routine].async_press()
        assert bed.sent() == frames.split()


@pytest.mark.parametrize("bed", ["trinomio"], indirect=True)
async def test_trinomio_uses_quantica_in_routines_only(bed):
    bed.receive("L2H", "WL1", "#P1", "V2")
    assert "quantica" not in bed.switches() and "quantum_timer" not in bed.selects()
    assert {"massage", "audiovibe", "heat", "automatic"} < set(bed.switches())
    assert {"side", "color", "heat_side", "audio_timer", "heat_timer"} < set(bed.selects())
    assert bed.ctrl.supports_lights and len(bed.ctrl.motor_control_specs) == 2
    await bed.buttons()["dormir_bem"].async_press()
    assert bed.sent() == b"WB1 WL1 WO1 WU0 N1 B1 D1 C15 L8 O2 P15".split()


async def _reconnect(bed, *status):
    """Start another subscription that answers Z1 with ``status``."""

    def write(endpoint, frame, **_kwargs):
        if frame == b"Z1":
            notify = bed.client.start_notify.await_args.args[1]
            for report in status:
                notify(endpoint, bytearray(report.encode()))

    await bed.ctrl.stop_notify()
    bed.client.write_gatt_char.side_effect = write
    await bed.ctrl.start_notify()
    bed.client.write_gatt_char.side_effect = None
    notify = bed.client.start_notify.await_args.args[1]
    return lambda *reports: [notify(bed.endpoint, bytearray(report.encode())) for report in reports]


@pytest.mark.parametrize("bed", ["ativita_lite"], indirect=True)
async def test_lite_shows_only_what_its_board_reported(bed):
    ctrl = bed.ctrl
    assert ctrl.controller_entity_discovery_complete
    receive = await _reconnect(bed, "ZB")
    assert [frame[:2] for frame in bed.sent()] == [b"Z1", b"WT"]
    assert not bed.switches() and not bed.numbers() and not bed.selects() and not bed.sensors()
    assert not ctrl.motor_control_specs and ctrl.alarm_capability is None
    receive("M0")
    assert not ctrl.held_control_options  # A page without arrows.
    receive("MCC1CB0PCNPBN", "M0")
    assert ctrl.held_control_options == ("head_up", "head_down")
    assert bed.values["ativita_movement"] == "Head up"
    receive("B7", "NN", "FN", "V1", "J15", "Es1L0C0P1", "L4", "O1", "U15")
    assert set(bed.switches()) == {
        "massage",
        "back",
        "legs",
        "audiovibe",
        "audio_back",
        "audio_legs",
        "heat",
        "quantica",
    }
    assert set(bed.selects()) == {"audio_timer", "quantum_timer", "color", "heat_timer"}
    receive("N1", "F2", "C15", "D3", "H4", "I2", "P15", "YN", "JN")
    assert "automatic" in bed.switches() and {"side", "audio_side"} <= set(bed.selects())
    assert not {"quantum_timer", "audio_timer"} & set(bed.selects())
    receive("L3")  # Any hours report brings the timer back.
    assert bed.selects()["quantum_timer"].current_option == "3 h"
    receive("Y9")
    assert bed.selects()["quantum_timer"].current_option == "9 h"
    # The board marks the end of its status, so gone rows can be retired.
    assert ctrl.controller_entity_discovery_complete


@pytest.mark.parametrize("bed", ["ativita_lite"], indirect=True)
async def test_lite_clock_does_not_wait_forever_for_the_status(bed, monkeypatch):
    monkeypatch.setitem(app.PROFILES, "ativita_lite", replace(bed.ctrl.profile, status_wait=0))
    bed.ctrl.profile = app.PROFILES["ativita_lite"]
    await _reconnect(bed)
    assert [frame[:2] for frame in bed.sent()] == [b"Z1", b"WT"]
    assert not bed.ctrl.controller_entity_discovery_complete and not bed.switches()


@pytest.mark.parametrize("bed", ["ativita_lite"], indirect=True)
async def test_lite_moves_head_and_legs_together(bed):
    frames = {
        "head_legs_up": b"MCC1CB0PC1PB0",
        "head_legs_down": b"MCC0CB1PC0PB1",
        "head_up_legs_down": b"MCC1CB0PC0PB1",
        "head_down_legs_up": b"MCC0CB1PC1PB0",
    }
    stop = b"MCC0CB0PC0PB0"
    for control, frame in frames.items():
        await bed.ctrl.hold_control(control, 200)
        assert bed.sent() == [frame, stop]
    together = {spec.key: spec for spec in bed.ctrl.motor_control_specs}["head_legs"]
    await together.open_fn(bed.ctrl)
    await together.close_fn(bed.ctrl)
    await together.stop_fn(bed.ctrl)
    assert bed.sent() == [b"MCC1CB0PC1PB0", stop, b"MCC0CB1PC0PB1", stop, stop]
    bed.receive("MCC1CB0PC0PB1")
    assert bed.values["ativita_movement"] == "Head up, legs down"
    await bed.ctrl.hold_control("head_up", 100)
    assert bed.sent() == [stop, b"MCC1CB0PC0PB0", stop]


@pytest.mark.parametrize("bed", ["ativita_lite"], indirect=True)
async def test_lite_motion_keeps_the_directions_its_board_lacks(bed):
    bed.receive("MCC0CB0PCNPB0")
    assert set(bed.ctrl.held_control_options) == {
        "head_up",
        "head_down",
        "legs_down",
        "head_legs_down",
        "head_up_legs_down",
    }
    await bed.ctrl.hold_control("head_up", 100)
    await bed.ctrl.stop_all()
    assert bed.sent() == [b"MCC1CB0PCNPB0", b"MCC0CB0PCNPB0", b"MCC0CB0PCNPB0"]
    bed.receive("MCCNCBNPCNPBN")
    await bed.ctrl.stop_all()
    assert bed.sent() == [b"MCCNCBNPCNPBN"]


@pytest.mark.parametrize("bed", ["ativita_lite"], indirect=True)
async def test_lite_settings_and_alarm(bed):
    selects, switches = bed.selects(), bed.switches()
    assert selects["heat_timer"].options[-1] == "45 min"
    assert selects["audio_timer"].options[-1] == "95 min"
    assert selects["quantum_timer"].options[-1] == "12 h"
    assert "heat_side" not in selects and not bed.buttons() and not bed.binary_sensors()
    assert not bed.ctrl.supports_device_rename
    assert bed.numbers()["program"].native_max_value == 20
    bed.receive("H10")
    assert bed.numbers()["intensity"].native_value == 10
    await selects["heat_timer"].async_select_option("30 min")
    await selects["audio_side"].async_select_option("Left")
    await switches["audio_neck"].async_turn_off()
    assert bed.sent() == [b"U30", b"F3", b"ES0L1C1P1"]

    # An alarm time keeps the weekdays, and repeat is its own switch.
    bed.receive("G0630")
    assert switches["alarm_sunday"].is_on and switches["alarm_repeat"].is_on
    await switches["alarm"].async_turn_on()
    assert bed.sent() == [b"G0630", b"WG1"]
    await switches["alarm_monday"].async_turn_on()
    day, clock = bed.sent()
    assert day == b"RSI1" and clock.startswith(b"WT")
    await switches["alarm_repeat"].async_turn_off()
    await switches["alarm"].async_turn_off()
    assert bed.sent() == [b"RRE0", b"WG0"]
    await bed.ctrl.configure_alarm(
        AlarmRequest(
            enabled=True,
            hour=6,
            minute=5,
            weekdays=(2,),
            reference_time=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )
    frames = [frame for frame in bed.sent() if not frame.startswith(b"WT")]
    assert frames == b"G0605 RSI0 RTE0 RQA1 RQI0 RSE0 RSB0 RDO0 RRE1 G0605 WG1".split()
    bed.receive("GN")
    assert bed.ctrl.alarm_capability is None and "alarm" not in bed.switches()


def test_reconfigure_offers_the_family_where_its_service_fits(hass):
    from custom_components.adjustable_bed.fitting_apps import fitting_app_choices

    data = {CONF_ADDRESS: "11:22:33:44:55:68", const.CONF_BED_TYPE: "haiflex"}
    offered = fitting_app_choices(hass, data, [wire.SERVICE])
    assert set(ALL_APPS) - set(offered) == {"haiflex"}
    assert not set(ALL_APPS) & set(fitting_app_choices(hass, data))


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("profile", ["haiflex", "sleep_az", "ativita_lite"])
async def test_configured_bed_builds_its_reported_layout(
    hass,
    monkeypatch,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
    profile,
    late,
):
    """Set up an entry as the flow saves it, with two point zones and no motors."""
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant.common import MockConfigEntry

    monkeypatch.setattr(f"{CONTROLLER}.QUIET_SECONDS", 0.01)
    endpoint = SimpleNamespace(
        uuid=wire.CHARACTERISTIC,
        handle=5,
        descriptors=[],
        description="Control",
        properties=["write-without-response", "notify"],
    )
    service = SimpleNamespace(uuid=wire.SERVICE, characteristics=[endpoint])
    client = mock_bleak_client
    client.services.__iter__ = lambda _: iter([service])
    client.start_notify, client.stop_notify = AsyncMock(), AsyncMock()

    def report(*frames):
        for frame in frames:
            client.start_notify.await_args.args[1](endpoint, bytearray(frame.encode()))

    async def write(_char, frame, **_kwargs):
        if frame == b"Z1":  # The reply comes after the write, as over the air.
            rows = ["MN", "B3", "WB1", "Es1L0C0P1", "VN", "UN", "LN", "ON", "G0630", "ZB"]
            hass.loop.call_later(0.01, report, *(row for row in rows if row[0] != "E" or not late))

    writes = client.write_gatt_char = AsyncMock(side_effect=write)
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Bed",
        unique_id="AA:BB:CC:DD:EE:FF",
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
            "name": "Bed",
            const.CONF_BED_TYPE: profile,
            const.CONF_HAS_MASSAGE: True,
            const.CONF_DISABLE_ANGLE_SENSING: True,
        },
        version=AdjustableBedConfigFlow.VERSION,
        minor_version=AdjustableBedConfigFlow.MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    if late:
        report("Es1L0C0P1")
        await hass.async_block_till_done()
    rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    names = {
        state.attributes["friendly_name"].removeprefix("Bed "): row.entity_id
        for row in rows
        if (state := hass.states.get(row.entity_id)) is not None and state.state != "unavailable"
    }
    assert {"Massage", "Back massage", "Leg massage", "Alarm"} <= names.keys()
    assert not {"Neck massage", "Calf massage", "Lumbar massage", "Head", "Legs"} & names.keys()
    assert not any(
        word in name
        for name in names
        for word in ("Audiovibe", "Heating", "Quântica", "Light timer")
    )
    assert hass.states.get(names["Massage"]).state == "on"
    writes.reset_mock()
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": names["Leg massage"]}, blocking=True
    )
    assert [call.args[1] for call in writes.await_args_list] == [b"Es1L0C0P0"]
    assert await hass.config_entries.async_unload(entry.entry_id)
