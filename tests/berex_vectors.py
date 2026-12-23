"""Frozen BEREX Smart Mattress 1.0.2 (4) frames, replies and product IDs from the accepted report.

Every request comes out of the shared Smartlife and King Care codecs.
"""

from datetime import date, datetime, time

from custom_components.adjustable_bed.codec import king_care as c
from custom_components.adjustable_bed.codec.smartlife import Alarm


def _alarm(side: str, index: int, on: bool, at: time, days: str) -> Alarm:
    return Alarm(side, index, on, at, tuple(i for i, d in enumerate(days) if d == "1"))


WEEK = _alarm("L", 1, True, time(6, 30), "1111100")
TX = (
    ("T01", c.mode(True), b"<OMEN>"),
    ("T02", c.mode(False), b"<OMDS>"),
    ("T03", c.firmness("L", 5), b"<CTL5>"),
    ("T04", c.firmness("R", 1), b"<CTR1>"),
    ("T05", c.firmness("C", 9), b"<CTC9>"),
    ("T06", c.firmness("L", 5, save=True), b"<UML5>"),
    ("T07", c.firmness("C", 7, save=True), b"<UMC7>"),
    ("T08", c.firmness("L", 3, zone="S"), b"<CSL3>"),
    ("T09", c.firmness("R", 4, zone="W"), b"<CWR4>"),
    ("T10", c.firmness("C", 6, zone="H"), b"<CHC6>"),
    ("T11", c.firmness("L", 9, zone="C"), b"<CCL9>"),
    ("T12", c.firmness("L", 3, zone="S", save=True), b"<USL3>"),
    ("T13", c.firmness("R", 4, zone="W", save=True), b"<UWR4>"),
    ("T14", c.firmness("C", 6, zone="H", save=True), b"<UHC6>"),
    ("T15", c.firmness("L", 9, zone="C", save=True), b"<UCL9>"),
    ("T16", c.relaxation("L", True), b"<RXLST>"),
    ("T17", c.relaxation("C", False), b"<RXCED>"),
    ("T18", c.speed("R", True), b"<RXRSP>"),
    ("T19", c.speed("L", False), b"<RXLSC>"),
    ("T20", c.relax_time("L", 5), b"<RTL05>"),
    ("T21", c.relax_time("C", 15), b"<RTC15>"),
    ("T22", c.self_check("L", True), b"<LGLE>"),
    ("T23", c.self_check("R", False), b"<LGRD>"),
    ("T24", c.relief("L", 0), b"<BPLDS>"),
    ("T25", c.relief("R", 1), b"<BPROT>"),
    ("T26", c.relief("C", 2), b"<BPCEN>"),
    ("T27", c.posture("L", "head", "up"), b"<SHLU>"),
    ("T28", c.posture("R", "back", "down"), b"<SWRD>"),
    ("T29", c.posture("L", "legs", "pause"), b"<SLLP>"),
    ("T30", c.flat("L", True), b"<SFLC>"),
    ("T31", c.flat("R", False), b"<SFRP>"),
    ("T32", c.posture("L", "head"), b"<SHLS>"),
    ("T33", c.flat("R"), b"<SFRS>"),
    ("T34", c.care("L", "head", 3), b"<WCLC3>"),
    ("T35", c.care("R", "back", 4), b"<WARC4>"),
    ("T36", c.care("L", "legs", 5), b"<WBLC5>"),
    ("T37", c.stop_care("R", "back"), b"<WARP>"),
    ("T38", c.care("R", "legs"), b"<WBRS>"),
    ("T39", c.clock(datetime(2026, 12, 23, 7, 5, 9)), b"<ST2612230705309>"),
    ("T40", c.clock(datetime(2027, 1, 3, 23, 59, 58)), b"<ST2701032359758>"),
    ("T41", WEEK.write(), b"<ASL011106301111100>"),
    ("T42", _alarm("R", 5, False, time(22), "1111111").write(), b"<ASR051022001111111>"),
    ("T43", WEEK.write(delete=True), b"<ASL010106301111100>"),
    ("T44", c.turns("L", date(2026, 12, 1), date(2026, 12, 22)), b"<DGL261201261222>"),
    ("T45", c.RESET_CELLS, b"<INST>"),
    ("T46", c.relief("C", 0), b"<BPCDS>"),
    ("T47", c.relief("C", 1), b"<BPCOT>"),
    ("T48", c.relief("C", 2), b"<BPCEN>"),
    ("Q01", c.MODE, b"<OM>"),
    ("Q02", c.firmness("L"), b"<CTL0>"),
    ("Q03", c.firmness("R"), b"<CTR0>"),
    ("Q04", c.firmness("C"), b"<CTC0>"),
    ("Q05", c.saved_firmness("L"), b"<UML>"),
    ("Q06", c.saved_firmness("R"), b"<UMR>"),
    ("Q07", c.saved_firmness("C"), b"<UMC>"),
    ("Q08", c.ZONES, b"<CZ>"),
    ("Q09", c.MEMORIES, b"<UZ>"),
    ("Q10", c.relaxation("L"), b"<RXLG0>"),
    ("Q11", c.relaxation("R"), b"<RXRG0>"),
    ("Q12", c.relaxation("C"), b"<RXCG0>"),
    ("Q13", c.relax_speed("L"), b"<RXLS0>"),
    ("Q14", c.relax_time("L"), b"<RTLG0>"),
    ("Q15", c.relax_time("R"), b"<RTRG0>"),
    ("Q16", c.relax_time("C"), b"<RTCG0>"),
    ("Q17", c.self_check("L"), b"<LGL>"),
    ("Q18", c.self_check("R"), b"<LGR>"),
    ("Q19", c.relief("L"), b"<BRL>"),
    ("Q20", c.relief("R"), b"<BRR>"),
    ("Q21", c.relief("C"), b"<BRC>"),
    ("Q22", c.pressure("L"), b"<PDL>"),
    ("Q23", c.pressure("R"), b"<PDR>"),
    ("Q24", c.RESET_PROGRESS, b"<ING0>"),
    ("Q25", c.VERSION, b"<VG>"),
    ("Q26", c.ALARMS, b"<AG>"),
    ("Q27", c.DATES, b"<DSL>"),
)

R = c.Reply


def _zones(op: str, *sides: tuple[str, str, bool | None]) -> tuple[c.Reply, ...]:
    return tuple(
        R(op + zone, side, int(level) if busy is None else (int(level), busy))
        for side, levels, busy in sides
        for zone, level in zip("SWHC", levels, strict=True)
    )


_SAVED = (R("UM", "L", 5), R("UM", "R", 6), R("UM", "C", 7))
# id, frame, all-mode, decoded replies
RX = (
    ("R01", "<OSEN>", False, (R("OS", "", True),)),
    ("R02", "<CPL51>", False, (R("CP", "L", (5, True, None)),)),
    ("R03", "<CHR40>", False, (R("CH", "R", (4, False)),)),
    (
        "R04",
        "<CZ123456787654010>",
        False,
        _zones("C", ("L", "1234", False), ("R", "5678", True)),
    ),
    ("R05", "<CZ123456787654001>", True, _zones("C", ("C", "7654", True))),
    ("R06", "<UMR6>", False, (R("UM", "R", 6),)),
    ("R07", "<UWL2>", False, (R("UW", "L", 2),)),
    (
        "R08",
        "<UZ567123443219876>",
        False,
        _SAVED + _zones("U", ("L", "1234", None), ("R", "4321", None)),
    ),
    ("R09", "<UZ567123443219876>", True, _SAVED + _zones("U", ("C", "9876", None))),
    ("R10", "<RRLAC>", False, (R("RR", "L", ("running", None)),)),
    ("R11", "<RX10>", False, (R("RX", "", (True, False)),)),
    ("R12", "<RSR15>", False, (R("RS", "R", 15),)),
    ("R13", "<FVxxx102>", False, (R("VER", "", "1.0.2"),)),
    ("R14", "<INAC>", False, (R("IN", "", (None, True)),)),
    ("R15", "<LTLE>", False, (R("LT", "L", True),)),
    ("R16", "<BSROT>", False, (R("BS", "R", "once"),)),
    ("R17", "<PRL010,075,150,200>", False, (R("PR", "L", (10, 75, 150, 150)),)),
    ("R18", "<WALI>", False, (R("WA", "L", ("running", None, None)),)),
    ("R19", "<SHLU3>", False, (R("SH", "L", ("raising", None)),)),
    ("R20", "<SLRE4>", False, (R("SL", "R", ("idle", 4)),)),
    (
        "R21",
        "<SFLI123>",
        False,
        (
            R("SH", "L", (None, 1)),
            R("SW", "L", (None, 2)),
            R("SL", "L", (None, 3)),
            R("SF", "L", "running"),
        ),
    ),
    (
        "R22",
        "<SPR456>",
        False,
        (R("SH", "R", (None, 4)), R("SW", "R", (None, 5)), R("SL", "R", (None, 6))),
    ),
    (
        "R23",
        "<DSL261201261222>",
        False,
        (R("DS", "", (date(2026, 12, 1), date(2026, 12, 22))),),
    ),
    ("R24", "<DGL026122201020304>", False, (R("DG", "L", "<DGL026122201020304>"),)),
    ("R25", "<DGL101020304050607>", False, (R("DG", "L", "<DGL101020304050607>"),)),
    ("R26", "<ARL01106301111100>", False, (R("AR", "L", WEEK),)),
)
# Synthetic product ID, advertised name and the model, or None when they do not match.
IDS = (
    ("I01", "COW1DK234567812345", "COWAY_DK12345", "berex_deluxe_plus_double"),
    ("I02", "COW1BS234567854321", "COW-BS54321", "berex_deluxe_single"),
    ("I03", "COW1CQ234567800001", "COWCQ00002", None),
    ("I04", "ABC1DS234567812345", "ABC_D-12345", "berex_deluxe_plus_single"),
)
