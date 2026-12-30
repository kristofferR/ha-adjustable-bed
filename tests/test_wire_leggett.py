"""Independent LP Control, LP Comfort and L&P app wire examples."""

from __future__ import annotations

from dataclasses import dataclass, replace

import pytest

from scripts import wire_beds, wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds.leggett import build
from tests.richmat_key_tables import all_off

TX = "45e25101-3171-4cfc-ae89-1d83cf8d8071"
ACK = "45e25102-3171-4cfc-ae89-1d83cf8d8071"
STATE = "45e25103-3171-4cfc-ae89-1d83cf8d8071"
KEY = "62741525-52f9-8864-b1ab-3b3a8d65950b"
LED = "62741625-52f9-8864-b1ab-3b3a8d65950b"
SETTINGS = "90311625-25fa-3346-12ef-3cfb7a2556ac"
SETTINGS_RX = "90311725-25fa-3346-12ef-3cfb7a2556ac"
WRITER = "d44bc439-abfd-45a2-b575-925416129600"
RX = "d44bc439-abfd-45a2-b575-925416129601"
MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
DISCOVERED = "11111111-2222-3333-4444-555555555555"
PLAIN = "leggett_wilinke:lp_control"
ENHANCED = "leggett_wilinke:lp_control_enhanced"
CU170 = "leggett_okin:lp_control"
LP_R0 = "leggett_okin:lp_control_r0"
R0 = "leggett_okin:prodigy2l_r0"
RECONNECT = "reconnect:fault:link_loss"
ZERO = bytes.fromhex("040200000000")
ZERO_R0 = bytes.fromhex("e5fe160000000006")
NEUTRAL = bytes.fromhex("6e01006edd")


@dataclass(frozen=True)
class Trace:
    instant: int
    rows: dict
    timeline: wire_contract.Timeline

    def traffic(self, name: str) -> list[tuple[int, str, str | bool | None, bytes]]:
        start = self.rows[name]["at_ms"]
        return [
            (op.at_ms - start, op.characteristic, op.kind, op.payload)
            for op in self.timeline.operations
            if op.command == name
        ]

    def writes(
        self, name: str, tx: str, *sequence: tuple[int, bytes], response: bool = True
    ) -> None:
        assert self.traffic(name) == [(at, tx, response, frame) for at, frame in sequence]

    def report(
        self,
        name: str,
        sent: bytes,
        rx: str,
        reply: bytes,
        subscription: int = 0,
    ) -> dict:
        """Only state published with this exact reply to this exact operation."""
        for n, (at, trigger, kind, uuid, payload, *args) in enumerate(self.timeline.device, 1):
            if not isinstance(trigger, int) or payload != reply.hex():
                continue
            op = self.timeline.operations[trigger - 1]
            if op.command == name and op.payload == sent:
                assert (at, kind, uuid, args) == (op.at_ms + 7, "notify", rx, [subscription])
                return {
                    key: value
                    for t, consumed, what, key, value in self.timeline.published
                    if (t, consumed, what) == (at, n, "state")
                }
        pytest.fail(f"missing {name} reply {reply!r} on {rx}")


@pytest.fixture(scope="module", params=(0, 1))
def cases(request: pytest.FixtureRequest) -> dict[str, Trace]:
    data = wire_store.load(family="leggett")
    traces = {}
    for sid, case in data["scenarios"].items():
        wire_store.require_full(case)
        delta = case["info"]["second"]["commands"] if request.param else {}
        traces[sid] = Trace(
            request.param,
            case["commands"] | delta,
            wire_contract.timeline(case, data["chars"], request.param),
        )
    return traces


def _burst(frame: bytes, count: int, period: int, start: int = 0) -> list[tuple[int, bytes]]:
    return [(start + i * period, frame) for i in range(count)]


def test_comfort_heartbeat_state_and_split_bed_info(cases: dict[str, Trace]) -> None:
    bed = cases["lp_comfort:10010"]
    startup = [
        (0, ACK, "notify", b""),
        (0, STATE, "notify", b""),
        *(
            (at, TX, True, frame)
            for at, frame in (
                (0, b"HBEAT"),
                (7, b"GET STATE"),
                (14, b"ESP VER"),
                (764, b"STM VER"),
                (771, b"UTG 0"),
                (1028, b"RGD 0"),
                (1035, b"ESP SERIAL"),
                (1042, b"FLOOKUP"),
                (1049, b"FGET"),
                (1056, b"SYNC STATUS"),
                (1063, b"S ESP VER"),
                (1070, b"S STM VER"),
                (1077, b"S ESP SERIAL"),
            )
        ),
    ]
    assert bed.traffic("connect") == bed.traffic(RECONNECT) == startup
    bed.report("connect", b"HBEAT", ACK, b"HBEAT ACK")
    state = bed.report(
        "connect", b"GET STATE", STATE, bytes.fromhex("220000000000a411223340800000"), 1
    )
    assert state["under_bed_lights_on"] is False
    assert state["under_bed_lights_rgb"] == [17, 34, 51]
    assert state["light_level"] == 1
    assert bed.report("connect", b"UTG 0", ACK, b"UTG 0,15") == {"light_timer_option": "15 min"}
    assert bed.report("connect", b"RGD 0", ACK, b"RGD 0,4279312947") == {
        "lp_comfort_light_default": [255, 17, 34]
    }
    assert bed.report("connect", b"FGET", ACK, b"No Errors")["lp_comfort_error_codes"] == "none"
    assert bed.report("connect", b"S ESP SERIAL", ACK, b"ABCD0123456789EF") == {
        "lp_comfort_second_bed_serial_number": "ABCD0123456789EF",
        "lp_comfort_split_king_read": True,
    }
    older = cases["lp_comfort:7"]
    assert older.traffic("connect") == [*startup[:-1], (1077, TX, True, b"SYNC DATA")]
    older.report("connect", b"S STM VER", ACK, b"NACK")
    assert older.report("connect", b"SYNC DATA", ACK, b"0123456789ABCDEF1042") == {
        "lp_comfort_second_bed_serial_number": "0123456789ABCDEF",
        "lp_comfort_second_bed_software_version": "1.0.4",
        "lp_comfort_second_bed_firmware_version": None,
        "lp_comfort_split_king_read": True,
    }


async def test_comfort_bed_info_waits_for_the_connecting_command() -> None:
    scenario, layout = wire_inputs.case("lp_comfort:10010")
    clock = wire_snapshot.FakeClock()
    with wire_snapshot.virtual_time(clock):
        recorder = wire_snapshot.Recorder(clock)
        scenario, client = wire_snapshot.capture_client(
            scenario, recorder, layout, family="leggett"
        )
        controller = await wire_snapshot._build(scenario, client)
        async with controller._coordinator._command_lock:
            assert (await wire_snapshot._connect(controller, recorder, clock))["status"] == "ok"
            assert b"ESP SERIAL" not in [event[3] for event in recorder.events]
            (inspection,) = controller._info_tasks
            assert not inspection.done()
            start = len(recorder.events)

        await inspection
        assert [event[3] for event in recorder.events[start:]] == [
            b"ESP SERIAL",
            b"FLOOKUP",
            b"FGET",
            b"SYNC STATUS",
            b"S ESP VER",
            b"S STM VER",
            b"S ESP SERIAL",
        ]


def test_comfort_catalog_and_motion_ack(cases: dict[str, Trace]) -> None:
    # December 5 catalog. In particular, profile 8 has two motors despite its label.
    axes = {
        5: "0123",
        7: "0123",
        8: "01",
        9: "012",
        10000: "01",
        10002: "012",
        10010: "0123",
        10011: "0",
        10012: "01",
        10013: "012",
        10014: "",
        10015: "23",
        10016: "3",
        10017: "013",
        10018: "0123",
        10019: "0",
    }
    for product, supported in axes.items():
        bed = cases["lp_comfort" if product == 10000 else f"lp_comfort:{product}"]
        for axis, motor in enumerate(("head", "feet", "pillow", "lumbar")):
            for direction, frame in (
                ("up", f"M :{axis}:".encode()),
                ("down", f"M {axis}::".encode()),
            ):
                name = f"{motor}_{direction}"
                if str(axis) not in supported:
                    assert bed.rows[name]["error"] == "ServiceValidationError"
                    assert bed.rows[name]["intended"] and not bed.traffic(name)
                    continue
                bed.writes(name, TX, *_burst(frame, 4, 250, 250), (1007, b"M ::0123"))
                bed.report(name, frame, ACK, b"M ACK")
        assert bed.rows["neck_up"]["status"] == "unsupported"
        assert bed.rows["lights_toggle"]["status"] == "unsupported"
        assert bed.rows["preset_zero_g"]["status"] == "unsupported"
        assert bed.rows["preset_tv"]["status"] == "unsupported"
    basic = cases["lp_comfort"]
    basic.writes("preset_flat", TX, (0, b"MEM 0"))
    basic.writes("memory_recall_1", TX, (0, b"MEM 1"))
    basic.writes("memory_program_1", TX, (0, b"SMEM 1"))
    basic.writes("preset_anti_snore", TX, (0, b"SNR"))
    basic.writes("button:save_anti_snore", TX, (0, b"SNPOS 0"))
    # 10012 starts with Sleep instead of Flat. Only its recall adds one.
    pulse = cases["lp_comfort:10012"]
    pulse.writes("memory_recall_1", TX, (0, b"MEM 1"))
    pulse.writes("memory_program_1", TX, (0, b"SMEM 0"))
    pulse.writes("select:massage_mode=pulse", TX, (0, b"MMODE 0:1"), (357, b"WSP 0:1"))
    basic.writes("massage_head_0", TX, (0, b"MVI 0:0"), (207, b"MMODE 0:2"))
    basic.report("massage_head_0", b"MVI 0:0", ACK, b"MVI ACK")


def test_comfort_unconfirmed_then_confirmed_lock_allows_stop(cases: dict[str, Trace]) -> None:
    bed = cases["lp_comfort"]
    for name in ("set_remote_control_lock_on", "switch:control_lock=on", "lock"):
        bed.writes(name, TX, (0, b"LOCK ON"), (7, b"GET STATE"))
        bed.report(name, b"LOCK ON", ACK, b"LOCK ACK")
    assert bed.rows["set_remote_control_lock_on"]["error"] == "ServiceValidationError"
    assert bed.rows["switch:control_lock=on"]["status"] == "ok"
    for name, frame, locked in (
        ("set_remote_control_lock_on", "220082820000a4ff8000ff000000", False),
        ("lock", "200082820000a4db143c80008000", True),
        ("unlock", "200082820000a4db143c80000000", False),
    ):
        assert (
            bed.report(name, b"GET STATE", STATE, bytes.fromhex(frame), 1)["remote_control_lock"]
            is locked
        )
    assert bed.rows["locked:back_up"]["intended"] and not bed.traffic("locked:back_up")
    bed.writes("locked:stop", TX, (0, b"STOP"))
    bed.writes("unlock", TX, (0, b"LOCK OFF"), (7, b"GET STATE"))
    bed.writes("unlocked:back_up", TX, *_burst(b"M :0:", 4, 250, 250), (1007, b"M ::0123"))


def test_comfort_brightness_firmware_and_timers(cases: dict[str, Trace]) -> None:
    basic = cases["lp_comfort"]
    basic.writes("half_brightness", TX, (0, b"RGBBRT 0:80"))
    basic.writes("half_crimson", TX, (0, b"RGBSET 0:DB143C80"))
    cases["lp_comfort:10016"].writes("save_blue", TX, (0, b"RGBSAVE 0:0000FF80"))
    older = cases["lp_comfort:7"]
    assert older.rows["light_color"]["intended"] and not older.traffic("light_color")
    older.writes("select:light_color_preset=crimson", TX, (0, b"RGBSET 0:DB143CFF"), response=False)
    older.writes("button:save_light_default", TX, (0, b"RGBSAVE 0:112233FF"))
    bed = cases["lp_comfort:10010"]
    bed.writes("light_timer_15 min", TX, (0, b"UTO 0,15"))
    bed.writes("massage_timer_15", TX, (0, b"MTO 0,15"))
    bed.writes("snore_timer_15", TX, (0, b"STO 15"))
    assert bed.traffic("save_rgb") == [
        (0, TX, False, b"RGBSET 0:112233FF"),
        (757, TX, True, b"RGBSAVE 0:112233"),
    ]
    assert bed.report(RECONNECT, b"RGD 0", ACK, b"RGD 0,0287454207", 2) == {
        "lp_comfort_light_default": [17, 34, 51]
    }
    assert bed.report(RECONNECT, b"UTG 0", ACK, b"UTG 0,60", 2) == {"light_timer_option": "60 min"}


def test_comfort_lease_taps_and_massage_only_cancellation(cases: dict[str, Trace]) -> None:
    for sid, bed in cases.items():
        if not sid.startswith("lp_comfort") or sid == "lp_comfort:10014":
            continue
        down = b"M 3::" if sid in ("lp_comfort:10015", "lp_comfort:10016") else b"M 0::"
        bed.writes("lease:expire", TX, *_burst(down, 7, 250, 250), (2000, b"M ::0123"))
        bed.writes(
            "lease:stop", TX, *_burst(down, 5, 250, 250), (1375, b"M ::0123"), (1382, b"STOP")
        )
    only = cases["lp_comfort:10014"]
    # The selector is local. The switch applies the last choice, Pulse.
    for pattern in ("wave", "pulse"):
        assert only.rows[f"select:massage_pattern={pattern}"]["status"] == "no_writes"
    only.writes("switch:massage_pattern_on=on", TX, (0, b"MMODE 0:1"), (357, b"WSP 0:1"))
    assert only.rows["lease:expire"]["call"]["mode"] == "finite_probe"
    # Both interrupts land in the 200 ms delay before the normal mode reset.
    first = [(0, b"MVI 0:0"), (7, b"MVI 1:0")]
    only.writes("massage_off", TX, *first, (214, b"MMODE 0:2"))
    only.writes("lease:expire", TX, *first)
    only.writes("lease:stop", TX, *first, (50, b"STOP"))


def test_control_gen2_axis_release_and_light_reports(cases: dict[str, Trace]) -> None:
    normal, early = cases["leggett_gen2"], cases["leggett_platt"]
    for bed in (normal, early):
        assert bed.traffic("connect") == [(0, STATE, "notify", b""), (0, TX, True, b"GET STATE")]
        assert bed.report(
            "connect", b"GET STATE", STATE, bytes.fromhex("00004040000001ffffffff0000")
        ) == {
            "massage_head_intensity": 0,
            "massage_foot_intensity": 0,
            "leggett_gen2_wave_speed": "slow",
            "remote_control_lock": False,
            "under_bed_lights_on": True,
            "under_bed_lights_rgb": [255, 255, 255],
            "light_level": 255,
        }
        # A Gen2 axis release uses two colons on both releases.
        bed.writes("head_up", TX, *_burst(b"M :0:", 25, 200), (4807, b"M ::0"))
        bed.writes("pillow_stop", TX, (0, b"M ::2"))
        bed.writes("lease:expire", TX, *_burst(b"M 0::", 10, 200), (2000, b"M ::0"))
        bed.writes("lease:stop", TX, *_burst(b"M 0::", 7, 200), (1375, b"M ::0"), (1382, b"STOP"))
        assert bed.rows["preset_zero_g"]["intended"] and not bed.traffic("preset_zero_g")
        bed.writes("memory_recall_3", TX, (0, b"MEM 3"))
        bed.writes("memory_recall_4", TX, (0, b"MEM 4"))
        bed.writes("memory_program_3", TX, (0, b"SMEM 3"))
        bed.writes(
            "massage_off",
            TX,
            (0, b"MVI 0:0"),
            (157, b"MVI 1:0"),
            (314, b"MVI 2:0"),
            (471, b"MVI 3:0"),
            (678, b"MMODE 0:2"),
        )
        bed.writes("light_color", TX, (0, b"RGBSET 0:FF8000FF"))
        assert bed.report(
            "light_color",
            b"RGBSET 0:FF8000FF",
            STATE,
            bytes.fromhex("0000c0c0000001ff8000ff0000"),
        )["under_bed_lights_rgb"] == [255, 128, 0]
        bed.writes("button:save_light_default", TX, (0, b"RGD 0,4286578943"))
    for bed in (normal, early):
        for name in ("lights_toggle", "lights_on", "lights_off"):
            bed.writes(name, TX, (0, b"UBL TOGGLE"))
    # The alias also exercises an off report arriving within the toggle write.
    assert early.report(
        "lights_toggle", b"UBL TOGGLE", STATE, bytes.fromhex("00004040000004ffffffff0000")
    )["under_bed_lights_on"] is False


def test_gen2_split_head_on_the_same_receiver(cases: dict[str, Trace]) -> None:
    bed = cases["leggett_gen2:split_head"]
    assert bed.traffic("connect") == [(0, STATE, "notify", b""), (0, TX, True, b"GET STATE")]
    bed.writes("head_up", TX, *_burst(b"M :0:", 25, 200), (4807, b"M ::0"))
    bed.writes("cover:second_head_open", TX, *_burst(b"M :4:", 25, 200), (4807, b"M ::4"))
    bed.writes("cover:second_head_close", TX, *_burst(b"M 4::", 25, 200), (4807, b"M ::4"))
    bed.writes("cover:second_head_stop", TX, (0, b"M ::4"))
    assert bed.rows["lease:expire"]["call"]["resource"] == "motor:second_head"
    bed.writes("lease:expire", TX, *_burst(b"M 4::", 10, 200), (2000, b"M ::4"))
    bed.writes("lease:stop", TX, *_burst(b"M 4::", 7, 200), (1375, b"M ::4"), (1382, b"STOP"))
    opening_feedback = [
        bytes.fromhex(payload)[14]
        for _, trigger, kind, uuid, payload, *_ in bed.timeline.device
        if isinstance(trigger, int) and kind == "notify" and uuid == STATE
        and bed.timeline.operations[trigger - 1].command == "cover:second_head_open"
    ]
    assert opening_feedback == [0x80, 0]

    bed.writes("lock_second_head", TX, (0, b"LOCK ON"), (7, b"GET STATE"))
    assert bed.rows["locked:second_head_up"]["intended"] and not bed.traffic("locked:second_head_up")
    bed.writes("locked:second_head_release", TX, (0, b"M ::4"))
    bed.writes("locked:global_stop", TX, (0, b"STOP"))
    bed.writes("unlock_second_head", TX, (0, b"LOCK OFF"), (7, b"GET STATE"))
    bed.writes("unlocked:second_head_down", TX, *_burst(b"M 4::", 25, 200), (4807, b"M ::4"))

    initial = cases["leggett_gen2"]
    assert not any("second_head" in name for name in initial.rows)
    for op in bed.timeline.operations:
        assert not (op.payload.startswith(b"M ") and any(axis in op.payload for axis in b"567"))


def test_6brm_tokens_and_mlrm_framed_releases(cases: dict[str, Trace]) -> None:
    legacy, mlrm = cases["leggett_lp_legacy"], cases["leggett_wilinke"]
    assert legacy.timeline.device == mlrm.timeline.device == []
    for i, token in enumerate((b"4", b"7", b"6", b"A", b"8", b"9"), 1):
        for prefix in ("button:", "hold_"):
            legacy.writes(
                f"{prefix}lp_legacy_6brm_legacy_btn{i}_press",
                DISCOVERED,
                *_burst(token, 10, 100),
                (1000, b"n"),
            )
    legacy.writes("lease:expire", DISCOVERED, *_burst(b"4", 20, 100), (2000, b"n"))
    legacy.writes("lease:stop", DISCOVERED, *_burst(b"4", 14, 100), (1375, b"n"))
    mlrm.writes(
        "preset_flat", WRITER, *_burst(bytes.fromhex("6e010031a0"), 100, 307), (30400, NEUTRAL)
    )
    mlrm.writes("massage_wave", WRITER, (0, bytes.fromhex("6e010039a8")))
    for button, key in (
        ("save_zero_g", "6e010066d5"),
        ("save_anti_snore", "6e010069d8"),
        ("reset", "6e010062d1"),
    ):
        mlrm.writes(
            f"button:leggett_wilinke_{button}", WRITER, (0, bytes.fromhex(key)), (157, NEUTRAL)
        )
    down = bytes.fromhex("6e01002594")
    mlrm.writes("lease:expire", WRITER, *_burst(down, 18, 117), (2000, NEUTRAL))
    # The movement's own release, then the pressed Stop: all-off and its release.
    mlrm.writes(
        "lease:stop",
        WRITER,
        *_burst(down, 12, 117),
        (1375, NEUTRAL),
        (1382, bytes.fromhex(all_off(NEUTRAL.hex()))),
        (1539, NEUTRAL),
    )


def test_control_wilinke_plain_and_enhanced_keys(cases: dict[str, Trace]) -> None:
    plain, enhanced = cases[PLAIN], cases[ENHANCED]
    assert not plain.timeline.device
    for name in ("sync_clock", "light_color"):
        assert plain.rows[name]["intended"] and not plain.traffic(name)
    for bed in (plain, enhanced):
        bed.writes("head_up", WRITER, *_burst(bytes.fromhex("6e01002493"), 10, 200))
        bed.writes("memory_program_1", WRITER, *_burst(bytes.fromhex("6e01002b9a"), 30, 200))
        bed.writes("button:program_memory_1", WRITER, *_burst(bytes.fromhex("6e01002b9a"), 30, 200))
        # No release frame on this route, including on an explicit STOP.
        bed.writes("lease:expire", WRITER, *_burst(bytes.fromhex("6e01002594"), 10, 200))
        bed.writes("lease:stop", WRITER, *_burst(bytes.fromhex("6e01002594"), 7, 200))
    plain.writes("pillow_up", WRITER, *_burst(bytes.fromhex("6e01003fae"), 10, 200))
    plain.writes("preset_flat", WRITER, (0, bytes.fromhex("6e010031a0")))
    automatic = cases["leggett_wilinke:lp_control_auto"]
    for bed in (plain, automatic, enhanced):
        # Zero G, then the head key twice at the motor cadence. No release frame.
        bed.writes(
            "stop:after_preset", WRITER,
            (0, bytes.fromhex("6e010045b4")),
            (7, bytes.fromhex("6e01002493")),
            (207, bytes.fromhex("6e01002493")),
        )
    automatic.writes("preset_flat", WRITER, *_burst(bytes.fromhex("6e010031a0"), 17, 300))
    automatic.writes("memory_recall_3", WRITER, *_burst(bytes.fromhex("6e0100309f"), 17, 300))
    enhanced.writes("cover:second_head_open", WRITER, *_burst(bytes.fromhex("6e0100d03f"), 10, 200))
    enhanced.writes(
        "cover:second_head_close", WRITER, *_burst(bytes.fromhex("6e0100d140"), 10, 200)
    )
    enhanced.writes("preset_flat", WRITER, (0, bytes.fromhex("6e010031a0")))
    for slot, key in enumerate(("6e014500b4", "6e012e009d", "6e014600b5"), 1):
        enhanced.writes(
            f"button:lp_control_sleep_{slot}", WRITER, (0, bytes.fromhex(key))
        )


def test_control_model_and_records_enable_sonic_audio_and_frame7(cases: dict[str, Trace]) -> None:
    bed = cases[ENHANCED]
    reads = (
        "6e20080200000098",
        "6e20080200000098",
        "6e2008090000009f",
        "6e2008040000009a",
        "6e2008050100009c",
        "6e2008060000009c",
        "6e20080b010000a2",
        "6e20080b000000a1",
        "6e20080b030000a4",
    )
    assert (
        bed.traffic("connect")
        == bed.traffic(RECONNECT)
        == [
            (0, RX, "notify", b""),
            (0, MODEL, "read", b""),
            *((200 + 207 * i, WRITER, True, bytes.fromhex(frame)) for i, frame in enumerate(reads)),
        ]
    )
    assert bed.timeline.device[0] == [0, 2, "value", MODEL, b"MYBED-C7AC0\x00\x00".hex()]
    # Frame7 isn't in the model mask. The 0B 03 reply enables the sleep keys.
    bed.report("connect", bytes.fromhex(reads[-1]), RX, bytes.fromhex("6e20090b03020001a8"))
    combined = bytes.fromhex(
        "6e200b02010201030201a5 6e20090202020005a2 6e20090204020028c7 6e20090205020002a2"
    )
    assert bed.report("connect", bytes.fromhex(reads[0]), RX, combined) == {
        "massage_head_intensity": 3,
        "massage_foot_intensity": 1,
        "massage_all_intensity": None,
        "lp_control_massage_mode": "wave_medium",
        "lp_control_sonic_frequency": "40_hz",
        "lp_control_sonic_level": "medium",
    }
    for name, frame, report, key, value in (
        ("massage_head_3", "6e200902010101039f", "6e20090201030103a1", "massage_head_intensity", 3),
        (
            "light_color",
            "6e200b04010100ff80001e",
            "6e200b04010300ff800020",
            "under_bed_lights_rgb",
            [255, 128, 0],
        ),
        (
            "button:lp_control_audio_pause",
            "6e20090901010000a2",
            "6e20090901030000a4",
            "lp_control_audio_playing",
            False,
        ),
    ):
        bed.writes(name, WRITER, (0, bytes.fromhex(frame)))
        assert bed.report(name, bytes.fromhex(frame), RX, bytes.fromhex(report))[key] == value
    bed.writes(
        "button:lp_control_speaker_pairing", WRITER, (0, bytes.fromhex("6e20090903010001a5"))
    )


def test_control_local_clock_then_alarm_and_reconnect_readback(cases: dict[str, Trace]) -> None:
    bed = cases[ENHANCED]
    sync = ("6e200d0803013801020304311a", "6e200d08030138071002142834")[bed.instant]
    clock = ("6e200d08030138010203051802", "6e200d08030138071002150f1c")[bed.instant]
    alarm = bytes.fromhex("6e200d0501010100071e458b98")
    bed.writes("sync_clock", WRITER, (0, bytes.fromhex(sync)))
    bed.writes("alarm:local", WRITER, (0, bytes.fromhex(clock)), (7, alarm))
    params = {
        "lp_control_alarm_1": "07:30",
        "lp_control_alarm_1_enabled": True,
        "lp_control_alarm_1_weekdays": ["monday", "friday", "sunday"],
        "lp_control_alarm_1_wake_action": "sleep_1",
    }
    assert (
        bed.report("alarm:local", alarm, RX, bytes.fromhex("6e200d0501030100071e458b9a")) == params
    )
    # The original slot 3 and the newly programmed slot 1 survive the disconnect.
    response = bytes.fromhex("6e200d0501020300071e318b87 6e200d0501020100071e458b99")
    stored = bed.report(RECONNECT, bytes.fromhex("6e2008050100009c"), RX, response, 1)
    assert stored["lp_control_alarm_3_wake_action"] == "flat"
    assert {**params, "lp_control_alarm_1_wake_action": "zero_g"}.items() <= stored.items()
    assert bed.report(
        RECONNECT, bytes.fromhex("6e20080b030000a4"), RX, bytes.fromhex("6e20090b03020001a8"), 1,
    ) == {"lp_control_alarm_1_wake_action": "sleep_1"}
    bed.writes("alarm:delete", WRITER, (0, bytes.fromhex("6e2008050201019f")))


def test_dropped_link_interrupts_next_tick_and_requires_new_handles(
    cases: dict[str, Trace],
) -> None:
    for sid, start, loss, deadline, frame, handles in (
        ("lp_comfort:10010", 250, 350, 500, b"M :0:", [[258, TX], [259, ACK], [260, STATE]]),
        (
            ENHANCED,
            0,
            100,
            200,
            bytes.fromhex("6e01002493"),
            [[258, WRITER], [259, RX], [261, MODEL]],
        ),
    ):
        bed = cases[sid]
        fault = bed.rows["fault:link_loss"]
        bed.writes("fault:link_loss", handles[0][1], (start, frame))
        assert [event for event in bed.timeline.device if event[2] == "disconnect"] == [
            [fault["at_ms"] + loss, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        assert (fault["error"], fault["elapsed_ms"]) == ("BedNotConnectedError", deadline)
        assert bed.rows[RECONNECT]["handles"] == handles
        assert bed.traffic("after_reconnect:back_up") == bed.traffic("head_up")


def test_okin_revision_and_settings_guard(cases: dict[str, Trace]) -> None:
    ce, older, lp = cases["leggett_okin"], cases[R0], cases[CU170]
    setup = [
        (0, LED, "notify", b""),
        (0, SETTINGS_RX, "notify", b""),
        (0, SETTINGS, True, b"\x01\x02"),
    ]
    assert older.traffic("connect") == setup
    assert ce.traffic("connect") == [*setup, *((7 + i * 100, KEY, False, ZERO) for i in range(4))]
    assert lp.traffic("connect") == [setup[0], *((i * 100, KEY, False, ZERO) for i in range(4))]
    older.writes(
        "head_up",
        KEY,
        *_burst(bytes.fromhex("e5fe160000000105"), 10, 100),
        *_burst(ZERO_R0, 4, 100, 907),
        response=False,
    )
    # The CE SET + FLAT chord can erase presets. The setting remains available on 2L.
    name = "set_control_mode_press_and_hold"
    assert ce.rows[name]["intended"] and not ce.traffic(name)
    older.writes(
        name,
        KEY,
        *_burst(bytes.fromhex("e5fe1608010000fd"), 55, 100),
        (5500, ZERO_R0),
        response=False,
    )
    ce.writes(
        "set_control_mode_press_and_release",
        KEY,
        *_burst(bytes.fromhex("040201800000"), 55, 100),
        (5500, ZERO),
        response=False,
    )
    assert ce.rows["memory_program_3"]["status"] == "no_writes"
    for save in ("memory_program_3", "button:program_memory_3"):
        lp.writes(
            save, KEY, *_burst(bytes.fromhex("040200010000"), 30, 200),
            (7007, bytes.fromhex("040200004000")), response=False,
        )
    lp.writes("preset_zero_g", KEY, (0, bytes.fromhex("040200001000")), response=False)


def test_okin_unknown_light_and_cu170_receipt_then_effect(cases: dict[str, Trace]) -> None:
    ce, lp = cases["leggett_okin"], cases[CU170]
    assert (
        ce.report("connect", b"\x01\x02", SETTINGS_RX, bytes.fromhex("06000b000000000000"), 1)[
            "leggett_led_mask"
        ]
        == 0
    )
    toggle = bytes.fromhex("040200020000")
    off = bytes.fromhex("090b0000000000000000ff000000000000000000")
    on = bytes.fromhex("090b0002000000020000ff000000000000000000")
    for name, old, new in (("lights_on", off, on), ("lights_off", on, off)):
        assert ce.rows[name]["error"] == "HomeAssistantError" and ce.rows[name]["intended"]
        ce.writes(name, KEY, *_burst(ZERO, 4, 100), response=False)
        lp.writes(name, KEY, (0, toggle), *_burst(ZERO, 4, 100, 107), response=False)
        assert lp.report(name, toggle, LED, old)["under_bed_lights_on"] is (old == on)
        assert lp.report(name, toggle, LED, new)["under_bed_lights_on"] is (new == on)


def test_lp_control_revision_zero_keeps_its_gateway_commands(cases: dict[str, Trace]) -> None:
    bed = cases[LP_R0]
    assert bed.traffic("connect") == [
        (0, LED, "notify", b""), *((i * 100, KEY, False, ZERO_R0) for i in range(4))
    ]
    bed.writes(
        "head_up", KEY, *_burst(bytes.fromhex("e5fe160000000105"), 10, 100),
        *_burst(ZERO_R0, 4, 100, 907), response=False,
    )
    bed.writes(
        "stop_all", KEY, (0, bytes.fromhex("e5fe160004000002")),
        *_burst(ZERO_R0, 4, 100, 7), response=False,
    )
    bed.writes("massage_head_toggle", KEY, (0, bytes.fromhex("e5fe1600080000fe")), response=False)
    bed.writes("massage_foot_toggle", KEY, (0, bytes.fromhex("e5fe1600100000f6")), response=False)
    bed.writes(
        "massage_toggle", KEY, (0, bytes.fromhex("e5fe1600200000e6")),
        *_burst(ZERO_R0, 4, 100, 107), response=False,
    )
    for save in ("memory_program_3", "button:program_memory_3"):
        bed.writes(
            save, KEY, *_burst(bytes.fromhex("e5fe160001000005"), 30, 200),
            (7007, bytes.fromhex("e5fe1600004000c6")), response=False,
        )
    alarm = ("e5fe16fd20059a4a", "e5fe16fd200026c3")[bed.instant]
    bed.writes("alarm:local", KEY, (0, bytes.fromhex(alarm)), response=False)
    bed.writes("sleep_timer_90", KEY, (0, bytes.fromhex("0402ff10005a")), response=False)


def test_okin_lease_cleanup_and_explicit_stop(cases: dict[str, Trace]) -> None:
    for sid in ("leggett_okin", CU170, R0):
        bed = cases[sid]
        zero = ZERO_R0 if sid == R0 else ZERO
        flat = bytes.fromhex("e5fe1608000000fe" if sid == R0 else "040208000000")
        # The refresh that falls on the end of the lease can go either way.
        count, released = (20, 2000) if sid == R0 else (21, 2007)
        bed.writes(
            "lease:expire", KEY, *_burst(flat, count, 100), *_burst(zero, 4, 100, released),
            response=False,
        )
        # Prodigy CE's box has a Stop of its own. On the others Head up ends the position.
        stop = (
            _burst(bytes.fromhex("e5fe160000000105"), 2, 100, 1682)
            if sid == R0
            else [(1682, bytes.fromhex("040200040000"))]
        )
        bed.writes(
            "lease:stop",
            KEY,
            *_burst(flat, 14, 100),
            *_burst(zero, 4, 100, 1375),
            *stop,
            *_burst(zero, 4, 100, 1789 if sid == R0 else 1689),
            response=False,
        )


def test_okin_alarm_uses_local_time_and_sleep_always_uses_plain_frame(
    cases: dict[str, Trace],
) -> None:
    cases[R0].writes(
        "sleep_timer_30:3", KEY, *_burst(bytes.fromhex("0402ff02001e"), 10, 100), response=False
    )
    for slot, word in ((1, "0402ff00005a"), (2, "0402ff01005a"), (4, "0402ff03005a")):
        cases["leggett_okin"].writes(
            f"sleep_timer_90:{slot}", KEY, *_burst(bytes.fromhex(word), 10, 100), response=False
        )
    # At execution, next 03:00 is 1434 minutes away in UTC, 38 in Kathmandu. Prodigy 2L's
    # held positions put its alarm two minutes later.
    for sid, sleep, delay, local, cancel in (
        (
            "leggett_okin",
            "0402ff02005a",
            "0402fd00005a",
            ("0402fd00059a", "0402fd000026"),
            "0402fd200000",
        ),
        (CU170, "0402ff10005a", "0402fd20005a", ("0402fd20059a", "0402fd200026"), "0402fd200000"),
        (
            R0,
            "0402ff02005a",
            "e5fe16fd00005aaf",
            ("e5fe16fd0005986c", "e5fe16fd000024e5"),
            "e5fe16fd200000e9",
        ),
    ):
        bed = cases[sid]
        alarm = local[bed.instant]
        for name, data in (
            ("sleep_timer_90", sleep),
            ("alarm_timer_90", delay),
            ("alarm:local", alarm),
            ("alarm:disable", cancel),
        ):
            bed.writes(name, KEY, *_burst(bytes.fromhex(data), 1 if sid == CU170 else 10, 100), response=False)
        mask = "090b00c2000000c20000ff000000000000000000" if sid == CU170 else "06000b00c00000c000"
        armed = bed.report("alarm:local", bytes.fromhex(alarm), LED, bytes.fromhex(mask))
        assert armed["leggett_alarm_indicator"] is armed["leggett_sleep_timer_indicator"] is True
        mask = "090b0082000000820000ff000000000000000000" if sid == CU170 else "06000b008000008000"
        cleared = bed.report("alarm:disable", bytes.fromhex(cancel), LED, bytes.fromhex(mask))
        assert (
            cleared["leggett_alarm_indicator"] is False
            and cleared["leggett_sleep_timer_indicator"] is True
        )


def test_basic_save_uses_transmitted_brightness_even_if_the_live_level_differs() -> None:
    scenario, layout = wire_inputs.case("lp_comfort:7")
    _, client = wire_snapshot.capture_client(
        scenario, wire_snapshot.Recorder(wire_snapshot.FakeClock()), layout, family="leggett"
    )
    assert isinstance(client, wire_snapshot.ModelClient)
    replies = []

    def respond(action: str, uuid: str, data: bytes = b"") -> None:
        client.bed.respond(
            action, uuid, data, 0, lambda target, value: replies.append((target, value))
        )

    respond("subscribe", ACK)
    respond("subscribe", STATE)
    respond("write", TX, b"HBEAT")
    respond("write", TX, b"GET STATE")
    assert replies[-1][1][10] == 0x40
    respond("write", TX, b"RGBSAVE 0:0000FF80")
    respond("write", TX, b"RGD 0")
    assert replies[-1] == (ACK, b"RGD 0,0000065408")


async def test_cu170_receipt_alone_does_not_confirm_the_toggle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario, layout = wire_inputs.case(CU170)
    clock = wire_snapshot.FakeClock()
    with wire_snapshot.virtual_time(clock):
        recorder = wire_snapshot.Recorder(clock)
        scenario, client = wire_snapshot.capture_client(
            scenario, recorder, layout, family="leggett"
        )
        controller = await wire_snapshot._build(scenario, client)
        assert (await wire_snapshot._connect(controller, recorder, clock))["status"] == "ok"
        on = "090b0002000000020000ff000000000000000000"
        assert recorder.device[-1][3:5] == [LED, on]
        deliver = client.deliver

        def receipt_only(trigger: int | str, index: int, data: bytes) -> None:
            if data.hex() == on:
                deliver(trigger, index, data)

        monkeypatch.setattr(client, "deliver", receipt_only)
        recorder.events.clear()
        clock.begin_phase()
        result = await wire_snapshot._timed(controller.lights_off(), recorder, clock)
        assert result["error"] == "HomeAssistantError"
        assert result["detail"].startswith("The bed did not confirm the light change.")
        assert result["writes"] == [
            [0, KEY, False, "040200020000", 1, 0],
            [107, KEY, False, ZERO.hex(), 4, 100],
        ]
        assert round(clock.elapsed * 1000) == 3414  # 3 s after the final release completes.
        assert [event[4] for event in recorder.device if event[3] == LED] == [on, on]
        assert recorder.published[-1][2:] == ["state", "under_bed_lights_on", None]


async def test_frame7_off_withdraws_the_three_sleep_controls() -> None:
    scenario, layout = wire_inputs.case(ENHANCED)
    clock = wire_snapshot.FakeClock()
    with wire_snapshot.virtual_time(clock):
        recorder = wire_snapshot.Recorder(clock)
        scenario, client = wire_snapshot.capture_client(
            scenario, recorder, layout, family="leggett"
        )
        controller = await wire_snapshot._build(scenario, client)
        assert (await wire_snapshot._connect(controller, recorder, clock))["status"] == "ok"
        keys = {f"lp_control_sleep_{slot}" for slot in range(1, 4)}
        assert keys <= {spec.key for spec in controller.controller_button_specs}
        assert controller.capability_snapshot()["frame7"] is True
        client.deliver("report", client.active[RX], bytes.fromhex("6e20090b03020000a7"))
        assert controller.capability_snapshot()["frame7"] is False
        assert keys.isdisjoint(spec.key for spec in controller.controller_button_specs)


def test_receiver_selection_and_exact_plain_rejections() -> None:
    scenario, layout = wire_inputs.case(PLAIN)
    route = wire_beds.Route(
        scenario.bed_type, scenario.protocol_variant, ENHANCED, layout, scenario.entry_data
    )
    recipe = build(route)
    assert recipe is not None
    bed = recipe.bed
    detail = "Contract Test Bed has no clock to set."
    assert bed.intended("sync_clock", "ServiceValidationError", detail, declared=False)
    assert bed.intended("sync_clock", "ServiceValidationError", detail, declared=True) is None
    assert (
        bed.intended("sync_clock", "ServiceValidationError", detail + "!", declared=False) is None
    )
    assert bed.intended("sync_clock", "HomeAssistantError", detail, declared=False) is None
    with pytest.raises(ValueError, match="layout"):
        bed.respond("write", WRITER, NEUTRAL, 0, lambda *_: None)
    with pytest.raises(ValueError, match="checksum"):
        bed.respond("write", WRITER, bytes.fromhex("6e01002494"), 0, lambda *_: None)
    # Motor selection is independent of the Device Information service and case name.
    split = build(
        replace(route, entry_data={**scenario.entry_data, "product_type": "head1_head2_feet"})
    )
    assert split is not None
    for model, allowed, refused in (
        (bed, "6e01003fae", "6e0100d03f"),
        (split.bed, "6e0100d03f", "6e01003fae"),
    ):
        model.respond("write", WRITER, bytes.fromhex(allowed), 0, lambda *_: None)
        with pytest.raises(ValueError, match="layout"):
            model.respond("write", WRITER, bytes.fromhex(refused), 0, lambda *_: None)


async def test_replay_rejects_massage_ack_in_place_of_motion_ack() -> None:
    sid = "lp_comfort:10002"
    snapshot = wire_store.load(family="leggett")
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    case = snapshot["scenarios"][sid]
    timeline = wire_contract.timeline(case, snapshot["chars"], 0)
    trigger = next(i for i, op in enumerate(timeline.operations, 1) if op.command == "lease:stop")
    reply = next(row for row in case["info"]["device"] if row[1] == trigger)
    assert reply[3:5] == [ACK, b"M ACK".hex()]
    reply[4] = b"MVI ACK".hex()
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "lease:stop" in failures[sid]
