"""Independent wire checks for both seats, clocks, release and accessory feedback."""

import pytest

from scripts import wire_store
from tests.entity_sends import wire_snapshot

FAMILY = "flexsteel_pulse"
PAGE_1 = "2a000005810901ffff00002225124b"
PAGE_2 = "2a000005810902ffff00002225124b"
SOFTWARE = "2a0000058200"


@pytest.fixture(scope="module")
def snapshot():
    return wire_store.load(family=FAMILY)


def _scenario(snapshot, variant):
    return snapshot["scenarios"][f"{FAMILY}:{variant}"]


def _commands(row, instant):
    before = row["commands"]
    return before if instant == 0 else {**before, **row["info"]["second"]["commands"]}


def _frames(row):
    assert row["status"] == "ok", row
    return [
        packet
        for _, _, mode, packet, count, _ in row["writes"]
        if mode is False
        for _ in range(count)
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_cb37_refreshes_configuration_after_a_completed_exchange(snapshot, instant):
    trace = _scenario(snapshot, "cb37")
    commands = _commands(trace, instant)
    startup = _frames(commands["connect"])
    clock = ("aa00000301081a01020503040500", "aa00000301081a07100402133805")[instant]
    assert startup == [PAGE_1, clock, SOFTWARE, PAGE_2, PAGE_1, PAGE_2]
    config_writes = [row[0] for row in commands["connect"]["writes"] if row[3] == PAGE_1]
    assert config_writes == [0, 12000]
    assert _frames(commands["sync_clock"]) == [
        ("aa00000301081a01020503041100", "aa00000301081a07100402140805")[instant]
    ]
    device = trace["info"]["device"]
    pages = [
        row[4][14:16] for row in device if row[2] == "notify" and row[4].startswith("2a00000581")
    ]
    assert pages == ["01", "02", "01", "02"]


@pytest.mark.parametrize("instant", [0, 1])
def test_cb37_does_not_conflate_readable_and_writable_roles(snapshot, instant):
    tx = _commands(_scenario(snapshot, "cb37_tx_only"), instant)
    rx = _commands(_scenario(snapshot, "cb37_rx_only"), instant)
    assert _frames(tx["connect"])[::3] == [PAGE_1, PAGE_1]
    assert all(row[2] is False for row in tx["connect"]["writes"])
    assert _frames(rx["connect"]) == []
    assert [row[2] for row in rx["connect"]["writes"]] == ["notify"]
    assert rx["sync_clock"]["intended"] == "The receiver exposes no writer for the clock frame."


@pytest.mark.parametrize("instant", [0, 1])
def test_rush_sync_setters_and_async_interlock_have_distinct_query_order(snapshot, instant):
    commands = _commands(_scenario(snapshot, "rush"), instant)
    assert _frames(commands["switch:heating_pad=off"]) == [
        "a55a7502000a0303",
        "a55a7502000a0303",
        "a55a5f02000a0103",
    ]
    assert _frames(commands["switch:air_massage=off"]) == ["a55a1e02000b0303", "a55a3402000b0103"]
    assert _frames(commands["number:ventilation_timer=0"]) == [
        "a55a3102010d050300",
        "a55a4902000d0103",
    ]
    assert _frames(commands["rush:cool_with_heat_active"]) == [
        "a55a6002000a0203",
        "a55a5f02000a0103",
        "a55a7502000a0303",
        "a55a7502000a0303",
        "a55a4902000d0103",
        "a55a7602000d0203",
    ]
    assert _frames(commands["rush:heat_level_with_cool_active"]) == [
        "a55a6302000d0303",
        "a55a6302000d0303",
        "a55a5f02000a0103",
        "a55a7002010a060332",
    ]
    stopped_home = _frames(commands["home:stop_while_waiting"])
    assert stopped_home[-1] == "a55a08020002f002"
    assert all(frame[10:14] != "0209" for frame in stopped_home)


@pytest.mark.parametrize("instant", [0, 1])
def test_left_and_right_releases_preserve_address_and_old_motion_frames(snapshot, instant):
    left = _commands(snapshot["scenarios"][FAMILY], instant)
    right = _commands(_scenario(snapshot, "audio"), instant)
    assert _frames(left["cover:recline_open"])[::19] == ["a55aaf0100020102", "a55aaf0100020102"]
    assert _frames(left["cover:recline_open"])[-1] == "a55aae010002f002"
    for name in ("lease:expire", "lease:stop"):
        frames = _frames(right[name])
        assert len(frames) > 25
        assert all(frame[6:8] == "02" for frame in frames)
        assert frames.count("a55a08020002f002") == 1
        assert frames[-1] == "a55a08020002f002"


@pytest.mark.parametrize("instant", [0, 1])
def test_startup_version_query_waits_for_a_full_hold_and_release(snapshot, instant):
    trace = _scenario(snapshot, "ashley_early_version")
    commands = _commands(trace, instant)
    movement = commands["cover:recline_open"]
    assert _frames(movement) == ["a55aaf0100020102"] * 20 + ["a55aae010002f002"]
    assert [(write[0], *write[4:]) for write in movement["writes"]] == [(0, 20, 50), (1000, 1, 0)]
    version_query = commands["background"]["writes"]
    assert [(row[0], row[3]) for row in version_query] == [(1064, "a55a290100011603")]
    assert movement["at_ms"] + movement["writes"][-1][0] < version_query[0][0]
    source = trace["info"]
    second = source["second"]
    received = list(second.get("device", source["device"])) if instant else source["device"]
    if instant:
        for index, event in second.get("device_changes", []):
            received[index] = event
    assert received[1][:3] == [1071, 24, "notify"]
    assert received[1][4][10:14] == "0116"


async def test_file_only_replay_rejects_changed_sonic_state(snapshot):
    from copy import deepcopy

    unaltered = _scenario(snapshot, "dot_sonic")
    changed = deepcopy(unaltered)
    report = next(
        row for row in changed["info"]["device"]
        if row[2] == "notify" and row[4][6:8] == "01"
    )
    assert report[4][18:20] == "02"
    report[4] = report[4][:18] + "03" + report[4][20:]
    small = {**snapshot, "scenarios": {f"{FAMILY}:dot_sonic": changed}}
    failures = await wire_snapshot().replay(small, [f"{FAMILY}:dot_sonic"], require_full=True)
    assert f"{FAMILY}:dot_sonic" in failures


@pytest.mark.parametrize("instant", [0, 1])
def test_stop_uses_recalled_seat_and_reconnect_restores_selected_seat(snapshot, instant):
    commands = _commands(_scenario(snapshot, "audio"), instant)
    recall = _frames(commands["preset:right_then_select_left"])
    assert "a55aff020102110200" in recall
    assert recall[-1] == "a55a8401000c0103"
    assert _frames(commands["preset:stop_original_seat"]) == ["a55a08020002f002"]

    assert commands["fault:link_loss"]["status"] == "error"
    assert commands["fault:link_loss"]["intended"]
    startup = _frames(commands["reconnect:fault:link_loss"])
    assert startup == [
        "a55ab30200010103",
        "a55a5f02000a0103",
        "a55a3402000b0103",
        "a55a2202000c0103",
        "a55a8f0200011603",
    ]
    assert _frames(commands["after_reconnect:recline"]) == [
        *(["a55a360200020202"] * 20),
        "a55a08020002f002",
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_home_turns_off_commanded_sonic_and_waits_without_confirmation(snapshot, instant):
    audio = _scenario(snapshot, "audio")
    first_report = next(
        row[4] for row in audio["info"]["device"] if row[2] == "notify" and row[4][10:14] == "0c01"
    )
    assert first_report[16:18] == "00"
    home = _commands(audio, instant)["sonic:on_then_home"]
    assert _frames(home)[:3] == ["a55aef01000c0603", "a55afa01000c0703", "a55a070100020902"]
    off_ms, travel_ms = (row[0] for row in home["writes"][1:3])
    assert 1000 <= travel_ms - off_ms < 1050
    assert home["writes"][-1][0] - travel_ms == 100


@pytest.mark.parametrize("instant", [0, 1])
def test_minimum_recline_hold_keeps_its_full_movement_window(snapshot, instant):
    commands = _commands(_scenario(snapshot, "audio"), instant)
    hold = commands["hold:recline_minimum"]
    assert _frames(hold) == ["a55aaf0100020102", "a55aaf0100020102", "a55aae010002f002"]
    movement, release = hold["writes"]
    assert movement[4:] == [2, 50]
    assert release[0] - movement[0] == 100


@pytest.mark.parametrize("instant", [0, 1])
def test_kuka_levels_apply_before_fresh_feedback(snapshot, instant):
    kuka = _commands(_scenario(snapshot, "kuka"), instant)
    assert _frames(kuka["kuka:game_then_channel"]) == [
        "a55a7f02070c230301084600020000",
        "a55a9f02070c230302083264026464",
        "a55af602030c1e03021964",
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_wire_palliser_only_exposes_complete_saves(snapshot, instant):
    commands = _commands(_scenario(snapshot, "palliser"), instant)
    assert {key for key in commands if key.startswith("button:flexsteel_save_")} == {
        "button:flexsteel_save_2",
        "button:flexsteel_save_3",
    }
    assert _frames(commands["button:flexsteel_save_2"]) == ["05020000100000", "05020000200000"]
    assert _frames(commands["button:flexsteel_save_3"]) == ["05020000100000", "05020000400000"]
    for slot in (1, 4):
        assert commands[f"memory_program_{slot}"]["intended"]
        assert commands[f"memory_program_{slot}"]["writes"] == []


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("model", "keep"),
    (
        ("f23", True), ("cb254206", True), ("cb254257", True), ("kneading", True),
        ("f23_not_star", False), ("f23_read_error", False), ("f23_no_manufacturer", False),
    ),
)
def test_f23_startup_and_clock_while_revision_is_read(snapshot, instant, model, keep):
    trace = _scenario(snapshot, model)
    commands = _commands(trace, instant)
    clock = ("5a14074a010205030405a5", "5a14074a071004021338a5")[instant]
    assert _frames(commands["connect"]) == (["5a0b00a5"] if keep else []) + [clock]
    assert _frames(commands["sync_clock"]) == [clock]
    connect, sync = commands["connect"], commands["sync_clock"]
    startup_ticks = [row[0] for row in connect["writes"] if row[2] is False]
    assert startup_ticks == ([0, 50] if keep else [0])
    assert sync["at_ms"] + sync["writes"][0][0] - connect["at_ms"] - startup_ticks[-1] == 50
    read = [str(row[1]).split("-")[0] for row in commands["connect"]["writes"] if row[2] == "read"]
    assert read == (["00002a28"] if model == "f23_no_manufacturer" else ["00002a28", "00002a29"])
    assert any(
        row[2:5] == ["value", "00002a28-0000-1000-8000-00805f9b34fb", "313735"]
        for row in trace["info"]["device"]
    )


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(("model", "tx", "rx"), [
    ("desk_bt", "6e400002", "6e400003"), ("dot_desk", "00001001", "00001002"),
])
def test_desk_startup_reaches_two_ticks_and_both_reports(snapshot, instant, model, tx, rx):
    trace = _scenario(snapshot, model)
    connect = _commands(trace, instant)["connect"]
    assert _frames(connect) == ["0000aa1000000055"] * 2
    subscribe, movement = connect["writes"]
    assert subscribe[1].startswith(rx) and subscribe[2] == "notify"
    assert movement[1].startswith(tx) and movement[4:] == [2, 50]
    assert [row[4] for row in trace["info"]["device"] if row[2] == "notify"] == [
        "aa0a003701", "aa0a003701",
    ]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("model", ("cb25_star", "cb254202", "elevate"))
def test_star_base_keeps_once_and_does_not_set_a_clock(snapshot, instant, model):
    trace = _scenario(snapshot, model)
    commands = _commands(trace, instant)
    assert _frames(commands["connect"]) == ["5a0b00a5"]
    assert commands["sync_clock"]["intended"]
    assert not commands["sync_clock"]["writes"]


@pytest.mark.parametrize("instant", [0, 1])
def test_cb37_page_zero_uses_only_secondary_mask_bits(snapshot, instant):
    trace = _scenario(snapshot, "cb37_page_zero")
    commands = _commands(trace, instant)
    startup = _frames(commands["connect"])
    assert startup[0] == PAGE_1
    assert startup[2:] == [SOFTWARE, PAGE_2, PAGE_1, PAGE_2]
    assert startup.count(PAGE_1) == 2
    pages = [
        row[4][14:16] for row in trace["info"]["device"]
        if row[2] == "notify" and row[4].startswith("2a00000581")
    ]
    assert pages == ["00", "02", "00", "02"]
