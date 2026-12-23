"""Emma Motion: discovery, both hardware versions, the smart mode toggle and reports."""

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner, CharacteristicInfo
from custom_components.adjustable_bed.codec import emma_motion as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.redaction import REDACTED, redact_data
from tests.emma_motion_vectors import (
    COMMANDS,
    EMPTY_CALIBRATING,
    ERROR,
    ERRORS,
    INVENTORY,
    INVENTORY_REQUEST,
    LEVEL,
    LEVEL_SIX,
    SERVICE,
    SETUP,
    SHORT_STATE,
    SIDE_SLEEPER,
    STATE,
    STEPS,
)
from tests.form_helpers import start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.one_link_mattress import Bed
from tests.test_detection import _make_service_info

EMMA = const.BED_TYPE_EMMA_MOTION
SMART_MODE = "emma_motion_smart_mode"
SMART_OFF = "00" + SIDE_SLEEPER[2:]
HARDWARE = ("v1", "v2")


async def connected(version: str = "v2", state: str | None = SIDE_SLEEPER) -> Bed:
    bed = Bed(EMMA, f"emma_motion_{version}")
    await bed.build()
    await bed.connect()
    if state is not None:
        bed.push(STATE, state)
    bed.client.write_gatt_char.reset_mock()
    return bed


async def test_found_by_its_service_whatever_its_name(hass):
    for name in ("Emma", "Bed 7", ""):
        info = _make_service_info(name, service_uuids=[SERVICE.upper()])
        assert detect_new_bed(info).bed_type == EMMA
        assert detect_bed_type_detailed(info).bed_type == EMMA
    assert detect_new_bed(_make_service_info("Emma Motion", service_uuids=[])).bed_type is None


async def test_setup_needs_no_questions_or_pairing(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await start_new_bed(flow, "typed", EMMA, "AA:BB:CC:DD:EE:FF")
    assert form["step_id"] == "finish_settings"
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_finish_settings({"name": "Bed"})
    saved = finish.call_args.args[0]
    assert saved[const.CONF_BED_TYPE] == EMMA and saved[const.CONF_HAS_MASSAGE] is False
    # Nothing in the app asks for pairing, but a refused connection offers it.
    assert not const.requires_pairing(EMMA)
    assert const.supports_runtime_authentication_recovery(EMMA)
    assert standalone_only_app(EMMA)


@pytest.mark.parametrize("version", HARDWARE)
async def test_connects_in_the_apps_order_and_reads_the_firmware_once(version):
    with virtual_clock():
        bed = Bed(EMMA, f"emma_motion_{version}")
        await bed.build()
        bed.on_write(
            {(SETUP, INVENTORY_REQUEST): ((SETUP, INVENTORY), (SETUP, "0008"))}
        )
        start = asyncio.get_running_loop().time()
        await bed.connect()
        assert asyncio.get_running_loop().time() - start == pytest.approx(0.8)
        subscribed = [call.args[0].uuid for call in bed.client.start_notify.await_args_list]
        assert subscribed == [STATE, ERROR, SETUP]
        assert bed.writes == [(SETUP, INVENTORY_REQUEST)]
        firmware = bed.sensor("emma_motion_firmware")
        assert firmware.native_value == "1.2.3"
        assert firmware.extra_state_attributes["emma_motion_model"] == "abc"
        assert bed.ctrl.protocol_diagnostics["hardware"] == version.upper()
        bed.lose_link()
        await bed.build()
        await bed.connect()
        assert bed.writes == []


async def test_inventory_counts_only_once_the_mattress_confirms_it():
    with virtual_clock():
        bed = await connected()
        bed.push(SETUP, INVENTORY)
        bed.push(SETUP, "0108")
        assert bed.sensor("emma_motion_firmware").native_value is None


@pytest.mark.parametrize("version", HARDWARE)
async def test_reports_reach_the_entities_and_end_with_the_link(version):
    with virtual_clock():
        bed = await connected(version)
        assert bed.switch(SMART_MODE).is_on is True
        values = {
            key: bed.sensor(f"emma_motion_{key}").native_value
            for key in (
                "posture", "shoulder_firmness", "shoulder_target", "hip_firmness", "hip_target"
            )
        }
        assert values == {
            "posture": "side",
            "shoulder_firmness": 2,
            "shoulder_target": 3,
            "hip_firmness": 4,
            "hip_target": 5,
        }
        occupied, calibrating = (
            bed.flag("emma_motion_occupied"), bed.flag("emma_motion_calibrating")
        )
        assert occupied.is_on is True and calibrating.is_on is False
        for ignored in (SHORT_STATE, LEVEL_SIX, "01030203040500"):
            bed.push(STATE, ignored)
        assert bed.sensor("emma_motion_posture").native_value == "side"
        bed.push(STATE, EMPTY_CALIBRATING)
        assert occupied.is_on is False and calibrating.is_on is True
        assert bed.sensor("emma_motion_posture").native_value == "empty"
        bed.push(STATE, "01010203040500")
        assert bed.sensor("emma_motion_posture").native_value == "back"
        for code, name in enumerate(ERRORS):
            bed.push(ERROR, f"{code:02x}")
            assert bed.sensor("emma_motion_fault").native_value == name
        bed.push(ERROR, "0b")
        assert bed.sensor("emma_motion_fault").native_value == ERRORS[-1]
        bed.lose_link()
        assert bed.switch(SMART_MODE).is_on is None and occupied.is_on is None


@pytest.mark.parametrize("version", HARDWARE)
@pytest.mark.parametrize(("key", "frame"), STEPS.items())
async def test_each_press_is_one_step(version, key, frame):
    with virtual_clock():
        bed = await connected(version)
        await bed.button(key).async_press()
        await bed.button(key).async_press()
        assert bed.writes == [(LEVEL, frame)] * 2
        assert bed.client.write_gatt_char.await_args.kwargs["response"] is True


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        (SMART_OFF, "emma_motion_smart_mode_off"),
        ("01000203040500", "emma_motion_empty"),
        (None, "emma_motion_no_report"),
    ],
)
async def test_a_step_that_cannot_work_says_why(state, reason):
    with virtual_clock():
        bed = await connected(state=state)
        with pytest.raises(ServiceValidationError) as err:
            await bed.button("emma_motion_hip_firmer").async_press()
        assert err.value.translation_key == reason and bed.writes == []


@pytest.mark.parametrize("version", HARDWARE)
async def test_smart_mode_toggles_only_when_the_report_differs(version):
    toggle = COMMANDS[version]["smart_mode"]
    with virtual_clock():
        bed = await connected(version)
        switch = bed.switch(SMART_MODE)
        await switch.async_turn_on()
        assert bed.writes == []
        bed.on_write({toggle: ((STATE, SMART_OFF),)})
        await switch.async_turn_off()
        assert bed.writes == [toggle] and switch.is_on is False
        await switch.async_turn_off()
        assert bed.writes == [toggle]


async def test_an_unconfirmed_toggle_is_never_repeated_blindly():
    toggle = COMMANDS["v2"]["smart_mode"]
    with virtual_clock():
        bed = await connected()
        switch = bed.switch(SMART_MODE)
        with pytest.raises(HomeAssistantError) as err:
            await switch.async_turn_off()
        assert err.value.translation_key == "emma_motion_smart_mode"
        # The old report no longer says which way the next toggle goes.
        with pytest.raises(ServiceValidationError) as unknown:
            await switch.async_turn_off()
        assert unknown.value.translation_key == "emma_motion_no_report"
        assert bed.writes == [toggle]
        bed.push(STATE, SMART_OFF)
        await switch.async_turn_off()
        assert bed.writes == [toggle]


async def test_a_toggle_waiting_for_its_report_ends_with_the_link():
    with virtual_clock():
        bed = await connected()
        turn = asyncio.create_task(bed.switch(SMART_MODE).async_turn_off())
        await asyncio.sleep(1)
        bed.lose_link()
        with pytest.raises(BedNotConnectedError):
            await turn


@pytest.mark.parametrize("version", HARDWARE)
@pytest.mark.parametrize(
    ("key", "action", "warning"),
    [
        ("emma_motion_reset", "reset", "emma_motion_confirm_reset"),
        ("emma_motion_remove_devices", "remove", "emma_motion_confirm_remove"),
    ],
)
async def test_destructive_actions_need_confirmation(version, key, action, warning):
    command = COMMANDS[version][action]
    with virtual_clock():
        bed = await connected(version)
        bed.on_write({command: ((SETUP, "00aa"),)} if command[0] == SETUP else {})
        button = bed.button(key)
        attributes = button.extra_state_attributes
        assert attributes["requires_confirmation"] is True
        assert attributes["confirmation_key"] == warning
        with pytest.raises(ServiceValidationError) as err:
            await button.async_press()
        assert err.value.translation_key == warning and bed.writes == []
        await button.async_press_confirmed(True)
        assert bed.writes == [command]


def test_removing_devices_warns_that_this_bond_may_go_too():
    message = str(BedNotConnectedError("emma_motion_confirm_remove"))
    assert "has not been verified" in message and "pair again" in message


@pytest.mark.parametrize(
    ("reply", "reason"),
    [("01aa", "emma_motion_remove_refused"), (None, "emma_motion_remove_unconfirmed")],
)
async def test_the_second_hardware_reports_whether_it_removed_them(reply, reason):
    command = COMMANDS["v2"]["remove"]
    with virtual_clock():
        bed = await connected()
        bed.on_write({command: ((SETUP, reply),)} if reply else {})
        with pytest.raises(HomeAssistantError) as err:
            await bed.button("emma_motion_remove_devices").async_press_confirmed(True)
        assert err.value.translation_key == reason and bed.writes == [command]


async def test_the_setup_channel_is_optional_but_a_refused_link_is_not():
    with virtual_clock():
        for error, refused in (("Not supported", False), ("Insufficient Authentication", True)):
            bed = Bed(EMMA, "emma_motion_v2")
            await bed.build()

            def subscribe(char, _callback, error=error):
                if char.uuid == SETUP:
                    raise BleakError(error)

            bed.client.start_notify.side_effect = subscribe
            if refused:
                # The coordinator recognizes this one and offers to pair.
                with pytest.raises(BleakError, match=error):
                    await bed.connect()
                continue
            await bed.connect()
            bed.push(STATE, SIDE_SLEEPER)
            await bed.button("emma_motion_hip_softer").async_press()
            assert bed.writes == [(LEVEL, "0100")]


async def test_only_an_accepted_command_ends_a_pairing_repair():
    error = BleakError("Insufficient Authentication")
    with virtual_clock():
        bed = Bed(EMMA, "emma_motion_v2")
        await bed.build()
        bed.client.write_gatt_char.side_effect = error
        with pytest.raises(BleakError, match="Authentication"):
            await bed.connect()
        bed = await connected()
        accepted = bed.owner.async_note_control_access_succeeded
        assert not bed.ctrl.startup_verifies_control_access
        accepted.assert_not_awaited()
        bed.client.write_gatt_char.side_effect = error
        with pytest.raises(BleakError):
            await bed.button("emma_motion_hip_softer").async_press()
        accepted.assert_not_awaited()
        bed.client.write_gatt_char.side_effect = None
        await bed.button("emma_motion_hip_softer").async_press()
        accepted.assert_awaited_once()


async def test_another_receiver_is_refused():
    bed = Bed(EMMA, "neuma")
    await bed.build()
    with pytest.raises(BedNotConnectedError) as err:
        await bed.connect()
    assert err.value.translation_key == "emma_motion_receiver"


async def test_the_debug_log_hides_who_is_in_bed(caplog):
    with virtual_clock(), caplog.at_level(logging.DEBUG):
        bed = await connected()
        bed.push(ERROR, "04")
    assert bed.sensor("emma_motion_posture").native_value == "side"
    assert SIDE_SLEEPER not in caplog.text
    assert "7 bytes" in caplog.text
    # Other reports stay readable.
    assert f"{ERROR}): 04" in caplog.text


async def test_a_configured_capture_hides_who_is_in_bed(hass, caplog):
    with virtual_clock():
        bed = await connected(state=None)
    runner = BLEDiagnosticRunner(hass, bed.owner.address, coordinator=bed.owner)
    runner._client, runner._using_coordinator_connection = bed.client, True
    bed.ctrl.set_raw_notify_callback(runner._raw_notify_callback)
    with caplog.at_level(logging.DEBUG):
        bed.push(STATE, SIDE_SLEEPER)
        bed.push(ERROR, "04")
        await asyncio.gather(*runner._background_tasks)
    assert [(n.characteristic, n.data_hex) for n in runner._notifications] == [
        (STATE, REDACTED), (ERROR, "04")
    ]
    assert SIDE_SLEEPER not in caplog.text
    assert bytes.fromhex(SIDE_SLEEPER) not in runner._notification_payloads[STATE]
    assert bed.sensor("emma_motion_posture").native_value == "side"
    assert bed.flag("emma_motion_occupied").is_on is True


async def test_a_raw_address_capture_hides_who_is_in_bed(hass, caplog):
    """It has no controller, and reads every readable characteristic."""
    runner = BLEDiagnosticRunner(hass, "AA:BB:CC:DD:EE:FF")
    client = MagicMock(is_connected=True)
    client.read_gatt_char = AsyncMock(return_value=bytearray.fromhex(SIDE_SLEEPER))
    runner._client = client
    runner._ensure_connected = AsyncMock(return_value=True)
    info = CharacteristicInfo(uuid=STATE.upper(), handle=1, properties=["read", "notify"])
    with caplog.at_level(logging.DEBUG):
        assert await runner._read_characteristic(MagicMock(uuid=STATE), info, client)
        await runner._handle_notification(STATE.upper(), bytes.fromhex(SIDE_SLEEPER))
    assert info.read_result == {"hex": REDACTED, "length": 7, "ascii_preview": None}
    assert runner._notifications[-1].data_hex == REDACTED
    assert SIDE_SLEEPER not in caplog.text


async def test_state_and_stored_data_carry_no_readings():
    with virtual_clock():
        bed = await connected()
        shown = redact_data(dict(bed.owner.controller_state))
        assert shown["emma_motion_posture"] == "<str>"
        assert shown["emma_motion_occupied"] == "<bool>"
        assert bed.ctrl.persisted_app_state is None
        assert bed.ctrl.protocol_diagnostics == {"hardware": "V2"}


def test_malformed_setup_replies_are_ignored():
    assert wire.inventory(bytes.fromhex(INVENTORY)) == ("abc", "1.2.3")
    for cut in range(1, len(INVENTORY) // 2):
        assert wire.inventory(bytes.fromhex(INVENTORY)[:cut]) is None
    for data in ("", "00", "3741422d3132", "3103"):
        assert wire.result(bytes.fromhex(data)) is None
