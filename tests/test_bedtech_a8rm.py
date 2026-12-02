"""Offline admission and wire behavior for the Bedtech Bed Control A8RM panel."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.address_lock import async_get_connect_lock
from custom_components.adjustable_bed.beds.richmat.smart_base import SmartBaseController
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.config_flow import _confident_auto_detect
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import smart_base as app
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_atlas_lift import client_on, frames, packet_info, session_for
from tests.test_config_flow import _advance_progress, _patch_gate
from tests.test_richmat_family_flow import ADDRESS, setup_flow
from tests.test_smart_base import report, service

BED_TYPE = const.BED_TYPE_BEDTECH_BED_CONTROL
PROFILE = {const.CONF_BED_TYPE: BED_TYPE, const.CONF_PRODUCT_TYPE: app.PRODUCT}
UNPROVEN_NAMES = ("bluez_rssi_only", "shortened_name")


def advertisement(*, local_name="200IV2", address=ADDRESS, age=0, raw=True):
    info = packet_info("200IV2", local_name, (app.SERVICE,))
    info.address = address
    info.time = advertisement_time_marker() - age
    if raw:
        info.raw = bytes((len(local_name) + 1, 9)) + local_name.encode()
    else:
        info.advertisement.platform_data = ()
    return info


def unproven_name(kind):
    info = advertisement()
    if kind == "bluez_rssi_only":
        # Bleak's callback includes cached Device1 properties on RSSI updates.
        info.raw = None
        info.advertisement.platform_data = (
            "/org/bluez/hci0/dev_" + ADDRESS.replace(":", "_"),
            {"Address": ADDRESS, "Name": "200IV2", "RSSI": -53},
        )
    else:
        assert kind == "shortened_name"
        info.raw = bytes.fromhex("0708") + b"200IV2"
    return info


def make_client(*services, address=ADDRESS):
    client = client_on(*(services or (service(),)))
    client.address = address

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def make_controller(hass, client):
    coordinator = MagicMock(
        hass=hass, client=client, cancel_command=asyncio.Event(), motor_pulse_count=3
    )
    coordinator.entry.data = PROFILE
    controller = SmartBaseController(coordinator, app=app.BEDTECH)
    session = session_for(controller, client)
    session.address, session.hass = ADDRESS, hass
    return controller, session


@pytest.mark.parametrize("name", ["200IV2", "200iv2", "FC200", "200IV2-extra", "Other"])
def test_discovery_offers_only_the_exact_packet_as_an_alternative(name):
    info = advertisement(local_name=name)
    result = detect_bed_type_detailed(info)
    assert result.bed_type != BED_TYPE
    assert (BED_TYPE in (result.ambiguous_types or ())) == (name == "200IV2")
    assert _confident_auto_detect(result) != BED_TYPE
    if name == "200IV2":
        assert recommend_profile({const.CONF_BED_TYPE: const.BED_TYPE_SMART_BASE}, info, {}) is None
    result = detect_bed_type_detailed(advertisement(raw=False))
    assert BED_TYPE not in (result.bed_type, *(result.ambiguous_types or ()))


@pytest.mark.parametrize("kind", [*UNPROVEN_NAMES, "stale_complete_name"])
def test_discovery_preserves_smart_base_fallback_without_offering_bedtech(kind):
    info = advertisement(age=120) if kind == "stale_complete_name" else unproven_name(kind)
    result = detect_bed_type_detailed(info)
    choices = {result.bed_type, *(result.ambiguous_types or ())}
    assert const.BED_TYPE_SMART_BASE in choices
    assert BED_TYPE not in choices


@pytest.mark.parametrize("defect", [
    "wrong_name", "cached_name", "old", "wrong_address", "newer_conflict", *UNPROVEN_NAMES,
])
async def test_runtime_requires_current_packet_local_identity(hass, defect):
    client = make_client()
    controller, session = make_controller(hass, client)
    kwargs = {
        "wrong_name": {"local_name": "200IV2x"},
        "cached_name": {"raw": False},
        "old": {"age": 100},
        "wrong_address": {"address": "AA:BB:CC:DD:EE:FF"},
        "newer_conflict": {"age": 1},
    }.get(defect, {})
    info = unproven_name(defect) if defect in UNPROVEN_NAMES else advertisement(**kwargs)
    secondary = advertisement(local_name="Other") if defect == "newer_conflict" else None
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", side_effect=[info, secondary]),
        raises_key("bedtech_a8rm_receiver"),
    ):
        await controller.async_on_connect(session)
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("defect", ["two_w1", "wrong_client", "duplicate_tx", "duplicate_rx", "write", "notify"])
async def test_runtime_fails_before_subscribing_to_ambiguous_roles(hass, defect):
    gatt = service()
    tx, rx = gatt.characteristics
    if defect == "duplicate_tx":
        gatt.characteristics.append(MagicMock(uuid=tx.uuid, properties=["read"]))
    elif defect == "duplicate_rx":
        gatt.characteristics.append(MagicMock(uuid=rx.uuid, properties=["indicate"]))
    elif defect == "write":
        tx.properties = ["write-without-response"]
    elif defect == "notify":
        rx.properties = ["indicate"]
    client = make_client(gatt, *([service()] if defect == "two_w1" else []))
    if defect == "wrong_client":
        client.address = "AA:BB:CC:DD:EE:FF"
    controller, session = make_controller(hass, client)
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement()),
        raises_key("bedtech_a8rm_receiver" if defect == "wrong_client" else "bedtech_a8rm_gatt"),
    ):
        await controller.async_on_connect(session)
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_panel_timings_and_qualified_settings(hass):
    client = make_client()
    controller, session = make_controller(hass, client)
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement()),
        virtual_clock() as clock,
    ):
        writes = []

        async def write(char, packet, *, response):
            assert char is client.services[0].characteristics[0] and response is True
            writes.append((round(clock.elapsed * 1000), packet.hex()))

        client.write_gatt_char.side_effect = write
        await controller.async_on_connect(session)
        assert client.start_notify.await_args.args[0] is client.services[0].characteristics[1]
        assert writes == [(300, "6e02010071")]
        clock.begin_phase()
        writes.clear()
        await controller.motor_control_specs[0].open_fn(controller)
        await controller.preset_flat()
        await controller.preset_zero_g()
        await controller.lights_toggle()
        save = next(spec for spec in controller.controller_button_specs if spec.requires_confirmation)
        await save.press_fn(controller)
        assert writes == [
            (150, "6e01002493"), (300, "6e01002493"), (450, "6e01002493"),
            (500, "6e01006edd"), (500, "6e010031a0"), (650, "6e01006edd"),
            (650, "6e010045b4"), (800, "6e01006edd"), (800, "6e01003cab"), (950, "6e01006edd"),
            (3950, "6e010066d5"), (4100, "6e01006edd"),
        ]
        clock.begin_phase()
        writes.clear()
        await controller._query()
        assert writes == [(0, "6e0a000179"), (500, "6e1a000088")]
        report(controller, client, "6e09010078")
        assert "alarm" not in controller.protocol_diagnostics["settings_flags"]
        assert not controller.controller_button_available("smart_base_cancel_alarm")
        assert all(spec.key != "smart_base_cancel_alarm" for spec in controller.controller_button_specs)
        assert not controller.controller_number_specs
        with raises_key("smart_base_settings"):
            await controller._cancel_alarm()
        report(controller, client, "6e0e00017d")
        writes.clear()
        await controller.set_light_color((1, 2, 3))
        (timeout,) = controller.controller_number_specs
        await timeout.set_fn(controller, 0)
        await timeout.set_fn(controller, 300)
        assert [wire for _, wire in writes] == ["6e0cff017a6e0d020380", "6e0b000079", "6e0b012ca6"]


@pytest.mark.parametrize("action", ["move", "flat", "save"])
async def test_cancelled_action_settles_and_releases_only_if_attempted(hass, action):
    client = make_client()
    controller, session = make_controller(hass, client)
    entered = asyncio.Event()
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement()),
        virtual_clock() as clock,
    ):
        await controller.async_on_connect(session)
        clock.begin_phase()
        wire = []

        async def write(_char, packet, **_kwargs):
            wire.append((round(clock.elapsed * 1000), packet.hex()))
            if not entered.is_set():
                entered.set()
                await asyncio.sleep(0.04)

        client.write_gatt_char.side_effect = write
        operation = {
            "move": lambda: controller.motor_control_specs[0].open_fn(controller),
            "flat": controller.preset_flat,
            "save": controller._save_zero_g,
        }[action]
        task = asyncio.create_task(operation())
        if action == "save":
            await asyncio.sleep(2.9)
        else:
            await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert wire == {
        "move": [(150, "6e01002493"), (240, "6e01006edd")],
        "flat": [(0, "6e010031a0"), (190, "6e01006edd")],
        "save": [],
    }[action]


@pytest.mark.parametrize("action", ["move", "save"])
async def test_old_action_and_notification_cannot_reach_replacement_link(hass, action):
    client = make_client()
    replacement = make_client()
    controller, session = make_controller(hass, client)
    new_session = session_for(controller, replacement)
    new_session.address, new_session.hass = ADDRESS, hass
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement()),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        old_sender, old_receive = client.start_notify.await_args.args
        client.write_gatt_char.reset_mock()
        task = asyncio.create_task(
            controller.motor_control_specs[0].open_fn(controller)
            if action == "move" else controller._save_zero_g()
        )
        await asyncio.sleep(0.2)
        controller._coordinator.client = replacement
        await controller.async_on_connect(new_session)
        old_receive(old_sender, bytearray.fromhex("6e0e00037f"))
        assert not controller.supports_light_color_control
        with pytest.raises(ConnectionError):
            await task
    assert [frame.hex() for frame in frames(replacement)] == ["6e02010071"]
    assert [frame.hex() for frame in frames(client)] == (["6e01002493"] if action == "move" else [])


@pytest.mark.parametrize("live", ["valid", "wrong_gatt", "stale_name", *UNPROVEN_NAMES])
async def test_new_setup_requires_explicit_product_and_successful_verification(hass, live):
    flow = setup_flow(hass)
    flow._verification_possible = lambda: False
    gatt = service()
    if live == "wrong_gatt":
        gatt.characteristics.pop()
    client = make_client(gatt)
    gate = _patch_gate("hci0", -55)
    gate._result[1].address = ADDRESS
    info = (
        unproven_name(live) if live in UNPROVEN_NAMES
        else advertisement(age=120 if live == "stale_name" else 0)
    )
    with (
        gate,
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)) as connect,
    ):
        form = await flow.async_step_richmat_family({"choice": BED_TYPE})
        assert form["step_id"] == "profile_questions"
        invalid = await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: "FC200"})
        assert invalid["errors"] == {const.CONF_PRODUCT_TYPE: "bedtech_a8rm_product"}
        progress = await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: app.PRODUCT})
        task = progress["progress_task"]
        assert task is not None
        await task
        await flow.async_step_setup_progress()
        form = await flow.async_step_verify_connection()
        result = await flow.async_step_verify_connection({"action": "finish"})
    if live == "valid":
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"] | PROFILE == result["data"]
        assert result["data"][const.CONF_MOTOR_COUNT] == 2
    else:
        assert result["type"] is FlowResultType.FORM
        assert form["step_id"] == "retry_bedtech_receiver"
    if live in ("stale_name", *UNPROVEN_NAMES):
        connect.assert_not_awaited()
    else:
        assert connect.await_args.kwargs["use_services_cache"] is False
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("kind", ["valid", "wrong_gatt", *UNPROVEN_NAMES])
async def test_reconfigure_requires_verified_bedtech_receiver(hass, enable_custom_integrations, kind):
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Bed", unique_id=ADDRESS, version=5,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_SMART_BASE,
              const.CONF_PRODUCT_TYPE: app.PRODUCT},
    )
    entry.add_to_hass(hass)
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
    flow_id = result["flow_id"]
    result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: BED_TYPE})
    assert result["step_id"] == "profile_questions"
    schema = result["data_schema"]
    assert schema is not None
    with pytest.raises(vol.Invalid):
        schema({})
    gatt = service()
    if kind == "wrong_gatt":
        gatt.characteristics[1].properties = ["indicate"]
    client = make_client(gatt)
    gate = _patch_gate("hci0", -55)
    gate._result[1].address = ADDRESS
    info = unproven_name(kind) if kind in UNPROVEN_NAMES else advertisement()
    with (
        gate,
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)) as connect,
    ):
        result = await manager.async_configure(flow_id, {const.CONF_PRODUCT_TYPE: app.PRODUCT})
        result = await _advance_progress(hass, result)
    assert entry.data[const.CONF_BED_TYPE] == const.BED_TYPE_SMART_BASE
    assert result["step_id"] == ("migration_confirm" if kind == "valid" else "migration_check_failed")
    if kind == "valid":
        await manager.async_configure(flow_id, {"action": "apply"})
        assert entry.data | PROFILE == entry.data
        assert entry.data[const.CONF_PROFILE_ID] == BED_TYPE
    if kind in UNPROVEN_NAMES:
        connect.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_new_setup_keeps_failed_probe_link_owned_until_retry_closes_it(hass):
    flow = setup_flow(hass)
    gate = _patch_gate("hci0", -55)
    gate._result[1].address = ADDRESS
    lock = async_get_connect_lock(hass, ADDRESS)
    old_client = make_client()
    new_client = make_client()
    retry_allowed = False

    async def disconnect_old():
        if retry_allowed:
            old_client.is_connected = False

    old_client.disconnect.side_effect = disconnect_old

    async def connect(*_args, **_kwargs):
        if not retry_allowed:
            return old_client
        assert not old_client.is_connected
        assert lock.retained_setup_client is None
        return new_client

    with (
        gate,
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement()),
        patch("bleak_retry_connector.establish_connection", AsyncMock(side_effect=connect)) as establish,
    ):
        progress = await flow._finish_with_verify({CONF_ADDRESS: ADDRESS, **PROFILE}, "Bed")
        task = progress["progress_task"]
        assert task is not None
        await task
        await flow.async_step_setup_progress()
        assert not flow.operation.result.succeeded
        assert old_client.is_connected
        assert lock.retained_setup_client is old_client
        with pytest.raises(ConnectionError, match="still owns this address"):
            await lock.acquire()
        assert (await flow.async_step_verify_connection())["step_id"] == "retry_bedtech_receiver"

        retry_allowed = True
        retry = await flow.async_step_retry_bedtech_receiver({"action": "retry"})
        retry_task = retry["progress_task"]
        assert retry_task is not None
        await retry_task
        await flow.async_step_setup_progress()
        assert flow.operation.result.succeeded
        assert lock.retained_setup_client is None
        assert not new_client.is_connected
        establish.assert_awaited()
        assert establish.await_count == 2


@pytest.mark.parametrize("fresh_valid", [False, True])
async def test_proxy_runtime_uses_only_rediscovered_handles(hass, mock_establish_connection, fresh_valid):
    entry = MockConfigEntry(domain=const.DOMAIN, data={CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", **PROFILE})
    entry.add_to_hass(hass)
    cached = make_client()
    new_gatt = service()
    if not fresh_valid:
        new_gatt.characteristics.pop()
    fresh = make_client(new_gatt)
    mock_establish_connection.side_effect = [cached, fresh]
    adapter = MagicMock(source="proxy", connectable=True, available_sources=["proxy"], rssi=-53)
    adapter.device.address = ADDRESS
    adapter.device.name = app.NAME
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    module = "custom_components.adjustable_bed.coordinator_connection"
    with (
        patch(module + ".select_adapter", AsyncMock(return_value=adapter)),
        patch(module + ".client_source", return_value="proxy"),
        patch(module + ".client_uses_esphome_proxy", return_value=True),
        patch(module + ".async_clear_proxy_gatt_cache", AsyncMock(return_value=True)) as clear,
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement()),
    ):
        try:
            assert await coordinator.async_connect() is fresh_valid
        finally:
            await coordinator.async_shutdown()
    clear.assert_awaited_once()
    assert clear.await_args.args[0] is cached and clear.await_args.kwargs["require_device_clear"]
    assert [call.kwargs["use_services_cache"] for call in mock_establish_connection.await_args_list] == [
        False, False,
    ]
    cached.start_notify.assert_not_awaited()
    cached.write_gatt_char.assert_not_awaited()
    if fresh_valid:
        assert fresh.write_gatt_char.await_args.args[0] is new_gatt.characteristics[0]
    else:
        fresh.start_notify.assert_not_awaited()
        fresh.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("action", ["move", "flat"])
async def test_preempting_stop_consumes_same_link_cleanup(
    hass, mock_coordinator_connected, mock_bleak_client, action,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", **PROFILE},
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = mock_bleak_client
    client.address = ADDRESS
    client.services = [service()]
    client.start_notify = AsyncMock()
    client.write_gatt_char = AsyncMock()
    submitted, complete = asyncio.Event(), asyncio.Event()
    command = "6e01002493" if action == "move" else "6e010031a0"

    async def write(_char, packet, **_kwargs):
        if packet.hex() == command:
            submitted.set()
            await complete.wait()

    try:
        with (
            patch("homeassistant.components.bluetooth.async_last_service_info",
                  return_value=advertisement()),
            virtual_clock(),
        ):
            assert await coordinator.async_connect()
            client.write_gatt_char.reset_mock()
            client.write_gatt_char.side_effect = write
            movement = asyncio.create_task(coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.motor_control_specs[0].open_fn(ctrl)
                if action == "move" else ctrl.preset_flat(),
            ))
            await asyncio.wait_for(submitted.wait(), 2)
            stop = asyncio.create_task(coordinator.async_stop_command())
            await asyncio.sleep(0)
            assert not stop.done()
            complete.set()
            await asyncio.gather(movement, stop)
        assert [frame.hex() for frame in frames(client)] == [command, "6e01006edd"]
    finally:
        await coordinator.async_shutdown()
