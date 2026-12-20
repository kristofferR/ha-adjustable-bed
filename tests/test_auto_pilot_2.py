"""Diamond mattress setup, real HA actions, timing and operating gates."""

import asyncio

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed.beds.auto_pilot_2.controls import POWER
from custom_components.adjustable_bed.beds.auto_pilot_2.events import Events, Waiter
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.codec import auto_pilot_2 as w
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.profiles import auto_pilot_2 as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data
from scripts.wire_beds.auto_pilot_2 import CALIBRATED, USER
from tests import auto_pilot_2_vectors as v
from tests.auto_pilot_2_support import ADDRESS, attach, writes
from tests.form_helpers import select_options

pytestmark = pytest.mark.usefixtures("mock_coordinator_connected", "enable_custom_integrations")
CONFIRM = {"confirmed": True, "empty": True}
GUIDED = {**CONFIRM, "eligible": True}


async def test_discovery_and_separate_app(hass, mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.manufacturer_data = {}
    info.service_uuids = []
    for name in ("WTC-XABV", "BCG", "IoT-Mattress", "RZT-TP"):
        info.name = info.device.name = info.advertisement.local_name = name
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
        )
        assert result["step_id"] == "bluetooth_disambiguate"
        assert "Diamond Mattress" in select_options(result, "bed_type_choice")["auto_pilot_2"]
        hass.config_entries.flow.async_abort(result["flow_id"])
    for name in ("wtc-X3", "NGmatt", " IoT-Mattress", "IoT"):
        info.name = info.device.name = info.advertisement.local_name = name
        assert detect_bed_type_detailed(info).bed_type != "auto_pilot_2"
    assert app.identify("IoT-Mattress ") == "IoT-MatT"
    assert app.identify("WTC-XABV-extra") == "other"


def test_dispatch_uses_reported_side_and_last_callback_fallback():
    events = Events()
    left = Waiter(0, 8, 7)
    events.register(left)
    events.dispatch(v.R113)
    events.dispatch(v.R094)
    assert len(events.pending) == 1 and left.progress == 0
    events.dispatch(v.R095)
    events.dispatch(v.R111)
    assert not events.pending and not left.done.is_set()
    both = Waiter(2, 8, 7)
    events.register(both)
    events.dispatch(v.R095)
    assert not both.done.is_set()
    events.dispatch(v.R111)
    assert both.done.is_set()
    replaced = Waiter(2, 8, 6)
    events.register(replaced)
    stop = Waiter(2, 8, 1, True)
    events.register(stop)
    events.dispatch(v.R111)
    assert not stop.done.is_set()
    events.dispatch(v.R112)
    assert stop.done.is_set() and not replaced.done.is_set()
    off = Waiter(2, 0, 0)
    events.register(off)
    events.dispatch(v.R094)
    assert off.done.is_set() and list(events.pending) == [(1, 0)]
    events.dispatch(v.R114)
    assert not events.pending


@pytest.mark.parametrize(
    ("layout", "target", "sample", "save"),
    (
        ("single", "both", v.T014, v.T035),
        ("double", "both", v.T014, v.T035),
        ("left", "left", v.T014, v.T035),
        ("right", "right", v.T102, v.T050),
    ),
)
async def test_realtime_samples_and_stores(
    hass, mock_bleak_client, monkeypatch, layout, target, sample, save
):
    run, _, _, _, _ = await attach(hass, mock_bleak_client, monkeypatch, layout=layout)
    await run("firmness", firmness="soft")
    await run("pressures")
    assert target == "right" or "left" in (await run("status"))["pressures"]
    result = await run("save", profiles={target: CALIBRATED}, **CONFIRM)
    assert writes(mock_bleak_client) == [v.T015, sample, v.T015, save]
    assert result[target] == {"pressures": [1] * 4, "reply_received": True}
    assert not (await run("status"))["touched"]


@pytest.mark.parametrize(
    ("patch", "prepare", "lateral"),
    ((4, v.T017, v.T067), (5, v.T018, v.T067), (14, v.T018, v.T068)),
)
async def test_guided_one_user_keeps_both(
    hass, mock_bleak_client, monkeypatch, patch, prepare, lateral
):
    run, _, _, notify, _ = await attach(
        hass, mock_bleak_client, monkeypatch, "WTC-X3", "single", patch
    )
    notify(w.STATUS, v.R086)
    with pytest.raises(ServiceValidationError):
        await run("finish", **GUIDED)
    await run("prepare", **GUIDED)
    assert writes(mock_bleak_client) == [
        prepare if patch == 4 else bytes.fromhex("ff11bb00a501080000000000050000000002020202"),
        v.T014,
        v.T015,
    ]
    await run("guided_levels", **GUIDED)
    assert writes(mock_bleak_client)[0][-4:] == bytes([2] * 4)
    if patch >= 5:
        await run("guided_fine", shoulder=5, lumbar=-5, **GUIDED)
        assert writes(mock_bleak_client)[0][-5:] == bytes.fromhex("0500fb0001")
    else:
        with pytest.raises(ServiceValidationError):
            await run("guided_fine", shoulder=5, lumbar=-5, **GUIDED)
    await run("back", **GUIDED)
    assert writes(mock_bleak_client)[-1] == v.T066
    with pytest.raises(ServiceValidationError):
        await run("finish", **GUIDED)
    await run("lateral", **GUIDED)
    assert writes(mock_bleak_client)[-1] == lateral
    await run("finish", **GUIDED)
    assert writes(mock_bleak_client) == [v.T014, v.T015, v.T065]


async def test_selection_gate_once_and_first_touch_order(hass, mock_bleak_client, monkeypatch):
    run, _, _, notify, _ = await attach(hass, mock_bleak_client, monkeypatch, "WTC-X3")
    notify(w.STATUS, v.R086)
    response = await run("status")
    assert response["occupied"] == [False, True] and response["sensor_percent"] == [20, 20]
    await run("fine", mattress_side="right", shoulder=5, lumbar=-5)
    assert writes(mock_bleak_client) == [v.T033]
    await run("fine", mattress_side="both", shoulder=5, lumbar=-5)
    assert len(writes(mock_bleak_client)) == 1
    await run("fine", mattress_side="left", shoulder=-5, lumbar=5)
    assert writes(mock_bleak_client) == [v.T032]
    profiles = {"right": CALIBRATED, "left": CALIBRATED}
    for op in ("save", "discard", "restore"):
        for side in ("right", "both"):
            with pytest.raises(ServiceValidationError):
                await run(op, mattress_side=side, profiles=profiles, **CONFIRM)
            assert not writes(mock_bleak_client)
    await run("save", mattress_side="left", profiles=profiles, **CONFIRM)
    assert writes(mock_bleak_client) == [v.T102, v.T015, v.T050, v.T014, v.T015, v.T035]


@pytest.mark.parametrize("action", ("save", "discard", "restore"))
async def test_finalization_requires_confirmed_change(hass, mock_bleak_client, monkeypatch, action):
    run, _, _, _, _ = await attach(hass, mock_bleak_client, monkeypatch, layout="single")
    options = {"operation": action, "profiles": {"both": CALIBRATED}}
    with pytest.raises(ServiceValidationError):
        await run(**options, **CONFIRM)
    await run("firmness", firmness="soft")
    for override in (
        {"owned": False},
        {"calibrated": False},
        {"current": [1] * 4},
        {"current": [1] * 4, "initial": "soft"},
    ):
        with pytest.raises(ServiceValidationError):
            await run(action, profiles={"both": {**CALIBRATED, **override}}, **CONFIRM)
        assert not writes(mock_bleak_client)
    for missing in ({"confirmed": True}, {"empty": True}):
        with pytest.raises(ServiceValidationError):
            await run(**options, **missing)
    if action == "restore":
        with pytest.raises(ServiceValidationError):
            await run(action, profiles={"both": {**CALIBRATED, "override": False}}, **CONFIRM)
    if action == "save":
        await run(action, profiles={"both": {**CALIBRATED, "identified": False}}, **CONFIRM)
        assert not writes(mock_bleak_client)
    await run(**options, **CONFIRM)
    if action == "discard":
        assert writes(mock_bleak_client) == [v.T025]
    elif action == "restore":
        assert len(writes(mock_bleak_client)) == 1 and writes(mock_bleak_client)[0][-4:] == bytes(
            [2] * 4
        )


async def test_no_matching_samples_no_save(hass, mock_bleak_client, monkeypatch):
    run, _, _, notify, _ = await attach(hass, mock_bleak_client, monkeypatch, layout="single")
    await run("firmness", firmness="soft")

    async def wrong_sensor(char, data, **kwargs):
        notify(w.PRESSURE, v.R084)

    mock_bleak_client.write_gatt_char.side_effect = wrong_sensor
    with pytest.raises(HomeAssistantError):
        await run("save", profiles={"both": CALIBRATED}, **CONFIRM)
    assert writes(mock_bleak_client) == [v.T014, v.T015]


async def test_rotation_and_legacy(hass, mock_bleak_client, monkeypatch):
    run, _, _, _, _ = await attach(hass, mock_bleak_client, monkeypatch, "RZT-TP", "shared", 4)
    left = {**USER, "chambers": list(range(7))}
    right = {"weight": 80, "height": 180}
    await run("rotate", people={"left": left, "right": right}, confirmed=True)
    assert writes(mock_bleak_client) == [bytes.fromhex("00afbc02d606bc02d606"), v.T010, v.T006]
    await run("rotate", people={"left": left}, confirmed=True)
    assert writes(mock_bleak_client) == [v.T007, v.T010]
    await run("rotate", people={"right": right}, confirmed=True)
    assert writes(mock_bleak_client) == [bytes.fromhex("00af2003080700000000")]


async def test_stop_pending_application(hass, mock_bleak_client, monkeypatch):
    run, _, _, notify, _ = await attach(hass, mock_bleak_client, monkeypatch, layout="double")
    started = asyncio.Event()
    frames = []

    async def partial(char, data, **kwargs):
        frames.append(data)
        notify(w.SERIAL, v.R094)
        started.set()

    mock_bleak_client.write_gatt_char.side_effect = partial
    async with asyncio.timeout(3):
        applied = asyncio.create_task(run("firmness", firmness="soft"))
        await started.wait()
        assert await run("stop_firmness") == {"result": "sent"}
        await applied
    assert frames == [v.T025, v.T034]
    assert not (await run("status"))["touched"]


async def test_stop_reports_delivery_failure(hass, mock_bleak_client, monkeypatch):
    run, _, _, _, control = await attach(hass, mock_bleak_client, monkeypatch)
    assert await run("stop_firmness") == {"result": "idle"}
    started = asyncio.Event()

    async def fail_stop(char, data, **kwargs):
        if data == v.T103:
            started.set()
        else:
            assert data == w.firmness(w.RIGHT, 1, bytes(8))
            raise BleakError("Not delivered")

    mock_bleak_client.write_gatt_char.side_effect = fail_stop
    async with asyncio.timeout(3):
        applied = asyncio.create_task(run("firmness", firmness="soft"))
        await started.wait()
        await control("select", "auto_pilot_2_side", "right")
        with pytest.raises(HomeAssistantError, match="firmness stop"):
            await run("stop_firmness")
        with pytest.raises(HomeAssistantError):
            await applied


async def test_overlapping_stop_cannot_claim_another_side(hass, mock_bleak_client, monkeypatch):
    run, _, coordinator, _, _ = await attach(hass, mock_bleak_client, monkeypatch)
    started, release = asyncio.Event(), asyncio.Event()
    frames = []

    async def hold_write(char, data, **kwargs):
        frames.append(data)
        started.set()
        await release.wait()

    mock_bleak_client.write_gatt_char.side_effect = hold_write
    async with asyncio.timeout(3):
        applied = asyncio.create_task(run("firmness", firmness="soft"))
        await started.wait()
        first = asyncio.create_task(run("stop_firmness", mattress_side="left"))
        await coordinator.controller.active.done.wait()
        try:
            with pytest.raises(HomeAssistantError, match="firmness stop"):
                await run("stop_firmness", mattress_side="right")
        finally:
            release.set()
        assert await first == {"result": "sent"}
        await applied
    assert frames == [v.T103, w.firmness(w.LEFT, 1, bytes(8))]


async def test_cancel_stops_original_side(hass, mock_bleak_client, monkeypatch):
    run, _, coordinator, _, control = await attach(hass, mock_bleak_client, monkeypatch)
    started = asyncio.Event()
    frames = []

    async def partial(char, data, **kwargs):
        frames.append(data)
        started.set()

    mock_bleak_client.write_gatt_char.side_effect = partial
    async with asyncio.timeout(3):
        applied = asyncio.create_task(run("firmness", firmness="soft"))
        await started.wait()
        await control("select", "auto_pilot_2_side", "right")
        await coordinator.async_stop_command()
        await applied
    assert frames == [v.T103, w.firmness(w.LEFT, 1, bytes(8))]


@pytest.mark.parametrize(
    ("model", "feature", "off", "stop"),
    [
        ("WTC-X4B", "heater", v.T046, False),
        ("WTC-XAB", "massage", v.T080, False),
        ("WTC-XAB", "massage", v.T080, True),
    ],
)
async def test_expiry_does_not_block_firmness(
    hass, mock_bleak_client, monkeypatch, model, feature, off, stop
):
    run, _, coordinator, notify, control = await attach(hass, mock_bleak_client, monkeypatch, model)
    await control("switch", f"auto_pilot_2_{feature}", True)
    started, expired = asyncio.Event(), asyncio.Event()
    link = coordinator.controller.live()
    frames = []

    async def hold_reply(char, data, **kwargs):
        frames.append(data)
        if data == v.T103:
            started.set()

    def state_changed(state):
        if state.get(POWER[feature]) is False:
            expired.set()

    mock_bleak_client.write_gatt_char.side_effect = hold_reply
    remove = coordinator.register_controller_state_callback(state_changed)
    async with asyncio.timeout(3):
        applied = asyncio.create_task(run("firmness", firmness="soft"))
        await started.wait()
        link.timers[feature]._run()
        await expired.wait()
        assert not applied.done()
        if stop:
            assert await run("stop_firmness") == {"result": "sent"}
        else:
            notify(w.SERIAL, v.R111)
        await applied
        await hass.async_block_till_done(wait_background_tasks=True)
    remove()
    assert frames == [v.T103, off] + ([w.firmness(w.LEFT, 1, bytes(8))] if stop else [])
    if stop:
        link.timers["massage_reply"]._run()
        assert not any(mode == 0 for _, mode in link.events.pending)
        assert coordinator.controller_state.get(POWER[feature]) is False


async def test_expiry_survives_stop_before_submission(hass, mock_bleak_client, monkeypatch):
    run, _, coordinator, _, control = await attach(hass, mock_bleak_client, monkeypatch, "WTC-X4B")
    await control("switch", "auto_pilot_2_heater", True)
    bed = coordinator.controller
    send = bed.send
    waiting, release = asyncio.Event(), asyncio.Event()
    owner = None

    async def block_heater(link, uuid, frame, **kwargs):
        nonlocal owner
        if frame == v.T103:
            owner = asyncio.current_task()
        if frame == v.T046:
            waiting.set()
            await release.wait()
        await send(link, uuid, frame, **kwargs)
        if frame == v.T103:
            link.timers["heater"]._run()

    mock_bleak_client.write_gatt_char.side_effect = None
    monkeypatch.setattr(bed, "send", block_heater)
    async with asyncio.timeout(3):
        applied = asyncio.create_task(run("firmness", firmness="soft"))
        await waiting.wait()
        stop = coordinator.admit_stop_command()
        while not owner.cancelling():
            await asyncio.sleep(0)
        release.set()
        await stop
        await applied
        await hass.async_block_till_done(wait_background_tasks=True)
    assert writes(mock_bleak_client) == [v.T103, v.T046, w.firmness(w.LEFT, 1, bytes(8))]
    assert coordinator.controller_state.get(POWER["heater"]) is False


async def test_requested_stop_precedes_next_expiry(hass, mock_bleak_client, monkeypatch):
    run, _, coordinator, _, control = await attach(hass, mock_bleak_client, monkeypatch, "WTC-X4B")
    await control("switch", "auto_pilot_2_heater", True)
    await control("switch", "auto_pilot_2_vibration", True)
    bed = coordinator.controller
    heating = asyncio.Event()
    frames = []

    async def hold_heater_off(char, data, **kwargs):
        frames.append(data)
        if data == v.T103:
            bed.live().timers["heater"]._run()
        if data == v.T046:
            heating.set()
            await bed.active.done.wait()
            bed.live().timers["vibration"]._run()

    mock_bleak_client.write_gatt_char.side_effect = hold_heater_off
    async with asyncio.timeout(3):
        applied = asyncio.create_task(run("firmness", firmness="soft"))
        await heating.wait()
        assert await run("stop_firmness") == {"result": "sent"}
        await applied
        await hass.async_block_till_done(wait_background_tasks=True)
    assert frames == [v.T103, v.T046, w.firmness(w.LEFT, 1, bytes(8)), v.T047]


@pytest.mark.parametrize("write_fails", [False, True])
async def test_firmness_deadline_survives_expiry(hass, mock_bleak_client, monkeypatch, write_fails):
    run, _, coordinator, _, control = await attach(hass, mock_bleak_client, monkeypatch, "WTC-XAB")
    await control("switch", "auto_pilot_2_massage", True)
    bed = coordinator.controller
    reply = bed.reply
    deadline = asyncio.timeout(None)

    async def bounded_reply(*args):
        async with deadline:
            await reply(*args)

    send = bed.send

    async def delay_off(link, uuid, frame, **kwargs):
        if frame == v.T080 and write_fails:
            deadline.reschedule(asyncio.get_running_loop().time())
            await asyncio.sleep(0)
            raise BleakError("Could not submit")
        await send(link, uuid, frame, **kwargs)

    async def delay_off_ack(char, data, **kwargs):
        if data == v.T103:
            bed.live().timers["massage"]._run()
        if data == v.T080:
            deadline.reschedule(asyncio.get_running_loop().time())
            await asyncio.sleep(0)

    mock_bleak_client.write_gatt_char.side_effect = delay_off_ack
    monkeypatch.setattr(bed, "send", delay_off)
    monkeypatch.setattr(bed, "reply", bounded_reply)
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError):
            await run("firmness", firmness="soft")
        await hass.async_block_till_done(wait_background_tasks=True)
    assert writes(mock_bleak_client) == [
        v.T103,
        *([] if write_fails else [v.T080]),
        w.firmness(w.LEFT, 1, bytes(8)),
    ]
    assert coordinator.controller_state.get(POWER["massage"]) is write_fails


async def test_expiry_uses_current_controls(hass, mock_bleak_client, monkeypatch):
    _, _, coordinator, _, control = await attach(hass, mock_bleak_client, monkeypatch, "WTC-X6A")
    await control("select", "auto_pilot_2_duration", "5")
    await control("switch", "auto_pilot_2_heater", True)
    assert writes(mock_bleak_client) == [v.T039]
    await control("number", "auto_pilot_2_intensity", 6)
    await control("switch", "auto_pilot_2_vibration", True)
    assert writes(mock_bleak_client) == [v.T040]
    await control("select", "auto_pilot_2_side", "right")
    await control("select", "auto_pilot_2_program", "p3")
    link = coordinator.controller.live()
    for key, expected in (("vibration", v.T064), ("heater", v.T104)):
        link.timers[key]._run()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert writes(mock_bleak_client)[-1] == expected


async def test_raw_capture_and_stale_subscription(hass, mock_bleak_client, monkeypatch):
    run, _, coordinator, notify, _ = await attach(hass, mock_bleak_client, monkeypatch)
    assert (await run("status"))["sleep"]["right"]["heart_rate"] == 2
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    runner._client = mock_bleak_client
    await runner._enumerate_services()
    runner._client = None
    for uuid in w.PRIVATE:
        await runner._handle_notification(uuid, b"Private")
        assert runner._notifications[-1].data_hex == REDACTED
    assert coordinator.controller.loggable_hex(v.T009) == REDACTED
    for redact in (redact_bundle, redact_data):
        assert redact({"auto_pilot_2_heart_right": 123})["auto_pilot_2_heart_right"] == "<int>"
    link = coordinator.controller.live()
    coordinator.controller.on_disconnect()
    notify(w.STATUS, v.R086)
    assert link.status.pressures == tuple(range(1, 13))
