"""Frozen King Care 1.1.25 frames and replies, transcribed from the accepted report.

``SHARED`` rows come out of the Smartlife codec unchanged. The rest need this
app's own codec. S6+ and S8+ rows are left out: no setup path reaches them.
"""

from datetime import date, datetime, time

from custom_components.adjustable_bed.codec import king_care as c
from custom_components.adjustable_bed.codec.smartlife import Alarm


def _alarm(side: str, index: int, on: bool, at: time, days: str) -> Alarm:
    return Alarm(side, index, on, at, tuple(i for i, d in enumerate(days) if d == "1"))


SHARED = (
    ("V01", c.firmness("L", 5), b"<CTL5>"),
    ("V02", c.firmness("R", 9), b"<CTR9>"),
    ("V03", c.firmness("C", 3), b"<CTC3>"),
    ("V04", c.firmness("L"), b"<CTL0>"),
    ("V05", c.firmness("L", 7, zone="S"), b"<CSL7>"),
    ("V06", c.firmness("R", 4, zone="W"), b"<CWR4>"),
    ("V07", c.firmness("C", 6, zone="H"), b"<CHC6>"),
    ("V08", c.firmness("L", 1, zone="C"), b"<CCL1>"),
    ("V10", c.ZONES, b"<CZ>"),
    ("V11", c.firmness("L", 5, save=True), b"<UML5>"),
    ("V12", c.firmness("R", 3, zone="W", save=True), b"<UWR3>"),
    ("V15", c.relaxation("L", True), b"<RXLST>"),
    ("V16", c.relaxation("L", False), b"<RXLED>"),
    ("V17", c.speed("R", True), b"<RXRSP>"),
    ("V18", c.speed("R", False), b"<RXRSC>"),
    ("V19", c.relax_time("L", 5), b"<RTL05>"),
    ("V20", c.relax_time("C", 15), b"<RTC15>"),
    ("V21", c.relax_time("L"), b"<RTLG0>"),
    ("V22", c.relaxation("L"), b"<RXLG0>"),
    ("V23", c.relax_speed("L"), b"<RXLS0>"),
    ("V36", c.relief("L", 2), b"<BPLEN>"),
    ("V37", c.relief("R", 0), b"<BPRDS>"),
    ("V38", c.relief("C", 1), b"<BPCOT>"),
    ("V39", c.relief("L"), b"<BRL>"),
    ("V40", c.self_check("L", True), b"<LGLE>"),
    ("V41", c.self_check("R", False), b"<LGRD>"),
    ("V42", c.self_check("L"), b"<LGL>"),
    ("V43", c.RESET_CELLS, b"<INST>"),
    ("V44", c.RESET_PROGRESS, b"<ING0>"),
    ("V45", c.mode(True), b"<OMEN>"),
    ("V46", c.mode(False), b"<OMDS>"),
    ("V47", c.MODE, b"<OM>"),
    ("V48", c.pressure("L"), b"<PDL>"),
    (
        "V49",
        c.write_alarm(_alarm("L", 1, True, time(7), "1111100")),
        b"<ASL011107001111100>",
    ),
    (
        "V50",
        c.write_alarm(_alarm("R", 2, False, time(22, 30), "1111111")),
        b"<ASR021022301111111>",
    ),
    ("V51", c.delete_alarm(_alarm("L", 3, True, time(7), "0000000")), b"<ASL030007000000000>"),
    ("V52", c.ALARMS, b"<AG>"),
    ("V59", c.DATES, b"<DSL>"),
    ("V60", c.turns("R", date(2026, 12, 1), date(2026, 12, 21)), b"<DGR261201261221>"),
)
OWN = (
    ("V09", c.zone_firmness("R", "H"), b"<CHR0>"),
    ("V13", c.saved_firmness("L"), b"<UML>"),
    ("V14", c.saved_firmness("L", "S"), b"<USL>"),
    ("V24", c.care("L", "head", 3), b"<WCLC3>"),
    ("V25", c.care("R", "back", 5), b"<WARC5>"),
    ("V26", c.care("L", "legs", 4, run=False), b"<WBLP4>"),
    ("V28", c.care("R", "legs"), b"<WBRS>"),
    ("V29", c.posture("L", "head", "up"), b"<SHLU>"),
    ("V30", c.posture("R", "back", "down"), b"<SWRD>"),
    ("V31", c.posture("L", "legs", "pause"), b"<SLLP>"),
    ("V32", c.posture("L", "back"), b"<SWLS>"),
    ("V33", c.flat("L", True), b"<SFLC>"),
    ("V34", c.flat("L", False), b"<SFLP>"),
    ("V35", c.flat("R"), b"<SFRS>"),
    ("V53", c.clock(datetime(2026, 12, 21, 21, 5, 9)), b"<ST2612212105109>"),
    ("V54", c.clock(datetime(2026, 12, 20, 8)), b"<ST2612200800700>"),
    ("V56", c.DELETE_SLEEP_DATA, b"<TTA>"),
    ("V57", c.BUSY, b"<SG>"),
    ("V58", c.DISMISS_ALARM, b"<AE>"),
    ("PTR", c.flat_remaining("L"), b"<PTRL>"),
    ("AM", c.alarm_activity("L"), b"<AMLS>"),
)
# The connect-time command with no known effect. The integration never sends it.
UNKNOWN = b"<TTE>"

WRAPPED = (
    (b"<CTL5>", "fe323030373c43544c353efd"),
    (b"<OM>", "fe323030353c4f4d3efd"),
    (b"<ASL011107001111100>", "fe323032313c41534c3031313130373030313131313130303efd"),
)

R = c.Reply
REPLIES = (
    ("<CPL510>", (R("CP", "L", (5, True, 0)),)),
    ("<CPR405><CPL505>", (R("CP", "R", (4, False, 5)), R("CP", "L", (5, False, 5)))),
    ("<CZ555544443333010>", (R("CZ", "", tuple(map(int, "555544443333010"))),)),
    ("<WCLI2A>", (R("WC", "L", ("running", 2, 10)),)),
    ("<SHLU3>", (R("SH", "L", ("raising", 3)),)),
    ("<SFLI040>", (R("SF", "L", (True, 40)),)),
    (
        "<SFLK000>",
        (
            R("SH", "L", (None, 0)),
            R("SW", "L", (None, 0)),
            R("SL", "L", (None, 0)),
            R("SF", "L", (False, None)),
        ),
    ),
    ("<RRLAC30500A>", (R("RR", "L", ("running", "0500")),)),
    ("<PRL045,150,200,000>", (R("PR", "L", (45, 150, 150, 0)),)),
    ("<ARL01107001111100>", (R("AR", "L", _alarm("L", 1, True, time(7), "1111100")),)),
    ("<INAE3>", (R("IN", "", (3, None)),)),
    ("<RSL20>", (R("RS", "L", 5),)),
    # Shapes of the remaining reply patterns.
    ("<CSL71><CHR3>", (R("CS", "L", (7, True)), R("CH", "R", (3, None)))),
    ("<UMC6>", (R("UM", "C", 6),)),
    ("<RX10>", (R("RX", "", (True, False)),)),
    ("<WARK>", (R("WA", "R", ("idle", None, None)),)),
    ("<BSROT>", (R("BS", "R", "once"),)),
    ("<LTRE>", (R("LT", "R", True),)),
    ("<INAC2>", (R("IN", "", (2, True)),)),
    ("<INCM>", (R("IN", "", (None, False)),)),
    ("<OSEN>", (R("OS", "", True),)),
    ("<PTRL0090>", (R("PTR", "L", 90),)),
    ("<AMLI3>", (R("AM", "L", (True, 60)),)),
    ("<AMRK>", (R("AM", "R", (False, None)),)),
    ("<SRRW>", (R("SR", "", True),)),
    ("<SRNP>", (R("SR", "", False),)),
    ("<M3R1>", (R("VER", "", "V3.0"),)),
    ("<DSL261201261215>", (R("DS", "L", (date(2026, 12, 1), date(2026, 12, 15))),)),
    ("<DSL000000000000>", (R("DS", "L", None),)),
    ("<DSL261399261215>", (R("DS", "L", None),)),
)
