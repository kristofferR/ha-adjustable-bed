"""Receiver-driven startup, command order and clock changes for both registrations."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.smartlife import CHANNEL


@pytest.mark.parametrize("route", ("smartlife", "smartlife:cow", "smartlife:combined"))
@pytest.mark.parametrize("instant", (0, 1))
def test_two_way_sessions(route, instant):
    snapshot = wire_store.load(family="smartlife")
    case = snapshot["scenarios"][route]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    assert set(info["time_controls"]) == {"alarm", "clock"}
    writes = defaultdict(list)
    at = defaultdict(list)
    for op in wire_contract.timeline(case, snapshot["chars"], instant).operations:
        assert op.characteristic == CHANNEL
        if op.kind == "notify":
            continue
        assert op.kind is False
        writes[op.command].append(op.payload)
        at[op.command].append(op.at_ms)
    cow = route != "smartlife"
    combined = route == "smartlife:combined"
    start = [b"<ST26010203046>", b"<ST26071602195>"][instant]
    assert writes["connect"] == [
        start,
        *([b"<OM>"] if cow else []),
        *([b"<CTC0>"] if combined else [b"<CTL0>", b"<CTR0>"]),
        *([b"<DSL>"] if cow else []),
    ]
    if cow:
        assert writes["async_refresh_diagnostics"][:2] == [
            b"<DGL261201261215>",
            b"<DGR261201261215>",
        ]
        assert writes["total:poll"][:4] == [b"<PDL>", b"<PDR>", b"<OM>", b"<RXLS0>"]
        assert writes["alarm:toggle"] == [
            b"<AG>",
            b"<ASC011007051111100>",
            b"<ASC011007051111100>",
            b"<AG>",
        ]
        assert writes["alarm:delete"] == [b"<AG>", b"<ASC010106450000011>", b"<AG>"]
        times = at["alarm:toggle"]
        assert times[2] - times[1] == times[3] - times[2] == 1007
        assert at["alarm:delete"][-1] - at["alarm:delete"][-2] == 2007
    else:
        assert writes["alarm:toggle"] == [
            b"<AG>",
            b"<ASL011007051111100>",
            b"<ASR021007051111100>",
            b"<AG>",
        ]
        assert writes["schedule"] == [b"<LSLEN0705>", b"<LGL>"]
    key = "button:smartlife_" + ("combined" if combined else "left") + "_shoulder_firmness_recall"
    assert writes[key][-1] == writes[key][-2]
    assert at[key][-1] - at[key][-2] == 7


@pytest.mark.parametrize("variant", ["iobed_remote", "adaptive_sleep", "auto_pilot"])
@pytest.mark.parametrize("layout", ["single", "dual"])
@pytest.mark.parametrize("instant", [0, 1])
def test_mobile_sessions(variant, layout, instant):
    single = layout == "single"
    snapshot = wire_store.load(family="smartlife")
    case = snapshot["scenarios"][f"smartlife:{variant}:{layout}"]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    assert set(info["time_controls"]) == {"alarm", "clock"}
    writes = defaultdict(list)
    at = defaultdict(list)
    for op in wire_contract.timeline(case, snapshot["chars"], instant).operations:
        assert op.characteristic == CHANNEL
        if op.kind == "notify":
            continue
        assert op.kind is single
        writes[op.command].append(op.payload)
        at[op.command].append(op.at_ms)
    assert writes["connect"] == [
        (b"<ST26010203046>", b"<ST26071602195>")[instant],
        b"<RXLG0>",
        b"<DCLD>",
        b"<AG>",
        b"<CTL0>",
        b"<ING0>",
    ]
    assert at["connect"] == [0, 7, 214, 421, 1014, 2021]
    assert writes["button:smartlife_refresh"] == [
        b"<VG>",
        b"<LGL>",
        *([] if single else [b"<LGR>"]),
        b"<BRL>",
        b"<BRR>",
        b"<RTLG0>",
        *([] if single else [b"<RTRG0>"]),
    ]
    refresh = at["button:smartlife_refresh"]
    assert refresh[-1] - refresh[0] == (6028 if single else 7042)
    assert writes["history:LY"] == [b"<DCLY>", b"<DGL260000>"]
    assert at["history:LY"][1] - at["history:LY"][0] == 107
    assert at["history:LY"][0] - at["history:LM"][-1] == 2000
    if not single:
        assert writes["history:RY"] == [b"<DCRY>", b"<DGR260000>"]
        assert writes["alarm:delete:R"] == [b"<AG>", b"<ASL020001010001000>", b"<AG>"]
    for s in ("left",) if single else ("left", "right"):
        for key in (
            f"switch:smartlife_{s}_relaxation=off",
            f"number:smartlife_{s}_firmness=9",
            f"select:smartlife_{s}_minutes=20",
        ):
            assert at[key][-1] - at[key][-2] == 1007


@pytest.mark.parametrize("layout", ["single", "dual"])
@pytest.mark.parametrize("instant", [0, 1])
def test_iobed_sessions(layout, instant):
    from scripts.wire_beds._smartlife_iobed import DUAL, SINGLE, SPARE_WRITER

    single = layout == "single"
    reply, receive = (SINGLE if single else DUAL)[1]
    snapshot = wire_store.load(family="smartlife")
    case = snapshot["scenarios"][f"smartlife:iobed:{layout}"]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    assert set(info["time_controls"]) == {"alarm", "clock"}
    writes, copies, at = defaultdict(list), defaultdict(list), defaultdict(list)
    for op in wire_contract.timeline(case, snapshot["chars"], instant).operations:
        if op.kind == "notify":
            assert op.characteristic == reply
        elif op.characteristic == SPARE_WRITER:
            assert op.kind is True
            copies[op.command].append(op.payload)
        else:
            assert op.characteristic == receive and op.kind is single
            writes[op.command].append(op.payload)
            at[op.command].append(op.at_ms)
    # A module with two writable characteristics gets every frame on both.
    assert copies == ({} if single else writes)
    assert writes["connect"] == [
        b"<VG>",
        b"<RXLG0>",
        b"<CTL0>",
        b"<ING0>",
        (b"<ST26010203046>", b"<ST26071602195>")[instant],
        b"<QGL>",
        b"<AG>",
    ]
    step = 7 if single else 14  # Each write takes 7 ms.
    gaps = [later - now for now, later in zip(at["connect"], at["connect"][1:], strict=False)]
    assert gaps == [step, 200 + step, 200 + step, step, 200 + step, 200 + step]
    relief = [writes["button:smartlife_refresh"].index(f) for f in (b"<BRL>", b"<BRR>")]
    refresh = at["button:smartlife_refresh"]
    assert refresh[relief[1]] - refresh[relief[0]] == 500 + step
    assert at["poll"][1] - at["poll"][0] == at["poll"][2] - at["poll"][1] == 300 + step
    side = "L" if single else "R"
    assert writes["sync_clock"] == writes["connect"][4:5]
    assert writes["alarm:add:" + side][1] == (
        b"<ASL011107051111100>" if single else b"<ASR021107051111100>"
    )
    name = "left" if single else "right"
    minutes = at[f"select:smartlife_{name}_minutes=20"]
    assert minutes[1] - minutes[0] == 200 + step
    assert writes[f"switch:smartlife_{name}_relaxation=off"] == [
        f"<RX{side}ED>".encode(),
        f"<RX{side}G0>".encode(),
    ]
    assert writes[f"number:smartlife_{name}_firmness=9"] == [f"<CT{side}9>".encode()]
    published = [
        (key, value)
        for _, _, _, key, value in info["published"]
        if key == f"smartlife_{name}_adjusting"
    ]
    # The mattress reports that it is moving to the level, and later that it is there.
    assert (f"smartlife_{name}_adjusting", True) in published
    assert published[-1][1] is False


BEREX = tuple(
    f"smartlife:berex:{model}"
    for model in (
        "standard_single",
        "standard_double",
        "deluxe_single",
        "deluxe_double",
        "deluxe_plus_single",
        "deluxe_plus_double",
        "combined",
    )
)


@pytest.mark.parametrize("route", BEREX)
@pytest.mark.parametrize("instant", (0, 1))
def test_berex_sessions(route, instant):
    snapshot = wire_store.load(family="smartlife")
    case = snapshot["scenarios"][route]
    wire_store.require_full(case)
    writes, at = defaultdict(list), defaultdict(list)
    for op in wire_contract.timeline(case, snapshot["chars"], instant).operations:
        assert op.characteristic == CHANNEL
        if op.kind != "notify":
            assert op.kind is False
            writes[op.command].append(op.payload)
            at[op.command].append(op.at_ms)
    single = route.endswith("single")
    clock = (b"<ST26010203045", b"<ST26071602194")[instant]  # Friday, then Thursday in Nepal.
    start = writes["connect"]
    assert start[0].startswith(clock) and len(start[0]) == 17
    assert start[1:] == ([] if single else [b"<OM>"])
    assert writes["sync_clock"][0].startswith(clock[:11])
    for command, times in at.items():
        gaps = [later - now for now, later in zip(times, times[1:], strict=False)]
        assert all(gap >= 200 for gap in gaps), command
    everything = [text for rows in writes.values() for text in rows]
    # The reset and the mode only follow their own controls.
    for frame, controls in (
        (b"<INST>", {"button:king_care_reset_cells", "reset"}),
        (b"<OMEN>", {"switch:king_care_combined=on", "mode"}),
    ):
        assert {name for name, rows in writes.items() if frame in rows} <= controls
    if "deluxe_plus" in route:
        for command in ("lease:expire", "lease:stop"):
            texts = writes[command]
            assert texts.index(b"<SHLU>") < texts.index(b"<SHLP>")
            # Every other part and the flattening have ended before one may move.
            before = texts[: texts.index(b"<SHLU>")]
            assert {b"<SFLS>", b"<SHLS>", b"<SWLS>", b"<SLLS>"} <= set(before)
        reported = [
            value
            for *_, key, value in wire_contract.timeline(case, snapshot["chars"], instant).published
            if key == "king_care_left_head_level"
        ]
        assert max(reported) == 9 and min(reported) == 0
    else:
        assert not any(text.startswith((b"<SH", b"<SF", b"<WC")) and text[4:5] in b"UDC" for text in everything)
