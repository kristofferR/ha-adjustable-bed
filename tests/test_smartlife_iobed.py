"""iOBED: endpoint choice, registration, live controls, sleep figures and privacy."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds.smartlife import state
from custom_components.adjustable_bed.beds.smartlife.iobed import IobedController
from custom_components.adjustable_bed.beds.smartlife.link import endpoints
from custom_components.adjustable_bed.beds.smartlife.sleep_day import watch_sleep_day
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.const import (
    BED_TYPE_SMARTLIFE,
    CONF_BED_TYPE,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import smartlife as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_data
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts import wire_inputs
from scripts.wire_beds._smartlife_iobed import DUAL, SINGLE, SPARE_WRITER, IobedMattress
from scripts.wire_snapshot import FakeServices

ADDRESS = "AA:BB:CC:DD:EE:FF"
CODE = "IOB3{}AAA1970512345"


def layout(single: bool = False) -> dict:
    return wire_inputs.case(f"smartlife:iobed:{'single' if single else 'dual'}")[1]


def iobed_client(bed: IobedMattress, gatt: dict | None = None):
    client = SimpleNamespace(
        address=ADDRESS,
        name=f"iOBED-{'c' if bed.single else 'a'}-12345",
        is_connected=True,
        services=FakeServices(gatt or layout(bed.single)),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        disconnect=AsyncMock(),
        read_gatt_char=AsyncMock(return_value=b""),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)

    async def subscribe(char, callback, **_kwargs):
        bed.respond("subscribe", char.uuid, b"", 0, lambda *_: None)
        client.notify = lambda _uuid, data: callback(char, bytearray(data))

    async def write(char, payload, *, response):
        assert response == ("write-without-response" not in char.properties)
        bed.respond("write", char.uuid, bytes(payload), 0, client.notify)

    client.start_notify.side_effect = subscribe
    client.write_gatt_char = AsyncMock(side_effect=write)
    return client


def writes(client):
    """The frames, once each: a split module gets every frame on both writers."""
    sent = [(c.args[0].uuid, c.args[1]) for c in client.write_gatt_char.await_args_list]
    first = [data for uuid, data in sent if uuid != SPARE_WRITER]
    copies = [data for uuid, data in sent if uuid == SPARE_WRITER]
    assert copies in ([], first)
    return first


def test_endpoints_repeat_the_apps_choice():
    client = iobed_client(IobedMattress(False))
    # Discovery lists a standard service and an update service first. The app
    # skips the one and sorts the other after the mattress.
    chosen = endpoints(client, ADDRESS, app.IOBED)
    assert [c.uuid for c in chosen.writers] == [DUAL[1][1], SPARE_WRITER]
    assert [c.uuid for c in chosen.readers] == [DUAL[1][0]]
    single = endpoints(iobed_client(IobedMattress(True)), ADDRESS, app.IOBED)
    assert [c.uuid for c in (*single.writers, *single.readers)] == [*SINGLE[1]]
    with pytest.raises(BedNotConnectedError):
        endpoints(client, "AA:BB:CC:DD:EE:00", app.IOBED)


def _table(*services, **extra):
    chars = {uuid: [f"{i:08x}-1111-4111-8111-111111111111"] for i, uuid in enumerate(services)}
    return {
        "services": chars,
        "properties": {"*": ["read", "write", "notify"]},
        "descriptors": {c: [app.CCCD] for group in chars.values() for c in group},
        **extra,
    }


def _short(value):
    return f"0000{value:04x}-0000-1000-8000-00805f9b34fb"


@pytest.mark.parametrize(
    ("gatt", "service"),
    [
        # Every range Qt can name ends exactly where the app starts looking.
        (_table(_short(0x1800), _short(0x180B), _short(0xFFE0)), _short(0x180B)),
        (_table(_short(0x1815), _short(0x1814)), _short(0x1815)),
        (_table(_short(0x1817), _short(0x1816)), _short(0x1817)),
        (_table(_short(0x1820), _short(0x181F)), _short(0x1820)),
        # Qt sorts by variant before any field.
        (
            _table("11111111-0000-4000-8000-000000000001", "ffffffff-0000-4000-0000-000000000001"),
            "ffffffff-0000-4000-0000-000000000001",
        ),
        (
            _table("ffffffff-0000-4000-8000-000000000001", "11111111-0000-4000-8000-000000000001"),
            "11111111-0000-4000-8000-000000000001",
        ),
        # Nothing qualifies: named, no descriptor, no writer, or no way to reply.
        (_table(_short(0x1812), _short(0x180A)), None),
        (_table(_short(0xFFE0), descriptors={}), None),
        (_table(_short(0xFFE0), properties={"*": ["notify"]}), None),
        (_table(_short(0xFFE0), properties={"*": ["read", "write"]}), None),
    ],
)
def test_service_selection_boundaries(gatt, service):
    client = iobed_client(IobedMattress(True), gatt)
    if service is None:
        with pytest.raises(BedNotConnectedError):
            endpoints(client, ADDRESS, app.IOBED)
        return
    (char,) = endpoints(client, ADDRESS, app.IOBED).writers
    assert char.uuid == gatt["services"][service][0]


def test_repeated_service_is_refused():
    client = iobed_client(IobedMattress(True))
    services = list(client.services)
    client.services = Mock(
        __iter__=lambda _self: iter([*services, services[-1]]),
        get_characteristic=client.services.get_characteristic,
    )
    with pytest.raises(BedNotConnectedError):
        endpoints(client, ADDRESS, app.IOBED)


@pytest.mark.parametrize(
    ("code", "name", "profile"),
    [
        (CODE.format("A"), "IOBED-a-12345", "iobed_dual"),
        (CODE.format("C"), "A-c-12345", "iobed_single"),
        (CODE.format("c"), "C-12345", "iobed_dual"),
        # The product type and the dash belong to the name, unlike iOBED Remote.
        (CODE.format("A"), "IOBED-B-12345", None),
        (CODE.format("A"), "IOBED-A12345", None),
        (CODE.format("A"), "12345", None),
        (CODE.format("A") + " ", "IOBED-A-12345", None),
    ],
)
def test_registration_matches_seven_characters(code, name, profile):
    found = app.registration(code, name, app.IOBED)
    assert (found.key if found else None) == profile


@pytest.mark.parametrize("single", [True, False])
async def test_live_controls(
    hass,
    monkeypatch,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    mock_config_entry_data,
    single,
):
    for k in ("IOBED_POLL", "IOBED_STEP", "IOBED_RELIEF"):
        monkeypatch.setattr(app, k, 0)
    monkeypatch.setattr(IobedController, "diagnostic_poll_interval", None)
    bed = IobedMattress(single)
    client = iobed_client(bed)
    mock_async_ble_device_from_address.return_value.name = client.name
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="iOBED",
        unique_id=ADDRESS,
        version=config_flow.AdjustableBedConfigFlow.VERSION,
        minor_version=config_flow.AdjustableBedConfigFlow.MINOR_VERSION,
        data={
            **mock_config_entry_data,
            CONF_ADDRESS: ADDRESS,
            CONF_BED_TYPE: BED_TYPE_SMARTLIFE,
            CONF_PROTOCOL_VARIANT: app.IOBED,
            CONF_PRODUCT_TYPE: "iobed_single" if single else "iobed_dual",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = entry_runtime(hass, entry.entry_id)
    assert isinstance(coord, AdjustableBedCoordinator)
    ctrl = coord.controller
    assert isinstance(ctrl, IobedController)
    entries = {
        item.unique_id.removeprefix(ADDRESS + "_"): item
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    start = writes(client)
    assert start[:4] == [b"<VG>", b"<RXLG0>", b"<CTL0>", b"<ING0>"]
    assert start[4].startswith(b"<ST") and start[5:] == [b"<QGL>", b"<AG>"]

    async def poll():
        before = len(writes(client))
        await coord.async_execute_controller_command(lambda c: c.async_refresh_diagnostics())
        return writes(client)[before:]

    # The first poll fills in the other sleeper and the settings, the next ones the status.
    settings = [
        *(f"<LG{s}>".encode() for s in ctrl.profile.sides),
        b"<BRL>",
        b"<BRR>",
        *(f"<RT{s}G0>".encode() for s in ctrl.profile.sides),
        *(f"<QG{s}>".encode() for s in ctrl.profile.sides),
    ]
    assert await poll() == [*([] if single else [b"<RXRG0>", b"<CTR0>", b"<ING0>"]), *settings]
    assert await poll() == [b"<RXLG0>", b"<CTL0>", b"<ING0>"]

    async def call(domain, service, **data):
        return await hass.services.async_call(
            domain, service, data, blocking=True, return_response=service == "smartlife_command"
        )

    target = {"device_id": entries["smartlife_calibrate"].device_id}

    async def act(action, **data):
        return await call(DOMAIN, "smartlife_command", **target, action=action, **data)

    async def switch(key, on):
        entity = entries["controller_switch_smartlife_" + key].entity_id
        await call("switch", "turn_on" if on else "turn_off", entity_id=entity)

    def shown(key):
        return hass.states.get(entries["smartlife_" + key].entity_id)

    assert coord.controller_state[state.VERSION] == "1.2.3"
    assert ("smartlife_right_sleep_score" in entries) == (not single)
    score = shown("left_sleep_score")
    assert score.state == "80" and score.attributes["smartlife_left_sleep_rating"] == "good"
    assert score.attributes["unit_of_measurement"] == "%"
    assert [shown("left_" + k).state for k in ("deep_sleep", "light_sleep", "tossing")] == [
        "60",
        "30",
        "10",
    ]
    if not single:
        assert shown("right_sleep_score").state == "55"
        assert coord.controller_state[state.SLEEP_RATING["R"]] == "poor"
    assert set(redact_data(dict(coord.controller_state)).values()).isdisjoint({80, 60, "good"})

    for side in ctrl.profile.sides:
        name = app.SIDES[side]
        number = entries[f"controller_number_smartlife_{name}_firmness"].entity_id
        await call("number", "set_value", entity_id=number, value=8)
        # One frame. Its reply says the mattress is adjusting, which blocks the next one.
        assert writes(client)[-1] == f"<CT{side}8>".encode()
        assert coord.controller_state[state.FIRMNESS[side, ""]] == 8
        assert coord.controller_state[state.WORKING[side]] is True
        before = len(writes(client))
        with pytest.raises(ServiceValidationError):
            await call("number", "set_value", entity_id=number, value=2)
        with pytest.raises(ServiceValidationError):
            await switch(name + "_relaxation", True)
        assert len(writes(client)) == before
        await poll()
        await poll()
        assert coord.controller_state[state.WORKING[side]] is False
        await switch(name + "_relaxation", True)
        assert coord.controller_state[state.RELAX[side]] == "activating"
        with pytest.raises(ServiceValidationError):
            await call("number", "set_value", entity_id=number, value=2)
        await switch(name + "_relaxation", False)
        assert writes(client)[-3:] == [f"<RX{side}{op}>".encode() for op in ("ST", "ED", "G0")]
        assert coord.controller_state[state.RELAX[side]] == "finishing"
        await poll()
        assert coord.controller_state[state.RELAX[side]] == "completed"
        await call(
            "select",
            "select_option",
            entity_id=entries[f"controller_select_smartlife_{name}_minutes"].entity_id,
            option="30",
        )
        assert writes(client)[-2:] == [f"<RT{side}30>".encode(), f"<RT{side}G0>".encode()]
        assert coord.controller_state[state.DURATION[side]] == "30"
        for on in (side == "L", side != "L"):
            await switch(name + "_relief", on)
            assert writes(client)[-1] == f"<BP{side}{'EN' if on else 'DS'}>".encode()
        await act("self_check", mattress_side=name, time="02:43")
        assert writes(client)[-1] == f"<LS{side}EN0243>".encode()
        assert coord.controller_state[state.CHECK_TIME[side]] == "02:43"
        await call(
            DOMAIN,
            "set_alarm",
            **target,
            enabled=True,
            mattress_side=name,
            time="07:05",
            weekdays=["monday", "sunday"],
        )
        slot = "LR".index(side) + 1
        assert writes(client)[-2:] == [f"<AS{side}{slot:02}1107051000001>".encode(), b"<AG>"]
        row = {"slot": slot, "mattress_side": name}
        await act("toggle", **row, enabled=False)
        assert writes(client)[-1] == f"<AS{side}{slot:02}1007051000001>".encode()
        with pytest.raises(ServiceValidationError):
            await act("delete", **row)
        assert await act("status", mattress_side=name) == {}
    if single:
        with pytest.raises(ServiceValidationError):
            await act("status", mattress_side="right")
    assert "07:05" not in str(coord.controller_state)
    slot = 1 if single else 2
    await act("delete", slot=slot, mattress_side="left" if single else "right", confirmed=True)
    assert writes(client)[-2:] == [f"<ASL{slot:02}0001010001000>".encode(), b"<AG>"]

    # Older nights are in the vendor's web service. The mattress commands are unused.
    before = len(writes(client))
    for action in ("day", "month", "year", "overview", "turns", "save_firmness"):
        with pytest.raises(ServiceValidationError):
            await act(action, mattress_side="left")
    # The reset empties the mattress, so it needs confirmation and blocks other controls.
    with pytest.raises(ServiceValidationError):
        await call("button", "press", entity_id=entries["smartlife_calibrate"].entity_id)
    assert len(writes(client)) == before
    await call(
        DOMAIN,
        "press_confirmed",
        entity_id=entries["smartlife_calibrate"].entity_id,
        confirmed=True,
    )
    assert writes(client)[before:] == [b"<INST>"]
    assert coord.controller_state[state.CALIBRATION] is True
    left = entries["controller_number_smartlife_left_firmness"].entity_id
    with pytest.raises(ServiceValidationError):
        await call("number", "set_value", entity_id=left, value=2)
    await poll()
    await poll()
    assert coord.controller_state[state.CALIBRATION] is False

    # Sleep is read again after an hour. Zeros or a negative score mean no data.
    for nothing in ("-1,0,0,0", "0,0,0,0", "59,0,0,0"):
        bed.today["L"] = nothing
        assert b"<QGL>" not in await poll()
        monkeypatch.setattr(ctrl, "_sleep_due", 0)
        assert b"<QGL>" in await poll()
        assert shown("left_sleep_score").state == "unknown"
        assert shown("left_tossing").state == "unknown"
        assert shown("left_sleep_score").attributes["smartlife_left_sleep_rating"] is None
        bed.today["L"] = "60,0,0,0"
        monkeypatch.setattr(ctrl, "_sleep_due", 0)
        await poll()
        assert shown("left_sleep_score").state == "60"
    assert not any(f.startswith((b"<W", b"<CS", b"<DC", b"<DG")) for f in writes(client))

    # The figures stay after a disconnect, but not past the day they describe.
    await coord.async_disconnect()
    midnight = dt_util.start_of_local_day(dt_util.now() + timedelta(days=1))
    async_fire_time_changed(hass, midnight - timedelta(seconds=30))
    await hass.async_block_till_done()
    assert shown("left_sleep_score").state == "60"
    async_fire_time_changed(hass, midnight + timedelta(seconds=1))
    await hass.async_block_till_done()
    assert shown("left_sleep_score").state == "unknown"
    assert coord.controller_state[state.FIRMNESS["L", ""]] == 8
    assert (state.SLEEP_RATING["R"] in coord.controller_state) == (not single)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_interrupted_first_poll_starts_over_and_keeps_the_selection(monkeypatch):
    for k in ("IOBED_POLL", "IOBED_STEP", "IOBED_RELIEF"):
        monkeypatch.setattr(app, k, 0)
    client = iobed_client(IobedMattress(False))
    coord = Mock(
        spec=AdjustableBedCoordinator,
        client=client,
        address=ADDRESS,
        connection_generation=1,
        cancel_command=asyncio.Event(),
        controller_state={},
    )
    ctrl = IobedController(coord, app.MOBILE[app.IOBED, False])
    await ctrl.start_notify()
    write = client.write_gatt_char.side_effect
    interrupted = asyncio.Event()

    async def stop_at_the_right_side(char, payload, *, response):
        await write(char, payload, response=response)
        if payload == b"<CTR0>" and char.uuid == SPARE_WRITER:
            interrupted.set()
            await asyncio.sleep(0)

    client.write_gatt_char.side_effect = stop_at_the_right_side
    async with asyncio.timeout(1), asyncio.TaskGroup() as tasks:
        first = tasks.create_task(ctrl.async_refresh_diagnostics())
        await interrupted.wait()
        first.cancel()
    assert not ctrl.link.settings_read and ctrl.mobile.selected == "L"
    before = len(writes(client))
    await ctrl.async_refresh_diagnostics()
    assert writes(client)[before:][:4] == [b"<RXRG0>", b"<CTR0>", b"<ING0>", b"<LGL>"]
    assert ctrl.link.settings_read
    await ctrl.stop_notify()


async def test_sleep_day_ends_when_the_clocks_skip_midnight(hass, freezer):
    """In Santiago, 4 September 2027 goes from 23:59:59 straight to 01:00 the next day."""
    await hass.config.async_set_time_zone("America/Santiago")
    freezer.move_to("2027-09-05T03:30:00+00:00")
    coord = Mock(controller_state={state.SLEEP_RATING["L"]: "good"})
    entry = Mock(data={CONF_PROTOCOL_VARIANT: app.IOBED})
    watch_sleep_day(hass, entry, coord)
    for moment, cleared in (("03:59:59", False), ("04:00:01", True)):
        freezer.move_to(f"2027-09-05T{moment}+00:00")
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert coord.handle_controller_state_updates.called is cleared
    entry.async_on_unload.call_args.args[0]()  # Unloading stops the timer.


@pytest.mark.parametrize("configured", [True, False])
async def test_captures_never_hold_private_text(hass, caplog, configured):
    """No UUID identifies the channel, so a raw-address capture goes by the text."""
    coord = (
        Mock(
            bed_type=BED_TYPE_SMARTLIFE,
            entry=SimpleNamespace(data={CONF_PROTOCOL_VARIANT: app.IOBED}),
        )
        if configured
        else None
    )
    runner = BLEDiagnosticRunner(hass, ADDRESS, coordinator=coord)
    chunks = (b"<CPL51>", b"<Q", b"RL80,10,30,60>", b"<ARL011073", b"01111111>")
    with caplog.at_level("DEBUG"):
        for chunk in chunks:
            await runner._handle_notification(DUAL[1][0], chunk)
    seen = [n.data_hex for n in runner._notifications]
    assert seen == [
        *([REDACTED] * 2 if configured else [c.hex() for c in chunks[:2]]),
        *[REDACTED] * 3,
    ]
    for chunk in chunks[2:]:
        assert chunk.hex() not in caplog.text
