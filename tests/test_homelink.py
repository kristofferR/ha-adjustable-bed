"""HomeLink public setup and controls, with a synthetic scanner and advertiser."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed.beds.homelink import bluez, setup, transport
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.diagnostics import async_get_config_entry_diagnostics
from custom_components.adjustable_bed.profiles import homelink as app
from scripts.wire_beds.homelink import Bed, command
from tests.hold_lease_wire import virtual_clock

MAC = "11:22:33:44:55:66"
SOURCE = "11:22:33:44:55:99"
OWNER = {app.SOURCE: SOURCE, "key_type": "key", "family": "10203040", "owned": True}
NEW = {**OWNER, app.DID: "010203040506"}


class Radio:
    def __init__(self) -> None:
        self.bed = Bed(17, bytes.fromhex("10203040"))
        self.frames: list[bytes] = []
        self.listener = None

    def listen(self, hass, listener, address):
        assert address == MAC
        self.listener = listener
        return lambda: setattr(self, "listener", None)

    async def send(self, value, seconds, cancel, *, on_register=None):
        if on_register is not None:
            on_register()
        self.frames.append(value)
        reply = self.bed.respond("advertise", "manufacturer:fff0", value, 0, lambda *_: None)
        assert self.listener is not None
        info = SimpleNamespace(
            address=MAC, source=SOURCE, name="", manufacturer_data={65520: reply}
        )
        self.listener(info)

    async def withdraw(self):
        pass

    def close(self):
        pass

    def commands(self):
        address = self.bed.high * 256 + self.bed.low
        return [
            action.hex()
            for frame in self.frames
            if (action := command(frame, self.bed.key, address))
        ]


@pytest.fixture
def radio(monkeypatch):
    radio = Radio()
    monkeypatch.setattr(setup, "adapters", lambda _: {SOURCE: "hci0"})
    monkeypatch.setattr(transport, "adapters", setup.adapters)
    bt = MagicMock(wraps=transport.bluetooth)
    bt.async_register_advertisement_callback = radio.listen
    monkeypatch.setattr(transport, "bluetooth", bt)
    monkeypatch.setattr(bluez, "Advertiser", lambda *_: radio)
    monkeypatch.setattr(setup.secrets, "choice", lambda options: 17)
    monkeypatch.setattr(app, "QUERY_FLUSH_S", 0)
    monkeypatch.setattr(app, "RELEASE_S", 0)
    monkeypatch.setattr(app, "CONTROL_WINDOW_S", 0)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.config_flow.get_discovered_service_info",
        lambda *_args, **_kw: [],
    )
    return radio


async def _form(hass):
    flows = hass.config_entries.flow
    form = await flows.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow = form["flow_id"]
    apps = await flows.async_configure(flow, {"address": "select_by_app"})
    label = next(row for row in apps["data_schema"].schema["bed_type"].rows() if "HomeLink" in row)
    await flows.async_configure(flow, {"bed_type": label})
    result = await flows.async_configure(flow, {"address": MAC})
    assert result["step_id"] == "homelink"
    return flow


@pytest.mark.parametrize("address", [17, 256, 273, 529])
async def test_public_controls(hass: HomeAssistant, enable_custom_integrations, radio, address):
    configure = hass.config_entries.flow.async_configure
    flow = await _form(hass)
    if address == 17:
        result = await configure(flow, NEW)
        assert result["step_id"] == "homelink_register"
        assert not radio.frames
        result = await configure(flow, {"register": True})
    else:
        radio.bed = Bed(address, bytes.fromhex("abcd01ef"))
        result = await configure(flow, {**OWNER, "family": "abcd01ef", app.ADDRESS: str(address)})
    assert result["type"] == FlowResultType.SHOW_PROGRESS
    await hass.async_block_till_done()
    result = await configure(flow)
    assert result["type"] == FlowResultType.CREATE_ENTRY, result
    entry = result["result"]
    await hass.async_block_till_done()
    assert entry.state == ConfigEntryState.LOADED
    assert entry.data[app.ADDRESS] == address
    assert "family" not in entry.data
    try:
        registry = er.async_get(hass)
        entities = er.async_entries_for_config_entry(registry, entry.entry_id)
        ids = {e.unique_id.removeprefix(MAC + "_"): e.entity_id for e in entities}
        readings = {
            "homelink_weight": "4660",
            "homelink_body_move": "1",
            "homelink_sleep_depth": "10",
            "homelink_sleep_state": "2",
            "homelink_apnea_count": "4",
            "homelink_error": "3",
            "homelink_on_bed": "1",
            "homelink_auto_drive": "1",
            "homelink_ota_version": "135",
        }
        for key in readings:
            registry.async_update_entity(ids[key], disabled_by=None)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        firmware = hass.states.get(ids["homelink_ota_version"])
        assert (
            firmware.attributes["firmware_type"] == 1 and firmware.attributes["update_status"] == 67
        )
        for key, expected in {
            **readings,
            "back_position": "45.0",
            "legs_position": "15.0",
            "heart_rate": "70",
            "breathing_rate": "80",
        }.items():
            assert hass.states.get(ids[key]).state == expected
        assert not {"connect", "disconnect", "ble_connection"}.intersection(ids)
        device = registry.async_get(ids["back"]).device_id
        diagnostics = str(await async_get_config_entry_diagnostics(hass, entry))
        assert entry.data[app.KEY] not in diagnostics and NEW[app.DID] not in diagnostics
        assert "'homelink_weight': 4660" not in diagnostics
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN, "generate_support_bundle", {"device_id": device}, blocking=True
            )
        with pytest.raises(ValueError):
            await setup.reserve(
                hass,
                "other",
                SOURCE,
                {**OWNER, "family": entry.data[app.KEY], app.ADDRESS: str(address)},
            )
        for axis in ("back", "legs", "both"):
            for action in ("open", "close"):
                await hass.services.async_call(
                    "cover", action + "_cover", {"entity_id": ids[axis]}, blocking=True
                )
        assert radio.commands() == [
            part
            for command in ("010100", "010101", "020100", "020101", "010100020100", "010101020101")
            for part in (command, "030100", "030100")
        ]
        with virtual_clock():
            await hass.services.async_call(
                DOMAIN,
                "hold_control",
                {"device_id": device, "duration": 1, "control": "both_up"},
                blocking=True,
            )
        assert radio.commands()[-3:] == ["010100020100", "030100", "030100"]
        for button in ("preset_flat", "preset_reading", "stop"):
            await hass.services.async_call(
                "button", "press", {"entity_id": ids[button]}, blocking=True
            )
        assert radio.commands()[-3:] == ["040100050100", "04013c05010a", "030100"]
        await hass.services.async_call(
            DOMAIN,
            "set_positions",
            {
                "device_id": device,
                "positions": [{"motor": "back", "position": 15}, {"motor": "legs", "position": 40}],
            },
            blocking=True,
        )
        assert radio.commands()[-1] == "04010f050128"
        await hass.services.async_call(
            "number", "set_value", {"entity_id": ids["back_position"], "value": 25}, blocking=True
        )
        assert radio.commands()[-1] == "040119050128"
        if address == 17:
            await _save_and_recall(hass, entry, radio, registry)
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
    assert radio.listener is None


async def _save_and_recall(hass, entry, radio, registry):
    options = hass.config_entries.options

    async def edit(**values):
        init = await options.async_init(entry.entry_id)
        result = await options.async_configure(init["flow_id"], values)
        assert result["type"] == FlowResultType.CREATE_ENTRY, result
        await hass.async_block_till_done()

    await edit(scene="new", name="Nap")
    (identity,) = entry.options[app.SCENES]
    saved = entry.options[app.SCENES][identity]
    await edit(scene=identity, name="Rest")
    (scene,) = [
        e
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.unique_id.endswith(identity)
    ]
    assert scene.original_name == "Rest"
    await hass.services.async_call("button", "press", {"entity_id": scene.entity_id}, blocking=True)
    assert radio.commands()[-1] == f"0401{saved['back']:02x}0501{saved['legs']:02x}"
    radio.bed.angles = [21, 32]
    await edit(scene=identity, name="New", capture=True, confirm=True)
    assert list(entry.options[app.SCENES]) == [identity]
    radio.bed.angles = [5, 10]
    await hass.services.async_call("button", "press", {"entity_id": scene.entity_id}, blocking=True)
    assert radio.commands()[-1] == "040115050120"
    await edit(scene=identity, delete=True, confirm=True)
    assert not entry.options[app.SCENES]
    assert hass.states.get(scene.entity_id) is None


async def test_registration_counts_only_allocatable_addresses(hass, monkeypatch):
    monkeypatch.setattr(setup, "adapters", lambda _: {SOURCE: "hci0"})
    used = ",".join(map(str, [*range(1, 254), 273]))
    request = await setup.reserve(hass, "flow", MAC, {**NEW, "used_addresses": used})
    assert request.target.address == 254
    setup.release(hass, "flow")
    with pytest.raises(ValueError):
        await setup.reserve(hass, "flow", MAC, {**NEW, "used_addresses": used + ",254"})


async def test_confirmation_and_ownership(hass, enable_custom_integrations, radio):
    configure = hass.config_entries.flow.async_configure
    flow = await _form(hass)
    for wrong in ({"owned": False}, {"family": "XYZ"}, {app.ADDRESS: "17"}):
        result = await configure(flow, {**NEW, **wrong})
        assert result["errors"]["base"] == "homelink_invalid"
    result = await configure(flow, NEW)
    assert result["step_id"] == "homelink_register"
    for other in (NEW, {**OWNER, app.ADDRESS: "17"}):
        with pytest.raises(ValueError):
            await setup.reserve(hass, "other", SOURCE, other)
    result = await configure(flow, {"register": False})
    assert result["type"] == FlowResultType.ABORT
    assert not radio.frames
    flow = await _form(hass)
    await configure(flow, {**NEW, app.DID: "112233445566"})
    await configure(flow, {"register": True})
    await hass.async_block_till_done()
    result = await configure(flow)
    assert result["reason"] == "homelink_failed"
    assert len(radio.frames) == 1 and not radio.bed.paired
    assert radio.listener is None


def test_pending_detection_and_privacy():
    from custom_components.adjustable_bed.detection import detect_bed_type
    from custom_components.adjustable_bed.diagnostic_payloads import format_mapping_payloads
    from custom_components.adjustable_bed.redaction import redact_bundle
    from tests.test_homelink_vectors import PENDING

    info = MagicMock()
    info.name = "Electric bed"
    info.address = MAC
    info.device.name = info.name
    info.service_uuids = []
    info.service_data = {}
    info.manufacturer_data = {65520: PENDING}
    assert detect_bed_type(info) == "homelink"
    assert not format_mapping_payloads(info.manufacturer_data)
    info.name = "xl08-abc"
    assert detect_bed_type(info) != "homelink"
    info.name = "Electric bed"
    info.manufacturer_data = {65520: PENDING[:10] + b"\0\0" + PENDING[12:]}
    assert detect_bed_type(info) != "homelink"
    sample = dict.fromkeys(
        (
            app.KEY,
            app.DID,
            app.SCENES,
            "homelink_weight",
            "homelink_sleep_state",
            "homelink_on_bed",
            "heart_rate",
            "homelink_apnea_count",
            "homelink_body_move",
            "homelink_sleep_depth",
            "breathing_rate",
        ),
        "sensitive",
    )
    assert "sensitive" not in str(redact_bundle(sample))


@pytest.fixture
def mock_bus(monkeypatch):
    from unittest.mock import AsyncMock

    bus = MagicMock()
    bus.connect = AsyncMock()
    adapter = SimpleNamespace(value=SOURCE)

    def reply(message):
        assert message.path == "/org/bluez/hci1"
        body = (
            [{"Address": adapter, "Powered": SimpleNamespace(value=True)}]
            if message.member == "GetAll"
            else []
        )
        return SimpleNamespace(message_type=bluez.MessageType.METHOD_RETURN, body=body)

    bus.call = AsyncMock(side_effect=reply)
    monkeypatch.setattr(bluez, "MessageBus", lambda **_: bus)
    return bus, adapter


async def test_adapter_is_bound_and_replaced(mock_bus):
    bus, adapter = mock_bus
    advertiser = bluez.Advertiser("hci1", SOURCE)
    value = bytes(range(24))
    await advertiser.send(value, 3, None)
    _, ad = bus.export.call_args.args
    assert ad.Type == "peripheral" and ad.Timeout == 3 and ad.ManufacturerData[65520].value == value
    adapter.value = MAC
    with pytest.raises(ConnectionError):
        await advertiser.send(value, 3, None)
    assert [call.args[0].member for call in bus.call.await_args_list] == [
        "GetAll",
        "RegisterAdvertisement",
        "UnregisterAdvertisement",
        "GetAll",
    ]
    assert bus.disconnect.call_count == 2


@pytest.mark.parametrize("interrupt", ["UnregisterAdvertisement", "GetAll", "RegisterAdvertisement"])
async def test_cancellation_revokes_inflight_advertisement(mock_bus, interrupt):
    import asyncio

    bus, _ = mock_bus
    advertiser = bluez.Advertiser("hci1", SOURCE)
    await advertiser.send(bytes(24), 3, None)
    cancel, entered = asyncio.Event(), asyncio.Event()
    respond = bus.call.side_effect

    async def block(message):
        if message.member == interrupt:
            entered.set()
            await asyncio.Event().wait()
        return respond(message)

    bus.call.side_effect = block
    with virtual_clock() as clock:
        start = clock.now
        task = asyncio.create_task(advertiser.send(bytes(24), 3, cancel))
        await entered.wait()
        cancel.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert clock.now == start
        assert bus.disconnect.call_count == (1 if interrupt == "UnregisterAdvertisement" else 2)


async def test_previous_manufacturer_samples_are_private(hass, monkeypatch):
    from unittest.mock import AsyncMock

    from custom_components.adjustable_bed.discovery_log import DiscoveryLog

    log = DiscoveryLog(hass)
    records = [{"address": MAC, "manufacturer_data": {"0xFFF0": "private", "0x0001": "other"}}]
    monkeypatch.setattr(log._store, "async_load", AsyncMock(return_value={"entries": records}))
    assert (await log.async_all())[0]["manufacturer_data"] == {"0x0001": "other"}


async def test_scan_rejects_foreign_replies_and_expiry(hass, radio, monkeypatch):
    from custom_components.adjustable_bed.beds.homelink.controller import HomeLinkController
    from custom_components.adjustable_bed.errors import BedNotConnectedError
    from tests.homelink_vectors import STATES

    monkeypatch.setattr(app, "POLL_INTERVAL_S", 0)
    monkeypatch.setattr(app, "QUERY_WINDOW_S", 0)
    target = app.Target(MAC, SOURCE, 17, radio.bed.key)
    session = transport.Session(target)
    await session.open(hass)
    statuses = [bytes.fromhex(row[0]) for row in STATES]

    def emit(value, address=MAC, source=SOURCE, name=""):
        radio.listener(
            SimpleNamespace(
                address=address, source=source, name=name, manufacturer_data={65520: value}
            ),
        )

    async def wrong(value, seconds, cancel, *, on_register):
        on_register()
        emit(statuses[0], source=MAC)
        emit(statuses[0], address=SOURCE)
        emit(statuses[0], name="XL08abc")
        emit(statuses[1])

    monkeypatch.setattr(radio, "send", wrong)
    assert await session.query(setup=False) is None

    async def correct(value, seconds, cancel, *, on_register):
        on_register()
        emit(statuses[0])

    monkeypatch.setattr(radio, "send", correct)
    coordinator = MagicMock(hass=hass)
    controller = HomeLinkController(coordinator)
    controller.session = session
    await controller.read_positions()
    assert controller.latest and controller.latest.back == 45
    for _ in range(12):
        await controller.read_positions()
        assert controller.latest is not None
    await controller.read_positions()
    assert controller.latest is None
    coordinator.clear_position_feedback.assert_called_once_with(("back", "legs"))
    with pytest.raises(BedNotConnectedError):
        await controller.preset_flat()
    session.close()


@pytest.mark.parametrize("first_fails", [False, True])
async def test_cancelled_press_still_releases_twice(monkeypatch, radio, first_fails):
    import asyncio

    from custom_components.adjustable_bed.beds.homelink.controller import HomeLinkController
    from custom_components.adjustable_bed.codec.homelink import readings
    from tests.homelink_vectors import STATES

    coordinator = MagicMock(cancel_command=asyncio.Event())
    controller = HomeLinkController(coordinator)
    controller.latest = readings(bytes.fromhex(STATES[0][3]))
    controller.session = transport.Session(app.Target(MAC, SOURCE, 17, radio.bed.key), radio)
    started = asyncio.Event()
    times = []
    monkeypatch.setattr(app, "RELEASE_S", 0.2)

    async def send(value, seconds, cancel):
        assert not cancel.is_set()
        times.append(clock.now)
        radio.frames.append(value)
        if len(radio.frames) == 1:
            started.set()
            await asyncio.Event().wait()
        elif len(radio.frames) == 2:
            await asyncio.sleep(0.15)
            if first_fails:
                raise ConnectionError

    monkeypatch.setattr(radio, "send", send)
    with virtual_clock() as clock:
        start = clock.now
        task = asyncio.create_task(controller.hold_control("back_up", 1000))
        await started.wait()
        coordinator.cancel_command.set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert [t - start for t in times] == pytest.approx([0, 0.2, 0.4 if first_fails else 0.55])
    assert radio.commands() == ["010100", "030100", "030100"]


async def test_interrupted_registration_keeps_its_assignment(hass, radio, monkeypatch):
    import asyncio

    request = await setup.reserve(hass, "owner", MAC, NEW)
    submitted = radio.send

    async def interrupt(value, seconds, cancel):
        await submitted(value, seconds, cancel)
        if radio.bed.paired:
            raise asyncio.CancelledError

    monkeypatch.setattr(radio, "send", interrupt)
    with pytest.raises(asyncio.CancelledError):
        await setup.verify(hass, request, register=True)
    setup.release(hass, "owner")
    with pytest.raises(ValueError):
        await setup.reserve(hass, "other", SOURCE, {**OWNER, app.ADDRESS: "17"})
    with pytest.raises(ValueError):
        await setup.reserve(hass, "other", SOURCE, NEW)
    restored = await setup.reserve(hass, "owner", MAC, {**OWNER, app.ADDRESS: "17"})
    assert restored.target == request.target
    monkeypatch.setattr(radio, "send", submitted)
    assert (await setup.verify(hass, restored, register=False)).succeeded


@pytest.mark.parametrize(
    "message",
    [
        "PropertiesChanged {'ManufacturerData': <dbus_fast.signature.Variant ('a{qv}', {65520: b'private'})>}",
        "BluetoothServiceInfoBleak(manufacturer_data={65520: b'private'})",
        "manufacturer data {0xfff0: bytearray(b'private')}",
    ],
)
def test_log_capture_suppresses_manufacturer_value(message):
    from custom_components.adjustable_bed.support_logs import sanitize_log_message

    assert "private" not in sanitize_log_message(message)


async def test_shared_advertiser_keeps_release_through_unload(hass, monkeypatch, mock_bus):
    import asyncio

    bus, _ = mock_bus
    monkeypatch.setattr(transport, "bluetooth", MagicMock())
    monkeypatch.setattr(transport, "adapters", lambda _: {SOURCE: "hci1"})
    first = transport.Session(app.Target(MAC, SOURCE, 17, bytes(4)))
    sibling = transport.Session(app.Target("11:22:33:44:55:77", SOURCE, 18, bytes(4)))
    await first.open(hass)
    await sibling.open(hass)
    with virtual_clock():
        first.begin_hold()
        assert await sibling.query(setup=False) is None
        await first.control(app.STOP, asyncio.Event())
        first.close()
        assert await sibling.query(setup=False) is None
        bus.disconnect.assert_not_called()
        await asyncio.sleep(app.CONTROL_WINDOW_S + 0.01)
        bus.disconnect.assert_called_once()
        sibling.close()


async def test_capture_preemption_is_retryable(radio):
    import asyncio

    from custom_components.adjustable_bed.beds.homelink.controller import HomeLinkController

    controller = HomeLinkController(MagicMock())
    controller.session = transport.Session(app.Target(MAC, SOURCE, 17, radio.bed.key), radio)
    started = asyncio.Event()
    reply = asyncio.Event()

    async def send(value, seconds, cancel, *, on_register=None):
        if cancel is None:
            from tests.homelink_vectors import STATES

            assert on_register is not None
            on_register()
            started.set()
            await reply.wait()
            controller.session.receive(bytes.fromhex(STATES[0][0]))

    radio.send = send
    task = asyncio.create_task(controller.capture_angles())
    await started.wait()
    await controller.stop_all()
    assert await task is None
    started.clear()
    task = asyncio.create_task(controller.capture_angles())
    await started.wait()
    other = asyncio.create_task(controller.capture_angles())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    reply.set()
    sample = await other
    assert sample is not None and sample.back == 45
    controller.on_disconnect()


def test_scanner_must_already_be_active(hass, monkeypatch):
    mode = transport.bluetooth.BluetoothScanningMode
    local = SimpleNamespace(
        source=SOURCE,
        adapter="hci0",
        details=SimpleNamespace(scanner_type="usb"),
        requested_mode=mode.ACTIVE,
        current_mode=mode.ACTIVE,
    )
    monkeypatch.setattr(transport.bluetooth, "async_current_scanners", lambda _: [local])
    assert transport.adapters(hass) == {SOURCE: "hci0"}
    local.requested_mode = mode.AUTO
    assert not transport.adapters(hass)
    local.requested_mode = mode.ACTIVE
    local.current_mode = mode.PASSIVE
    assert not transport.adapters(hass)


async def test_shared_windows_protect_queries_and_competing_stops(hass, monkeypatch, mock_bus):
    import asyncio

    from custom_components.adjustable_bed.beds.homelink.controller import HomeLinkController

    bus, _ = mock_bus
    monkeypatch.setattr(transport, "bluetooth", MagicMock())
    monkeypatch.setattr(transport, "adapters", lambda _: {SOURCE: "hci1"})
    first = transport.Session(app.Target(MAC, SOURCE, 17, bytes(4)))
    sibling = transport.Session(app.Target("11:22:33:44:55:77", SOURCE, 18, bytes(4)))
    await first.open(hass)
    await sibling.open(hass)
    controller = HomeLinkController(MagicMock())
    controller.session = first
    timestamps = []
    with virtual_clock() as clock:
        bus.export.side_effect = lambda *_: timestamps.append(clock.now)
        await asyncio.gather(first.query(setup=False), sibling.query(setup=False))
        assert len(timestamps) == 4
        assert all(
            b - a >= app.QUERY_WINDOW_S - 1e-6
            for a, b in zip(timestamps, timestamps[1:], strict=False)
        )
        await first.control(app.STOP, asyncio.Event())
        await controller.read_positions()
        assert len(timestamps) == 5
        first.close()
        await sibling.control(app.STOP, asyncio.Event())
        assert timestamps[-1] - timestamps[-2] == pytest.approx(app.RELEASE_S)
        await asyncio.sleep(app.CONTROL_WINDOW_S + 0.01)
        sibling.close()


async def test_preset_survives_polls_but_stop_can_interrupt(hass, monkeypatch, mock_bus):
    import asyncio

    from custom_components.adjustable_bed.beds.homelink.controller import HomeLinkController
    from custom_components.adjustable_bed.errors import BedNotConnectedError

    bus, _ = mock_bus
    monkeypatch.setattr(transport, "bluetooth", MagicMock())
    monkeypatch.setattr(transport, "adapters", lambda _: {SOURCE: "hci1"})
    session = transport.Session(app.Target(MAC, SOURCE, 17, bytes(4)))
    sibling = transport.Session(app.Target("11:22:33:44:55:77", SOURCE, 18, bytes(4)))
    await session.open(hass)
    await sibling.open(hass)
    controller = HomeLinkController(MagicMock(cancel_command=asyncio.Event()))
    controller.session = session
    controller.latest = MagicMock()
    with virtual_clock() as clock:
        await controller.preset_reading()
        start = clock.now
        await controller.read_positions()
        assert await sibling.query(setup=False) is None
        with pytest.raises(BedNotConnectedError):
            session.begin_hold()
        with pytest.raises(BedNotConnectedError):
            await controller.preset_flat()
        assert bus.export.call_count == 1
        assert session.defer_poll
        await sibling.control(app.STOP, asyncio.Event())
        assert clock.now == start
        assert bus.export.call_count == 2
        assert [call.args[0].member for call in bus.call.await_args_list][-3:] == [
            "UnregisterAdvertisement", "GetAll", "RegisterAdvertisement"
        ]
        await asyncio.sleep(app.CONTROL_WINDOW_S + 0.01)
        assert not sibling.defer_poll
        await controller.preset_flat()
        assert bus.export.call_count == 3
        await session.control(app.STOP, asyncio.Event())
        assert bus.export.call_count == 4
        session.close()
        sibling.close()
        await asyncio.sleep(app.CONTROL_WINDOW_S + 0.01)
        assert not session.defer_poll


async def test_sibling_stop_preempts_poll_registration(hass, monkeypatch, mock_bus):
    import asyncio

    bus, _ = mock_bus
    monkeypatch.setattr(transport, "bluetooth", MagicMock())
    monkeypatch.setattr(transport, "adapters", lambda _: {SOURCE: "hci1"})
    first = transport.Session(app.Target(MAC, SOURCE, 17, bytes(4)))
    sibling = transport.Session(app.Target("11:22:33:44:55:77", SOURCE, 18, bytes(4)))
    await first.open(hass)
    await sibling.open(hass)
    entered = asyncio.Event()
    respond = bus.call.side_effect

    async def block_poll(message):
        if message.member == "RegisterAdvertisement":
            if not entered.is_set():
                entered.set()
                await asyncio.Event().wait()
            assert bus.disconnect.call_count == 1
        return respond(message)

    bus.call.side_effect = block_poll
    with virtual_clock() as clock:
        poll = asyncio.create_task(first.query(setup=False))
        await entered.wait()
        start = clock.now
        await sibling.control(app.STOP, asyncio.Event())
        assert clock.now == start
        assert await poll is None
        await asyncio.sleep(app.CONTROL_WINDOW_S + 0.01)
        first.close()
        sibling.close()


async def test_stop_overtakes_poll_already_queued_on_adapter(hass, monkeypatch, mock_bus):
    import asyncio

    bus, _ = mock_bus
    monkeypatch.setattr(transport, "bluetooth", MagicMock())
    monkeypatch.setattr(transport, "adapters", lambda _: {SOURCE: "hci1"})
    first = transport.Session(app.Target(MAC, SOURCE, 17, bytes(4)))
    sibling = transport.Session(app.Target("11:22:33:44:55:77", SOURCE, 18, bytes(4)))
    await first.open(hass)
    await sibling.open(hass)
    queued = asyncio.Event()

    class ObservedLock(asyncio.Lock):
        async def acquire(self):
            if self.locked():
                queued.set()
            return await super().acquire()

    first._slot.lock = ObservedLock()
    with virtual_clock():
        async with first._slot.lock:
            poll = asyncio.create_task(first.query(setup=False))
            await queued.wait()
            queued.clear()
            stop = asyncio.create_task(sibling.control(app.STOP, asyncio.Event()))
            await queued.wait()
        await stop
        assert await poll is None
        await asyncio.sleep(app.CONTROL_WINDOW_S + 0.01)
        first.close()
        sibling.close()
    assert bus.export.call_count == 1
    payload = bus.export.call_args.args[1].ManufacturerData[65520].value
    assert command(payload, bytes(4), 18) == app.STOP


@pytest.mark.parametrize(("setup_query", "attempt"), [(False, 1), (False, 2), (True, 3)])
async def test_reply_before_bluez_registration_is_stale(mock_bus, setup_query, attempt):
    bus, _ = mock_bus
    bed = Bed(17, bytes.fromhex("10203040"))
    advertiser = bluez.Advertiser("hci1", SOURCE)
    session = transport.Session(app.Target(MAC, SOURCE, 17, bed.key), advertiser)
    respond = bus.call.side_effect
    lookups = 0

    def reply(message):
        nonlocal lookups
        if message.member == "GetAll":
            lookups += 1
            if lookups == attempt:
                session.receive(bed._report())
        elif message.member == "RegisterAdvertisement" and lookups == attempt:
            bed.angles = [17, 24]
            session.receive(bed._report())
        return respond(message)

    bus.call.side_effect = reply
    with virtual_clock():
        result = await session.query(setup=setup_query)
        session.close()
    assert lookups == attempt
    assert result and result.data[11:13] == bytes([17, 24])


async def test_state_before_query_is_not_a_fresh_read(radio):
    import asyncio

    from tests.homelink_vectors import STATES

    session = transport.Session(app.Target(MAC, SOURCE, 17, radio.bed.key), radio)
    radio.bed.paired = True
    radio.bed.angles = [17, 24]
    radio.listener = session._receive
    task = asyncio.create_task(session.query(setup=False))
    await asyncio.sleep(0)
    session.receive(bytes.fromhex(STATES[0][0]))
    result = await task
    assert result and result.data[11:13] == bytes([17, 24])
    assert len(radio.frames) == 1


async def test_poll_queued_during_stop_registration():
    import asyncio

    started, registered = asyncio.Event(), asyncio.Event()
    sent = []

    async def send(value, seconds, cancel):
        sent.append(seconds)
        started.set()
        await registered.wait()

    session = transport.Session(app.Target(MAC, SOURCE, 17, bytes(4)), MagicMock(send=send))
    with virtual_clock():
        stop = asyncio.create_task(session.control(app.STOP, asyncio.Event()))
        await started.wait()
        poll = asyncio.create_task(session.query(setup=False))
        await asyncio.sleep(0)
        registered.set()
        await stop
        assert await poll is None
        assert sent == [app.CONTROL_WINDOW_S]
        session.close()
