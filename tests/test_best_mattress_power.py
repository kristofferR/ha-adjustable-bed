"""Best Mattress's current model choices, wire roles and Home Assistant controls."""

import asyncio
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import voluptuous as vol
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.best_mattress_power.controller import select_transport
from custom_components.adjustable_bed.codec import richmat
from custom_components.adjustable_bed.config_flow import _confident_auto_detect
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import best_mattress
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES
from scripts.wire_beds.best_mattress_power import (
    _ALARMS,
    _KEYS,
    _MOTION,
    _PROBES,
    _VERSION_PROBES,
    _checked,
)
from tests.hold_lease_wire import leased_hold, virtual_clock
from tests.test_richmat_classic_transport import Service, Services, channel
from tests.test_richmat_family_flow import answer, fields, setup_flow

W1 = "0000fee9-0000-1000-8000-00805f9b34fb"
W1_WRITE = "d44bc439-abfd-45a2-b575-925416129600"
W1_NOTIFY = "d44bc439-abfd-45a2-b575-925416129601"
NR = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NR_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
BED = "best_mattress_power"


def gatt(uuid, *chars):
    service = Service(uuid, list(chars))
    for handle, characteristic in enumerate(chars, start=2):
        characteristic.handle = handle
        characteristic.descriptors = []
    return service


@pytest.mark.parametrize("reverse", (False, True))
def test_gatt_roles_are_independent_of_last_service_format(reverse):
    raw = gatt(NR, channel(NR_WRITE, "write", "write-without-response"))
    framed = gatt(W1, channel(W1_WRITE, "write-without-response"), channel("other", "notify"))
    result = select_transport(SimpleNamespace(services=[framed, raw] if reverse else [raw, framed]))
    assert result.single is reverse
    assert result.writer is raw.characteristics[0]
    assert result.notifier is framed.characteristics[1]
    assert not result.response

    result = select_transport(SimpleNamespace(services=[framed]))
    assert not result.single and result.writer is None
    assert result.notifier is framed.characteristics[1]
    assert select_transport(SimpleNamespace(services=[gatt("irrelevant")])) is None


async def test_setup_asks_for_an_explicit_picker_model(hass):
    flow = setup_flow(hass, "V0RM1234")
    current, _ = await answer(flow, BED)
    with pytest.raises(vol.Invalid):
        current["data_schema"]({})
    form = current["data_schema"].schema
    options = form[fields(current)["protocol_variant"]].rows()
    assert set(options.values()) == set(best_mattress.VARIANTS)
    assert set(best_mattress.PICKER) == {"BFRM", "UTRM", "VSRM", "V0RM", "MQRN", "MTRN"}
    assert "auto" not in options.values()
    assert "HMRN" in options.values()
    assert options["BM5000 saved receiver (VORM)"] == "VORM"
    for code in ("VORM", "V0RM", "HMRN", "QLRN_split_head"):
        assert current["data_schema"]({"protocol_variant": code})["protocol_variant"] == code
    for code in ("vorm", "VORM1234", "auto"):
        with pytest.raises(vol.Invalid):
            current["data_schema"]({"protocol_variant": code})


def test_shared_scan_keywords_never_switch_a_released_route():
    info = SimpleNamespace(
        name="under-QRRM-receiver",
        address="AA:BB:CC:DD:EE:FF",
        service_uuids=[W1],
        manufacturer_data={},
        service_data={},
    )
    result = detect_bed_type_detailed(info)
    assert result.bed_type != BED
    assert BED in result.ambiguous_types
    assert recommend_profile({"bed_type": "octo"}, info, {}) is None
    # The hint is still advisory when the receiver itself is a confident match.
    result.confidence = 0.95
    result.ambiguous_types = [BED]
    assert _confident_auto_detect(result) == result.bed_type


@pytest.mark.parametrize(
    ("product", "version", "early_version"),
    [
        *((code, 0, False) for code in (*best_mattress.PICKER, "VORM")),
        ("VSRM", 0, True),
        ("VSRM", 1, False),
        ("VSRM", None, False),
    ],
)
async def test_setup_and_actions_on_every_verified_receiver(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    monkeypatch,
    product,
    version,
    early_version,
):
    monkeypatch.setattr(best_mattress, "WRITE_MS", 1)
    from custom_components.adjustable_bed.beds.best_mattress_power import (
        controller as implementation,
    )

    if version is None:
        monkeypatch.setattr(implementation, "_VERSION_REPLY_TIMEOUT_SECONDS", 0.02)
    now = datetime(2026, 1, 2, 3, 0, tzinfo=UTC)
    monkeypatch.setattr(implementation.dt_util, "now", lambda *_args: now)
    writer, notifier = channel(W1_WRITE, "write"), channel(W1_NOTIFY, "notify")
    mock_bleak_client.services = Services([gatt(W1, writer, notifier)])
    notify = None

    async def subscribe(characteristic, callback):
        nonlocal notify
        assert characteristic is notifier
        notify = callback
        if early_version:
            callback(notifier, bytearray.fromhex("6e900000fe"))

    async def write(characteristic, data, *, response):
        assert characteristic is writer and response
        assert notify is not None
        if data == _PROBES[0]:
            notify(notifier, bytearray.fromhex("6e09010078"))
        elif data == _PROBES[-1] and version is not None:
            response = bytearray.fromhex("6e900001ff" if version else "6e900000fe")
            asyncio.get_running_loop().call_later(0.02, notify, notifier, response)
        elif len(data) == 5 and data[1] == 0x06:
            notify(notifier, bytearray.fromhex("6e07010177"))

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
            "disable_angle_sensing": bool(version),
        },
    )
    entry.add_to_hass(hass)
    if version is None:
        assert not await hass.config_entries.async_setup(entry.entry_id)
        packets = [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list]
        assert _PROBES[-1] in packets
        assert not any(packet.startswith(b"\x6e\x20") for packet in packets)
        return
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = loaded_runtime(hass, entry.entry_id)
    assert coordinator.controller.code == product
    if not mock_bleak_client.write_gatt_char.call_count:
        assert await coordinator.async_connect()
        await hass.async_block_till_done()

    def frames():
        return [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list]

    startup = frames()
    assert startup[:1] == [bytes.fromhex("6e02010071")]
    alarm = product in _ALARMS and not version
    # An announced normal menu gets pre-probe sync. A later version reply
    # gates the first clock write, even when angle sensing is disabled.
    probe_start = 3 if alarm and early_version else 1
    assert startup[probe_start:][: len(_PROBES)] == list(_PROBES)
    if alarm and not early_version:
        assert startup[1 + len(_PROBES)].startswith(b"\x6e\x20\x0c\x08\x02")
    assert sum(data.startswith(b"\x6e\x20\x0c\x08\x02") for data in startup) == alarm
    assert not any(data.startswith(b"\x6e\x20\x09\x0d") for data in startup)
    assert notify is not None
    assert not coordinator.controller.supports_single_address_pairing
    registry = er.async_get(hass)
    rows = er.async_entries_for_config_entry(registry, entry.entry_id)
    if version:
        assert startup[1 + len(_PROBES) :] == list(_VERSION_PROBES)
        assert coordinator.controller.alarm_capability is None
        assert not any(row.unique_id.endswith("_preset_tv") for row in rows)
        assert {row.unique_id.rsplit("_", 1)[-1] for row in rows
                if row.domain == "cover" and row.disabled_by is None} == {"back"}
        device_id = next(row.device_id for row in rows if row.domain == "cover")
        mock_bleak_client.write_gatt_char.reset_mock()
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN, "sync_clock", {"device_id": device_id}, blocking=True
            )
        assert frames() == []
        await hass.config_entries.async_unload(entry.entry_id)
        return
    notify(notifier, bytearray.fromhex("6e90362559"))
    assert coordinator.position_data["legs"] == 37
    notify(notifier, bytearray.fromhex("6e200a01030301001ebe"))
    assert coordinator.position_data["legs"] == 37

    async def call(entity, service, **kwargs):
        await hass.services.async_call(
            DOMAIN if service == "press_confirmed" else entity.domain,
            service,
            {"entity_id": entity.entity_id, **kwargs},
            blocking=True,
        )

    motors = [row for row in rows if row.domain == "cover" and row.disabled_by is None]
    assert not any(row.domain == "number" and row.unique_id.endswith("_position") for row in rows)
    expected_motor_keys = bytes.fromhex("24252627" + _MOTION[product])
    assert len(motors) * 2 == len(expected_motor_keys)
    mock_bleak_client.write_gatt_char.reset_mock()
    for motor in motors:
        await call(motor, "open_cover")
        await call(motor, "close_cover")
    movement = frames()
    assert {data[3] for data in movement[::2]} == set(expected_motor_keys)
    assert all(data == bytes.fromhex("6e01006edd") for data in movement[1::2])
    assert all(data == _checked(data[:-1]) for data in movement)
    device_id = motors[0].device_id
    mock_bleak_client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(
            DOMAIN,
            "set_position",
            {"device_id": device_id, "motor": "back", "position": 20},
            blocking=True,
        )
    assert error.value.translation_key == "position_feedback_not_supported"
    assert not frames()

    # Drive all commands exposed as buttons or timer selects, through HA services.
    mock_bleak_client.write_gatt_char.reset_mock()
    for row in rows:
        if row.disabled_by is not None:
            continue
        if row.domain == "button":
            state = hass.states.get(row.entity_id)
            if state.attributes.get("requires_confirmation"):
                with pytest.raises(ServiceValidationError):
                    await call(row, "press")
                await call(row, "press_confirmed", confirmed=True)
            elif row.unique_id.endswith(("_find_bed", "_connect", "_disconnect")):
                continue
            else:
                await call(row, "press")
        if row.domain == "select" and row.unique_id.endswith("massage_timer"):
            options = hass.states.get(row.entity_id).attributes["options"]
            if product == "UTRM":
                assert options == ["20 min", "30 min"]
            for option in options:
                await call(row, "select_option", option=option)
    buttons = {data[3] for data in frames() if data[:3] == bytes.fromhex("6e0100")}
    # Some audio/action buttons start disabled, and are exercised in route reachability.
    assert set(bytes.fromhex(_KEYS[product])) - {0xD8} <= buttons
    if product == "UTRM":
        shared_key = next(
            row for row in rows if row.unique_id.endswith("best_mattress_stop_massage")
        )
        mock_bleak_client.write_gatt_char.reset_mock()
        await call(shared_key, "press")
        assert frames() == [bytes.fromhex("6e01005fce")]
        assert coordinator.controller_state[MASSAGE_TIMER_MINUTES] is None

    mock_bleak_client.write_gatt_char.reset_mock()
    if product in _ALARMS:
        await hass.services.async_call(
            DOMAIN,
            "set_alarm",
            {"device_id": device_id, "time": "07:30:00", "wake_action": "tv", "enabled": True,
             **({"slot": 3, "weekdays": ["monday", "friday"], "confirm_slot_overwrite": True}
                if product in {"MQRN", "MTRN"} else {})},
            blocking=True,
        )
        if product in {"MQRN", "MTRN"}:
            assert [frame.hex() for frame in frames()] == ["6e200d0501010300071e5889ab"]
        else:
            assert frames() == [bytes.fromhex("6e050e0081"), bytes.fromhex("6e060158cd")]
        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": device_id, "enabled": False,
                                  **({"slot": 3} if product in {"MQRN", "MTRN"} else {})},
            blocking=True,
        )
        assert frames() == (
            [bytes.fromhex("6e200805020103a1")] if product in {"MQRN", "MTRN"}
            else [bytes.fromhex("6e05000073"), bytes.fromhex("6e06000074")]
        )
        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            DOMAIN, "sync_clock", {"device_id": device_id}, blocking=True
        )
        clock_frames = [frame for frame in startup if frame.startswith(b"\x6e\x20")][:2]
        assert len(clock_frames) == 2
        assert frames() == clock_frames
    else:
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN, "set_alarm", {"device_id": device_id, "enabled": False}, blocking=True
            )
        assert frames() == []
    if product == "V0RM":
        monkeypatch.setattr(best_mattress, "WRITE_MS", 100)
        # Earlier setup used the real loop clock. Start this virtual clock
        # with a free write lane.
        coordinator.controller._last_write = None
        with virtual_clock():
            for generation, elapsed, expected in (
                (1, 0.05, []),
                (2, 0.25, [bytes.fromhex("6e01002493")] * 2 + [bytes.fromhex("6e01006edd")]),
            ):
                mock_bleak_client.write_gatt_char.reset_mock()
                hold = {"device_id": device_id, "hold_owner": "card", "hold_generation": generation}
                move = asyncio.create_task(
                    hass.services.async_call(
                        DOMAIN,
                        "timed_move",
                        {**hold, "motor": "back", "direction": "up", "duration_ms": 500},
                        blocking=True,
                    )
                )
                await asyncio.sleep(elapsed)
                assert not move.done()
                assert coordinator.command_scheduler.active.context.lease is not None
                await hass.services.async_call(DOMAIN, "stop_all", hold, blocking=True)
                await move
                assert frames() == expected
    await hass.config_entries.async_unload(entry.entry_id)


async def test_legacy_profile_keeps_letter_o_and_its_controller():
    from custom_components.adjustable_bed.controller_factory import create_controller
    from tests.test_controller_contract import _FactoryCoordinator

    coordinator = _FactoryCoordinator()
    coordinator.entry.data["ble_device_name"] = "VORM0001"
    legacy = await create_controller(coordinator, "richmat_best_mattress", "model_vorm", None)
    assert legacy.protocol_diagnostics["richmat_mh_model"] == "vorm"
    current = await create_controller(coordinator, BED, "HMRN", None)
    assert current.protocol_diagnostics["product"] == "HMRN"


@pytest.mark.parametrize(
    ("offset", "epoch"), [(330, "6e200c0802010102030405b4"), (-210, "6e200c08020101020304fdac")]
)
def test_clock_codec_preserves_the_frozen_epoch_and_calendar(offset, epoch):
    zone = timezone(timedelta(minutes=offset))
    stamp = datetime.fromtimestamp(0x01020304, tz=zone)
    assert richmat.time_sync(stamp)[0] == bytes.fromhex(epoch)
    calendar = datetime(2026, 12, 29, 5, 4, 3, tzinfo=zone)
    assert richmat.calendar(calendar) == bytes.fromhex("6e200d080301380c1d05040314")


@pytest.mark.parametrize(
    ("minutes", "action", "expected"),
    [
        (540, 2, "6e051c008f6e06020278"),
        (0, 0, "6e050000736e06000074"),
        (256, 0, "6e050000736e06010075"),
    ],
)
def test_countdown_codec_matches_frozen_writes(minutes, action, expected):
    assert b"".join(richmat.countdown(minutes, action)) == bytes.fromhex(expected)


@pytest.mark.parametrize("sid", [BED, f"{BED}:mixed", f"{BED}:nordic"])
async def test_release_before_the_first_tick_leaves_the_wire_silent(sid):
    async def move(controller):
        await controller.move_back_up()

    wire = await leased_hold(sid, move, end_after_s=0.05, end="expire")
    assert wire.held == wire.after == ()

    wire = await leased_hold(sid, move, end_after_s=0.25, end="expire")
    key, release = ("24", "6e") if sid.endswith(":nordic") else ("6e01002493", "6e01006edd")
    assert [(event.at_ms, event.data.hex()) for event in wire.held] == [(100, key), (200, key)]
    assert [(event.at_ms, event.data.hex()) for event in wire.after] == [(300, release)]
