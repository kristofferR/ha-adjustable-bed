"""Consumer setup, side routing and receiver-driven state on both Bryte channels."""

import asyncio
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

from custom_components.adjustable_bed.beds.bryte.controller import BryteController
from custom_components.adjustable_bed.beds.bryte.services import register_services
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
from custom_components.adjustable_bed.profiles import bryte as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data
from custom_components.adjustable_bed.setup_questions import SETUP_PROFILES, FlowContext
from custom_components.adjustable_bed.support_logs import sanitize_log_message
from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.bryte import build, packets
from scripts.wire_inputs import case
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


async def test_timeline_stop_before_first_activity_report_uses_acknowledged_id(hass):
    ctrl, _, receiver = await bed()
    await connect(ctrl)
    respond = receiver.respond

    def quiet(action, uuid, data, now_ms, notify):
        def without_activity(target, frame):
            if target != receiver.broadcast or frame[0] != 20:
                notify(target, frame)

        return respond(action, uuid, data, now_ms, without_activity)

    receiver.respond = quiet
    call = register(hass, ctrl)
    await call("timeline", operation="start", content_id="A", device="D", timeline="[]")
    assert not ctrl._ops.active
    with raises_key("bryte_no_motion"):
        await call("timeline", operation="stop", device="E")
    with raises_key("bryte_no_motion"):
        await call("timeline", surface="right", operation="stop", device="D")
    await call("timeline", operation="stop", device="D")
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


async def test_surface_stop_survives_a_later_preview_while_save_owns_writer(hass, mock_config_entry):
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
    handle = await scheduler.enqueue(CommandIntent(save, resources=command_resources("configuration")))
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
