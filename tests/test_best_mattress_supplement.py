"""Signed Best Mattress save, layout, accessory and callback routes through HA."""

import asyncio
from datetime import time

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.best_mattress_power import protocol
from custom_components.adjustable_bed.beds.best_mattress_power.accessories import (
    FOOT_GEAR,
    HEAD_GEAR,
    SPEAKER_BLE,
    SPEAKER_PLAY,
    SPEAKER_USB,
)
from custom_components.adjustable_bed.codec import richmat
from custom_components.adjustable_bed.command_scheduler import CommandKind
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.errors import BedCommandTimedOutError
from custom_components.adjustable_bed.profiles import best_mattress
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from scripts.wire_beds.best_mattress_power import _PROBES
from tests.hold_lease_wire import virtual_clock
from tests.test_best_mattress_power import BED, NR, NR_WRITE, W1, W1_NOTIFY, W1_WRITE, gatt
from tests.test_richmat_classic_transport import Services, channel


@pytest.fixture
async def install_best(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    monkeypatch,
):
    monkeypatch.setattr(best_mattress, "WRITE_MS", 1)
    entries = []

    async def install(product, version=0, *, light_reply=True):
        writer, notifier = channel(W1_WRITE, "write"), channel(W1_NOTIFY, "notify")
        mock_bleak_client.services = Services([gatt(W1, writer, notifier)])
        notify = None
        detection_reply = False

        def report(frame):
            nonlocal detection_reply
            assert notify is not None
            if frame == "6e90c101c0":
                detection_reply = True
            notify(notifier, bytearray.fromhex(frame))

        async def subscribe(characteristic, callback):
            nonlocal notify
            assert characteristic is notifier
            notify = callback
            report("6e900001ff" if version == 1 else "6e900000fe")

        async def write(characteristic, data, *, response):
            assert characteristic is writer and response
            if data == _PROBES[0]:
                report("6e09010078")
            elif data == _PROBES[1] and light_reply:
                report("6e0e00037f")
            elif data == _PROBES[7] and detection_reply:
                report("6e90c101c0")
            elif data == bytes.fromhex("6e20090d01000000a5"):
                report("6e20090d01020001a8")
                report("6e20090d08020001af")
                report("6e20160d0702010101161e0700890102191a1b1c00ee")
            elif data == bytes.fromhex("6e9aa000a8"):
                report("6e90502977")
            elif data == _PROBES[5] and product == "CFRM":
                report("6e2100008f")
            elif data == bytes.fromhex("6e2008060000009c") and product == "CFRM":
                report("6e20090601020001a1")

        mock_bleak_client.start_notify.side_effect = subscribe
        mock_bleak_client.write_gatt_char.side_effect = write

        entry = MockConfigEntry(
            domain=DOMAIN,
            version=5,
            minor_version=6,
            title="Best Mattress",
            data={
                "address": "AA:BB:CC:DD:EE:FF",
                "name": "Best Mattress",
                "bed_type": BED,
                "protocol_variant": product,
                "connection_mode": "always",
                "motor_pulse_count": 1,
                "has_massage": True,
            },
        )
        entry.add_to_hass(hass)
        entries.append(entry)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        runtime = loaded_runtime(hass, entry.entry_id)
        registry = er.async_get(hass)
        rows = er.async_entries_for_config_entry(registry, entry.entry_id)
        device = next(row.device_id for row in rows if row.domain == "cover")

        def entity(domain, suffix):
            row = next(
                row for row in rows if row.domain == domain and row.unique_id.endswith(suffix)
            )
            return row.entity_id

        async def call(domain, action, suffix=None, **data):
            if suffix is not None:
                data["entity_id"] = entity(domain, suffix)
            elif domain == DOMAIN and "entity_id" not in data:
                data["device_id"] = device
            await hass.services.async_call(domain, action, data, blocking=True)

        def take():
            frames = [c.args[1].hex() for c in mock_bleak_client.write_gatt_char.call_args_list]
            mock_bleak_client.write_gatt_char.reset_mock()
            return frames

        return runtime, call, take, report, rows

    yield install
    for entry in entries:
        await hass.config_entries.async_unload(entry.entry_id)


def test_saved_catalogue_keeps_exact_routes_and_filters():
    models = best_mattress.MODELS
    assert len(models) == 1204
    assert "none" not in models
    assert models["VORM"].presets != models["V0RM"].presets
    assert models["PCRN"].normal_axes["legs"] == (0x26, None)
    assert not any(
        item.name in {"Massage1Instensity", "Massage2Instensity"} for item in models["BGRM"].massage
    )
    assert "head_feet" in models["CERM"].version_one_axes
    assert set(models["CERN"].version_one_axes) == {"back"}
    assert {key for key, model in models.items() if "blanket" in model.capabilities} == {"HMRN"}
    assert {
        key
        for key, model in models.items()
        if any(item.name == "MusicSwitchSoundTrack" for item in model.massage)
    } == {"D1RN", "E2RN", "ENRN"}
    assert [item.key for item in models["QLRN_split_head"].motor_utilities].count(0xBC) == 1
    assert not any(item.key == 0xBC for item in models["QLRN"].motor_utilities)
    assert models["QSRN_split_head"].sides == (0, 1)
    assert models["QSRN"].sides == (0,)
    assert models["BGRN"].sides == (0, 1)
    assert models["KWRM"].sides == (0, 1, 2)
    assert 0x89 not in {item.key for item in models["MTRN"].presets}


@pytest.mark.parametrize(
    ("product", "suffix", "literal"),
    [
        ("V0RM", "RelieveZeroGravitySetting", "6e010062d1"),
        ("MQRN", "CoaxingSleepMode", "6e010086f5"),
        ("MTRN", "CoaxingSleepMode", "6e010086f5"),
    ],
)
async def test_stock_extra_presets_have_no_save(install_best, product, suffix, literal):
    _, call, take, _, rows = await install_best(product)
    take()
    row = next(row for row in rows if row.unique_id.endswith(suffix))
    assert not any(entry.unique_id.endswith("save_" + suffix) for entry in rows)
    if product == "V0RM":
        with pytest.raises(ServiceValidationError):
            await call("button", "press", suffix)
        await call(DOMAIN, "press_confirmed", entity_id=row.entity_id, confirmed=True)
    else:
        await call("button", "press", suffix)
    assert take() == [literal]


async def test_repeat_alarm_uses_explicit_confirmed_slot(install_best):
    runtime, call, take, report, _ = await install_best("MQRN")
    take()
    payload = {
        "slot": 3,
        "time": "07:30:00",
        "wake_action": "anti_snore",
        "weekdays": ["monday", "friday"],
        "enabled": True,
    }
    with pytest.raises(ServiceValidationError, match="overwritten"):
        await call(DOMAIN, "set_alarm", **payload)
    assert take() == []
    await call(DOMAIN, "set_alarm", confirm_slot_overwrite=True, **payload)
    assert take() == ["6e200d0501010300071e468999"]
    report("6e200d0501020300071e46899a")
    assert runtime.controller.protocol_diagnostics["repeat_alarms"] == {3: (7, 30, 70, 137)}
    await call(DOMAIN, "set_alarm", slot=3, enabled=False)
    assert take() == ["6e200805020103a1"]


async def test_hmrn_blanket_reply_gates_controls_and_restores_schedule(install_best):
    runtime, call, take, _, _ = await install_best("HMRN")
    startup = take()
    assert "6e20090d01000000a5" in startup
    assert all(frame[:10] != "6e20080603" for frame in startup)
    await call("switch", "turn_on", "_best_mattress_blanket_anti_freezing")
    assert take() == ["6e20090d08010005b2"]
    await call(DOMAIN, "best_mattress_blanket", operation="delay", enabled=True, minutes=5)
    assert take() == ["6e200b0d02010001012cd7"]
    await call(
        DOMAIN, "best_mattress_blanket", operation="condition", mode="cool", zone_a=25, zone_b=25
    )
    assert take() == ["6e200b0d050100011919df"]
    await call(DOMAIN, "best_mattress_blanket_sleep", operation="restore", zone="a")
    assert take() == ["6e20150d0701010117000700f9010514151716002d"]
    schedule = runtime.controller.protocol_diagnostics["blanket_schedule_1"]
    assert schedule["temperatures"] == (25, 25, 25, 25)


async def test_blanket_restore_reads_the_current_zone_at_the_writer(install_best):
    runtime, call, take, report, _ = await install_best("HMRN")
    take()
    report("6e20160d070201010217000700f9010526242325006d")
    assert runtime.controller.protocol_diagnostics["blanket_schedule_1"]["enabled"] is True
    async with runtime.controller.ble_lock:
        restore = asyncio.create_task(call(DOMAIN, "best_mattress_blanket_sleep", operation="restore", zone="a"))
        await asyncio.sleep(0.025)
        assert not restore.done() and take() == []
        report("6e20160d070201000117000700f9010514151716002f")
    await restore
    assert take() == ["6e20150d0701010017000700f9010514151716002c"]


async def test_saved_split_head_routes_current_side_and_sync(install_best):
    runtime, call, take, _, _ = await install_best("QLRN_split_head")
    take()
    await call("select", "select_option", "_best_mattress_side", option="1")
    assert runtime.controller.selected_command_target == "right"
    await call("cover", "open_cover", "_back")
    assert take() == ["6e01012494", "6e01016ede"]
    await call("button", "press", "_preset_zero_g")
    assert take() == ["6e010145b5"]


async def test_queued_split_preset_keeps_admitted_side(install_best):
    runtime, call, take, _, _ = await install_best("QLRN_split_head")
    take()
    entered, release = asyncio.Event(), asyncio.Event()

    async def occupy(_controller):
        entered.set()
        await release.wait()

    blocker = asyncio.create_task(runtime.async_execute_controller_command(occupy, kind=CommandKind.SAFETY))
    await entered.wait()
    preset = asyncio.create_task(call("button", "press", "_preset_zero_g"))
    try:
        async with asyncio.timeout(1):
            while not runtime.command_scheduler.has_pending:
                await asyncio.sleep(0)
        await call("select", "select_option", "_best_mattress_side", option="1")
    finally:
        release.set()
        await asyncio.gather(blocker, preset)
    assert take() == ["6e010045b4"]
    await call("button", "press", "_preset_zero_g")
    assert take() == ["6e010145b5"]


async def test_split_hold_releases_its_original_side(install_best, monkeypatch):
    runtime, call, take, _, _ = await install_best("QLRN_split_head")
    take()
    monkeypatch.setattr(best_mattress, "WRITE_MS", 100)
    runtime.controller._last_write = None
    lease = {"hold_owner": "card", "hold_generation": 1}
    with virtual_clock():
        hold = asyncio.create_task(call(
            DOMAIN, "timed_move", motor="back", direction="up", duration_ms=500, **lease,
        ))
        await asyncio.sleep(0.15)
        assert take() == ["6e01002493"]
        await call("select", "select_option", "_best_mattress_side", option="1")
        await call(DOMAIN, "stop_all", **lease)
        await hold
        assert take() == ["6e01006edd"]


async def test_bare_reconnect_cannot_inherit_split_target(install_best, mock_bleak_client):
    runtime, call, take, _, _ = await install_best("QLRN_split_head")
    await call("select", "select_option", "_best_mattress_side", option="1")
    await runtime.async_disconnect(reason="idle_timeout", serialize_with_commands=True)
    writer = channel(NR_WRITE, "write")
    notifier = channel("6e400003-b5a3-f393-e0a9-e50e24dcca9e", "notify")
    mock_bleak_client.services = Services([gatt(NR, writer, notifier)])

    async def subscribe(characteristic, receive):
        assert characteristic is notifier
        receive(notifier, bytearray.fromhex("6e900000fe"))

    mock_bleak_client.start_notify.side_effect = subscribe
    mock_bleak_client.write_gatt_char.side_effect = None
    take()
    with pytest.raises(ServiceValidationError):
        await call("cover", "open_cover", "_back")
    assert "24" not in take()


@pytest.mark.parametrize("writer_wait", [0, 0.28])
async def test_minimum_timed_move_keeps_full_motion_window(
    install_best, monkeypatch, mock_bleak_client, writer_wait,
):
    runtime, call, take, _, _ = await install_best("BFRM")
    take()
    monkeypatch.setattr(best_mattress, "WRITE_MS", 100)
    runtime.controller._last_write = None
    original_write = mock_bleak_client.write_gatt_char.side_effect
    submitted = []

    async def record_write(characteristic, data, *, response):
        submitted.append(asyncio.get_running_loop().time())
        await original_write(characteristic, data, response=response)

    mock_bleak_client.write_gatt_char.side_effect = record_write
    with virtual_clock() as clock:
        start = clock.now
        async with runtime.controller.ble_lock:
            move = asyncio.create_task(call(DOMAIN, "timed_move", motor="back", direction="up", duration_ms=100))
            if writer_wait:
                await asyncio.sleep(writer_wait)
                assert take() == []
                assert not move.done()
        await move
    assert take() == ["6e01002493", "6e01006edd"]
    first = start + max(0.1, writer_wait)
    assert submitted == pytest.approx([first, first + 0.1])


@pytest.mark.parametrize("interrupt", ["cancel", "stop"])
async def test_interrupted_minimum_timed_move_cannot_start_after_writer_unlock(
    install_best, monkeypatch, interrupt,
):
    runtime, call, take, _, _ = await install_best("BFRM")
    take()
    monkeypatch.setattr(best_mattress, "WRITE_MS", 100)
    runtime.controller._last_write = None
    with virtual_clock():
        async with runtime.controller.ble_lock:
            move = asyncio.create_task(call(DOMAIN, "timed_move", motor="back", direction="up", duration_ms=100))
            await asyncio.sleep(0.28)
            assert not move.done() and take() == []
            stop = None
            if interrupt == "cancel":
                move.cancel()
            else:
                stop = asyncio.create_task(call(DOMAIN, "stop_all"))
            await asyncio.sleep(0.025)
        if stop is None:
            with pytest.raises(asyncio.CancelledError):
                await move
            assert take() == []
        else:
            await stop
            await move
            assert take() == ["6e01006edd"]


@pytest.mark.parametrize("stalled", ["late backend error", "movement", "release"])
async def test_timed_move_reports_backend_failures_and_bounds_stop(
    install_best, monkeypatch, mock_bleak_client, stalled,
):
    runtime, call, take, _, _ = await install_best("BFRM")
    take()
    monkeypatch.setattr(best_mattress, "WRITE_MS", 100)
    runtime.controller._last_write = None
    move_frame = bytes.fromhex("6e01002493")
    stop_frame = bytes.fromhex("6e01006edd")
    submitted = []

    async def write(_characteristic, data, *, response):
        submitted.append((asyncio.get_running_loop().time(), data))
        if stalled == "late backend error" and data == move_frame:
            await asyncio.sleep(0.25)
            raise TimeoutError("bed acknowledgement timed out")
        if (stalled, data) in (("movement", move_frame), ("release", stop_frame)):
            await asyncio.sleep(3)

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock() as clock:
        start = clock.now
        async with asyncio.timeout(2):
            with pytest.raises(BedCommandTimedOutError):
                await call(DOMAIN, "timed_move", motor="back", direction="up", duration_ms=100)
        assert clock.now - start < 1.5
    assert [frame for _, frame in submitted] == [move_frame, stop_frame]
    if stalled == "late backend error":
        assert submitted[1][0] - submitted[0][0] == pytest.approx(0.25)


@pytest.mark.parametrize(("ack_delay", "error"), [
    (0.25, asyncio.CancelledError),
    (3, BedCommandTimedOutError),
])
async def test_cancelled_timed_move_bounds_in_flight_write_before_stop(
    install_best, monkeypatch, mock_bleak_client, ack_delay, error,
):
    runtime, call, take, _, _ = await install_best("BFRM")
    take()
    monkeypatch.setattr(best_mattress, "WRITE_MS", 100)
    runtime.controller._last_write = None
    started, stopped = asyncio.Event(), asyncio.Event()
    submitted = []

    async def write(_characteristic, data, *, response):
        submitted.append((asyncio.get_running_loop().time(), data.hex()))
        if data == bytes.fromhex("6e01002493"):
            started.set()
            await asyncio.sleep(ack_delay)
        elif data == bytes.fromhex("6e01006edd"):
            stopped.set()

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        move = asyncio.create_task(call(DOMAIN, "timed_move", motor="back", direction="up", duration_ms=500))
        await asyncio.wait_for(started.wait(), 0.5)
        move.cancel()
        with pytest.raises(error):
            await move
        await asyncio.wait_for(stopped.wait(), 1.1)
        await asyncio.sleep(0.1)
    assert [frame for _, frame in submitted] == ["6e01002493", "6e01006edd"]
    assert submitted[1][0] - submitted[0][0] == pytest.approx(min(ack_delay, 1))


async def test_timed_move_reports_stop_writer_wait_timeout_without_late_stop(
    install_best, monkeypatch, mock_bleak_client,
):
    runtime, call, take, _, _ = await install_best("BFRM")
    take()
    monkeypatch.setattr(best_mattress, "WRITE_MS", 100)
    runtime.controller._last_write = None
    moved = asyncio.Event()

    async def write(_characteristic, frame, *, response):
        if frame == bytes.fromhex("6e01002493"):
            moved.set()

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock() as clock:
        move = asyncio.create_task(call(DOMAIN, "timed_move", motor="back", direction="up", duration_ms=100))
        await asyncio.wait_for(moved.wait(), 0.5)
        async with runtime.controller.ble_lock:
            start = clock.now
            async with asyncio.timeout(1.3):
                with pytest.raises(BedCommandTimedOutError):
                    await move
            assert clock.now - start == pytest.approx(1.1)
        await asyncio.sleep(0.1)
    assert take() == ["6e01002493"]


@pytest.mark.parametrize(
    ("product", "preset", "literal"),
    [("NYRN", "zero_g", "6e010045b4"), ("NYRN", "tv", "6e010058c7"),
     ("NYRN", "flat", "6e010031a0"), ("RERN", "flat", "6e010031a0"),
     ("RERN", "memory_3", "6e0100309f")],
)
async def test_sustained_presets_have_a_lease_and_one_stop(
    hass, install_best, monkeypatch, product, preset, literal,
):
    runtime, call, take, _, rows = await install_best(product)
    take()
    button = next(row.entity_id for row in rows if row.unique_id.endswith(f"_preset_{preset}"))
    attrs = hass.states.get(button).attributes
    control = attrs["held_control"]
    assert attrs["hold_start_delay_ms"] == 0  # The receiver's first tick is timed by the controller.
    monkeypatch.setattr(best_mattress, "WRITE_MS", 100)
    runtime.controller._last_write = None
    with virtual_clock():
        for generation, elapsed, frames, cleanup in (
            (1, 0.05, [], []),
            (2, 0.25, [literal] * 2, ["6e01006edd"]),
        ):
            lease = {"hold_owner": "card", "hold_generation": generation}
            hold = asyncio.create_task(call(DOMAIN, "hold_control", control=control, duration=0.5, **lease))
            await asyncio.sleep(elapsed)
            assert take() == frames
            await call(DOMAIN, "stop_all", **lease)
            await hold
            assert take() == cleanup


async def test_version_one_positions_and_gears(install_best):
    runtime, call, take, report, _ = await install_best("KWRM", version=1)
    take()
    assert (runtime.controller_state[HEAD_GEAR], runtime.controller_state[FOOT_GEAR]) == (1, 5)
    report("6e90301452")
    await call("number", "set_value", "_best_mattress_head_massage_level", value=3)
    assert take() == ["6e88502b71"]
    await call("number", "set_value", "_back_position", value=35)
    assert take() == ["6e88302349"]


async def test_massage_gear_write_uses_latest_adjacent_report(install_best):
    runtime, call, take, report, _ = await install_best("KWRM", version=1)
    take()
    report("6e90501a68")
    async with runtime.controller.ble_lock:
        head = asyncio.create_task(call("number", "set_value", "_best_mattress_head_massage_level", value=5))
        await asyncio.sleep(0.025)
        assert not head.done() and take() == []
        report("6e90503482")
    await head
    assert take() == ["6e8850357b"]
    assert runtime.controller_state[FOOT_GEAR] == 6


@pytest.mark.parametrize(("feedback", "head", "foot_frame"), [
    ("6e20090201020206a4", 5, "6e8850256b"),
    ("6e90503381", 3, "6e88502369"),
])
async def test_gear_acknowledgement_preserves_newer_feedback_per_zone(
    install_best, mock_bleak_client, feedback, head, foot_frame,
):
    runtime, call, take, report, _ = await install_best("KWRM", version=1)
    take()
    report("6e90501a68")
    original_write = mock_bleak_client.write_gatt_char.side_effect

    async def report_foot(characteristic, data, *, response):
        if data == bytes.fromhex("6e88501d63"):
            report(feedback)
        await original_write(characteristic, data, response=response)

    mock_bleak_client.write_gatt_char.side_effect = report_foot
    await call("number", "set_value", "_best_mattress_head_massage_level", value=5)
    await call("number", "set_value", "_best_mattress_foot_massage_level", value=4)
    assert take() == ["6e88501d63", foot_frame]
    assert (runtime.controller_state[HEAD_GEAR], runtime.controller_state[FOOT_GEAR]) == (head, 4)


async def test_therapy_route_colors_and_bed_sound(install_best):
    _, call, take, _, _ = await install_best("PCRN")
    take()
    await call("select", "select_option", "_best_mattress_therapy_color", option="warm")
    await call("select", "select_option", "_best_mattress_therapy_sound", option="white")
    await call("select", "select_option", "_best_mattress_therapy_sound", option="off")
    assert take() == ["6e200b04010100ff8c143e", "6e200a090401000201a9", "6e20090904010000a5"]


async def test_after_sales_requires_explicit_developer_mode(install_best):
    _, call, take, _, _ = await install_best("BFRM")
    take()
    with pytest.raises(ServiceValidationError):
        await call(DOMAIN, "best_mattress_after_sales", operation="head_up", developer_mode=False)
    assert take() == []
    await call(DOMAIN, "best_mattress_after_sales", operation="head_up", developer_mode=True)
    assert take() == ["6e01002493", "6e01006edd"]


async def test_mixed_callbacks_keep_partial_state_and_consume_bad_checksum(install_best):
    runtime, _, take, report, _ = await install_best("D1RN")
    take()
    report("fefe6e200909040300")
    assert SPEAKER_USB not in runtime.controller_state
    report("01a86e90b10500")
    assert runtime.controller_state[SPEAKER_USB] is True
    report("6e20090904030000006e90d12200")
    assert runtime.controller_state[SPEAKER_USB] is True
    assert runtime.controller.protocol_diagnostics["speaker_volume"] == 34


async def test_late_accessory_acknowledgements_create_controls_in_ha(hass, install_best):
    runtime, call, take, report, rows = await install_best("JZRN", light_reply=False)
    take()
    assert not any(row.domain == "light" for row in rows)
    assert not any(row.unique_id.endswith("_best_mattress_detection_start") for row in rows)
    report("6e0e00037f")
    report("6e90c101c0")
    await hass.async_block_till_done()
    rows = er.async_entries_for_config_entry(er.async_get(hass), runtime.entry.entry_id)
    level = next(row.entity_id for row in rows if row.unique_id.endswith("_light_level"))
    tone = next(row.entity_id for row in rows if row.unique_id.endswith("_best_mattress_strip_tone"))
    await call("select", "select_option", entity_id=tone, option="warm")
    await call("number", "set_value", entity_id=level, value=128)
    assert take() == ["6e0cffff786e0d8c141b", "6e0cff80f96e0d460acb"]
    start = next(row.entity_id for row in rows if row.unique_id.endswith("_best_mattress_detection_start"))
    stop = next(row.entity_id for row in rows if row.unique_id.endswith("_best_mattress_detection_stop"))
    for entity_id in (start, stop):
        er.async_get(hass).async_update_entity(entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(runtime.entry.entry_id)
    await hass.async_block_till_done()
    take()
    await call(DOMAIN, "press_confirmed", entity_id=start, confirmed=True)
    await call("button", "press", entity_id=stop)
    assert take() == ["6e88c210c8", "6e0100006f"]


async def test_replaced_notification_cannot_complete_a_report(install_best, mock_bleak_client):
    runtime, _, _, report, _ = await install_best("D1RN")
    controller = runtime.controller
    notifier, old_callback = mock_bleak_client.start_notify.await_args.args
    report("6e200909040300")
    await controller.stop_notify()
    await controller.start_notify()
    old_callback(notifier, bytearray.fromhex("01a86e90b10500"))
    assert SPEAKER_USB not in runtime.controller_state
    report("6e20090904030001a8")
    assert runtime.controller_state[SPEAKER_USB] is True


def test_extended_literal_vectors():
    schedule = protocol.BlanketSchedule(
        1,
        True,
        False,
        time(22, 30),
        time(7),
        protocol.week_mask((0, 4), True),
        False,
        2,
        (25, 26, 27, 28),
        False,
    )
    assert schedule.frame().hex() == "6e20150d07010101161e0700890002191a1b1c00ea"
    assert protocol.BlanketSchedule.defaults(1, True, False).frame().hex() == (
        "6e20150d0701010117000700f90105262423250069"
    )
    assert protocol.BlanketSchedule.defaults(2, False, True).frame().hex() == (
        "6e20150d0701020017000700f9010514151716002d"
    )
    assert protocol.blanket_delay(False, 0).hex() == "6e200b0d020100000000a9"
    assert protocol.repeat_alarm(9, 23, 5, 0x45, 0).hex() == "6e200d0501010900170545000c"
    assert protocol.sound(6, 2, 1).hex() == "6e200a090601000101aa"
    assert protocol.sound(4, 3, 1).hex() == "6e200a090401000301aa"
    assert richmat.packed_motor(1, 45).hex() == "6e88342d57"
    assert protocol.massage_gears(2, 5).hex() == "6e88502a70"


async def test_saved_track_and_speaker_keys(install_best):
    runtime, call, take, report, _ = await install_best("D1RN")
    take()
    report("6e90b10000")
    await call("media_player", "media_next_track", "_best_mattress_speaker")
    await call("media_player", "volume_up", "_best_mattress_speaker")
    assert take() == ["6e0100d342", "6e0100d443"]

    item = next(
        item for item in runtime.controller.model.massage if item.name == "MusicSwitchSoundTrack"
    )
    await runtime.async_execute_controller_command(lambda ctrl: ctrl.accessory(item))
    assert take() == ["6e0100d847", "6e0100c433"]
    await runtime.async_execute_controller_command(lambda ctrl: ctrl.accessory(item))
    assert take() == []


async def test_revoked_usb_track_never_sends_bluetooth_toggle(install_best):
    runtime, _, take, report, _ = await install_best("D1RN")
    take()
    item = next(
        item for item in runtime.controller.model.massage if item.name == "MusicSwitchSoundTrack"
    )
    async with runtime.controller.ble_lock:
        track = asyncio.create_task(runtime.async_execute_controller_command(lambda ctrl: ctrl.accessory(item)))
        await asyncio.sleep(0.025)
        assert not track.done() and take() == []
        report("6e900001ff")
    with pytest.raises(ServiceValidationError):
        await track
    assert take() == []


async def test_speaker_toggle_play_and_pause_use_reported_playback(install_best):
    _, call, take, report, _ = await install_best("D1RN")
    take()
    speaker = "_best_mattress_speaker"
    with pytest.raises(ServiceValidationError):
        await call("media_player", "media_play", speaker)
    assert take() == []
    report("6e90b10000")
    await call("media_player", "media_pause", speaker)
    assert take() == []
    await call("media_player", "media_play", speaker)
    with pytest.raises(ServiceValidationError):
        await call("media_player", "media_play", speaker)
    report("6e90b10100")
    await call("media_player", "media_play", speaker)
    await call("media_player", "media_pause", speaker)
    await call("media_player", "media_play_pause", speaker)
    assert take() == ["6e0100d746"] * 3


async def test_replacing_notification_retires_the_previous_speaker_report(hass, install_best):
    runtime, call, take, report, rows = await install_best("D1RN")
    speaker = next(row.entity_id for row in rows if row.domain == "media_player")
    report("6e90b10500")
    await hass.async_block_till_done()
    assert hass.states.get(speaker).state == "playing"
    await runtime.controller.stop_notify()
    await runtime.controller.start_notify()
    await hass.async_block_till_done()
    assert hass.states.get(speaker).state == "unknown"
    assert all(runtime.controller_state.get(key) is None for key in (SPEAKER_BLE, SPEAKER_PLAY, SPEAKER_USB))
    take()
    with pytest.raises(ServiceValidationError):
        await call("media_player", "media_pause", entity_id=speaker)
    assert take() == []
    report("6e90b10000")
    await hass.async_block_till_done()
    assert hass.states.get(speaker).state == "paused"


async def test_play_request_does_not_toggle_a_speaker_that_started_while_queued(install_best):
    runtime, call, take, report, _ = await install_best("D1RN")
    take()
    report("6e90b10000")
    async with runtime.controller.ble_lock:
        play = asyncio.create_task(call("media_player", "media_play", "_best_mattress_speaker"))
        await asyncio.sleep(0.025)
        assert not play.done() and take() == []
        report("6e90b10100")
    await play
    assert take() == []


async def test_groove_and_legacy_strip_use_different_writers(install_best):
    runtime, call, take, report, _ = await install_best("J3RN")
    take()
    await call("select", "select_option", "_best_mattress_groove_mode", option="rhythm")
    await call("select", "select_option", "_best_mattress_color_mode", option="breathing")
    await call(DOMAIN, "best_mattress_strip", minutes=30)
    assert take() == ["6e200a040501000203a7", "6e200804060100a1", "6e200a04020100001ebd"]

    await call(DOMAIN, "best_mattress_strip", minutes=300)
    assert take() == ["6e200a04020100012ccc"]
    report("6e200a040202000500a5")
    assert runtime.controller.protocol_diagnostics["strip_timer_minutes"] == 300

    # The legacy form is intentionally a single ten-byte GATT write.
    color = (255, 140, 20)
    assert richmat.rgb(*color).hex() == "6e0cffff786e0d8c141b"


async def test_legacy_strip_uses_the_model_gated_rgb_writer(install_best):
    _, call, take, _, rows = await install_best("VSRM")
    take()
    strip = next(row.entity_id for row in rows if row.domain == "light" and not row.disabled_by)
    await call("light", "turn_on", rgb_color=[255, 140, 20], entity_id=strip)
    assert take() == ["6e0cffff786e0d8c141b"]
    await call("light", "turn_off", entity_id=strip)
    assert take() == ["6e010075e4"]
    await call(DOMAIN, "best_mattress_strip", minutes=0)
    assert take() == ["6e0bffff77"]


async def test_anti_snore_intervention_can_clear_its_selection(install_best):
    _, call, take, _, _ = await install_best("CFRM")
    assert "6e2008060000009c" in take()
    await call("select", "select_option", "_best_mattress_snore_position", option="zero_g")
    await call("select", "select_option", "_best_mattress_snore_position", option="off")
    assert take() == ["6e130045c6", "6e13000081"]


async def test_preset_menu_massage_timers_use_their_own_routes(install_best):
    _, call, take, _, _ = await install_best("JARN")
    take()
    for option in ("10 min", "20 min", "30 min"):
        await call("select", "select_option", "_massage_timer", option=option)
    assert take() == ["6e01005fce", "6e010063d2", "6e010061d0"]


async def test_sustained_saved_memory_has_a_stop_but_confirmed_save_does_not(install_best):
    _, call, take, _, _ = await install_best("RERN")
    take()
    await call(DOMAIN, "goto_preset", preset=3)
    assert take() == ["6e0100309f", "6e01006edd"]
    await call(DOMAIN, "save_preset", preset=3, confirmed=True)
    assert take() == ["6e01002d9c"]


@pytest.mark.parametrize(("model", "slot", "frame"), [
    ("RERN", 3, "6e01002d9c"), ("VORM", 2, "6e01002c9b"), ("VSRM", 1, "6e01002b9a"),
])
async def test_program_memory_button_keeps_identity_and_requires_confirmation(install_best, model, slot, frame):
    _, call, take, _, rows = await install_best(model)
    take()
    suffix = f"_program_memory_{slot}"
    save = next(row.entity_id for row in rows if row.unique_id.endswith(suffix))
    with pytest.raises(ServiceValidationError):
        await call("button", "press", suffix)
    assert take() == []
    await call(DOMAIN, "press_confirmed", entity_id=save, confirmed=True)
    assert take() == [frame]


async def test_slow_acknowledgements_do_not_extend_memory_refreshes(
    install_best, monkeypatch, mock_bleak_client,
):
    runtime, call, take, _, _ = await install_best("RERN")
    take()
    monkeypatch.setattr(best_mattress, "WRITE_MS", 100)
    runtime.controller._last_write = None
    submissions = []

    async def write(_characteristic, frame, *, response):
        assert response
        submissions.append((asyncio.get_running_loop().time(), frame.hex()))
        if frame == bytes.fromhex("6e0100309f"):
            await asyncio.sleep(0.25)

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock() as clock:
        start = clock.now
        await call(DOMAIN, "goto_preset", preset=3, duration=0.3)
    assert [frame for _, frame in submissions] == ["6e0100309f", "6e0100309f", "6e01006edd"]
    assert [stamp - start for stamp, _ in submissions] == pytest.approx([0.1, 0.35, 0.6])


async def test_disabled_repeat_schedule_retains_its_slot_and_time(install_best):
    _, call, take, _, _ = await install_best("MTRN")
    take()
    await call(
        DOMAIN,
        "set_alarm",
        slot=3,
        wake_action="zero_g",
        time="23:05:00",
        confirm_slot_overwrite=True,
        enabled=False,
    )
    assert take() == ["6e200d05010103001705450006"]


async def test_saved_model_keeps_its_one_direction(install_best):
    _, call, take, _, _ = await install_best("PCRN")
    take()
    with pytest.raises(ServiceValidationError):
        await call(DOMAIN, "timed_move", motor="legs", direction="down", duration_ms=100)
    await call("cover", "open_cover", "_legs")
    assert take() == ["6e01002695", "6e01006edd"]


async def test_stock_recall_and_confirmation_send_separate_frames(install_best):
    _, call, take, _, rows = await install_best("BFRM")
    take()
    await call("button", "press", "_preset_zero_g")
    assert take() == ["6e010045b4"]
    save = next(row.entity_id for row in rows if row.unique_id.endswith("_best_mattress_save_zero_g"))
    await call(DOMAIN, "press_confirmed", entity_id=save, confirmed=True)
    assert take() == ["6e010066d5"]
