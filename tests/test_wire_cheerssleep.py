"""Independent wire examples from the frozen com.cheers.sleep v2.7.0 (40) report."""

from collections import defaultdict
from dataclasses import replace

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.cheerssleep import CheersSleep, build

_SERVICE = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"
_P1 = {14, 16, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 57}
_LIGHT = "ee010500020000"
_RELEASE = "ee01050000000000c0"
_STOP = "ee01054000000000c0"
_BURST_TIMES = [0, 107, 214, 321, 428, 535]


async def test_requires_the_writable_bed_service_and_notify_characteristic() -> None:
    scenario, layout = wire_inputs.case("cheerssleep:45")
    route = Route("cheerssleep", None, "unrelated label", layout, scenario.entry_data)
    assert build(route) is not None
    assert build(replace(route, variant="other")) is None
    assert build(replace(route, entry_data={"product_type": "324"})) is None
    assert build(replace(route, layout={"services": {"other": [_WRITE, _NOTIFY]}})) is None
    assert build(replace(route, layout={"services": {_SERVICE: [_WRITE, _NOTIFY]}})) is not None
    layout["properties"] = {"*": ["notify", "write"], _NOTIFY: []}
    assert build(route) is None
    layout["properties"][_NOTIFY] = ["indicate"]
    assert build(route) is None
    layout["properties"] = {_WRITE: ["write-without-response"], _NOTIFY: ["notify"]}
    assert build(route) is None
    refused = await wire_snapshot.capture_scenario(scenario, layout, family="cheerssleep")
    for delta in ({}, refused["second"]["commands"]):
        rows = {**refused["commands"], **delta}
        assert rows["connect"]["error"] == "ConnectionError"
        assert (
            rows["connect"]["detail"]
            == "CheersSleep requires its writable and notifying bed characteristics"
        )
        assert not any(row.get("writes") for row in rows.values())


def test_receiver_checks_command_bytes_and_applies_press_edges() -> None:
    reports: list[bytes] = []

    def notify(uuid: str, frame: bytes) -> None:
        assert uuid == _NOTIFY
        reports.append(frame)

    scenario, layout = wire_inputs.case("cheerssleep:141")
    recipe = build(Route("cheerssleep", None, "arbitrary label", layout, scenario.entry_data))
    assert recipe is not None and isinstance(recipe.bed, CheersSleep)
    bed = recipe.bed
    with pytest.raises(ValueError, match="Wrong service"):
        bed.respond_gatt("subscribe", "other", _NOTIFY, b"", 0, notify)
    bed.respond_gatt("subscribe", _SERVICE, _NOTIFY, b"", 0, notify)

    def write(*frames: str) -> None:
        for frame in frames:
            bed.respond("write", _WRITE, bytes.fromhex(frame), 0, notify)

    def burst(key: str, release: str) -> None:
        write(*([key] * 3 + [release] * 3))

    write("eeb001aac0")
    assert reports.pop().hex() == "eeb000aa000002030201"  # Report's B0 parser example.
    write("eeb001bbc0")
    assert reports.pop().hex() == "eeb000bb000002030200"
    press, release = "ee010500020000bbc0", "ee010500000000bbc0"
    write(press, press)
    with pytest.raises(ValueError, match="Early release"):
        write(release)
    write(press, release, release)
    with pytest.raises(ValueError, match="Incomplete P2 release"):
        write("eeb001bbc0")
    write(release)
    assert [frame.hex() for frame in reports] == ["eeb000bb000002030201"]
    burst("ee020506050000bbc0", "ee0205aa000000bbc0")  # Report vector P2-save1-right.
    burst("ee010500010000aac0", "ee010500000000aac0")
    assert bed.recalled is None
    burst("ee010500010000bbc0", "ee010500000000bbc0")
    assert bed.recalled == (0xBB, 1)
    with pytest.raises(ValueError, match="Unsupported P2 key"):
        write("ee010500000400aac0")  # Motor 6 from model 174 does not belong to 141.
    write("ee010500000015aac0")  # Report vector P2-all-three-left.
    with pytest.raises(ValueError, match="without release"):
        bed.respond("before", "-", b"", 328, notify)
    with pytest.raises(ValueError, match="matching release"):
        write("eeb001aac0")
    with pytest.raises(ValueError, match="matching release"):
        write("ee010500000000aac0")
    write(_RELEASE)
    bed.respond("before", "-", b"", 335, notify)


def test_position_500i_side_keys_change_the_shared_d0_lamp() -> None:
    bed = CheersSleep(172)
    reports: list[bytes] = []

    def notify(_uuid: str, frame: bytes) -> None:
        reports.append(frame)

    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    for side, peer, expected in (("aa", "bb", 0), ("bb", "aa", 1)):
        for frame in (
            *([f"ee010500020000{side}c0"] * 3),
            *([f"ee010500000000{side}c0"] * 3),
            f"eed001{peer}c0",
        ):
            bed.respond("write", _WRITE, bytes.fromhex(frame), 0, notify)
        assert [(r[1], r[3], r[16]) for r in reports] == [
            (0xD0, int(side, 16), expected),
            (0xD0, int(peer, 16), expected),
        ]
        reports.clear()


def test_p1_latched_press_release_rollover_and_irregular_right_massage() -> None:
    bed = CheersSleep(52)

    def unexpected_report(uuid: str, frame: bytes) -> None:
        pytest.fail(f"Unexpected report for legacy write: {uuid} {frame.hex()}")

    bed.respond("subscribe", _NOTIFY, b"", 0, unexpected_report)

    def write(frame: str, at: int) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), at, unexpected_report)

    write("0201016400000000", 0)
    for frame, at in (
        ("0201016400000000", 107),  # P1 sends once per press.
        ("0301006400000000", 119),
        ("0301036400000000", 240),  # Other side.
        ("0301012400000000", 240),
    ):
        with pytest.raises(ValueError, match="delayed P1 release"):
            write(frame, at)
    with pytest.raises(ValueError, match="serial"):
        write("0401006400000000", 240)
    write("0301006400000000", 240)
    write("0401012400000000", 250)  # Frozen right wave intensity vector, command 2401.
    write("0501010544332211", 257)
    assert (bed.rgb, bed.brightness) == (bytes.fromhex("112233"), 68)
    write("010301110a000000", 264)
    with pytest.raises(ValueError, match="after 500 ms"):
        write("06010f0544332211", 763)
    write("06010f0544332211", 764)
    for serial in range(7, 256):
        write(f"{serial:02x}01010000000000", 764 + serial * 7)
    write("0001010000000000", 764 + 256 * 7)
    with pytest.raises(ValueError, match="Unsupported P1 command 0241"):
        write("0101410200000000", 764 + 257 * 7)


type _Writes = dict[str, list[tuple[int, str]]]


def _check_leases(model: int, rows: dict, writes: _Writes) -> None:
    legacy = model in _P1
    for end, ended in (("expire", 2000), ("stop", 1375)):
        row = rows[f"lease:{end}"]
        assert row["call"]["mode"] == ("latched" if legacy else "stream")
        assert row["call"]["renew_after_ms"] == 750 and row["call"]["duration_ms"] == 1250
        assert row["ended_ms"] == ended
        frames = writes[f"lease:{end}"]
        if legacy:
            if model in (14, 16):
                press, release = "01100100000000", "01010000000000"
            elif model in (51, 52):
                press, release = "01016400000000", "01006400000000"
            else:
                press, release = "01010100000000", "01000100000000"
            serial = int(frames[0][1][:2], 16)
            expected = [(0, press), (ended + 120, release)]
            if end == "stop":
                expected.append((ended + 127, "01010000000000"))
            assert row["before_release"] == 1
            assert frames == [
                (at, f"{(serial + i) % 256:02x}{data}") for i, (at, data) in enumerate(expected)
            ]
        else:
            side = "aa" if model in (140, 141, 172) else "00"
            held = [(at, f"ee010500000001{side}c0") for at in range(0, ended, 107)]
            assert row["before_release"] == len(held)
            cleanup = [(ended, _RELEASE)]
            if end == "stop":
                cleanup.append((ended + 7, f"ee010540000000{side}c0"))
            assert frames == held + cleanup


def _check_legacy(sid: str, model: int, stream: wire_contract.Timeline, writes: _Writes) -> None:
    if model in (45, 53):
        attempts = 20 if sid == "cheerssleep" else 1
        assert writes["connect"] == [
            (120 + 127 * i, f"{i + 1:02x}07000000000000") for i in range(attempts)
        ]
        assert writes["head_up"] == [
            (0, f"{attempts + 2:02x}01010100000000"),
            (1120, f"{attempts + 3:02x}01000100000000"),
        ]
        reports = [
            [0, 1, "notify", _NOTIFY, "01870f481200000205", 0],
            [0, 1, "notify", _NOTIFY, "028800fffe00000000", 0],
        ]
        if attempts == 1:
            reports.append([127, 2, "notify", _NOTIFY, "0189020000000001", 0])
        assert stream.device == reports
        for event, side, on_bed, heart, breath in (
            (1, "left", True, 72, 18),
            (2, "right", False, 0, 0),
        ):
            for key, reading in (("on_bed", on_bed), ("heart", heart), ("breath", breath)):
                assert [
                    0,
                    event,
                    "state",
                    f"cheerssleep_{side}_{key}",
                    reading,
                ] in stream.published
    else:
        assert not stream.device
    if model == 53:
        assert writes["sleep:snore"] == [(0, "0103031101000000")]
        assert writes["sleep:out_of_bed"] == [(0, "0203021100000000")]
    if model == 46:
        for key, delay, color, setting in (
            ("rgb", 200, "44332211", "010301110a000000"),
            ("white", 150, "44ffffff", "0203011178000000"),
        ):
            ((at, preview),) = writes[f"light:{key}_preview"]
            config, (save_at, saved) = writes[f"light:{key}_commit"]
            assert (at, preview[2:]) == (delay, f"010105{color}")
            assert config == (0, setting)
            assert (save_at, saved[2:]) == (507, f"010f05{color}")
            assert int(saved[:2], 16) == int(preview[:2], 16) + 1
    if model in (51, 52):
        for action, press, stop in (
            ("hold", "0464", "0364"),
            ("back_down", "0564", "0364"),
            ("all_up", "5664", "5564"),
            ("all_down", "5764", "5564"),
            ("lumbar_up", "0a64", "0964"),
            ("lumbar_down", "0b64", "0964"),
            ("legs_up", "0d64", "0c64"),
            ("legs_down", "0e64", "0c64"),
        ):
            assert [(at, f[4:8]) for at, f in writes[f"right:{action}"]] == [
                (0, press),
                (620, stop),
            ]
        assert writes["right:save"][0][1][2:] == "01486500000000"
        assert writes["right:recall"][0][1][2:] == "01386500000000"
        assert [f[4:8] for _, f in writes["right:memory_2"]] == ["4965", "3965"]
    if model == 51:
        assert [f[4:8] for _, f in writes["right:presets"]] == ["2165", "2265", "2365", "0100"]
    if model in (47, 50, 52, 54, 55):
        off = "3302" if model == 52 else "0002"
        assert " ".join(f[4:8] for _, f in writes["massage:cycle"]) == (
            f"2102 2202 2002 2902 2a02 2802 3102 {off} 0102 0202 0302 2301 0402 0502 0602 2401"
        )
    if model == 52:
        assert [f[2:] for _, f in writes["right:wave"]] == ["01500200000000", "01012400000000"]
        assert " ".join(f[4:8] for _, f in writes["right:cycle"]) == (
            "4202 4002 0124 4902 4a02 4802 5102 5302 0702 0802 0902 3301 0a02 0b02 0c02 3401"
        )


def _check_reports(
    model: int, stream: wire_contract.Timeline, rows: dict, writes: _Writes, interrupted: dict
) -> None:
    side = "aa" if model in (140, 141) else "00"
    shared = model in {145, 153, 154, 169, 170, 171, 172, 173, 174, 179}
    query = "eed00100c0" if shared else f"eeb001{side}c0"
    assert writes["connect"] == ([(0, query), (7, query)] if shared else [(0, query)])
    changes = []
    for event, (at, trigger, kind, uuid, report, _) in enumerate(stream.device, 1):
        if kind == "disconnect":
            assert model == 172
            continue
        source = stream.operations[trigger - 1]
        assert (kind, uuid, at) == ("notify", _NOTIFY, source.at_ms + 7)
        assert trigger not in interrupted
        assert report[:4] == query[:4]
        assert report[6:8] == source.payload[-2:-1].hex()
        state = "under_bed_lights_on"
        if not shared and report[6:8] in ("aa", "bb"):
            state += "_left" if report[6:8] == "aa" else "_right"
        enabled = report[-2:] == "01"
        assert [at, event, "state", state, enabled] in stream.published
        if source.command in ("lights_toggle", "lights_on", "lights_off"):
            changes.append((source.command, at - rows[source.command]["at_ms"], enabled))
    at = 328 if model in (153, 154, 169) else 7
    assert changes == [
        ("lights_toggle", at, False),
        ("lights_on", at, True),
        ("lights_off", at, False),
    ]
    for name, _, _ in changes:
        release = "ee0205aa00000000c0" if shared and model != 179 else f"ee010500000000{side}c0"
        frames = [f"{_LIGHT}{side}c0"] * 3 + [release] * 3
        assert writes[name] == list(zip(_BURST_TIMES, frames, strict=True))

    if model == 135:
        assert writes["preset_flat:interrupted_burst"] == list(
            zip(
                [0, 107, 214, 260, 267],
                ["ee01050800000000c0"] * 3 + [_RELEASE, _STOP],
                strict=True,
            )
        )
        assert writes["memory_recall_2:after_interruption"] == list(
            zip(_BURST_TIMES, ["ee01050004000000c0"] * 3 + [_RELEASE] * 3, strict=True)
        )
    if model in (135, 145):
        for name in ("light:missing_report", "light:missing_off_report"):
            missing = rows[name]
            assert missing["error"] == "ServiceValidationError" and missing["intended"]
            assert writes[name] == [(0, query)]
            assert not any(
                stream.operations[event[1] - 1].command == name for event in stream.device
            )
        assert writes["light:recover_report"][0] == (0, query)
        assert writes["light:recover_report"][1] == (7, f"{_LIGHT}00c0")
        assert rows["light:already_on"]["status"] == "no_writes"
        assert writes["light:unconfirmed"] == writes["lights_toggle"]
        assert not any(
            stream.operations[event[1] - 1].command == "light:unconfirmed"
            for event in stream.device
        )
        for name in ("light:pending_on", "light:pending_off"):
            assert rows[name]["error"] == "ServiceValidationError" and rows[name]["intended"]
            assert not writes[name]
        assert writes["light:confirm"] == writes["light:recover_report"]
        assert [event[4][-2:] for event in stream.device[-2:]] == ["00", "01"]


def _check_split(model: int, stream: wire_contract.Timeline, writes: _Writes) -> None:
    assert writes["right:hold"] == [
        *((t, "ee010500000001bbc0") for t in range(0, 500, 107)),
        (500, _RELEASE),
    ]
    for name, key, release in (
        ("flat", "ee010508000000bbc0", "ee010500000000bbc0"),
        ("save", "ee020506050000bbc0", "ee0205aa000000bbc0"),
        ("recall", "ee010500010000bbc0", "ee010500000000bbc0"),
    ):
        assert writes[f"right:{name}"] == list(
            zip(_BURST_TIMES, [key] * 3 + [release] * 3, strict=True)
        )
    assert [f for _, f in writes["right:memory_2"]] == (
        ["ee020506060000bbc0"] * 3
        + ["ee0205aa000000bbc0"] * 3
        + ["ee010500040000bbc0"] * 3
        + ["ee010500000000bbc0"] * 3
    )
    if model in (140, 172):
        # The second Zero gravity tap is a single side-specific STOP.
        assert [f for _, f in writes["right:presets"]][::6] == [
            "ee010500008000bbc0",
            "ee010500004000bbc0",
            "ee010500001000bbc0",
            "ee010540000000bbc0",
        ]
    if model == 141:
        assert writes["right:status"] == [(0, "eeb001bbc0")]
        assert stream.device[-1][4] == "eeb000bb000002030200"
        initial = {key: value for at, _, _, key, value in stream.published if at == 7}
        assert initial["cheerssleep_head_massage_left"] == 3
        assert initial["cheerssleep_foot_massage_left"] == 2
        assert initial["cheerssleep_massage_mode_left"] == 1
        assert "cheerssleep_massage_mode_right" not in initial


def _check_speaker_and_sonic(
    model: int, stream: wire_contract.Timeline, rows: dict, writes: _Writes
) -> None:
    as_layout = model in (153, 154, 169)
    tracks = (
        ("ee02050b00000000c0", "ee02050b00010000c0")
        if as_layout
        else ("ee01050000000f00c0", "ee01050000003300c0")
    )
    assert [f for _, f in writes["speaker:tracks"]] == [
        frame for key in tracks for frame in [key] * 3 + ["ee0205aa00000000c0"] * 3
    ]
    if as_layout:
        # AS position-page light (byte 8) and RGB-panel light (byte 16) can differ.
        assert stream.device[0][4] == "eed0000011223364000000000000000001"
        for action, value in (("speaker:play", True), ("speaker:pause", False)):
            assert (rows[action]["at_ms"] + 549, value) in {
                (at, state)
                for at, _, _, key, state in stream.published
                if key == "cheerssleep_playing"
            }
    if model in (171, 174):
        neck = "0040" if model == 171 else "0400"
        assert writes["hold_head_up"][0] == (0, f"ee01050000{neck}00c0")
        assert writes["hold_head_up"][-1] == (1000, _RELEASE)
        assert "hold_all_up" not in rows
    # OBS-098-01 identifies the ZZ icon. OBS-098-02 corrects the 500I release.
    if model == 171:
        assert writes["preset_anti_snore"] == list(
            zip(_BURST_TIMES, ["ee01050000800000c0"] * 3 + [_RELEASE] * 3, strict=True)
        )
    if not as_layout:
        assert [f for _, f in writes["button:cheerssleep_play_pause"]] == (
            ["ee0105000000c300c0"] * 3 + ["ee0205aa00000000c0"] * 3
        )
        if model == 172:
            assert writes["hold_sonic_switch"][-1] == (1000, _RELEASE)
        else:
            assert writes["hold_sonic_switch"][-2:] == [
                (1000, _RELEASE),
                (1207, "eed00100c0"),
            ]


def _check_500i(stream: wire_contract.Timeline, rows: dict, writes: _Writes) -> None:
    assert stream.device[0][4] == "eed00000112233640132463c2100000001"
    assert writes["right:status"] == [(0, "eed001bbc0")]
    initial = {key: value for at, _, _, key, value in stream.published if at == 7}
    assert initial["cheerssleep_massage_mode_left"] == 1
    assert initial["cheerssleep_massage_mode_right"] == 2
    assert initial["cheerssleep_sonic_level"] == 60
    assert writes["light_level_100"] == list(
        zip(
            _BURST_TIMES,
            ["ee02050a64000000c0"] * 3 + ["ee0205aa00000000c0"] * 3,
            strict=True,
        )
    )
    readback = {
        key: value
        for at, _, _, key, value in stream.published
        if at == rows["light:readback"]["at_ms"] + 7
    }
    assert readback["under_bed_lights_rgb"] == [255, 128, 0]
    assert readback["light_level"] == 100
    volume = [value for _, _, _, key, value in stream.published if key == "cheerssleep_volume"]
    assert volume[-1] == 37
    fault = rows["fault:link_loss"]
    assert fault["error"] == "ConnectionError" and fault["elapsed_ms"] == 214
    assert writes["fault:link_loss"] == writes["right:hold"][:2]
    lost = fault["at_ms"] + 155
    assert stream.device[-3] == [
        lost,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert [
        lost,
        len(stream.device) - 2,
        "state",
        "cheerssleep_volume",
        None,
    ] in stream.published
    assert writes["reconnect:fault:link_loss"] == writes["connect"]
    assert all(event[-1] == 1 for event in stream.device[-2:])
    assert writes["after_reconnect:hold"] == writes["right:hold"]


def _check_p3(sid: str, model: int, instant: int, case: dict, stream: wire_contract.Timeline) -> None:
    tx, rx = (
        ("00003588-0000-1000-8000-00805f9b34fb", "00003589-0000-1000-8000-00805f9b34fb")
        if sid.endswith("_extended") else (_WRITE, _NOTIFY)
    )
    rows = dict(wire_contract.ordered(case["commands"], case["info"]["second"]["commands"] if instant else {}))
    assert stream.operations[0] == (0, "connect", rx, "notify", b"")
    writes: _Writes = defaultdict(list)
    for op in stream.operations:
        if op.kind is True and op.command != "background":
            assert op.characteristic == tx
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    connect = ["eed00100c0"] if model in (288, 293) else ["eeb00100c0"]
    if model == 289:
        connect.append("eed00100c0")
    assert [frame for _, frame in writes["connect"]] == connect
    assert not case["info"]["time_controls"]
    assert all(row[2] != "position" for row in stream.published)
    motor = {
        288: "10000000", 289: "10000000", 292: "04000000",
        293: "04000000", 294: "01000040",
    }.get(model, "01000000")
    for end, ended in (("expire", 2000), ("stop", 1375)):
        lease = f"lease:{end}"
        assert rows[lease]["ended_ms"] == ended
        assert rows[lease]["call"]["mode"] == "stream"
        assert rows[lease]["call"]["renew_after_ms"] == 750
        assert writes[lease] == (
            [(at, f"ee0105{motor}00c0") for at in range(0, ended, 100)]
            + [(ended, _RELEASE)] + ([(ended + 7, _RELEASE)] if end == "stop" else [])
        )
    if model == 294:
        assert writes["right:recall_2"] == [(0, "ee02050802000000c0")]
        assert writes["right:save_2"] == [(0, "ee02050602000000c0")]
        assert writes["right:all_up"][0] == (0, "ee01054400000000c0")
    if model in (288, 289, 293):
        writes_rgb = [frame for _, frame in writes["light:color_while_lit"]]
        writes_level = [frame for _, frame in writes["light:brightness_while_lit"]]
        stop = ["ee0205aa00000000c0"] * 3
        assert writes_rgb == (["ee02050511223300c0"] * 3 + stop if model == 293 else ["ee02050511223300c0"])
        assert writes_level == (["ee02050a64000000c0"] * 3 + stop if model == 293 else ["ee02050a64000000c0"])
    if model == 293:
        assert writes["button:cheerssleep_sonic_switch"] == [(3000, "ee01050c0c000000c0")]
        assert writes["button:cheerssleep_play_pause"] == [(0, "ee0105c300000000c0"), (120, _RELEASE)]
        assert writes["speaker:next"] == [(0, "ee01053300000000c0"), (120, _RELEASE)]
        assert writes["speaker:previous"] == [(0, "ee01050f00000000c0"), (120, _RELEASE)]
        background = [op.payload.hex() for op in stream.operations if op.command == "background"]
        assert _RELEASE in background and "eed00100c0" in background


@pytest.mark.parametrize("instant", (0, 1))
def test_leases_and_both_clock_instants_for_every_catalog_case(instant: int) -> None:
    fixture = wire_store.load(family="cheerssleep")
    assert len(fixture["scenarios"]) == 48
    for sid, case in fixture["scenarios"].items():
        wire_store.require_full(case)
        info = case["info"]
        model = int(info["setup"]["entry_data"]["product_type"])
        stream = wire_contract.timeline(case, fixture["chars"], instant)
        if model >= 288:
            _check_p3(sid, model, instant, case, stream)
            continue
        rows = dict(
            wire_contract.ordered(
                case["commands"],
                info["second"]["commands"] if instant else {},
            )
        )
        writes: _Writes = defaultdict(list)
        second = info["second"] if instant else {}
        interrupted = dict(second.get("interrupted_writes", info.get("interrupted_writes", ())))
        assert stream.operations[0] == (0, "connect", _NOTIFY, "notify", b"")
        for ordinal, op in enumerate(stream.operations, 1):
            if op.kind in ("notify", "unnotify"):
                assert op.characteristic == _NOTIFY
            else:
                assert op.kind is True and op.characteristic == _WRITE
                if ordinal in interrupted:
                    # An attempted refresh at the deadline can be cancelled
                    # before delivery. The next write must release the key.
                    assert interrupted[ordinal] == op.at_ms
                    assert op.payload == stream.operations[ordinal - 2].payload
                    following = stream.operations[ordinal]
                    assert following.command == op.command
                    if model in _P1:
                        assert following.at_ms == op.at_ms + 120
                        assert following.payload[0] == (op.payload[0] + 1) % 256
                        if op.command == "hold_back_up":
                            assert following.payload[2:4].hex() == "0001"
                        if op.command == "button:cheerssleep_all_down":
                            assert following.payload[2:4].hex() == "0100"
                    else:
                        assert (following.at_ms, following.payload.hex()) == (op.at_ms, _RELEASE)
                    continue
                writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

        assert not info["time_controls"]
        assert all(row[2] != "position" for row in stream.published)
        _check_leases(model, rows, writes)
        if model in _P1:
            _check_legacy(sid, model, stream, writes)
        elif model in (134, 137, 142, 175):
            assert not writes["connect"] and not stream.device
        else:
            _check_reports(model, stream, rows, writes, interrupted)
            if model in (140, 141, 172):
                _check_split(model, stream, writes)
            if model in (145, 153, 154, 169, 170, 171, 172, 173, 174, 179):
                _check_speaker_and_sonic(model, stream, rows, writes)
            if model == 172:
                _check_500i(stream, rows, writes)


async def test_replay_rejects_the_initial_d0_report_after_reconnect() -> None:
    fixture = wire_store.load(family="cheerssleep")
    sid = "cheerssleep:172"
    assert await wire_snapshot.replay(fixture, [sid], require_full=True) == {}
    reports = fixture["scenarios"][sid]["info"]["device"]
    assert reports[-1][4] != reports[0][4]
    reports[-1][4] = reports[0][4]
    failures = await wire_snapshot.replay(fixture, [sid], require_full=True)
    assert "published at" in failures[sid]
