"""Consumer setup, side routing and receiver-driven state on both Bryte channels."""

import asyncio
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from bleak.exc import BleakError
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

from custom_components.adjustable_bed.beds.bryte.controller import BryteController
from custom_components.adjustable_bed.beds.bryte.services import register_services
from custom_components.adjustable_bed.beds.bryte.session import Link
from custom_components.adjustable_bed.beds.bryte.state import SURFACES
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.codec.bryte import Side
from custom_components.adjustable_bed.command_scheduler import (
    CommandIntent,
    DeviceCommandScheduler,
    command_resources,
)
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import DOMAIN, SIDE_BOTH
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.profiles import bryte as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data
from custom_components.adjustable_bed.setup_questions import SETUP_PROFILES, FlowContext
from custom_components.adjustable_bed.support_logs import sanitize_log_message
from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch
from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.bryte import build, packets
from scripts.wire_inputs import case
from tests.entity_sends import _Runtime
from tests.error_helpers import raises_key
from tests.form_helpers import finish_new_bed


@pytest.fixture(autouse=True)
def no_delays(monkeypatch):
    monkeypatch.setattr(wire_snapshot, "WRITE_DURATION_S", 0)
    monkeypatch.setattr(app, "PREVIEW_DELAY", 0)
    monkeypatch.setattr(app, "SAVE_DELAY", 0)


async def bed(sid="bryte", **options):
    scenario, layout = case(sid)
    scenario = replace(scenario, entry_data={**scenario.entry_data, **options})
    recipe = build(
        Route(scenario.bed_type, scenario.protocol_variant, sid, layout, scenario.entry_data)
    )
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    client = wire_snapshot.ModelClient(recorder, layout, recipe)
    controller = await wire_snapshot._build(scenario, client)
    assert isinstance(controller, BryteController)
    controller._coordinator.cache_feedback = True
    return controller, client, client.bed


async def connect(ctrl):
    session = SimpleNamespace(
        async_start_notify=ctrl.start_notify, store_device_info=lambda *_: None
    )
    await ctrl.async_on_connect(session)
    await ctrl.async_after_connect(session)


def advert(model="S5", license_id=2):
    service_data = (
        b"\x01\x02\x03" + model.encode() + bytes.fromhex("001122334455667702") + bytes([license_id])
    )
    info = MagicMock(
        spec=BluetoothServiceInfoBleak,
        address="AA:BB:CC:DD:EE:FF",
        rssi=-60,
        manufacturer_data={},
        service_data={app.V4.service: service_data},
        service_uuids=[app.V4.service],
        source="local",
        device=None,
        advertisement=None,
        connectable=True,
        time=time.monotonic() - 1,
        tx_power=None,
    )
    info.name = "Bed"
    return info


@pytest.mark.parametrize(
    ("model", "license_id", "admitted"),
    [
        ("S1", 2, True),
        ("S2", 4, True),
        ("S4", 6, True),
        ("S5", 2, True),
        ("B1", 2, False),
        ("B2", 5, False),
        ("S1", 1, False),
        ("S1", 5, False),
        ("S1", 3, False),
        ("S5", 7, False),
    ],
)
def test_consumer_only(model, license_id, admitted):
    info = advert(model, license_id)
    assert (detect_bed_type_detailed(info).bed_type == "bryte") is admitted
    info.service_data[app.V4.service] = info.service_data[app.V4.service][:-1]
    assert detect_bed_type_detailed(info).bed_type != "bryte"


async def test_setup_needs_a_fresh_matching_identity_and_excludes_existing_serial(hass):
    flow = AdjustableBedConfigFlow()
    info = advert()
    flow.hass, flow.context = hass, {"source": "user"}
    flow._all_ble_devices = {info.address: info}
    picked = await flow.async_step_manual({"address": info.address})
    assert picked["step_id"] == "select_app"
    form = await flow.async_step_select_app({"bed_type": "Bryte Balance"})
    assert form["step_id"] == "profile_questions"
    schema = form["data_schema"]
    assert schema is not None
    answer = schema({"bryte_license": "TEST"})
    info.time = 0
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advert()),
        patch.object(flow, "_verification_possible", return_value=False),
    ):
        result = await finish_new_bed(flow, await flow.async_step_profile_questions(answer))
    assert result["type"] == "create_entry", result.get("errors")
    data = result["data"]
    assert data["product_type"] == "S5" and data["bryte_serial"] == "11223344556677"
    assert data["bryte_license"] == "TEST" and not data["bryte_developer"]
    profile = SETUP_PROFILES["bryte"]
    assert profile.seed is not None and profile.check is not None
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info):
        assert "bryte_serial" not in profile.seed(hass, data, info)
    duplicate = SimpleNamespace(entry_id="other", data={"bryte_serial": "0" + data["bryte_serial"]})
    with patch.object(hass.config_entries, "async_entries", return_value=[duplicate]):
        assert profile.check(FlowContext(hass), data) == {"base": "bryte_already_configured"}
        assert not profile.check(FlowContext(hass, "other"), data)


@pytest.mark.parametrize("sid", ["bryte", "bryte:v3"])
def test_two_instants(sid):
    snapshot = wire_store.load(family="bryte")
    scenario = snapshot["scenarios"][sid]
    wire_store.require_full(scenario, snapshot)
    clocks = []
    for instant in (0, 1):
        stream = wire_contract.timeline(scenario, snapshot["chars"], instant)
        writes = [op for op in stream.operations if isinstance(op.kind, bool)]
        assert [
            op.payload[0] for op in writes if op.command == "connect" and op.payload[2] == 1
        ] == ([74, 75, 42, 50, 50, 76, 46] if sid == "bryte" else [68, 42, 50, 50, 76, 46])
        clocks.append(next(op.payload[4:8] for op in writes if op.command == "sync_clock"))
        assert {op.payload[0] for op in writes} >= {
            10,
            22,
            23,
            25,
            41,
            42,
            44,
            45,
            46,
            48,
            50,
            53,
            56,
            71,
            72,
            73,
            76,
        }
    assert clocks[0] != clocks[1]


@pytest.mark.parametrize("sid", ["bryte", "bryte:v3"])
@pytest.mark.parametrize("model", app.MODELS)
async def test_all_models_reach_native_controls_and_registered_actions(hass, sid, model):
    ctrl, client, receiver = await bed(sid, product_type=model)
    receiver.mode = 1 + app.MODELS.index(model) % 3
    await connect(ctrl)
    assert not ctrl.motor_control_specs
    state = ctrl._coordinator.controller_state
    assert state[SURFACES[Side.LEFT].pressures[7]] == 8
    assert state[SURFACES[Side.RIGHT].occupancy] == "moving"
    assert state[SURFACES[Side.LEFT].temperature] == 22.5
    for side, spec in enumerate(ctrl.controller_number_specs):
        await spec.set_fn(ctrl, 55)
        assert receiver.sent[-1] == (
            44,
            bytes((side, 39, 0, 120, 17, 7)) + b"default\0" + bytes([55]) * 8,
        )
        assert state[SURFACES[Side(side)].targets] == (55,) * 8
        assert not ctrl._timers
    for side, switch in enumerate(ctrl.controller_switch_specs[:2]):
        await switch.set_fn(ctrl, True)
        assert receiver.sent[-1] == (23, bytes([side, 15, 1, 1]))
    for side, select in enumerate(ctrl.controller_select_specs):
        await select.select_fn(ctrl, "10")
        assert receiver.sent[-1] == (23, bytes([side, 26, 2, 2, 88]))
    await ctrl.controller_switch_specs[2].set_fn(ctrl, False)
    assert receiver.sent[-1][1][:3] == bytes([2, 2, 2])

    call = register(hass, ctrl)
    await call("firmness", mode="save", zones=[10, 20, 30, 40, 50, 60, 70, 80], confirmed=True)
    assert receiver.sent[-1][1][:11] == bytes([0, 1, 10, 20, 30, 40, 50, 60, 70, 80, 0])
    await ctrl.controller_number_specs[0].set_fn(ctrl, 100)
    assert receiver.sent[-1][1][-8:] == bytes([30, 40, 50, 60, 70, 80, 90, 100])
    await call("firmness", mode="restore", confirmed=True)
    assert receiver.sent[-1][1][2:4] == bytes([0, 150])
    assert receiver.sent[-1][1][-9:] == bytes([1, 10, 20, 30, 40, 50, 60, 70, 80])
    await call("firmness", mode="accentuate", target=60, level=1.5, confirmed=True)
    await call("firmness", mode="equalize", target=45, confirmed=True)
    assert [op for op, _ in receiver.sent[-2:]] == [73, 72]
    await call("preferences", profile="A", offset=5, privacy=True, confirmed=True)
    assert [op for op, _ in receiver.sent[-3:]] == [48, 23, 46]
    assert receiver.sent[-2][1].hex() == "00060141001a02012c000201010016025553"
    await call("preferences", surface="both", bed_name="Bed", time_zone="UTC", confirmed=True)
    assert receiver.sent[-1] == (41, b"\x04\x03Bed\x02\x03UTC")
    await call("timeline", operation="start", content_id="ID", timeline="[ 1 ]")
    assert receiver.sent[-1][1].endswith(b"\x01")
    assert not ctrl._timers
    with raises_key("bryte_busy"):
        await call("firmness", mode="preview", zones=[60] * 8)
    await call("timeline", operation="stop")
    assert receiver.sent[-1][1][:3] == bytes([7, 37, 0])
    await call("control", action="reset_side", confirmed=True)
    assert [op for op, _ in receiver.sent[-2:]] == [48, 53]
    for surface, number in (("left", 0), ("right", 1), ("both", 2)):
        for flag, action in enumerate(("empty", "occupied")):
            await call("control", surface=surface, action=action, confirmed=True)
            assert receiver.sent[-1][0] == 71 and receiver.sent[-1][1][:2] == bytes([number, flag])
        if number != 2:
            for value, action in enumerate(("rebalance", "disable_rebalancing"), 1):
                await call("control", surface=surface, action=action, confirmed=True)
                assert receiver.sent[-1] == (23, bytes([number, 1, 1, value]))
        await call("control", surface=surface, action="stop_surface")
        assert receiver.sent[-1][0] == 48 and receiver.sent[-1][1][:6] == bytes(
            [number != 1, number != 0, number == 2, 1, 0, 0]
        )
    await call("control", action="bed_info")
    assert receiver.sent[-1][1][:3] == bytes([2, 6, 5])
    await call("control", action="package")
    assert receiver.sent[-1][1][:2] == bytes([1, 32])
    receiver.active = bytes.fromhex("091303020001000100")
    await call("control", action="refresh")
    await call("control", action="stop_wake")
    assert receiver.sent[-1][1][:3] == bytes([9, 19, 0])
    await call("control", surface="both", action="restart", confirmed=True)
    assert receiver.sent[-1][0] == 25
    await call("control", surface="both", action="reset", confirmed=True)
    assert [op for op, _ in receiver.sent[-2:]] == [48, 56]
    await ctrl.stop_notify()
    client.check_model()


def register(hass, ctrl, submit=None, stop=None):
    child = MagicMock(spec=AdjustableBedCoordinator)
    child.name, child.bed_type = "Bryte", "bryte"
    child.entry = SimpleNamespace(data={})
    child.controller_side = None
    child.capability_controller = ctrl
    child.stop_epoch = 0

    async def execute(command, **kwargs):
        await command(ctrl)

    async def release(command, resource, **kwargs):
        await command(ctrl)

    child.async_stop_motor = AsyncMock(side_effect=stop or release)
    child.async_execute_controller_command = AsyncMock(side_effect=submit or execute)
    register_services(hass)

    async def call(service, surface="left", **fields):
        with patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(child, SIDE_BOTH)], []),
        ):
            await hass.services.async_call(
                DOMAIN,
                "bryte_" + service,
                {"device_id": ["bed"], "surface": surface, **fields},
                blocking=True,
            )

    return call


@pytest.mark.parametrize(
    ("setting", "value", "key"),
    [
        ("environment", b"dev", "bryte_environment"),
        ("environment", b"PROD", "bryte_reply"),
        ("auth_result", 3, "bryte_incompatible"),
        ("auth_result", 2, "bryte_license"),
        ("bryte_license", "", "bryte_license"),
        ("bryte_serial", "ff", "bryte_receiver"),
        ("firmware", b"0.8.9", "bryte_reply"),
        ("firmware", b"3.x", "bryte_reply"),
    ],
)
async def test_failed_connection_never_enables_controls(setting, value, key):
    ctrl, client, receiver = await bed(**({setting: value} if setting.startswith("bryte") else {}))
    if setting == "firmware":
        receiver.reads[app.V4.reads[3]] = value
    elif not setting.startswith("bryte"):
        setattr(receiver, setting, value)
    with raises_key(key):
        await connect(ctrl)
    assert not client.active and not ctrl.stop_session_token
    with pytest.raises(BedNotConnectedError):
        await ctrl.stop_all()
    assert all(op in (74, 75, 42) for op, _ in receiver.sent)


async def test_settings_admission_and_destructive_actions(hass):
    ctrl, _, receiver = await bed(bryte_developer=False)
    receiver.package = b"standard"
    await connect(ctrl)
    call = register(hass, ctrl)
    receiver.sent.clear()
    for action in (
        "restart",
        "reset",
        "reset_side",
        "occupied",
        "empty",
        "rebalance",
        "disable_rebalancing",
    ):
        with raises_key("confirmation_required"):
            await call("control", surface="both", action=action)
    for mode in ("save", "restore", "accentuate", "equalize"):
        with raises_key("confirmation_required"):
            await call("firmness", mode=mode)
    with raises_key("confirmation_required"):
        await call("preferences", days=[])
    with raises_key("bryte_whole"):
        await call("control", action="reset", confirmed=True)
    with raises_key("bryte_feature"):
        await call("control", action="occupied", confirmed=True)
    with raises_key("bryte_feature"):
        await call("preferences", offset=5, confirmed=True)
    with raises_key("bryte_feature"):
        await call("firmness", mode="preview", zones=list(range(8)))
    with raises_key("bryte_firmness"):
        await call("firmness", mode="equalize", target=55, zones=[55] * 8, confirmed=True)
    with pytest.raises(vol.Invalid):
        await call("firmness", mode="save", zones=[0] * 7, confirmed=True)
    assert not receiver.sent
    await call(
        "preferences",
        days=[{"day": 1, "wake": 420, "bed": 1340}, {"day": 1, "wake": 600}],
        confirmed=True,
    )
    assert receiver.sent[0] == (
        23,
        bytes.fromhex("0003030101a400040301053c00030301025800040301ffff")
        + b"".join(bytes([0, key, 3, day, 255, 255]) for day in range(2, 8) for key in (3, 4)),
    )
    await ctrl.stop_notify()


async def test_old_firmware_and_reachable_bed():
    ctrl, _, receiver = await bed()
    receiver.reads[app.V4.reads[3]] = b"1.0.19 (1)"
    receiver.reachable = True
    await connect(ctrl)
    assert [data[:2] for op, data in receiver.sent if op in (42, 50)] == [
        b"\x01\x06",
        b"\x01\x01",
        b"\x01\x1e",
    ]
    with raises_key("bryte_feature"):
        await ctrl.adjust(Side.LEFT, [50] * 8)
    with raises_key("bryte_feature"):
        await ctrl.preferences(Side.RIGHT, {"offset": 0})
    await ctrl.play(Side.LEFT, "ID", 0, "", "D")
    assert receiver.sent[-1] == (44, bytes.fromhex("002500000a00024944014400000000"))
    await ctrl.stop_notify()


async def test_wake_stop_keeps_the_selected_code_when_ids_collide():
    ctrl, _, receiver = await bed()
    # Starting wake and running wave have the same ID. Wake STOP prefers the wave.
    receiver.active = bytes.fromhex("092602000001000100 091303000001000100")
    await connect(ctrl)
    await ctrl.stop_motion(Side.LEFT, wake_only=True)
    assert receiver.sent[-1][0] == 45 and receiver.sent[-1][1][:3] == bytes([9, 19, 0])
    assert not ctrl._ops.marked
    await ctrl.stop_notify()


@pytest.mark.parametrize(
    ("reports", "expected"),
    [
        ("091303000001000100 082603010001000100", [(9, 19), (8, 38)]),
        ("091303020001000100", [(9, 19)]),
        ("082603010001000100", [(8, 38)]),
    ],
)
async def test_both_motion_stops_each_selected_operation_once(hass, reports, expected):
    ctrl, _, receiver = await bed()
    receiver.active = bytes.fromhex(reports)
    await connect(ctrl)
    await register(hass, ctrl)("control", surface="both", action="stop_motion")
    assert [tuple(data[:2]) for cmd, data in receiver.sent if cmd == 45] == expected
    await ctrl.stop_notify()


async def test_both_timeline_stop_obeys_device_and_side(hass):
    ctrl, _, receiver = await bed()
    receiver.active = bytes.fromhex("07250300012c0078050001410142 08250301012c0078050001410143")
    await connect(ctrl)
    await register(hass, ctrl)("timeline", surface="both", operation="stop", device="B")
    assert [data[:3] for cmd, data in receiver.sent if cmd == 45] == [bytes([7, 37, 0])]
    assert ctrl._ops.player(Side.RIGHT, "C").identifier == 8
    await ctrl.stop_notify()


@pytest.mark.parametrize("device", [None, "C", "B"])
async def test_both_stop_skips_ended_or_reassigned_right_timeline(hass, device):
    replacement = "08250301012c00780500014101" + device.encode().hex() if device else ""
    ctrl, _, receiver = await bed()
    receiver.active = bytes.fromhex("07250300012c0078050001410142 08250301012c0078050001410142")
    await connect(ctrl)
    respond = receiver.respond

    def end_right(action, uuid, data, now_ms, notify):
        result = respond(action, uuid, data, now_ms, notify)
        if action == "write" and data[0] == 45 and data[4] == 7:
            for report in ("08250501012c0000050001410142", replacement):
                if report:
                    for frame in packets(20, 9, bytes.fromhex(report)):
                        notify(receiver.broadcast, frame)
        return result

    receiver.respond = end_right
    await register(hass, ctrl)("timeline", surface="both", operation="stop", device="B")
    assert [data[:2] for cmd, data in receiver.sent if cmd == 45] == [bytes([7, 37])]
    if replacement:
        assert ctrl._ops.player(Side.RIGHT, device).identifier == 8
    await ctrl.stop_notify()


@pytest.mark.parametrize(
    ("initial", "extra"),
    [
        ("050001410142", "03000000"),
        ("050001410142", "0400014100"),
        ("050001410142", "0400000142"),
        ("050001410142", "0400000143"),
        ("0400000142", "050001410142"),
    ],
)
async def test_timeline_feedback_before_stop_ack_preserves_or_replaces_identity(
    hass, initial, extra
):
    ctrl, _, receiver = await bed()
    receiver.active = bytes.fromhex("07250300012c0078" + initial)
    await connect(ctrl)
    respond = receiver.respond

    def feedback(action, uuid, data, now_ms, notify):
        if action == "write" and data[0] == 45:
            for frame in packets(20, 9, bytes.fromhex("07250300012c0077" + extra)):
                notify(receiver.broadcast, frame)
        return respond(action, uuid, data, now_ms, notify)

    receiver.respond = feedback
    call = register(hass, ctrl)
    await call("timeline", operation="stop", device="B")
    current = ctrl._ops.active[7, 37].row
    assert current.remaining == 119
    if extra.endswith("43"):
        assert ctrl._ops.player(Side.LEFT, "C") == current and current.content is None
    else:
        assert (current.content, current.device) == ("A", "B")
        with raises_key("bryte_no_motion"):
            await call("control", action="stop_motion")
    assert sum(cmd == 45 for cmd, _ in receiver.sent) == 1
    await ctrl.stop_notify()


@pytest.mark.parametrize("device", ["42", "43"])
async def test_deferred_stop_accepts_new_content_only_on_the_same_timeline(device):
    ctrl, _, receiver = await bed()
    receiver.active = bytes.fromhex("07250200012c00780400000142")
    await connect(ctrl)
    await ctrl.stop_motion(Side.LEFT, device="B")
    receiver.active = bytes.fromhex("07250300012c00770500014101" + device)
    await ctrl.refresh()
    assert [body[:2] for cmd, body in receiver.sent if cmd == 45] == (
        [bytes([7, 37])] if device == "42" else []
    )
    await ctrl.stop_notify()


async def test_new_motion_immediately_after_surface_stop_ack_is_preserved(hass):
    ctrl, _, receiver = await bed()
    receiver.active = bytes.fromhex("091303000001000100")
    await connect(ctrl)
    respond = receiver.respond

    def new_motion(action, uuid, data, now_ms, notify):
        result = respond(action, uuid, data, now_ms, notify)
        if action == "write" and data[0] == 48:
            for frame in packets(20, 9, bytes.fromhex("092603000001000100")):
                notify(receiver.broadcast, frame)
        return result

    receiver.respond = new_motion
    call = register(hass, ctrl)
    await call("control", action="stop_surface")
    assert ctrl._coordinator.controller_state[SURFACES[Side.LEFT].motion] == "wake_motion"
    with raises_key("bryte_busy"):
        await call("firmness", mode="preview", zones=[25] * 8)
    await ctrl.stop_notify()


def suppress_activity(receiver):
    respond = receiver.respond

    def quiet(action, uuid, data, now_ms, notify):
        def without_activity(target, frame):
            if target != receiver.broadcast or frame[0] != 20:
                notify(target, frame)

        return respond(action, uuid, data, now_ms, without_activity)

    receiver.respond = quiet


@pytest.mark.parametrize("initial_report", [True, False])
async def test_new_timeline_immediately_after_start_ack_owns_the_reused_id(hass, initial_report):
    ctrl, _, receiver = await bed()
    await connect(ctrl)
    if not initial_report:
        suppress_activity(receiver)
    respond = receiver.respond

    def replace_on_start(action, uuid, data, now_ms, notify):
        before = len(receiver.sent)
        result = respond(action, uuid, data, now_ms, notify)
        if len(receiver.sent) > before and receiver.sent[-1][0] == 44:
            receiver.active = bytes.fromhex("07250300012c0075050001430144")  # C on device D
            for frame in packets(20, 21, receiver.active):
                notify(receiver.broadcast, frame)
        return result

    receiver.respond = replace_on_start
    call = register(hass, ctrl)
    try:
        await call("timeline", operation="start", content_id="A", device="B", timeline="[]")
        with raises_key("bryte_no_motion"):
            await call("timeline", operation="stop", device="B")
        assert not ctrl._timers
        assert all(cmd != 45 for cmd, _ in receiver.sent)
        await call("timeline", operation="stop", device="D")
        op, payload = receiver.sent[-1]
        assert op == 45 and payload[:3] == bytes([7, 37, 0])
    finally:
        await ctrl.stop_notify()


async def test_surface_stop_ack_clears_unconfirmed_motion(hass, monkeypatch):
    ctrl, _, receiver = await bed()
    await connect(ctrl)
    suppress_activity(receiver)
    monkeypatch.setattr(app, "CONFIRM_TIMEOUT", 0)
    call = register(hass, ctrl)
    await call("timeline", operation="start", content_id="A", device="D", timeline="[]")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    key = SURFACES[Side.LEFT].motion
    assert ctrl._coordinator.controller_state[key] == "unconfirmed"
    await call("control", action="stop_surface")
    assert ctrl._coordinator.controller_state[key] == "idle"
    await ctrl.stop_notify()


@pytest.mark.parametrize("sid", ["bryte", "bryte:v3"])
async def test_raw_capture_masks_late_bryte_notifications_without_services(hass, sid):
    _, client, receiver = await bed(sid)
    runner = BLEDiagnosticRunner(hass, client.address, capture_duration=0)
    runner._client = client
    with patch.object(runner, "_read_characteristic", return_value=True):
        await runner._enumerate_services()
    runner._client = None
    for uuid in (receiver.channel, receiver.broadcast):
        await runner._handle_notification(uuid, b"PRIVATE")
        assert runner._notifications[-1].data_hex == REDACTED
        assert runner._notification_payloads[uuid][-1] == bytes(7)


async def test_surface_stop_retires_only_acknowledged_motion(hass):
    ctrl, _, receiver = await bed()
    receiver.active = bytes.fromhex("091302000001000100 082603010001000100")
    await connect(ctrl)
    call = register(hass, ctrl)
    await call("control", action="stop_wake")
    assert ctrl._ops.marked == {(9, 19)}
    with (
        patch.object(ctrl._live(), "exchange", side_effect=TimeoutError),
        pytest.raises(TimeoutError),
    ):
        await ctrl.control(Side.LEFT, "stop_surface")
    assert ctrl._ops.marked == {(9, 19)}
    await call("control", action="stop_surface")
    await ctrl.refresh()
    assert not ctrl._ops.marked
    assert ctrl._ops.motion(Side.LEFT) is None
    with raises_key("bryte_busy"):
        await call("firmness", surface="right", mode="preview", zones=[25] * 8)
    await call("firmness", mode="preview", zones=[25] * 8)
    await ctrl.stop_all()
    assert ctrl._ops.motion(Side.RIGHT) is None
    await ctrl.stop_notify()


async def test_stop_during_start_survives_empty_refresh_but_not_side_change():
    ctrl, _, receiver = await bed()
    receiver.active = bytes.fromhex("091302020001000100082603000001000100")
    await connect(ctrl)
    await ctrl.stop_motion(Side.LEFT, wake_only=True)
    receiver.active = b""
    await ctrl.refresh()
    assert receiver.sent[-1][0] == 46
    receiver.active = bytes.fromhex("091303020001000100")
    await ctrl.refresh()
    assert receiver.sent[-1][0] == 45 and receiver.sent[-1][1][:3] == bytes([9, 19, 0])
    tasks = []
    ctrl._coordinator.hass.async_create_task = lambda coro: tasks.append(coro)
    receiver.active = bytes.fromhex("091303020001000100")
    ctrl._broadcast(bytes([25, 1]))
    await tasks.pop()
    assert receiver.sent[-1][0] == 46
    await ctrl.stop_motion(Side.RIGHT)
    assert receiver.sent[-1][0] == 45
    await ctrl.stop_notify()


async def test_feedback_deferred_stop_and_stale_callback():
    ctrl, client, receiver = await bed()
    await connect(ctrl)

    def report(op):
        for frame in packets(20, 10, bytes.fromhex(op)):
            ctrl._broadcast(frame)

    tasks = []
    ctrl._coordinator.hass.async_create_task = lambda coro: tasks.append(coro)
    report("092602010001000100")
    await ctrl.stop_motion(Side.RIGHT)
    report("092603010001000100")
    report("092603010001000100")
    assert len(tasks) == 1
    await tasks.pop()
    assert receiver.sent[-1][1][:3] == bytes([9, 38, 0])
    report("092605010001000100")
    with raises_key("bryte_no_motion"):
        await ctrl.stop_motion(Side.RIGHT)
    callback = client._subscribers[client.active[receiver.broadcast]][1]
    await ctrl.stop_notify()
    callback(None, bytes([25, 1]))
    assert not tasks


@pytest.mark.parametrize("replaced", [False, True])
async def test_deferred_stop_tracks_identity_until_it_owns_the_writer(replaced):
    ctrl, _, receiver = await bed()
    receiver.active = bytes.fromhex("07250200012c00780400000142")
    await connect(ctrl)
    tasks = []
    ctrl._coordinator.hass.async_create_task = tasks.append
    await ctrl.stop_motion(Side.LEFT, device="B")

    def report(body):
        for frame in packets(20, 10, bytes.fromhex(body)):
            ctrl._broadcast(frame)

    report("07250300012c00770400000142")  # Queues STOP before content is known.
    report("07250300012c0076050001410142")
    if replaced:
        report("07250300012c0075050001430142")
    assert len(tasks) == 1
    await tasks.pop()
    assert sum(cmd == 45 for cmd, _ in receiver.sent) == int(not replaced)
    if replaced:
        report("07250500012c0000050001410142")  # Previous timeline ends late.
        assert ctrl._ops.player(Side.LEFT, "B").content == "C"
    await ctrl.stop_notify()


async def test_new_report_supersedes_acknowledged_timeline_before_deferred_stop(hass):
    ctrl, _, receiver = await bed()
    await connect(ctrl)
    suppress_activity(receiver)
    await register(hass, ctrl)(
        "timeline", operation="start", content_id="A", device="B", timeline="[]"
    )
    tasks = []
    ctrl._coordinator.hass.async_create_task = tasks.append

    def report(body):
        for frame in packets(20, 10, bytes.fromhex(body)):
            ctrl._broadcast(frame)

    report("07250200012c0078050001410142")
    await ctrl.stop_motion(Side.LEFT, device="B")
    report("07250300012c0077050001410142")
    report("07250300012c0075050001430142")
    assert len(tasks) == 1
    await tasks.pop()
    assert all(cmd != 45 for cmd, _ in receiver.sent)
    assert ctrl._ops.player(Side.LEFT, "B").content == "C"
    await ctrl.stop_notify()


@pytest.mark.parametrize("stop", [False, True])
async def test_acknowledged_side_can_end_a_whole_bed_activity_report(hass, stop):
    ctrl, _, receiver = await bed()
    await connect(ctrl)
    suppress_activity(receiver)
    call = register(hass, ctrl)
    await call("timeline", operation="start", content_id="A", device="B", timeline="[]")
    for frame in packets(20, 10, bytes.fromhex("07250302012c0078050001410142")):
        ctrl._broadcast(frame)
    if stop:
        await call("timeline", operation="stop", device="B")
    for frame in packets(20, 11, bytes.fromhex("07250500012c0000050001410142")):
        ctrl._broadcast(frame)
    assert not ctrl._ops.active and not ctrl._ops.playback
    assert not ctrl._timers
    assert all(ctrl._coordinator.controller_state[s.motion] == "idle" for s in SURFACES.values())
    receiver.active = b""
    await call("firmness", mode="preview", zones=[25] * 8)
    await ctrl.stop_notify()


async def test_missing_timeline_stop_report_marks_both_reported_surfaces_unconfirmed(
    hass, monkeypatch
):
    ctrl, _, receiver = await bed()
    await connect(ctrl)
    suppress_activity(receiver)
    call = register(hass, ctrl)
    await call("timeline", operation="start", content_id="A", device="B", timeline="[]")
    for frame in packets(20, 10, bytes.fromhex("07250302012c0078050001410142")):
        ctrl._broadcast(frame)
    monkeypatch.setattr(app, "CONFIRM_TIMEOUT", 0)
    await call("timeline", operation="stop", device="B")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert all(
        ctrl._coordinator.controller_state[s.motion] == "unconfirmed" for s in SURFACES.values()
    )
    await ctrl.stop_notify()


async def test_cancelled_preview_or_partial_timeline_does_not_send_remaining_frames():
    ctrl, client, receiver = await bed()
    await connect(ctrl)
    cancel = ctrl._coordinator.cancel_command
    receiver.sent.clear()
    cancel.set()
    with pytest.raises(asyncio.CancelledError):
        await ctrl.adjust(Side.LEFT, [60] * 8)
    cancel.clear()
    frames = []

    async def interrupt(char, data, **kwargs):
        frames.append(data)
        cancel.set()

    client.write_gatt_char = interrupt
    with pytest.raises(asyncio.CancelledError):
        await ctrl.play(Side.LEFT, "A", 300, "[ 1 ]", "B")
    assert len(frames) == 1 and frames[0][:3] == bytes([44, 8, 2])
    assert not receiver.sent and not ctrl._timers
    await ctrl.stop_notify()


async def test_device_information_masks_bryte_serial_in_support_bundle(hass):
    _, client, _ = await bed("bryte:v3")
    runner = BLEDiagnosticRunner(hass, client.address, capture_duration=0)
    runner._client = client
    info = await runner._read_device_information()
    assert info["manufacturer_name"] == "Bryte"
    bundle = redact_bundle({"device_information": info})
    assert bundle["device_information"]["serial_number"] == REDACTED


@pytest.mark.parametrize("sid", ["bryte", "bryte:v3"])
async def test_raw_capture_masks_both_channels_and_advertised_serial(hass, sid):
    ctrl, client, receiver = await bed(sid)
    runner = BLEDiagnosticRunner(hass, client.address, capture_duration=0)
    runner._client = client
    for uuid in (receiver.reply, receiver.broadcast, receiver.writer, receiver.channel):
        await runner._handle_notification(uuid, b"SYNTHETIC")
    assert [item.data_hex for item in runner._notifications] == [REDACTED] * 4
    report = {
        "bryte_license": "TEST",
        "bryte_serial": "11223344556677",
        "service_data": {app.V4.service: "11223344556677"},
    }
    for process in (redact_bundle, redact_data):
        assert process(report) == {
            "bryte_license": REDACTED,
            "bryte_serial": REDACTED,
            "service_data": {app.V4.service: REDACTED},
        }
    assert "TEST" not in sanitize_log_message("bryte_license='TEST'")
    assert ctrl._format_command_trace_payload(b"SYNTHETIC") is None


async def test_quick_confirmation_requires_exact_broadcast_or_cached_query():
    ctrl, _, receiver = await bed()
    await connect(ctrl)
    surface = SURFACES[Side.LEFT]
    state = ctrl._coordinator.controller_state
    ctrl._confirmation(Side.LEFT, 39, start=True)
    for frame in packets(20, 9, bytes.fromhex("092703020078000015") + bytes(21)):
        ctrl._broadcast(frame)
    assert (Side.LEFT, 39) in ctrl._timers and state[surface.adjustment] == "idle"
    assert receiver.active == b""
    await ctrl.refresh()
    assert not ctrl._timers and state[surface.adjustment] == "adjusting"
    ctrl._clear_operations()
    ctrl._confirmation(Side.LEFT, 39, start=True)
    await ctrl.refresh()
    assert not ctrl._timers and state[surface.adjustment] == "idle"
    await ctrl.stop_notify()


@pytest.mark.parametrize("surface", ["left", "both"])
async def test_timeline_stop_before_first_activity_report_uses_acknowledged_id(hass, surface):
    ctrl, _, receiver = await bed()
    await connect(ctrl)
    suppress_activity(receiver)
    call = register(hass, ctrl)
    await call("timeline", operation="start", content_id="A", device="D", timeline="[]")
    assert not ctrl._ops.active
    with raises_key("bryte_no_motion"):
        await call("timeline", operation="stop", device="E")
    with raises_key("bryte_no_motion"):
        await call("timeline", surface="right", operation="stop", device="D")
    await call("timeline", surface=surface, operation="stop", device="D")
    assert receiver.sent[-1][0] == 45 and receiver.sent[-1][1][:3] == bytes([7, 37, 0])
    assert not receiver.active and not ctrl._ops.playback
    await call("timeline", operation="start", content_id="A", device="D", timeline="[]")
    await ctrl.stop_all()
    assert not ctrl._ops.playback
    await ctrl.stop_notify()


async def test_starting_timeline_replacement_is_retryable(hass):
    ctrl, _, receiver = await bed()
    receiver.active = bytes.fromhex("07250200012c0078050001410142")
    await connect(ctrl)
    call = register(hass, ctrl)
    receiver.sent.clear()
    with raises_key("bryte_timeline_busy"):
        await call("timeline", operation="start", content_id="C", device="B", timeline="[]")
    assert not receiver.sent
    receiver.active = bytes.fromhex("07250300012c0078050001410142")
    await ctrl.refresh()
    await call("timeline", operation="start", content_id="C", device="B", timeline="[]")
    assert [op for op, _ in receiver.sent] == [46, 45, 44]
    # The receiver reused ID 7. Its earlier STOP must not hide the new start.
    for frame in packets(20, 11, bytes.fromhex("07250500012c0000050001410142")):
        ctrl._broadcast(frame)
    assert receiver.active
    await call("timeline", operation="stop", device="B")
    assert receiver.sent[-1][0] == 45 and not receiver.active
    await ctrl.stop_notify()


async def test_malformed_initial_activity_can_be_refreshed_without_reauthentication(hass):
    ctrl, _, receiver = await bed()
    receiver.active = b"\x07"
    await connect(ctrl)
    assert ctrl.protocol_diagnostics["activity_refresh_failed"]
    receiver.active = bytes.fromhex("091303020001000100")
    receiver.sent.clear()
    call = register(hass, ctrl)
    await call("control", action="refresh")
    await call("control", action="stop_motion")
    assert [op for op, _ in receiver.sent] == [46, 45]
    assert "activity_refresh_failed" not in ctrl.protocol_diagnostics
    await ctrl.stop_notify()


async def test_saved_edits_queue_and_only_matching_previews_replace(hass):
    ctrl, _, receiver = await bed()
    await connect(ctrl)
    receiver.sent.clear()
    scheduler = DeviceCommandScheduler("Bryte")
    started = asyncio.Event()
    release = asyncio.Event()
    handles = []

    async def enqueue(command, *, resource, cancel_running, **kwargs):
        async def execute(context):
            ctrl._coordinator.cancel_command = context.cancel_event
            started.set()
            await release.wait()
            await command(ctrl)

        handles.append(
            await scheduler.enqueue(
                CommandIntent(
                    execute,
                    resources=command_resources(resource),
                    replacement_key=resource,
                    cancel_running=cancel_running,
                )
            )
        )

    call = register(hass, ctrl, enqueue)
    await call("firmness", mode="save", zones=[15] * 8, confirmed=True)
    await started.wait()
    try:
        await call("firmness", surface="right", mode="save", zones=[80] * 8, confirmed=True)
        for side, target in (("left", 20), ("right", 55), ("left", 35)):
            await call("firmness", surface=side, mode="preview", zones=[target] * 8)
        assert not handles[0].context.cancel_event.is_set()
        assert handles[2].context.cancel_event.is_set()
        for i, spec in enumerate(ctrl.controller_number_specs):
            assert handles[i + 2].intent.replacement_key == spec.scheduler_resource
    finally:
        release.set()
        await asyncio.gather(*(handle.future for handle in handles))
    assert [(op, data[0], data[2] if op == 22 else data[-1]) for op, data in receiver.sent] == [
        (22, 0, 15),
        (22, 1, 80),
        (44, 1, 55),
        (44, 0, 35),
    ]
    await ctrl.stop_notify()


@pytest.mark.parametrize(
    "feedback",
    ["none", "old_ended", "new_running", "new_ended", "other_content", "other_device", "reused"],
)
async def test_replacement_stop_tracks_the_new_ack_during_late_feedback(hass, feedback):
    ctrl, _, receiver = await bed()
    previous = 7 if feedback == "reused" else 8
    receiver.active = bytes([previous]) + bytes.fromhex("250300012c0078050001410142")
    await connect(ctrl)
    respond = receiver.respond

    def replace_report(action, uuid, data, now_ms, notify):
        def intercept(target, frame):
            if target != receiver.broadcast or frame[0] != 20 or feedback == "new_running":
                notify(target, frame)
            elif feedback != "none" and frame[2] == 2:
                report = {
                    "old_ended": "08250500012c0000050001410142",
                    "new_ended": "07250500012c0000050001430142",
                    # The replacement reports both surfaces for a left-side request.
                    "reused": "07250302012c0078050001430142",
                    "other_content": "07250500012c0000050001410142",
                    "other_device": "07250500012c0000050001430144",
                }[feedback]
                for packet in packets(20, frame[1], bytes.fromhex(report)):
                    notify(target, packet)
                if feedback in ("new_ended", "reused"):
                    # An older completion must not erase matching early feedback.
                    for packet in packets(20, 11, bytes.fromhex("07250500012c0000050001410142")):
                        notify(target, packet)

        return respond(action, uuid, data, now_ms, intercept)

    receiver.respond = replace_report
    call = register(hass, ctrl)
    await call("timeline", operation="start", content_id="C", device="B", timeline="[]")
    assert receiver.sent[-2][1][:3] == bytes([previous, 37, 0])
    assert receiver.sent[-1][0] == 44
    if feedback == "new_ended":
        assert not ctrl._ops.playback and not ctrl._timers
        receiver.sent.clear()
        with raises_key("bryte_no_motion"):
            await call("timeline", operation="stop", device="B")
        await call("timeline", operation="start", content_id="A", device="B", timeline="[]")
        assert [op for op, _ in receiver.sent] == [44]
    else:
        assert ((Side.LEFT, 37) in ctrl._timers) is (feedback not in ("new_running", "reused"))
        if feedback in ("reused", "new_running"):
            state = ctrl._coordinator.controller_state
            surface = SURFACES[Side.LEFT]
            assert state[surface.motion] == "timeline"
            if feedback == "reused":
                assert state[surface.remaining] == 120 and state[surface.duration] == 300
                other = SURFACES[Side.RIGHT]
                assert state[other.motion] == "timeline"
                assert state[other.remaining] == 120 and state[other.duration] == 300
        if feedback == "other_device":
            for frame in packets(20, 11, bytes.fromhex("07250500012c0000050001430144")):
                ctrl._broadcast(frame)
            assert (Side.LEFT, 37) in ctrl._timers
        await call("timeline", operation="stop", device="B")
        assert receiver.sent[-1][0] == 45 and receiver.sent[-1][1][:3] == bytes([7, 37, 0])
    await ctrl.stop_notify()


async def test_surface_stop_survives_a_later_preview_while_save_owns_writer(
    hass, mock_config_entry
):
    ctrl, _, receiver = await bed()
    await connect(ctrl)
    receiver.sent.clear()
    hass.config_entries.async_update_entry(
        mock_config_entry, data={**mock_config_entry.data, "bed_type": "bryte"}
    )
    scheduler = AdjustableBedCoordinator(hass, mock_config_entry).command_scheduler
    writer = asyncio.Lock()
    started = asyncio.Event()
    release = asyncio.Event()
    results = []

    async def submit(command, *, resource, cancel_running, **kwargs):
        async def execute(context):
            async with writer:
                ctrl._coordinator.cancel_command = context.cancel_event
                started.set()
                await release.wait()
                await command(ctrl)

        handle = await scheduler.enqueue(
            CommandIntent(
                execute,
                resources=command_resources(resource),
                replacement_key=resource,
                cancel_running=cancel_running,
            )
        )
        results.append(handle.future)

    async def stop(command, resource, *, stream_member):
        assert not stream_member

        async def execute(context):
            async with writer:
                await command(ctrl)

        results.append(scheduler.admit_stop(execute, command_resources(resource)))

    call = register(hass, ctrl, submit, stop)
    await call("firmness", mode="save", zones=[25] * 8, confirmed=True)
    await started.wait()
    try:
        await call("firmness", surface="right", mode="save", zones=[70] * 8, confirmed=True)
        await call("firmness", surface="right", mode="preview", zones=[55] * 8)
        await call("firmness", mode="preview", zones=[45] * 8)
        await call("control", action="stop_surface")
        await call("firmness", mode="preview", zones=[65] * 8)
    finally:
        release.set()
        await asyncio.gather(*results)
    assert [op for op, _ in receiver.sent] == [22, 48, 22, 44, 44]
    assert receiver.sent[1][1][:6] == bytes([1, 0, 0, 1, 0, 0])
    assert receiver.sent[2][1][:10] == bytes([1, 1] + [70] * 8)
    assert receiver.sent[3][1][-8:] == bytes([55] * 8)
    assert receiver.sent[-1][1][-8:] == bytes([65] * 8)
    await ctrl.stop_notify()


@pytest.mark.parametrize("scope", ["bryte_preview:left", "*"])
async def test_waiting_save_observes_the_latest_stop(scope):
    scheduler = DeviceCommandScheduler("Bryte", preserve_unrelated_on_stop=True)
    first = scheduler.request_stop(command_resources("bryte_preview:left"))
    save = AsyncMock()
    handle = await scheduler.enqueue(
        CommandIntent(save, resources=command_resources("configuration"))
    )
    await asyncio.sleep(0)
    assert scheduler.active is handle
    # A second STOP arrives before the awakened worker takes the writer.
    scheduler.finish_stop(first)
    second = scheduler.request_stop(command_resources(scope))
    await asyncio.sleep(0)
    save.assert_not_awaited()
    scheduler.finish_stop(second)
    await handle.future
    assert save.await_count == (0 if scope == "*" else 1)


def lose_answer(receiver, op, *, then=lambda: None):
    """Let the mattress act on a request whose answer never arrives."""
    respond = receiver.respond

    def respond_quietly(action, uuid, data, now_ms, notify):
        if action != "write" or data[0] != op:
            return respond(action, uuid, data, now_ms, notify)
        result = respond(action, uuid, data, now_ms, lambda *_: None)
        if data[2] == 1:
            then()
        return result

    receiver.respond = respond_quietly
    return respond


@pytest.fixture(name="short_answers")
def _short_answers(monkeypatch):
    exchange = Link.exchange

    async def soon(self, *args, timeout=0.02, **kwargs):
        return await exchange(self, *args, timeout=min(timeout, 0.02), **kwargs)

    monkeypatch.setattr(Link, "exchange", soon)


CONTOUR = [10, 20, 30, 40, 50, 60, 70, 80]  # Shown as 45.


class Controls:
    """The sliders and actions of one mattress, run by a command scheduler."""

    def __init__(self, hass, ctrl):
        scheduler = DeviceCommandScheduler("Bryte")

        async def submit(command, *, resource, cancel_running=True, **_):
            async def execute(context):
                ctrl._coordinator.cancel_command = context.cancel_event
                await command(ctrl)

            handle = await scheduler.enqueue(
                CommandIntent(
                    execute,
                    resources=command_resources(resource),
                    replacement_key=resource,
                    cancel_running=cancel_running,
                )
            )
            await handle.future

        runtime = _Runtime(ctrl)
        runtime.async_execute_controller_command = submit
        self.left, self.right = (
            AdjustableBedControllerNumber(runtime, spec) for spec in ctrl.controller_number_specs
        )
        self.wake = AdjustableBedControllerSwitch(runtime, ctrl.controller_switch_specs[0])
        self.call = register(hass, ctrl, submit)
        self.stored = {}
        older = BryteController(ctrl._coordinator)

        def save(owner=None):
            # As the coordinator does: without a link it knows an older controller.
            owner = owner or (ctrl if ctrl._link else older)
            self.stored = dict(owner.persisted_app_state)

        publish = ctrl._coordinator.handle_controller_state_updates

        def publish_and_save(*updates):
            publish(*updates)
            save()

        ctrl._coordinator.save_app_state = save
        ctrl._coordinator.handle_controller_state_updates = publish_and_save

    async def firmness(self, mode, zones=None, **fields):
        fields |= {"confirmed": True} if mode != "preview" else {}
        await self.call("firmness", mode=mode, **({"zones": zones} if zones else {}), **fields)


async def controls(hass, **options):
    ctrl, client, receiver = await bed(**options)
    await connect(ctrl)
    return Controls(hass, ctrl), client, receiver


def refuse(receiver, op):
    """Let the mattress answer a request with an error and act on nothing."""
    respond = receiver.respond

    def error(action, uuid, data, now_ms, notify):
        def answer(target, frame):
            if frame[0] == op:
                notify(target, frame[:3] + b"\2" + frame[4:])

        return respond(action, uuid, data, now_ms, answer if data[:1] == bytes([op]) else notify)

    receiver.respond = error
    return respond


@pytest.mark.parametrize("surface", ["left", "both"])
@pytest.mark.parametrize("mode", ["preview", "restore", "save"])
async def test_a_slider_follows_the_contour_whose_answer_was_lost(
    hass, short_answers, mode, surface
):
    home, _, receiver = await controls(hass)
    for slider in (home.left, home.right):
        await slider.async_set_native_value(30)
    respond = lose_answer(receiver, 22 if mode == "save" else 44)
    with raises_key("bryte_reply"):
        await home.firmness(mode, CONTOUR, surface=surface)
    receiver.respond = respond
    assert home.left.native_value is None
    assert home.right.native_value == (30 if surface == "left" else None)
    await home.left.async_set_native_value(60)
    assert receiver.sent[-1][1][-8:] == bytes(zone + 15 for zone in CONTOUR)
    assert home.left.native_value == 60
    await home.right.async_set_native_value(55)
    right = CONTOUR if surface == "both" else [45] * 8
    assert receiver.sent[-1][1][-8:] == bytes(zone + 10 for zone in right)


async def test_a_slider_follows_the_contour_it_replaced_before_the_answer(hass):
    home, _, receiver = await controls(hass)
    await home.left.async_set_native_value(30)
    sent = asyncio.Event()
    respond = lose_answer(receiver, 44, then=sent.set)
    preview = asyncio.create_task(home.firmness("preview", CONTOUR))
    await sent.wait()
    receiver.respond = respond
    await home.left.async_set_native_value(60)
    await preview
    assert receiver.sent[-1][1][-8:] == bytes(zone + 15 for zone in CONTOUR)
    assert home.left.native_value == 60


@pytest.mark.parametrize("cause", ["replaced", "cut", "failed", "refused"])
async def test_firmness_the_mattress_never_took_changes_nothing(hass, monkeypatch, cause):
    home, client, receiver = await controls(hass)
    await home.firmness("save", CONTOUR)
    stored = {"LEFT": CONTOUR}
    assert home.stored == stored
    preview = None
    if cause == "replaced":
        monkeypatch.setattr(app, "PREVIEW_DELAY", 60)
        preview = asyncio.create_task(home.firmness("preview", [90] * 8))
        await asyncio.sleep(0.01)
        monkeypatch.setattr(app, "PREVIEW_DELAY", 0)
    elif cause == "cut":
        respond = receiver.respond

        def cut(action, uuid, data, now_ms, notify):
            # Stopped after the first of two fragments.
            home.left._coordinator.controller._coordinator.cancel_command.set()
            return respond(action, uuid, data, now_ms, notify)

        receiver.respond = cut
        await home.firmness("preview", [90] * 8)
        receiver.respond = respond
        receiver._next_tx += 1
        assert receiver.sent[-1][0] == 22 and home.left.native_value == 45
    else:
        for mode, op in (("save", 22), ("preview", 44), ("restore", 44)):
            if cause == "failed":
                write = patch.object(client, "write_gatt_char", side_effect=BleakError)
                with write, pytest.raises(BleakError):
                    await home.firmness(mode, [90] * 8)
                receiver._next_tx += 1  # The link does not reuse the number.
            else:
                respond = refuse(receiver, op)
                with raises_key("bryte_reply"):
                    await home.firmness(mode, [90] * 8)
                receiver.respond = respond
            assert home.left.native_value == 45
    await home.left.async_set_native_value(50)
    assert receiver.sent[-1][1][-8:] == bytes(zone + 5 for zone in CONTOUR)
    if preview:
        await preview
    await home.firmness("restore")
    assert receiver.sent[-1][1][-8:] == bytes(CONTOUR)
    assert home.stored == stored


@pytest.mark.parametrize("action", ["save", "reset_side"])
@pytest.mark.parametrize("dropped", [False, True])
async def test_zones_that_may_not_be_saved_are_not_restored(
    hass, short_answers, action, dropped
):
    home, _, receiver = await controls(hass)
    ctrl = home.left._coordinator.controller
    await home.firmness("save", CONTOUR, surface="both")
    other = CONTOUR[::-1]
    await home.firmness("preview", other, surface="right")
    respond = lose_answer(
        receiver,
        22 if action == "save" else 53,
        then=ctrl.on_disconnect if dropped else lambda: None,
    )
    with pytest.raises(BedNotConnectedError) if dropped else raises_key("bryte_reply"):
        if action == "save":
            await home.firmness("save", [70] * 8)
        else:
            await home.call("control", action="reset_side", confirmed=True)
    assert home.stored == {"RIGHT": CONTOUR}
    assert home.left.native_value is None and home.right.native_value == 45
    if dropped:
        stored = home.stored
        home, _, receiver = await controls(hass)
        home.left._coordinator.controller.restore_persisted_app_state(stored)
    else:
        receiver.respond = respond
        await home.right.async_set_native_value(55)
        assert receiver.sent[-1][1][-8:] == bytes(zone + 10 for zone in other)
    with raises_key("bryte_no_saved"):
        await home.firmness("restore")
    await home.firmness("restore", surface="right")
    assert receiver.sent[-1][1][-8:] == bytes(CONTOUR)
    await home.left.async_set_native_value(60)
    assert receiver.sent[-1][1][-8:] == bytes([60] * 8)


async def test_a_lost_preview_and_connection_keep_the_saved_zones(hass):
    home, _, receiver = await controls(hass)
    ctrl = home.left._coordinator.controller
    await home.firmness("save", CONTOUR)
    lose_answer(receiver, 44, then=ctrl.on_disconnect)
    with pytest.raises(BedNotConnectedError):
        await home.firmness("preview", [90] * 8)
    assert home.left.native_value is None and not ctrl._preview
    assert home.stored == {"LEFT": CONTOUR}


@pytest.mark.parametrize("dropped", [False, True])
async def test_a_setting_whose_answer_was_lost_is_unknown(hass, short_answers, dropped):
    home, _, receiver = await controls(hass)
    ctrl = home.left._coordinator.controller
    await home.firmness("save", CONTOUR)
    await home.wake.async_turn_on()
    assert home.wake.is_on
    lose_answer(receiver, 23, then=ctrl.on_disconnect if dropped else lambda: None)
    with pytest.raises(BedNotConnectedError) if dropped else raises_key("bryte_reply"):
        await home.wake.async_turn_off()
    assert home.wake.is_on is None and home.stored == {"LEFT": CONTOUR}
