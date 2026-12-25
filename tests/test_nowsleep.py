"""The Nowsleep family of remotes: what setup picks, every key, release and saves."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.nowsleep import NowsleepController
from custom_components.adjustable_bed.codec.okin_cb37 import parse_save_reply
from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import nowsleep as app
from custom_components.adjustable_bed.setup_questions import _nowsleep_seed
from scripts import wire_inputs, wire_store
from scripts.wire_snapshot import FakeServices
from tests import nowsleep_vectors as v
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import complete, form_fields, marker_default, options_of, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _PatchGate
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
NOWSLEEP, WHALE = const.BED_TYPE_NOWSLEEP, const.BED_TYPE_WHALE_SLEEP
NUS, FFE5 = v.NORDIC[0], v.FFE5_ROLES[0]
W1 = "0000fee9-0000-1000-8000-00805f9b34fb"
SMARTBED_18 = "SmartBed0123456789"
SAVE = v.CB37["save_1"]


# What the apps send


@pytest.mark.parametrize("app_choice", v.ROUTES)
def test_every_route_sends_the_frozen_frames_in_the_apps_order(app_choice):
    bed_type, choice = app_choice
    assert [
        ((route.service, route.write), {key: frame.hex() for key, frame in route.frames.items()})
        for route in app.APPS[bed_type][choice].routes
    ] == v.ROUTES[app_choice]


@pytest.mark.parametrize(("reply", "saved"), v.SAVE_REPLIES)
def test_save_replies(reply, saved):
    assert parse_save_reply(bytes.fromhex(reply), app.MEMORY_1) is saved


@pytest.mark.parametrize(
    ("name", "services", "box", "whale"),
    [
        (" qrrm123 ", (), "richmat", "other"), ("QRM1", (), "richmat", "other"),
        ("zrs-1", (), "richmat", "other"), ("H6RM", (), "richmat", "other"),
        ("CORM9", (), "richmat", "other"), ("htrm", (), "richmat", "other"),
        ("OKIN-123456", (), "okin", "other"), ("Smart Bed 1", (), "okin", "other"),
        ("RF3409", (), "okin", "other"), ("BTCB27", (), "okin", "other"), ("Nora", (), "okin", "other"),
        (SMARTBED_18, (), "okin", "smartbed_18"), (" smartbed-ABCDEFGHI ", (), "okin", "smartbed_18"),
        ("SMARTBED01", (), "okin", "other"),
        # An OKIN service outranks the name. Nordic UART belongs to both makers.
        ("QRRM12345", (FFE5,), "okin", "other"), ("Other", (NUS,), None, "other"),
        (None, (FFE5,), "okin", None), (None, (NUS,), None, None), ("XQRRM", (), None, "other"),
    ],
)
def test_the_advertisement_answers_setups_question(name, services, box, whale):
    assert app.control_box(name, services) == box
    assert app.whale_choice(name, services) == whale


# Setup


@pytest.fixture
def sighting(mock_bluetooth_service_info):
    def advertise(name, *uuids):
        info = mock_bluetooth_service_info
        info.name = info.device.name = info.advertisement.local_name = name
        info.address = info.device.address = ADDRESS
        info.service_uuids = list(uuids)
        return info

    return advertise


@pytest.mark.parametrize(
    ("name", "uuids", "lead", "apps"),
    [
        # Nothing else knows these names.
        ("QRM1234", [], NOWSLEEP, {NOWSLEEP}),
        ("BTCB-1", [], NOWSLEEP, {NOWSLEEP, WHALE}),
        ("RF3409A", [], NOWSLEEP, {NOWSLEEP, WHALE}),
        # Setup asks which app anyway, so these join the choices.
        ("QRM1234", [NUS], const.BED_TYPE_RICHMAT, {NOWSLEEP}),
        ("OKIN-123456", [NUS], const.BED_TYPE_RICHMAT, {NOWSLEEP, WHALE}),
        ("OKIN-123456", [FFE5], const.BED_TYPE_KEESON, {NOWSLEEP, WHALE}),
        # Recognized receivers are not questioned.
        ("QRRM12345", [W1], const.BED_TYPE_RICHMAT, set()),
        ("ZRS9", [NUS], const.BED_TYPE_RICHMAT, set()),
        ("CORM12", [], const.BED_TYPE_RICHMAT, set()),
        ("Noracon", [NUS], const.BED_TYPE_OKIN_64BIT, set()),
        # The apps list any name starting with NORA. That alone is no bed.
        ("Nora's phone", [], None, set()),
        ("Kitchen", [NUS], None, set()),
        # Names other apps claim.
        ("prefixW_LeGe123", [], const.BED_TYPE_GHOSTBED, set()),
        ("seat-iCtrl-1", [], None, set()),
        ("bediCtrl123", [], const.BED_TYPE_ICTRL_B1, set()),
        ("MLRM123456", [W1.replace("fee9", "ffe0")], None, set()),
    ],
)
def test_the_apps_only_join_an_open_question(sighting, name, uuids, lead, apps):
    info = sighting(name, *uuids)
    found = detect_new_bed(info)
    if lead is not None:
        assert found.bed_type == lead
    assert {found.bed_type, *(found.ambiguous_types or ())} & {NOWSLEEP, WHALE} == apps
    # A bed that is already set up is never asked about them.
    configured = detect_bed_type_detailed(info)
    assert not {configured.bed_type, *(configured.ambiguous_types or ())} & {NOWSLEEP, WHALE}


# Secret Motion Bed and MOBE read "Smartbed" with this case, or the Nordic service.
@pytest.mark.parametrize(
    ("name", "uuids"), [("Smartbed0123456789", []), ("smartbed0123456789", [NUS])]
)
def test_an_18_character_smartbed_name_is_offered_every_app_that_lists_it(sighting, name, uuids):
    info = sighting(name, *uuids)
    configured = detect_bed_type_detailed(info)
    found = detect_new_bed(info)
    others = found.ambiguous_types or []
    # The detected type still leads, and MOBE follows the app it shares its hint with.
    assert found.bed_type == configured.bed_type and found.confidence < 0.7
    ours = [const.BED_TYPE_SECRET_MOTIONBED, const.BED_TYPE_MOBE_MOTIONBED, NOWSLEEP, WHALE]
    assert [app_type for app_type in others if app_type in ours] == ours
    assert len(others) == len(set(others))
    # A bed that is already set up is offered none of the new ones.
    assert not set(ours[1:]) & {configured.bed_type, *(configured.ambiguous_types or ())}
    for bed_type, data in (
        (const.BED_TYPE_SECRET_MOTIONBED, {}), (const.BED_TYPE_MOBE_MOTIONBED, {}),
        (NOWSLEEP, {const.CONF_PRODUCT_TYPE: "okin"}), (WHALE, {const.CONF_PRODUCT_TYPE: "smartbed_18"}),
    ):
        assert recommend_profile({const.CONF_BED_TYPE: bed_type, **data}, info, {}) is None


def _client(layout="nowsleep:n1", properties=None):
    stored = wire_inputs.layouts()[layout]
    if properties:
        stored = {**stored, "properties": {"*": properties}}
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=FakeServices(stored),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


@pytest.mark.parametrize(
    ("name", "bed_type", "choice"),
    [
        ("QRM1234", NOWSLEEP, "richmat"), ("OKIN-123456", NOWSLEEP, "okin"),
        ("OKIN-123456", WHALE, "other"), (SMARTBED_18, WHALE, "smartbed_18"),
    ],
)
async def test_discovery_answers_the_question(
    hass, enable_custom_integrations, sighting, name, bed_type, choice
):
    flow = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(side_effect=lambda *a, **k: _client())),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting(name)
        )
        assert result["step_id"] == "bluetooth_disambiguate"
        result = await flow.async_configure(result["flow_id"], {"bed_type_choice": bed_type})
        while result["type"] is not FlowResultType.CREATE_ENTRY:
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await flow.async_configure(result["flow_id"])
            else:
                result = await complete(hass, result)
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == bed_type and data[const.CONF_PRODUCT_TYPE] == choice
    assert data[const.CONF_MOTOR_COUNT] == 2 and data[const.CONF_HAS_MASSAGE] is False


def test_the_advertised_name_beats_a_cached_one(hass, sighting):
    info = sighting("BTCB-1")
    info.name = SMARTBED_18
    info.advertisement.platform_data = ("packet",)
    assert _nowsleep_seed(WHALE, hass, {CONF_ADDRESS: ADDRESS}, info)[const.CONF_PRODUCT_TYPE] == "other"
    info.name = "Something else entirely"
    assert detect_new_bed(info).bed_type == NOWSLEEP


@pytest.mark.parametrize("advertised", [None, "", object()])
def test_without_an_advertised_name_the_cached_one_counts(advertised):
    assert app.app_name(advertised, "OKIN-1") == "OKIN-1"


def test_an_address_is_no_name(hass, sighting):
    info = sighting(ADDRESS, FFE5)
    assert const.CONF_PRODUCT_TYPE not in _nowsleep_seed(WHALE, hass, {CONF_ADDRESS: ADDRESS}, info)
    assert _nowsleep_seed(NOWSLEEP, hass, {CONF_ADDRESS: ADDRESS}, info)[const.CONF_PRODUCT_TYPE] == "okin"


@pytest.mark.parametrize("bed_type", [NOWSLEEP, WHALE])
async def test_an_unseen_bed_must_answer_it(hass, bed_type):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=None):
        form = await start_new_bed(flow, "typed", bed_type, address=ADDRESS)
    assert form["step_id"] == "profile_questions"
    marker, choices = next(
        item for item in form_fields(form["data_schema"]).items() if item[0] == const.CONF_PRODUCT_TYPE
    )
    assert options_of(choices) == list(app.APPS[bed_type])
    assert not isinstance(marker_default(marker), str)


# The connected bed


class Bed:
    """One coordinator and its fake link."""

    def __init__(self, hass, bed_type, choice, layout, properties=None):
        self.entry = MockConfigEntry(domain=const.DOMAIN, data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: bed_type,
            const.CONF_PRODUCT_TYPE: choice, const.CONF_MOTOR_COUNT: 2,
            const.CONF_HAS_MASSAGE: False, const.CONF_DISABLE_ANGLE_SENSING: True,
        })
        self.coordinator = AdjustableBedCoordinator(hass, self.entry)
        self.client = self.coordinator._client = _client(layout, properties)

    async def connect(self):
        coordinator, client = self.coordinator, self.client
        self.controller = coordinator._controller = await create_controller(
            coordinator, self.entry.data[const.CONF_BED_TYPE], None, client
        )
        assert isinstance(self.controller, NowsleepController)
        await self.controller.async_on_connect(SimpleNamespace(
            client=client, is_current=lambda: coordinator.client is client,
            persist_capability_snapshot=lambda: None,
        ))
        coordinator._link_ready = True
        return self

    def reply(self, data):
        notify = self.client.start_notify.await_args.args[1]
        notify(None, bytearray.fromhex(data))

    @property
    def sent(self):
        return [call.args[1].hex() for call in self.client.write_gatt_char.await_args_list]


@pytest.fixture
async def connect(hass):
    beds = []

    async def build(bed_type=NOWSLEEP, choice="richmat", layout="nowsleep:n1", properties=None):
        beds.append(Bed(hass, bed_type, choice, layout, properties))
        return await beds[-1].connect()

    yield build
    for bed in beds:
        await close(bed.coordinator)


@pytest.mark.parametrize("sid", wire_inputs.load_inputs("nowsleep").families["nowsleep"])
async def test_a_bed_only_gets_keys_its_format_has(sid):
    case = scenario(sid)
    services = wire_inputs.layouts()[case.layout_id]["services"]
    (service, write), frames = next(
        route for route in v.ROUTES[case.bed_type, case.entry_data["product_type"]]
        if route[0][0] in services
    )
    with patch.object(app, "SAVE_REPLY_SECONDS", 0.01):
        drive = await entity_sends(case)
    sent: dict[str, list[str]] = {}
    for send in drive.sends:
        assert send.char == write
        sent.setdefault(send.source, []).append(send.payload.hex())
    expected = {}
    for axis in ("back", "legs", "all_motors"):
        for way, key in (("open", "up"), ("close", "down")):
            expected[f"cover:{axis}:{way}"] = [frames[f"{axis}_{key}"]] * 10 + [frames["stop"]]
        expected[f"cover:{axis}:stop"] = [frames["stop"]]
        if frames["stop"] == v.CB37["stop"]:
            expected[f"cover:{axis}:stop"].append(v.CB37_INTERRUPT)
    for key in ("flat", "zero_g", "lounge", "memory_1", "memory_2"):
        if key in frames:
            expected[f"button:preset_{key}:press"] = [frames[key]]
    for slot in (1, 2):
        if f"save_{slot}" in frames:
            expected[f"button:program_memory_{slot}:press"] = [frames[f"save_{slot}"]]
    assert {source: found for source, found in sent.items() if source in expected} == expected
    presses = {source for source in sent if source.startswith(("button:preset", "button:program"))}
    assert presses <= expected.keys()


@pytest.mark.parametrize(
    ("bed_type", "choice", "layout", "both"),
    [
        (NOWSLEEP, "richmat", "nowsleep:n1", True), (NOWSLEEP, "richmat", "nowsleep:w4", True),
        (NOWSLEEP, "okin", "nowsleep:ffe5", True), (NOWSLEEP, "okin", "nowsleep:n1", False),
        (WHALE, "other", "nowsleep:n1", False), (WHALE, "other", "nowsleep:ffe5", True),
    ],
)
async def test_the_write_type_follows_the_characteristic(connect, bed_type, choice, layout, both):
    for properties, expected in (
        (["write", "write-without-response"], both), (["write"], True), (["write-without-response"], False),
    ):
        bed = await connect(bed_type, choice, layout, properties)
        await bed.controller.preset_flat()
        assert bed.client.write_gatt_char.await_args.kwargs == {"response": expected}


@pytest.mark.parametrize(
    ("bed_type", "choice", "layout"),
    [(NOWSLEEP, "richmat", "nowsleep:ffe5"), (NOWSLEEP, "okin", "nowsleep:w1"), (WHALE, "other", "nowsleep:w4")],
)
async def test_the_wrong_control_box_is_refused(connect, bed_type, choice, layout):
    with pytest.raises(BedNotConnectedError) as error:
        await connect(bed_type, choice, layout)
    assert error.value.translation_key == "bed_missing_service"


async def test_a_refused_subscription_leaves_the_bed_usable(hass):
    bed = Bed(hass, NOWSLEEP, "okin", "nowsleep:n1")
    bed.client.start_notify.side_effect = BleakError("refused")
    try:
        await bed.connect()
        await bed.controller.preset_flat()
        assert bed.sent == [v.CB37_CONFIG, v.CB37["flat"]]
    finally:
        await close(bed.coordinator)


# Movement


@pytest.mark.parametrize("end", ["release", "expire", "stop", "cancel", "disconnect"])
async def test_a_hold_refreshes_every_150_ms_and_ends_with_stop(connect, end):
    bed = await connect()
    coordinator = bed.coordinator
    lease = HoldLease(owner="card", generation=1, action="up", duration_s=0.95)
    with virtual_clock():
        coordinator.claim_hold_lease(lease)
        task = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.move_back_up(), kind=CommandKind.HOLD, lease=lease,
        ))
        await asyncio.sleep(0.4)
        if end == "release":
            await coordinator.async_release_hold(lease.owner, lease.generation)
        elif end == "stop":
            await coordinator.async_stop_command()
        elif end == "cancel":
            task.cancel()
        elif end == "disconnect":
            await coordinator.async_disconnect(serialize_with_commands=True)
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(1)
    up, stop = v.RICHMAT_BYTE["back_up"], v.RICHMAT_BYTE["stop"]
    refreshes = 7 if end == "expire" else 3
    assert bed.sent[: refreshes + 1] == [up] * refreshes + [stop]
    assert set(bed.sent[refreshes + 1 :]) <= {stop}


@pytest.mark.parametrize(
    ("bed_type", "choice", "seconds"), [(NOWSLEEP, "richmat", 10), (WHALE, "other", 30)]
)
async def test_a_renewed_hold_ends_at_the_limit(connect, bed_type, choice, seconds):
    bed = await connect(bed_type, choice)
    coordinator = bed.coordinator
    with virtual_clock():
        started = asyncio.get_running_loop().time()

        async def renew():
            while True:
                coordinator.claim_hold_lease(
                    HoldLease(owner="card", generation=1, action="up", duration_s=0.95)
                )
                await asyncio.sleep(0.5)

        lease = HoldLease(owner="card", generation=1, action="up", duration_s=0.95)
        coordinator.claim_hold_lease(lease)
        renewal = asyncio.create_task(renew())
        await coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.move_back_up(), kind=CommandKind.HOLD, lease=lease,
        )
        held = asyncio.get_running_loop().time() - started
        renewal.cancel()
        await asyncio.gather(renewal, return_exceptions=True)
    assert held == pytest.approx(seconds, abs=0.2)
    frames = v.RICHMAT_BYTE if bed_type == NOWSLEEP else v.WHALE_64BIT
    assert bed.sent[-1] == frames["stop"]
    assert bed.sent.count(frames["stop"]) == 1 and set(bed.sent[:-1]) == {frames["back_up"]}


async def test_a_first_frame_that_may_have_arrived_is_released(connect):
    bed = await connect()
    bed.client.write_gatt_char.side_effect = [BleakError("no answer"), None]
    with virtual_clock(), pytest.raises(BleakError):
        await bed.controller.move_back_up()
    assert bed.sent == [v.RICHMAT_BYTE["back_up"], v.RICHMAT_BYTE["stop"]]


async def test_a_movement_stopped_before_its_first_frame_sends_nothing(connect):
    bed = await connect()
    bed.coordinator.cancel_command.set()
    await bed.controller.move_back_up()
    assert bed.sent == []


async def test_a_release_never_moves_to_a_new_link(connect):
    bed = await connect()
    other = _client()
    bed.client.write_gatt_char.side_effect = lambda *a, **k: setattr(bed.coordinator, "_client", other)
    with virtual_clock(), pytest.raises(ConnectionError):
        await bed.controller.move_back_up()
    other.write_gatt_char.assert_not_awaited()


# Saving


async def test_a_save_needs_confirmation(connect):
    bed = await connect()
    with pytest.raises(ServiceValidationError):
        await bed.controller.program_memory(1)
    assert bed.sent == []
    for slot in (1, 2):
        await bed.controller.program_memory_confirmed(slot)
    with pytest.raises(ServiceValidationError):
        await bed.controller.program_memory_confirmed(3)
    assert bed.sent == [v.RICHMAT_BYTE["save_1"], v.RICHMAT_BYTE["save_2"]]
    assert all(spec.enforce_confirmation for spec in bed.controller.controller_button_specs)


async def test_nowsleep_saves_on_an_okin_box_without_an_answer(connect):
    bed = await connect(NOWSLEEP, "okin")
    await bed.controller.program_memory_confirmed(1)
    with pytest.raises(ServiceValidationError):
        await bed.controller.program_memory_confirmed(2)
    assert bed.sent == [v.CB37_CONFIG, SAVE]


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ("2a000001050125", None), ("aa000001050125", None),
        ("2a010001050125", "nowsleep_save_refused"),
        ("2a000001030105", "nowsleep_not_saved"), (None, "nowsleep_not_saved"),
    ],
)
async def test_whalesleep_waits_for_the_bed_to_confirm_a_save(connect, answer, error):
    bed = await connect(WHALE, "smartbed_18")

    async def write(_char, _frame, *, response):
        if answer:
            bed.reply(answer)

    bed.client.write_gatt_char.side_effect = write
    with virtual_clock():
        started = asyncio.get_running_loop().time()
        if error is None:
            await bed.controller.program_memory_confirmed(1)
        else:
            with pytest.raises(HomeAssistantError) as raised:
                await bed.controller.program_memory_confirmed(1)
            assert raised.value.translation_key == error
        waited = asyncio.get_running_loop().time() - started
    assert waited == pytest.approx(3 if error == "nowsleep_not_saved" else 0, abs=0.01)
    assert bed.sent == [v.CB37_CONFIG, SAVE]


async def test_stop_ends_the_wait_for_an_answer(connect):
    bed = await connect(WHALE, "smartbed_18")
    with virtual_clock():
        task = asyncio.create_task(bed.coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.program_memory_confirmed(1)
        ))
        await asyncio.sleep(0.5)
        started = asyncio.get_running_loop().time()
        await bed.coordinator.async_stop_command()
        await asyncio.gather(task, return_exceptions=True)
        assert asyncio.get_running_loop().time() - started < 0.5
    assert bed.sent == [v.CB37_CONFIG, SAVE, v.CB37["stop"], v.CB37_INTERRUPT]


@pytest.mark.parametrize(
    ("bed_type", "choice", "layout", "saves"),
    [
        (NOWSLEEP, "richmat", "nowsleep:w1", {"1", "2"}), (NOWSLEEP, "okin", "nowsleep:n1", {"1"}),
        (NOWSLEEP, "okin", "nowsleep:ffe5", set()), (WHALE, "smartbed_18", "nowsleep:n1", {"1"}),
        (WHALE, "other", "nowsleep:n1", set()),
    ],
)
async def test_save_buttons_follow_the_format_and_survive_a_restart(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection,
    bed_type, choice, layout, saves,
):
    mock_establish_connection.side_effect = lambda *a, **k: _client(layout)
    bed = Bed(hass, bed_type, choice, layout)
    entry = bed.entry
    entry.add_to_hass(hass)

    def buttons():
        rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        return {row.unique_id.rpartition("_")[2] for row in rows if "program_memory" in row.unique_id}

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert buttons() == saves
    # Out of reach at the next start, the stored format still decides.
    mock_establish_connection.side_effect = BleakError("out of range")
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert buttons() == saves


def test_the_snapshot_is_complete():
    for case in wire_store.load(family="nowsleep")["scenarios"].values():
        wire_store.require_full(case)
