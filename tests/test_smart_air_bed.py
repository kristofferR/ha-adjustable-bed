"""Smart Air Bed setup, literal vectors, user actions and connection-scoped feedback."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds.smart_air_bed import controller as runtime
from custom_components.adjustable_bed.beds.smart_air_bed.link import resolve
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.codec import smart_air_bed as codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_SMART_AIR_BED as BED,
)
from custom_components.adjustable_bed.const import (
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_PRODUCT_TYPE,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profiles import smart_air_bed as app
from tests.hold_lease_wire import virtual_clock
from tests.smart_air_bed_vectors import LAYOUTS, TX
from tests.state_helpers import state_writer
from tests.test_tsi_rfp import Table

ADDRESS = "AA:BB:CC:DD:EE:FF"
W = "write-without-response"
N = "notify"
STOP = b"C>STOPN\n"
MODELS = {prefix: channels for names, channels in LAYOUTS for prefix in names.split()}


@pytest.mark.parametrize("name,args,expected", TX)
def test_active_literals(name, args, expected):
    encode = {
        "status": lambda: codec.STATUS_QUERY,
        "scale": lambda: codec.SCALE_QUERY,
        "stop": lambda channel: codec.STOP,
        "fill": codec.pump,
        "fast": lambda ch: codec.pump(ch, fast=True),
        "deflate": lambda ch: codec.pump(ch, deflate=True),
        "recall": lambda side: codec.recall(side, whole=False),
        "recall_side": lambda side: codec.recall(side, whole=True),
        "save": codec.save,
        "pressure": codec.pressure,
    }
    assert encode[name](*args) == expected


def test_fixed_pairs_and_exact_read_tags():
    for field in ("+F", "0F"):
        assert codec.parse(f"RET>DPRC>{field}00640001ff") == codec.Scale(15, 0, 100, 0, 5)
    for field in (" 1", "1 ", "01", "-1"):
        assert codec.parse(f" RBD>dPrC> 3C{field}640001ff ") == codec.Scale(
            60, int(field), 100, 0, 5
        )
    for field in ("  ", "+ ", "１1", "😀", "X1"):
        assert codec.parse(f"RET>DPRC>3C{field}640001ff") is None
    for line in (
        "RET> ERROR>x",
        "RET>ERROR >x",
        "RET> DPRC>NONE",
        "ret>error>x",
        "RBD>DPRC >NONE",
        "RET>DPRC",
        "RET>DPRC>3C01640001X1",
    ):
        assert codec.parse(line) is None
    assert codec.parse(" RET>error>x ") == codec.parse("RBD>ERROR") == "error"
    assert codec.parse(" RBD>dPrC>  nOnE  ") == codec.parse("RET>DPRC>002000010000") == "disabled"
    assert codec.parse("RET>DPRC>280A32050200") == codec.Scale(40, 10, 50, 5, 10)
    cfg = codec.Scale(60, 0, 100, 0, 5)
    assert [cfg.display(i) for i in (-1, 20, 32, 61)] == [0, 30, 50, 100]
    assert [cfg.target(cfg.display(i)) for i in (32, 20)] == [30, 18]


def test_status_variants_and_stream_boundaries():
    raw = bytes(range(40)).hex()
    for head, width in (("RET", 2), ("RBD", 4)):
        for tag, offset in (("SP", 3), ("SP3", 4)):
            line = f"{head}>{tag}>" + raw[: 2 * (offset + 2 * width)]
            assert codec.parse(line) == codec.Status(
                tuple(range(offset, offset + width)),
                tuple(range(offset + width, offset + 2 * width)),
                0,
                1,
            )
            assert codec.parse(line[:-1]) is None
    assert codec.parse("RBD>SP2>" + raw[:54]) == codec.Status((3, 4, 5, 6), (7, 8, 9, 10), 0, 0)
    assert codec.parse("RBD>SP2>" + raw[:52]) is None
    for length in (16, 20):
        assert codec.parse("RET>SP2>" + raw[:length]) == codec.Status((3,), (4,), 0, 0, True)
    for length in (32, 34, 50, 54, 56, 63, 64, 80):
        offset = 3 if 50 <= length <= 54 else 4
        assert codec.parse("RET>SP2>" + raw[:length]) == codec.Status(
            (offset, offset + 1), (offset + 2, offset + 3), 0, 0
        )
    for length in (0, 15, 21, 30, 31, 35, 49, 55):
        assert codec.parse("RET>SP2>" + raw[:length]) is None
    stream = codec.Stream()
    assert not list(stream.feed(b"RET>SP>020800"))
    assert not list(stream.feed(b"R>SP\n14281E32\nS01020304\n"))
    assert not list(stream.feed(b"A" * 4100 + b"\r\n\xff\nRET>SP>0509"))
    assert list(stream.feed(b"0014281E32\r\nRBD>ERROR\r")) == [
        codec.Status((20, 40), (30, 50), 5, 9),
        "error",
    ]


def test_discovery_and_scale_have_independent_longest_prefix_rules():
    strong = set()
    for strength, expected in ((-60, False), (-59, True), (-80, True), (-81, False)):
        assert app.visible(ADDRESS, " 2608BS ", strength, strong=strong) is expected
    assert app.visible(ADDRESS, "2608BS", -90, saved=ADDRESS.lower())
    assert not app.visible("BB", "2816", -40, saved=ADDRESS)
    assert not app.visible(ADDRESS, "renamed", -20, saved=ADDRESS)
    assert not app.visible(ADDRESS, "izone", -20)
    assert app.visible(ADDRESS, "2816", -40, age=5)
    assert not app.visible(ADDRESS, "2816", -40, age=5.001)
    groups = {
        "260630": (40, 30, 0, 1),
        "2608100B 2618A100B 2618BD100B 2816100B": (60, 100, 0, 5),
        "2608BL 2618BD505 2618BL505": (66, 50, 5, 1),
        "2618A20 2618BS40 2618BS20": (40, 20, 0, 1),
        "FAP 2618BD50": (66, 50, 0, 1),
        "iZONE 2ZONE 7105 6ZONE": (40, 100, 0, 1),
        "2312": (60, 60, 0, 1),
    }
    for keys, (hi, end, start, step) in groups.items():
        for key in keys.split():
            assert app.fallback(key.swapcase() + "-01") == codec.Scale(hi, 0, end, start, step)
            assert app.receiver_key(key + "-01") == key


def _service(uuid, *props, offset=1):
    return SimpleNamespace(
        uuid=uuid,
        characteristics=[
            SimpleNamespace(
                uuid=f"0000ffe{handle}-0000-1000-8000-00805f9b34fb",
                handle=handle,
                properties=properties,
                descriptors=[],
            )
            for handle, properties in enumerate(props, offset)
        ],
    )


def _client(name="2608BS-01"):
    return SimpleNamespace(
        name=name,
        address=ADDRESS,
        is_connected=True,
        services=Table([_service("0000ffe0-0000-1000-8000-00805f9b34fb", (W,), (N,))]),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
        disconnect=AsyncMock(),
    )


def test_gatt_discovery_order_and_required_property_bits():
    client = _client()
    table = client.services
    table[:] = [_service("abcd", (W,), (N,)), _service("1234ffe0", (W, N), offset=3)]
    link = resolve(client, ADDRESS.lower())
    assert link.writer is link.reader and link.reader.handle == 3
    table.append(_service("abcd49535343-0000", (W, N), offset=4))
    assert resolve(client, ADDRESS).reader.handle == 4
    table.append(_service("ffe0", ("write",), ("indicate",), (W,), (N,), offset=5))
    link = resolve(client, ADDRESS)
    assert (link.writer.handle, link.reader.handle) == (7, 8)
    for rows in (((W,), ("indicate",)), (("write",), (N,)), (("read",),)):
        table[:] = [_service("ffe0", *rows)]
        with pytest.raises(BedNotConnectedError):
            resolve(client, ADDRESS)
    table[:] = [_service("abcd", (W, N))]
    with pytest.raises(BedNotConnectedError):
        resolve(client, ADDRESS)


def _notify(client, data):
    char, callback = client.start_notify.await_args.args
    callback(char, bytearray(data))


def _frames(client):
    assert all(c.kwargs["response"] is False for c in client.write_gatt_char.await_args_list)
    return [c.args[1] for c in client.write_gatt_char.await_args_list]


async def _connected(hass, prefix="2608BS", data=None):
    client = _client(prefix + "-01")
    state = {}
    coordinator = SimpleNamespace(
        hass=hass,
        name="Test pump",
        entry=SimpleNamespace(data=data or {CONF_PRODUCT_TYPE: prefix}, options={}),
        client=client,
        address=ADDRESS,
        connection_generation=1,
        cancel_command=asyncio.Event(),
        handle_controller_state_updates=state_writer(state),
        controller_state=state,
        record_command_trace=Mock(),
        stop_epoch=0,
    )
    ctrl = await create_controller(coordinator, BED, None, client, device_name=client.name)
    assert isinstance(ctrl, runtime.SmartAirBedController)
    await ctrl.start_notify()
    return client, coordinator, ctrl


def _buttons(ctrl):
    return {b.key.removeprefix("smart_air_"): b for b in ctrl.controller_button_specs}


async def _select(ctrl, key, value):
    spec = next(s for s in ctrl.controller_select_specs if s.key == f"smart_air_{key}")
    await spec.select_fn(ctrl, value)


@pytest.mark.parametrize("prefix,channels", MODELS.items())
async def test_every_prefix_through_setup_and_every_side_and_zone(hass, prefix, channels):
    info = SimpleNamespace(
        name=f" {prefix}-01 ",
        device=SimpleNamespace(name=f" {prefix}-01 "),
        address=ADDRESS,
        rssi=-55,
        service_uuids=[],
        manufacturer_data={},
        service_data={},
        connectable=True,
    )
    result = detect_new_bed(info)
    assert BED in (result.bed_type, *(result.ambiguous_types or ()))
    assert config_flow._confident_auto_detect(result) != BED
    info.rssi = -60
    weak = detect_new_bed(info)
    assert BED not in (weak.bed_type, *(weak.ambiguous_types or ()))
    assert standalone_only_app(BED) == "Smart Air Bed"
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._discovery_info = info
    flow._manual_data = {CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED}
    form = await flow.async_step_profile_questions()
    schema = form.get("data_schema")
    assert schema and schema({}) == {CONF_PRODUCT_TYPE: prefix}
    flow._async_finish_family_route = AsyncMock()
    await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: prefix})
    assert flow._manual_data["disable_angle_sensing"] and not flow._manual_data["has_massage"]
    client, coordinator, ctrl = await _connected(hass, prefix, flow._manual_data)
    buttons = _buttons(ctrl)
    assert buttons["firm"].hold.start_delay_ms == buttons["deflate"].hold.start_delay_ms == 500
    assert buttons["save"].enforce_confirmation and buttons["save"].hold is None
    assert ctrl.layout.channels == channels
    with virtual_clock():
        _notify(client, b"RET>DPRC>3C00640001ff\nRBD>SP>00000014281E3201020304\r")
        for side, mapping in enumerate(channels):
            if len(channels) == 2:
                await _select(ctrl, "side", ("left", "right")[side])
            for zone, ch in enumerate(mapping):
                if len(mapping) > 1:
                    await _select(ctrl, "zone", f"zone_{zone + 1}")
                assert coordinator.controller_state[runtime.ACTUAL] == (30, 65, 50, 80)[ch]
                client.write_gatt_char.reset_mock()
                for key in ("firm", "deflate", "auto"):
                    await buttons[key].press_fn(ctrl)
                await ctrl.controller_number_specs[0].set_fn(ctrl, 25)
                await ctrl.stop_all()
                assert _frames(client) == [
                    f"C>FILL>{ch}\n".encode(),
                    f"C>EXCAPE>{ch}\n".encode(),
                    f"C>FASTFILL>{ch}\n".encode(),
                    f"C>SETP>{ch}>15\n".encode(),
                    STOP,
                ]
            client.write_gatt_char.reset_mock()
            await buttons["recall"].press_fn(ctrl)
            await buttons["save"].confirmed_press_fn(ctrl)
            selector = str(side) if len(mapping) == 1 else f"C{side}"
            assert _frames(client) == [
                f"C>MEMORY>{selector}\n".encode(),
                *(f"C>MEM_S>{ch}\n".encode() for ch in sorted(set(mapping))),
            ]


async def test_probe_refuses_mismatches_before_writing_and_pins_model(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {"source": "user"}
    client = _client("2618BD505-private")
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH, rssi=-40)
    monkeypatch.setattr(
        config_flow, "async_gate_connection", lambda *a, evidence=evidence, **kw: (evidence, client)
    )
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    for prefix in ("2618", "2618B", None):
        check = await flow._probe_capabilities(ADDRESS, "auto", BED, smart_zone_model=prefix)
        assert not check.connected and check.smart_zone_bed_error == "smart_air_bed_receiver"
    connect.assert_not_awaited()
    check = await flow._probe_capabilities(ADDRESS, "auto", BED, smart_zone_model="2618BD")
    assert check.connected and check.smart_air_key == "2618BD505"
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client, coordinator, ctrl = await _connected(hass, "2618BD")
    coordinator.entry.data[CONF_BLE_DEVICE_NAME] = check.smart_air_key
    restored = await create_controller(coordinator, BED, None, client, device_name="renamed")
    assert restored.scale == codec.Scale(66, 0, 50, 5, 1)
    with pytest.raises(BedNotConnectedError):
        await create_controller(coordinator, BED, None, client, device_name="2618BS")
    client.address = "00:BB:CC:DD:EE:FF"
    with pytest.raises(BedNotConnectedError):
        await create_controller(coordinator, BED, None, client, device_name="2618BD")
    with pytest.raises(BedNotConnectedError):
        resolve(client, ADDRESS)


async def test_merge_memory_redirect_and_selection_guards(hass):
    client, coordinator, ctrl = await _connected(hass)
    buttons = _buttons(ctrl)
    active = b"RET>SP>02080014281E32\n"
    idle = b"RET>SP>00000014281E32\n"
    with virtual_clock():
        _notify(client, active)
        assert ctrl.persisted_app_state["zone"] == 1
        await _select(ctrl, "zone", "zone_1")
        assert _frames(client) == [STOP]
        assert coordinator.controller_state[runtime.ZONE] == "zone_2"
        _notify(client, idle)
        await buttons["firm"].press_fn(ctrl)
        assert _frames(client) == [STOP, b"C>FILL>1\n"]
        _notify(client, b"RET>SP>02000014281E32\n")
        await _select(ctrl, "zone", "zone_1")
        assert coordinator.controller_state[runtime.MEMORY] == 30
        await ctrl.controller_number_specs[0].set_fn(ctrl, 40)
        _notify(client, b"RBD>SP>00000027281E3201020304\n")
        assert coordinator.controller_state[runtime.LEVEL] == 40
        _notify(client, b"RET>SP>04000027270908\n")
        assert coordinator.controller_state[runtime.LEVEL] == 39
        assert ctrl.feedback.pressures == [39, 39, 30, 50]
        _notify(client, b"RET>SP2>0000000C29000000\nRET>SP2>0000000A2A000000\n")
        assert ctrl.feedback.pressures == [12, 10, 30, 50] and ctrl.feedback.memory == [
            41,
            42,
            3,
            4,
        ]
        assert coordinator.controller_state[runtime.ACTIVITY] == "idle"
        _notify(client, active)
        await buttons["firm"].press_fn(ctrl)
        assert _frames(client)[-1] == STOP


async def test_dual_alias_and_detail_versus_overview(hass):
    client, coordinator, ctrl = await _connected(hass, "2816")
    with virtual_clock():
        await _select(ctrl, "side", "right")
        await _select(ctrl, "zone", "zone_3")
        _notify(client, b"RBD>SP>09080014281E3201020304\n")
        assert ctrl.feedback.zone == 2
        _notify(client, b"RBD>SP>04080014281E3201020304\nRET>SP>00000014281E32\n")
        assert ctrl.feedback.zone == 0 and coordinator.controller_state[runtime.ACTUAL] == 30
        await _buttons(ctrl)["firm"].press_fn(ctrl)
        assert _frames(client) == [b"C>FILL>2\n"]
        _notify(client, b"RET>SP>02080014281E32\n")
        await _select(ctrl, "zone", "zone_2")
        await ctrl.controller_number_specs[0].set_fn(ctrl, 5)
        assert _frames(client) == [b"C>FILL>2\n"]
        await _select(ctrl, "side", "right")
        await _select(ctrl, "side", "left")
        assert _frames(client) == [b"C>FILL>2\n", STOP, STOP]
        assert ctrl.feedback.side == 1


async def test_fast_fill_requires_exact_error_and_uninterrupted_owner(hass):
    client, coordinator, ctrl = await _connected(hass)
    pending = []
    coordinator.hass = SimpleNamespace(async_create_task=pending.append)

    async def execute(fn, **kwargs):
        if kwargs["admit_if"]():
            await fn(ctrl)

    coordinator.async_execute_controller_command = execute
    with virtual_clock():
        auto = _buttons(ctrl)["auto"]
        await auto.press_fn(ctrl)
        _notify(client, b"RET> ERROR>x\n")
        assert not pending
        await ctrl.async_refresh_diagnostics()
        _notify(client, b"RBD>ERROR\n")
        assert not pending
        await auto.press_fn(ctrl)
        _notify(client, b"RET>SP>02080014281E32\rRET>error>x\nRBD>ERROR\n")
        assert len(pending) == 1
        await pending.pop()
        _notify(client, b"RET>SP>00000014281E32\n")
        await auto.press_fn(ctrl)
        assert _frames(client) == [
            b"C>FASTFILL>0\n",
            b"R>SP\n",
            b"C>FASTFILL>0\n",
            b"C>FILL>1\n",
            b"C>FILL>1\n",
        ]
        saved = ctrl.persisted_app_state
        assert saved["slow_fill"] is True and saved["zone"] == 1
        client, coordinator, ctrl = await _connected(hass)
        ctrl.restore_persisted_app_state(saved)
        await _buttons(ctrl)["auto"].press_fn(ctrl)
        assert _frames(client) == [b"C>FILL>1\n"]


async def test_admitted_stop_or_reconnect_invalidates_deferred_fallback(hass):
    client, coordinator, ctrl = await _connected(hass)
    pending = []
    coordinator.hass = SimpleNamespace(async_create_task=pending.append)

    async def execute(fn, **kwargs):
        await fn(ctrl)

    coordinator.async_execute_controller_command = execute
    await _buttons(ctrl)["auto"].press_fn(ctrl)
    _notify(client, b"RBD>ERROR\n")
    coordinator.stop_epoch += 1
    await pending.pop()
    assert _frames(client) == [b"C>FASTFILL>0\n"]
    coordinator.connection_generation += 1
    _notify(client, b"RET>SP>02080014281E32\n")
    assert ctrl.feedback.zone == 0
    with pytest.raises(BedNotConnectedError):
        await ctrl.stop_all()


async def test_retry_cancel_save_and_hold_release_timing(hass):
    client, coordinator, ctrl = await _connected(hass, "2808")
    times = []
    with virtual_clock() as clock:

        def record(_char, frame, *, response):
            times.append(round(clock.time() * 1000))
            if frame == b"R>DPRC\n":
                _notify(client, b"RET>DPRC>3C01640001X1\n")
            if frame == b"C>MEM_S>1\n":
                coordinator.cancel_command.set()

        client.write_gatt_char.side_effect = record
        await ctrl.async_on_connect(SimpleNamespace(async_start_notify=ctrl.start_notify))
        await _buttons(ctrl)["save"].confirmed_press_fn(ctrl)
        assert _frames(client) == [
            b"R>DPRC\n",
            b"R>SP\n",
            b"R>DPRC\n",
            b"C>MEM_S>0\n",
            b"C>MEM_S>1\n",
        ]
        assert times == [0, 300, 600, 900, 1250]
        coordinator.cancel_command.clear()
        await ctrl.hold_control("deflate", 1300)
        assert _frames(client)[-4:] == [b"C>EXCAPE>0\n", b"R>SP\n", b"R>SP\n", STOP]
        assert times[-3:] == [times[-4] + delta for delta in (500, 1000, 1300)]
        await ctrl.stop_notify()
        await ctrl.async_prepare_disconnect(client)
        assert _frames(client)[-1] == STOP and round(clock.time() * 1000) == times[-1] + 200


async def test_invalid_pressure_and_hold_arguments_never_write(hass):
    client, _, ctrl = await _connected(hass)
    _notify(client, b"RET>DPRC>3C00640001ff\n")
    number = ctrl.controller_number_specs[0]
    for value in (-1, 101, True, 1.5, 6, float("nan"), float("inf")):
        with pytest.raises(ServiceValidationError):
            await number.set_fn(ctrl, value)
    for duration in (True, -1, 0, 1.5, 10001):
        with pytest.raises(ServiceValidationError):
            await ctrl.hold_control("firm", duration)
    with pytest.raises(ServiceValidationError):
        await _select(ctrl, "zone", "zone_3")
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("lost", (False, True))
async def test_cancelled_hold_settles_only_on_the_starting_link(hass, lost):
    client, coordinator, ctrl = await _connected(hass)
    submitted = asyncio.Event()
    client.write_gatt_char.side_effect = lambda *a, **kw: submitted.set()
    task = asyncio.create_task(ctrl.hold_control("firm", 10000))
    async with asyncio.timeout(2):
        await submitted.wait()
        if lost:
            coordinator.connection_generation += 1
            coordinator.client = _client()
            ctrl.on_disconnect()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert _frames(client) == ([b"C>FILL>0\n"] if lost else [b"C>FILL>0\n", STOP])
    if lost:
        coordinator.client.write_gatt_char.assert_not_awaited()


async def test_home_assistant_selection_scale_confirmation_and_release(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    monkeypatch,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    mock_config_entry_data,
):
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.const import DOMAIN
    from custom_components.adjustable_bed.runtime_data import entry_runtime

    for key in ("SPACING", "SAVE_INTERVAL", "EXIT_DELAY"):
        monkeypatch.setattr(app, key, 0)
    client = _client("2816B-01")
    moving = asyncio.Event()

    def sent(_char, data, *, response):
        if data == b"R>DPRC\n":
            _notify(client, b"RET>DPRC>NONE\n")
        if data == b"C>FILL>3\n":
            moving.set()

    client.write_gatt_char.side_effect = sent
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    mock_async_ble_device_from_address.return_value.name = client.name
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Smart Air Bed",
        unique_id=ADDRESS,
        version=config_flow.AdjustableBedConfigFlow.VERSION,
        minor_version=config_flow.AdjustableBedConfigFlow.MINOR_VERSION,
        data={
            **mock_config_entry_data,
            CONF_ADDRESS: ADDRESS,
            CONF_BED_TYPE: BED,
            CONF_PRODUCT_TYPE: "2816B",
            CONF_BLE_DEVICE_NAME: "2816B",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert coordinator.client is client
    entries = {
        item.unique_id.removeprefix(f"{ADDRESS}_").removeprefix(f"controller_{item.domain}_"): item
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }

    async def call(service, key, **data):
        item = entries[key]
        domain = DOMAIN if service == "press_confirmed" else item.domain
        await hass.services.async_call(
            domain, service, {"entity_id": item.entity_id, **data}, blocking=True
        )

    def state(key):
        return hass.states.get(entries["smart_air_" + key].entity_id)

    await call("select_option", "smart_air_side", option="right")
    await call("select_option", "smart_air_zone", option="zone_2")
    _notify(client, b"RET>DPRC>3C00640501ff\nRBD>SP>0000000000001e0000003c\n")
    await hass.async_block_till_done()
    attrs = state("level").attributes
    assert (attrs["min"], attrs["max"], attrs["step"]) == (5, 100, 5)
    assert state("memory").state == "100" and state("pressure").state == "50"
    await call("set_value", "smart_air_level", value=100)
    assert _frames(client)[-1] == b"C>SETP>3>60\n"
    assert float(state("level").state) == 100 and state("pressure").state == "50"
    with pytest.raises(ServiceValidationError):
        await call("press", "smart_air_save")
    assert not any(b"MEM_S" in frame for frame in _frames(client))
    await call("press_confirmed", "smart_air_save", confirmed=True)
    assert _frames(client)[-2:] == [b"C>MEM_S>2\n", b"C>MEM_S>3\n"]
    assert state("firm").attributes["held_control"] == "firm"
    hold = asyncio.create_task(
        hass.services.async_call(
            DOMAIN,
            "hold_control",
            {"device_id": entries["smart_air_firm"].device_id, "control": "firm", "duration": 2},
            blocking=True,
        )
    )
    async with asyncio.timeout(3):
        await moving.wait()
        await call("press", "stop")
        await hold
    assert _frames(client).count(STOP) == 1
    assert state("firm").attributes["press_latches"] is True
    assert state("firm").attributes["hold_lease_mode"] == "latched"
    assert "release_held_control" not in entries
    moving.clear()
    lease = {
        "device_id": entries["smart_air_firm"].device_id,
        "hold_owner": "card",
        "hold_generation": 1,
    }
    held = asyncio.create_task(
        hass.services.async_call(
            DOMAIN,
            "hold_control",
            {**lease, "control": "firm", "duration": 0.75},
            blocking=True,
        )
    )
    async with asyncio.timeout(3):
        await moving.wait()
        await hass.services.async_call(DOMAIN, "stop_all", lease, blocking=True)
        await held
    assert _frames(client).count(STOP) == 2
    await call("press", "smart_air_auto")
    await hass.services.async_call(
        DOMAIN, "stop_all", {**lease, "hold_cancelled": True}, blocking=True
    )
    assert _frames(client)[-1] == b"C>FASTFILL>3\n"

    # Simulate feedback received while a service call waits for the command lane.
    async def execute_after_update(command, **kwargs):
        _notify(client, _reply)
        await command(coordinator.controller)

    with monkeypatch.context() as patch:
        patch.setattr(coordinator, "async_execute_controller_command", execute_after_update)
        for _reply in (
            b"RBD>SP>0408000000001e0000003c\nRBD>SP>0000000000001e0000003c\n",
            b"RET>DPRC>2800640001ff\n",
        ):
            with pytest.raises(ServiceValidationError):
                await call("set_value", "smart_air_level", value=75)
    assert [f for f in _frames(client) if b"SETP" in f] == [b"C>SETP>3>60\n"]
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _frames(client)[-1] == STOP and _frames(client).count(STOP) == 3


async def test_watchdog_counts_nonempty_input_and_rechecks_the_link(hass):
    with virtual_clock() as clock:
        client, coordinator, ctrl = await _connected(hass)
        recovery = []
        coordinator.hass = SimpleNamespace(async_create_task=recovery.append)
        coordinator.async_recover_unresponsive_session = lambda current: current
        for instant in (4, 8):
            clock.advance_to(instant)
            await ctrl.async_refresh_diagnostics()
        assert not recovery
        _notify(client, b"fragment")
        clock.advance_to(16)
        await ctrl.async_refresh_diagnostics()
        assert not recovery
        clock.advance_to(20)
        await ctrl.async_refresh_diagnostics()
        still_silent = recovery.pop()
        assert still_silent()
        _notify(client, b"\r\n")
        assert not still_silent()


async def test_platform_name_and_signal_gate_cannot_be_bypassed(hass, monkeypatch):
    from homeassistant.data_entry_flow import FlowResultType

    from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult

    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {"source": "user"}
    client = _client("2608BS")
    info = SimpleNamespace(
        name="2608BS",
        address=ADDRESS,
        device=SimpleNamespace(name=None),
        service_uuids=[],
        manufacturer_data={},
        service_data={},
        connectable=True,
        rssi=-45,
        time=app.monotonic(),
    )
    assert detect_new_bed(info).bed_type != BED
    info.device.name = "2608BS"
    info.time -= 6
    assert detect_new_bed(info).bed_type != BED
    info.time = app.monotonic()
    flow._select_discovery(info)
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    for rssi in (-80, -81, -65):
        evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH, rssi=rssi, age_seconds=1)
        monkeypatch.setattr(
            config_flow,
            "async_gate_connection",
            lambda *a, evidence=evidence, **kw: (evidence, client),
        )
        result = await flow._probe_capabilities(ADDRESS, "auto", BED, smart_zone_model="2608BS")
        assert result.connected == (rssi == -80)
    connect.assert_awaited_once()
    flow._pending_entry = {CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED, CONF_PRODUCT_TYPE: "2608BS"}
    flow.async_begin_operation()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED, payload=result
    )
    create = AsyncMock()
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)
    assert (await flow.async_step_verify_connection({"action": "finish"}))[
        "type"
    ] == FlowResultType.FORM
    create.assert_not_awaited()


def test_weak_platform_name_cannot_confirm_shared_service_or_hide_app_choices():
    info = SimpleNamespace(
        name=ADDRESS,
        address=ADDRESS,
        device=SimpleNamespace(name="2312"),
        rssi=-65,
        service_uuids=["0000ffe0-0000-1000-8000-00805f9b34fb"],
        manufacturer_data={},
        service_data={},
        connectable=True,
    )
    assert detect_new_bed(info).bed_type is None
    info.rssi = -55
    match = detect_new_bed(info)
    assert match.bed_type == BED
    assert {"octo", "solace", "motosleep", "instant_comfort", "cosyworld"} <= set(
        match.ambiguous_types
    )
    info.name = "2312"
    named = detect_new_bed(info)
    assert named.bed_type == "octo" and BED in named.ambiguous_types
    flow = config_flow.AdjustableBedConfigFlow()
    flow._discovered_devices = {ADDRESS: info}
    note = flow._get_octo_split_setup_note(
        address="AA:BB:CC:DD:EE:11", name="2312", bed_type="octo"
    )
    assert note and "1 other Octo device" in note

    info.name = info.device.name = "2ZONE"
    match = detect_new_bed(info)
    assert match.bed_type == "smart_zone_bed" and BED in match.ambiguous_types


async def test_probe_waits_for_a_recent_strong_packet_before_connecting(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {"source": "user"}
    client = _client()
    observations = iter(((6, -50), (1, -65), (1, -55)))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)

    def seen(*args, max_age, **kwargs):
        age, rssi = next(observations)
        assert max_age == 5
        status = FreshnessStatus.STALE if age > max_age else FreshnessStatus.FRESH
        return AdvertisementEvidence(status, age_seconds=age, rssi=rssi), client

    async def wait(*args, gate, **kwargs):
        for expected in (FreshnessStatus.STALE, FreshnessStatus.RSSI_INVALID):
            packet, device = gate()
            assert packet.status == expected and device is None
        connect.assert_not_awaited()
        return gate()

    monkeypatch.setattr(config_flow, "async_gate_connection", seen)
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", wait)
    result = await flow._probe_capabilities(
        ADDRESS, "auto", BED, smart_zone_model="2608BS", wait_progress=Mock()
    )
    assert result.connected and result.rssi == -55
    connect.assert_awaited_once()


async def test_pressure_grid_snaps_from_zero_when_minimum_is_between_steps(hass):
    client, _, ctrl = await _connected(hass)
    _notify(client, b"RET>DPRC>3C0064030100\n")
    number = ctrl.controller_number_specs[0]
    assert (number.native_min_value, number.native_max_value, number.native_step) == (3, 100, 1)
    with virtual_clock():
        for level in range(3, 101):
            await number.set_fn(ctrl, level)
            snapped = max(3, level // 5 * 5)
            raw = ((snapped - 3) * 60 + 96) // 97
            assert _frames(client)[-1] == f"C>SETP>0>{raw}\n".encode()
