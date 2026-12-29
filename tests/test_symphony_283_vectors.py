"""Frozen Symphony 2.8.3 packet and submission boundaries."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.app_state_store import app_state_store
from custom_components.adjustable_bed.beds.symphony import state
from custom_components.adjustable_bed.beds.symphony import state_keys as k
from custom_components.adjustable_bed.beds.symphony.controller import NUS, NUS_NOTIFY, NUS_WRITE
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.profiles import symphony as app
from scripts.wire_snapshot import FakeServices
from tests.hold_lease_wire import virtual_clock
from tests.test_symphony import bed

START = datetime(2026, 12, 29, 7, 8, 9, tzinfo=UTC)
LEGACY_MASSAGE_ACTIVE = bytes.fromhex("a50b000002580302040000000000000000")
SOUNDWAVE_MASSAGE_IDLE = bytes.fromhex("2a000006810b00c261000003005902b004")


@pytest.mark.parametrize(
    ("variant", "previous", "manufacturer", "saved", "selected", "expected"),
    [
        ("auto", 3, {}, None, 6, True),
        ("auto", 5, {89: b"\x00\x00\x00\x00\x05"}, None, 6, True),
        ("auto", 3, {}, False, 6, False),
        ("6", 3, {}, None, 6, False),
        ("3", 3, {}, None, 3, True),
    ],
)
async def test_smartbed466_preserves_the_saved_auto_child_preference(
    hass, variant, previous, manufacturer, saved, selected, expected
):
    address = "AA:BB:CC:01:02:03"
    entry = MockConfigEntry(domain=DOMAIN, data={
        "address": address, "name": "Symphony", "bed_type": "symphony",
        "product_type": "14", "protocol_variant": variant, "ble_device_name": "SMARTBED466",
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    store = app_state_store(hass, address)
    old_slot = f"symphony:symphony_14_{previous}"
    new_slot = "symphony:symphony_14_6"
    await store.async_slot(old_slot)
    store.update(old_slot, {"child": True})
    current = {} if saved is None else {"child": saved}
    if current:
        store.update(new_slot, current)

    await create_controller(coordinator, "symphony", variant, None)
    assert await store.async_slot(new_slot) == current
    controller = await create_controller(
        coordinator, "symphony", variant, AsyncMock(), "SMARTBED466",
        manufacturer_data=manufacturer,
    )
    await coordinator._async_restore_app_state(controller)
    assert controller.persisted_app_state_key == f"symphony_14_{selected}"
    assert controller.persisted_app_state == {"child": expected}
    assert await store.async_slot(old_slot) == {"child": True}
    assert await store.async_slot(new_slot) == ({"child": expected} if selected == 6 else current)
    assert entry.data["protocol_variant"] == variant
    await coordinator.async_shutdown()


def _set_child_mode(ctrl) -> None:
    ctrl._coordinator.capability_controller = ctrl
    child = next(s for s in ctrl.controller_switch_specs if s.key == "symphony_child_mode")
    assert child.local_set_fn is not None
    child.local_set_fn(True)


@pytest.mark.parametrize("action", ("move", "flat", "vibration", "speaker_volume"))
async def test_queued_rtg_bed_controls_recheck_child_mode_under_the_ble_lock(action):
    ctrl = bed("17", 8)
    ctrl._coordinator.record_command_trace = Mock()
    ctrl._link.write_gatt_char = AsyncMock()
    controls = {
        "move": lambda: ctrl.hold_control("head_up", 1000),
        "flat": lambda: ctrl.recall("flat"),
        "vibration": lambda: ctrl.massage_action("bed_on"),
        "speaker_volume": lambda: ctrl.set_speaker_volume(6),
    }
    with virtual_clock():
        async with ctrl.ble_lock:
            task = asyncio.create_task(controls[action]())
            await asyncio.sleep(0)
            assert not task.done()
            _set_child_mode(ctrl)
        with pytest.raises(ValueError, match="child mode"):
            await task
        releases = ["aa000001010400000000", "aa0000010200"]
        assert [call.args[1].hex() for call in ctrl._link.write_gatt_char.await_args_list] == (
            releases if action in ("move", "vibration") else []
        )
        ctrl._link.write_gatt_char.reset_mock()
        await ctrl.stop_all()
        assert [call.args[1].hex() for call in ctrl._link.write_gatt_char.await_args_list] == releases


@pytest.mark.parametrize("product", ("14", "17"))
async def test_prompt_unmute_rechecks_child_mode_after_volume_ack(product):
    ctrl = bed(product, 8)
    ctrl._coordinator.record_command_trace = Mock()
    ctrl._notify(ctrl._generation, ctrl._link, SOUNDWAVE_MASSAGE_IDLE)

    async def write(_char, _frame, *, response):
        assert response
        _set_child_mode(ctrl)

    ctrl._link.write_gatt_char = AsyncMock(side_effect=write)
    with pytest.raises(ValueError, match="child mode"):
        await ctrl.set_prompt_volume(6)
    assert [call.args[1].hex() for call in ctrl._link.write_gatt_char.await_args_list] == [
        "aa0000060d020006"
    ]


@pytest.mark.parametrize("selector", (4, 6, 8, 9))
@pytest.mark.parametrize("during_ack", (False, True))
async def test_rtg4200_reconciles_an_identical_vibration_report(selector, during_ack):
    ctrl = bed("17", selector)
    ctrl._coordinator.record_command_trace = Mock()
    values = ctrl._coordinator.controller_state
    key = k.BED_MASSAGE if ctrl.app.sonic else k.MASSAGE
    idle = bytes.fromhex("f4fe16" + "00" * 19 if selector == 4 else "a50b" + "00" * 15)

    def notify(packet):
        ctrl._notify(ctrl._generation, ctrl._link, packet)

    notify(idle)
    assert values[key] is False

    async def write(_char, _frame, *, response):
        assert response
        if during_ack and ctrl._link.write_gatt_char.await_count == 1:
            notify(idle)

    ctrl._link.write_gatt_char = AsyncMock(side_effect=write)
    with virtual_clock():
        await ctrl.massage_action("bed_on" if ctrl.app.sonic else "on")
    assert values[key] is (not during_ack)
    notify(idle[:8])
    assert values[key] is (not during_ack)
    notify(idle)
    assert values[key] is False
    assert state.legacy_massage(ctrl.app, idle, 1, ctrl._old_massage[1]) is None


@pytest.mark.parametrize("product", ("16", "17"))
@pytest.mark.parametrize("contention", ("none", "clock", "clock_and_query"))
@pytest.mark.parametrize(
    ("selector", "clocks", "query"),
    [
        (4, ["e780017e0b1d070809d9"] * 2, "e180039b"),
        (6, ["07041a0b1d02070809"], "00c0"),
        (8, ["aa00000301071a0c1d02070809"], "00c0"),
        (9, ["aa00000301071a0c1d02070809"], "00c0"),
    ],
)
async def test_rtg_alarm_entry_writes_at_three_distinct_boundaries(
    product, selector, clocks, query, contention
):
    ctrl = bed(product, selector)
    ctrl._coordinator.record_command_trace = Mock()
    refresh = next(b for b in ctrl.controller_button_specs if b.key == "symphony_alarm_refresh")
    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=START):
        loop = asyncio.get_running_loop()
        start = loop.time()
        writes = []

        async def write(_char, frame, *, response):
            assert response
            writes.append((round((loop.time() - start) * 1000), frame.hex()))
            if contention != "none":
                await asyncio.sleep(0.04)

        async def delay_first_query():
            await asyncio.sleep(0.59)
            async with ctrl._ble_lock:
                await asyncio.sleep(0.16)

        ctrl._link.write_gatt_char = write
        if contention == "none":
            await refresh.press_fn(ctrl)
            assert writes == [*((200, clock) for clock in clocks), (300, query), (400, query)]
            return

        async with ctrl._ble_lock:
            refresh_task = asyncio.create_task(refresh.press_fn(ctrl))
            query_blocker = (
                asyncio.create_task(delay_first_query())
                if contention == "clock_and_query"
                else None
            )
            await asyncio.sleep(0.5)
            assert not writes
        await refresh_task
        if query_blocker is not None:
            await query_blocker

    clock_times = [500] if len(clocks) == 1 else [500, 540]
    first_query = 750 if contention == "clock_and_query" else clock_times[-1] + 100
    assert writes == [
        *zip(clock_times, clocks, strict=True),
        (first_query, query),
        (first_query + 100, query),
    ]


@pytest.mark.parametrize("product", ("16", "17"))
@pytest.mark.parametrize("selector", (4, 6))
@pytest.mark.parametrize("enabled", (False, True))
async def test_rtg_alarm_queries_follow_the_write_deadline(product, selector, enabled):
    ctrl = bed(product, selector)
    ctrl._coordinator.record_command_trace = Mock()
    query = "e180039b" if selector == 4 else "00c0"
    alarm = {
        (4, True): "ed8003071e3e1c000000000000000010",
        (4, False): "ed80030000000000000000000000008f",
        (6, True): "07053e09071e000101",
        (6, False): "070500000000000000",
    }[selector, enabled]
    with virtual_clock():
        loop = asyncio.get_running_loop()
        start = loop.time()
        writes = []

        async def write(_char, frame, *, response):
            assert response
            writes.append((round((loop.time() - start) * 1000), frame.hex()))
            if frame.hex() == alarm:
                await asyncio.sleep(0.04)

        ctrl._link.write_gatt_char = write
        async with ctrl._ble_lock:
            task = asyncio.create_task(
                ctrl.set_alarm(enabled=enabled, hour=7, minute=30, week=62, mode="flat")
            )
            await asyncio.sleep(0.5)
            assert not writes
        await task
    assert writes == [(500, alarm), *([(800, query)] * (2 if enabled else 1))]


@pytest.mark.parametrize("product", ("10", "15"))
@pytest.mark.parametrize("side", ("left", "right"))
async def test_selector_six_refresh_rereads_the_alarm_query(product, side):
    ctrl = bed(product, 6)
    refresh = next(b for b in ctrl.controller_button_specs if b.key == "symphony_refresh")
    with virtual_clock():
        loop = asyncio.get_running_loop()
        start = loop.time()
        writes = []

        async def write(frame):
            writes.append((round((loop.time() - start) * 1000), frame.hex()))

        ctrl.write_command = write
        with ctrl.side_scope(side):
            await refresh.press_fn(ctrl)
    assert writes == [(0, "00b0"), (0, "00c0"), (300, "00c0"), (300, "00c0")]


@pytest.mark.parametrize("product", ("16", "17"))
@pytest.mark.parametrize(
    ("literal", "expected"),
    [
        ("a50c0e003e09071e0001", state.Alarm(True, 62, 9, 7, 30)),
        ("a50c0e00000000000001", state.Alarm(False, 0)),
        ("ed8003071e3e1c000001", None),
        ("a50c0f00000000000001", None),
        ("a50c0e", None),
    ],
)
def test_rtg_alarm_notification_predicates(product, literal, expected):
    profile = app.SymphonyProfile(app.PRODUCTS[product], 4)
    assert state.alarm(profile, bytes.fromhex(literal), 1) == expected


@pytest.mark.parametrize(
    ("literal", "side", "expected"),
    [
        ("a50b000002580302000000012c040800", 1, state.Massage(True, 2, 3, 3, 3)),
        ("a50b000002580302000000012c040800", 2, state.Massage(True, 1, 4, 5, 5)),
        ("a50b0000000003000000000000040000", 1, state.Massage(False, 0, 3, 0, 0)),
        ("a50b000002580302000000012c04", 1, state.Massage(True, 2, 3, 3, 3)),
        ("a50b000002580302000000012c04", 2, None),
    ],
)
def test_rtg_massage_readback_uses_the_selected_record(literal, side, expected):
    assert (
        state.legacy_massage(
            app.SymphonyProfile(app.PRODUCTS["17"], 6), bytes.fromhex(literal), side
        )
        == expected
    )


@pytest.mark.parametrize(
    ("product", "selector", "valid", "short", "malformed"),
    [
        (
            "0",
            3,
            "a50b000002580302040000000000000000",
            "a50b00000000000000",
            "a50a000000000000000000000000000000",
        ),
        (
            "10",
            6,
            "a50b000002580302000000012c040800",
            "a50b000000000000000000012c04",
            "a50a000000000000000000012c040800",
        ),
        (
            "17",
            4,
            "f4fe1600000000000000000305000000000000020004",
            "f4fe16000000000000000000000000000000000000",
            "f4fe1500000000000000000000000000000000000000",
        ),
        (
            "17",
            6,
            "a50b000002580302000000012c040800",
            "a50b000000000000000000012c",
            "a50a000000000000000000012c040800",
        ),
    ],
)
def test_bad_massage_followups_preserve_the_last_valid_report(
    product, selector, valid, short, malformed
):
    ctrl = bed(product, selector)
    ctrl._notify(ctrl._generation, ctrl._link, bytes.fromhex(valid))
    expected = dict(ctrl._coordinator.controller_state)
    assert expected[k.MASSAGE] is True and expected[k.TIMER] == 20
    for packet in (short, malformed):
        ctrl._notify(ctrl._generation, ctrl._link, bytes.fromhex(packet))
        assert ctrl._coordinator.controller_state == expected
        assert ctrl._old_massage[1] == bytes.fromhex(valid)


def test_short_initial_massage_report_does_not_block_a_valid_followup():
    profile = app.SymphonyProfile(app.PRODUCTS["0"], 3)
    initial = bytes.fromhex("a50b00000258030204")
    followup = bytes.fromhex("a50b000000000000000000000000000000")
    assert state.legacy_massage(profile, initial, 1) == state.Massage(True, 2, 3, 3, None)
    assert state.legacy_massage(profile, followup, 1, initial) == state.Massage(False, 0, 0, 0, None)
    split = app.SymphonyProfile(app.PRODUCTS["10"], 6)
    assert state.legacy_massage(split, bytes.fromhex("a50b000002580302000000012c04"), 1) is None


def test_rtg_accepts_a_complete_short_left_massage_followup():
    ctrl = bed("17", 6)
    ctrl._notify(ctrl._generation, ctrl._link, bytes.fromhex("a50b000002580302000000012c040800"))
    ctrl._notify(ctrl._generation, ctrl._link, bytes.fromhex("a50b000000000100000000012c04"))
    values = ctrl._coordinator.controller_state
    assert values[k.MASSAGE] is False and values[k.TIMER] == 0 and values[k.WAVE] == 1


@pytest.mark.parametrize("product", ("0", "14"))
def test_released_selector8_massage_uses_the_last_report_from_either_format(product):
    ctrl = bed(product, 8)
    values = ctrl._coordinator.controller_state

    def notify(packet):
        ctrl._notify(ctrl._generation, ctrl._link, packet)

    notify(LEGACY_MASSAGE_ACTIVE)
    assert (values[k.MASSAGE], values[k.TIMER], values[k.WAVE]) == (True, 20, 3)
    for malformed in (
        SOUNDWAVE_MASSAGE_IDLE[:-1],
        SOUNDWAVE_MASSAGE_IDLE.replace(b"\x06\x81\x0b", b"\x06\x81\x00"),
    ):
        notify(malformed)
        assert (values[k.MASSAGE], values[k.TIMER], values[k.WAVE]) == (True, 20, 3)
        assert ctrl._old_massage[1] == LEGACY_MASSAGE_ACTIVE

    notify(SOUNDWAVE_MASSAGE_IDLE)
    assert (values[k.MASSAGE], values[k.TIMER], values[k.WAVE]) == (False, 0, 0)
    assert (values[k.SPEAKER_VOLUME], values[k.PROMPT_VOLUME]) == (12, 6)
    notify(LEGACY_MASSAGE_ACTIVE[:9])
    assert (values[k.MASSAGE], values[k.TIMER], values[k.WAVE]) == (False, 0, 0)

    notify(LEGACY_MASSAGE_ACTIVE)
    assert (values[k.MASSAGE], values[k.TIMER], values[k.WAVE]) == (True, 20, 3)
    assert (values[k.SPEAKER_VOLUME], values[k.PROMPT_VOLUME]) == (12, 6)


def test_rtg4200_selector8_keeps_mixed_massage_updates_independent():
    ctrl = bed("17", 8)
    values = ctrl._coordinator.controller_state

    def notify(packet):
        ctrl._notify(ctrl._generation, ctrl._link, packet)

    notify(LEGACY_MASSAGE_ACTIVE)
    notify(SOUNDWAVE_MASSAGE_IDLE)
    assert (values[k.BED_MASSAGE], values[k.BED_TIMER], values[k.BED_WAVE]) == (True, 20, 3)
    assert (values[k.MASSAGE], values[k.TIMER], values[k.WAVE]) == (False, 0, 0)
    assert ctrl._old_massage[1] == LEGACY_MASSAGE_ACTIVE

    notify(bytes.fromhex("2a000006810b0024360000040058025902"))
    notify(bytes.fromhex("a50b000000000000000000000000000000"))
    assert (values[k.BED_MASSAGE], values[k.BED_TIMER], values[k.BED_WAVE]) == (False, 0, 0)
    assert (values[k.MASSAGE], values[k.TIMER], values[k.WAVE]) == (True, 20, 4)


@pytest.mark.parametrize(
    ("selector", "expected"),
    [
        (6, ("00b0", "00b0", "00b0")),
        (8, ("00b0", "00b0", "2a0000068100", "2a0000068100")),
        (9, ("00b0", "2a0000078100", "2a0000068100")),
    ],
)
async def test_connected_settings_queries(selector, expected):
    ctrl = bed("17", selector)
    ctrl.write_command = AsyncMock()
    spec = next(b for b in ctrl.controller_button_specs if b.key == "symphony_refresh_settings")
    with virtual_clock():
        await spec.press_fn(ctrl)
    assert tuple(call.args[0].hex() for call in ctrl.write_command.await_args_list) == expected


@pytest.mark.parametrize(
    ("services", "characteristic"),
    [
        ({NUS: [NUS_WRITE, NUS_NOTIFY]}, NUS_NOTIFY),
        (
            {
                "0000ffe5-0000-1000-8000-00805f9b34fb": ["0000ffe9-0000-1000-8000-00805f9b34fb"],
                "0000ffe0-0000-1000-8000-00805f9b34fb": ["0000ffe4-0000-1000-8000-00805f9b34fb"],
            },
            "0000ffe4-0000-1000-8000-00805f9b34fb",
        ),
    ],
)
@pytest.mark.parametrize("second_fails", (False, True))
async def test_notify_failure_retries_once_on_the_selected_transport(
    services, characteristic, second_fails
):
    ctrl = bed("16", 6)
    properties = {chars[0]: ["write"] for chars in services.values()}
    properties[characteristic] = ["notify"]
    client = ctrl.client
    client.services = FakeServices({"services": services, "properties": properties})
    client.start_notify = AsyncMock()
    with virtual_clock():
        loop = asyncio.get_running_loop()
        start = loop.time()
        attempts = []

        async def subscribe(reader, _receive):
            assert reader.uuid == characteristic
            attempts.append(round((loop.time() - start) * 1000))
            if len(attempts) == 1 or second_fails:
                raise BleakError("notify failed")

        client.start_notify.side_effect = subscribe
        if second_fails:
            with pytest.raises(BleakError, match="notify failed"):
                await ctrl.start_notify()
            assert not ctrl._ready
        else:
            await ctrl.start_notify()
            assert ctrl._ready
    assert attempts == [0, 1000]


async def test_restart_of_a_live_subscription_disables_then_reenables_after_one_second():
    ctrl = bed("16", 6)
    client = ctrl.client
    client.services = FakeServices(
        {
            "services": {NUS: [NUS_WRITE, NUS_NOTIFY]},
            "properties": {NUS_WRITE: ["write"], NUS_NOTIFY: ["notify"]},
        }
    )
    client.start_notify = AsyncMock()
    await ctrl.start_notify()

    with virtual_clock():
        loop = asyncio.get_running_loop()
        start = loop.time()
        events = []

        async def disable(reader):
            events.append((reader.uuid, "disable", round((loop.time() - start) * 1000)))

        async def enable(reader, _receive):
            events.append((reader.uuid, "enable", round((loop.time() - start) * 1000)))

        client.stop_notify = AsyncMock(side_effect=disable)
        client.start_notify.side_effect = enable
        await ctrl.start_notify()
        assert ctrl._ready
    assert events == [(NUS_NOTIFY, "disable", 0), (NUS_NOTIFY, "enable", 1000)]


@pytest.mark.parametrize(
    ("literal", "expected"),
    [
        ("2a000006810b00c869000003005902b004", state.Massage(True, 2, 3, 3, 3, False, 6, True, 12)),
        ("2a000006810b00f455010004204b006001", state.Massage(True, 0, 0, 1, 1, True, 5, False, 15)),
        (
            "2a000006810b00c2640000030000000000",
            state.Massage(False, 0, 3, 0, 1, False, 6, True, 12),
        ),
        (
            "2a000006810b00c261000003005902b004",
            state.Massage(False, 0, 0, 0, 0, False, 6, True, 12),
        ),
        ("2a000006810000c869000003005902b004", None),
        ("2a000006810b00c869000003005902b0", None),
    ],
)
def test_soundwave_reply_fields_and_malformed_boundaries(literal, expected):
    assert state.soundwave(bytes.fromhex(literal)) == expected


@pytest.mark.parametrize(
    ("action", "volume", "muted", "frames"),
    [
        ("down", 2, False, ["aa0000060d020000", "2a0000068100"]),
        ("mute", 9, False, ["aa0000060d020006", "aa00000609020002", "2a0000068100"]),
        ("up", 14, True, ["aa0000060d02000f", "aa00000609020003", "2a0000068100"]),
        ("up", 5, False, ["aa0000060d020008", "2a0000068100"]),
    ],
)
async def test_prompt_controls_consume_readback(action, volume, muted, frames):
    ctrl = bed("17", 8)
    reply = bytearray.fromhex("2a000006810b00c869000003005902b004")
    reply[8] = (volume << 4) | 9
    reply[12] = 0 if muted else 16
    ctrl._notify(ctrl._generation, ctrl._link, reply)
    ctrl.write_command = AsyncMock()
    spec = next(b for b in ctrl.controller_button_specs if b.key == f"symphony_prompt_{action}")
    await spec.press_fn(ctrl)
    assert [call.args[0].hex() for call in ctrl.write_command.await_args_list] == frames


def test_speaker_setter_keeps_the_full_codec_field():
    assert app.speaker_volume(31).hex() == "aa0000060402001f"
