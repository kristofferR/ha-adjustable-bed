"""Independent examples for the Richmat receivers and legacy compatibility probes."""

from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.richmat import Richmat, build
from scripts.wire_inputs import case
from tests.richmat_key_tables import all_off

_SIG = "-0000-1000-8000-00805f9b34fb"
_N1 = ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e")
_W1 = ("d44bc439-abfd-45a2-b575-925416129600", "d44bc439-abfd-45a2-b575-925416129601")
_W2 = ("d44bc439-abfd-45a2-b575-925416129622", "d44bc439-abfd-45a2-b575-925416129611")
_W3 = ("0000ffe2" + _SIG, "0000ffe1" + _SIG)
_W4 = ("0000fff2" + _SIG, "0000fff1" + _SIG)
_W5 = ("00000002-3c17-d293-8e48-14fe2e4da212", "00000003-3c17-d293-8e48-14fe2e4da212")
_STOP = "6e01006edd"
_F0 = "purely_sleep:F0RM:w1"
_WAVE = "jerome_adjustable_base"


def _route(sid: str) -> Route:
    scenario, gatt = case(sid)
    return Route(
        scenario.bed_type,
        scenario.protocol_variant,
        "unrelated-label",
        gatt,
        scenario.entry_data,
        scenario.receiver_options,
    )


def _bed(sid: str) -> Richmat:
    recipe = build(_route(sid))
    assert recipe is not None and isinstance(recipe.bed, Richmat)
    return recipe.bed


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="richmat")


def _timeline(snapshot: wire_store.Snapshot, sid: str, instant: int) -> wire_contract.Timeline:
    return wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)


def _frames(timeline: wire_contract.Timeline, command: str) -> list[str]:
    return [
        op.payload.hex()
        for op in timeline.operations
        if op.command == command and isinstance(op.kind, bool)
    ]


def _replies(timeline: wire_contract.Timeline, command: str) -> list[tuple[str, str]]:
    """Pair each delivered report with its actual triggering write or subscription."""
    result = []
    for at, trigger, kind, uuid, reply, subscriber in timeline.device:
        if kind != "notify":
            continue
        request = timeline.operations[trigger - 1]
        if request.command != command:
            continue
        subscriptions = [op for op in timeline.operations[:trigger] if op.kind == "notify"]
        assert uuid == subscriptions[subscriber].characteristic
        assert at == request.at_ms + (0 if request.kind == "notify" else 7)
        result.append((request.payload.hex(), reply))
    return result


def _published(timeline: wire_contract.Timeline, key: str) -> list[object]:
    return [value for _, _, _, name, value in timeline.published if name == key]


def test_family_ownership_requires_the_selected_app_and_endpoint() -> None:
    route = _route("richmat:wilinke")
    assert build(route)
    assert build(replace(route, entry_data={"rmcontrol_product": "ADRM"})) is None
    assert build(replace(route, layout=_route("richmat:nordic").layout)) is None
    assert build(replace(route, entry_data={"richmat_remote": "unknown"})) is None
    assert build(replace(_route("svenson:a8rm-w1"), variant="fortywinks")) is None
    assert build(replace(_route("aeroflex_bed:6BRM:n1"), layout=route.layout)) is None
    wrong = _route("smart_base:j7rm")
    wrong.layout["services"] = {"not-the-service": list(_W1)}
    assert build(wrong) is None


def test_receiver_enforces_startup_checksum_and_matching_release() -> None:
    bed, notify = _bed("smart_base:j7rm"), Mock()
    tx, rx = _W1

    def send(frame: str, when: int) -> None:
        bed.respond("write", tx, bytes.fromhex(frame), when, notify)

    with pytest.raises(ValueError, match="before the notification"):
        send("6e02010071", 300)
    bed.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="expected startup"):
        send("6e01012494", 150)
    send("6e02010071", 300)
    with pytest.raises(ValueError, match="invalid .* frame"):
        send("6e01012493", 450)
    with pytest.raises(ValueError, match="invalid side"):
        send("6e01022495", 450)
    send("6e01012494", 450)
    send("6e01012494", 600)
    with pytest.raises(ValueError, match="wrong side"):
        send(_STOP, 650)
    with pytest.raises(ValueError, match="without releasing"):
        send("6e010159c9", 650)
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 655, notify)
    send("6e01016ede", 660)
    bed.respond("before", "-", b"", 667, notify)
    notify.assert_not_called()


def test_otrm_alarm_requires_current_capability_and_both_countdown_parts() -> None:
    bed, notify = _bed("aeroflex_bed:OTRM:n1"), Mock()
    tx, rx = _N1

    def send(frame: str, when: int) -> None:
        bed.respond("write", tx, bytes.fromhex(frame), when, notify)

    bed.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="invalid .* frame"):
        send("6e052c009f", 10)
    send("6e08010178", 20)
    notify.assert_called_once_with(rx, bytes.fromhex("6e09010078"))
    notify.reset_mock()
    # Aeroflex Bed V287. Both setting writes stay framed on Nordic.
    send("6e052c009f", 527)
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 600, notify)
    notify.assert_not_called()
    send("6e060145ba", 834)
    assert bed.alarm == (300, 0x45)
    notify.assert_called_once_with(rx, bytes.fromhex("6e07010177"))
    bed.respond("disconnect", "-", b"", 900, notify)
    bed.respond("subscribe", rx, b"", 1000, notify)
    with pytest.raises(ValueError, match="invalid .* frame"):
        send("6e05000073", 1010)


def test_rejection_depends_on_the_error_and_actual_remote() -> None:
    name = "button:svenson_gvrm_tv"
    detail = "Contract Test Bed does not support TV on WI_LINKE (requires Nordic)."
    framed = _bed("svenson:gvrm-w1")
    assert framed.intended(name, "ServiceValidationError", detail, declared=True)
    assert framed.intended(name, "ServiceValidationError", detail + "!", declared=True) is None
    assert framed.intended(name, "ValueError", detail, declared=True) is None
    assert framed.intended(name, "ServiceValidationError", detail, declared=False) is None
    assert (
        _bed("svenson:gvrm-raw").intended(name, "ServiceValidationError", detail, declared=True)
        is None
    )
    assert _bed("sven:classic").intended("pillow_up", "unsupported", "", declared=False)
    assert _bed("sven:harmony").intended("pillow_up", "unsupported", "", declared=False) is None
    assert _bed("aeroflex").intended("head_up", "unsupported", "", declared=True) is None


@pytest.mark.parametrize("instant", [0, 1])
def test_all_remote_holds_and_release_order(snapshot: wire_store.Snapshot, instant: int) -> None:
    """Both endings, including selectors left in a different mode by prior commands."""
    seen: set[str] = set()

    def check(
        routes: str,
        link: tuple[str, str],
        response: bool,
        move: str,
        release: str,
        timing: tuple[int, int, int, int, int, int],
        pressed: tuple[int, int] | None = None,
    ) -> None:
        """``pressed`` is when a Stop sends all-off and its release, after the hold's own."""
        first, interval, expiry_count, stop_count, expired, stopped = timing
        for sid in routes.split():
            seen.add(sid)
            scenario = snapshot["scenarios"][sid]
            delta = scenario["info"]["second"]["commands"] if instant else {}
            commands = scenario["commands"] | delta
            timeline = _timeline(snapshot, sid, instant)
            tx, rx = link
            subscriptions = [op.characteristic for op in timeline.operations if op.kind == "notify"]
            assert subscriptions == ([rx] * (2 if sid == _F0 else 1) if rx else []), sid
            assert all(
                op.kind is response and op.characteristic == tx
                for op in timeline.operations
                if isinstance(op.kind, bool)
            ), sid
            assert not scenario["info"].get("interrupted_writes")
            for name, count, end in (
                ("lease:expire", expiry_count, expired),
                ("lease:stop", stop_count, stopped),
            ):
                row = commands[name]
                explicit_stop = name == "lease:stop"
                if sid == "smart_base:gvrm-nordic":
                    assert row["call"]["mode"] == "finite_probe"
                    assert row["ended_ms"] == (400 if explicit_stop else 1200)
                else:
                    assert row["call"]["duration_ms"] == 1200
                    assert row["call"]["renew_after_ms"] == 800
                    assert row["ended_ms"] == (1375 if explicit_stop else 2000)
                assert row["before_release"] == count, sid
                writes = [
                    (op.at_ms - row["at_ms"], op.payload.hex())
                    for op in timeline.operations
                    if op.command == name
                ]
                expected = [(first + i * interval, move) for i in range(count)]
                if release:
                    expected.append((end, release))
                    if explicit_stop and sid.split(":")[0] == "richmat":
                        # The historical controller sends cleanup and an explicit STOP.
                        expected.append((end + 7, release))
                    elif explicit_stop and sid == "smart_base:gvrm-nordic":
                        # A position still runs, and this remote's Head up is 31 on this box.
                        expected += [(end + 7, "31"), (end + 157, "31"), (end + 314, release)]
                    elif explicit_stop and pressed:
                        key, let_go = pressed
                        expected += [(end + key, all_off(release)), (end + let_go, release)]
                assert writes == expected, (sid, name)

    # Aeroflex 1.1.0 ends refresh. Aeroflex Bed 1.0.7 uses a timed release.
    check("aeroflex", (_N1[0], ""), False, "37", "", (70, 70, 28, 19, 0, 0))
    # Diamond Mattress 17 has no release key either.
    for sid, response in (("diamond_mattress", False), ("diamond_mattress:af_dm06", True)):
        check(sid, (_W1[0], ""), response, "6e01002594", "", (0, 150, 14, 10, 0, 0))
    # BedFlex has no hold to end: see test_bedflex_sends_one_frame_for_each_press.
    seen.add("bedflex")
    java, flutter, after_queue = (7, 164), (7, 114), (100, 207)
    aero = (0, 107, 19, 13, 2083, 1441)
    check(
        "aeroflex_bed aeroflex_bed:OTRM:w1 aeroflex_bed:U3RM:w1 aeroflex_bed:W3RM:w1",
        _W1,
        False,
        "6e01002493",
        _STOP,
        aero,
        java,
    )
    check("aeroflex_bed:6BRM:w2", _W2, True, "6e01002493", _STOP, aero, java)
    check("aeroflex_bed:6BRM:n1", _N1, False, "34", "6e", aero)
    check("aeroflex_bed:A3RM:n1", _N1, False, "35", "6e", aero)
    check("aeroflex_bed:OTRM:n1", _N1, False, "24", "6e", aero, java)
    fixed = (100, 100, 20, 13, 2007, 1375)
    check("aminach_control", _N1, False, "24", "6e", fixed, flutter)
    check("aminach_control:w4", _W4, True, "6e01002493", _STOP, fixed, flutter)
    check("atlas_lift", _N1, False, "25", "6e", fixed)
    check("atlas_lift:w1", _W1, False, "6e01002594", _STOP, fixed)

    classic = (150, 150, 13, 9, 2050, 1425)
    check(
        "bedtech_bed_control bedtech_bed_control:led richmat_easy_rest richmat_easy_rest:d1rm "
        "richmat_easy_rest:led smart_base smart_base:alarm smart_base:d9rm "
        "smart_base:led smart_base:y6rm svenson:a8rm-w1 svenson:bnrm svenson:e3rm",
        _W1,
        True,
        "6e01002594",
        _STOP,
        classic,
        java,
    )
    check(
        "richmat_easy_rest:a9rm smart_base:a8rm-w2 svenson:a8rm-w2",
        _W2,
        True,
        "6e01002594",
        _STOP,
        classic,
        java,
    )
    check("smart_base:a8rm-w4 svenson:a8rm-w4", _W4, True, "6e01002594", _STOP, classic, java)
    check("svenson:d7rm", _W1, True, "6e01002594", _STOP, classic)
    check(
        "richmat_easy_rest:bcrm richmat_easy_rest:d9rm smart_base:a8rm-nordic svenson:a8rm-raw",
        _N1,
        False,
        "25",
        "6e",
        classic,
        java,
    )
    slower = (170, 170, 11, 8, 2050, 1425)
    check("svenson:6brm-raw", _N1, False, "37", "6e", slower)
    # Smart Base holds its layout's own keys too: here, both motors down.
    check("smart_base:6brm-nordic", _N1, False, "39", "6e", slower)
    check("smart_base:e3rm", _W1, True, "6e01002a99", _STOP, classic, java)
    check("smart_base:gvrm-nordic", _N1, False, "38", "6e", (150, 150, 8, 2, 1257, 450))
    check("smart_base:j7rm", _W1, True, "6e01012595", "6e01016ede", classic, java)
    check("svenson:btrm", _W1, True, "6e01022596", "6e01026edf", classic, java)
    check("svenson:gvrm-w1", _W1, True, "6e010032a1", _STOP, classic, java)
    check("svenson:gvrm-raw", _N1, False, "32", "6e", classic)

    queued = (100, 100, 19, 13, 2000, 1400)
    immediate = (100, 100, 19, 13, 2000, 1375)
    check(_WAVE, _W1, True, "6e01012494", "6e01016ede", immediate)
    check("jerome_adjustable_base:nordic jerome_adjustable_base:restored_s375:n1", _N1, False, "24", "6e", immediate)
    check("jerome_adjustable_base:HARN:w2", _W2, False, "6e01002493", _STOP, immediate)
    check("jerome_adjustable_base:HERN:w3", _W3, False, "6e01012494", "6e01016ede", immediate)
    check("jerome_adjustable_base:restored_l300sh:w4", _W4, False, "6e01012494", "6e01016ede", immediate)
    check("jerome_adjustable_base:restored_s175:w5", _W5, False, "6e01002493", _STOP, immediate)
    check("jerome_adjustable_base:restored_s175sh:w1", _W1, False, "6e01012494", "6e01016ede", immediate)
    check(
        "purely_sleep purely_sleep:F0RM:w1 purely_sleep:VJRM:w1",
        _W1,
        False,
        "6e01002594",
        _STOP,
        queued,
        after_queue,
    )
    check(
        "purely_sleep:JLRN:n1 purely_sleep:VJRM:n1 purely_sleep:VERM:n1",
        _N1,
        False,
        "25",
        "6e",
        queued,
        after_queue,
    )
    check("purely_sleep:JNRN:w1", _W1, False, "6e01012595", "6e01016ede", queued, after_queue)

    generic = (0, 157, 13, 9, 2000, 1375)
    legacy = (_W1[0], "")
    check("richmat richmat:props_write", legacy, True, "6e01002594", "6e01005ecd", generic)
    check("richmat:props_wwr", legacy, False, "6e01002594", "6e01005ecd", generic)
    check("richmat:wilinke", legacy, True, "6e01002594", _STOP, generic)
    check("richmat:prefix55", legacy, True, "550100257b", "5501006ec4", generic)
    check("richmat:prefixaa", legacy, True, "aa010025d0", "aa01006e19", generic)
    check("richmat:nordic", (_N1[0], ""), True, "25", "6e", generic)

    check(
        "sven sven:classic sven:harmony sven:bliss sven:platinum sven:unknown",
        (_W1[0], _W4[1]),
        False,
        "6e01002594",
        _STOP,
        (0, 50, 40, 28, 2000, 1375),
    )
    top = (100, 100, 19, 13, 2000, 1375)
    check("avocado_plus", _N1, False, "25", "6e", top)
    check(
        "avocado_2 avocado_2:UTRM:n1 avocado_2:URRM:n1", _N1, False, "25", "6e", top, flutter
    )
    check(
        "avocado_2:P4RN:w1 avocado_2:UTRM:w1 avocado_2:URRM:w1",
        _W1,
        False,
        "6e01002594",
        _STOP,
        top,
        flutter,
    )
    check("topcare", _N1, False, "25", "6e", top)
    for i, link in enumerate((_W1, _W2, _W3, _W4, _W5), start=1):
        check(f"avocado_plus:w{i}", link, False, "6e01002594", _STOP, top)
        check(f"topcare:w{i}", link, False, "6e01002594", _STOP, top)
    assert seen == snapshot["scenarios"].keys()


@pytest.mark.parametrize("instant", [0, 1])
def test_handset_labels_change_which_keys_reach_the_wire(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    def frames(sid: str, key: str) -> list[str]:
        return _frames(_timeline(snapshot, sid, instant), key)

    def rejected(sid: str, key: str) -> None:
        row = snapshot["scenarios"][sid]["commands"][key]
        assert row["status"] in {"error", "unsupported"} and row["intended"]
        assert not frames(sid, key)

    # Nordic A3RM's 46 artwork is massage, not an anti-snore preset.
    rejected("aeroflex_bed:A3RM:n1", "preset_anti_snore")
    assert frames("aeroflex_bed:A3RM:n1", "button:aeroflex_massage_head_up") == ["46", "6e"]
    rejected("aeroflex_bed:U3RM:w1", "preset_tv")
    assert frames("aeroflex_bed:U3RM:w1", "button:aeroflex_tilt") == ["6e010058c7", _STOP]
    assert frames("aeroflex_bed:W3RM:w1", "preset_tv") == ["6e010058c7", _STOP]
    rejected("aminach_control", "legs_up")
    assert frames("atlas_lift", "legs_up") == ["26"] * 10 + ["6e"]
    rejected("sven:classic", "pillow_up")
    rejected("sven:harmony", "lumbar_up")
    assert frames("sven:harmony", "pillow_up") == ["6e010041b0", _STOP]
    assert frames("sven:bliss", "lumbar_up") == ["6e01003fae", _STOP]

    # GVRM artwork differs even between apps with the same legacy operands.
    for code, name in enumerate(
        ("tv", "lounge", "zero_gravity", "flat", "bed_light", "massage_off"), 0x42
    ):
        key = f"button:svenson_gvrm_{name}"
        rejected("svenson:gvrm-w1", key)
        assert frames("svenson:gvrm-raw", key) == [f"{code:02x}"] * 10 + ["6e"]
    for key, code in (("tv", "42"), ("lounge", "43"), ("zero_g", "44"), ("flat", "45")):
        assert frames("smart_base:gvrm-nordic", f"preset_{key}") == [code] * 10 + ["6e"]
    gv = _timeline(snapshot, "smart_base:gvrm-nordic", instant)
    assert _published(gv, "smart_base_head_or_foot")[-2:] == ["foot", "head"]
    assert _frames(gv, "lease:stop") == ["38", "38", "6e", "31", "31", "6e"]
    assert frames("smart_base:j7rm", "preset_lounge") == ["6e010159c9", "6e01016ede"]
    rejected("svenson:bnrm", "memory_recall_2")
    assert frames("svenson:bnrm", "preset_flat") == ["6e01002f9e", _STOP]
    assert frames("svenson:bnrm", "memory_recall_3") == ["6e0100309f", _STOP]
    for sid in ("smart_base:e3rm", "svenson:e3rm"):
        assert frames(sid, "memory_recall_4") == ["6e0100b221"] * 10 + [_STOP]

    # The direct timer is a framed one-shot even when remote keys are bare.
    assert frames("richmat_easy_rest:d9rm", "preset_flat") == ["31", "6e"]
    assert frames("richmat_easy_rest:d9rm", "select:richmat_easy_rest_timer=0") == ["6e01008bfa"]
    assert frames("richmat_easy_rest:d1rm", "select:richmat_easy_rest_timer=0") == ["6e01005ecd"]
    assert frames("richmat_easy_rest:d1rm", "button:smart_base_massage_off") == [
        "6e01005ecd",
        _STOP,
    ]


@pytest.mark.parametrize("service", ["0000fee9" + _SIG, "0000abcd" + _SIG])
async def test_generic_wilinke_checks_the_w1_writer_even_on_uuid_fallback(service: str) -> None:
    from custom_components.adjustable_bed.beds.richmat.controller import detect_richmat_variant
    from scripts.wire_snapshot import FakeServices

    layout = _route("richmat").layout
    layout["services"] = {service: list(_W1)}
    layout["properties"][_W1[0]] = ["read"]
    client = Mock(services=FakeServices(layout))
    with pytest.raises(ValueError, match="writable WiLinke"):
        await detect_richmat_variant(client)

    layout["properties"][_W1[0]] = ["write-without-response"]
    client.services = FakeServices(layout)
    assert await detect_richmat_variant(client) == (True, _W1[0], False)


async def test_generic_richmat_keeps_nordic_and_single_characteristic_detection() -> None:
    from custom_components.adjustable_bed.beds.richmat.controller import detect_richmat_variant
    from scripts.wire_snapshot import FakeServices

    layout = _route("richmat:nordic").layout
    layout["services"]["0000fff0" + _SIG] = list(_W4)
    layout["properties"][_W4[0]] = ["read"]
    client = Mock(services=FakeServices(layout))
    assert await detect_richmat_variant(client) == (False, _N1[0], True)
    layout["properties"][_N1[0]] = ["write-without-response"]
    client.services = FakeServices(layout)
    assert await detect_richmat_variant(client) == (False, _N1[0], False)

    layout["services"] = {"0000fff0" + _SIG: [_W4[1]]}
    for writes, response in (
        (["write", "write-without-response"], False), (["write"], True), (["write-without-response"], False),
    ):
        layout["properties"] = {_W4[1]: ["notify", "read", *writes]}
        client.services = FakeServices(layout)
        assert await detect_richmat_variant(client) == (True, _W4[1], response)


@pytest.mark.parametrize("instant", [0, 1])
def test_casper_compatibility_and_requested_response_mode(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    for sid, properties, response in (
        ("richmat", ["write", "write-without-response"], True),
        ("richmat:props_write", ["write"], True),
        ("richmat:props_wwr", ["write-without-response"], False),
    ):
        gatt = snapshot["scenarios"][sid]["info"]["setup"]["gatt"]
        assert gatt["properties"][_W1[0]] == properties
        timeline = _timeline(snapshot, sid, instant)
        assert all(op.kind is response for op in timeline.operations)
        assert _frames(timeline, "head_up") == ["6e01002493"] * 7 + ["6e01005ecd"]
        assert _frames(timeline, "lights_on") == ["040904010002000014"]
        assert _frames(timeline, "lights_off") == ["040904010000000012"]
        assert _frames(timeline, "light_color") == ["040b010100ff8000000090"]
        assert _frames(timeline, "light_timer_5 min") == ["040a0201000005000016"]
        assert not timeline.device


@pytest.mark.parametrize("instant", [0, 1])
def test_live_accessory_reports_and_settings(snapshot: wire_store.Snapshot, instant: int) -> None:
    colors = {
        "bedtech_bed_control": "6e0cffff786e0d444403",
        "richmat_easy_rest": "6e0cffff786e0d0080fb",
        "smart_base": "6e0cffff786e0dffff79",
    }
    for app, color in colors.items():
        absent = snapshot["scenarios"][app]["commands"]["light_color"]
        assert absent.get("intended") and not absent.get("writes")
        led = snapshot["scenarios"][f"{app}:led"]
        delta = led["info"]["second"]["commands"] if instant else {}
        commands = led["commands"] | delta
        t = _timeline(snapshot, f"{app}:led", instant)
        assert _replies(t, "connect") == [("", "6e0e00037f")]
        for key, reply in (
            ("lights_toggle", "6e0e00017d"),
            ("lights_on", "6e0e00037f"),
            ("lights_off", "6e0e00017d"),
        ):
            assert _frames(t, key) == ["6e01003cab", _STOP]
            assert _replies(t, key) == [("6e01003cab", reply)]
        assert _published(t, "under_bed_lights_on")[:5] == [None, True, False, True, False]
        assert _frames(t, "light_color") == ["6e0cffff786e0d8000fb"]
        assert _frames(t, "strip:color") == [color]
        zero = "6e0bffff77" if app == "smart_base" else "6e0b000079"
        assert _frames(t, "number:smart_base_lamp_seconds=0") == [zero]
        assert _frames(t, "number:smart_base_lamp_seconds=300") == ["6e0b012ca6"]
        assert _replies(t, "button:smart_base_query") == [("6e0a000179", "6e0e00037f")]
        repeated = commands["light:already_on"]
        assert repeated["step"] > commands["button:smart_base_query"]["step"]
        assert repeated["call"]["method"] == "lights_on"
        assert repeated["status"] == "no_writes"
        assert not _frames(t, "light:already_on")

    for sid in ("aeroflex_bed:OTRM:n1", "aeroflex_bed:OTRM:w1"):
        t = _timeline(snapshot, sid, instant)
        assert _replies(t, "button:aeroflex_refresh_settings") == [
            ("6e08010178", "6e09010078"),
            ("6e0a000179", "6e0e00017d"),
            ("6e1a000088", "6e1a000189"),
        ]
        assert _published(t, "under_bed_lights_on") == [False, False]
        assert _frames(t, "strip:color") == ["6e0cff017a6e0dddff57"]
        assert _frames(t, "aroma:set") == ["6e1b003cc5", "6e1c003cc6", "6e1d000c97"]
        assert _replies(t, "aroma:set") == [("6e1d000c97", "6e1a00028a")]


@pytest.mark.parametrize("instant", [0, 1])
def test_enabled_local_time_alarms_and_acks(snapshot: wire_store.Snapshot, instant: int) -> None:
    # 06:45 local. The longer Wave plan crosses a minute before programming.
    low = ("6e05dd0050", "6e0509007c")[instant]
    zero_g = ("6e060045b9", "6e060145ba")[instant]
    commands = {
        "aeroflex_bed:OTRM:n1": [low, zero_g],
        "aeroflex_bed:OTRM:w1": [low, zero_g],
        "smart_base:y6rm": [low, zero_g],
        "richmat_easy_rest:bcrm": [low, zero_g],
        "richmat_easy_rest:a9rm": [low, ("6e060046ba", "6e060146bb")[instant]],
        "svenson:d7rm": ["6e08010178", low, ("6e06002ea2", "6e06012ea3")[instant]],
        **{
            sid: [("6e05dd0050", low)[instant], ("6e060058cc", "6e060158cd")[instant]]
            for sid in ("jerome_adjustable_base:nordic", "jerome_adjustable_base:HARN:w2")
        },
        _F0: [low, zero_g],
    }
    assert {
        sid for sid, v in snapshot["scenarios"].items() if "alarm" in v["info"]["time_controls"]
    } == set(commands) | {_WAVE, "jerome_adjustable_base:HERN:w3", "avocado_2", "avocado_2:P4RN:w1", "avocado_plus", *(f"avocado_plus:w{i}" for i in range(1, 6))}
    for sid, expected in commands.items():
        t = _timeline(snapshot, sid, instant)
        assert _frames(t, "alarm:set") == expected, sid
        assert _frames(t, "alarm:cancel") == ["6e05000073", "6e06000074"]
        if sid == _F0:
            assert not _replies(t, "alarm:set") and not _replies(t, "alarm:cancel")
            continue
        assert _replies(t, "alarm:set")[-1] == (expected[-1], "6e07010177")
        assert _replies(t, "alarm:cancel") == [("6e06000074", "6e07010278")]
        if sid.startswith(("smart_base", "richmat_easy_rest")):
            assert _published(t, "alarm_acknowledgement") == ["set", "cancelled"]
        if sid == "svenson:d7rm":
            assert _replies(t, "alarm:set")[0] == ("6e08010178", "6e09010078")
            assert _published(t, "alarm_acknowledged") == [True, False]
        if sid == "jerome_adjustable_base:nordic":
            assert _published(t, "jerome_adjustable_base_clock") == [
                None,
                "available",
                "saved",
                "cancelled",
            ]
            assert snapshot["scenarios"][sid]["commands"]["light_timer_5 min"]["intended"]


@pytest.mark.parametrize("instant", [0, 1])
def test_wave_sh_repeat_schedule_is_read_back_from_the_list(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    t = _timeline(snapshot, _WAVE, instant)
    assert _replies(t, "connect") == [
        ("6e08010178", "6e200b02010201040206ab6e903b2a636e90ae29d56e09010078"),
        ("6e0a000179", "6e0e00037f"),
    ]
    assert _published(t, "reports")[0] == {
        "massage": {"head": 4, "foot": 6},
        "motor_status": {"no": 2, "status": 3, "angle": 42},
        "massage_status": {"mode": 7, "massage1": 1, "massage2": 5, "massage3": 0},
    }
    startup_writes = [op.at_ms for op in t.operations if op.command == "connect" and isinstance(op.kind, bool)]
    assert startup_writes == [0, 1000, 1100, 1200, 1300]
    assert _frames(t, "light_timer_5 min") == ["6e0b012ca6"]
    assert _frames(t, "sync_clock") == [
        ("6e200d08030138010203041a03", "6e200d0803013807100214111d")[instant]
    ]
    # Jerome's 1.0.3 vectors V125 and V127. The list record uses operation 02.
    assert _frames(t, "alarm:set") == ["6e200d0501010100062d58a1cf", "6e2008050100009c"]
    assert _replies(t, "alarm:set") == [("6e2008050100009c", "6e20070501029d6e200d0501020100062d58a1d0")]
    assert _frames(t, "alarm:cancel") == ["6e200d0501010100062d58a0ce"]
    assert [event for event in t.published if event[3] == "jerome_adjustable_base_records"][-1] == [
        t.device[-1][0],
        len(t.device),
        "state",
        "jerome_adjustable_base_records",
        [
            {
                "action_code": 0x58,
                "enabled": True,
                "hour": 6,
                "minute": 45,
                "slot": 1,
                "weekdays": ["monday", "wednesday"],
            }
        ],
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_wave_countdown_queues_the_high_part_on_the_next_pump_tick(
    snapshot: wire_store.Snapshot, instant: int,
) -> None:
    timeline = _timeline(snapshot, "jerome_adjustable_base:nordic", instant)
    last_high_ms = None
    for command in ("alarm:set", "alarm:cancel"):
        low, high = [op for op in timeline.operations if op.command == command and isinstance(op.kind, bool)]
        assert (low.payload[:2], high.payload[:2]) == (b"\x6e\x05", b"\x6e\x06")
        # Cancel arrives just after the SET acknowledgement, with its pump still armed.
        assert high.at_ms == (low.at_ms if last_high_ms is None else last_high_ms) + 100
        last_high_ms = high.at_ms


@pytest.mark.parametrize("instant", [0, 1])
def test_purely_sleep_detection_motion_and_new_connection(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    # The fifth Nordic probe, not every 00, requests detection capability.
    nordic = _timeline(snapshot, "purely_sleep:JLRN:n1", instant)
    assert _frames(nordic, "connect") == ["00", "01", "01", "00", "00", "00"]
    assert nordic.device == [[407, 6, "notify", _N1[1], "6e90c101c0", 0]]
    assert _frames(nordic, "switch:purely_sleep_detection=on") == ["10"]
    assert _frames(nordic, "switch:purely_sleep_detection=off") == ["00"]
    assert _published(nordic, "purely_sleep_detection_available") == [True]
    assert snapshot["scenarios"]["purely_sleep:JLRN:n1"]["commands"]["sync_clock"]["intended"]

    t = _timeline(snapshot, _F0, instant)
    expected = [
        ("6e08010178", "6e09010078"),
        ("6e0a000179", "6e0e00037f"),
        ("6e9ac000c8", "6e90c101c0"),
    ]
    assert _replies(t, "connect") == _replies(t, "reconnect:fault:link_loss") == expected
    assert _frames(t, "switch:purely_sleep_detection=on") == ["6e88c210c8"]
    assert _frames(t, "light_color") == ["6e0cffff78", "6e0d8000fb"]
    assert _frames(t, "sync_clock") == [
        ("6e200c080201695735ba0054", "6e200c0802016a57ef05055f")[instant],
        ("6e200d08030138010203041a03", "6e200d0803013807100214111d")[instant],
    ]
    assert _replies(t, "head_up") == [(_STOP, "6e200a010302010034d3")]
    assert _replies(t, "head_down") == [(_STOP, "6e200a01030201002ac9")]
    angles = _published(t, "motor_angles")
    assert angles[3:5] == [{"1": 52}, {"1": 42}]
    assert angles[-8:] == [{"1": 32}, {"1": 23}, {"1": 13}, {"1": 10}, {}, {}, {}, {"1": 20}]
    for name, moving, stopped in (("lease:expire", 32, 23), ("lease:stop", 13, 10)):
        samples = []
        for i, (at, trigger, kind, _, payload, *_rest) in enumerate(t.device, 1):
            if kind != "notify" or not payload.startswith("6e200a0103"):
                continue
            op = t.operations[trigger - 1]
            if op.command == name:
                angle = bytes.fromhex(payload)[8]
                assert [at, i, "diagnostic", "motor_angles", {"1": angle}] in t.published
                samples.append((op.payload.hex(), angle))
        assert samples == [("6e01002594", moving), (_STOP, stopped)]

    commands = snapshot["scenarios"][_F0]["commands"]
    fault = commands["fault:link_loss"]
    assert _frames(t, "fault:link_loss") == ["6e01002493"]
    assert (
        fault["elapsed_ms"] == 200
        and fault["error"] == "BedNotConnectedError"
        and fault["intended"]
    )
    assert [e for e in t.device if e[2] == "disconnect"] == [
        [fault["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert commands["reconnect:fault:link_loss"]["handles"] == [[258, _W1[0]], [259, _W1[1]]]
    assert _published(t, "purely_sleep_detection_available") == [True, None, True]
    assert _frames(t, "after_reconnect:back_up") == ["6e01002493"] * 10 + [_STOP]
    assert all(e[5] == 1 for e in t.device[-4:])


def test_diamond_mattress_receiver_accepts_only_its_layouts_keys() -> None:
    from tests.diamond_mattress_vectors import FRAMES

    for sid, layout in (("diamond_mattress", "af_dm05"), ("diamond_mattress:af_dm06", "af_dm06")):
        for frame in FRAMES["af_dm05"].values():
            recipe = build(_route(sid))
            assert recipe is not None
            if frame in FRAMES[layout].values():
                recipe.bed.respond("write", _W1[0], frame, 0, Mock())
            else:
                with pytest.raises(ValueError, match="No button"):
                    recipe.bed.respond("write", _W1[0], frame, 0, Mock())
        recipe = build(_route(sid))
        assert recipe is not None
        # A stop key other Richmat remotes use, a bad sum and an early refresh.
        for frame, error in (("6e01006edd", "No button"), ("6e01002492", "Invalid")):
            with pytest.raises(ValueError, match=error):
                recipe.bed.respond("write", _W1[0], bytes.fromhex(frame), 0, Mock())
        head_up = FRAMES[layout]["head_up"]
        recipe.bed.respond("write", _W1[0], head_up, 0, Mock())
        with pytest.raises(ValueError, match="150 ms"):
            recipe.bed.respond("write", _W1[0], head_up, 100, Mock())


def test_bedflex_receiver_accepts_only_the_apps_keys_and_a_stops_release() -> None:
    from tests.bedflex_vectors import FRAMES

    recipe = build(_route("bedflex"))
    assert recipe is not None

    def send(frame: bytes) -> None:
        recipe.bed.respond("write", _W1[0], frame, 0, Mock())

    # A save key and zero gravity recall other apps have, a bad sum, and a release of no key.
    for frame, error in (
        ("6e01002b9a", "No BedFlex"),
        ("6e010045b4", "No BedFlex"),
        ("6e01002492", "Invalid"),
        (_STOP, "never releases"),
    ):
        with pytest.raises(ValueError, match=error):
            send(bytes.fromhex(frame))
    for frame in FRAMES.values():
        send(frame)
    send(bytes.fromhex(_STOP))


@pytest.mark.parametrize("instant", [0, 1])
def test_bedflex_sends_one_frame_for_each_press(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    timeline = _timeline(snapshot, "bedflex", instant)
    writes = [op for op in timeline.operations if isinstance(op.kind, bool)]
    assert all(op.kind is True and op.characteristic == _W1[0] for op in writes)
    assert not [op for op in timeline.operations if op.kind == "notify"]
    head_up = "6e01002493"
    for name, frames in {
        "back_up": [head_up],
        "back_stop": [],
        "lease:expire": [head_up],
        # A position started earlier in the scenario may still run, so Stop acts.
        "stop:legs_open": ["6e01002695", head_up, head_up, _STOP],
        "lease:stop": [head_up, head_up, head_up, _STOP],
        "button:bedflex_save_zero_g": ["6e010066d5"],
        "stop:running_flat": ["6e010031a0", head_up, head_up, _STOP],
        "stop:flat_then_motor": ["6e010031a0", "6e01002695", head_up, head_up, _STOP],
        "stop:after_save": ["6e010066d5", head_up, head_up, _STOP],
    }.items():
        assert _frames(timeline, name) == frames, name


async def test_replay_rejects_a_valid_but_disabled_wave_alarm_report() -> None:
    from scripts import wire_snapshot

    data = wire_store.load(family="richmat")
    assert await wire_snapshot.replay(data, [_WAVE], require_full=True) == {}
    record = data["scenarios"][_WAVE]["info"]["device"][-1]
    assert record[4] == "6e20070501029d6e200d0501020100062d58a1d0"
    record[4] = "6e20070501029d6e200d0501020100062d58a0cf"
    failures = await wire_snapshot.replay(data, [_WAVE], require_full=True)
    assert "jerome_adjustable_base_records" in failures[_WAVE]


@pytest.mark.parametrize("instant", [0, 1])
def test_plus_clock_probe_gestures_and_repeat_alarm(snapshot: wire_store.Snapshot, instant: int) -> None:
    for sid in ("avocado_plus", *(f"avocado_plus:w{i}" for i in range(1, 6))):
        timeline = _timeline(snapshot, sid, instant)
        raw = sid == "avocado_plus"
        queries = ["01"] * 3 if raw else ["6e08010178", "6e0a000179", "6e15010185"]
        assert _frames(timeline, "connect") == [
            "00" if raw else "6e02010071", *queries,
            ("6e200d080301380102030406ef", "6e200d08030138071002133944")[instant],
        ]
        assert _replies(timeline, "connect") == list(
            zip(queries, ("6e09010078", "6e0e00037f", "6e16010186"), strict=True)
        )
        assert _published(timeline, "avocado_clock") == ["available"]
        assert not _published(timeline, "motor_angles")
        assert _frames(timeline, "massage_head_up") == (
            ["4c", "6e"] if raw else ["6e01004cbb", _STOP]
        )
        for key in ("flat", "10", "20", "30"):
            command = f"button:avocado_long_{key}"
            assert _frames(timeline, command) == ["00" if raw else "6e0100006f"]
            assert snapshot["scenarios"][sid]["commands"][command]["writes"][0][0] == 3000
        assert _replies(timeline, "alarm:set") == [
            ("6e200d0501010100062d58a1cf", "6e200d0501030100062d58a1d1"),
            ("6e2008050100009c", "6e200d0501020100062d58a1d0"),
        ]
        assert _frames(timeline, "alarm:cancel") == ["6e200d0501010100062d58a0ce"]
        assert _frames(timeline, "alarm:enable") == ["6e200d0501010100062d58a1cf"]
        assert _frames(timeline, "alarm:disable") == ["6e200d0501010100062d58a0ce"]
        for wake, suffix in (
            ("anti_snore", "46a1bd"), ("zero_g", "45a1bc"), ("lounge", "59a1d0"),
            ("memory_1", "2ea1a5"), ("memory_2", "2fa1a6"),
        ):
            key = f"alarm:set:{wake}"
            assert _frames(timeline, key) == ["6e200d0501010100062d" + suffix, "6e2008050100009c"]
            assert len(_replies(timeline, key)) == 2
        assert _frames(timeline, "alarm:delete") == ["6e2008050201019f"]
        assert _frames(timeline, "alarm:reuse") == _frames(timeline, "alarm:set")
        assert _frames(timeline, "alarm:delete_and_refresh") == ["6e2008050201019f", "6e2008050100009c"]
        assert not _replies(timeline, "alarm:delete_and_refresh")
        records = _published(timeline, "avocado_alarms")
        assert records[-1] == []
        assert [
            {"slot": 1, "hour": 6, "minute": 45, "wake_action": "tv",
             "weekdays": ["monday", "wednesday"], "enabled": False}
        ] in records


@pytest.mark.parametrize("instant", [0, 1])
def test_avocado_2_reports_and_framed_alarms(snapshot: wire_store.Snapshot, instant: int) -> None:
    for sid in ("avocado_2", "avocado_2:P4RN:w1"):
        timeline = _timeline(snapshot, sid, instant)
        raw = sid == "avocado_2"
        assert _frames(timeline, "connect")[1:3] == [
            ("6e200c080201695735a5003f", "6e200c0802016a57eef00549")[instant],
            ("6e200d080301380102030405ee", "6e200d08030138071002133843")[instant],
        ]
        assert _published(timeline, "avocado_clock") == ["available"]
        assert _published(timeline, "avocado_check") == ["start", "stop"]
        assert _frames(timeline, "massage_head_up") == ["4c" if raw else "6e01004cbb"]
        assert _replies(timeline, "head_up") == [("6e" if raw else _STOP, "6e90302755")]
        assert _replies(timeline, "head_down") == [("6e" if raw else _STOP, "6e90301e4c")]
        for wake, suffix in (
            ("tv", "58a1cf"), ("anti_snore", "46a1bd"), ("zero_g", "45a1bc"),
            ("lounge", "59a1d0"), ("memory_1", "2ea1a5"), ("memory_2", "2fa1a6"),
        ):
            command = f"alarm:set:{wake}"
            assert _frames(timeline, command) == ["6e200d0501010100062d" + suffix]
            assert len(_replies(timeline, command)) == 1
        assert _frames(timeline, "alarm:disable") == ["6e200d0501010100062d2fa0a5"]
        assert _frames(timeline, "alarm:enable") == ["6e200d0501010100062d2fa1a6"]
        assert _frames(timeline, "alarm:delete") == ["6e2008050201019f"]
        assert _published(timeline, "avocado_alarms")[-1] == []
