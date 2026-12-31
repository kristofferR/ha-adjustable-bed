"""Home Assistant paths for Yunzhimian and the three LDFY receivers."""

from __future__ import annotations

import asyncio
import csv
from pathlib import Path

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.profiles import yzm_p1
from tests.test_yzm_p1 import (
    ADDRESS,
    DOMAIN,
    GATT,
    NOTIFY,
    SERVICE,
    WRITE,
    general_status,
    lift_status,
    waist_status,
)
from tests.test_yzm_p1 import launch as launch

YUN = "yunzhimian"
FLY = "ldfy"
E_SERVICE = "6e403601-b5a3-f393-e0a9-e50e24dcca9e"
E_WRITE = "6e403602-b5a3-f393-e0a9-e50e24dcca9e"
E_NOTIFY = "6e403603-b5a3-f393-e0a9-e50e24dcca9e"
O_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
O_ALT = "0000ffe5-0000-1000-8000-00805f9b34fb"
O_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
O_NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
E_STOP = "01010000000000"
STOP = "07064F01010101"
LAYOUTS = ("mirrored", "shared_foot", "split")
LIFT = (1, 2, 3, 4)
PRESETS = ("gold", "leg_relax", "flat", "reading", "relax", "get_up")


def receiver(service, write, notify):
    return {
        "services": {service: [write, notify]},
        "properties": {write: ["write"], notify: ["notify"]},
    }


async def open_bed(launch, route, layout):
    if route == "ecbed_order":
        return await launch(FLY, layout, "ECBed-01", gatt=receiver(E_SERVICE, E_WRITE, E_NOTIFY), write_uuid=E_WRITE)
    if route in (O_SERVICE, O_ALT):
        return await launch(FLY, layout, "OKIN-test", gatt=receiver(route, O_WRITE, O_NOTIFY), write_uuid=O_WRITE)
    return await launch(route, layout, "DemoBed" if route == YUN else "YZM_01")


@pytest.mark.parametrize(("route", "layout"), [
    *((YUN, layout) for layout in LAYOUTS),
    *((route, layout) for route in (FLY, "ecbed_order") for layout in LAYOUTS[:2]),
])
async def test_direct_app_actions(launch, route, layout, monkeypatch):
    """All unique scoped orders from known lift and firmness reports."""
    monkeypatch.setattr(yzm_p1, "INDEXED_DELAY", 0)
    home = await open_bed(launch, route, layout)
    assert not home.writes
    firmness = (20, 40, 60, 80) if route == YUN else (25, 35, 45, 55)
    indexed = route == "ecbed_order"
    if not indexed:
        home.push(lift_status(LIFT), general_status(firmness), waist_status(firmness))
    index = 1
    with (Path(__file__).parent / "fixtures/yzm_direct_actions.tsv").open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            if (expected := row[route]) == "-":
                continue
            fields = {"action": row["action"], "scope": row["scope"]}
            if row["level"] != "-":
                fields["level"] = int(row["level"])
            if indexed and row["control"] == "lift" and row["action"] == "set":
                scopes = ("head", "foot") if layout == "mirrored" else ("left_head", "right_head", "foot")
                if row["scope"] not in scopes:
                    with pytest.raises(ServiceValidationError):
                        await home.action("yzm_p1_lift", **fields)
                    assert not home.writes
                    continue
            if indexed and expected.startswith(("090818", "070617")):
                fields["reference"] = list(LIFT if row["control"] == "lift" else firmness)
            writes = await home.action(f"yzm_p1_{row['control']}", **fields)
            if indexed:
                assert writes == [f"{index:02X}{E_STOP}", f"{index+1:02X}{expected}"], row
                index += 2
            else:
                assert writes == [expected], row


@pytest.mark.parametrize("route", [FLY, "ecbed_order", O_SERVICE, O_ALT])
async def test_ldfy_explicit_stop(launch, route):
    home = await open_bed(launch, route, "mirrored")
    expected = "01" + E_STOP if route == "ecbed_order" else STOP
    assert await home.action("stop_all") == [expected]
    assert ("button", "stop") in home.entities
    assert await home.button("stop") == (["02" + E_STOP] if route == "ecbed_order" else [STOP])


async def test_stop_discards_interrupted_p1_target(launch, monkeypatch):
    from custom_components.adjustable_bed.beds.yzm_p1 import controller

    monkeypatch.setattr(controller, "STATUS_TIMEOUT", 0.01)
    home = await open_bed(launch, FLY, "shared_foot")
    home.push(lift_status((3, 2, 4, 2)))
    assert await home.number("yzm_lift_0", 20) == ["AA0AC7140204021414"]
    assert await home.action("stop_all") == [STOP]
    with pytest.raises(ServiceValidationError):
        await home.number("yzm_lift_1", 9)
    assert not home.writes
    home.push(lift_status((7, 2, 4, 2)))
    assert await home.number("yzm_lift_1", 9) == ["AA0AC7070904091414"]


@pytest.mark.parametrize("route", ["ecbed_order", O_SERVICE])
async def test_unreported_targets_show_only_until_stopped(launch, route, monkeypatch):
    monkeypatch.setattr(yzm_p1, "INDEXED_DELAY", 0)
    home = await open_bed(launch, route, "mirrored")
    head = home.entities["number", "yzm_lift_0"]
    foot = home.entities["number", "yzm_lift_1"]
    await home.number("yzm_lift_0", 14)
    assert float(home.hass.states.get(head).state) == 14
    await home.number("yzm_lift_1", 6)
    assert float(home.hass.states.get(foot).state) == 6
    if route == "ecbed_order":
        assert home.hass.states.get(head).state == "unknown"
    else:
        assert float(home.hass.states.get(head).state) == 14
    await home.action("stop_all")
    assert home.hass.states.get(head).state == "unknown"
    assert home.hass.states.get(foot).state == "unknown"
    if route == O_SERVICE:
        with pytest.raises(ServiceValidationError):
            await home.number("yzm_lift_1", 5)
        assert not home.writes
        await home.button("preset_flat")
        assert await home.number("yzm_lift_1", 5) == ["090818000500051414"]


async def test_cancel_during_ecbed_delay(launch, monkeypatch):
    home = await open_bed(launch, "ecbed_order", "shared_foot")
    monkeypatch.setattr(yzm_p1, "INDEXED_DELAY", 30)
    sent = asyncio.Event()
    home.client.write_gatt_char.side_effect = lambda *_, **__: sent.set()
    pending = asyncio.create_task(home.number("yzm_lift_2", 20))
    async with asyncio.timeout(3):
        await sent.wait()
        await home.hass.services.async_call(DOMAIN, "stop_all", {"device_id": home.device}, blocking=True)
        await asyncio.gather(pending, return_exceptions=True)
    assert home.writes == ["01" + E_STOP, "02" + E_STOP]
    assert home.hass.states.get(home.entities["number", "yzm_lift_2"]).state == "unknown"


@pytest.mark.parametrize("route", [YUN, FLY])
async def test_child_mode_blocks_motion(launch, route):
    home = await open_bed(launch, route, "mirrored")
    home.push(lift_status(mode=4))
    with pytest.raises(ServiceValidationError):
        await home.number("yzm_lift_0", 10)
    assert home.writes == []
    if route == YUN:
        assert await home.switch("yzm_child", False) == ["AA0AD800000000000000"]
        home.push(lift_status(mode=0))
        assert await home.switch("yzm_child", True) == ["AA0AD804000000000000"]
    else:
        assert ("switch", "yzm_child") not in home.entities


async def test_yunzhimian_settings(launch):
    home = await open_bed(launch, YUN, "shared_foot")
    assert await home.number("yzm_heat", 1) == ["AA05C401"]
    fill = {"hour": 22, "minute": 30, "weekdays": ["monday", "wednesday", "sunday"]}
    assert await home.action("yzm_p1_air_fill", **fill) == ["AA07C8161E450000"]
    assert await home.action("yzm_p1_air_fill", **fill, enabled=False) == ["AA07C8161E000000"]
    times = {"start_hour": 22, "start_minute": 5, "end_hour": 6, "end_minute": 15}
    assert await home.action("yzm_mode_time", mattress_side="left", **times) == ["0B0A581605060FFFFFFFFF"]
    assert await home.action("yzm_mode_time", mattress_side="right", **times) == ["0B0A58FFFFFFFF1605060F"]
    assert await home.action("yzm_snore", level=3, seconds=180) == ["0B0A1E030800B4030800B4"]
    assert await home.action("yzm_snore", level=3, seconds=180, right_level=7,
                             right_seconds=3600) == ["0B0A1E030800B407080E10"]
    assert await home.action("yzm_snore", level=7, seconds=180, sensitivity=0) == ["0B0A1E070000B4070000B4"]


async def test_ldfy_first_settings(launch):
    home = await open_bed(launch, FLY, "shared_foot")
    for enabled in (False, True):
        with pytest.raises(ServiceValidationError):
            await home.action("set_alarm", time="06:30:00", enabled=enabled, weekdays=["monday"])
        assert not home.writes
    assert await home.number("yzm_snore_level", 7) == ["AA08D307000000000000"]
    assert await home.action("set_alarm", time="06:30:00", enabled=True, weekdays=["monday", "sunday"],
                             wake_action="wake_low") == ["AA08D1061E410300"]
    assert await home.action("set_alarm", time="06:30:00", enabled=True,
                             weekdays=["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"],
                             wake_action="wake_medium") == ["AA08D1061E7F0500"]
    assert await home.action("set_alarm", time="06:30:00", enabled=False,
                             wake_action="wake_high") == ["AA08D1061E000700"]


@pytest.mark.parametrize("route", [O_SERVICE, O_ALT])
async def test_okin_snore_and_no_scoped_actions(launch, route):
    home = await open_bed(launch, route, "shared_foot")
    assert await home.action("yzm_snore", level=3, seconds=540, sensitivity=1) == ["0B0A1E0302021C0302021C"]
    with pytest.raises(ServiceValidationError):
        await home.action("yzm_p1_lift", action="flat", scope="all")
    assert not home.writes


@pytest.mark.parametrize(("name", "service", "profile"), [
    ("DemoBed", SERVICE, YUN),
    ("YZM_01", SERVICE, FLY),
    ("LF_01-3", SERVICE, FLY),
    ("Z012", SERVICE, FLY),
    ("ECBed", E_SERVICE, FLY),
    ("OKIN", O_SERVICE, FLY),
    ("OKIN", O_ALT, FLY),
])
def test_shared_services_suggest_compatible_app(mock_bluetooth_service_info, name, service, profile):
    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = name
    info.service_uuids = info.advertisement.service_uuids = [service]
    info.manufacturer_data = {}
    result = detect_new_bed(info)
    assert profile in [result.bed_type, *(result.ambiguous_types or [])], result


@pytest.mark.parametrize("name", ["YZM_03", "YST", "YQAB4C", "SLFC", "XG0", "CL", "IT", "JR", "SJ", "XL", "YSF"])
async def test_other_yunzhimian_names_never_write(launch, name):
    await launch(YUN, "mirrored", name, supported=False)


@pytest.mark.parametrize("record", [{0x7219: bytes(34)}, {0x1006: bytes(24)}, {65535: b"\xc0\x00"+bytes(4)}])
def test_yunzhimian_rejects_incompatible_advertisements(mock_bluetooth_service_info, record):
    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = "DemoBed"
    info.service_uuids = info.advertisement.service_uuids = [SERVICE]
    info.manufacturer_data = record
    found = detect_new_bed(info)
    assert YUN not in [found.bed_type, *(found.ambiguous_types or [])]


@pytest.mark.parametrize(("name","gatt"), [
    ("YZM-03", GATT), ("LF-02", GATT), ("Z012-02", GATT), ("ECBed", GATT), ("OKIN", GATT),
    ("OKIN", receiver(O_SERVICE, WRITE, NOTIFY)),
    ("ECBed", receiver(E_SERVICE, E_WRITE, NOTIFY)),
])
async def test_ldfy_incompatible_name_or_characteristics(launch, name, gatt):
    await launch(FLY, "mirrored", name, supported=False, gatt=gatt)


@pytest.mark.parametrize("services", [
    {O_SERVICE: [O_NOTIFY], O_ALT: [O_WRITE]},
    {O_ALT: [O_WRITE], O_SERVICE: [O_WRITE, O_NOTIFY]},
])
async def test_ldfy_requires_both_channels_on_the_first_matching_okin_service(launch, services):
    gatt = {"services": services, "properties": {O_WRITE: ["write"], O_NOTIFY: ["notify"]}}
    await launch(FLY, "mirrored", "OKIN", supported=False, gatt=gatt)


@pytest.mark.parametrize("route", [FLY, O_SERVICE, O_ALT])
@pytest.mark.parametrize("layout", LAYOUTS[:2])
async def test_ldfy_save_and_recall_two_local_positions(launch, route, layout):
    home = await open_bed(launch, route, layout)
    home.push(lift_status((0, 0, 0, 0)))
    for slot, head in ((1, 7), (2, 12)):
        await home.number("yzm_lift_0", head)
        await home.number("yzm_lift_1", 9)
        if layout == "shared_foot":
            await home.number("yzm_lift_2", 2)
        assert await home.action("save_preset", preset=slot, confirmed=True) == []
    for slot, head in ((1, 7), (2, 12)):
        prefix = "AA0AC7" if route == FLY else "090818"
        right = head if layout == "mirrored" else 2
        expected = f"{prefix}{head:02X}09{right:02X}091414"
        assert await home.action("goto_preset", preset=slot) == [expected]


@pytest.mark.parametrize(("route", "name", "minimum"), [(YUN, "DemoBed", 0), (FLY, "LF_01", 15)])
async def test_direct_status_and_private_capture(launch, route, name, minimum, caplog):
    from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
    from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data

    expected = {
        ("sensor", "yzm_heart_left"): "72", ("sensor", "yzm_breath_right"): "15",
        ("binary_sensor", "yzm_snore_right"): "on", ("binary_sensor", "yzm_movement_left"): "on",
        ("binary_sensor", "yzm_movement_right"): "off",
        ("sensor", "yzm_firmness_current_0"): "65",
        ("sensor", "yzm_firmness_2"): str(minimum), ("sensor", "yzm_firmness_3"): "35",
        ("sensor", "yzm_wake_level"): "5",
        ("sensor", "yzm_wake_schedule"): "06:42 (Mon, Sun)" if route == FLY else "06:42",
        ("sensor", "yzm_air_fill_schedule"): "06:05 (Tue, Thu)" if route == YUN else "06:05",
    }
    if route == FLY:
        expected.update({
            ("binary_sensor", "yzm_anti_snore"): "on", ("binary_sensor", "yzm_pregnancy"): "off",
            ("binary_sensor", "yzm_child"): "off",
        })
    else:
        expected["sensor", "yzm_snore_level"] = "7"
    home = await launch(route, "shared_foot", name, enabled_entities=tuple(expected))
    coordinator = home.coordinator
    runner = BLEDiagnosticRunner(home.hass, ADDRESS, coordinator=coordinator)
    coordinator.set_raw_notify_callback(runner._raw_notify_callback)
    reports = (
        general_status((20, 40), (66, 40)),
        bytes.fromhex("BB1431030000000000440F0101000000000000"),
        bytes.fromhex("BB0D31060122000010200705"),
        lift_status((24, 2, 3, 4), mode=3),
    )
    home.push(*reports)
    await home.hass.async_block_till_done()
    coordinator.set_raw_notify_callback(None)
    for field, wanted in expected.items():
        assert home.hass.states.get(home.entities[field]).state == wanted, field
    for side in ("left", "right"):
        state = home.hass.states.get(home.entities["binary_sensor", f"yzm_movement_{side}"])
        assert state.attributes[f"yzm_movement_{side}_minute"] is (side == "right")
    assert [event.data_hex for event in runner._notifications] == [REDACTED] * len(reports)
    assert all(packet.hex() not in caplog.text for packet in reports)
    for redact in (redact_data, redact_bundle):
        clean = redact(dict(coordinator.controller_state))
        assert clean["yzm_movement_right_minute"] is not True
        for kind in ("snore", "movement", "heart", "breath"):
            for side in ("left", "right"):
                key = f"yzm_{kind}_{side}"
                assert clean[key] != coordinator.controller_state[key]
    if route == FLY:
        home.push(lift_status(mode=9))
        assert home.hass.states.get(home.entities["binary_sensor", "yzm_pregnancy"]).state == "on"
    await coordinator.async_disconnect()
    assert coordinator.controller_state.get("yzm_wake_level") is None


async def test_uncertain_okin_position_disallows_reusing_old_targets(launch):
    home = await open_bed(launch, O_SERVICE, "shared_foot")
    head = home.entities["number", "yzm_lift_0"]
    await home.number("yzm_lift_0", 14)
    assert float(home.hass.states.get(head).state) == 14
    home.client.write_gatt_char.side_effect = TimeoutError("lost response")
    with pytest.raises(TimeoutError):
        await home.number("yzm_lift_0", 6)
    assert home.hass.states.get(head).state == "unknown"
    home.client.write_gatt_char.side_effect = None
    with pytest.raises(ServiceValidationError):
        await home.number("yzm_lift_1", 3)
    assert not home.writes
    assert await home.action("stop_all") == [STOP]


@pytest.mark.parametrize("lost", ["prerequisite", "movement"])
async def test_missing_ecbed_response_keeps_stop_available_but_unconfirmed(launch, monkeypatch, lost):
    monkeypatch.setattr(yzm_p1, "INDEXED_DELAY", 0)
    home = await open_bed(launch, "ecbed_order", "shared_foot")
    with pytest.raises(ServiceValidationError):
        await home.action("yzm_p1_lift", action="raise", scope="head", level=1)
    assert not home.writes
    head = home.entities["number", "yzm_lift_2"]
    await home.number("yzm_lift_2", 14)
    assert float(home.hass.states.get(head).state) == 14
    responded = lost == "movement"
    home.client.write_gatt_char.side_effect = [*([None] if responded else []), TimeoutError("lost response"), None]
    with pytest.raises(TimeoutError):
        await home.number("yzm_lift_2", 6)
    assert home.writes == (["03" + E_STOP, "04010B014A010000"] if responded else ["03" + E_STOP])
    assert home.hass.states.get(head).state == "unknown"
    with pytest.raises(HomeAssistantError, match="Stop was sent"):
        await home.action("stop_all")
    assert home.writes == [("04" if responded else "03") + E_STOP]
    with pytest.raises(ServiceValidationError, match="Reconnect"):
        await home.number("yzm_lift_1", 9)
    assert not home.writes


async def test_status_and_screen_edits_have_distinct_baselines(launch):
    home = await open_bed(launch, YUN, "split")
    home.push(lift_status(LIFT), general_status((20, 40)), waist_status((20, 40, 60, 80)))
    assert await home.number("yzm_lift_0", 11) == ["AA0AC70B0203041412"]
    home.push(lift_status((31, 2, 25, 4), mode=5))
    assert await home.number("yzm_lift_1", 9) == ["AA0AC70B0903041412"]
    assert await home.action("yzm_p1_lift", action="lower", scope="left_head", level=3) == ["AA0AC7110214041412"]
    assert await home.number("yzm_firmness_0", 55) == ["AA08C537283C50"]
    home.push(general_status((35, 40)))
    assert await home.number("yzm_firmness_1", 45) == ["AA08C5372D3C50"]
    assert await home.action("yzm_p1_firmness", action="set", scope="right_head_foot", level=37) == ["AA08C523253C50"]


async def test_first_callback_after_firmness_delay_refreshes_the_other_side_once(launch, monkeypatch):
    from custom_components.adjustable_bed.beds.yzm_p1 import controller

    monkeypatch.setattr(controller, "FIRMNESS_REARM_DELAY", 0)
    home = await open_bed(launch, YUN, "split")
    home.push(general_status((20, 40)), waist_status((20, 40, 60, 80)))
    assert await home.number("yzm_firmness_0", 40) == ["AA08C528283C50"]
    assert await home.number("yzm_firmness_1", 45) == ["AA08C5282D3C50"]
    home.push(general_status((35, 40)), general_status((25, 40)))
    assert await home.number("yzm_firmness_1", 55) == ["AA08C523373C50"]


@pytest.mark.parametrize("control", ["lift", "firmness"])
async def test_uncertain_scoped_write_needs_fresh_sibling_levels(launch, monkeypatch, control):
    from custom_components.adjustable_bed.beds.yzm_p1 import controller

    monkeypatch.setattr(controller, "STATUS_TIMEOUT", 0.01)
    home = await open_bed(launch, YUN, "split")
    home.push(lift_status(LIFT), general_status((20, 40)), waist_status((20, 40, 60, 80)))
    home.client.write_gatt_char.side_effect = TimeoutError("lost response")
    with pytest.raises(TimeoutError):
        await home.action(f"yzm_p1_{control}", action="set", scope="all", level=20)
    home.client.write_gatt_char.side_effect = None
    if control == "firmness":
        home.push(general_status((35, 40)))
    with pytest.raises(ServiceValidationError):
        await home.number(f"yzm_{control}_1", 15)
    assert not home.writes
    if control == "firmness":
        home.push(waist_status((35, 40, 55, 80)))
        assert await home.number("yzm_firmness_1", 15) == ["AA08C5230F3750"]
    else:
        home.push(lift_status((9, 2, 3, 4)))
        assert await home.number("yzm_lift_1", 15) == ["AA0AC7090F03041412"]
