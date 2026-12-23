"""SVEN & SON 2.0.1 layout, wire and runtime admission."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
import voluptuous as vol
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat.svenson import SvenSonController, select_link
from custom_components.adjustable_bed.beds.richmat_classic.discovery import matching_apps
from custom_components.adjustable_bed.beds.richmat_classic.requests import Request
from custom_components.adjustable_bed.beds.richmat_classic.transport import ROUTES
from custom_components.adjustable_bed.const import BED_TYPE_RICHMAT_CLASSIC_APPS
from custom_components.adjustable_bed.controller_state import ControllerState, StateUpdate
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import svenson
from tests.hold_lease_wire import virtual_clock
from tests.test_richmat_classic_transport import Service, Services, channel, route
from tests.test_richmat_family_flow import answer, fields, setup_flow

ADDRESS = "11:22:33:44:55:66"

# APK 198 follow-up, A8RM signed XML and inert dispatch vectors. A8RM has
# no legacy motor operands and no mode selector.
A8RM = {
    "back": ("24", "25", "6e01002493", "6e01002594"),
    "legs": ("26", "27", "6e01002695", "6e01002796"),
    "flat": ("31", "6e010031a0"),
    "zero_g": ("45", "6e010045b4"),
    "save_zero_g": ("66", "6e010066d5"),
    "light_toggle": ("3c", "6e01003cab"),
    "end": ("6e", "6e01006edd"),
}

GVRM_HEAD = (
    ("back_up", "31", "6e010031a0"),
    ("back_down", "32", "6e010032a1"),
    ("svenson_head_massage_up", "37", "6e010037a6"),
    ("svenson_head_massage_down", "38", "6e010038a7"),
    ("svenson_head_massage_toggle", "35", "6e010035a4"),
)
GVRM_NORDIC = {
    "svenson_gvrm_tv": "42",
    "svenson_gvrm_lounge": "43",
    "svenson_gvrm_zero_gravity": "44",
    "svenson_gvrm_flat": "45",
    "svenson_gvrm_bed_light": "46",
    "svenson_gvrm_massage_off": "47",
}


def client_for(*services):
    return SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=Services(services),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )


def controller_for(client, *, layout="A8RM", name="200IV2"):
    state = ControllerState()

    def receive(*updates: StateUpdate) -> None:
        state.update((update.key, update.value) for update in updates)

    coordinator = SimpleNamespace(
        entry=SimpleNamespace(data={"product_type": layout}),
        client=client,
        cancel_command=asyncio.Event(),
        position_started_at=None,
        position_side=None,
        motor_pulse_count=2,
        motor_count=2,
        name="Bed",
        address=ADDRESS,
        record_command_trace=Mock(),
        mark_position_estimate_untrusted=Mock(),
        handle_controller_state_update=Mock(),
        handle_controller_state_updates=receive,
        controller_state=state,
    )
    controller = SvenSonController(coordinator, device_name=name)
    return controller, SimpleNamespace(
        client=client,
        coordinator=coordinator,
        address=ADDRESS,
        is_current=lambda: coordinator.client is client,
        async_start_notify=controller.start_notify,
    )


@pytest.mark.parametrize("index", (0, 2))
async def test_gvrm_head_keys_use_their_held_frames_on_both_routes(index):
    client = client_for(route(index))
    controller, session = controller_for(client, layout="GVRM", name="GVRM-01")
    with virtual_clock():
        await controller.async_on_connect(session)
        (axis,) = controller.motor_control_specs
        assert axis.key == "back"
        assert not controller.controller_select_specs
        buttons = {spec.key: spec for spec in controller.controller_button_specs}
        assert not any("foot" in key for key in (*buttons, *controller.held_control_options))
        assert set(GVRM_NORDIC) <= buttons.keys()
        assert set(GVRM_NORDIC).intersection(controller.held_control_options) == (
            set(GVRM_NORDIC) if index == 2 else set()
        )
        actions = {"back_up": axis.open_fn, "back_down": axis.close_fn}
        actions.update((key, spec.press_fn) for key, spec in buttons.items())
        for key, raw, framed in GVRM_HEAD:
            client.write_gatt_char.reset_mock()
            await actions[key](controller)
            command, release = (raw, "6e") if index == 2 else (framed, "6e01006edd")
            assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
                command, command, release,
            ]


async def test_gvrm_nordic_keys_reject_a_stale_press_after_changing_to_framed():
    client = client_for(route(2))
    controller, session = controller_for(client, layout="GVRM", name="GVRM")
    framed = client_for(route(0))
    coordinator = session.coordinator
    framed_controller = SvenSonController(coordinator, device_name="GVRM")
    framed_session = SimpleNamespace(
        client=framed,
        address=ADDRESS,
        is_current=lambda: coordinator.client is framed,
        async_start_notify=framed_controller.start_notify,
    )
    with virtual_clock():
        await controller.async_on_connect(session)
        buttons = {spec.key: spec for spec in controller.controller_button_specs}
        for key, command in GVRM_NORDIC.items():
            client.write_gatt_char.reset_mock()
            await buttons[key].press_fn(controller)
            assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
                command, command, "6e",
            ]
        controller.on_disconnect()
        assert set(GVRM_NORDIC) <= set(controller.held_control_options)
        coordinator.client = framed
        await framed_controller.async_on_connect(framed_session)
        framed.write_gatt_char.reset_mock()
        for key in GVRM_NORDIC:
            assert key not in controller.held_control_options
            assert key not in framed_controller.held_control_options
            with pytest.raises(ServiceValidationError, match="requires Nordic"):
                framed_controller.validate_button_press(key)
            with pytest.raises(ServiceValidationError, match="requires Nordic"):
                await buttons[key].press_fn(framed_controller)
            with pytest.raises(ServiceValidationError, match="requires Nordic"):
                await framed_controller.hold_control(key, 450)
        framed.write_gatt_char.assert_not_awaited()


async def test_gvrm_held_head_command_starts_on_tick_and_releases_on_its_link():
    client = client_for(route(0))
    controller, session = controller_for(client, layout="GVRM", name="GVRM")
    sent = []
    with virtual_clock() as clock:
        await controller.async_on_connect(session)
        start = clock.now

        async def record(_char, data, **_kwargs):
            sent.append((round((clock.now - start) * 1000), data.hex()))

        client.write_gatt_char.side_effect = record
        await controller.hold_control("svenson_head_massage_up", 460)
    assert sent == [(150, "6e010037a6"), (300, "6e010037a6"), (450, "6e010037a6"), (510, "6e01006edd")]


async def test_btrm_numbers_modes_in_both_command_and_release_packets():
    client = client_for(route(0))
    controller, session = controller_for(client, layout="BTRM", name="BTRM")
    with virtual_clock():
        await controller.async_on_connect(session)
        (selector,) = controller.controller_select_specs
        assert selector.options == ("0", "1", "2")
        for mode in selector.options[1:]:
            await selector.select_fn(controller, mode)
            await controller.preset_flat()
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "6e02010071", "6e010131a1", "6e01016ede", "6e010231a2", "6e01026edf",
    ]


async def test_svenson_reset_offers_only_a_confirmed_clear_action():
    client = client_for(route(0))
    controller, session = controller_for(client, layout="D7RM", name="D7RM")
    with virtual_clock():
        await controller.async_on_connect(session)
        reset = next(spec for spec in controller.controller_button_specs if spec.key == "svenson_reset")
        assert reset.requires_confirmation and reset.enforce_confirmation and reset.hold is None
        await reset.press_fn(controller)
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "6e02010071", "6e010062d1", "6e01006edd",
    ]


@pytest.mark.parametrize(
    ("name", "layouts"),
    [
        ("200IV2-bed", ("A8RM",)),
        ("a8rm", ("A8RM",)),
        (" 200IV2", ()),
        ("208A14", ("A8RM",)),
        ("FC200", ("A8RM",)),
        ("400I", ("A0RM",)),
        ("MPE_HJ002", ("TWRM",)),
        ("MPE_HJ006-1", ("BNRM",)),
        ("ZRS3-101", ("APRM", "AQRM")),
        ("F6RM-101", ("F6RM",)),
        ("6CRM-legacy", ("6CRM",)),
        ("OTRM-101", ("OTRM", "O0RM")),
        ("B6RU", ()),
        ("ZR90", ()),
        ("L&P ADJBED", ()),
        ("COOL", ()),
        ("6HRM", ()),
        ("WFRM", ()),
    ],
)
def test_ordinary_name_and_picker_cases(name, layouts):
    assert svenson.layouts_for_name(name) == layouts
    assert ("svenson" in matching_apps(name, (ROUTES[0][0],))) == bool(layouts)


def test_code_entry_needs_the_concrete_saved_layout():
    assert len(svenson.LAYOUTS) == 563
    for name in ("209A05", "Cool Touch", "QRRM"):
        assert "A8RM" in svenson.layouts_for_name(name)
        assert "QRRM" not in svenson.layouts_for_name(name)
    assert "svenson" not in matching_apps("A8RM")


@pytest.mark.parametrize("layout", ("DTRM", "F6RM", "F4RM", "FRRM"))
def test_once_only_and_hidden_lock_nodes_do_not_publish_controls(layout):
    controller, _ = controller_for(client_for(route(0)), layout=layout, name=layout)
    assert controller.motor_control_specs
    # F4RM's volume up key is a long press of a once-only key: the app sends nothing.
    assert all("lock" not in button.key and button.key != "svenson_music_volume_up"
               for button in controller.controller_button_specs)


async def test_richmat_family_requires_explicit_svenson_layout(hass):
    flow = setup_flow(hass, "200IV2")
    result, finish = await answer(flow, "svenson")
    assert result["step_id"] == "profile_questions"
    schema = fields(result)
    assert set(schema) == {"product_type"}
    assert isinstance(schema["product_type"], vol.Required)
    with pytest.raises(vol.Invalid):
        result["data_schema"]({})
    finish.assert_not_called()

    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_profile_questions({"product_type": "A8RM"})
    saved = finish.call_args.args[0]
    assert saved["bed_type"] == BED_TYPE_RICHMAT_CLASSIC_APPS
    assert saved["protocol_variant"] == "svenson"
    assert saved["product_type"] == "A8RM"


async def test_layout_picker_uses_advertisement(hass):
    flow = setup_flow(hass, "ZRS3")
    flow._discovery_info.raw = b"\x05\x09ZRS3"
    result, _finish = await answer(flow, "svenson")
    assert {option["value"] for option in next(iter(result["data_schema"].schema.values())).config["options"]} == {
        "APRM", "AQRM",
    }


@pytest.mark.parametrize(("index", "expected"), ((0, "6e01002493"), (2, "34")))
def test_catalog_layout_preserves_distinct_motor_bytes(index, expected):
    client = client_for(route(index))
    controller, _ = controller_for(client, layout="6CRM", name="6CRM-legacy")
    assert controller.panel.motors[0][0] == "back"
    assert controller._encode(select_link(client, ADDRESS), controller.panel.motors[0][1]).hex() == expected


@pytest.mark.parametrize("index", range(4))
async def test_connect_and_a8rm_toggle_use_qualified_roles(index, monkeypatch):
    monkeypatch.setattr(svenson, "STARTUP_MS", 0)
    monkeypatch.setattr(svenson, "TAP_RELEASE_MS", 0)
    client = client_for(route(index))
    controller, session = controller_for(client)
    await controller.async_on_connect(session)
    link = select_link(client, ADDRESS)
    client.start_notify.assert_awaited_once()
    assert client.start_notify.await_args.args[0] is link.notify
    await controller.lights_toggle()
    raw = index == 2
    expected = ("3c", "6e") if raw else ("6e02010071", "6e01003cab", "6e01006edd")
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == list(expected)
    assert all(call.args[0] is link.tx for call in client.write_gatt_char.await_args_list)
    assert not controller.exposes_assumed_toggle_light


@pytest.mark.parametrize("index", (0, 2))
def test_exact_a8rm_opcode_vectors(index):
    raw = index == 2
    client = client_for(route(index))
    controller, _ = controller_for(client)
    link = select_link(client, ADDRESS)
    for key, up, down in controller.panel.motors:
        codes = A8RM[key]
        assert controller._encode(link, up).hex() == codes[0 if raw else 2]
        assert controller._encode(link, down).hex() == codes[1 if raw else 3]
    for key, code in {**controller.profile.codes, "end": controller.profile.stop}.items():
        if key in A8RM:
            assert controller._encode(link, code).hex() == A8RM[key][0 if raw else 1]


def test_precedence_never_borrows_or_falls_through_a_partial_service():
    s1, tx1, rx1, _ = ROUTES[0]
    assert select_link(client_for(route(2), route(0)), ADDRESS).tx.uuid == tx1
    unusable = Service(s1, [channel(tx1, "write"), channel(rx1, "read")])
    duplicate = Service(s1, [channel(tx1, "write"), channel(tx1, "write"), channel(rx1, "notify")])
    for services in ((unusable, route(2)), (duplicate, route(2)), (route(0), route(0)), ()):
        with pytest.raises(BedNotConnectedError):
            select_link(client_for(*services), ADDRESS)


async def test_wrong_name_or_failed_subscription_sends_nothing():
    client = client_for(route(0))
    controller, session = controller_for(client, layout="A8RM", name="400I")
    with pytest.raises(BedNotConnectedError):
        await controller.async_on_connect(session)
    client.start_notify.assert_not_awaited()

    controller, session = controller_for(client)
    client.start_notify.side_effect = OSError("subscription failed")
    with pytest.raises(OSError, match="subscription failed"):
        await controller.async_on_connect(session)
    client.write_gatt_char.assert_not_awaited()
    assert controller.control_characteristic_uuid == ""


async def test_light_tail_cannot_write_to_replacement_session(monkeypatch):
    monkeypatch.setattr(svenson, "TAP_RELEASE_MS", 0)
    original = client_for(route(2))
    replacement = client_for(route(2))
    controller, session = controller_for(original)
    await controller.async_on_connect(session)

    async def replace_connection(*args, **kwargs):
        controller.on_disconnect()
        controller._coordinator.client = replacement
        controller._link = select_link(replacement, ADDRESS)

    original.write_gatt_char.side_effect = replace_connection
    with pytest.raises(BedNotConnectedError):
        await controller.lights_toggle()
    assert original.write_gatt_char.await_args.args[1] == b"\x3c"
    replacement.write_gatt_char.assert_not_awaited()


async def test_ha_cover_and_timed_move_service_use_the_connected_app(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_async_ble_device_from_address,
):
    from homeassistant.const import CONF_ADDRESS, CONF_NAME
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.const import DOMAIN
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
    from custom_components.adjustable_bed.services import async_register_services
    from tests.hold_lease_wire import virtual_clock

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Bed",
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "Bed",
            "bed_type": BED_TYPE_RICHMAT_CLASSIC_APPS,
            "protocol_variant": "svenson",
            "product_type": "A8RM",
            "disable_angle_sensing": True,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    mock_async_ble_device_from_address.return_value.name = "200IV2"
    mock_bleak_client.address = ADDRESS
    service = route(0)
    for handle, characteristic in enumerate(service.characteristics, 1):
        characteristic.descriptors = []
        characteristic.handle = handle
    mock_bleak_client.services = Services([service])
    mock_bleak_client.write_gatt_char = AsyncMock()
    mock_bleak_client.start_notify = AsyncMock()
    try:
        await coordinator.async_prime_offline_controller()
        with virtual_clock():
            assert await coordinator.async_connect()
        assert isinstance(controller := coordinator.controller, SvenSonController)
        assert mock_bleak_client.write_gatt_char.await_args.args[1] == bytes.fromhex("6e02010071")

        cover = AdjustableBedCover(
            coordinator, _build_cover_description(controller.motor_control_specs[0])
        )
        cover.hass = hass
        cover.async_write_ha_state = Mock()
        with virtual_clock():
            await cover.async_open_cover()
        assert mock_bleak_client.write_gatt_char.await_args_list[1].args[1] == bytes.fromhex(
            "6e01002493"
        )
        assert mock_bleak_client.write_gatt_char.await_args.args[1] == bytes.fromhex("6e01006edd")

        mock_bleak_client.write_gatt_char.reset_mock()
        await async_register_services(hass)
        with (
            patch(
                "custom_components.adjustable_bed.services._resolve_sided_targets",
                return_value=([(coordinator, "both")], []),
            ),
            virtual_clock(),
        ):
            await hass.services.async_call(
                DOMAIN,
                "timed_move",
                {"device_id": ["bed"], "motor": "legs", "direction": "down", "duration_ms": 200},
                blocking=True,
            )
        assert [
            call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list
        ] == [
            "6e01002796",
            "6e01002796",
            "6e01006edd",
        ]
    finally:
        await coordinator.async_shutdown()


def _entry_data(layout="A8RM"):
    return {
        "address": ADDRESS,
        "name": "Bed",
        "bed_type": BED_TYPE_RICHMAT_CLASSIC_APPS,
        "protocol_variant": "svenson",
        "product_type": layout,
        "disable_angle_sensing": True,
    }


def _set_gatt(client, complete=True, *, index=0):
    service = route(index)
    for handle, characteristic in enumerate(service.characteristics, 1):
        characteristic.descriptors = []
        characteristic.handle = handle
    if not complete:
        service.characteristics.pop()
    client.services = Services([service])
    client.address = ADDRESS
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock()


@pytest.mark.parametrize("phase", ("setup", "runtime"))
@pytest.mark.parametrize("gatt", ("uncached", "fresh", "stale_roles", "rerouted", "unclearable"))
async def test_exact_gatt_admission_requires_a_fresh_connection(
    hass,
    monkeypatch,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    phase,
    gatt,
):
    from aioesphomeapi import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed import config_flow
    from custom_components.adjustable_bed.const import DOMAIN
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from tests.hold_lease_wire import virtual_clock
    from tests.test_config_flow import _fresh_gate

    source = "svenson-proxy"
    initial, refreshed = client_for(), client_for()
    for client in (initial, refreshed):
        _set_gatt(client, complete=(client is initial or gatt != "stale_roles"))
        client._connected_scanner = SimpleNamespace(source=source)
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = BluetoothProxyFeature.REMOTE_CACHING
        if gatt != "unclearable":
            client._backend._feature_flags |= BluetoothProxyFeature.CACHE_CLEARING
        if gatt == "uncached":
            client._backend._feature_flags = 0
        client.clear_cache = AsyncMock(return_value=True)
        client.disconnect = AsyncMock(
            side_effect=lambda owner=client: setattr(owner, "is_connected", False)
        )
        client.read_gatt_char = AsyncMock(return_value=b"")
    if gatt == "rerouted":
        refreshed._connected_scanner.source = "other-proxy"
    cycles = [initial, refreshed] if gatt not in {"uncached", "unclearable"} else [initial]
    mock_establish_connection.side_effect = cycles
    expect_ok = gatt in {"uncached", "fresh"}
    if phase == "setup":
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        evidence, device = _fresh_gate(source, -55)
        device.name, device.address = "200IV2", ADDRESS
        monkeypatch.setattr(
            config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, device)
        )
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(
            ADDRESS,
            "auto",
            BED_TYPE_RICHMAT_CLASSIC_APPS,
            "svenson",
            svenson_layout="A8RM",
        )
        assert report.connected is expect_ok
        assert report.sven_transport_valid is expect_ok
        assert all(not client.is_connected for client in cycles)
        assert not initial.write_gatt_char.await_count and not refreshed.write_gatt_char.await_count
    else:
        mock_device = mock_async_ble_device_from_address.return_value
        mock_device.name, mock_device.address = "200IV2", ADDRESS
        entry = MockConfigEntry(domain=DOMAIN, data=_entry_data())
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            with virtual_clock():
                assert await coordinator.async_connect() is expect_ok
            if expect_ok:
                authority = refreshed if gatt == "fresh" else initial
                assert [c.args[1].hex() for c in authority.write_gatt_char.await_args_list] == [
                    "6e02010071"
                ]
            else:
                initial.write_gatt_char.assert_not_awaited()
                refreshed.write_gatt_char.assert_not_awaited()
        finally:
            await coordinator.async_shutdown()
    assert initial.clear_cache.await_count == (
        1 if gatt in {"fresh", "stale_roles", "rerouted"} else 0
    )
    assert mock_establish_connection.await_count == len(cycles)
    assert all(
        call.kwargs["use_services_cache"] is False
        for call in mock_establish_connection.await_args_list
    )


@pytest.mark.parametrize("phase", ("setup", "reconfigure"))
@pytest.mark.parametrize("released", (True, False))
async def test_flow_accepts_the_exact_roles_only_after_the_probe_link_closes(
    hass,
    enable_custom_integrations,
    phase,
    released,
):
    from contextlib import ExitStack

    from custom_components.adjustable_bed import config_flow
    from custom_components.adjustable_bed.address_lock import async_get_connect_lock
    from custom_components.adjustable_bed.const import BED_TYPE_RICHMAT
    from tests.form_helpers import finish_new_bed, past_fitting_apps, start_new_bed
    from tests.test_config_flow import _fresh_gate
    from tests.test_sleepys_family_flow import entry_for, finish_check, reconfigure
    from tests.test_vibradorm_family_flow import bluetooth_patches

    client = client_for()
    _set_gatt(client)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", not released))
    client.read_gatt_char = AsyncMock(return_value=b"")
    evidence, device = _fresh_gate("local", -55)
    device.name, device.address = "200IV2", ADDRESS
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, client)
        stack.enter_context(
            patch.object(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
        )
        try:
            if phase == "setup":
                flow = config_flow.AdjustableBedConfigFlow()
                flow.hass, flow.context = hass, {"source": "user"}
                result = await start_new_bed(flow, "typed", "richmat_classic_apps:svenson", ADDRESS)
                assert result["step_id"] == "profile_questions"
                result = await flow.async_step_profile_questions({"product_type": "A8RM"})
                result = await finish_new_bed(flow, result)
                await result["progress_task"]
                result = await flow.async_step_setup_progress()
                assert result["step_id"] == "verify_connection"
                result = await flow.async_step_verify_connection()
                if not released:
                    assert result["step_id"] == "verify_connection"
                    result = await flow.async_step_verify_connection({"action": "finish"})
                    assert result["type"] != "create_entry"
                else:
                    if result["type"] == "form":
                        result = await flow.async_step_verify_connection({})
                    assert result["type"] == "create_entry"
            else:
                entry = entry_for(hass, {"address": ADDRESS, "bed_type": BED_TYPE_RICHMAT})
                original = dict(entry.data)
                result = await past_fitting_apps(hass, await reconfigure(hass, entry))
                manager = hass.config_entries.flow
                if result["step_id"] == "reconfigure_bed_type":
                    result = await manager.async_configure(
                        result["flow_id"],
                        {"bed_type": "richmat_classic_apps:svenson"},
                    )
                else:
                    result = await manager.async_configure(result["flow_id"], {"choice": "svenson"})
                result = await manager.async_configure(result["flow_id"], {"product_type": "A8RM"})
                result = await finish_check(hass, result)
                assert entry.data == original
                if released:
                    assert result["step_id"] == "migration_confirm"
                    applied = await manager.async_configure(result["flow_id"], {"action": "apply"})
                    assert applied["reason"] == "migration_applied"
                    assert entry.data["protocol_variant"] == "svenson"
                else:
                    assert result["step_id"] == "migration_check_failed"
            assert connect.await_args.kwargs["use_services_cache"] is False
            client.write_gatt_char.assert_not_awaited()
            assert (async_get_connect_lock(hass, ADDRESS).retained_setup_client is None) is released
        finally:
            client.is_connected = False


@pytest.fixture
def load_svenson(
    hass,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_async_ble_device_from_address,
):
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.const import DOMAIN
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from custom_components.adjustable_bed.runtime_data import loaded_runtime
    from tests.hold_lease_wire import virtual_clock

    async def load(layout, name, *, gatt_index=0):
        _set_gatt(mock_bleak_client, index=gatt_index)
        mock_device = mock_async_ble_device_from_address.return_value
        mock_device.name, mock_device.address = name, ADDRESS
        entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data=_entry_data(layout))
        entry.add_to_hass(hass)
        registry = er.async_get(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        target = loaded_runtime(hass, entry.entry_id)
        assert isinstance(target, AdjustableBedCoordinator)
        with virtual_clock():
            assert await target.async_connect()
        mock_bleak_client.write_gatt_char.reset_mock()
        device = next(
            item.device_id
            for item in registry.entities.values()
            if item.config_entry_id == entry.entry_id and item.device_id
        )
        return target, mock_bleak_client, device, registry

    return load


async def test_btrm_restores_mode_on_a_new_connection(hass, load_svenson):
    from custom_components.adjustable_bed.const import DOMAIN

    target, client, _, registry = await load_svenson("BTRM", "BTRM")
    entity = registry.async_get_entity_id(
        "select", DOMAIN, target.entity_unique_id("controller_select_svenson_mode")
    )
    assert entity is not None
    try:
        with virtual_clock():
            await hass.services.async_call(
                "select", "select_option", {"entity_id": entity, "option": "2"}, blocking=True
            )
            original = target.controller
            await target.async_disconnect(reason="idle_timeout")
            assert await target.async_connect()
            assert target.controller is not original
            await target.async_execute_controller_command(lambda controller: controller.preset_flat())
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
            "6e02010071", "6e010231a2", "6e01026edf",
        ]
    finally:
        assert await hass.config_entries.async_unload(target.entry.entry_id)


@pytest.mark.parametrize("layout", ("A8RM", "BNRM"))
async def test_registered_saves_require_confirmed_actions(hass, load_svenson, layout):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed.const import DOMAIN
    from tests.hold_lease_wire import virtual_clock

    numbered = layout == "BNRM"
    key = "program_memory_3" if numbered else "svenson_save_zero_g"
    target, client, device, registry = await load_svenson(layout, layout)
    entity = registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_{key}")
    assert entity is not None
    assert (state := hass.states.get(entity)) is not None
    assert state.attributes["requires_confirmation"] is True

    async def preset(action, slot, **options):
        await hass.services.async_call(
            DOMAIN,
            action,
            {"device_id": device, "preset": slot, **options},
            blocking=True,
        )

    def frames():
        return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]

    try:
        with virtual_clock():
            with pytest.raises(ServiceValidationError) as error:
                await hass.services.async_call(
                    "button", "press", {"entity_id": entity}, blocking=True
                )
            assert error.value.translation_key == "button_confirmation_required"
            if numbered:
                assert (
                    registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_program_memory_2")
                    is None
                )
                assert (
                    registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_preset_memory_2")
                    is None
                )
                with pytest.raises(ServiceValidationError) as error:
                    await preset("save_preset", 3)
                assert error.value.translation_key == "button_confirmation_required"
                with pytest.raises(ServiceValidationError):
                    await preset("save_preset", 2, confirmed=True)
                with pytest.raises(ServiceValidationError):
                    await preset("goto_preset", 2)
            assert frames() == []
            await hass.services.async_call(
                DOMAIN,
                "press_confirmed",
                {"entity_id": entity, "confirmed": True},
                blocking=True,
            )
            assert frames() == ["6e01002d9c" if numbered else "6e010066d5", "6e01006edd"]
            if numbered:
                await preset("goto_preset", 3)
                await preset("save_preset", 3, confirmed=True)
                assert frames()[-4:] == ["6e0100309f", "6e01006edd", "6e01002d9c", "6e01006edd"]
    finally:
        assert await hass.config_entries.async_unload(target.entry.entry_id)


async def test_d7rm_one_way_raise_via_hold_control(hass, load_svenson):
    from custom_components.adjustable_bed.const import DOMAIN
    from tests.hold_lease_wire import virtual_clock

    target, client, device, registry = await load_svenson("D7RM", "ZRS1")
    try:
        entity = registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_svenson_combined_raise")
        assert (state := hass.states.get(entity)) is not None
        assert state.attributes["held_control"] == "svenson_combined_raise"
        assert registry.async_get_entity_id("cover", DOMAIN, f"{ADDRESS}_head_feet") is None
        with virtual_clock():
            await hass.services.async_call(
                DOMAIN,
                "hold_control",
                {"device_id": device, "control": "svenson_combined_raise", "duration": 0.2},
                blocking=True,
            )
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
            "6e01002998",
            "6e01002998",
            "6e01006edd",
        ]
    finally:
        assert await hass.config_entries.async_unload(target.entry.entry_id)


@pytest.mark.parametrize("action", ("bed", "cover"))
async def test_registered_stop_stays_bound_to_the_admitted_session(
    hass,
    load_svenson,
    mock_establish_connection,
    monkeypatch,
    action,
):
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.adjustable_bed.const import DOMAIN

    target, original, device, registry = await load_svenson("A8RM", "A8RM")
    replacement = client_for()
    _set_gatt(replacement)
    replacement.disconnect = AsyncMock(
        side_effect=lambda: setattr(replacement, "is_connected", False)
    )
    queued = asyncio.Event()
    send_stop = target._async_send_stop_command

    async def wait_to_send(*args, **kwargs):
        queued.set()
        await send_stop(*args, **kwargs)

    monkeypatch.setattr(target, "_async_send_stop_command", wait_to_send)
    if action == "bed":
        domain, service, data = DOMAIN, "stop_all", {"device_id": device}
    else:
        entity = registry.async_get_entity_id("cover", DOMAIN, f"{ADDRESS}_back")
        assert entity is not None
        domain, service, data = "cover", "stop_cover", {"entity_id": entity}

    try:
        async with target._command_lock:
            stop = asyncio.create_task(
                hass.services.async_call(domain, service, data, blocking=True)
            )
            await asyncio.wait_for(queued.wait(), 2)
            original.is_connected = False
            target._client = replacement
            target._controller = SvenSonController(target, device_name="A8RM")
            target._controller._link = select_link(replacement, ADDRESS)
            target._position_connection_generation += 1
        with pytest.raises(HomeAssistantError):
            await stop
        original.write_gatt_char.assert_not_awaited()
        replacement.write_gatt_char.assert_not_awaited()
        assert mock_establish_connection.await_count == 1
    finally:
        assert await hass.config_entries.async_unload(target.entry.entry_id)


async def test_change_app_requires_release_before_another_app_can_finish(
    hass,
    enable_custom_integrations,
    monkeypatch,
):
    from contextlib import ExitStack

    from custom_components.adjustable_bed import config_flow
    from custom_components.adjustable_bed.address_lock import async_get_connect_lock
    from tests.form_helpers import finish_new_bed, start_new_bed
    from tests.test_config_flow import _fresh_gate
    from tests.test_vibradorm_family_flow import bluetooth_patches

    client = client_for()
    _set_gatt(client)
    client.disconnect = AsyncMock()
    client.read_gatt_char = AsyncMock(return_value=b"")
    evidence, device = _fresh_gate("local", -55)
    device.name, device.address = "200IV2", ADDRESS
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": "user"}
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, client)
        stack.enter_context(
            patch.object(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
        )
        try:
            result = await start_new_bed(flow, "typed", "richmat_classic_apps:svenson", ADDRESS)
            result = await flow.async_step_profile_questions({"product_type": "A8RM"})
            result = await finish_new_bed(flow, result)
            await result["progress_task"]
            await flow.async_step_setup_progress()
            await flow.async_step_verify_connection()
            owner = async_get_connect_lock(hass, ADDRESS)
            assert owner.retained_setup_client is client

            result = await flow.async_step_verify_connection({"action": "change_app"})
            assert result["step_id"] == "select_app"

            # Maxprime can otherwise finish with no usable connection to probe.
            monkeypatch.setattr(flow, "_verification_possible", lambda: False)
            alt = {"bed_type": "richmat_classic_apps:maxprime"}
            blocked = await flow.async_step_select_app(alt)
            assert blocked["step_id"] == "select_app"
            assert blocked["errors"] == {"base": "svenson_probe_release"}
            assert owner.retained_setup_client is client

            client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
            result = await flow.async_step_select_app(alt)
            assert result["step_id"] == "profile_questions"
            result = await flow.async_step_profile_questions({"product_type": "A8RM"})
            result = await finish_new_bed(flow, result)
            assert result["type"] == "create_entry"
            assert result["data"]["address"] == ADDRESS
            assert result["data"]["protocol_variant"] == "maxprime"
            assert owner.retained_setup_client is None
            connect.assert_awaited_once()
            client.write_gatt_char.assert_not_awaited()
        finally:
            client.is_connected = False


@pytest.mark.parametrize(
    ("index", "expected"),
    [(0, ["6e01002f9e", "6e01006edd"]), (2, ["2f", "6e"])],
)
async def test_registered_bnrm_flat_uses_the_signed_one_shot(hass, load_svenson, index, expected):
    from custom_components.adjustable_bed.const import DOMAIN
    from tests.hold_lease_wire import virtual_clock

    target, client, _device, registry = await load_svenson("BNRM", "MPE_HJ006", gatt_index=index)
    try:
        entity_id = registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_preset_flat")
        assert entity_id is not None
        with virtual_clock():
            await hass.services.async_call(
                "button", "press", {"entity_id": entity_id}, blocking=True
            )
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == expected
    finally:
        assert await hass.config_entries.async_unload(target.entry.entry_id)


@pytest.mark.parametrize("index", (0, 2))
async def test_live_alarm_uses_layout_operand_and_atomic_link(index, monkeypatch):
    from homeassistant.util import dt as dt_util

    client = client_for(route(index))
    controller, session = controller_for(client, layout="P4RM", name="P4RM")
    now = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    monkeypatch.setattr(dt_util, "now", lambda: now)
    with virtual_clock():
        await controller.async_on_connect(session)
    client.write_gatt_char.reset_mock()
    receive = client.start_notify.call_args.args[1]

    async def write(char, data, **_kwargs):
        if data.hex() == "6e08010178":
            receive(char, bytearray.fromhex("6e0901"))
            receive(char, bytearray.fromhex("0078"))

    client.write_gatt_char.side_effect = write
    assert controller.alarm_capability is not None
    assert controller.alarm_capability.live_check
    with virtual_clock() as clock:
        start = clock.now
        await controller.configure_alarm(AlarmRequest(
            enabled=True, hour=10, minute=0, wake_action="memory_2",
            massage=True, massage_zone="both", reference_time=now,
        ))
        assert clock.now - start == pytest.approx(0.3)
        await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=now))
    assert [c.args[1].hex() for c in client.write_gatt_char.await_args_list] == [
        "6e08010178", "6e05a00013", "6e0605a61f", "6e05000073", "6e06000074",
    ]


async def test_direct_alarm_and_aroma_through_registered_actions(hass, load_svenson, monkeypatch):
    from homeassistant.util import dt as dt_util

    from custom_components.adjustable_bed.const import DOMAIN

    now = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    monkeypatch.setattr(dt_util, "now", lambda: now)
    target, client, device, _ = await load_svenson("BCRM", "BCRM-direct")
    receive = client.start_notify.call_args.args[1]

    async def write(char, data, **_kwargs):
        if data.hex() == "6e1a000088":
            receive(char, bytearray.fromhex("6e1a000189"))
        if data.hex() == "6e0a000179":
            receive(char, bytearray.fromhex("6e0e00017d"))

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock():
            await hass.services.async_call(DOMAIN, "set_alarm", {
                "device_id": device, "enabled": True, "time": "10:00:00", "wake_action": "zero_g",
            }, blocking=True)
            await hass.services.async_call(DOMAIN, "richmat_classic", {
                "device_id": device, "operation": "aroma", "aroma_times": (44, 10, 1),
            }, blocking=True)
            await hass.services.async_call(DOMAIN, "richmat_classic", {
                "device_id": device, "operation": "lamp_timeout", "seconds": 300,
            }, blocking=True)
            await hass.services.async_call(DOMAIN, "richmat_classic", {
                "device_id": device, "operation": "rgb", "rgb_color": (0x12, 0x34, 0x56),
            }, blocking=True)
        assert [c.args[1].hex() for c in client.write_gatt_char.await_args_list] == [
            "6e05a00013", "6e060545be", "6e1a000088", "6e1b002cb5", "6e1c000a94",
            "6e1d00018c", "6e0a000179", "6e0b012ca6", "6e0cff128b6e0d345605",
        ]
    finally:
        assert await hass.config_entries.async_unload(target.entry.entry_id)


async def test_invalid_lamp_reply_cannot_admit_rgb():
    client = client_for(route(2))
    controller, session = controller_for(client)
    await controller.async_on_connect(session)
    receive = client.start_notify.call_args.args[1]

    async def write(char, _data, **_kwargs):
        receive(char, bytearray.fromhex("6e0e00017e"))

    client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(ServiceValidationError):
        await controller.async_execute_richmat_classic_request(Request("rgb", color=(1, 2, 3)))
    assert [c.args[1].hex() for c in client.write_gatt_char.await_args_list] == ["6e0a000179"]


async def test_alarm_keeps_the_occurrence_selected_at_admission(monkeypatch):
    from homeassistant.util import dt as dt_util

    client = client_for(route(2))
    controller, session = controller_for(client, layout="BCRM", name="BCRM")
    reference = datetime(2026, 12, 5, 9, 59, 59, tzinfo=UTC)
    monkeypatch.setattr(dt_util, "now", lambda: datetime(2026, 12, 5, 10, 0, 1, tzinfo=UTC))
    with virtual_clock():
        await controller.async_on_connect(session)
        await controller.configure_alarm(AlarmRequest(
            enabled=True, hour=10, minute=0, wake_action="zero_g", reference_time=reference,
        ))
    assert [c.args[1].hex() for c in client.write_gatt_char.await_args_list] == [
        "6e05010074", "6e060045b9",
    ]


async def test_catalog_massage_pair_is_one_switch():
    client = client_for(route(2))
    controller, session = controller_for(client, layout="C2RM", name="C2RM")
    switch, = controller.controller_switch_specs
    assert switch.key == "svenson_massage"
    assert not {"svenson_massage_on", "svenson_massage_off"}.intersection(
        button.key for button in controller.controller_button_specs
    )
    with virtual_clock() as clock:
        await controller.async_on_connect(session)
        await switch.set_fn(controller, True)
        start = clock.now
        await switch.set_fn(controller, False)
        assert clock.now - start == pytest.approx(3.15)
    assert [c.args[1].hex() for c in client.write_gatt_char.await_args_list] == [
        "5d", "6e", "47", "6e",
    ]


async def _timed_writes(layout, index, action):
    """Connect ``layout`` on route ``index`` and time each write of ``action`` in ms."""
    client = client_for(route(index))
    controller, session = controller_for(client, layout=layout, name=layout)
    sent = []
    with virtual_clock() as clock:
        await controller.async_on_connect(session)
        start = clock.now

        async def record(_char, data, **_kwargs):
            sent.append((round((clock.now - start) * 1000), data.hex()))

        client.write_gatt_char.side_effect = record
        await action(controller)
    return sent


def _button(key):
    async def press(controller):
        spec = next(spec for spec in controller.controller_button_specs if spec.key == key)
        await spec.press_fn(controller)

    return press


# APK 198 audit-corrections CATALOG.tsv bindings of visible controls outside
# the panel fields: the gesture decides the wait, each wire its own operand.
@pytest.mark.parametrize(
    ("layout", "key", "index", "expected"),
    [
        ("ZHRM", "svenson_unwind", 0, [(0, "6e01008cfb"), (150, "6e01006edd")]),
        ("ZHRM", "svenson_save_unwind", 2, [(3000, "8d"), (3150, "6e")]),
        # FIRM saves Reading on a tap and recalls it with a long press.
        ("FIRM", "svenson_save_reading", 0, [(0, "6e0100f362"), (150, "6e01006edd")]),
        ("FIRM", "svenson_reading", 0, [(3000, "6e0100f261"), (3150, "6e01006edd")]),
        ("FGRM", "svenson_control_lock", 2, [(4950, "84"), (5100, "6e")]),
        # AORM's lock key has no tap action: END after 50 ms framed, none on Nordic.
        ("AORM", "svenson_control_lock", 0, [(4950, "6e010084f3"), (5000, "6e01006edd")]),
        ("AORM", "svenson_control_lock", 2, [(4950, "84")]),
        ("FMRM", "svenson_light_off", 0, [(4950, "6e010075e4"), (5100, "6e01006edd")]),
        ("R2RM", "svenson_massage_intensity_1", 0, [(0, "6e010067d6"), (150, "6e01006edd")]),
        ("R2RM", "svenson_massage_intensity_1", 2, [(0, "4c"), (150, "6e")]),
        ("OWRM", "svenson_one_click_head_down", 0, [(0, "6e01002291"), (150, "6e01006edd")]),
        ("DJRM", "svenson_yoga", 2, [(0, "6b"), (150, "6e")]),
        ("DJRM", "svenson_save_yoga", 0, [(3000, "6e01006ad9"), (3150, "6e01006edd")]),
        ("C2RM", "svenson_release", 0, [(0, "6e01002190"), (150, "6e01006edd")]),
        ("CARM", "svenson_motor_5_up", 0, [(150, "6e010071e0"), (300, "6e010071e0"), (350, "6e01006edd")]),
        ("ZVRM", "svenson_massage_all_off", 2, [(150, "5e"), (300, "5e"), (350, "6e")]),
    ],
)
async def test_catalog_extras_send_their_node_gesture(layout, key, index, expected):
    assert await _timed_writes(layout, index, _button(key)) == expected


# APK 198 audit-corrections CATALOG.tsv speaker keys of the music remotes, with
# their strings.xml operands: key -> name, framed frame, Nordic frame.
_MUSIC = {
    "svenson_bluetooth_music": ("Bluetooth music on/off", "6e0100d847", "d8"),
    "svenson_music_volume_up": ("Music volume up", "6e0100d443", "d4"),
    "svenson_music_volume_down": ("Music volume down", "6e0100d544", "d5"),
    "svenson_music_play_pause": ("Play or pause music", "6e0100d746", "d7"),
    "svenson_previous_music_track": ("Previous music track", "6e0100d241", "d2"),
    "svenson_next_music_track": ("Next music track", "6e0100d342", "d3"),
    "svenson_music_lock": ("Music lock", "6e0100d948", "d9"),
    "svenson_music_volume": ("Cycle music volume", "6e0100b726", "b7"),
    "svenson_music_switch": ("Cycle music track", "6e0100b827", "b8"),
    "svenson_music_off": ("Music off", "6e0100b928", "b9"),
}
_PANEL = ("svenson_bluetooth_music", "svenson_music_volume_up", "svenson_music_volume_down",
          "svenson_music_play_pause", "svenson_previous_music_track", "svenson_next_music_track")


@pytest.mark.parametrize(
    ("layout", "keys"),
    [
        ("CWRM", ("svenson_music_volume", "svenson_music_switch", "svenson_music_off")),
        # F4RM's volume up key sends nothing. No remote offers its music lock key.
        ("F4RM", ("svenson_bluetooth_music", "svenson_music_volume_down", "svenson_music_play_pause",
                  "svenson_previous_music_track", "svenson_next_music_track")),
        ("FGRM", _PANEL),
        ("FMRM", _PANEL),
        ("FNRM", _PANEL),
        ("GDRM", _PANEL),
        ("G7RM", ("svenson_bluetooth_music",)),
        ("GARM", ("svenson_bluetooth_music", "svenson_music_volume_up", "svenson_music_volume_down")),
        ("GKRM", ("svenson_bluetooth_music", "svenson_music_volume_up", "svenson_music_volume_down")),
    ],
)
async def test_music_remote_keys_reach_the_bed_speaker(layout, keys):
    controller, _ = controller_for(client_for(route(0)), layout=layout, name=layout)
    specs = {spec.key: spec for spec in controller.controller_button_specs}
    assert {key for key in specs if key in _MUSIC} == set(keys)
    for key in keys:
        name, framed, nordic = _MUSIC[key]
        spec = specs[key]
        assert spec.translation_placeholders == {"action": name}
        assert not spec.entity_registry_enabled_default and spec.hold is None
        assert await _timed_writes(layout, 0, _button(key)) == [(0, framed), (150, "6e01006edd")]
        assert await _timed_writes(layout, 2, _button(key)) == [(0, nordic), (150, "6e")]


async def test_music_keys_carry_the_selected_mode():
    client = client_for(route(0))
    controller, session = controller_for(client, layout="FNRM", name="FNRM")
    with virtual_clock():
        await controller.async_on_connect(session)
        (mode,) = (spec for spec in controller.controller_select_specs if spec.key == "svenson_mode")
        await mode.select_fn(controller, "1")
        client.write_gatt_char.reset_mock()
        await _button("svenson_bluetooth_music")(controller)
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "6e0101d848", "6e01016ede",
    ]


async def test_registered_catalog_extras(hass, load_svenson):
    from custom_components.adjustable_bed.const import DOMAIN

    target, client, device, registry = await load_svenson("ZHRM", "ZHRM")
    try:
        recall = registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_svenson_unwind")
        save = registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_svenson_save_unwind")
        assert recall is not None and save is not None
        assert hass.states.get(save).attributes["requires_confirmation"] is True
        with virtual_clock():
            await hass.services.async_call("button", "press", {"entity_id": recall}, blocking=True)
            with pytest.raises(ServiceValidationError):
                await hass.services.async_call("button", "press", {"entity_id": save}, blocking=True)
            await hass.services.async_call(
                DOMAIN, "press_confirmed", {"entity_id": save, "confirmed": True}, blocking=True
            )
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
            "6e01008cfb", "6e01006edd", "6e01008dfc", "6e01006edd",
        ]
    finally:
        assert await hass.config_entries.async_unload(target.entry.entry_id)

    target, client, device, registry = await load_svenson("CARM", "CARM")
    try:
        entity = registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_svenson_motor_5_up")
        assert hass.states.get(entity).attributes["held_control"] == "svenson_motor_5_up"
        with virtual_clock():
            await hass.services.async_call(
                DOMAIN,
                "hold_control",
                {"device_id": device, "control": "svenson_motor_5_up", "duration": 0.2},
                blocking=True,
            )
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
            "6e010071e0", "6e010071e0", "6e01006edd",
        ]
    finally:
        assert await hass.config_entries.async_unload(target.entry.entry_id)


@pytest.mark.parametrize(
    ("layout", "slot", "expected"),
    [
        # CMRM, DDRM, F8RM and WLRM save after a five-second press; DDRM's M1 keeps three.
        ("CMRM", 1, [(4950, "6e01002b9a"), (5100, "6e01006edd")]),
        ("DDRM", 1, [(3000, "6e01002b9a"), (3150, "6e01006edd")]),
        ("DDRM", 2, [(4950, "6e01002c9b"), (5100, "6e01006edd")]),
        # OMRM's Set key saves M1 on a tap.
        ("OMRM", 1, [(0, "6e01002b9a"), (150, "6e01006edd")]),
    ],
)
async def test_memory_saves_use_the_layouts_press_time(layout, slot, expected):
    sent = await _timed_writes(layout, 0, lambda c: c.program_memory_confirmed(slot))
    assert sent[-2:] == expected


async def test_five_second_preset_save():
    sent = await _timed_writes("WLRM", 2, _button("svenson_save_tv"))
    assert sent[-2:] == [(4950, "64"), (5100, "6e")]


@pytest.mark.parametrize(
    ("layout", "index", "axis", "up", "down"),
    [
        # U3RM's selected-motor arrows reach motors 3, 4 and 5.
        ("U3RM", 0, "motor_5", "6e010071e0", "6e010072e1"),
        # BERM's motor 4 arrows: 44 on both wires, 42 framed and 45 on Nordic.
        ("BERM", 0, "motor_4", "6e010044b3", "6e010042b1"),
        ("BERM", 2, "motor_4", "44", "45"),
        ("BORM", 0, "tilt", "6e01002291", "6e01002190"),
    ],
)
async def test_catalog_motor_rows_are_covers(layout, index, axis, up, down):
    client = client_for(route(index))
    controller, session = controller_for(client, layout=layout, name=layout)
    spec = next(spec for spec in controller.motor_control_specs if spec.key == axis)
    with virtual_clock():
        await controller.async_on_connect(session)
        for move, frame in ((spec.open_fn, up), (spec.close_fn, down)):
            client.write_gatt_char.reset_mock()
            await move(controller)
            assert client.write_gatt_char.await_args_list[0].args[1].hex() == frame


@pytest.mark.parametrize(
    ("layout", "index", "action", "frame"),
    [
        # ONRM's Flat sends 38 on Nordic; its Position 1 key sends 31 there.
        ("ONRM", 2, lambda c: c.preset_flat(), "38"),
        ("ONRM", 2, _button("svenson_position_1"), "31"),
        ("6CRM", 2, _button("svenson_combined_raise"), "38"),
        ("CMRM", 0, _button("svenson_combined_raise"), "6e01002998"),
        ("M9RM", 0, lambda c: c.preset_zero_g(), "6e01006bda"),
        ("M9RM", 0, _button("svenson_save_zero_g"), "6e01006ad9"),
        ("BERM", 0, lambda c: c.set_massage_timer(15), "6e01005fce"),
        ("A3RM", 0, lambda c: c.set_massage_timer(10), "6e01005fce"),
        ("DXRM", 0, lambda c: c.set_synchro(True), "6e0100bc2b"),
    ],
)
async def test_catalog_layout_fields_send_the_app_operand(layout, index, action, frame):
    sent = await _timed_writes(layout, index, action)
    assert frame in [data for _, data in sent]


@pytest.mark.parametrize(
    ("index", "expected"), ((0, [(3000, "6e0100bd2c"), (3050, "6e01006edd")]), (2, [(3000, "bd")]))
)
async def test_dxrm_synchronization_is_a_long_only_press(index, expected):
    assert await _timed_writes("DXRM", index, lambda c: c.set_synchro(False)) == expected


@pytest.mark.parametrize("layout", ("BRRM", "YFRM", "YGRM"))
async def test_hold_mode_makes_the_apps_toggled_recalls_held(layout):
    client = client_for(route(0))
    controller, session = controller_for(client, layout=layout, name=layout)
    (gesture,) = controller.controller_select_specs
    assert gesture.options == ("release", "hold")
    assert not {"svenson_release", "svenson_hold"} & {b.key for b in controller.controller_button_specs}

    def frames():
        frames = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
        client.write_gatt_char.reset_mock()
        return frames

    with virtual_clock() as clock:
        await controller.async_on_connect(session)
        frames()
        # The hold control works in both modes; Press and release holds send a tap.
        assert "flat" in controller.held_control_options
        await controller.hold_control("flat", 460)
        assert frames() == ["6e010031a0", "6e01006edd"]
        await gesture.select_fn(controller, "hold")
        assert frames() == ["6e01002291", "6e01006edd"]
        assert controller.persisted_app_state == {"gesture": "hold"}
        # Dashboard presses stay plain taps or bursts; the buttons publish no hold.
        assert controller.standard_button_hold_spec("preset_memory_1") is None
        await controller.hold_control("flat", 460)
        assert frames() == ["6e010031a0"] * 4 + ["6e01006edd"]
        # Hold mode shows separate save keys that save on a tap.
        start = clock.now
        await controller.program_memory_confirmed(1)
        assert frames() == ["6e01002b9a", "6e01006edd"]
        assert clock.now - start == pytest.approx(0.15)
        await gesture.select_fn(controller, "release")
        assert frames() == ["6e01002190", "6e01006edd"]
        await controller.preset_flat()
        assert frames() == ["6e010031a0", "6e01006edd"]
        controller.on_disconnect()
        assert controller._coordinator.controller_state.get("svenson_preset_gesture") == "release"


def test_always_held_recalls_publish_their_hold():
    controller, _ = controller_for(client_for(route(0)), layout="E3RM", name="E3RM")
    assert controller.standard_button_hold_spec("preset_memory_4").control == "memory_4"


async def test_restored_preset_gesture_is_published_before_connecting():
    controller, _ = controller_for(client_for(route(0)), layout="BRRM", name="BRRM")
    controller.restore_persisted_app_state({"gesture": "hold"})
    assert controller._coordinator.controller_state.get("svenson_preset_gesture") == "hold"
