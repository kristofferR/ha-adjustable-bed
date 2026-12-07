"""AI Bed 5.7.9 adaptive mattresses: H122, M62BS and M61S set up, sent and shown."""

from __future__ import annotations

import asyncio
from datetime import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from bleak.backends.device import BLEDevice
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.ai_bed import adaptive as bed
from custom_components.adjustable_bed.codec import ai_bed_adaptive as codec
from custom_components.adjustable_bed.detection import (
    detect_bed_type_detailed,
    resolve_bed_type_choice,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles.ai_bed import (
    ADAPTIVE_NOTIFY,
    ADAPTIVE_SERVICE,
    ADAPTIVE_WRITE,
    ADAPTIVE_ZONES,
)
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.validators import is_valid_variant_for_bed_type
from tests.ai_bed_adaptive_vectors import (
    ADJUSTMENT_FRAMES,
    HEARTBEAT_FRAME,
    MODE_FRAMES,
    MONITOR_CHUNKS,
    MONITOR_PLAINTEXT,
    RECALL_FRAMES,
    SCHEDULE_FRAME,
    ZONE_FRAMES,
)
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings_input
from tests.test_detection import _make_service_info
from tests.test_mpe_adaptive import monitor_packet
from tests.test_mpe_v2 import live_controller, receiver
from tests.test_setup_routes import ADDRESS, _typed

MODELS = [("h122", "H122", True), ("m62bs", "M62BS", False), ("m61s", "M61S", False)]
SIDES = ("left", "right")
# A saved memory's values, named by the slots p1-p6 the app writes them to.
MEMORY = {"shoulder": 15, "back": 20, "leg": 25, "waist": 30, "lumbar": 35, "hip": 40}


def test_codec_reproduces_every_app_frame():
    for (mode, side, enabled), frame in MODE_FRAMES.items():
        assert codec.mode(mode, side, enabled).hex() == frame
    for option, frame in ADJUSTMENT_FRAMES.items():
        assert codec.adjustment(bed.ADJUSTMENT.index(option)).hex() == frame
    assert codec.schedule(time(22, 30), time(7, 15)).hex() == SCHEDULE_FRAME
    assert codec.heartbeat().hex() == HEARTBEAT_FRAME
    for (side, zone), frames in ZONE_FRAMES.items():
        slots = [0] * 12
        slots[6 * SIDES.index(side) + ADAPTIVE_ZONES[zone]] = 25
        assert (codec.manual(tuple(slots), True).hex(), codec.manual(tuple(slots), False).hex()) == frames
    for (side, h122), frame in RECALL_FRAMES.items():
        saved = (15, 20, 25, 30, 35, 40)
        slots = saved + (0,) * 6 if side == "left" else (0,) * 6 + saved
        assert codec.manual(slots, h122).hex() == frame


def test_receiver_decodes_every_report_and_follows_the_apps_buffer_rules():
    receiver_ = codec.Receiver()
    chunks = [bytes.fromhex(chunk) for chunk in MONITOR_CHUNKS]
    # Every report decodes, not only the first one on a link.
    for _ in range(2):
        assert [receiver_.receive(chunk) for chunk in chunks][-1] == bytes.fromhex(MONITOR_PLAINTEXT)

    # A buffer whose hex holds 1a62 keeps collecting, so the next report is lost
    # until a feedback flush clears it, as in the apps.
    kept = b"\x1a\x62\x10" + monitor_packet(bytes.fromhex("68010000"))[3:]
    assert receiver_.receive(kept[:20]) is None
    assert receiver_.receive(kept[20:]) == bytes.fromhex("68010000")
    assert [receiver_.receive(chunk) for chunk in chunks][-1] is None
    # The feedback marker may straddle a byte boundary in the app's hex search.
    for chunk in (b"\x0a\xa1\x01\x5f", b"\x01", b"\x02"):
        assert receiver_.receive(chunk) is None
    assert [receiver_.receive(chunk) for chunk in chunks][-1] == bytes.fromhex(MONITOR_PLAINTEXT)


def test_report_fields_follow_the_app_parser():
    plain = bytes.fromhex(MONITOR_PLAINTEXT)
    h122 = codec.parse_monitor(plain, h122=True)
    assert (h122.left_modes, h122.right_modes, h122.countdowns) == ((1, 0, 0), (0, 2, 0), (60, 120))
    assert h122.manual == (15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70)
    assert h122.secondary == (300, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75)
    assert h122.hardness == (15, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75)
    shared = codec.parse_monitor(plain, h122=False)
    assert not shared.manual and not shared.secondary
    assert shared.hardness == h122.hardness
    # Each mode byte is two radix-16 digits, so an unset FF fails the app's range gate.
    assert codec.parse_monitor(bytes.fromhex("68ffffff"), h122=False).left_modes == (255, 255, 255)


@pytest.mark.parametrize(("model", "name", "h122"), MODELS)
def test_each_model_is_findable_and_matches_its_live_name(model, name, h122):
    assert resolve_bed_type_choice(f"ai_bed:{model}") == ("ai_bed", model)
    assert is_valid_variant_for_bed_type("ai_bed", model)
    detected = detect_bed_type_detailed(_make_service_info(name=f"X{name}1", service_uuids=[]))
    assert "ai_bed" in (detected.bed_type, *(detected.ambiguous_types or ()))
    lower = detect_bed_type_detailed(_make_service_info(name=name.lower(), service_uuids=[]))
    assert "ai_bed" not in (lower.bed_type, *(lower.ambiguous_types or ()))


def adaptive_gatt(client: MagicMock, name: str, properties: tuple[str, ...]) -> MagicMock:
    # The shared test client keys notification callbacks by characteristic.
    write = MagicMock(uuid=ADAPTIVE_WRITE, handle=7, properties=properties)
    notify = MagicMock(uuid=ADAPTIVE_NOTIFY, handle=8, properties=("notify",))
    services = MagicMock()
    services.get_service.side_effect = lambda uuid: (
        SimpleNamespace(characteristics=[write, notify]) if uuid == ADAPTIVE_SERVICE else None
    )
    client.services = services
    client.address = ADDRESS
    client._connected_device = BLEDevice(ADDRESS, name, {})
    return write


@pytest.mark.parametrize(("model", "name", "h122"), MODELS)
async def test_setup_entities_send_app_frames_and_show_bed_reports(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_bleak_client,
    monkeypatch, model, name, h122,
):
    write = adaptive_gatt(mock_bleak_client, name, ("write-without-response", "write"))
    real_pause = bed.pause

    async def pause(seconds, *events):
        # Skip the two seconds between a mode's two frames.
        if seconds == 2:
            return any(event.is_set() for event in events)
        return await real_pause(seconds, *events)

    monkeypatch.setattr(bed, "pause", pause)
    evidence, device = _fresh_gate("hci0", -55)
    device.address, device.name = ADDRESS, name
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement",
                        AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    monkeypatch.setattr(config_flow, "read_ble_device_info", AsyncMock())
    monkeypatch.setattr("bleak_retry_connector.establish_connection",
                        AsyncMock(return_value=mock_bleak_client))
    result = await _typed(hass, f"ai_bed:{model}")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _settings_input(
        result, {"name": "Bed", "protocol_variant": model, "ble_device_name": name},
    ))
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["data"]["bed_type"] == "ai_bed"
    assert result["data"]["protocol_variant"] == model
    entry = result["result"]
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert isinstance(coordinator.controller, bed.MpeAdaptiveController)

    registry = er.async_get(hass)
    owned = {
        item.unique_id: item.entity_id for item in registry.entities.values()
        if item.config_entry_id == entry.entry_id
    }

    def entity(domain: str, key: str) -> str | None:
        return next((entity_id for unique_id, entity_id in owned.items()
                     if entity_id.startswith(f"{domain}.") and unique_id.endswith(key)), None)

    # The right mode tiles and countdown exist only on H122; both zone grids on all three.
    assert all(entity("number", f"mpe_{side}_{zone}_firmness") for side in SIDES
               for zone in ADAPTIVE_ZONES)
    for mode in bed.MODES:
        assert entity("switch", f"mpe_left_{mode}")
        assert bool(entity("switch", f"mpe_right_{mode}")) is h122
    assert entity("sensor", "mpe_left_adaptive_countdown")
    assert bool(entity("sensor", "mpe_right_adaptive_countdown")) is h122
    assert entity("select", "mpe_adjustment_mode")

    async def service(domain, action, key, **fields):
        entity_id = entity(domain, key)
        assert entity_id is not None, key
        await hass.services.async_call(domain, action, {"entity_id": entity_id, **fields},
                                       blocking=True)

    sent = mock_bleak_client.write_gatt_char
    sent.reset_mock()
    # The slider rounds to the nearest step of five, as the app's does on release.
    await service("number", "set_value", "mpe_left_shoulder_firmness", value=27)
    await service("number", "set_value", "mpe_right_leg_firmness", value=25)
    await service("switch", "turn_on", "mpe_left_auto")
    await service("switch", "turn_off", "mpe_left_sleep_aid")
    await service("switch", "turn_on", "mpe_left_floating")
    if h122:
        await service("switch", "turn_on", "mpe_right_floating")
    for option in ADJUSTMENT_FRAMES:
        await service("select", "select_option", "mpe_adjustment_mode", option=option)
    device = next(item.device_id for item in registry.entities.values()
                  if item.config_entry_id == entry.entry_id and item.device_id)
    for side in SIDES:
        await hass.services.async_call(const.DOMAIN, "mpe_set_firmness", {
            "device_id": device, "mattress_side": side, **MEMORY,
        }, blocking=True)
    await hass.services.async_call(const.DOMAIN, "mpe_set_sleep_schedule", {
        "device_id": device, "start_time": "22:30", "end_time": "07:15",
    }, blocking=True)
    frames = [
        ZONE_FRAMES["left", "shoulder"][not h122],
        ZONE_FRAMES["right", "leg"][not h122],
        *[MODE_FRAMES["auto", 0, True]] * 2,
        *[MODE_FRAMES["sleep_aid", 0, False]] * 2,
        *[MODE_FRAMES["floating", 0, True]] * 2,
        *([MODE_FRAMES["floating", 1, True]] * 2 if h122 else []),
        *ADJUSTMENT_FRAMES.values(),
        RECALL_FRAMES["left", h122],
        RECALL_FRAMES["right", h122],
        SCHEDULE_FRAME,
    ]
    # Commands write without response because the characteristic offers it.
    assert sent.await_args_list == [call(write, bytes.fromhex(frame), response=False)
                                    for frame in frames]

    # A bed report after the five-second lock replaces the commanded mode states.
    monkeypatch.setattr(bed, "monotonic", lambda: 10**9)
    notify = next(
        args.args[1] for args in mock_bleak_client.start_notify.await_args_list
        if getattr(args.args[0], "uuid", None) == ADAPTIVE_NOTIFY
    )
    for chunk in MONITOR_CHUNKS:
        notify(0, bytearray.fromhex(chunk))
    await hass.async_block_till_done()

    def state(domain, key):
        entity_id = entity(domain, key)
        assert entity_id is not None, key
        return hass.states.get(entity_id).state

    assert state("switch", "mpe_left_auto") == "on"
    assert state("switch", "mpe_left_floating") == "off"
    assert state("sensor", "mpe_left_adaptive_countdown") == "60"
    if h122:
        assert state("switch", "mpe_right_floating") == "on"
        assert state("sensor", "mpe_right_adaptive_countdown") == "120"
    # 8c values in Shoulder, Back, Waist, Lumbar, Hip and Leg order, left then right.
    shown = (15, 25, 35, 40, 45, 30, 50, 55, 65, 70, 75, 60)
    assert tuple(
        float(state("number", f"mpe_{side}_{zone}_firmness")) for side in SIDES for zone in
        ("shoulder", "back", "waist", "lumbar", "hip", "leg")
    ) == shown
    # Readback between the write steps shows as reported, and above 100 as 100.
    monkeypatch.setattr(bed, "monotonic", lambda: 2 * 10**9)
    packet = monitor_packet(bytes.fromhex("8c00250096" + "000f" * 10))
    for pos in range(0, len(packet), 20):
        notify(0, bytearray(packet[pos : pos + 20]))
    await hass.async_block_till_done()
    assert state("number", "mpe_left_shoulder_firmness") == "37.0"
    assert state("number", "mpe_left_back_firmness") == "100.0"
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("model", "name", "h122"), MODELS)
async def test_heartbeat_writes_without_response_every_fifteen_seconds(model, name, h122, monkeypatch):
    client, write = receiver(name=name, model=model, properties=("write",))
    _, controller = await live_controller(client, model, name, bed_type=const.BED_TYPE_AI_BED)
    assert isinstance(controller, bed.MpeAdaptiveController)
    delays = []

    async def pause(seconds, *events):
        delays.append(seconds)
        return len(delays) > 1

    monkeypatch.setattr(bed, "pause", pause)
    try:
        await controller.start_notify()
        while len(delays) < 2:
            await asyncio.sleep(0)
        assert delays == [15, 15]
        assert client.write_gatt_char.await_args_list == [
            call(write, bytes.fromhex(HEARTBEAT_FRAME), response=False),
        ]
        # Ordinary commands use write with response when that is all it offers.
        await controller.set_adjustment("light")
        assert client.write_gatt_char.await_args == call(
            write, bytes.fromhex(ADJUSTMENT_FRAMES["light"]), response=True,
        )
    finally:
        await controller.stop_keepalive()


async def test_mode_reports_wait_out_the_local_selection_lock(monkeypatch):
    client, _ = receiver(name="H122", model="h122")
    coordinator, controller = await live_controller(
        client, "h122", "H122", bed_type=const.BED_TYPE_AI_BED,
    )
    state = coordinator.controller_state
    coordinator.handle_controller_state_updates.side_effect = lambda *updates: state.update(
        (update.key, update.value) for update in updates
    )
    now = [100.0]
    monkeypatch.setattr(bed, "monotonic", lambda: now[0])

    async def pause(seconds, *events):
        return any(event.is_set() for event in events)

    monkeypatch.setattr(bed, "pause", pause)
    try:
        await controller.start_notify()
        notify = client.start_notify.await_args.args[1]

        def report(plaintext: str) -> None:
            packet = monitor_packet(bytes.fromhex(plaintext))
            for pos in range(0, len(packet), 20):
                notify(0, bytearray(packet[pos : pos + 20]))

        report("68 00 00 00")
        assert state["mpe_left_auto"] is False
        await controller.set_adaptive_mode(0, "auto", True)
        assert state["mpe_left_auto"] is True
        now[0] += 4.9
        # The bed has not applied the change yet; its countdown still updates.
        report("68 00 00 00 6c 00 00 1e 00 00 00 00")
        assert state["mpe_left_auto"] is True
        assert state["mpe_left_adaptive_countdown"] == 30
        now[0] += 0.1
        # A report without mode bytes never replays an older mode report.
        report("6c 00 00 3c 00 00 00 00")
        assert state["mpe_left_auto"] is True
        assert state["mpe_left_adaptive_countdown"] == 60
        report("68 00 00 00")
        assert state["mpe_left_auto"] is False
        # An unset FF mode byte fails the app's range gate, countdown included.
        report("68 01 00 ff 6c 00 00 1e 00 00 00 00")
        assert state["mpe_left_auto"] is False
        assert state["mpe_left_adaptive_countdown"] == 60
    finally:
        await controller.stop_keepalive()


async def test_a_different_live_model_is_rejected():
    client, _ = receiver(name="H122", model="m62bs")
    _, controller = await live_controller(client, "m62bs", "M62BS", bed_type=const.BED_TYPE_AI_BED)
    with pytest.raises(BedNotConnectedError):
        await controller.start_notify()
    client.start_notify.assert_not_awaited()
