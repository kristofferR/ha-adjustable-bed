"""Smart Bed, MLS Sleep and 瑞梦思Sleep: frames, sides per link, gates and the self-check."""

from __future__ import annotations

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.glamour.controller import FEEL, SMART_MODE, Mattress
from custom_components.adjustable_bed.codec import glamour as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_state import sided
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    build_single_address_pair_entry_data,
    effective_child_data,
    supports_single_address_pairing,
)
from custom_components.adjustable_bed.profiles import glamour as app
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_questions import SETUP_PROFILES
from scripts import wire_store
from tests.form_helpers import start_new_bed
from tests.glamour_vectors import CLOCK, CONTROL, SHORT
from tests.hold_lease_wire import virtual_clock
from tests.mattress_receiver import ADDRESS, answered, connected, script, writes
from tests.test_detection import _make_service_info

SMART = const.BED_TYPE_GLAMOUR_SMART_BED
MLS = const.BED_TYPE_MLS_SLEEP
RUI = const.BED_TYPE_RUIMENGSI_SLEEP
FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
ROLES = [(bed_type, role) for bed_type, item in app.APPS.items() for role in item.receivers]
CHECK = {
    "8e5a6001": "8e5a6001",
    "8e5a61": "8e5a6100",
    "0e2001": "0e200101",
    "8e5a62": "8e5a6200010a01",
    "8e5a30": "8e5a300102d0000000",
    "8e5a63": "8e5a6301",
    "8e5a6a": "8e5a6a0102" + "010203040506" * 2,
    "8e5a6b": "8e5a6b0300" + "010203040506" * 2,
    "8e5a6c": "8e5a6c" + "010203040506" * 2,
    "8e5a64": ("8e5a6400", "8e5a650400" + "0a0b0c0d0e0f" * 2),
    "8e5a66": ("8e5a6600", "8e5a670001" + "010203040506"),
    "8e5a68": ("8e5a6800", "8e5a691f0102030405060708"),
}


@pytest.mark.parametrize(("apps", "head", "fields", "expected"), CONTROL)
def test_control_frames(apps, head, fields, expected):
    assert wire.control(bytes.fromhex(head), *fields).hex() == expected


@pytest.mark.parametrize(("apps", "head", "fields", "expected"), SHORT)
def test_short_frames(apps, head, fields, expected):
    assert wire.short(bytes.fromhex(head), *fields).hex() == expected


@pytest.mark.parametrize(("head", "when", "expected"), CLOCK)
def test_clock_counts_the_weekday_only_in_the_sum(head, when, expected):
    assert wire.clock(bytes.fromhex(head), datetime(*when)).hex() == expected


@pytest.mark.parametrize(
    ("name", "bed_type", "role"),
    [
        ("ATL-1", SMART, "left"),
        ("ALx", SMART, "left"),
        ("AIR-1", SMART, "right"),
        ("ATS-1", SMART, None),
        ("al-1", SMART, None),
        ("ML-1", MLS, "left"),
        ("MR1", MLS, "right"),
        ("AT1", MLS, None),
        ("L-1", RUI, "left"),
        ("R-1", RUI, "right"),
        ("L1", RUI, None),
    ],
)
def test_app_name_rules(name, bed_type, role):
    assert app.APPS[bed_type].receiver(name) == role


@pytest.mark.parametrize(
    ("name", "services", "expected"),
    [
        ("AL-1", [], SMART),
        ("ATR-1", [FFE0], SMART),
        ("ML-1", [], MLS),
        ("L-1", [FFE0], RUI),
        # Beside the shared service the apps need no hyphen.
        ("ATL123456", [FFE0], SMART),
        ("MR123456", [FFE0], MLS),
    ],
)
def test_only_a_new_setup_is_offered_the_app(name, services, expected):
    info = _make_service_info(name=name, service_uuids=services)
    offered = detect_new_bed(info)
    assert expected in (offered.bed_type, *(offered.ambiguous_types or ()))
    assert offered.confidence < 0.7
    known = detect_bed_type_detailed(info)
    assert expected not in (known.bed_type, *(known.ambiguous_types or ()))


@pytest.mark.parametrize("name", ["L-1", "MLRM123456", "ALARM", "MR16"])
def test_similar_names_are_not_offered(name):
    offered = detect_new_bed(_make_service_info(name=name, service_uuids=[]))
    assert not {SMART, MLS, RUI} & {offered.bed_type, *(offered.ambiguous_types or ())}


def test_a_recognised_bed_is_not_questioned():
    """A Richmat receiver can share the service and start with MLS Sleep's letters."""
    info = _make_service_info(name="MLRM123456", service_uuids=[FFE0])
    assert detect_new_bed(info) == detect_bed_type_detailed(info)


@pytest.mark.parametrize(("bed_type", "role"), ROLES)
async def test_setup_asks_for_the_receiver(hass, bed_type, role):
    seed = SETUP_PROFILES[bed_type].seed
    name = {SMART: "ATR-1", MLS: "MR-1", RUI: "R-1"}[bed_type]
    info = _make_service_info(name=name, service_uuids=[FFE0])
    info.advertisement.local_name = name
    assert seed and seed(hass, {}, info)[const.CONF_PROTOCOL_VARIANT] == "right"
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await start_new_bed(flow, "typed", bed_type, ADDRESS)
    assert form["step_id"] == "profile_questions"
    form = await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: role})
    assert form["step_id"] == "finish_settings"
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_finish_settings({"name": "Bed"})
    saved = finish.call_args.args[0]
    assert saved[const.CONF_PROTOCOL_VARIANT] == role
    assert saved[const.CONF_HAS_MASSAGE] is False
    _, bed = await connected(bed_type, role)
    assert bed.role is app.APPS[bed_type].receivers[role]


async def test_a_receiver_with_another_side_is_refused():
    with pytest.raises(BedNotConnectedError):
        await connected(MLS, "auto")
    with pytest.raises(BedNotConnectedError) as err:
        await connected(MLS, "left", name="MR-123456")
    assert err.value.translation_key == "mattress_receiver"


# The report's "Link and side per command" table: version side, mode sides and clock per link.
LINKS = {
    "glamour_smart_bed": ("8e5a320000011a", (0, 1), True),
    "glamour_smart_bed:right": ("8e5a320100011b", (0, 1), True),
    "mls_sleep": ("a5a50d00000157", (0, 1), True),
    "mls_sleep:right": ("a5a50d01000158", (), False),
    "ruimengsi_sleep": ("a5a50d00000157", (0,), True),
    "ruimengsi_sleep:right": ("a5a50d00000157", (1,), True),
    "ruimengsi_sleep:left_pair": ("a5a50d00000157", (0, 1), True),
    "ruimengsi_sleep:right_pair": ("a5a50d01000158", (), False),
}


@pytest.mark.parametrize(("sid", "expected"), LINKS.items())
def test_each_link_sends_what_the_app_sends_on_it(sid, expected):
    version, sides, first = expected
    commands = wire_store.load(family="glamour")["scenarios"][sid]["commands"]

    def frames(name):
        return [row[3] for row in commands[name]["writes"] if isinstance(row[2], bool)]

    connect = frames("connect")
    assert version in connect
    assert [f for f in connect if f.startswith("8e5a30")] == [
        wire.control(wire.MODE_READ, side).hex() for side in sides
    ]
    assert any(f.startswith("8e5a36") for f in connect) is first
    assert (commands["sync_clock"]["status"] == "ok") is first
    for side, key in enumerate(app.SIDES):
        name = f"switch:mattress_smart_mode_{key}"
        assert (f"{name}=on" in commands) is (side in sides)
        if side in sides:
            assert frames(f"{name}=on") == [wire.control(wire.MODE, side, 1).hex()]
            assert frames(f"{name}=off") == [wire.control(wire.MODE, side, 0).hex()]


@pytest.mark.parametrize(
    ("bed_type", "role", "answers"),
    [(SMART, "left", True), (MLS, "right", True), (RUI, "left_pair", True), (RUI, "right_pair", False)],
)
async def test_pushes_are_answered_on_the_links_that_answer(bed_type, role, answers):
    co, bed = await connected(bed_type, role)
    for push in ("8e5a3d0100", "8e5a38", "8e5a3a", "8e5a39", "8e5a35"):
        bed.receive(bed.live(), bytes.fromhex(push))
    bed.receive(bed.live(), bytes.fromhex("8e5a65"))
    await answered(bed)
    sent = writes(co)
    assert sent[-1] == "8e5a6501000000014e"
    assert [f[:6] for f in sent[:-1]] == (
        ["8e5a3d", "8e5a38", "8e5a3a", "8e5a39", "8e5a35"] if answers else []
    )
    assert co.controller_state[sided(SMART_MODE, "left")] is True
    assert co.controller_state[sided(SMART_MODE, "right")] is False


async def test_mode_reply_belongs_to_the_side_asked():
    co, bed = await connected(SMART, "left")
    script(co, bed, {"8e5a3000": "8e5a3000", "8e5a3001": "8e5a3001", "8e5a32": "8e5a32010203",
                     "8e5a42": "8e5a4223", "8e5a44": "8e5a4401"})  # fmt: skip
    with virtual_clock():
        await bed.refresh(bed.live())
    state = co.controller_state
    assert state[sided(SMART_MODE, "left")] is False and state[sided(SMART_MODE, "right")] is True
    assert (state["mattress_range"], state["mattress_speed"]) == ("large", "very_slow")
    # A short reply to a mode change carries no mode.
    bed.receive(bed.live(), bytes.fromhex("8e5a3101011b"))
    assert state[sided(SMART_MODE, "left")] is False


async def test_newer_smart_bed_firmware_is_refused():
    co, bed = await connected(SMART, "left")
    bed.receive(bed.live(), bytes.fromhex("8e5a32020000"))
    for command in (bed.set_smart_mode(0, True), bed.set_range("small"), bed.calibrate_sensors()):
        with pytest.raises(ServiceValidationError) as err:
            await command
        assert err.value.translation_key == "mattress_firmware_unsupported"
    assert writes(co) == []


@pytest.mark.parametrize("bed_type", [MLS, RUI])
async def test_inactive_mattress_keeps_its_mode(bed_type):
    co, bed = await connected(bed_type, "left")
    script(co, bed, {"8e5a4500": "8e5a4500"})
    with virtual_clock(), pytest.raises(ServiceValidationError) as err:
        await bed.set_smart_mode(0, True)
    assert err.value.translation_key == "mattress_inactive"
    assert writes(co) == ["8e5a4500000000012d"]


@pytest.mark.parametrize(("bed_type", "undone"), [(MLS, False), (RUI, True)])
async def test_only_ruimengsi_withdraws_a_failed_activation(bed_type, undone):
    co, bed = await connected(bed_type, "left")
    script(co, bed, {"8e5a4501": "8e5a4500"})
    with virtual_clock() as clock:
        with pytest.raises(ServiceValidationError):
            await bed.activate()
        assert clock.now == pytest.approx(app.ACTIVATION_WAIT)
    assert writes(co) == ["8e5a4501000000012e", *(["8e5a4502000000012f"] if undone else [])]


async def test_feel_needs_a_mattress_that_can_switch_without_a_download():
    co, bed = await connected(MLS, "right")
    script(co, bed, {"a5a50d": "a5a50d030102", "8e5a62": "8e5a6200010a00"})
    with virtual_clock(), pytest.raises(ServiceValidationError) as err:
        await bed.set_feel("strong")
    assert err.value.translation_key == "mattress_feel_download"
    assert not any(f.startswith("8e5a48") for f in writes(co))
    script(co, bed, {"a5a50d": "a5a50d030402"})
    co, bed = await connected(RUI, "left")
    script(co, bed, {"a5a50d": "a5a50d030402"})
    with virtual_clock(), pytest.raises(ServiceValidationError):
        await bed.set_feel("strong")


@pytest.mark.parametrize(("reply", "shown"), [("8e5a4801", "strong"), ("8e5a4800", "soft")])
async def test_mls_sleep_shows_the_feel_the_mattress_reports(reply, shown):
    co, bed = await connected(MLS, "left")
    script(co, bed, {"a5a50d": "a5a50d030102", "8e5a62": "8e5a6200010a01", "8e5a48": reply})
    with virtual_clock():
        await bed.set_feel("strong")
    assert co.controller_state[FEEL] == shown


async def test_a_failed_answer_does_not_hold_back_the_next():
    co, bed = await connected(SMART, "left")
    co.client.write_gatt_char.side_effect = [BleakError("busy"), None]
    bed.receive(bed.live(), bytes.fromhex("8e5a38"))
    bed.receive(bed.live(), bytes.fromhex("8e5a39"))
    await answered(bed)
    assert writes(co)[-1] == "8e5a39010000000122"


def test_body_reports_stay_out_of_logs():
    assert Mattress.private(bytes.fromhex("8e5a3a00")) and Mattress.private(
        bytes.fromhex("8e5a3c00")
    )
    assert not Mattress.private(bytes.fromhex("8e5a3d0100"))


async def test_feel_repeats_until_the_mattress_replies():
    co, bed = await connected(RUI, "left")
    answers = iter(((), (), "8e5a48"))
    script(co, bed, {"a5a50d": "a5a50d030405", "8e5a48": lambda _: next(answers)})
    with virtual_clock() as clock:
        await bed.set_feel("strong")  # Already strong.
        assert writes(co) == ["a5a50d00000157"]
        await bed.set_feel("soft")
        assert clock.now == pytest.approx(2)
    assert writes(co)[2:] == ["8e5a48000000000130"] * 3
    assert co.controller_state[FEEL] == "soft"


@pytest.mark.parametrize(("bed_type", "role"), ROLES)
async def test_self_check_follows_the_app(bed_type, role):
    co, bed = await connected(bed_type, role)
    script(co, bed, CHECK)
    with virtual_clock():
        result = await bed.self_check(load=False, proceed=False)
    await answered(bed)
    side = app.APPS[bed_type].receivers[role].side
    full = bed_type != SMART
    history = ["8e5a6a", "8e5a6b", "8e5a6c"] if full else []
    asked = [f for f in writes(co) if f[:6] not in ("8e5a65", "8e5a67", "8e5a69")]
    assert [f[:6] for f in asked] == [
        "8e5a60", "8e5a61", "0e2001", "8e5a62", "8e5a30", "8e5a63", *history,
        "8e5a64", "8e5a66", "8e5a68",
    ]  # fmt: skip
    assert asked[4] == wire.control(wire.MODE_READ, side).hex()
    assert result["temperature_value"] == 265 and result["mode"] == "smart"
    assert result["inflate_faults"] == [2] and result["leak_fault"] is True
    assert result["pump_fault"] is True and result["pump_values"] == list(range(1, 9))
    assert ("blockage_history" in result) is full and result["unanswered"] == []


async def test_an_occupied_bed_ends_the_check_unless_allowed():
    for bed_type, ended in ((SMART, False), (MLS, True)):
        co, bed = await connected(bed_type, "left")
        script(co, bed, {**CHECK, "8e5a61": "8e5a6101"})
        with virtual_clock():
            with pytest.raises(ServiceValidationError) as err:
                await bed.self_check(load=False, proceed=False)
            assert err.value.translation_key == "heka_occupied"
            assert ("8e5a60000000000148" in writes(co)) is ended
            co.client.write_gatt_char.reset_mock()
            assert (await bed.self_check(load=False, proceed=True))["bed_occupied"] is True
            assert "8e5a60000000000148" not in writes(co)


async def test_temperature_warning_ends_the_check_and_retries_the_sensors():
    co, bed = await connected(MLS, "left")
    tries = iter(("0e200100", "0e200100", "0e200101"))
    script(co, bed, {**CHECK, "0e2001": lambda _: next(tries), "8e5a62": "8e5a6201000000"})
    with virtual_clock():
        result = await bed.self_check(load=False, proceed=False)
    assert result == {"bed_occupied": False, "temperature_warning": True}
    assert writes(co).count("0e20010000002f") == 3
    assert writes(co)[-1] == "8e5a6200000000014a"


async def test_silent_check_limits():
    co, bed = await connected(SMART, "left")
    with virtual_clock() as clock:
        with pytest.raises(ServiceValidationError):
            await bed.self_check(load=False, proceed=False)
        assert clock.now == pytest.approx(app.CHECK_START)
        co, bed = await connected(RUI, "left")
        start = clock.now
        result = await bed.self_check(load=False, proceed=False)
        assert clock.now - start == pytest.approx(15 + 600 + 300 + 300)
    assert result["unanswered"] == ["questions", "airflow", "sensor_noise", "pumps"]


async def test_stop_ends_a_running_check():
    co, bed = await connected(RUI, "right_pair")
    script(co, bed, {**CHECK, "8e5a64": "8e5a64"})
    task = asyncio.create_task(bed.self_check(load=False, proceed=False))
    while not any(f.startswith("8e5a64") for f in writes(co)):
        await asyncio.sleep(0)
    co.cancel_command.set()
    with pytest.raises(ServiceValidationError) as err:
        await asyncio.wait_for(task, 1)
    assert err.value.translation_key == "heka_cancelled"
    assert writes(co)[-1] == "8e5a60000000000148"


async def test_self_check_action(hass):
    await async_register_services(hass)
    co, bed = await connected(MLS, "left")
    script(co, bed, CHECK)

    async def call(**data):
        return await hass.services.async_call(
            const.DOMAIN,
            "mattress_self_check",
            {"device_id": "bed", **data},
            blocking=True,
            return_response=True,
        )

    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(co, "both")], []),
    ):
        with pytest.raises(ServiceValidationError):
            await call(confirmed=False)
        with pytest.raises(ServiceValidationError):
            await call(confirmed=True, check="load")
        assert writes(co) == []
        assert (await call(confirmed=True))["sides_connected"] is True


async def test_smart_bed_sides_on_one_link():
    assert supports_single_address_pairing(SMART, "left")
    assert not supports_single_address_pairing(MLS, "left")
    entry = build_single_address_pair_entry_data(
        {"address": ADDRESS, const.CONF_BED_TYPE: SMART, const.CONF_PROTOCOL_VARIANT: "left"},
        name="Bed",
    )
    assert [c[const.CONF_SIDE] for c in entry[const.CONF_PAIR_CHILDREN]] == ["left", "right"]
    _, bed = await connected(SMART, "right")
    assert len(bed.controller_switch_specs) == 2 and len(bed.controller_select_specs) == 2
    for side, own in (("left", False), ("right", True)):
        with bed.side_scope(side):
            (spec,) = bed.controller_switch_specs
            assert spec.state_key == sided(SMART_MODE, side)
            assert spec.translation_key == "mattress_smart_mode"
            # Settings without a side byte belong to the connected side.
            assert bool(bed.controller_select_specs) is own
            assert bool(bed.controller_button_specs) is own


@pytest.mark.parametrize(
    ("bed_type", "left", "right"), [(MLS, "left", "right"), (RUI, "left_pair", "right_pair")]
)
def test_two_receivers_combine_and_keep_their_roles(bed_type, left, right):
    def entry(role, address):
        return {
            "address": address,
            const.CONF_BED_TYPE: bed_type,
            const.CONF_PROTOCOL_VARIANT: role,
        }

    pair = build_pair_entry_data(
        entry(left, "AA:BB:CC:DD:EE:01"), entry(right, "AA:BB:CC:DD:EE:02"), name="Bed"
    )
    sides = [effective_child_data(pair, side) for side in app.SIDES]
    assert [side[const.CONF_PROTOCOL_VARIANT] for side in sides] == [left, right]
    # A setting of the whole bed must not replace either receiver's role.
    sides = [
        effective_child_data(pair, side, {const.CONF_PROTOCOL_VARIANT: left}) for side in app.SIDES
    ]
    assert [side[const.CONF_PROTOCOL_VARIANT] for side in sides] == [left, right]
