"""RUF Betten Motor 2 setup, receiver reports and the released controls."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.const import CONF_ADDRESS
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.richmat_mh.protocol import GATT_MAPS, Event, finalize
from custom_components.adjustable_bed.beds.ruf_richmat.controller import (
    AppClassifier,
    RufRichmatController,
)
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_BEDTECH,
    BED_TYPE_RICHMAT,
    BED_TYPE_RUF_BETTEN,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.discovery_hints import first_pass
from custom_components.adjustable_bed.number import _position_number_specs
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.select import _select_entities_for
from tests.alarm_helpers import call_set_alarm
from tests.form_helpers import options_of
from tests.hold_lease_wire import virtual_clock

_W1, _TX, _RX = GATT_MAPS[1]
_WAIST = "5e1b00010102020103020403050106020703080109020a030b020203061efb"


def advertisement(name: str, *, device_name: str | None = None):
    info = Mock(
        spec=BluetoothServiceInfoBleak, address="AA:BB:CC:DD:EE:FF",
        rssi=-60, service_uuids=[_W1], manufacturer_data={}, connectable=True,
        device=SimpleNamespace(name=device_name or name), advertisement=None, tx_power=None,
        time=0, source="local", service_data={},
    )
    info.name = name
    return info


@pytest.mark.parametrize("name", ["MNRN001", "mPrN001", "cOoL tOuCh 12", "BQRM"])
def test_scan_name_offers_motor2_without_replaceable_profile_inference(name):
    info = advertisement(name)
    result = detect_new_bed(info)
    assert result.bed_type == BED_TYPE_RICHMAT
    assert BED_TYPE_RUF_BETTEN in (result.ambiguous_types or ())
    assert result.variant is None
    info.service_uuids = []
    result = detect_new_bed(info)
    assert BED_TYPE_RUF_BETTEN in (result.bed_type, *(result.ambiguous_types or ()))
    if result.bed_type == BED_TYPE_RUF_BETTEN:
        assert result.confidence == 0.3


@pytest.mark.parametrize("name", ["FDRN001", "FERN001", "FGRN001", "FHRN001", "3i", "Cool Touc"])
def test_other_names_can_keep_their_receiver_route_without_a_motor2_candidate(name):
    result = detect_new_bed(advertisement("MNRN001", device_name=name))
    assert BED_TYPE_RUF_BETTEN not in (result.bed_type, *(result.ambiguous_types or ()))


@pytest.mark.parametrize("name", ["BQRMcontroller", "bQrMController"])
def test_ruf_model_hint_requires_a_code_boundary(name):
    info = advertisement(name)
    assert not first_pass(info).name(BED_TYPE_RUF_BETTEN)
    result = detect_new_bed(info)
    assert BED_TYPE_RUF_BETTEN not in (result.bed_type, *(result.ambiguous_types or ()))


async def test_uncertain_receiver_offers_motor2_beside_existing_choices(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = advertisement("mPrN001")
    ask = await flow.async_step_bluetooth_confirm()
    assert ask["step_id"] == "bluetooth_disambiguate"
    assert ask["data_schema"] is not None
    choices = options_of(ask["data_schema"].schema["bed_type_choice"])
    assert {BED_TYPE_RICHMAT, BED_TYPE_BEDTECH, BED_TYPE_RUF_BETTEN} <= set(choices)
    confirm = await flow.async_step_bluetooth_disambiguate({"bed_type_choice": BED_TYPE_RUF_BETTEN})
    assert confirm["step_id"] == "bluetooth_confirm"
    assert confirm["data_schema"] is not None
    settings = await flow.async_step_bluetooth_confirm(confirm["data_schema"]({}))
    assert settings["step_id"] == "profile_questions"


@pytest.mark.parametrize("variant", ["auto", "model_bqrm"])
async def test_setup_keeps_the_fixed_remote_and_gates_optional_controls(hass, variant):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = advertisement("MNRN001")
    ask = await flow.async_step_bluetooth_confirm()
    assert ask["step_id"] == "richmat_family"
    assert ask["data_schema"] is not None
    choices = options_of(ask["data_schema"].schema["choice"])
    assert {"remote", "diamond_mattress", "ruf"} <= set(choices)
    settings = await flow.async_step_richmat_family({"choice": "ruf"})
    assert settings["step_id"] == "profile_questions"
    settings = await flow.async_step_profile_questions({CONF_PROTOCOL_VARIANT: variant})
    assert settings["step_id"] == "finish_settings"
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_finish_settings({"name": "RUF", "connection_mode": "always"})
    data = finish.call_args.args[0]
    assert data[CONF_BED_TYPE] == BED_TYPE_RUF_BETTEN
    assert resolve_profile_id(data) == (
        "ruf_betten" if variant == "auto" else "ruf_betten:model_bqrm"
    )

    write_char = SimpleNamespace(uuid=_TX, handle=2, properties=["write"])
    receive_char = SimpleNamespace(uuid=_RX, handle=3, properties=["notify", "indicate"])
    indicate = SimpleNamespace(uuid="9da67842-8965-4c04-a3f3-d0169422f79d", handle=4, properties=["indicate"])
    services = [SimpleNamespace(uuid=_W1, characteristics=[write_char, receive_char])]
    if variant == "model_bqrm":
        # The table receiver subscribes first. Its write role has no usable property,
        # so the first nonstandard service supplies the missing role and more RX roles.
        unavailable = SimpleNamespace(uuid=_TX, handle=5, properties=["read"])
        services = [
            SimpleNamespace(uuid="aee13f52-1cb6-4c70-9f25-8fb4536c656a", characteristics=[write_char, indicate]),
            SimpleNamespace(uuid=_W1, characteristics=[unavailable, receive_char]),
        ]
    client = MagicMock(is_connected=True, services=services)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    callbacks = {}
    writes = []

    async def subscribe(char, callback):
        callbacks[char.handle] = callback

    def send_report(char, raw):
        callbacks[char.handle](char, bytearray.fromhex(raw))

    async def write(char, frame, *, response):
        assert char is write_char and response is True
        wire = frame.hex()
        writes.append(wire)
        if wire == "6e9ac000c8" and variant == "model_bqrm":
            send_report(indicate, "6e90c101c0")
        elif wire == "6e15010185":
            send_report(receive_char, "6e90b1e000")
        elif wire == "5e1b00017a" and variant == "model_bqrm":
            send_report(receive_char, _WAIST)
        elif wire == "6e9ac000c8":
            send_report(receive_char, "6e90c101c1")
        elif wire == "5e1b00017a":
            unpowered = bytearray.fromhex(_WAIST)
            unpowered[3] = 0
            send_report(receive_char, finalize(unpowered).hex())
            send_report(receive_char, _WAIST[:-2] + "00")
        elif wire == "6e88c210c8":
            send_report(receive_char, "6e90c210d0")
            send_report(receive_char, "6e90c331f2")
        elif wire == "6e88c220d8":
            send_report(receive_char, "6e90c220e0")

    client.start_notify = AsyncMock(side_effect=subscribe)
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=write)
    entry = MockConfigEntry(domain=DOMAIN, title="RUF", data=data)
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    controller = await create_controller(coordinator, data[CONF_BED_TYPE], variant, client)
    assert isinstance(controller, RufRichmatController)
    coordinator._controller, coordinator._client, coordinator._link_ready = controller, client, True
    try:
        with virtual_clock():
            await controller.async_discover_capabilities()
            await controller.start_notify()
            assert list(callbacks) == ([3] if variant == "auto" else [3, 4])
            assert controller.model.model_id == "bqrm"
            assert not controller.supports_massage and controller.memory_slot_count == 0
            assert not _position_number_specs(coordinator) and not controller.supports_clock_sync
            await press_remote_controls(hass, coordinator, writes)

            selects = {e.translation_key: e for e in _select_entities_for(hass, coordinator)}
            buttons = {e.translation_key: e for e in _button_entities_for(hass, coordinator)}
            if variant == "auto":
                assert not selects and "richmat_mh_start_detection" not in buttons
                assert controller.alarm_capability is None
                return

            assert coordinator.controller_state["ruf_richmat_music_status"] == "reported"
            music_before = coordinator.controller_state["ruf_richmat_music_values"]
            send_report(receive_char, "6e09010078")
            assert coordinator.controller_state["ruf_richmat_music_values"] == music_before
            send_report(receive_char, "5e03030064")
            assert coordinator.controller_state["richmat_mh_waist_right_heat"] == "off"
            send_report(receive_char, "6e90d1")
            send_report(receive_char, _WAIST[:40])
            assert coordinator.controller_state["richmat_mh_waist_right_heat"] == "off"
            send_report(receive_char, _WAIST[40:])
            assert coordinator.controller_state["richmat_mh_waist_right_heat"] == "4_hours"
            assert coordinator.controller_state["ruf_richmat_music_values"] == music_before
            send_report(receive_char, "6e2008010402009d")
            send_report(receive_char, "6e90d10200")
            await buttons["richmat_mh_start_detection"].async_press()
            assert writes[-1] == "6e88c210c8"
            assert coordinator.controller_state["richmat_mh_detection"] == "running"
            assert coordinator.controller_state["richmat_mh_detection_results"] == {"motor_3": "pass"}
            send_report(receive_char, "6e90c220e1")
            assert coordinator.controller_state["richmat_mh_detection"] == "running"
            await buttons["richmat_mh_stop_detection"].async_press()
            assert writes[-1] == "6e88c220d8"
            assert coordinator.controller_state["richmat_mh_detection"] == "stopped"
            assert coordinator.controller_state["ruf_richmat_music_values"] == music_before

            setting = selects["richmat_mh_waist_right_heat"]
            setting.hass = hass
            setting.async_write_ha_state = Mock()
            assert setting.current_option == "4_hours"
            await setting.async_select_option("8_hours")
            assert writes[-1] == "5e03030367"
            send_report(receive_char, "6e90d10200")
            send_report(receive_char, "5e03030064")
            assert setting.current_option == "off"

            with patch(
                "custom_components.adjustable_bed.beds.richmat_mh.controller.dt_util.now",
                return_value=datetime(2026, 12, 29, 22, 5, tzinfo=UTC),
            ):
                await call_set_alarm(
                    hass, controller,
                    {"enabled": True, "time": "06:30:00", "mattress_side": "right",
                     "massage_intensity": 3, "weekdays": [
                         "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
                     ]},
                    bed_type=BED_TYPE_RUF_BETTEN,
                )
            assert writes[-1] == "5e030b020203061e1605b2"
            send_report(receive_char, "5e030105675e030b020203061e97")
            assert coordinator.controller_state["richmat_mh_waist_mode"] == "right_wake"
            assert coordinator.controller_state["richmat_mh_waist_right_alarm"] == "06:30"
            await call_set_alarm(
                hass, controller, {"enabled": False, "mattress_side": "right"},
                bed_type=BED_TYPE_RUF_BETTEN,
            )
            assert writes[-1] == "5e030b117d"
            send_report(receive_char, writes[-1])
            assert coordinator.controller_state["richmat_mh_waist_right_alarm"] == "off"

            # The warmth keys route independently; misplaced pressure keys cannot set another side.
            raw = bytearray.fromhex(_WAIST)
            raw[6:16] = bytes.fromhex("03010202030306030501")
            send_report(receive_char, finalize(raw).hex())
            assert coordinator.controller_state["richmat_mh_waist_right_heat"] == "8_hours"
            assert coordinator.controller_state["richmat_mh_waist_right_pressure"] == "level_2"

    finally:
        client.is_connected = False
        await coordinator.async_shutdown()


async def test_reconnect_uses_a_fresh_receive_buffer_and_ignores_old_notifications(
    hass, mock_coordinator_connected, mock_establish_connection,
):
    tx = SimpleNamespace(uuid=_TX, handle=2, properties=["write"], descriptors=[])
    rx = SimpleNamespace(uuid=_RX, handle=3, properties=["notify"], descriptors=[])
    services = [SimpleNamespace(uuid=_W1, characteristics=[tx, rx])]
    clients = [MagicMock(is_connected=True, services=services, mtu_size=23) for _ in range(2)]
    for client in clients:
        client.start_notify = AsyncMock()
        client.stop_notify = AsyncMock()
        client.write_gatt_char = AsyncMock()
        client.disconnect = AsyncMock(side_effect=lambda c=client: setattr(c, "is_connected", False))
    old_client, new_client = clients
    mock_establish_connection.side_effect = clients
    entry = MockConfigEntry(
        domain=DOMAIN, title="RUF", data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
            CONF_BED_TYPE: BED_TYPE_RUF_BETTEN,
            CONF_PROTOCOL_VARIANT: "model_bqrm",
            CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    try:
        with virtual_clock():
            assert await coordinator.async_connect()
            old_controller = coordinator.controller
            assert isinstance(old_controller, RufRichmatController)
            old_generation = coordinator.connection_generation
            old_callback = old_client.start_notify.await_args.args[1]
            raw_capture = Mock()
            old_controller.set_raw_notify_callback(raw_capture)
            old_callback(rx, bytearray.fromhex("6e90"))
            raw_capture.assert_called_once_with(_RX, bytes.fromhex("6e90"))
            raw_capture.reset_mock()
            assert await coordinator.async_disconnect()

            async def write(_char, frame, *, response):
                if frame.hex() == "6e9a000008":
                    old_callback(rx, bytearray.fromhex("b1e000"))
                    old_callback(rx, bytearray.fromhex("6e900002ff"))
                    fresh_callback = new_client.start_notify.await_args.args[1]
                    fresh_callback(rx, bytearray.fromhex("6e900001ff"))

            new_client.write_gatt_char.side_effect = write
            assert await coordinator.async_connect()
            new_controller = coordinator.controller
            assert isinstance(new_controller, RufRichmatController)
            assert new_controller is not old_controller and coordinator.client is new_client
            assert coordinator.connection_generation == old_generation + 1
            frames = [call.args[1].hex() for call in new_client.write_gatt_char.await_args_list]
            assert "6e9a30023a" in frames and "6e9ac000c8" not in frames
            assert old_controller.version == "0000" and new_controller.version == "0001"
            assert "ruf_richmat_music_values" not in coordinator.controller_state
            old_callback(rx, bytearray.fromhex(_WAIST))
            assert new_controller.alarm_capability is None
            raw_capture.assert_not_called()
    finally:
        await coordinator.async_shutdown()


async def press_remote_controls(hass, coordinator, writes):
    covers = {e.entity_description.key: e for e in _cover_entities_for(hass, coordinator)}
    assert set(covers) == {"head", "feet", "head_feet"}
    cover = covers["head"]
    cover.hass = hass
    cover.async_write_ha_state = Mock()
    await cover.async_open_cover()
    assert writes[-2:] == ["6e01002493", "6e01006edd"]
    await cover.async_stop_cover()
    assert writes[-1] == "6e01006edd"


@pytest.mark.parametrize(("frame", "resets"), [
    ("6e2008010500009c", True),
    ("6e200a0103020180ff00", True),
    ("6e2008010402009d", True),
    ("6e20080201000099", True),
    ("6e20090b02000002a6", True),
    ("6e20070502009c", False),
    ("6e2008017f000016", False),
    ("6e20087f00000015", False),
    ("6e200d0501021002071e01a500", False),
])
def test_extended_records_update_legacy_receive_type(frame, resets):
    parser = AppClassifier("ruf")
    parser.rx_type = "INIT"
    assert parser.feed(bytes.fromhex(frame)) == [Event("extended", frame)]
    assert parser.buffer == ""
    assert parser.rx_type == ("NONE" if resets else "INIT")
    assert parser.feed(bytes.fromhex("6e90c101c0")) == [Event("detection_available")]


@pytest.mark.parametrize("buffer_size", [0, 4, 100, 102])
def test_version_prefix_checks_the_accumulated_buffer(buffer_size):
    parser = AppClassifier("ruf")
    if buffer_size:
        parser.feed(bytes.fromhex("6e" + "0" * (buffer_size - 2)))
    version = parser.feed(bytes.fromhex("6e900001ff"))
    assert version == ([] if buffer_size in (4, 100) else [Event("version", "0001")])


def test_music_volume_depends_on_current_receive_type():
    parser = AppClassifier("ruf")
    assert parser.feed(bytes.fromhex("6e90b1")) == []
    assert parser.feed(bytes.fromhex("6e90d10200")) == []
    assert parser.feed(bytes.fromhex("6e90b1e000")) == [Event("music", "6e90b1e000")]
    assert parser.feed(bytes.fromhex("6e90d180006e90d20200")) == [
        Event("music", "6e90d18000"), Event("music", "6e90d20200"),
    ]
    assert parser.feed(bytes.fromhex("6e90342d00")) == [Event("motor_angle", "01", ("45",))]
    assert parser.feed(bytes.fromhex("6e90")) == []
    assert parser.feed(bytes.fromhex("d10200")) == []
    assert parser.buffer == ""
    assert parser.feed(bytes.fromhex("5e03030064")) == [Event("waist", "5e03030064")]


def test_music_batch_publishes_only_recognized_complete_records():
    parser = AppClassifier("ruf")
    data = bytes.fromhex("6e90b1e000 6e09010078 6e90d30200 6e90d18000 6e90d2")
    assert parser.feed(data) == [
        Event("music", "6e90b1e000"), Event("music", "6e90d18000"),
    ]
    assert parser.feed(bytes.fromhex("6e90d20200")) == [Event("music", "6e90d20200")]


@pytest.mark.parametrize(("feedback", "split", "event"), [
    (_WAIST, 40, Event("waist_init", _WAIST)),
    ("6e90c101c0", 6, Event("detection_available")),
])
def test_truncated_volume_leaves_room_for_split_feedback(feedback, split, event):
    parser = AppClassifier("ruf")
    parser.feed(bytes.fromhex("6e90b1e000"))
    assert parser.feed(bytes.fromhex("6e90d1")) == []
    assert parser.feed(bytes.fromhex(feedback[:split])) == []
    assert parser.feed(bytes.fromhex(feedback[split:])) == [event]
    assert parser.feed(bytes.fromhex("6e90d10200")) == [Event("music", "6e90d10200")]


def test_late_diagnostic_capability_requires_an_exact_reply():
    parser = AppClassifier("ruf")
    parser.feed(bytes.fromhex("6e90b1e000"))
    assert parser.feed(bytes.fromhex("6e90c220e0")) == []
    assert parser.feed(bytes.fromhex("6e90c101c1")) == []
    assert parser.feed(bytes.fromhex("6e90c1")) == []
    assert not parser.diagnostics_enabled
    assert parser.feed(bytes.fromhex("01c0")) == [Event("detection_available")]
    assert parser.feed(bytes.fromhex("6e90c210d0")) == [Event("detection_started")]
    assert parser.rx_type == "MUSIC"

    sibling = AppClassifier("bailey2")
    sibling.feed(bytes.fromhex("6e90b1e000"))
    assert sibling.feed(bytes.fromhex("6e90c101c0")) == []


@pytest.mark.parametrize(("report", "events"), [
    (_WAIST, [Event("waist_init", _WAIST)]),
    ("5e03030064", [Event("waist", "5e03030064")]),
    ("5e030105685e030b020203061e97", [Event("waist", "5e030b020203061e97")]),
    ("6e90c331f2", [Event("detection_result", "6e90c331f2", ("3", "3", "1"))]),
])
def test_complete_feedback_recovers_from_an_abandoned_fragment(report, events):
    parser = AppClassifier("ruf")
    assert parser.feed(bytes.fromhex("6e90c101c0")) == [Event("detection_available")]
    assert parser.feed(bytes.fromhex("6e90")) == []
    assert parser.feed(bytes.fromhex(report)) == events
    assert parser.buffer == ""


@pytest.mark.parametrize("corrupt", ["5e03030065", "6e90c220e1"])
def test_corrupt_feedback_cannot_complete_an_older_partial_volume(corrupt):
    parser = AppClassifier("ruf")
    parser.feed(bytes.fromhex("6e90c101c0"))
    parser.feed(bytes.fromhex("6e90b1e000"))
    assert parser.feed(bytes.fromhex("6e90d1")) == []
    assert parser.feed(bytes.fromhex(corrupt)) == []
    assert parser.buffer == ""
    assert parser.feed(bytes.fromhex("6e90d10200")) == [Event("music", "6e90d10200")]
