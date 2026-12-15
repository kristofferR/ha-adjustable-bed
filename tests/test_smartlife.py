"""Smartlife selection, live HA paths, alarm transactions and privacy."""

import asyncio
from datetime import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds.smartlife import state
from custom_components.adjustable_bed.beds.smartlife.controller import SmartlifeController
from custom_components.adjustable_bed.beds.smartlife.link import channel
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_SMARTLIFE,
    CONF_BED_TYPE,
    CONF_PRODUCT_TYPE,
    DOMAIN,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedCommandTimedOutError, BedNotConnectedError
from custom_components.adjustable_bed.profiles import smartlife as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds.smartlife import Mattress
from tests.test_tsi_rfp import Table

ADDRESS = "AA:BB:CC:DD:EE:FF"
CODE = "COWxAB123456778901"


def _client(bed):
    char = SimpleNamespace(
        uuid=app.CHANNEL, properties=["notify", "write-without-response"], handle=2, descriptors=[]
    )
    client = SimpleNamespace(
        address=ADDRESS,
        name="cowAB78901" if bed.cow else "abc-A-78901",
        is_connected=True,
        services=Table([SimpleNamespace(uuid=app.SERVICE, characteristics=[char])]),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        disconnect=AsyncMock(),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)

    async def write(target, payload, *, response):
        assert target is char and response is False
        sender, notify = client.start_notify.await_args.args
        reply = bed.write(payload.decode())
        if reply:
            notify(sender, bytearray(reply.encode()))

    client.write_gatt_char = AsyncMock(side_effect=write)
    return client


def _writes(client):
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize(
    ("prefix", "name", "profile"),
    [
        ("COW", "CoW-extra-AB78901", app.COW),
        ("cow", "COWxA-78901", app.STANDARD),
        ("abc", "ABC-A-78901", app.STANDARD),
    ],
)
async def test_registration_is_one_use_and_address_bound(hass, monkeypatch, prefix, name, profile):
    code = prefix + CODE[3:]
    info = SimpleNamespace(
        name=name,
        device=SimpleNamespace(name=name),
        address=ADDRESS,
        service_uuids=[app.SERVICE],
        manufacturer_data={},
    )
    detected = detect_bed_type_detailed(info)
    assert detected.bed_type == BED_TYPE_SMARTLIFE and detected.confidence < 0.5
    assert app.registration(" " + code + " ", name) == profile
    assert app.registration(code + "x", name) is None
    assert app.registration(code, name.replace("A-", "a-").replace("AB", "ab")) is None
    assert app.registration(code[:6] + "😀" + code[8:], name) == profile
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._manual_data = {
        CONF_ADDRESS: ADDRESS,
        CONF_NAME: "My mattress",
        CONF_BED_TYPE: BED_TYPE_SMARTLIFE,
    }
    monkeypatch.setattr(config_flow.bluetooth, "async_last_service_info", lambda *a, **kw: info)
    finish = AsyncMock(return_value={"step_id": "verify"})
    monkeypatch.setattr(flow, "_finish_with_verify", finish)
    data = {"registration": code, "confirm": True}
    info.address = "AA:BB:CC:DD:EE:00"
    assert "registration" in (await flow.async_step_smartlife_register(data))["errors"]
    info.address = ADDRESS
    assert (
        "confirm"
        in (await flow.async_step_smartlife_register({**data, "confirm": False}))["errors"]
    )
    assert (await flow.async_step_smartlife_register(data))["step_id"] == "verify"
    assert flow._manual_data[CONF_PRODUCT_TYPE] == profile.key
    assert code not in str(flow._manual_data)
    assert flow._smartlife_confirmation == (ADDRESS, profile.key)


async def test_check_requires_selected_live_channel_and_never_writes(hass, monkeypatch):
    client = _client(Mattress(True, False))
    with pytest.raises(BedNotConnectedError):
        channel(client, "AA:BB:CC:DD:EE:00")
    char = client.services[0].characteristics[0]
    client.services[0].characteristics.append(char)
    with pytest.raises(BedNotConnectedError):
        channel(client, ADDRESS)
    client.services[0].characteristics.pop()
    char.properties = ["write", "notify"]
    with pytest.raises(BedNotConnectedError):
        channel(client, ADDRESS)
    char.properties = ["write-without-response", "indicate"]
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, client))
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=client)
    )
    report = await flow._probe_capabilities(ADDRESS, "auto", BED_TYPE_SMARTLIFE)
    assert report.connected and report.smartlife_verified, report.error
    client.disconnect.assert_awaited_once()
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()


@pytest.mark.parametrize(("cow", "combined"), [(False, False), (True, False), (True, True)])
async def test_live_controls_and_actions(
    hass,
    monkeypatch,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    mock_config_entry_data,
    cow,
    combined,
):
    for k in ("SETTLE_SECONDS", "ALARM_DELAY", "RELAX_DELAY", "HISTORY_DELAY", "REFRESH_DELAY"):
        monkeypatch.setattr(app, k, 0)
    monkeypatch.setattr(SmartlifeController, "diagnostic_poll_interval", None)
    bed = Mattress(cow, combined)
    client = _client(bed)
    mock_async_ble_device_from_address.return_value.name = client.name
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="KingKoil Smartlife",
        unique_id=ADDRESS,
        version=config_flow.AdjustableBedConfigFlow.VERSION,
        minor_version=config_flow.AdjustableBedConfigFlow.MINOR_VERSION,
        data={
            **mock_config_entry_data,
            CONF_ADDRESS: ADDRESS,
            CONF_BED_TYPE: BED_TYPE_SMARTLIFE,
            CONF_PRODUCT_TYPE: "cow" if cow else "standard",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = entry_runtime(hass, entry.entry_id)
    assert isinstance(coord, AdjustableBedCoordinator)
    ctrl = coord.controller
    assert isinstance(ctrl, SmartlifeController)
    entries = {
        item.unique_id.removeprefix(ADDRESS + "_"): item
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    assert "stop" not in entries and "release_held_control" not in entries
    assert ("smartlife_combine" in entries) == cow
    target = {"device_id": entries["smartlife_calibrate"].device_id}

    async def call(domain, service, **data):
        return await hass.services.async_call(
            domain, service, data, blocking=True, return_response=service == "smartlife_command"
        )

    async def act(action, **data):
        return await call(DOMAIN, "smartlife_command", **target, action=action, **data)

    async def press(key):
        await call(
            DOMAIN,
            "press_confirmed",
            entity_id=entries["smartlife_" + key].entity_id,
            confirmed=True,
        )

    async def switch(key, on):
        await call(
            "switch",
            "turn_on" if on else "turn_off",
            entity_id=entries["controller_switch_smartlife_" + key].entity_id,
        )

    async def select(key, option):
        await call(
            "select",
            "select_option",
            entity_id=entries["controller_select_smartlife_" + key].entity_id,
            option=option,
        )

    await coord.async_execute_controller_command(
        lambda current: current.async_refresh_diagnostics()
    )
    assert coord.controller_state[state.VERSION] == "1.2.3 / 4.5.6"
    assert coord.controller_state[state.PRESSURE["R", "C"]] == 1.5
    assert coord.controller_state[state.PRESSURE["L", "W"]] == 0.99
    assert coord.controller_state[state.CALIBRATION] is False
    for side in "C" if combined else "LR":
        name = app.SIDES[side]
        for zone in ("", *app.ZONES):
            key = name + "_" + (app.ZONES[zone] + "_" if zone else "") + "firmness"
            entity = entries["controller_number_smartlife_" + key]
            await call("number", "set_value", entity_id=entity.entity_id, value=8)
            command = f"<C{zone or 'T'}{side}8>".encode()
            assert command in _writes(client)
            assert coord.controller_state[state.FIRMNESS[side, zone]] == 8
            if cow or zone:
                await press(key + "_save")
                assert f"<U{zone or 'M'}{side}8>".encode() in _writes(client)
                before = len(_writes(client))
                await call(
                    "button", "press", entity_id=entries["smartlife_" + key + "_recall"].entity_id
                )
                assert _writes(client)[before:].count(command) == (2 if zone else 1)
        await switch(name + "_relaxation", True)
        assert coord.controller_state[state.RELAX[side]] == "activating"
        await switch(name + "_relaxation", False)
        assert coord.controller_state[state.RELAX[side]] == "completed"
        await select(name + "_minutes", "20")
        assert bed.duration[side] == "20"
        if cow:
            await select(name + "_relief", "once")
            assert bed.relief[side] == "OT"
        else:
            await switch(name + "_relief", True)
            assert bed.relief[side] == "EN"

    if cow:
        await switch("fast", True)
        assert _writes(client)[-2:] == [b"<RXLSP>", b"<RXRSP>"]
        await switch("right_check", False)
        assert bed.check["R"] == "D"
        result = await act("turns")
        assert result["right"][0]["hours"] == list(range(24))
        assert result["left"][0]["total"] == 276
        with pytest.raises(ServiceValidationError):
            await act("day")
    else:
        await act("self_check", mattress_side="right", time="06:42")
        assert coord.controller_state[state.CHECK_TIME["R"]] == "06:42"
        for period in ("day", "month"):
            result = await act(period, date="2026-12-12")
            assert result["left"]["date"] == ("2026-12-12" if period == "day" else "2026-12-01")
            assert result["right"]["quality"] == 100
        assert len((await act("overview"))["week"]) == 3
        with pytest.raises(ServiceValidationError):
            await act("turns")

    await call(
        DOMAIN,
        "set_alarm",
        **target,
        enabled=True,
        time="07:05",
        weekdays=["monday"],
        mattress_side="both",
    )
    alarms = (await act("alarms"))["alarms"]
    assert len(alarms) == (2 if cow and not combined else 1)
    assert alarms[0]["weekdays"] == ["monday"]
    row = {"slot": 1, "mattress_side": alarms[0]["mattress_side"]}
    before = len(_writes(client))
    for action in ("delete", "edit", "stop_and_calibrate"):
        with pytest.raises(ServiceValidationError):
            await act(action, **row)
    with pytest.raises(ServiceValidationError):
        await call("button", "press", entity_id=entries["smartlife_calibrate"].entity_id)
    assert len(_writes(client)) == before
    await act("toggle", **row, enabled=False)
    assert sum(f.startswith(b"<AS") for f in _writes(client)[before:]) == (
        1 if cow and not combined else 2
    )
    await act("edit", **row, time="08:11", enabled=True, confirmed=True)
    before = len(_writes(client))
    await act("delete", **row, confirmed=True)
    assert sum(f.startswith(b"<AS") for f in _writes(client)[before:]) == (1 if cow else 2)
    assert "01" not in bed.alarms
    assert "08:11" not in str(coord.controller_state)
    if not cow:
        await call(DOMAIN, "set_alarm", **target, enabled=True, time="07:05", mattress_side="both")
        before = len(_writes(client))
        await act("edit", **row, keep_side="right", time="06:35", enabled=False, confirmed=True)
        assert [frame for frame in _writes(client)[before:] if frame.startswith(b"<AS")] == [
            b"<ASL010107050000000>",
            b"<ASR021006350000000>",
        ]
        assert (await act("alarms"))["alarms"] == [
            {
                "mattress_side": "right",
                "slots": [2],
                "enabled": False,
                "time": "06:35",
                "weekdays": [],
            }
        ]
    await act("scenario_level", mattress_side="right", level=5)
    await act("scenario_start", mattress_side="right")
    assert bed.status["R"] == "AC"
    assert coord.controller_state.get(state.RELAX["R"]) == (None if combined else "activating")
    await act("stop_scenario")
    assert bed.status["R"] == "CM"
    assert coord.controller_state.get(state.RELAX["R"]) == (None if combined else "finishing")
    await press("calibrate")
    assert coord.controller_state[state.CALIBRATION] is True
    if cow:
        await press("split" if combined else "combine")
        assert bed.combined != combined
        with pytest.raises(ServiceValidationError):
            await coord.async_execute_controller_command(
                lambda live: live.firmness("C" if combined else "R", "", 1)
            )
    else:
        # Recovery runs outside the polling query, after its command lock is free.
        disconnected = asyncio.Event()

        async def disconnect():
            client.is_connected = False
            disconnected.set()

        async def unsubscribe(char):
            await asyncio.sleep(0)

        client.disconnect.side_effect = disconnect
        client.stop_notify.side_effect = unsubscribe
        ctrl.link.failures = 6
        monkeypatch.setattr(SmartlifeController, "diagnostic_poll_interval", app.POLL_SECONDS)
        coord._refresh_diagnostic_polling_schedule()
        await asyncio.wait_for(disconnected.wait(), 1)
        client.disconnect.assert_awaited_once()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_stale_callbacks_and_partial_lists_cannot_authorize_alarm_writes():
    client = _client(Mattress(True, False))
    coord = Mock(
        spec=AdjustableBedCoordinator,
        client=client,
        address=ADDRESS,
        connection_generation=1,
        cancel_command=asyncio.Event(),
    )
    ctrl = SmartlifeController(coord, app.COW)
    await ctrl.start_notify()
    char, notify = client.start_notify.await_args.args
    notify(char, bytearray(b"<ARS><ARL01107051111100>"))
    with pytest.raises(ServiceValidationError):
        await ctrl.change_alarm("delete", 1, "L", None, None, ())
    assert not _writes(client)
    coord.connection_generation += 1
    notify(char, bytearray(b"<ARE><RRRAC>"))
    with pytest.raises(BedNotConnectedError):
        await ctrl.sync_clock()
    assert not _writes(client)
    await ctrl.stop_notify()


async def test_private_fragments_never_enter_support_data(hass, caplog):
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    payload = b"<DGL026121500010203>"
    with caplog.at_level("DEBUG"):
        runner._raw_notify_callback(app.CHANNEL, payload)
        await asyncio.gather(*runner._background_tasks)
    assert [r.data_hex for r in runner._notifications] == [REDACTED]
    assert payload.hex() not in caplog.text
    for redact in (redact_data, redact_bundle):
        assert redact({"registration": CODE})["registration"] == REDACTED
        assert (
            redact({"smartlife_right_hip_pressure": 1.47})["smartlife_right_hip_pressure"]
            == "<float>"
        )


@pytest.mark.parametrize("cow", [False, True])
async def test_manual_setup_preserves_registration_route_only(
    hass, monkeypatch, enable_custom_integrations, cow
):
    from homeassistant.config_entries import SOURCE_USER
    from homeassistant.data_entry_flow import FlowResultType

    from tests.test_okin_family_flow import finish_check

    client = _client(Mattress(cow, False))
    code = CODE if cow else "abc" + CODE[3:]
    info = SimpleNamespace(
        address=ADDRESS,
        device=client,
        name=client.name,
        service_uuids=[app.SERVICE],
        manufacturer_data={},
    )
    monkeypatch.setattr(config_flow, "get_discovered_service_info", lambda *a, **kw: [])
    monkeypatch.setattr(
        config_flow.AdjustableBedConfigFlow, "_verification_possible", lambda self: False
    )
    monkeypatch.setattr(
        "custom_components.adjustable_bed.async_setup_entry", AsyncMock(return_value=True)
    )
    manager = hass.config_entries.flow
    result = await manager.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow_id = result["flow_id"]
    await manager.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
    result = await manager.async_configure(flow_id, {CONF_BED_TYPE: "KingKoil Smartlife"})
    assert result["step_id"] == "manual_entry"
    result = await manager.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "finish_settings"
    result = await manager.async_configure(flow_id, {CONF_NAME: "Mattress"})
    assert result["step_id"] == "smartlife_register"
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    monkeypatch.setattr(config_flow.bluetooth, "async_last_service_info", lambda *a, **kw: info)
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, client))
    )
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    establish = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    result = await manager.async_configure(flow_id, {"registration": code, "confirm": True})
    result = await finish_check(hass, result)
    assert result["step_id"] == "verify_connection"
    establish.assert_awaited_once()
    assert establish.await_args.kwargs["use_services_cache"] is False
    result = await manager.async_configure(flow_id, {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PRODUCT_TYPE] == ("cow" if cow else "standard")
    assert code not in str(result["data"])


async def test_replacing_relaxation_skips_delayed_query():
    client = _client(Mattress(False, False))
    cancel = asyncio.Event()
    coord = Mock(
        spec=AdjustableBedCoordinator,
        client=client,
        address=ADDRESS,
        connection_generation=1,
        cancel_command=cancel,
    )
    controller = SmartlifeController(coord, app.STANDARD)
    await controller.start_notify()
    started = asyncio.Event()

    def publish(*updates):
        if state.RELAX["L"]("activating") in updates:
            started.set()

    coord.handle_controller_state_updates.side_effect = publish
    async with asyncio.timeout(1):
        task = asyncio.create_task(controller.relaxation("L", True))
        await started.wait()
        assert not task.done()
        cancel.set()
        await task
    assert _writes(client) == [b"<RXLG0>", b"<RXLST>"]
    await controller.stop_notify()


async def test_missing_alarm_end_does_not_block_readings_or_allow_deletion(monkeypatch):
    bed = Mattress(False, False)
    client = _client(bed)
    write = bed.write
    monkeypatch.setattr(
        bed, "write", lambda frame: "<ARS><ARL01107051111100>" if frame == "<AG>" else write(frame)
    )
    for key in ("ALARM_TIMEOUT", "SETTLE_SECONDS", "REFRESH_DELAY"):
        monkeypatch.setattr(app, key, 0)
    coord = Mock(
        spec=AdjustableBedCoordinator,
        client=client,
        address=ADDRESS,
        connection_generation=1,
        cancel_command=asyncio.Event(),
    )
    ctrl = SmartlifeController(coord, app.STANDARD)
    await ctrl.start_notify()
    await ctrl.async_refresh_diagnostics()
    assert ctrl.link.alarms is None
    assert {b"<PDL>", b"<RXRG0>", b"<CTL0>", b"<ING0>"} <= set(_writes(client))
    with pytest.raises(BedCommandTimedOutError):
        await ctrl.change_alarm("delete", 1, "L", None, None, ())
    assert not any(frame.startswith(b"<AS") for frame in _writes(client))
    await ctrl.stop_notify()


def test_combined_mode_is_optional_but_activity_is_enabled():
    flags = {spec.state_key: spec.entity_registry_enabled_default for spec in state.flags(app.COW)}
    assert not flags.pop(state.MODE)
    assert flags and all(flags.values())


@pytest.mark.parametrize("action", ["edit", "toggle"])
async def test_alarm_changes_check_both_sides_before_writing(action, monkeypatch):
    bed = Mattress(False, False)
    # A merged, disabled pair. Only its second side would collide when enabled.
    bed.alarms.update(
        {"01": "<ARL01007051000000>", "02": "<ARR02007051000000>", "03": "<ARR03107051000000>"}
    )
    client = _client(bed)
    coord = Mock(
        spec=AdjustableBedCoordinator,
        client=client,
        address=ADDRESS,
        connection_generation=1,
        cancel_command=asyncio.Event(),
    )
    monkeypatch.setattr(app, "ALARM_DELAY", 0)
    ctrl = SmartlifeController(coord, app.STANDARD)
    await ctrl.start_notify()
    with pytest.raises(ServiceValidationError):
        await ctrl.change_alarm(action, 1, "C", True, time(7, 5), (0,))
    assert _writes(client) == [b"<AG>"]
    # Even pre-existing identical slots must remain addressable.
    bed.alarms["04"] = "<ARR04107051000000>"
    assert [a["slots"] for a in (await ctrl.alarm_list())["alarms"]] == [[1, 2], [3], [4]]
    await ctrl.change_alarm("delete", 4, "R", None, None, ())
    assert set(bed.alarms) == {"01", "02", "03"}
    await ctrl.stop_notify()
