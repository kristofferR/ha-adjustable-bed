"""A90 frozen wires and the registered Home Assistant route to each receiver."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from aioesphomeapi import BluetoothProxyFeature
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, STATE_ON, STATE_UNKNOWN
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.cheers_smart_butler.controller import (
    CheersSmartButlerController,
)
from custom_components.adjustable_bed.beds.cheers_smart_butler.transport import qualify_receiver
from custom_components.adjustable_bed.codec import ascii_io, relax_motion
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedOnOffLight
from custom_components.adjustable_bed.profiles import cheers_smart_butler as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.conftest import TEST_ADDRESS
from tests.form_helpers import NEW_BED_ROUTES, answer_app, start_new_bed, suggested
from tests.hold_lease_wire import _tool, virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _typed_address
from tests.test_detection import _make_service_info

APP = const.BED_TYPE_CHEERS_SMART_BUTLER
PRODUCT = const.CONF_PRODUCT_TYPE
RECEIVER = const.CONF_CHEERS_SMART_BUTLER_RECEIVER
OTHER = "AA:BB:CC:DD:EE:92"
VECTORS = json.loads(
    Path(__file__).with_name("fixtures").joinpath("cheers_smart_butler_vectors.json").read_text()
)

P2 = VECTORS["p2"]
SCOPED_PRESS = {"hold_owner": "card", "hold_generation": 1}
P3 = VECTORS["p3"]
QUERY = "0102011200000000"
MOTOR_AD = bytes.fromhex("11 07 9e ca dc 24 0e e5 a9 e0 93 f3 a3 b5 87 35 40 6e")
DISCOVERY_473 = MOTOR_AD + bytes.fromhex("05 ff 5a 34 de ad 05 ff 59 12 7f 80 05 ff 59 12 81 82 00")
DISCOVERY_450 = MOTOR_AD + bytes.fromhex("05 ff 5a 34 de ad 05 ff 59 12 7f 80 05 ff 59 12 6a 82 00")
COLLAPSED_MANUFACTURER_DATA = {0x345A: b"\xde\xad", 0x1259: b"\x81\x82"}


def entry_data(product):
    profile = app.profile(product)
    assert profile is not None
    return {
        const.CONF_BED_TYPE: APP,
        CONF_ADDRESS: TEST_ADDRESS,
        RECEIVER: TEST_ADDRESS,
        PRODUCT: product,
        const.CONF_DISABLE_ANGLE_SENSING: True,
        const.CONF_MOTOR_COUNT: len(profile.motors),
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
    }


def services(product, *, mode="write", notify=True):
    profile = app.profile(product)
    assert profile is not None
    return _tool().FakeServices(
        {
            "services": {
                profile.service: [profile.writer, *([profile.notifier] if notify else [])]
            },
            "properties": {profile.writer: [mode], profile.notifier: ["notify"]},
            "descriptors": {profile.notifier: [app.CCCD]},
        }
    )


def wire(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


def test_frozen_codec_vectors_and_model_gates():
    assert set(app.MODELS) == VECTORS["model_rows"].keys()
    for product, (route, layout, memory, flags) in VECTORS["model_rows"].items():
        profile = app.profile(product)
        assert profile and profile.model
        model = profile.model
        assert profile.route == route.lower()
        assert (model.layout, model.initial_memory) == (layout, memory)
        flags_from_model = {
            "hadSnoreMode": model.presets or model.base,
            "hadZeroGMode": model.presets or model.base,
            "hadTVMode": model.presets,
            "hadHeadMassage": model.head_massage,
            "hadFootMassage": model.foot_massage,
            "lightType": model.light,
            "hadOneCosySleep": model.cosy,
            "hadRhythmMassage": model.rhythm,
            "isNew": model.separate_massage_stop,
            "isBase": model.base,
        }
        assert {flag for flag, enabled in flags_from_model.items() if enabled} == set(flags)

    for sequence, pid, cid, value, expected in VECTORS["sealed_p1"].values():
        assert relax_motion.p1(sequence, pid, cid, value).hex() == expected
    assert {
        model: relax_motion.p1(1, 1, app.MASSAGE_ALL_OFF).hex() for model in ("33", "45")
    } == VECTORS["global_massage_stop"]
    p1_commands = {
        f"{axis} {direction}": command
        for axis in ("back", "legs", "lumbar")
        for direction, command in zip(("up", "down"), app.P1_MOVES[axis], strict=True)
    }
    p1_commands.update(
        {
            "all stop": app.P1_STOP,
            "recover / flat": app.P1_PRESETS["flat"],
            "zero gravity": app.P1_PRESETS["zero_g"],
            "anti-snore preset": app.P1_PRESETS["anti_snore"],
            "recall M1": app.P1_RECALL[0],
            "recall M2": app.P1_RECALL[1],
            "save M1 / M2": app.P1_SAVE[0],
        }
    )
    assert {
        key: relax_motion.p1(0x2A, 1, command).hex() for key, command in p1_commands.items()
    } == VECTORS["audited_p1"]

    p2_commands = {
        "Global STOP": app.P2_STOP,
        "Anti-snore preset": app.P2_PRESETS["anti_snore"],
        "Zero-gravity preset": app.P2_PRESETS["zero_g"],
        "Restore / flat": app.P2_PRESETS["flat"],
    }
    for label, axis in (("Back", "back"), ("Legs", "legs"), ("Waist (third UI axis)", "lumbar")):
        for direction, command in zip(("up", "down"), app.P2_MOVES[axis], strict=True):
            p2_commands[f"{label} {direction}"] = command
    for slot, command in enumerate(app.P2_RECALL, 1):
        p2_commands[f"Recall memory {slot}"] = command
    saves = {
        f"Save memory {slot}": relax_motion.extra(app.P2_SAVE_COMMAND, tag).hex()
        for slot, tag in enumerate(app.P2_SAVE_TAGS, 1)
    }
    assert {
        key: relax_motion.normal(value).hex() for key, value in p2_commands.items()
    } | saves == P2

    assert ascii_io.initialize().hex() == P3["initializer"]
    assert {
        ascii_io.output(direction, active=active).decode("ascii"): ascii_io.output(
            direction, active=active
        ).hex()
        for direction in ("up", "down")
        for active in (True, False)
    } == {key: value for key, value in P3.items() if key != "initializer"}


@pytest.mark.parametrize(
    ("name", "uuids", "offered"),
    [
        ("Unknown", [app.MOTOR_SERVICE], True),
        ("E104-BT01", [], True),
        ("mW-ZnC021", [], True),
        ("012", [], True),
        ("0123", [], False),
        ("MANWAH_B", [app.MOTOR_SERVICE], False),
        ("MANWAH_PMD_AB12", [app.MOTOR_SERVICE], False),
        ("MANWAH_A1", [app.MOTOR_SERVICE], False),
        ("MANWAH_A1_AB12", [], False),
        ("MANWAH_FOO_AB12", [], False),
        ("Unrelated", [app.MATTRESS_SERVICE], False),
    ],
)
def test_discovery_is_an_explicit_choice(name, uuids, offered):
    result = detect_bed_type_detailed(_make_service_info(name=name, service_uuids=uuids))
    assert (result.bed_type == APP or APP in (result.ambiguous_types or ())) == offered
    if result.bed_type == APP:
        assert result.confidence < 0.7


@pytest.mark.parametrize(
    ("raw", "manufacturer", "number"),
    [
        (DISCOVERY_473, COLLAPSED_MANUFACTURER_DATA, 473),
        (DISCOVERY_450, COLLAPSED_MANUFACTURER_DATA, 450),
        # The short first group and ID-only repeat leave the next company ID in the sum.
        (MOTOR_AD + bytes.fromhex("03 ff 59 12 03 ff 59 12 04 ff 5a 34 de"), {}, 453),
        (MOTOR_AD + bytes.fromhex("03 ff 59 12"), {}, 89),
        (MOTOR_AD, {}, 0),
        (None, {0x345A: b"", 0x1220: b"\xff"}, 32),
        (None, COLLAPSED_MANUFACTURER_DATA, None),
        (MOTOR_AD + bytes.fromhex("05 ff 59 12"), COLLAPSED_MANUFACTURER_DATA, None),
    ],
)
def test_motor_model_reads_ordered_company_groups(raw, manufacturer, number):
    assert app.advertised_motor_model(manufacturer, raw) == number


@pytest.mark.parametrize(
    ("raw", "manufacturer", "suggestion", "selected", "wire_route"),
    [
        pytest.param(
            DISCOVERY_473,
            COLLAPSED_MANUFACTURER_DATA,
            app.DEFAULT_HIGH,
            app.DEFAULT_HIGH,
            "p2",
            id="high",
        ),
        pytest.param(
            DISCOVERY_450,
            COLLAPSED_MANUFACTURER_DATA,
            app.DEFAULT_LOW,
            app.DEFAULT_LOW,
            "p1",
            id="boundary",
        ),
        pytest.param(
            DISCOVERY_473,
            COLLAPSED_MANUFACTURER_DATA,
            app.DEFAULT_HIGH,
            "32",
            "p1",
            id="manual-override",
        ),
        pytest.param(None, {0x1220: b""}, "32", "32", "p1", id="catalog-model"),
        pytest.param(None, COLLAPSED_MANUFACTURER_DATA, None, "725", "p2", id="missing-raw"),
    ],
)
async def test_motor_setup_suggests_the_advertised_route_and_allows_override(
    hass, raw, manufacturer, suggestion, selected, wire_route
):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._async_transport_note = AsyncMock(return_value="")
    flow._discovery_info = _make_service_info(
        name="Motor",
        address=TEST_ADDRESS,
        service_uuids=[app.MOTOR_SERVICE.upper()],
        manufacturer_data=manufacturer,
    )
    flow._discovery_info.raw = raw

    result = await start_new_bed(flow, "picked", APP, address=TEST_ADDRESS)
    assert result["step_id"] == "profile_questions"
    assert suggested(result, PRODUCT) == (app.PRODUCTS[suggestion] if suggestion else None)

    result = await flow.async_step_profile_questions({PRODUCT: selected, RECEIVER: OTHER})
    assert result["errors"] == {RECEIVER: "cheers_smart_butler_confirm_receiver"}
    result = await flow.async_step_profile_questions({PRODUCT: selected, RECEIVER: TEST_ADDRESS})
    assert result["step_id"] == "finish_settings"
    profile = app.profile(flow._manual_data[PRODUCT])
    assert profile is not None and profile.route == wire_route


@pytest.mark.parametrize("route", NEW_BED_ROUTES)
@pytest.mark.parametrize(
    ("product", "wire_route", "motors"),
    [("725", "p2", 3), (app.DEFAULT_LOW, "p1", 2), (app.DEFAULT_HIGH, "p2", 2)],
)
async def test_setup_requires_product_and_address(hass, route, product, wire_route, motors):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = _make_service_info(
        name="BT300", address=TEST_ADDRESS, service_uuids=[app.MOTOR_SERVICE]
    )
    flow._async_transport_note = AsyncMock(return_value="")
    result = await start_new_bed(flow, route, APP, address=TEST_ADDRESS)
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions({PRODUCT: "451", RECEIVER: OTHER})
    assert result["errors"] == {
        PRODUCT: "cheers_smart_butler_model",
        RECEIVER: "cheers_smart_butler_confirm_receiver",
    }
    result = await flow.async_step_profile_questions(
        {PRODUCT: product, RECEIVER: TEST_ADDRESS.lower()}
    )
    assert result["step_id"] == "finish_settings"
    assert flow._manual_data[const.CONF_MOTOR_COUNT] == motors
    profile = app.profile(flow._manual_data[PRODUCT])
    assert profile is not None and profile.route == wire_route
    if product in (app.DEFAULT_LOW, app.DEFAULT_HIGH):
        assert profile.model is not None
        assert profile.model.base and profile.model.initial_memory == 2
        assert not (profile.model.presets or profile.model.head_massage or profile.model.light)


@pytest.mark.parametrize(("product", "slots"), [("32", ()), ("725", (3, 4, 5))])
def test_memories_that_only_pressed_motors_keep_their_registry_rows(product, slots):
    coordinator = MagicMock()
    coordinator.entry.data = entry_data(product)
    controller = CheersSmartButlerController(coordinator, ())
    assert controller.retained_entity_keys == {
        ("button", f"{kind}_memory_{slot}") for kind in ("preset", "program") for slot in slots
    }


@pytest.mark.parametrize("product", ["32", "725", app.MATTRESS])
@pytest.mark.parametrize("failure", ["address", "missing-role", "competing"])
def test_receiver_admission_fails_closed(product, failure):
    profile = app.profile(product)
    assert profile is not None
    mode = "write-without-response" if product == app.MATTRESS else "write"
    gatt = services(product, mode=mode, notify=product != app.MATTRESS)
    writer = gatt.get_characteristic(profile.writer)
    assert writer is not None
    receiver_address = TEST_ADDRESS
    data = entry_data(product)
    if failure == "address":
        receiver_address = OTHER
    elif failure == "missing-role":
        writer.properties = ["read"]
    else:
        if product == app.MATTRESS:
            # Its exact writer still wins, but an unexpected notify changes setup.
            writer.service_uuid = profile.service
            gatt.get_service(profile.service).characteristics.append(
                SimpleNamespace(uuid=app.MOTOR_NOTIFY, properties=["notify"]),
            )
        else:
            service = gatt.get_service(profile.service)
            if product == "32":
                service = SimpleNamespace(
                    uuid=app.MATTRESS_SERVICE,
                    characteristics=[],
                )
                gatt._services.insert(0, service)
            service.characteristics.append(
                SimpleNamespace(uuid=app.MATTRESS_WRITE, properties=["write"])
            )
    client = SimpleNamespace(address=receiver_address, services=gatt, is_connected=True)
    with pytest.raises(BedNotConnectedError) as error:
        qualify_receiver(client, TEST_ADDRESS, data, ("E104-BT01",))
    assert error.value.translation_key == "cheers_smart_butler_gatt"


@pytest.mark.parametrize("product", ["32", "725"])
def test_the_generic_services_a_proxy_lists_do_not_block_the_bed(product):
    gatt = services(product)
    for uuid, char, mode in (("1801", "2a05", "indicate"), ("1800", "2a00", "write")):
        gatt._services.insert(0, SimpleNamespace(
            uuid=f"0000{uuid}-0000-1000-8000-00805f9b34fb",
            characteristics=[
                SimpleNamespace(uuid=f"0000{char}-0000-1000-8000-00805f9b34fb", properties=[mode])
            ],
        ))
    client = SimpleNamespace(address=TEST_ADDRESS, services=gatt, is_connected=True)
    _profile, roles = qualify_receiver(client, TEST_ADDRESS, entry_data(product), ("Motor",))
    assert roles.writer.uuid == app.MOTOR_WRITE
    assert roles.notifier is not None and roles.notifier.uuid == app.MOTOR_NOTIFY


@pytest.mark.parametrize("product", ["32", "725", app.MATTRESS])
async def test_registered_entry_and_actions(
    hass,
    enable_custom_integrations,
    mock_bleak_client,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    monkeypatch,
    product,
):
    profile = app.profile(product)
    assert profile is not None
    mattress = product == app.MATTRESS
    monkeypatch.setattr(app, "INIT_DELAY_S", 0)
    client = mock_bleak_client
    client.address = TEST_ADDRESS
    client.services = services(
        product, mode="write-without-response" if mattress else "write", notify=not mattress
    )
    mock_async_ble_device_from_address.return_value.name = "E104-BT01" if mattress else "Motor"
    writer = client.services.get_characteristic(profile.writer)
    if product == "725":
        writer.properties = ["write", "write-without-response"]
    entry = MockConfigEntry(
        domain=const.DOMAIN, data=entry_data(product), version=5, unique_id=TEST_ADDRESS
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (const.DOMAIN, TEST_ADDRESS), entry.entry_id
    )
    assert device is not None
    control = "all_motors_up" if mattress else "lumbar_up" if product == "725" else "back_up"

    events = []
    original = client.write_gatt_char.side_effect

    async def write(char, frame, *, response):
        events.append((clock.now, frame.hex()))
        await original(char, frame, response=response)

    with virtual_clock() as clock:
        assert await coordinator.async_connect()
        assert wire(client) == [P3["initializer"] if mattress else QUERY]
        if not mattress:
            assert client.start_notify.await_args.args[0].uuid == profile.notifier
        else:
            client.start_notify.assert_not_awaited()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        started = clock.now
        await hass.services.async_call(
            const.DOMAIN,
            "hold_control",
            {"device_id": device.id, "control": control, "duration": 0.45},
            blocking=True,
        )
        assert all(
            call.args[0] is writer and call.kwargs == {"response": product == "32"}
            for call in client.write_gatt_char.await_args_list
        )
        if mattress:
            expected = [(0, P3["AT+IO2=0"]), (450, P3["AT+IO2=1"])]
        elif product == "725":
            expected = [
                (0, P2["Global STOP"]),
                *((offset, P2["Waist (third UI axis) up"]) for offset in (200, 400, 600)),
                (650, P2["Global STOP"]),
            ]
        else:
            expected = [
                (0, "0201010000000000"),
                (1000, "0301010100000000"),
                (1450, "0401010000000000"),
            ]
        assert [
            (round((timestamp - started) * 1000), frame) for timestamp, frame in events
        ] == expected

        client.write_gatt_char.reset_mock()
        if product in ("32", app.MATTRESS):
            with pytest.raises(ServiceValidationError) as error:
                await hass.services.async_call(
                    const.DOMAIN,
                    "hold_control",
                    {"device_id": device.id, "control": control, "duration": 11},
                    blocking=True,
                )
            assert error.value.translation_key == "cheers_smart_butler_hold"
            client.write_gatt_char.assert_not_awaited()
            before = clock.now
            await hass.services.async_call(
                const.DOMAIN,
                "hold_control",
                {"device_id": device.id, "control": control, "duration": 30, **SCOPED_PRESS},
                blocking=True,
            )
            assert events[-1][0] - before == pytest.approx(10)
            assert wire(client) == (
                [P3["AT+IO2=0"], P3["AT+IO2=1"]]
                if mattress
                else ["0501010000000000", "0601010100000000", "0701010000000000"]
            )
            client.write_gatt_char.reset_mock()
        if product == "725":
            with pytest.raises(ServiceValidationError) as error:
                await hass.services.async_call(
                    const.DOMAIN, "save_preset", {"device_id": device.id, "preset": 1}, blocking=True
                )
            assert error.value.translation_key == "button_confirmation_required"
            client.write_gatt_char.assert_not_awaited()
            registered = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            for slot in (1, 2):
                target = {"device_id": device.id, "preset": slot}
                await hass.services.async_call(const.DOMAIN, "goto_preset", target, blocking=True)
                assert wire(client) == [P2["Global STOP"], P2[f"Recall memory {slot}"]]
                client.write_gatt_char.reset_mock()
                await hass.services.async_call(
                    const.DOMAIN, "save_preset", {**target, "confirmed": True}, blocking=True
                )
                assert wire(client) == [P2[f"Save memory {slot}"]]
                client.write_gatt_char.reset_mock()

                entity_id = next(
                    entity.entity_id
                    for entity in registered
                    if entity.unique_id == coordinator.entity_unique_id(f"program_memory_{slot}")
                )
                state = hass.states.get(entity_id)
                assert state is not None and state.attributes["requires_confirmation"] is True
                with pytest.raises(ServiceValidationError) as error:
                    await hass.services.async_call(
                        "button", "press", {"entity_id": entity_id}, blocking=True
                    )
                assert error.value.translation_key == "button_confirmation_required"
                client.write_gatt_char.assert_not_awaited()
                await hass.services.async_call(
                    const.DOMAIN,
                    "press_confirmed",
                    {"entity_id": entity_id, "confirmed": True},
                    blocking=True,
                )
                assert wire(client) == [P2[f"Save memory {slot}"]]
                client.write_gatt_char.reset_mock()
        if product == "32":
            registered = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            rhythm = next(
                entity for entity in registered
                if entity.unique_id.endswith("cheers_smart_butler_rhythm_3")
            )
            await hass.services.async_call(
                "button", "press", {"entity_id": rhythm.entity_id}, blocking=True
            )
            assert wire(client) == ["0801010000000000", "0901000000000000"]
        if mattress:
            with pytest.raises(ServiceValidationError):
                await hass.services.async_call(
                    const.DOMAIN,
                    "hold_control",
                    {"device_id": device.id, "control": "back_up", "duration": 0.45},
                    blocking=True,
                )
            client.write_gatt_char.assert_not_awaited()

    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("product", ["32", "725", app.MATTRESS])
@pytest.mark.parametrize(
    "stop_case", ["preempt", "link_replaced", "scoped", "scoped_failure", "scoped_replaced"]
)
async def test_registered_hold_releases_only_on_its_original_link(
    hass,
    enable_custom_integrations,
    mock_bleak_client,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    monkeypatch,
    product,
    stop_case,
):
    client = mock_bleak_client
    mattress = product == app.MATTRESS
    monkeypatch.setattr(app, "INIT_DELAY_S", 0)
    client.address = TEST_ADDRESS
    client.services = services(product, notify=not mattress)
    mock_async_ble_device_from_address.return_value.name = "MW-ZNC03" if mattress else "Motor"
    entry = MockConfigEntry(
        domain=const.DOMAIN, data=entry_data(product), version=5, unique_id=TEST_ADDRESS
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry_runtime(hass, entry.entry_id)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (const.DOMAIN, TEST_ADDRESS), entry.entry_id
    )
    assert device is not None
    movement = "all_motors_down" if mattress else "back_up"
    expected_start = (
        P3["AT+IO3=0"] if mattress else P2["Back up"] if product == "725" else "0301010100000000"
    )
    expected_stop = (
        P3["AT+IO3=1"]
        if mattress
        else P2["Global STOP"]
        if product == "725"
        else "0401010000000000"
    )
    started = asyncio.Event()
    scoped = stop_case.startswith("scoped")
    hold_scope = SCOPED_PRESS if scoped else {}
    replacement = SimpleNamespace(
        address=TEST_ADDRESS,
        is_connected=True,
        write_gatt_char=AsyncMock(),
    )

    async def write(_char, frame, *, response):
        assert response is True
        if frame.hex() == expected_start:
            started.set()
            if stop_case == "link_replaced":
                coordinator._client = replacement
        if started.is_set() and frame.hex() == expected_stop and stop_case == "scoped_failure":
            raise OSError("release writer failed")

    try:
        with virtual_clock():
            client.write_gatt_char.reset_mock()
            client.write_gatt_char.side_effect = write
            active = asyncio.create_task(
                hass.services.async_call(
                    const.DOMAIN,
                    "hold_control",
                    {"device_id": device.id, "control": movement, "duration": 1.5, **hold_scope},
                    blocking=True,
                )
            )
            try:
                await asyncio.wait_for(started.wait(), timeout=2)
                if stop_case == "scoped":
                    await hass.services.async_call(
                        const.DOMAIN,
                        "hold_control",
                        {
                            "device_id": device.id,
                            "control": movement,
                            "duration": 1.5,
                            **hold_scope,
                        },
                        blocking=True,
                    )
                if stop_case == "scoped_replaced":
                    coordinator._client = replacement
                if stop_case in ("scoped_failure", "scoped_replaced"):
                    with pytest.raises(BedNotConnectedError) as stop_error:
                        await hass.services.async_call(
                            const.DOMAIN,
                            "stop_all",
                            {"device_id": device.id, **hold_scope},
                            blocking=True,
                        )
                    assert stop_error.value.translation_key == "bed_stop_unconfirmed"
                elif stop_case in ("preempt", "scoped"):
                    await hass.services.async_call(
                        const.DOMAIN,
                        "stop_all",
                        {"device_id": device.id, **hold_scope},
                        blocking=True,
                    )
                (result,) = await asyncio.gather(active, return_exceptions=True)
            finally:
                if not active.done():
                    active.cancel()
                    await asyncio.gather(active, return_exceptions=True)
            frames = wire(client)
            assert frames.count(expected_start) == 1
            if stop_case in ("preempt", "scoped", "scoped_failure"):
                assert expected_stop in frames[frames.index(expected_start) + 1 :]
                if scoped:
                    assert frames[frames.index(expected_start) + 1 :] == [expected_stop]
            else:
                if stop_case == "link_replaced":
                    assert isinstance(result, (BedNotConnectedError, ConnectionError))
                assert frames[-1] == expected_start
                replacement.write_gatt_char.assert_not_awaited()
    finally:
        coordinator._client = client
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("scoped", [False, True])
async def test_p1_stop_during_lead_in_cancels_the_delayed_start(
    hass,
    enable_custom_integrations,
    mock_bleak_client,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    scoped,
):
    client = mock_bleak_client
    scope = SCOPED_PRESS if scoped else {}
    client.address = TEST_ADDRESS
    client.services = services("32")
    entry = MockConfigEntry(
        domain=const.DOMAIN, data=entry_data("32"), version=5, unique_id=TEST_ADDRESS
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (const.DOMAIN, TEST_ADDRESS), entry.entry_id
    )
    assert device is not None
    with virtual_clock():
        client.write_gatt_char.reset_mock()
        active = asyncio.create_task(
            hass.services.async_call(
                const.DOMAIN,
                "hold_control",
                {"device_id": device.id, "control": "back_up", "duration": 2, **scope},
                blocking=True,
            )
        )
        await asyncio.sleep(0.5)
        await hass.services.async_call(
            const.DOMAIN,
            "stop_all",
            {"device_id": device.id, **scope},
            blocking=True,
        )
        await asyncio.gather(active, return_exceptions=True)
        assert wire(client) == (
            ["0201010000000000"] if scoped else ["0201010000000000", "0301010000000000"]
        )
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("product", "bad_roles"),
    [("32", False), ("725", False), (app.MATTRESS, False), (app.MATTRESS, True)],
)
async def test_registered_setup_probe_admits_roles_without_writing(
    hass,
    enable_custom_integrations,
    mock_bleak_client,
    monkeypatch,
    product,
    bad_roles,
):
    client = mock_bleak_client
    client.address = TEST_ADDRESS
    client.services = services(product, mode="notify" if bad_roles else "write", notify=True)
    evidence, device = _fresh_gate("hci0", -55)
    device.address = TEST_ADDRESS
    device.name = "E104-BT01" if product == app.MATTRESS else "Motor"
    establish = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
        AsyncMock(return_value=(evidence, device)),
    )

    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER})
    result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: "manual"})
    result = await answer_app(hass, result, APP)
    result = await _typed_address(
        hass,
        result,
        TEST_ADDRESS,
        {},
        steps={"profile_questions": {PRODUCT: product, RECEIVER: TEST_ADDRESS}},
    )
    result = await _advance_progress(hass, result)
    if bad_roles:
        assert result["type"] == "abort"
        assert result["reason"] == "cheers_smart_butler_gatt"
    else:
        assert result["step_id"] == "verify_connection"
        manager.async_abort(result["flow_id"])
    assert establish.await_args.kwargs["use_services_cache"] is False
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client.disconnect.assert_awaited_once()


@pytest.mark.parametrize("product", ["33", "44", "45"])
async def test_registered_global_massage_stop_is_independent_of_rhythm(
    hass,
    enable_custom_integrations,
    mock_bleak_client,
    mock_coordinator_connected,
    product,
):
    client = mock_bleak_client
    client.services = services(product)
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data=entry_data(product),
        version=5,
        unique_id=TEST_ADDRESS,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    controller = entry_runtime(hass, entry.entry_id).controller
    registered = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    stop = next(
        (
            entity
            for entity in registered
            if entity.unique_id.endswith("cheers_smart_butler_massage_off")
        ),
        None,
    )
    if product == "44":
        assert stop is None
    else:
        assert stop is not None
        assert not any("rhythm" in spec.key for spec in controller.controller_button_specs)
        with virtual_clock():
            await hass.services.async_call(
                "button", "press", {"entity_id": stop.entity_id}, blocking=True
            )
        frozen = VECTORS["global_massage_stop"][product]
        assert wire(client) == [QUERY, "0201010000000000", "03" + frozen[2:]]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_registered_massage_select_addresses_each_zone(
    hass, enable_custom_integrations, mock_bleak_client, mock_coordinator_connected
):
    mock_bleak_client.services = services("33")
    entry = MockConfigEntry(
        domain=const.DOMAIN, data=entry_data("33"), version=5, unique_id=TEST_ADDRESS
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    registry = er.async_get(hass)
    runtime = entry_runtime(hass, entry.entry_id)
    head, foot = (
        registry.async_get_entity_id(
            "select",
            const.DOMAIN,
            runtime.entity_unique_id(f"controller_select_cheers_smart_butler_{zone}_massage"),
        )
        for zone in ("head", "foot")
    )
    assert head is not None and foot is not None

    with virtual_clock():
        for entity_id, option in ((head, "2"), (foot, "1"), (head, "off")):
            await hass.services.async_call(
                "select", "select_option", {"entity_id": entity_id, "option": option}, blocking=True
            )
    assert wire(mock_bleak_client) == [
        QUERY,
        "0201010000000000", "0301020200000000",
        "0401010000000000", "0501040200000000",
        "0601010000000000", "0701230100000000",
    ]
    head_state, foot_state = hass.states.get(head), hass.states.get(foot)
    assert head_state is not None and head_state.state == "off"
    assert foot_state is not None and foot_state.state == "1"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_registered_light_starts_unknown_and_reports_commanded_state_as_assumed(
    hass, enable_custom_integrations, mock_bleak_client, mock_coordinator_connected, monkeypatch
):
    mock_bleak_client.services = services("32")
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data=entry_data("32"),
        version=5,
        unique_id=TEST_ADDRESS,
    )
    entry.add_to_hass(hass)
    restored = AsyncMock(return_value=SimpleNamespace(state=STATE_ON))
    monkeypatch.setattr(AdjustableBedOnOffLight, "async_get_last_state", restored)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    light_id = er.async_get(hass).async_get_entity_id(
        "light", const.DOMAIN, runtime.entity_unique_id(LIGHT_DESCRIPTION.key)
    )
    assert light_id is not None
    state = hass.states.get(light_id)
    assert state is not None
    assert state.state == STATE_UNKNOWN
    assert state.attributes["assumed_state"] is True
    restored.assert_not_awaited()

    with virtual_clock():
        await hass.services.async_call("light", "turn_on", {"entity_id": light_id}, blocking=True)
    state = hass.states.get(light_id)
    assert state is not None
    assert state.state == STATE_ON
    assert state.attributes["assumed_state"] is True
    assert await hass.config_entries.async_unload(entry.entry_id)


def proxy_client(
    product,
    *,
    source="actual-proxy",
    address=TEST_ADDRESS,
    flags=BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING,
    mode="write",
):
    client = SimpleNamespace(
        address=address,
        is_connected=True,
        services=services(product, mode=mode),
        _backend=Mock(spec=ESPHomeClient, _feature_flags=flags),
        _connected_scanner=SimpleNamespace(source=source),
        clear_cache=AsyncMock(return_value=True),
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        read_gatt_char=AsyncMock(),
        mtu_size=23,
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


@pytest.mark.parametrize("phase", ["setup", "reconfigure"])
@pytest.mark.parametrize("refresh", ["same_peer", "wrong_peer"])
async def test_registered_flow_refreshes_the_actual_proxy_without_writing(
    hass,
    enable_custom_integrations,
    monkeypatch,
    phase,
    refresh,
):
    initial = proxy_client(
        "725", address=TEST_ADDRESS if refresh == "same_peer" else OTHER, mode="read"
    )
    fresh = proxy_client("725")
    evidence, device = _fresh_gate("predicted-adapter", -55)
    device.address, device.name = TEST_ADDRESS, "Motor"
    establish = AsyncMock(side_effect=[initial, fresh])
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
        AsyncMock(return_value=(evidence, device)),
    )
    manager = hass.config_entries.flow
    answers = {PRODUCT: "725", RECEIVER: TEST_ADDRESS}
    entry = None
    if phase == "setup":
        result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER})
        result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: "manual"})
        result = await answer_app(hass, result, APP)
        result = await _typed_address(
            hass,
            result,
            TEST_ADDRESS,
            {},
            steps={"profile_questions": answers},
        )
    else:
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            data=entry_data("32"),
            version=5,
            unique_id=TEST_ADDRESS,
        )
        entry.add_to_hass(hass)
        result = await manager.async_init(
            const.DOMAIN,
            context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
        )
        result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: APP})
        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(result["flow_id"], answers)
    result = await _advance_progress(hass, result)
    if refresh == "same_peer":
        assert result["step_id"] == (
            "verify_connection" if phase == "setup" else "migration_confirm"
        )
        initial.clear_cache.assert_awaited_once()
        fresh.disconnect.assert_awaited_once()
        assert establish.await_count == 2
    else:
        initial.clear_cache.assert_not_awaited()
        assert establish.await_count == 1
        assert result["type"] == "abort"
        assert result["reason"] == "cheers_smart_butler_gatt"
    if result["type"] == "form":
        manager.async_abort(result["flow_id"])
    assert all(call.kwargs["use_services_cache"] is False for call in establish.await_args_list)
    initial.disconnect.assert_awaited_once()
    initial.write_gatt_char.assert_not_awaited()
    fresh.write_gatt_char.assert_not_awaited()
    if entry is not None:
        assert entry.data[PRODUCT] == "32"


@pytest.mark.parametrize(
    "refresh",
    [
        "same_peer",
        "no_remote_cache",
        "no_cache_clear",
        "wrong_peer",
        "wrong_replacement",
        "rerouted",
    ],
)
async def test_registered_runtime_reconnect_qualifies_fresh_proxy_roles(
    hass,
    enable_custom_integrations,
    mock_bleak_client,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    refresh,
):
    mock_bleak_client.services = services("725")
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data=entry_data("725"),
        version=5,
        unique_id=TEST_ADDRESS,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry_runtime(hass, entry.entry_id)
    assert await coordinator.async_disconnect()
    coordinator._max_retries = 1
    flags = {
        "no_remote_cache": BluetoothProxyFeature(0),
        "no_cache_clear": BluetoothProxyFeature.REMOTE_CACHING,
    }.get(refresh, BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING)
    initial = proxy_client(
        "725",
        address=OTHER if refresh == "wrong_peer" else TEST_ADDRESS,
        flags=flags,
        mode="write" if refresh == "no_remote_cache" else "read",
    )
    fresh = proxy_client(
        "725",
        address=OTHER if refresh == "wrong_replacement" else TEST_ADDRESS,
        source="other-proxy" if refresh == "rerouted" else "actual-proxy",
    )
    mock_establish_connection.reset_mock()
    mock_establish_connection.side_effect = [initial, fresh]
    try:
        assert await coordinator.async_connect() is (refresh in ("same_peer", "no_remote_cache"))
        expected_calls = 2 if refresh in ("same_peer", "wrong_replacement", "rerouted") else 1
        assert mock_establish_connection.await_count == expected_calls
        assert all(
            call.kwargs["use_services_cache"] is False
            for call in mock_establish_connection.await_args_list
        )
        assert initial.clear_cache.await_count == expected_calls - 1
        if refresh == "same_peer":
            assert wire(fresh) == [QUERY]
        else:
            fresh.write_gatt_char.assert_not_awaited()
        if refresh == "no_remote_cache":
            assert wire(initial) == [QUERY]
        else:
            initial.write_gatt_char.assert_not_awaited()
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
