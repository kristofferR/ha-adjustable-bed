"""Accepted app vectors, profile gates, release cleanup and live receiver state."""

from __future__ import annotations

import asyncio
import gzip
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.app_state_store import AppStateStore, app_state_slot
from custom_components.adjustable_bed.beds.richmat_mh.controller import (
    LEGACY_COMMAND_MODE,
    resolve_model,
)
from custom_components.adjustable_bed.beds.richmat_mh.protocol import GATT_MAPS, Event, finalize
from custom_components.adjustable_bed.beds.ruf_richmat.controller import (
    AppClassifier,
    RufRichmatController,
    load_app_model,
    waist_init,
)
from custom_components.adjustable_bed.beds.ruf_richmat.models import MODEL_IDS
from custom_components.adjustable_bed.beds.ruf_richmat.profiles import profiles
from custom_components.adjustable_bed.beds.ruf_richmat.protocol import (
    AlarmRequest,
    alarm_frame,
    calendar_clock,
    sleep_frame,
)
from custom_components.adjustable_bed.beds.ruf_richmat.sleep import RufRichmatSleepController
from custom_components.adjustable_bed.const import DOMAIN, RUF_RICHMAT_APPS, SUPPORTED_BED_TYPES
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator, ChildEntryView
from custom_components.adjustable_bed.detection import BED_TYPE_DISPLAY_NAMES
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.select import AdjustableBedControllerSelect
from custom_components.adjustable_bed.validators import is_valid_variant_for_bed_type
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.state_helpers import state_writer


def coordinator():
    c = MagicMock()
    c.entry = SimpleNamespace(data={})
    c.cancel_command = asyncio.Event()
    c.position_started_at = None
    c.position_sides = {}
    c.motor_pulse_count = 2
    c.connection_generation = 1
    c.controller_state = {}
    c.handle_controller_state_update.side_effect = lambda k, v: c.controller_state.update({k: v})
    c.handle_controller_state_updates.side_effect = state_writer(c.controller_state)
    c.client = MagicMock(is_connected=True)
    c.client.write_gatt_char = AsyncMock()
    return c


def make(app="bailey2", model="2i", version="0000"):
    c = RufRichmatController(coordinator(), app=app, protocol_variant=f"model_{model}")
    c._version, c._call_page = version, version != "0000"
    c._gatt_client = c.client
    c._write_char = SimpleNamespace(uuid=GATT_MAPS[0][1], properties=["write"], handle=1)
    if c.persisted_app_state is not None:
        c.restore_persisted_app_state({})
    return c


def frames(c):
    return [bytes(x.args[1]).hex() for x in c.client.write_gatt_char.call_args_list]


def legacy_mode_select(c: RufRichmatController) -> AdjustableBedControllerSelect:
    spec = next(s for s in c.controller_select_specs if s.key == LEGACY_COMMAND_MODE)
    return AdjustableBedControllerSelect(c._coordinator, spec)


@pytest.fixture
def delays(monkeypatch):
    values = []
    real = asyncio.sleep

    async def sleep(delay, result=None):
        values.append(delay)
        await real(0)
        return result

    monkeypatch.setattr(asyncio, "sleep", sleep)
    return values


def test_all_selected_apps_are_findable_and_models_resolve():
    for bed, app in RUF_RICHMAT_APPS.items():
        assert bed in SUPPORTED_BED_TYPES and bed in BED_TYPE_DISPLAY_NAMES
        for model in MODEL_IDS[app]:
            assert resolve_model(app, f"model_{model}", None) == (model, None)
            assert load_app_model(app, model) is not None
        assert resolve_model(app, "model_unrecognized", None)[1] == "unknown_model"
    assert resolve_model("ruf", "auto", None) == ("bqrm", None)
    for app in ("wsilver2", "americanstar", "bailey2", "tx"):
        assert resolve_model(app, "auto", "Cool Touch 123")[1] == "choose_model"
    assert resolve_model("tx", "auto", "QRRM123")[1] == "choose_model"
    assert is_valid_variant_for_bed_type("richmat_sleep_receiver", "wsilver2")
    assert not is_valid_variant_for_bed_type("richmat_sleep_receiver", "auto")


def test_catalog_bindings_match_all_committed_app_vectors():
    rows = json.loads(
        gzip.decompress(
            (Path(__file__).parent / "fixtures/ruf_richmat_control_vectors.json.gz").read_bytes()
        )
    )
    for app, model, route, code, wire in rows:
        assert any(c[0] == route and c[5] == code for c in profiles(app)[model]["controls"]), (
            app,
            model,
            route,
            code,
        )
        assert bytes.fromhex(wire) == finalize([0x6E, 1, 0, code, 0])


@pytest.mark.parametrize("app", MODEL_IDS)
def test_every_model_exposes_unique_real_entities(app):
    for model in MODEL_IDS[app]:
        for version in ("0000", "0001", "0002"):
            c = make(app, model, version)
            c._dev = dict.fromkeys(("alarm", "led", "aroma", "speech", "snore"), True)
            for specs in (
                c.motor_control_specs,
                c.controller_button_specs,
                c.controller_select_specs,
                c.controller_number_specs,
                c.controller_state_sensor_specs,
            ):
                keys = [s.key for s in specs]
                assert len(keys) == len(set(keys)), (app, model, version, keys)


def test_wsilver_model_roster_excludes_placeholders_and_undefined_speaker_action():
    assert len(MODEL_IDS["wsilver2"]) == 573
    assert resolve_model("wsilver2", "auto", "VHRN0123") == ("vhrn", None)
    assert resolve_model("wsilver2", "auto", "VSRN0123") == (None, "unknown_model")
    assert resolve_model("wsilver2", "auto", "QRRM0123") == (None, "choose_model")
    assert resolve_model("wsilver2", "auto", "4I") == (None, "no_name")
    for model in ("egrn", "f2rn"):
        assert all(spec.key_code != 0xD9 for spec in make("wsilver2", model).controller_button_specs)


@pytest.mark.parametrize("app", MODEL_IDS)
def test_every_motor_cover_has_a_translated_name(app):
    """An untranslated cover key names the cover after its device alone (#711)."""
    strings = Path(__file__).parents[1] / "custom_components/adjustable_bed/strings.json"
    covers = json.loads(strings.read_text())["entity"]["cover"]
    for model in MODEL_IDS[app]:
        for version in ("0000", "0001", "0002"):
            for spec in make(app, model, version).motor_control_specs:
                assert spec.translation_key in covers, (app, model, version, spec.key)


@pytest.mark.parametrize(
    "app,model,interval,release",
    [
        ("ruf", "bqrm", 0.15, 0),
        ("bailey2", "2i", 0.08, 0.12),
        ("tx", "3i", 0.1, 0.12),
        ("americanstar", "2i", 0.1, 0.12),
        ("wsilver2", "6brm", 0.08, 0.12),
    ],
)
async def test_movement_uses_each_apps_interval_and_fresh_release(
    app, model, interval, release
):
    c = make(app, model)
    axis = c._axes()[0]
    with virtual_clock() as clock:
        sent_at = []
        c.client.write_gatt_char.side_effect = lambda *_a, **_kw: sent_at.append(clock.time())
        await c.move_axis(axis.key, "up")
    assert frames(c) == ["6e01002493", "6e01002493", "6e01006edd"]
    assert sent_at == pytest.approx([0, interval, interval + release])
    c._coordinator.cancel_command.set()
    c.client.write_gatt_char.reset_mock()
    await c.move_axis(axis.key, "up")
    assert frames(c) == ["6e01006edd"]


async def test_wsilver_all_off_uses_the_single_press_release():
    c = make("wsilver2", "bhrm")
    with virtual_clock() as clock:
        sent_at = []
        c.client.write_gatt_char.side_effect = lambda *_a, **_kw: sent_at.append(clock.time())
        await c.stop_all()
    assert frames(c) == ["6e010047b6", "6e01006edd"]
    assert sent_at == pytest.approx([0, 0.1])


async def test_task_cancellation_still_sends_stop():
    c = make("ruf", "bqrm")
    began = asyncio.Event()

    async def write(command, **kwargs):
        if command[3] != 0x6E:
            began.set()
            await asyncio.Event().wait()
        else:
            assert kwargs["cancel_event"].is_set() is False

    c.write_command = AsyncMock(side_effect=write)
    task = asyncio.create_task(c.move_axis("head", "up"))
    await began.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert c.write_command.call_args.args[0].hex() == "6e01006edd"


@pytest.mark.parametrize("version", ["0000", "0002"])
async def test_bailey_2i_flat_is_a_single_press_on_both_motor_pages(version, delays):
    c = make("bailey2", "2i", version)
    assert c.supports_preset_flat
    await c.preset_flat()
    assert frames(c) == ["6e010031a0", "6e01006edd"]
    assert delays == [0.1]


async def test_bailey_once_uses_100ms_and_exact_memory_save(delays):
    c = make("bailey2", "3i")
    await c.tap(0x2E)
    assert frames(c) == ["6e01002e9d", "6e01006edd"]
    assert 0.1 in delays and 0.12 not in delays


@pytest.mark.parametrize(
    "app,model,choices,default,interval",
    [
        ("americanstar", "kurm", ("left", "right"), "left", 0.1),
        ("bailey2", "bgrn", ("right", "left"), "right", 0.08),
        ("wsilver2", "dirm", ("left", "right"), "left", 0.08),
        ("tx", "7irm", ("mode1", "mode2", "mode3"), "mode1", 0.1),
    ],
)
async def test_legacy_mode_select_and_head_up_end_vectors(
    app, model, choices, default, interval, delays
):
    c = make(app, model)
    c._coordinator.capability_controller = c
    c.restore_persisted_app_state({})
    entity = legacy_mode_select(c)
    assert set(entity.options) == set(choices)
    assert entity.current_option == default
    assert not c.supports_single_address_pairing
    move = next(m for m in c.motor_control_specs if m.key == "head").open_fn
    pairs = (
        ("6e01002493", "6e01006edd"),
        ("6e01012494", "6e01016ede"),
        ("6e01022495", "6e01026edf"),
    )
    await move(c)
    assert frames(c) == [pairs[0][0], pairs[0][0], pairs[0][1]]
    for option, (press, end) in zip(choices, pairs[:len(choices)], strict=True):
        c.client.write_gatt_char.reset_mock()
        delays.clear()
        await entity.async_select_option(option)
        assert entity.current_option == option and frames(c) == []
        await move(c)
        assert frames(c) == [press, press, end]
        assert any(abs(d - interval) < 0.005 for d in delays)
        assert 0.12 in delays
    c._coordinator.async_execute_controller_command.assert_not_called()


@pytest.mark.parametrize(
    "app,model,option,method,args,press,end,delay",
    [
        ("americanstar", "kurm", "right", "preset_zero_g", (), "6e010145b5", "6e01016ede", 0.12),
        ("americanstar", "kurm", "right", "lights_toggle", (), "6e01013cac", "6e01016ede", 0.12),
        ("bailey2", "bgrn", "left", "program_memory", (1,), "6e01012b9b", "6e01016ede", 0.1),
        ("bailey2", "bgrn", "left", "tap", (0xBC,), "6e0101bc2c", "6e01016ede", 0.1),
        ("wsilver2", "dirm", "right", "set_massage_timer", (20,), "6e010163d3", "6e01016ede", 0.1),
        ("tx", "7irm", "mode3", "set_massage_timer", (30,), "6e010261d2", "6e01026edf", 0.12),
        ("tx", "7irm", "mode3", "preset_flat", (), "6e010231a2", "6e01026edf", 0.12),
    ],
)
async def test_legacy_catalog_controls_use_selected_mode(
    app, model, option, method, args, press, end, delay, delays
):
    c = make(app, model)
    c._coordinator.capability_controller = c
    await legacy_mode_select(c).async_select_option(option)
    await getattr(c, method)(*args)
    assert frames(c) == [press, end]
    assert delay in delays


@pytest.mark.parametrize(
    "app,model",
    [
        ("ruf", "bqrm"),
        ("americanstar", "ebrm"),
        ("americanstar", "bprn"),
        ("bailey2", "6brm"),
        ("tx", "6crm"),
    ],
)
async def test_other_app_models_cannot_restore_or_send_legacy_mode(app, model, delays):
    c = make(app, model)
    c.restore_persisted_app_state({"legacy_command_mode": "right"})
    assert c.persisted_app_state is None
    assert all(s.key != LEGACY_COMMAND_MODE for s in c.controller_select_specs)
    await c.move_head_up()
    assert frames(c) == ["6e01002493", "6e01002493", "6e01006edd"]


@pytest.mark.parametrize(
    ("app", "model", "options"),
    [
        ("americanstar", "dirm", ("left", "right")),
        ("bailey2", "7irm", ("mode1", "mode2", "mode3")),
        ("tx", "7irm_mattress", ("mode1", "mode2", "mode3")),
        ("wsilver2", "n3rm", ("mode1", "mode2", "mode3")),
    ],
)
async def test_every_model_with_a_command_mode_map_offers_its_modes(app, model, options, delays):
    # The app shows the rows wherever the model's single-bed group has a mode map.
    c = make(app, model)
    c._coordinator.capability_controller = c
    c.restore_persisted_app_state({})
    assert tuple(legacy_mode_select(c).options) == options
    await legacy_mode_select(c).async_select_option(options[1])
    await c.move_head_up()
    assert frames(c) == ["6e01012494", "6e01012494", "6e01016ede"]


def test_wsilver_saved_group_model_has_no_standalone_legacy_mode():
    c = make("wsilver2", "5i")
    assert c.persisted_app_state is None
    assert all(s.key != LEGACY_COMMAND_MODE for s in c.controller_select_specs)


async def test_paired_entry_child_does_not_expose_or_apply_standalone_mode(delays):
    c = make("tx", "7irm")
    c._coordinator.capability_controller = c
    await legacy_mode_select(c).async_select_option("mode3")
    c._coordinator.entry = ChildEntryView(MockConfigEntry(domain=DOMAIN), {}, MagicMock())
    assert all(s.key != LEGACY_COMMAND_MODE for s in c.controller_select_specs)
    assert c.persisted_app_state is None
    await c.move_head_up()
    assert frames(c) == ["6e01002493", "6e01002493", "6e01006edd"]


async def test_legacy_mode_leaves_query_lighting_diagnostics_and_call_writes_intact(delays):
    americanstar = make("americanstar", "kurm")
    americanstar._coordinator.capability_controller = americanstar
    await legacy_mode_select(americanstar).async_select_option("right")
    americanstar._dev["led"] = True
    await americanstar.write_light_timer(60, 1)
    assert frames(americanstar) == ["6e0b003cb5"]

    c = make("tx", "7irm")
    c._coordinator.capability_controller = c
    await legacy_mode_select(c).async_select_option("mode3")
    c._detection = True
    await c._write_query(bytes.fromhex("6e9a000008"))
    await c.start_detection()
    assert frames(c) == ["6e9a000008", "6e88c210c8"]

    c.client.write_gatt_char.reset_mock()
    c._version, c._call_page = "0001", True
    c._dev["led"] = True
    assert all(s.key != LEGACY_COMMAND_MODE for s in c.controller_select_specs)
    call = next(s for s in c.controller_select_specs if s.key == "richmat_mh_motor_mode")
    await call.select_fn(c, "mode2")
    await c.set_angle(0, 10)
    await c.set_light_color((1, 2, 3))
    await c.move_head_up()
    assert frames(c) == [
        "6e8818000e", "6e88300a30", "6e0cff017a6e0d020380",
        "6e01002493", "6e01002493", "6e01006edd",
    ]


async def test_legacy_mode_is_captured_before_waiting_for_gatt(delays):
    c = make("bailey2", "bgrn")
    c._coordinator.capability_controller = c
    entity = legacy_mode_select(c)
    await entity.async_select_option("left")
    async with c.ble_lock:
        movement = asyncio.create_task(c.move_head_up())
        await asyncio.sleep(0)
        await entity.async_select_option("right")
        assert frames(c) == []
    await movement
    assert frames(c) == ["6e01012494", "6e01012494", "6e01016ede"]
    await c.move_head_up()
    assert frames(c)[-3:] == ["6e01002493", "6e01002493", "6e01006edd"]


async def test_legacy_mode_cannot_change_during_cancelled_restore(
    hass, monkeypatch, mock_coordinator_connected, mock_bleak_client, delays,
):
    entry = MockConfigEntry(domain=DOMAIN, data={
        "address": "AA:BB:CC:DD:EE:66",
        "bed_type": "bailey_bed_control",
        "protocol_variant": "model_bgrn",
        "disable_angle_sensing": True,
        "idle_disconnect_seconds": 0,
    })
    entry.add_to_hass(hass)
    target = AdjustableBedCoordinator(hass, entry)
    offline = RufRichmatController(target, app="bailey2", protocol_variant="model_bgrn")
    target._offline_controller = offline
    await target._async_restore_app_state(offline)
    entity = legacy_mode_select(offline)
    await entity.async_select_option("right")
    assert entity.current_option == "right"

    service, tx, rx = GATT_MAPS[0]
    mock_bleak_client.services = MagicMock()
    mock_bleak_client.services.get_service.return_value = None
    mock_bleak_client.services.__iter__.return_value = [SimpleNamespace(
        uuid=service,
        characteristics=[
            MagicMock(uuid=tx, properties=["write"], handle=1, descriptors=[]),
            MagicMock(uuid=rx, properties=["notify"], handle=2, descriptors=[]),
        ],
    )]
    restoring = asyncio.Event()
    store = target._app_state_store
    read_slot = store.async_slot

    async def read_pending_slot(slot):
        restoring.set()
        return await read_slot(slot)

    try:
        with monkeypatch.context() as patch_restore:
            patch_restore.setattr(store, "async_slot", read_pending_slot)
            async with store._lock:
                startup = asyncio.create_task(target.async_connect())
                try:
                    await asyncio.wait_for(restoring.wait(), timeout=1)
                    assert target.capability_controller is not offline
                    with raises_key("ruf_richmat_legacy_mode_loading"):
                        await entity.async_select_option("left")
                    mock_bleak_client.write_gatt_char.assert_not_awaited()
                finally:
                    startup.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await startup

        assert entity.current_option == "right"
        assert await target.async_connect()
        live = target.controller
        assert isinstance(live, RufRichmatController)
        mock_bleak_client.write_gatt_char.reset_mock()
        await entity.async_select_option("left")
        assert entity.current_option == "left"
        mock_bleak_client.write_gatt_char.assert_not_awaited()
        slot = app_state_slot(target.bed_type, "model_bgrn", live.persisted_app_state_key)
        assert await store.async_slot(slot) == {"legacy_command_mode": "left"}
        await target.async_execute_controller_command(
            next(m for m in live.motor_control_specs if m.key == "head").open_fn,
            read_positions_after_operation=False,
        )
        assert frames(live)[0] == "6e01012494"
        assert frames(live)[-1] == "6e01016ede"
    finally:
        await target.async_shutdown()


@pytest.mark.parametrize("replace_client", [True, False])
async def test_legacy_repeat_and_end_do_not_cross_sessions(replace_client, delays):
    c = make("tx", "7irm")
    c._coordinator.capability_controller = c
    await legacy_mode_select(c).async_select_option("mode3")
    original = c.client
    replacement = MagicMock(is_connected=True, write_gatt_char=AsyncMock())

    async def change_session(*args, **kwargs):
        if replace_client:
            c._coordinator.client = replacement
        c._coordinator.connection_generation += 1

    original.write_gatt_char.side_effect = change_session
    with pytest.raises(ConnectionError if replace_client else BedNotConnectedError):
        await c.move_head_up()
    assert [call.args[1].hex() for call in original.write_gatt_char.call_args_list] == ["6e01022495"]
    replacement.write_gatt_char.assert_not_called()


async def test_legacy_end_rechecks_session_after_waiting_for_gatt(monkeypatch):
    c = make("bailey2", "bgrn")
    c._coordinator.capability_controller = c
    await legacy_mode_select(c).async_select_option("left")
    release_delay_started, release_delay_done = asyncio.Event(), asyncio.Event()
    sleep = asyncio.sleep

    async def pause_release(delay, result=None):
        if delay == 0.1:
            release_delay_started.set()
            await release_delay_done.wait()
        else:
            await sleep(delay)
        return result

    monkeypatch.setattr(asyncio, "sleep", pause_release)
    tap = asyncio.create_task(c.program_memory(1))
    await asyncio.wait_for(release_delay_started.wait(), timeout=1)
    async with c.ble_lock:
        release_delay_done.set()
        await asyncio.sleep(0)
        c._coordinator.connection_generation += 1
    await tap
    assert frames(c) == ["6e01012b9b"]


async def test_legacy_command_mode_persists_and_scheduler_stop_keeps_its_end(hass, monkeypatch, delays):
    entry = MockConfigEntry(domain=DOMAIN, data={
        "address": "AA:BB:CC:DD:EE:66",
        "bed_type": "bailey_bed_control",
        "protocol_variant": "model_bgrn",
        "disable_angle_sensing": True,
        "idle_disconnect_seconds": 0,
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    c = RufRichmatController(coordinator, app="bailey2", protocol_variant="model_bgrn")
    coordinator._offline_controller = c
    await coordinator._async_restore_app_state(c)
    entity = legacy_mode_select(c)
    assert entity.current_option == "right"
    ensure = AsyncMock(return_value=True)
    monkeypatch.setattr(coordinator, "async_ensure_connected", ensure)
    monkeypatch.setattr(coordinator, "_async_refresh_controller_auth", AsyncMock())
    await entity.async_select_option("left")
    ensure.assert_not_called()
    await coordinator._app_state_store.async_save()
    slot = app_state_slot(coordinator.bed_type, "model_bgrn", c.persisted_app_state_key)
    assert await AppStateStore(hass, coordinator.address).async_slot(slot) == {
        "legacy_command_mode": "left"
    }

    first_write = asyncio.Event()

    async def write(_characteristic, packet, **_kwargs):
        if packet == bytes.fromhex("6e01012494"):
            first_write.set()
            await asyncio.Event().wait()

    live = RufRichmatController(coordinator, app="bailey2", protocol_variant="model_bgrn")
    live_client = MagicMock(
        is_connected=True,
        services=None,
        write_gatt_char=AsyncMock(side_effect=write),
        disconnect=AsyncMock(),
    )
    coordinator._controller, coordinator._client = live, live_client
    live._gatt_client = live_client
    live._write_char = MagicMock(uuid=GATT_MAPS[0][1], properties=["write"], handle=1)
    await coordinator._async_restore_app_state(live)
    assert coordinator.capability_controller is live and entity.current_option == "left"
    movement = asyncio.create_task(coordinator.async_execute_controller_command(
        next(m for m in live.motor_control_specs if m.key == "head").open_fn,
        read_positions_after_operation=False,
    ))
    try:
        await asyncio.wait_for(first_write.wait(), timeout=1)
        await entity.async_select_option("right")
        await coordinator.async_stop_command()
        await movement
        assert frames(live) == ["6e01012494", "6e01016ede", "6e01006edd"]
    finally:
        live_client.is_connected = False
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    "app,model,version,first_delay,query_count",
    [
        ("ruf", "bqrm", "0000", 0.1, 11),
        ("wsilver2", "6brm", "0000", 0.1, 3),
        ("bailey2", "2i", "0002", 0.1, 9),
        ("tx", "3i", "0001", 0.3, 16),
        ("americanstar", "2i", "0001", 0.1, 17),
    ],
)
async def test_initialization_is_app_and_version_specific(
    app, model, version, first_delay, query_count, delays
):
    c = make(app, model)
    original = c._write_query

    async def query(raw):
        await original(raw)
        if raw.hex() == "6e9a000008":
            c._apply(Event("version", version))

    c._write_query = query
    await c._run_session_setup()
    assert len(frames(c)) == query_count
    assert delays[0] == first_delay
    assert c.version == version


@pytest.mark.parametrize("app", ["wsilver2", "americanstar", "tx"])
def test_normal_mattress_requires_opt_in_fresh_powered_response_and_legacy_version(app):
    for selected, version, expected in [
        (False, "0000", False),
        (True, "0001", False),
        (True, "0000", True),
    ]:
        c = make(app, "bfrm" + ("_mattress" if selected else ""), version)
        raw = bytearray([0x5E, 0x1A] + [0, 1] + [0] * 23 + [0])
        raw[19] = 1
        c._apply(Event("mattress_init", finalize(raw).hex()))
        assert c._normal_ready == expected
        if expected:
            assert len(c.motor_control_specs) >= 2
        c.on_disconnect()
        assert not c._normal_ready


def test_bailey_waist_zero_is_feedback_only_and_warmth_routes_by_keys():
    c = make()
    c._waist = True
    specs = {s.key: s for s in c.controller_select_specs}
    assert "off" not in specs["richmat_mh_waist_left_pressure"].options
    assert "off" not in specs["richmat_mh_waist_left_duration"].options
    raw = bytearray(31)
    raw[:6] = bytes([0x5E, 0x1B, 0, 1, 1, 2])
    raw[6:12] = bytes([4, 3, 2, 1, 4, 2])
    values = waist_init(finalize(raw).hex())
    assert values["left_heat"] == 1 and values["both_heat"] == 2
    assert "right_heat" not in values


@pytest.mark.parametrize(("model", "version", "motor", "target"), [
    ("7irm", "0001", 0, "6e88300a30"),
    ("4i", "0002", 1, "6e200a01030101000aa8"),
])
async def test_wsilver_stop_interrupts_a_submitted_angle(delays, model, version, motor, target):
    c = make("wsilver2", model, version)
    await c.set_angle(motor, 10)
    await c.stop_all()
    assert frames(c) == [target, "6e01002493", "6e01002493", "6e01006edd"]


async def test_extended_angle_and_mode_frames_are_not_legacy(delays):
    c = make("bailey2", "2i", "0002")
    await c.set_angle(1, 20)
    await c.set_motor_mode("mode2")
    assert frames(c) == ["6e200a010301010014b2", "6e20090b02010001a6"]
    with pytest.raises(ValueError):
        await c.set_angle(1, 181)


@pytest.mark.parametrize("app", ["wsilver2", "americanstar", "bailey2", "tx"])
@pytest.mark.parametrize("model", ["7irm", "kwrm"])
async def test_legacy_motor_modes_expose_selection_writes_and_reported_state(app, model):
    c = make(app, model, "0001")
    spec = next(s for s in c.controller_select_specs if s.key == "richmat_mh_motor_mode")
    assert spec.options == ("mode1", "mode2", "mode3")
    c._apply(Event("motor_mode", "11"))
    assert c._coordinator.controller_state[spec.state_key] == "mode3"
    await spec.select_fn(c, "mode2")
    assert frames(c) == ["6e8818000e"]
    assert c._coordinator.controller_state[spec.state_key] == "mode2"
    c._call_page = False
    assert c.motor_mode_options == ()


@pytest.mark.parametrize("app", ["ruf", "bailey2", "americanstar"])
@pytest.mark.parametrize("alarm", ["6e09010078", "6e09010179"])
def test_version_two_alarm_reply_does_not_hide_extended_replies(app, alarm):
    """The 0002 init leaves the receive type NONE; its alarm reply must still be consumed."""
    c = AppClassifier(app)
    assert c.feed(bytes.fromhex("6e900002ff")) == [Event("version", "0002")]
    assert c.feed(bytes.fromhex(alarm)) == [Event("init", alarm)]
    assert c.buffer == ""
    extended = "6e20080b020000a3"
    assert c.feed(bytes.fromhex(extended)) == [Event("extended", extended)]


def test_classifier_fragmented_extended_and_version_two():
    p = AppClassifier("bailey2")
    assert p.feed(bytes.fromhex("6e900002ff")) == [Event("version", "0002")]
    raw = bytes.fromhex("6e200a010301010014b2")
    assert p.feed(raw[:4]) == []
    assert p.feed(raw[4:]) == [Event("extended", raw.hex())]
    p = AppClassifier("tx")
    assert p.feed(bytes.fromhex("6e900001ff")) == [Event("version", "0001")]


def test_calendar_and_mattress_alarm_exact_frames():
    now = datetime(2026, 11, 7, 9, 8, 7, tzinfo=UTC)
    req = AlarmRequest("mattress", True, hour=7, minute=30, intensity=2)
    assert alarm_frame(req, now).hex() == "5e010b0102071e0908a3"
    req = AlarmRequest("calendar", True, hour=7, minute=30, slot=2, mode=0x2E, weekdays=(0, 6))
    assert alarm_frame(req, now).hex() == "6e200d0501010200071e2e837a"
    assert len(calendar_clock(now)[0]) == 12
    assert len(calendar_clock(now)[1]) == 13


@pytest.mark.parametrize("remaining", [False, True])
@pytest.mark.parametrize("app", ["wsilver2", "americanstar", "bailey2", "tx"])
async def test_calendar_refresh_removes_deleted_slots_and_keeps_reported_records(delays, remaining, app):
    c = make(app, "amrn")
    records = [
        finalize([0x6E, 0x20, 13, 5, 1, 2, slot, 2, 7, 30, 0x2E, 0x83, 0])
        for slot in (1, 2)
    ]
    for record in records:
        c._apply(Event("extended", record.hex()))
    state = cast(dict[str, Any], c._coordinator.controller_state)
    assert state["ruf_richmat_calendar_alarm_count"] == 2
    previous = state["ruf_richmat_calendar_alarms"]
    original = c.write_command
    query_count = 0

    async def write(command, **kwargs):
        nonlocal query_count
        await original(command, **kwargs)
        if command.hex() == "6e2008050100009c":
            query_count += 1
            if query_count == 2 and remaining:
                c._apply(Event("extended", records[1].hex()))

    c.write_command = AsyncMock(side_effect=write)
    await c.ruf_richmat_alarm(AlarmRequest("calendar", False, delete=True, slot=1))
    assert query_count == 2
    assert frames(c)[-2:] == ["6e2008050201019f", "6e2008050100009c"]
    assert state["ruf_richmat_calendar_alarm_count"] == int(remaining)
    assert state["ruf_richmat_calendar_alarms"] == ({2: previous[2]} if remaining else {})
    assert len(previous) == 2


def test_sleep_frames_and_reply_semantics():
    assert sleep_frame(1).hex() == "fa025e01"
    assert sleep_frame(0x14, bytes.fromhex("010301")).hex() == "fa059614010301"
    c = RufRichmatSleepController(coordinator(), app="wsilver2")
    for op, result, key, expected in [
        (1, 1, "left_intervention", "on"),
        (1, 0, "left_intervention", "off"),
        (2, 1, "right_intervention", "on"),
        (3, 2, "mode", "double"),
        (3, 1, "mode", "single"),
    ]:
        c._notify(None, bytearray(sleep_frame(0xA5, bytes([0x14, op, result]))))
        assert c._coordinator.controller_state[f"ruf_richmat_sleep_{key}"] == expected


async def test_sleep_attributes_ack_before_parse_and_mode_guards(delays):
    c = RufRichmatSleepController(coordinator(), app="wsilver2")
    c._queue_reply = MagicMock()
    c._apply_frame(sleep_frame(0x12, b"{bad"))
    assert c._queue_reply.call_args.args[0] == sleep_frame(0xA5, b"\x12")
    assert c._attributes is None
    with pytest.raises(ValueError):
        await c.set_sleep_option("mode", "double")
    c._apply_frame(sleep_frame(0x12, b'{"SDMode":1,"SDModeSet":1}'))
    with pytest.raises(ValueError):
        await c.set_sleep_option("mode", "double")
    c._apply_frame(sleep_frame(0x12, b'{"SDMode":2,"SDModeSet":2,"LI":1}'))
    c.write_command = AsyncMock()
    await c.set_sleep_option("right_intervention", "on")
    assert c.write_command.call_args.args[0] == sleep_frame(0x14, bytes([1, 2, 1]))


def test_sleep_json_has_exact_raw_rate_and_boolean_meaning():
    c = RufRichmatSleepController(coordinator(), app="tx")
    c._apply_frame(
        sleep_frame(0x11, b'{"Left":{"HD":63,"BD":12,"IsOnBed":1,"IsMove":2},"Right":null}')
    )
    state = c._coordinator.controller_state
    assert state["ruf_richmat_sleep_left_heart_rate"] == 63
    assert state["ruf_richmat_sleep_left_breathing_rate"] == 12
    assert state["ruf_richmat_sleep_left_occupancy"] is True
    assert state["ruf_richmat_sleep_left_movement"] is False
    assert "ruf_richmat_sleep_right_heart_rate" not in state


@pytest.mark.parametrize("bed,app", RUF_RICHMAT_APPS.items())
async def test_factory_selects_real_app_controller(bed, app):
    c = coordinator()

    async def imports(fn, *args):
        return fn(*args)

    c.hass.async_add_import_executor_job = imports
    c.hass.async_add_executor_job = imports
    result = await create_controller(
        c, bed, protocol_variant=f"model_{MODEL_IDS[app][0]}", client=None
    )
    assert isinstance(result, RufRichmatController) and result.app == app


def test_restored_normal_mattress_matches_all_accepted_vectors():
    from custom_components.adjustable_bed.beds.richmat_mh.protocol import mattress_frame

    data = json.loads(
        (Path(__file__).parent / "fixtures/ruf_richmat_normal_mattress_vectors.json").read_text()
    )
    for row in data:
        p = row["inputs"]
        if p["property"] != 11:
            result = mattress_frame(p["side"], p["property"], p["value"])
        else:
            request = AlarmRequest(
                "mattress",
                "cancel" not in p,
                mattress_side="left" if p["side"] == 1 else "right",
                repeat="daily" if p.get("repeat") == 2 else "once",
                intensity=p.get("level", 1),
                hour=p.get("target", [0, 0])[0],
                minute=p.get("target", [0, 0])[1],
            )
            clock = p.get("now", [0, 0])
            result = alarm_frame(request, datetime(2026, 11, 7, *clock, tzinfo=UTC))
        assert result.hex() == row["expected_bytes"]


async def test_verified_intensity_ranges_are_exposed_and_writes_preserve_other_zone(delays):
    for app, expected in [("wsilver2", 20), ("americanstar", 20), ("bailey2", 20), ("tx", 18)]:
        assert sum(len(make(app, m, "0001")._intensities()) for m in MODEL_IDS[app]) == expected
    c = make("wsilver2", "7irm", "0001")
    await c.write_massage_intensity("head", 2)
    await c.write_massage_intensity("foot", 6)
    assert frames(c) == ["6e88a00298", "6e88a032c8"]
    with pytest.raises(ValueError):
        await c.write_massage_intensity("foot", 8)


async def test_tx_legacy_memory_recall_and_save_do_not_alias(delays):
    c = make("tx", "3i")
    assert c.memory_slot_count == 5
    await c.preset_memory(1)
    await c.program_memory(1)
    assert frames(c) == ["6e01002e9d", "6e01006edd", "6e01002b9a", "6e01006edd"]


async def test_normal_pillow_cancellation_uses_its_own_stop():
    c = make("wsilver2", "bfrm_mattress")
    c._normal_ready = True
    c._coordinator.cancel_command.set()
    await c.normal_pillow("right", 1)
    assert frames(c) == ["5e02060066"]


async def test_wsilver_mattress_release_stays_on_starting_client():
    c = make("wsilver2", "bfrm_mattress")
    c._normal_ready = True
    original = c.client
    replacement = MagicMock(is_connected=True, write_gatt_char=AsyncMock())

    async def replace_link(*_args, **_kwargs):
        original.is_connected = False
        c._coordinator.client = c._gatt_client = replacement
        c._coordinator.connection_generation += 1

    original.write_gatt_char.side_effect = replace_link
    with pytest.raises(BedNotConnectedError), virtual_clock():
        await c.normal_pillow("left", 1)
    assert [bytes(call.args[1]).hex() for call in original.write_gatt_char.await_args_list] == ["5e01060166"]
    replacement.write_gatt_char.assert_not_awaited()


async def test_wsilver_version_supersedes_unsent_fallback_queries():
    from tests.wsilver_vectors import INIT_V2

    c = make("wsilver2", "4i")
    sent = []

    async def write(frame):
        sent.append(frame.hex())
        if frame.hex() == "6e02010071":
            c._apply(Event("version", "0002"))

    c._write_query = write
    with virtual_clock():
        await c._run_session_setup()
    assert sent == [INIT_V2[0], "6e02010071", *INIT_V2[1:]]
    assert c.route == "D"


def test_calendar_capability_and_position_gates_are_model_specific():
    for app in ("wsilver2", "americanstar", "bailey2", "tx"):
        model = next(
            m
            for m, p in profiles(app).items()
            if p["fields"].get("hasNewAlarm") and p["fields"].get("alarmList")
        )
        c = make(app, model)
        c._dev = {}  # Weekly alarm attachment does not require the old alarm reply.
        alarm_list = profiles(app)[model]["fields"]["alarmList"]
        assert isinstance(alarm_list, list)
        code = int(str(alarm_list[0]), 16)
        c.validate_ruf_richmat_alarm(AlarmRequest("calendar", True, mode=code))
        with pytest.raises(ValueError):
            c.validate_ruf_richmat_alarm(AlarmRequest("calendar", True, mode=0))
    c = make("ruf", "bqrm")
    assert not c.supports_ruf_richmat_alarms


async def test_set_alarm_writes_the_mattress_alarm(hass):
    from tests.alarm_helpers import call_set_alarm

    c = make("americanstar", "bfrm_mattress")
    c._normal_ready = True
    await call_set_alarm(
        hass,
        c,
        {"enabled": True, "time": "07:30:00", "mattress_side": "right"},
    )
    assert frames(c)[0].startswith("5e020b0101071e")


async def test_set_alarm_writes_a_named_calendar_alarm(hass):
    from tests.alarm_helpers import call_set_alarm

    model = next(
        m
        for m, p in profiles("wsilver2").items()
        if p["fields"].get("hasNewAlarm") and p["fields"].get("alarmList")
    )
    c = make("wsilver2", model)
    c._dev = {}
    capability = c.alarm_capability
    assert capability is not None and capability.slots == 7 and capability.wake_actions
    c.ruf_richmat_alarm = AsyncMock()
    await call_set_alarm(
        hass,
        c,
        {
            "enabled": True,
            "time": "07:30:00",
            "slot": 2,
            "weekdays": ["monday"],
            "wake_action": capability.wake_actions[0],
        },
    )
    request = c.ruf_richmat_alarm.await_args.args[0]
    assert (request.family, request.slot, request.weekdays) == ("calendar", 2, (0,))


@pytest.mark.parametrize(("model", "wake_action", "mode"), [("amrn", "light", 0xBF), ("drrn", "reading", 0xF2)])
async def test_set_alarm_offers_the_calendar_light_and_reading_positions(hass, model, wake_action, mode):
    from tests.alarm_helpers import call_set_alarm

    c = make("bailey2", model)
    c._dev = {}
    capability = c.alarm_capability
    assert capability is not None and wake_action in capability.wake_actions
    c.ruf_richmat_alarm = AsyncMock()
    await call_set_alarm(
        hass, c, {"enabled": True, "time": "07:30:00", "slot": 1, "wake_action": wake_action},
    )
    assert c.ruf_richmat_alarm.await_args.args[0].mode == mode


async def test_legacy_alarm_offers_the_reading_position():
    c = make("bailey2", "b9rn")
    c._dev = {"alarm": True}
    assert "reading" in c.richmat_mh_alarm_positions
    await c.richmat_mh_alarm(enabled=True, minutes=61, position="reading", massage=[], slot=None)
    assert frames(c)[-1] == "6e0600f266"


@pytest.mark.parametrize("app", MODEL_IDS)
@pytest.mark.parametrize("gatt", GATT_MAPS)
@pytest.mark.parametrize("without_response", [False, True])
async def test_each_app_uses_its_reported_gatt_roles_and_advertised_write_mode(
    app, gatt, without_response
):
    c = make(app, MODEL_IDS[app][0])
    write = SimpleNamespace(
        uuid=gatt[1],
        properties=["write-without-response" if without_response else "write"],
        handle=2,
    )
    notify = SimpleNamespace(uuid=gatt[2], properties=["notify"], handle=3)
    c.client.services = [SimpleNamespace(uuid=gatt[0], characteristics=[write, notify])]
    await c.async_discover_capabilities()
    await c.write_command(bytes.fromhex("6e01006edd"))
    assert c.client.write_gatt_char.call_args.args[0] is write
    assert c.client.write_gatt_char.call_args.kwargs["response"] is not without_response
    assert c._notify_chars == [notify]


def test_late_waist_capability_is_published_without_reusing_other_apps_snapshot():
    c = make("ruf", "bqrm")
    c._apply(Event("detection_available"))
    assert c._detection
    assert c._coordinator.remember_richmat_mh_snapshot.called
    assert c.capability_snapshot()["app"] == "ruf"
    other = coordinator()
    other.entry.data = {
        "capabilities": {
            "richmat_mh": {"model": "bfrm", "app": "tx", "version": "0001", "dev": {"led": True}}
        }
    }
    c = RufRichmatController(other, app="wsilver2", protocol_variant="model_bfrm")
    assert c.route == "L" and c._light_page() is None


def test_extended_two_zone_intensity_uses_both_reported_values_and_unknown_default():
    c = make("bailey2", "4i", "0002")
    c._extended(bytes.fromhex("6e200b0201000108020600"))
    assert c._intensity == {"head": 1, "foot": 6}
    c._dev["alarm"] = True
    assert c.richmat_mh_alarm_positions  # Map2 owns this version's alarm choices.


@pytest.mark.parametrize("model", ["2i", "3i", "4i"])
def test_normal_mattress_variant_preserves_verified_ver2_bed_controls(model):
    c = make("americanstar", model + "_mattress", "0002")
    assert c.route == "D"
    assert c.motor_control_specs
    assert c.supports_memory_presets
    assert not c._normal_ready


def test_selector_validation_does_not_load_catalog_files(monkeypatch):
    from custom_components.adjustable_bed.beds.ruf_richmat import profiles as ruf_richmat_profiles

    def blocked(_app):
        pytest.fail("A synchronous setup selector must not read/decompress a catalog")

    monkeypatch.setattr(ruf_richmat_profiles, "profiles", blocked)
    assert resolve_model("americanstar", "model_2i_mattress", None) == ("2i_mattress", None)
    assert resolve_model("wsilver2", "auto", "6BRM1234") == ("6brm", None)
    assert resolve_model("bailey2", "model_2i_mattress", None)[1] == "unknown_model"


async def test_factory_preloads_only_the_selected_catalog_in_executor(monkeypatch):
    from custom_components.adjustable_bed.beds.ruf_richmat import profiles as ruf_richmat_profiles
    from tests.test_controller_contract import _FactoryCoordinator

    c = _FactoryCoordinator()
    original = ruf_richmat_profiles.profiles
    order = []

    def recorded(app):
        order.append(("read", app))
        return original(app)

    async def executor(fn, *args):
        order.append(("executor", args[0]))
        return fn(*args)

    monkeypatch.setattr(ruf_richmat_profiles, "profiles", recorded)
    c.hass.async_add_executor_job = executor
    result = await create_controller(c, "richmat_americanstar", "model_2i_mattress", None)
    assert isinstance(result, RufRichmatController)
    assert order[0:2] == [("executor", "americanstar"), ("read", "americanstar")]


async def test_set_alarm_mattress_rejects_a_wake_action(hass):
    from homeassistant.exceptions import ServiceValidationError

    from tests.alarm_helpers import call_set_alarm

    c = make("wsilver2", "bfrm_mattress")
    c._normal_ready = True
    with pytest.raises(ServiceValidationError, match="only vibrates|wake_action"):
        await call_set_alarm(
            hass,
            c,
            {"enabled": True, "time": "07:30:00", "mattress_side": "right", "wake_action": "tv"},
        )
    assert not frames(c)


async def test_set_alarm_off_keeps_the_reported_calendar_slot(hass):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed.beds.ruf_richmat.protocol import alarm_frame
    from custom_components.adjustable_bed.codec import richmat as codec
    from tests.alarm_helpers import call_set_alarm

    model = next(
        m
        for m, p in profiles("wsilver2").items()
        if p["fields"].get("hasNewAlarm") and p["fields"].get("alarmList")
    )
    c = make("wsilver2", model)
    c._dev = {}
    query = codec.record_20_len(5, 1, 0, (0,))
    record = {"bed": 0, "hour": 6, "minute": 45, "mode": 0x45, "week": 0b0100_0001}
    answers = True
    writes: list[bytes] = []

    async def write(_characteristic, frame, **kwargs):
        writes.append(bytes(frame))
        if frame == query and answers:
            c._calendar_alarms[3] = dict(record)

    c.client.write_gatt_char = AsyncMock(side_effect=write)
    sleep = AsyncMock()
    with patch("custom_components.adjustable_bed.beds.ruf_richmat.controller.asyncio.sleep", sleep):
        await call_set_alarm(hass, c, {"enabled": False, "slot": 3})
        assert writes[0] == query
        expected = AlarmRequest(
            "calendar", False, hour=6, minute=45, slot=3, mode=0x45, weekdays=(1,)
        )
        assert alarm_frame(expected, datetime.now()) in writes
        # A bed that never answers is refused before the slot is rewritten.
        c._calendar_alarms.clear()
        writes.clear()
        answers = False
        with pytest.raises(ServiceValidationError, match="Refresh"):
            await call_set_alarm(hass, c, {"enabled": False, "slot": 3})
        assert writes == [query]


async def test_set_alarm_calendar_needs_an_explicit_wake_action(hass):
    from homeassistant.exceptions import ServiceValidationError

    from tests.alarm_helpers import call_set_alarm

    model = next(
        m
        for m, p in profiles("wsilver2").items()
        if p["fields"].get("hasNewAlarm") and p["fields"].get("alarmList")
    )
    c = make("wsilver2", model)
    c._dev = {}
    c.ruf_richmat_alarm = AsyncMock()
    with pytest.raises(ServiceValidationError, match="Choose a wake action"):
        await call_set_alarm(hass, c, {"enabled": True, "time": "07:00:00", "slot": 1})
    c.ruf_richmat_alarm.assert_not_awaited()


def _timer_layout(kind: str, app: str, model: str):
    """A Richmat MH-family controller of one controller kind on a model's first page."""
    if kind == "bedtech":
        from tests.test_bedtech_classic import make as make_bedtech

        return make_bedtech(model)
    if kind == "app":
        from tests.test_richmat_nisco_supreme import make as make_app

        return make_app(app, model)
    if kind == "ruf":
        return make(app, model)
    from tests.test_richmat_mh import W1
    from tests.test_richmat_mh import make as make_mh

    c = make_mh(app, None, variant=f"model_{model}")
    c._gatt_client = c.client
    c._write_char = SimpleNamespace(uuid=W1[1], properties=["write"], handle=1)
    return c


TEN, TWENTY, THIRTY = ["6e01005fce", "6e01006edd"], ["6e010063d2", "6e01006edd"], ["6e010061d0", "6e01006edd"]


# Running every timer button and the select on all 4,139 Richmat MH-family
# layout pages gives 11 groups by the frames and delays they send; one layout of
# each group is pinned here. The frames are what the buttons sent. Hour timers
# send the minute timers' codes: the label states the duration.
@pytest.mark.parametrize(
    ("kind", "app", "model", "sent", "stop_after"),
    [
        ("mh", "revive", "farm", {10: TEN, 20: TWENTY, 30: THIRTY}, 0.12),
        ("ruf", "wsilver2", "6hrm", {10: TEN, 20: TWENTY, 30: THIRTY}, 0.1),
        ("ruf", "bailey2", "4i", {10: TEN, 20: TWENTY, 30: THIRTY}, 0.1),
        ("app", "nisco", "6hrm", {10: TEN, 20: TWENTY, 30: THIRTY}, 0.12),
        ("app", "nisco", "aerm", {10: TEN, 20: TWENTY, 30: THIRTY}, 0.15),
        ("app", "nisco", "mlrm", {10: TEN, 30: THIRTY}, 0.12),
        ("app", "nisco", "ygrm", {10: TEN, 20: TWENTY}, 0.12),
        ("bedtech", "bedtech_classic", "4i", {10: TEN, 20: TWENTY, 30: THIRTY}, 0.12),
        ("ruf", "americanstar", "hsrm", {120: TEN, 180: TWENTY, 300: THIRTY}, 0.12),
        ("ruf", "bailey2", "hsrm", {120: TEN, 180: TWENTY, 300: THIRTY}, 0.1),
        ("bedtech", "bedtech_classic", "hsrm", {120: TEN, 180: TWENTY, 300: THIRTY}, 0.12),
    ],
)
async def test_massage_timer_select_sends_what_its_buttons_sent(delays, kind, app, model, sent, stop_after):
    c = _timer_layout(kind, app, model)
    assert c.massage_timer_options == sorted(sent) and not c.massage_timer_can_turn_off
    keys = {spec.key for spec in c.controller_button_specs}
    assert not {f"richmat_mh_{code:02x}" for code in c._massage_timer_codes.values()} & keys
    for minutes, expected in sent.items():
        fresh = _timer_layout(kind, app, model)
        delays.clear()
        await fresh.set_massage_timer(minutes)
        assert (frames(fresh), [round(d, 3) for d in delays]) == (expected, [stop_after])


@pytest.mark.parametrize(
    ("kind", "app", "model", "button"),
    [
        ("app", "nisco", "a9rm", "richmat_mh_5f"),  # 10 minutes only
        ("app", "nisco", "ilrm", "richmat_mh_61"),  # 30 minutes only
        ("ruf", "americanstar", "cwrn", "richmat_mh_60"),  # 15 minutes only
    ],
)
def test_a_layout_without_a_minute_timer_choice_keeps_its_buttons(kind, app, model, button):
    c = _timer_layout(kind, app, model)
    assert not c.supports_massage_timer
    assert button in {spec.key for spec in c.controller_button_specs}


def test_a_factory_reset_asks_first_whatever_its_label_case() -> None:
    """The TX app writes "Factory reset"; the name check missed it, so it never asked."""
    c = make("tx", "3i")
    assert next(x.label for x in c._controls() if x.code == 0x62) == "Factory reset"
    spec = next(s for s in c.controller_button_specs if s.key == "richmat_mh_62")
    assert spec.requires_confirmation and not spec.entity_registry_enabled_default


ONE, TWO, THREE = ["6e010067d6", "6e01006edd"], ["6e0100af1e", "6e01006edd"], ["6e010068d7", "6e01006edd"]


# The 32 Richmat MH-family layout pages with all three massage intensity
# buttons form 5 groups by what they send; one of each is pinned here. Each
# level of the number sends what its button sent.
@pytest.mark.parametrize(
    ("kind", "app", "model", "stop_after"),
    [
        ("mh", "idealbed", "b1rm", 0.12),
        ("ruf", "wsilver2", "b1rm", 0.1),
        ("ruf", "bailey2", "b1rm", 0.1),
        ("app", "nisco", "r2rm", 0.12),
        ("bedtech", "bedtech_classic", "b1rm", 0.12),
    ],
)
async def test_massage_intensity_levels_are_one_number(delays, kind, app, model, stop_after):
    c = _timer_layout(kind, app, model)
    assert c.massage_intensity_zones == ["all"] and c.auto_enable_massage
    assert (c.massage_intensity_min("all"), c.massage_intensity_max) == (1, 3)
    assert not {"richmat_mh_67", "richmat_mh_af", "richmat_mh_68"} & {s.key for s in c.controller_button_specs}
    for level, expected in ((1, ONE), (2, TWO), (3, THREE)):
        fresh = _timer_layout(kind, app, model)
        delays.clear()
        await fresh.set_massage_intensity("all", level)
        assert (frames(fresh), [round(d, 3) for d in delays]) == (expected, [stop_after])


# The 7 RUF layout pages with heat off, low, medium and high form 2 groups by
# what they send; each level of the select sends what its button sent.
@pytest.mark.parametrize(("app", "stop_after"), [("wsilver2", 0.1), ("bailey2", 0.1)])
async def test_heat_levels_are_one_select(delays, app, stop_after):
    c = make(app, "hsrm")
    (spec,) = [s for s in c.controller_select_specs if s.key == "heat_level"]
    assert spec.options == ("off", "low", "medium", "high")
    assert not {"richmat_mh_9c", "richmat_mh_9f"} & {s.key for s in c.controller_button_specs}
    for level, code in zip(spec.options, ("9c0b", "9d0c", "9e0d", "9f0e"), strict=True):
        fresh = make(app, "hsrm")
        delays.clear()
        await spec.select_fn(fresh, level)
        assert (frames(fresh), [round(d, 3) for d in delays]) == (
            [f"6e0100{code}", "6e01006edd"],
            [stop_after],
        )


def test_a_level_number_without_zero_shows_unknown_until_a_level_is_sent() -> None:
    from dataclasses import replace

    from custom_components.adjustable_bed.number import (
        MASSAGE_NUMBER_DESCRIPTIONS,
        AdjustableBedMassageNumber,
    )
    from custom_components.adjustable_bed.state_keys import massage_intensity

    coordinator = MagicMock()
    coordinator.controller_state, coordinator.entity_side, coordinator.device_info = {}, None, {}
    description = replace(MASSAGE_NUMBER_DESCRIPTIONS[0], native_min_value=1, native_max_value=3)
    number = AdjustableBedMassageNumber(coordinator, description)
    # 0 is no level of these beds: nothing sent yet is unknown, not off.
    assert number.native_value is None
    coordinator.controller_state[massage_intensity("all")] = 2
    assert number.native_value == 2


@pytest.mark.parametrize(("app", "shape"), [("wsilver2", "massage_all_toggle"), ("americanstar", "massage_all_off")])
def test_a_massage_stop_keeps_its_button_where_other_layouts_use_its_code_as_a_timer(app, shape):
    """VERM's only massage stop is code 61 ("Start Stop", "All Off"), a 30-minute timer elsewhere."""
    spec = next(s for s in make(app, "verm").controller_button_specs if s.key == "richmat_mh_61")
    assert spec.translation_key == shape and spec.entity_registry_enabled_default


async def test_extended_angle_target_is_asked_as_its_setup_asks(delays, monkeypatch):
    """The 0002 setup's two angle queries are repeated until the bed's answers agree."""
    base = "custom_components.adjustable_bed.beds.base"
    monkeypatch.setattr(f"{base}._FOLLOW_STEP_SECONDS", 0.01)
    monkeypatch.setattr(f"{base}._FOLLOW_QUIET_SECONDS", 0.1)
    monkeypatch.setattr(f"{base}._FOLLOW_REPLY_SECONDS", 0.05)
    monkeypatch.setattr(f"{base}._FOLLOW_BOUND_SECONDS", 5.0)
    c = make("bailey2", "2i", "0002")
    c._coordinator.command_scheduler.has_pending = False
    c._coordinator.is_connected = True
    queries = ["6e9a300139", "6e2008010300009a"]

    async def write(_char, data, **_kwargs):
        if bytes(data).hex() == queries[1]:
            c._handle_notification(None, bytearray.fromhex("6e200a010301010014b2"))  # motor 1 at 20

    c.client.write_gatt_char = AsyncMock(side_effect=write)

    async with asyncio.timeout(5):
        await c.set_angle(1, 25)

    assert frames(c) == ["6e200a010301010019b7", *queries * 3]
    assert delays.count(0.3) == 6
    assert c._coordinator.controller_state["richmat_mh_back_angle"] == 20
    # The legacy entity page asks for all four motors at its own setup spacing.
    legacy = make("bailey2", "7irm", "0001")._angle_queries()
    assert [f.hex() for f in legacy[0]] == ["6e9a300139", "6e9a30023a", "6e9a30033b", "6e9a30043c"]
    assert legacy[1] == 0.4
    # A 0002 bed on the legacy entity page was set up with the 0002 queries.
    assert make("bailey2", "7irm", "0002")._angle_queries() == (c._angle_queries()[0], 0.3)
    # RUF Betten's own page shows no angle, so nothing is followed.
    assert not make("ruf", "bqrm", "0001")._follows_moves()


async def test_ruf_remote_releases_at_once_through_the_shared_control_path(delays):
    c = make("ruf", "bqrm")
    await c.move_head_up()
    assert frames(c)[-1] == "6e01006edd"
    assert 0.12 not in delays
