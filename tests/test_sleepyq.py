"""SleepyQ through Home Assistant: every control, its refusals, retries and privacy."""

import asyncio
import logging

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed import detection
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.profiles import sleepyq as app
from custom_components.adjustable_bed.redaction import redact_data
from scripts.wire_beds.sleepyq import Bed
from tests.form_helpers import select_options
from tests.sleepyq_support import ACCOUNT, ADDRESS, attach

pytestmark = pytest.mark.usefixtures("mock_coordinator_connected", "enable_custom_integrations")


def lift(*steps: int) -> str:
    return "090818" + bytes(steps).hex() + "1412"


def _advertise(info, name, *services):
    info.name = info.device.name = info.advertisement.local_name = name
    info.manufacturer_data = info.advertisement.manufacturer_data = {}
    info.service_uuids = info.advertisement.service_uuids = list(services)
    return info


# --- Discovery and setup ---------------------------------------------------------


@pytest.mark.parametrize("services", [(), app.SERVICES[:1], app.SERVICES[1:]])
async def test_discovery_offers_the_app(hass, mock_bluetooth_service_info, services):
    info = _advertise(mock_bluetooth_service_info, "XG0B12-34-0001", *services)
    assert detection.detect_bed_type_detailed(info).bed_type == "sleepyq"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert result["step_id"] == "bluetooth_disambiguate"
    assert "SleepyQ" in select_options(result, "bed_type_choice")["sleepyq"]


@pytest.mark.parametrize("name", ["RC2", "xg0b12-34", "XG0", "Limoss", "HHC123"])
def test_other_beds_on_the_shared_service_keep_their_type(mock_bluetooth_service_info, name):
    result = detection.detect_bed_type_detailed(
        _advertise(mock_bluetooth_service_info, name, app.SERVICES[0])
    )
    assert "sleepyq" not in (result.bed_type, *(result.ambiguous_types or ()))


async def test_setup_and_configure_keep_the_phone_number_optional(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole")
    assert home.entry.data["ble_device_name"] == "XG0B12-34-0001"
    assert "sleepyq_account" not in home.entry.data or not home.entry.data["sleepyq_account"]

    async def configure(**answers):
        flow = await hass.config_entries.options.async_init(home.entry.entry_id)
        if flow["type"] == "menu":
            flow = await hass.config_entries.options.async_configure(
                flow["flow_id"], {"next_step_id": "settings"}
            )
        keys = {str(marker): marker for marker in flow["data_schema"].schema}
        assert "product_type" in keys
        marker = keys["sleepyq_account"]
        given = {
            key: marker.default()
            for key, marker in keys.items()
            if key not in ("sleepyq_account", "advanced")
            and callable(getattr(marker, "default", None))
        }
        result = await hass.config_entries.options.async_configure(
            flow["flow_id"], {**given, **answers}
        )
        return marker, result

    _, result = await configure(product_type="whole", sleepyq_account="123")
    assert result["errors"] == {"sleepyq_account": "sleepyq_account"}
    hass.config_entries.options.async_abort(result["flow_id"])
    _, result = await configure(product_type="whole", sleepyq_account=ACCOUNT)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert home.entry.data["sleepyq_account"] == ACCOUNT
    # Emptying the field submits nothing for it, and must remove the number.
    marker, result = await configure(product_type="whole")
    assert marker.description == {"suggested_value": ACCOUNT}
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert not home.entry.data.get("sleepyq_account")


# --- Controls --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("shape", "name"),
    [
        ("none", "XG0B12-34-0001"),
        ("whole", "XG0B44-34-0001"),
        ("split", "XG0B12-34-0001"),
        ("whole", "XL03-34-0001"),
        ("none", "XG0B_0001"),
        ("whole", "XG0B_0001"),
        ("split", "XG0B_0001"),
    ],
)
async def test_entities_follow_the_bed_type_and_the_name(
    hass, mock_bleak_client, monkeypatch, shape, name
):
    home = await attach(hass, mock_bleak_client, monkeypatch, shape, name=name)
    plain, keys = home.bed.plain, set(home.entries)
    split, lifts = shape == "split", shape != "none"
    assert (("number", "back_position") in keys) is (shape == "whole")
    assert (("number", "right_back_position") in keys) is split
    assert (("number", "shus_left_back_position") in keys) is split
    assert (("number", "legs_position") in keys) is lifts
    assert (("button", "preset_flat") in keys) is lifts
    assert (("button", "sleepyq_get_up") in keys) is lifts
    assert (("button", "sleepyq_right_zero_g") in keys) is split
    # The bed has no stop and no movement keys, so nothing pretends to have them.
    assert ("button", "stop") not in keys
    assert not any(platform == "cover" for platform, _ in keys)
    zones = {key for platform, key in keys if platform == "number" and key.endswith("_firmness")}
    assert len(zones) == (0 if plain else 4 if name.startswith("XG0B44") else 8)
    assert (("select", "sleepyq_left_snore_strength") in keys) is (lifts and not plain)
    assert (("select", "sleepyq_right_snore_strength") in keys) is (split and not plain)
    assert (("select", "sleepyq_wake_strength") in keys) is (lifts and not plain)
    assert (("switch", "sleepyq_extra_pressure") in keys) is not plain
    assert {("switch", "sleepyq_child_mode"), ("switch", "sleepyq_privacy")} <= keys
    assert ("sensor", "sleepyq_left_heart_rate") in keys
    if lifts and not plain:
        shown = home.state("select", "sleepyq_left_snore_strength").name
        assert shown.endswith("Left anti-snore lift strength" if split else "Anti-snore lift strength")


@pytest.mark.parametrize("name", ["XG0B12-34-0001", "XG0B_0001"])
@pytest.mark.parametrize("shape", ["whole", "split"])
async def test_presets_and_positions(hass, mock_bleak_client, monkeypatch, shape, name):
    home = await attach(hass, mock_bleak_client, monkeypatch, shape, name=name)
    plain = home.bed.plain

    def frame(*steps):
        return "aa08c7" + bytes(steps).hex() + "1412" if plain else lift(*steps)

    whole = {
        "preset_flat": (0, 0),
        "preset_zero_g": (10, 20),
        "preset_reading": (20, 20),
        "sleepyq_legs_up": (0, 20),
        "sleepyq_get_up": (20, 0),
        "sleepyq_golden_15": (5, 0),
    }
    for key, (head, foot) in whole.items():
        assert await home.press(key) == [frame(head, foot, head, foot)]
    # Moving one part resends where the others are going, not where they are.
    left = "back_position" if shape == "whole" else "shus_left_back_position"
    assert await home.number(left, 35) == [frame(7, 0, 7 if shape == "whole" else 5, 0)]
    assert await home.number("legs_position", 100) == [
        frame(7, 20, 7 if shape == "whole" else 5, 20)
    ]
    if shape == "split":
        assert await home.number("right_back_position", 60) == [frame(7, 20, 12, 20)]
        for name_, (head, foot, _label) in app.PRESETS.items():
            steps = head // 5, foot // 5
            assert await home.press(f"sleepyq_left_{name_}") == [frame(*steps, 12, steps[1])]
        assert await home.press("sleepyq_right_get_up") == [frame(5, 0, 20, 0)]
    targets = [{"motor": "back", "position": 0}, {"motor": "legs", "position": 20}]
    if shape == "split":
        targets.append({"motor": "right_back", "position": 0})
    # The app builds this target but never writes it.
    assert await home.act("set_positions", positions=targets) == [frame(0, 4, 0, 4)]


async def test_firmness(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "none")
    assert float(home.state("number", "sleepyq_left_leg_firmness").state) == 70
    for index, (side, zone) in enumerate((s, z) for s in app.SIDES for z in app.ZONES):
        levels = [0] * 8
        levels[index] = 85
        words = "".join(f"{level:04x}" for level in levels)
        key = f"sleepyq_{side}_{zone}_firmness"
        assert await home.number(key, 85) == [f"141348{words}00"]
        assert float(home.state("number", key).state) == 85
    home.push(b"\x48" + b"".join(v.to_bytes(2, "big") for v in (42, 48, 60, 100, 15, 0, 300, 55)))
    with pytest.raises(HomeAssistantError):
        await home.press("sleepyq_left_firmness_save")
    with pytest.raises(ServiceValidationError, match="No firmness is saved"):
        await home.press("sleepyq_left_firmness_recall")
    assert not home.writes
    for side in app.SIDES:
        await home.act_confirmed(f"sleepyq_{side}_firmness_save")
        assert not home.writes
    recalled = ["0028", "0032", "003c", "0064"]
    assert await home.press("sleepyq_left_firmness_recall") == [
        "141348" + "".join(recalled) + "0000" * 4 + "01"
    ]
    assert await home.press("sleepyq_right_firmness_recall") == [
        "141348" + "0000" * 4 + "000f" + "0000" + "0064" + "0037" + "01"
    ]


async def test_other_names_get_the_short_firmness_frame(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole", name="XL03-34-0001")
    assert await home.number("sleepyq_left_shoulder_firmness", 55) == ["1413480037" + "0000" * 7]
    assert await home.select("sleepyq_left_snore_strength", "high") == [
        "0b0a1e" + "0400012c" * 2
    ]


PERSON = {"sex": "female", "age": 34, "height": 168, "weight": 61}


@pytest.mark.parametrize("side", app.SIDES)
async def test_automatic_firmness(hass, mock_bleak_client, monkeypatch, side):
    home = await attach(hass, mock_bleak_client, monkeypatch, "none")
    query, op = "03024c", "4a" if side == "left" else "4b"
    with pytest.raises(ServiceValidationError, match="nothing to reset"):
        await home.press(f"sleepyq_{side}_automatic_reset")
    with pytest.raises(ServiceValidationError, match="Provide sex"):
        await home.act("sleepyq", action="automatic", mattress_side=side, mode="sleep")
    private = []
    for mode, (code, sex) in {"adaptive": (2, 2), "sleep": (4, 1), "sleep_aid": (5, 2)}.items():
        frames = await home.act(
            "sleepyq", action="automatic", mattress_side=side, mode=mode, **PERSON
        )
        body = bytes((34, 168, 61, sex, code, 0, 0, 0, 0)) + bytes((45, 60, 50, 45)) * 4
        assert frames == [f"1c1b{op}{body.hex()}", query]
        private.append(home.raw[0].hex())
        assert home.state("sensor", f"sleepyq_{side}_automatic").state == mode
    with pytest.raises(ServiceValidationError, match="adjusts its firmness automatically"):
        await home.number(f"sleepyq_{side}_shoulder_firmness", 50)
    assert not home.writes
    reset = "0504600100" if side == "left" else "0504600001"
    assert await home.press(f"sleepyq_{side}_automatic_reset") == [reset, query]
    marks = "ffff" if side == "left" else "0000"
    assert await home.act("sleepyq", action="automatic", mattress_side=side, mode="off") == [
        f"1c1b{op}0000000001{marks}" + "00" * 18,
        query,
    ]
    assert await home.number(f"sleepyq_{side}_shoulder_firmness", 50)
    hours = {"action": "automatic_hours", "mattress_side": side, "time": "22:30", "end_time": "07:05"}
    own, other = "161e0705", "ff" * 4
    assert await home.act("sleepyq", **hours) == [
        "0b0a58" + (own + other if side == "left" else other + own)
    ]
    # Body data is used once. It is in no state, stored setting or trace.
    trace = str(home.coordinator.command_trace)
    assert trace and not any(frame in trace for frame in private)


async def test_extra_pressure_and_top_up(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "none")
    assert await home.switch("sleepyq_extra_pressure", True) == ["04035e01", "03024c"]
    assert home.state("switch", "sleepyq_extra_pressure").state == "on"
    assert await home.switch("sleepyq_extra_pressure", False) == ["04035e00", "03024c"]
    on = {"action": "air_top_up", "enabled": True, "time": "07:45", "weekdays": ["monday", "sunday"]}
    assert await home.act("sleepyq", **on) == ["06051a072d41"]
    assert home.coordinator.controller_state["sleepyq_top_up"] == "07:45"
    assert home.coordinator.controller_state["sleepyq_top_up_days"] == ["monday", "sunday"]
    assert await home.act("sleepyq", action="air_top_up", enabled=False) == ["06051a072d00"]
    assert home.coordinator.controller_state["sleepyq_top_up"] == "off"
    for bad in ({"enabled": True}, {"enabled": True, "time": "07:45"}, {}):
        with pytest.raises(ServiceValidationError):
            await home.act("sleepyq", action="air_top_up", **bad)
    assert not home.writes


@pytest.mark.parametrize("name", ["XG0B12-34-0001", "XG0B_0001"])
async def test_child_and_privacy_modes(hass, mock_bleak_client, monkeypatch, name):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole", name=name)

    def frame(mode):
        return [f"aa0ad8{mode:02x}0000000000" if home.bed.plain else f"040319{mode:02x}"]

    def report(mode):
        home.bed.mode = mode
        home.bed.last.clear()
        sender, callback = home.client.start_notify.await_args.args
        home.bed.reports(lambda _uuid, data: callback(sender, bytearray(data)), everything=True)

    assert await home.switch("sleepyq_privacy", True) == frame(2)
    with pytest.raises(ServiceValidationError, match="before turning on child mode"):
        await home.switch("sleepyq_child_mode", True)
    assert await home.switch("sleepyq_privacy", False) == frame(0)
    # Privacy keeps the anti-snore half of the shared mode value.
    report(1)
    assert await home.switch("sleepyq_privacy", True) == frame(3)
    assert await home.switch("sleepyq_privacy", False) == frame(1)
    report(0)
    assert await home.switch("sleepyq_child_mode", True) == frame(4)
    assert home.state("switch", "sleepyq_child_mode").state == "on"
    for blocked in (
        home.switch("sleepyq_privacy", True),
        home.press("preset_flat"),
        home.number("legs_position", 50),
    ):
        with pytest.raises(ServiceValidationError, match="Child mode is on"):
            await blocked
        assert not home.writes
    # Turning off what is off must not turn off child mode, which shares the value.
    assert await home.switch("sleepyq_privacy", False) == []
    assert await home.switch("sleepyq_child_mode", False) == frame(0)
    assert await home.press("preset_flat")


@pytest.mark.parametrize("shape", ["whole", "split"])
async def test_anti_snore(hass, mock_bleak_client, monkeypatch, shape):
    home = await attach(hass, mock_bleak_client, monkeypatch, shape)
    # The bed reports strength 0 for a setting nobody has touched. It shows as
    # Low, and Low is what is sent. The app sends 0.
    assert home.state("select", "sleepyq_left_snore_strength").state == "low"
    assert home.state("select", "sleepyq_left_snore_duration").state == "5_min"
    right = "0508012c"
    own = "030c012c"
    assert await home.number("sleepyq_left_snore_sensitivity", 12) == [
        "0b0a1e" + own + (own if shape == "whole" else right)
    ]
    own = "070c012c"
    assert await home.select("sleepyq_left_snore_strength", "high") == [
        "0b0a1e" + own + (own if shape == "whole" else right)
    ]
    own = "070c7080"
    assert await home.select("sleepyq_left_snore_duration", "8_h") == [
        "0b0a1e" + own + (own if shape == "whole" else right)
    ]
    if shape == "split":
        assert await home.number("sleepyq_right_snore_sensitivity", 0) == [
            "0b0a1e" + own + "0500012c"
        ]
        # Changing the right side sends Low for a left side that shows Low.
        home.push(b"\x1e" + bytes((0, 6, 0, 0, 5, 8, 1, 44)))
        assert await home.select("sleepyq_right_snore_strength", "high") == [
            "0b0a1e" + "0306012c" + "0708012c"
        ]
    home.push(b"\x19\x04")
    with pytest.raises(ServiceValidationError, match="Child mode is on"):
        await home.number("sleepyq_left_snore_sensitivity", 5)
    assert not home.writes


# --- Wake-up alarms --------------------------------------------------------------


def table(left=(), right=()):
    def side(rows):
        return f"{len(rows):02x}" + "".join(rows).ljust(40, "f")

    return ["2d2c1c" + side(left) + side(right)]


WEEK = ["monday", "tuesday", "wednesday", "thursday", "friday"]


async def test_alarms_keep_the_rest_of_the_table(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    alarm = {"enabled": True, "time": "07:30", "weekdays": WEEK, "mattress_side": "left"}
    assert await home.act("set_alarm", **alarm) == table(["071e1f03"])
    assert await home.select("sleepyq_wake_strength", "high") == []
    late = {**alarm, "slot": 3, "time": "09:05", "weekdays": ["sunday"]}
    assert await home.act("set_alarm", **late) == table(["071e1f03", "09054007"])
    other = {**alarm, "mattress_side": "right", "time": "06:00"}
    assert await home.act("set_alarm", **other) == table(["071e1f03", "09054007"], ["06001f07"])
    assert home.coordinator.controller_state["sleepyq_left_alarms"] == 2
    with pytest.raises(ServiceValidationError, match="before turning on child mode"):
        await home.switch("sleepyq_child_mode", True)
    # The table outlives the connection and a reload.
    await home.coordinator.async_disconnect()
    assert await home.coordinator.async_connect()
    home.bed.last.clear()
    home.push(b"\x19\x00", b"\x1c\x02\x01")
    off = {"enabled": False, "mattress_side": "left"}
    assert await home.act("set_alarm", **off) == table(["09054007"], ["06001f07"])


async def test_alarms_set_elsewhere_are_only_replaced_on_request(
    hass, mock_bleak_client, monkeypatch
):
    bed = Bed("whole")
    bed.alarms = [1, 0]
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole", bed=bed)
    alarm = {"enabled": True, "time": "07:30", "weekdays": WEEK}
    with pytest.raises(ServiceValidationError, match="would delete the others"):
        await home.act("set_alarm", **alarm)
    assert not home.writes
    assert await home.act("set_alarm", **alarm, confirm_slot_overwrite=True) == table(["071e1f03"])
    assert await home.act("set_alarm", enabled=False) == table()


async def test_alarm_refusals(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    alarm = {"enabled": True, "time": "07:30", "weekdays": WEEK, "mattress_side": "left"}
    for change, reason in (
        ({"weekdays": []}, "at least one weekday"),
        ({"slot": 6}, ""),
        ({"mattress_side": "both"}, ""),
    ):
        with pytest.raises(ServiceValidationError, match=reason):
            await home.act("set_alarm", **{**alarm, **change})
    del alarm["mattress_side"]
    with pytest.raises(ServiceValidationError, match="left or right side"):
        await home.act("set_alarm", **alarm)
    home.push(b"\x19\x04")
    with pytest.raises(ServiceValidationError, match="Child mode is on"):
        await home.act("set_alarm", **alarm, mattress_side="left")
    assert not home.writes


@pytest.mark.parametrize(("shape", "name"), [("none", "XG0B12-34-1"), ("whole", "XG0B_1")])
async def test_beds_without_alarms(hass, mock_bleak_client, monkeypatch, shape, name):
    home = await attach(hass, mock_bleak_client, monkeypatch, shape, name=name)
    with pytest.raises(ServiceValidationError):
        await home.act("set_alarm", enabled=True, time="07:30", weekdays=WEEK)
    assert not home.writes


# --- Lift safety -----------------------------------------------------------------


async def test_one_part_never_moves_while_the_others_are_unknown(
    hass, mock_bleak_client, monkeypatch
):
    bed = Bed("split")
    bed.subscribed = True  # It never reports by itself.
    monkeypatch.setattr(bed, "reports", lambda notify, **_: None)
    home = await attach(hass, mock_bleak_client, monkeypatch, bed=bed)
    for blocked in (home.number("legs_position", 50), home.press("sleepyq_left_flat")):
        with pytest.raises(ServiceValidationError, match="where its other parts are"):
            await blocked
        assert not home.writes
    # A target for every part needs no report, and afterwards the parts are known.
    assert await home.press("preset_flat") == [lift(0, 0, 0, 0)]
    assert await home.number("legs_position", 50) == [lift(0, 10, 0, 10)]


async def test_a_whole_bed_s_report_in_the_command_order(hass, mock_bleak_client, monkeypatch):
    """The app reads the head from the second value, where a split bed has the foot."""
    bed = Bed("whole")
    monkeypatch.setattr(bed, "lift_report", lambda: bytes((12, 3, 12, 3)))
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole", bed=bed)
    assert home.state("number", "back_position").state == "unknown"
    assert float(home.state("number", "legs_position").state) == 15
    with pytest.raises(ServiceValidationError, match="where its other parts are"):
        await home.number("legs_position", 50)
    assert not home.writes
    # A report that repeats our own target is no contradiction.
    monkeypatch.setattr(
        bed, "lift_report", lambda: bytes(target // 1000 for target in bed.target)
    )
    assert await home.press("preset_zero_g") == [lift(10, 20, 10, 20)]
    assert float(home.state("number", "back_position").state) == 50
    assert await home.number("legs_position", 40) == [lift(10, 8, 10, 8)]
    # The remote moved the head, which this report cannot tell from the foot.
    monkeypatch.setattr(app, "TARGET_SECONDS", -1)
    home.push(b"\x18\x10\x08\x10\x08")
    with pytest.raises(ServiceValidationError, match="where its other parts are"):
        await home.number("legs_position", 0)
    assert not home.writes
    assert home.state("number", "back_position").state == "unknown"


async def test_the_remote_takes_over_from_an_older_target(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    monkeypatch.setattr(home.bed, "lift_report", lambda: bytes((6, 2, 6, 2)))
    assert await home.number("shus_left_back_position", 100) == [lift(20, 2, 6, 2)]
    # Still on its way: the foot command keeps the head's target.
    assert await home.number("legs_position", 20) == [lift(20, 4, 6, 4)]
    # Much later the head is somewhere else, so someone else has moved it.
    monkeypatch.setattr(app, "TARGET_SECONDS", -1)
    home.push(b"\x18\x04\x04\x06\x04")
    assert await home.number("legs_position", 40) == [lift(4, 8, 6, 8)]


async def test_a_target_is_sent_even_when_the_last_report_matches(
    hass, mock_bleak_client, monkeypatch
):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole")
    monkeypatch.setattr(home.bed, "lift_report", lambda: bytes((10, 10, 10, 10)))
    await home.number("back_position", 100)
    assert await home.number("back_position", 50) == [lift(10, 2, 10, 2)]


async def _until(ready):
    async with asyncio.timeout(5):
        while not ready():
            await asyncio.sleep(0.001)


async def test_stop_between_the_two_parts(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole")
    monkeypatch.setattr(app, "TAIL_DELAY", 5)
    move = hass.async_create_task(home.press("preset_reading"))
    await _until(lambda: home.raw)
    with pytest.raises(ServiceValidationError, match="no stop command"):
        await hass.services.async_call(
            DOMAIN, "stop_all", {"device_id": home.device}, blocking=True
        )
    await move
    # The bed never got a complete frame, so it has nothing to act on.
    assert len(home.raw) == 1 and home.writes == []
    assert home.bed.target == home.bed.place
    monkeypatch.setattr(app, "TAIL_DELAY", 0)
    assert await home.press("preset_flat") == [lift(0, 0, 0, 0)]


# --- Answers and repeats -----------------------------------------------------------


async def test_stop_during_the_first_part_is_not_shown_as_done(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "none")
    write, going = home.client.write_gatt_char.side_effect, asyncio.Event()

    async def slow(*args, **kwargs):
        going.set()
        await asyncio.sleep(0.02)
        await write(*args, **kwargs)

    home.client.write_gatt_char.side_effect = slow
    change = hass.async_create_task(home.number("sleepyq_left_hip_firmness", 95))
    await going.wait()
    await home.coordinator.async_stop_command()
    await change
    assert len(home.raw) == 1
    # Cut off halfway, so the new value is never shown as set.
    assert home.state("number", "sleepyq_left_hip_firmness").state == "unknown"


async def test_a_silent_bed_gets_the_start_up_messages_once(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "none", account=ACCOUNT)
    home.bed.deaf = 100
    first = await home.run("async_refresh_diagnostics")
    assert [frame[:6] for frame in first] == ["0f0612"] * 5 + ["03024c"] + ["090813"] * 5
    assert await home.run("async_refresh_diagnostics") == []


async def test_a_silent_bed_gets_five_tries_for_every_command(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole")
    home.bed.deaf = 10
    # The app stops repeating after its first unanswered command.
    for _ in range(2):
        home.clear()
        with pytest.raises(HomeAssistantError):
            await home.press("preset_flat")
        assert home.writes == [lift(0, 0, 0, 0)] * 5
    home.bed.deaf = 2
    assert await home.press("preset_flat") == [lift(0, 0, 0, 0)] * 3


async def test_a_refused_target_is_not_sent_again_for_another_part(
    hass, mock_bleak_client, monkeypatch
):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole")
    home.bed.deaf = 5
    with pytest.raises(HomeAssistantError):
        await home.number("back_position", 100)
    assert await home.number("legs_position", 50) == [lift(4, 10, 4, 10)]


async def test_an_answer_before_the_second_part_does_not_count(
    hass, mock_bleak_client, monkeypatch
):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole")
    write, home.bed.deaf = home.client.write_gatt_char.side_effect, 5

    async def early(char, data, *, response):
        await write(char, data, response=response)
        if data.startswith(b"\xaa\x10"):
            home.push(b"\x0f\x01")

    home.client.write_gatt_char.side_effect = early
    with pytest.raises(HomeAssistantError):
        await home.press("preset_flat")
    assert len(home.writes) == 5


async def test_child_mode_that_starts_while_a_control_waits(hass, mock_bleak_client, monkeypatch):
    bed = Bed("split")
    monkeypatch.setattr(bed, "reports", lambda notify, **_: None)
    home = await attach(hass, mock_bleak_client, monkeypatch, bed=bed)
    home.push(b"\x19\x00")
    monkeypatch.setattr(app, "REPORT_WAIT", 5)
    move = hass.async_create_task(home.number("legs_position", 50))
    await asyncio.sleep(0.02)
    home.push(b"\x19\x04", b"\x18\x04\x02\x06\x02")
    with pytest.raises(ServiceValidationError, match="Child mode is on"):
        await move
    # Child mode also waits for the alarm count, which can come later than the mode.
    home.push(b"\x19\x00")
    lock = hass.async_create_task(home.switch("sleepyq_child_mode", True))
    await asyncio.sleep(0.02)
    home.push(b"\x1c\x00\x01")
    with pytest.raises(ServiceValidationError, match="every wake-up alarm"):
        await lock
    # A mode that arrives during that wait counts too.
    home.coordinator.controller.link.alarms = None
    lock = hass.async_create_task(home.switch("sleepyq_child_mode", True))
    await asyncio.sleep(0.02)
    home.push(b"\x19\x02", b"\x1c\x00\x00")
    with pytest.raises(ServiceValidationError, match="before turning on child mode"):
        await lock
    # Without a count nobody knows whether an alarm would lift the bed.
    home.push(b"\x19\x00")
    home.coordinator.controller.link.alarms = None
    monkeypatch.setattr(app, "REPORT_WAIT", 0.03)
    with pytest.raises(ServiceValidationError, match="has not reported"):
        await home.switch("sleepyq_child_mode", True)
    assert not home.writes


@pytest.mark.parametrize(
    ("switch", "report"),
    [("child_mode", b"\x19\x02"), ("child_mode", b"\x1c\x01\x00"), ("privacy", b"\x19\x04")],
)
async def test_a_mode_conflict_between_the_two_parts(
    hass, mock_bleak_client, monkeypatch, switch, report
):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole")
    write = home.client.write_gatt_char.side_effect

    async def conflict(char, data, *, response):
        await write(char, data, response=response)
        home.push(report)

    home.client.write_gatt_char.side_effect = conflict
    with pytest.raises(ServiceValidationError, match="child mode"):
        await home.switch(f"sleepyq_{switch}", True)
    assert len(home.raw) == 1 and home.bed.mode == 0


async def test_child_mode_between_the_two_parts(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole")
    write = home.client.write_gatt_char.side_effect

    async def lock(char, data, *, response):
        await write(char, data, response=response)
        home.push(b"\x19\x04")

    home.client.write_gatt_char.side_effect = lock
    with pytest.raises(ServiceValidationError, match="Child mode is on"):
        await home.press("preset_reading")
    assert len(home.raw) == 1 and home.bed.target == home.bed.place
    # A new connection that has not reported yet keeps the lock.
    home.coordinator.controller.link.mode = None
    with pytest.raises(ServiceValidationError, match="Child mode is on"):
        await home.press("preset_flat")
    assert not home.writes


async def test_only_an_accepting_answer_counts(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole")
    home.bed.deaf = 5
    task = hass.async_create_task(home.press("preset_flat"))
    await _until(lambda: home.writes)
    home.push(b"\x0f\x00")
    with pytest.raises(HomeAssistantError):
        await task
    assert len(home.writes) == 5


async def test_a_new_target_ends_the_repeats_of_an_older_one(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole")
    home.bed.deaf = 1
    old = hass.async_create_task(home.press("preset_reading"))
    await _until(lambda: home.writes)
    calls = home.client.write_gatt_char
    new = hass.async_create_task(
        hass.services.async_call(
            "button",
            "press",
            {"entity_id": home.entries["button", "preset_flat"].entity_id},
            blocking=True,
        )
    )
    with pytest.raises(HomeAssistantError):
        await old
    await new
    assert calls is home.client.write_gatt_char
    assert home.writes == [lift(20, 20, 20, 20), lift(0, 0, 0, 0)]
    assert home.bed.target == [0, 0, 0, 0]


async def test_a_lost_link_ends_the_repeats(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "whole")
    monkeypatch.setattr(app, "ANSWER_SECONDS", 5)
    home.bed.deaf = 5
    task = hass.async_create_task(home.press("preset_flat"))
    await _until(lambda: home.writes)
    home.client.is_connected = False
    home.coordinator.controller.on_disconnect()
    with pytest.raises(HomeAssistantError):
        await task
    assert len(home.writes) == 1


# --- Clock, reports and privacy ------------------------------------------------------


@pytest.mark.parametrize("name", ["XG0B12-34-0001", "XG0B_0001"])
async def test_the_clock_needs_the_users_own_number(hass, mock_bleak_client, monkeypatch, name):
    home = await attach(hass, mock_bleak_client, monkeypatch, "none", name=name)
    top_up = {"action": "air_top_up", "enabled": True, "time": "07:45", "weekdays": ["monday"]}
    with pytest.raises(ServiceValidationError):
        await home.act("sync_clock")
    frames = [
        *home.writes,
        *await home.run("async_refresh_diagnostics"),
        *await home.act("sleepyq", **top_up),
    ]
    assert frames and not any("f1" in frame for frame in frames)


@pytest.mark.parametrize("name", ["XG0B12-34-0001", "XG0B_0001"])
async def test_the_number_goes_to_the_bed_and_nowhere_else(
    hass, mock_bleak_client, monkeypatch, caplog, name
):
    caplog.set_level(logging.DEBUG)
    home = await attach(hass, mock_bleak_client, monkeypatch, "none", name=name, account=ACCOUNT)
    wire_number = "f1" + int(ACCOUNT).to_bytes(5, "big").hex()
    (frame,) = await home.act("sync_clock")
    assert wire_number in frame
    started = await home.run("async_refresh_diagnostics")
    top_up = {"action": "air_top_up", "enabled": True, "time": "07:45", "weekdays": ["monday"]}
    if home.bed.plain:
        # The plain protocol gets the clock before a schedule, as in the app.
        assert not started
        clock, schedule = await home.act("sleepyq", **top_up)
        assert wire_number in clock and schedule == "aa08c8072d0100eb"
    else:
        assert wire_number in started[0]
        assert started[1:] == ["03024c", "090813" + "00" * 6]
        assert await home.run("async_refresh_diagnostics") == []
    for text in (caplog.text, str(home.coordinator.command_trace)):
        assert ACCOUNT not in text and wire_number not in text and frame not in text
    assert redact_data(dict(home.entry.data))["sleepyq_account"] == "**REDACTED**"


async def test_reports(hass, mock_bleak_client, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    home = await attach(hass, mock_bleak_client, monkeypatch)
    values = home.coordinator.controller_state
    assert home.state("sensor", "sleepyq_left_heart_rate").state == "62"
    assert home.state("sensor", "sleepyq_right_breathing_rate").state == "18"
    words = b"".join(v.to_bytes(2, "big") for v in (20, 30, 40, 50, 60, 70, 80, 40000))
    home.push(b"\x49" + words, b"\x5c" + bytes(8) + b"\x02\x00", b"\x61\x02\x06")
    assert [values[f"sleepyq_right_{zone}_pressure"] for zone in app.ZONES] == [60, 70, 80, 0]
    assert home.state("binary_sensor", "sleepyq_left_adjusting").state == "on"
    assert home.state("binary_sensor", "sleepyq_right_adjusting").state == "off"
    assert home.state("sensor", "sleepyq_left_automatic").state == "adaptive"
    assert home.state("sensor", "sleepyq_right_automatic").state == "sleep_aid"
    home.push(b"\x05\x00\x10", b"\x14V2.0.1", b"\x15B1.4", b"\x1c\x02\x01", b"\x19\x03")
    assert home.state("sensor", "sleepyq_left_heart_rate").state == "unknown"
    assert values["sleepyq_mainboard_version"] == "V2.0.1"
    assert values["sleepyq_bluetooth_version"] == "B1.4"
    assert values["sleepyq_right_alarms"] == 1
    assert values["sleepyq_anti_snore_active"] is True and values["sleepyq_privacy"] is True
    home.push(b"\x20" + bytes((66, 12)) + bytes(23) + bytes((55, 11)))
    assert values["sleepyq_left_heart_rate"] == 66 and values["sleepyq_right_heart_rate"] == 55
    # Notifications are encrypted with a public key, so no log keeps their bytes.
    assert "aa10" not in "".join(
        record.getMessage() for record in caplog.records if "GATT notify" in record.getMessage()
    )
    shown = redact_data(dict(values))
    for key in ("sleepyq_left_heart_rate", "sleepyq_left_shoulder_pressure"):
        assert shown[key] != values[key]
    home.coordinator.controller.on_disconnect()
    assert home.state("sensor", "sleepyq_left_heart_rate").state == "unknown"


async def test_plain_reports(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "split", name="XG0B_0001")
    values = home.coordinator.controller_state
    assert (values["sleepyq_left_heart_rate"], values["sleepyq_right_heart_rate"]) == (62, 70)
    assert values["sleepyq_left_snore_strength"] == "medium"
    assert values["sleepyq_top_up"] == "12:00"
    # The plain report lists both heads first, then the foot.
    assert home.coordinator.position_data == {"back": 20, "right_back": 30, "legs": 10}


@pytest.mark.parametrize(
    ("configured", "name"), [(True, ""), (False, "XG0B12-34-0001"), (False, "XL03-34-0001")]
)
async def test_support_bundles_hide_the_shared_channel(
    hass, mock_bleak_client, monkeypatch, mock_bluetooth_service_info, configured, name
):
    home = await attach(hass, mock_bleak_client, monkeypatch, "none")
    runner = BLEDiagnosticRunner(hass, ADDRESS, coordinator=home.coordinator if configured else None)
    if not configured:
        assert not runner._private_sleepyq_channel(home.bed.notify_uuid)
        advertised = _advertise(mock_bluetooth_service_info, name)
        runner._advertisement_snapshots.append((advertised, 0))
    await runner._handle_notification(home.bed.notify_uuid, b"\xaa\x10\x15secret")
    assert runner._notifications[-1].data_hex == "**REDACTED**"
