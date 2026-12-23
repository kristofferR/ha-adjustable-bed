"""Frozen F1 frames per Jiecang profile, the vectors the codec must reproduce.

App profiles list every single-frame literal in the test vectors of their
accepted APK Protocol Audit report, plus fixed frames the report lists only
among its protocol commands (the Dreamask and Dreamotion automatic-light
toggle). The legacy route has no accepted report;
its vectors are the frames the pre-v5 controller sent.
"""

FROZEN_FRAMES: dict[str, frozenset[str]] = {
    # pre-v5 JiecangController (smartbed-mqtt reverse engineering)
    "legacy": frozenset(
        {
            "f1f1010101037e",
            "f1f1020101047e",
            "f1f1030101057e",
            "f1f1040101067e",
            "f1f1070101097e",
            "f1f10801010a7e",
            "f1f10901010b7e",
            "f1f10a01010c7e",
            "f1f10b01010d7e",
            "f1f10c01010e7e",
            "f1f10d01010f7e",
            "f1f10f000f7e",
            "f1f1100108197e",
            "f1f11101081a7e",
            "f1f1120208001c7e",
            "f1f1120208011d7e",
            "f1f1120208021e7e",
            "f1f1120208031f7e",
            "f1f112020804207e",
            "f1f112020805217e",
            "f1f112020806227e",
            "f1f112020807237e",
            "f1f112020808247e",
            "f1f112020809257e",
            "f1f11202080a267e",
            "f1f1140208001e7e",
            "f1f1140208011f7e",
            "f1f114020802207e",
            "f1f114020803217e",
            "f1f114020804227e",
            "f1f114020805237e",
            "f1f114020806247e",
            "f1f114020807257e",
            "f1f114020808267e",
            "f1f114020809277e",
            "f1f11402080a287e",
            "f1f116010a217e",
            "f1f1170101197e",
            "f1f11801011a7e",
            "f1f14e004e7e",
        }
    ),
    # Comfort Motion 2.2.1 report (com.jiecang.app.android.jiecangbed-2.2.1-2026-11-03-bulk101-188-001)
    "comfort_motion": frozenset(
        {
            "f1f10000007e",
            "f1f1000101027e",
            "f1f1000102037e",
            "f1f1000108097e",
            "f1f100010b0c7e",
            "f1f1000140417e",
            "f1f1010101037e",
            "f1f1020101047e",
            "f1f1030101057e",
            "f1f1040101067e",
            "f1f1050101077e",
            "f1f1060101087e",
            "f1f1070101097e",
            "f1f10801010a7e",
            "f1f10901010b7e",
            "f1f10a01010c7e",
            "f1f10b01010d7e",
            "f1f10c01010e7e",
            "f1f10d01010f7e",
            "f1f10e000e7e",
            "f1f10f000f7e",
            "f1f1100108197e",
            "f1f11101081a7e",
            "f1f1120208001c7e",
            "f1f1120208011d7e",
            "f1f1120208021e7e",
            "f1f1120208031f7e",
            "f1f112020804207e",
            "f1f112020805217e",
            "f1f112020806227e",
            "f1f112020807237e",
            "f1f112020808247e",
            "f1f112020809257e",
            "f1f11202080a267e",
            "f1f1140208001e7e",
            "f1f1140208011f7e",
            "f1f114020802207e",
            "f1f114020803217e",
            "f1f114020804227e",
            "f1f114020805237e",
            "f1f114020806247e",
            "f1f114020807257e",
            "f1f114020808267e",
            "f1f114020809277e",
            "f1f11402080a287e",
            "f1f1160101187e",
            "f1f116010a217e",
            "f1f1170101197e",
            "f1f11801011a7e",
            "f1f11901011b7e",
            "f1f11a01011c7e",
            "f1f11b01011d7e",
            "f1f11c01011e7e",
            "f1f14e004e7e",
        }
    ),
    # Dreamask 1.0.8 report (com.jiecang.dreamask.app.android.bed-1.0.8-20260827)
    "dreamask": frozenset(
        {
            "f1f1000102037e",
            "f1f1000108097e",
            "f1f100010b0c7e",
            "f1f1000110117e",
            "f1f1000140417e",
            "f1f1000150517e",
            "f1f100020100037e",
            "f1f100024000427e",
            "f1f1010101037e",
            "f1f101020000037e",
            "f1f1020101047e",
            "f1f102020000047e",
            "f1f1030101057e",
            "f1f103020000057e",
            "f1f1040101067e",
            "f1f104020000067e",
            "f1f1050101077e",
            "f1f1060101087e",
            "f1f1070101097e",
            "f1f107020000097e",
            "f1f10801010a7e",
            "f1f1080200000a7e",
            "f1f10901010b7e",
            "f1f1090200000b7e",
            "f1f10a0200000c7e",
            "f1f10b0200000d7e",
            "f1f10c0200000e7e",
            "f1f10d0200000f7e",
            "f1f10e000e7e",
            "f1f10f020000117e",
            "f1f1100108197e",
            "f1f11101081a7e",
            "f1f111020000137e",
            "f1f112020000147e",
            "f1f112020002167e",
            "f1f112020003177e",
            "f1f112020004187e",
            "f1f1120208001c7e",
            "f1f1120208011d7e",
            "f1f1120208021e7e",
            "f1f1120208031f7e",
            "f1f112020804207e",
            "f1f112020805217e",
            "f1f112020806227e",
            "f1f112020807237e",
            "f1f112020808247e",
            "f1f112020809257e",
            "f1f11202080a267e",
            "f1f1140208001e7e",
            "f1f1140208011f7e",
            "f1f114020802207e",
            "f1f114020803217e",
            "f1f114020804227e",
            "f1f114020805237e",
            "f1f114020806247e",
            "f1f114020807257e",
            "f1f114020808267e",
            "f1f114020809277e",
            "f1f11402080a287e",
            "f1f1160101187e",
            "f1f116010a217e",
            "f1f116020000187e",
            "f1f1170101197e",
            "f1f11801011a7e",
            "f1f11901011b7e",
            "f1f11a01011c7e",
            "f1f11b01011d7e",
            "f1f11c01011e7e",
            "f1f1200101227e",
            "f1f120020000227e",
            "f1f1210101237e",
            "f1f121020000237e",
            "f1f122020000247e",
            "f1f122020002267e",
            "f1f122020003277e",
            "f1f122020004287e",
            "f1f1220208002c7e",
            "f1f1220208012d7e",
            "f1f1220208022e7e",
            "f1f1220208032f7e",
            "f1f122020804307e",
            "f1f1230101257e",
            "f1f123020000257e",
            "f1f1240101267e",
            "f1f124020000267e",
            "f1f1280200002a7e",
            "f1f1290200002b7e",
            "f1f12a0200002c7e",
            "f1f12b0200002d7e",
            "f1f12c0200002e7e",
            "f1f12d0200002f7e",
            "f1f14e004e7e",
            "f1f14e020000507e",
            "f1f15007000101040000005d7e",
            "f1f1500738081b040c22381c7e",
            "f1f1510801012a061e030203b17e",
            "f1f151080101fe173b060004b57e",
            "f1f1520700000000000000597e",
            "f1f1520733221164012c01517e",
            "f1f15207ffffffffffff01547e",
        }
    ),
    # Dreamotion 1.0.5 report (com.jiecang.dreamotion.app.android.bed-1.0.5-20260827)
    "dreamotion": frozenset(
        {
            "f1f1000102037e",
            "f1f1000108097e",
            "f1f100010b0c7e",
            "f1f1000110117e",
            "f1f1000140417e",
            "f1f1000150517e",
            "f1f100020100037e",
            "f1f100024000427e",
            "f1f1010101037e",
            "f1f101020000037e",
            "f1f1020101047e",
            "f1f102020000047e",
            "f1f1030101057e",
            "f1f103020000057e",
            "f1f1040101067e",
            "f1f104020000067e",
            "f1f1050101077e",
            "f1f1060101087e",
            "f1f1070101097e",
            "f1f107020000097e",
            "f1f10801010a7e",
            "f1f1080200000a7e",
            "f1f10901010b7e",
            "f1f1090200000b7e",
            "f1f10a0200000c7e",
            "f1f10b0200000d7e",
            "f1f10c0200000e7e",
            "f1f10d0200000f7e",
            "f1f10e000e7e",
            "f1f10f020000117e",
            "f1f1100108197e",
            "f1f11101081a7e",
            "f1f111020000137e",
            "f1f112020000147e",
            "f1f112020002167e",
            "f1f112020003177e",
            "f1f112020004187e",
            "f1f1120208001c7e",
            "f1f1120208011d7e",
            "f1f1120208021e7e",
            "f1f1120208031f7e",
            "f1f112020804207e",
            "f1f112020805217e",
            "f1f112020806227e",
            "f1f112020807237e",
            "f1f112020808247e",
            "f1f112020809257e",
            "f1f11202080a267e",
            "f1f1140208001e7e",
            "f1f1140208011f7e",
            "f1f114020802207e",
            "f1f114020803217e",
            "f1f114020804227e",
            "f1f114020805237e",
            "f1f114020806247e",
            "f1f114020807257e",
            "f1f114020808267e",
            "f1f114020809277e",
            "f1f11402080a287e",
            "f1f1160101187e",
            "f1f116010a217e",
            "f1f116020000187e",
            "f1f1170101197e",
            "f1f11801011a7e",
            "f1f11901011b7e",
            "f1f11a01011c7e",
            "f1f11b01011d7e",
            "f1f11c01011e7e",
            "f1f1200101227e",
            "f1f120020000227e",
            "f1f1210101237e",
            "f1f121020000237e",
            "f1f122020000247e",
            "f1f122020002267e",
            "f1f122020003277e",
            "f1f122020004287e",
            "f1f1220208002c7e",
            "f1f1220208012d7e",
            "f1f1220208022e7e",
            "f1f1220208032f7e",
            "f1f122020804307e",
            "f1f1230101257e",
            "f1f123020000257e",
            "f1f1240101267e",
            "f1f124020000267e",
            "f1f1280200002a7e",
            "f1f1290200002b7e",
            "f1f12a0200002c7e",
            "f1f12b0200002d7e",
            "f1f12c0200002e7e",
            "f1f12d0200002f7e",
            "f1f14e004e7e",
            "f1f14e020000507e",
            "f1f15007000101040000005d7e",
            "f1f1500738081b040c22381c7e",
            "f1f1510801012a061e030203b17e",
            "f1f151080101fe173b060004b57e",
            "f1f1520700000000000000597e",
            "f1f1520733221164012c01517e",
            "f1f15207ffffffffffff01547e",
        }
    ),
    # Dream Motion HD 1.0.4 report (com.dreamhd.jiecang.android.pad.bed-1.0.4-2026-11-03-bulk101-188-002)
    "dreamhd": frozenset(
        {
            "f1f10000007e",
            "f1f1000101027e",
            "f1f1000108097e",
            "f1f1000110117e",
            "f1f1000140417e",
            "f1f100024000427e",
            "f1f1010101037e",
            "f1f1020101047e",
            "f1f1030101057e",
            "f1f1040101067e",
            "f1f1050101077e",
            "f1f1060101087e",
            "f1f1070101097e",
            "f1f10801010a7e",
            "f1f10901010b7e",
            "f1f10a01010c7e",
            "f1f10b01010d7e",
            "f1f10c01010e7e",
            "f1f10d01010f7e",
            "f1f10f000f7e",
            "f1f11101081a7e",
            "f1f1120208001c7e",
            "f1f1120208021e7e",
            "f1f1120208031f7e",
            "f1f112020804207e",
            "f1f1140208001e7e",
            "f1f114020802207e",
            "f1f114020803217e",
            "f1f114020804227e",
            "f1f116010a217e",
            "f1f11901011b7e",
            "f1f11a01011c7e",
            "f1f11b01011d7e",
            "f1f11c01011e7e",
            "f1f1200101227e",
            "f1f1210101237e",
            "f1f1220208002c7e",
            "f1f1220208022e7e",
            "f1f1220208032f7e",
            "f1f122020804307e",
            "f1f1230101257e",
            "f1f1240101267e",
            "f1f1280200002a7e",
            "f1f1290200002b7e",
            "f1f14e004e7e",
            "f1f150071e0101060000007d7e",
            "f1f15007380b0302040506ae7e",
            "f1f151080100000700020000637e",
            "f1f151080101fe173b060302b67e",
            "f1f152070000ff64070801cc7e",
            "f1f15207ff000032012c01b87e",
        }
    ),
}


# Avanti Motion 1.2.9, in report order. Includes the app's four malformed
# alarm attempts with an out-of-range level, which the codec must reject.
AVANTI_VECTORS = (
    ("subR1", (), "0100"),
    ("subR2", (), "0100"),
    ("subR3", (), "0100"),
    ("subName", (), "0100"),
    ("soft", (0, 64, 0), "f1f100024000427e"),
    ("lights", (0, 1, 0), "f1f100020100037e"),
    ("act", (0, 80), "f1f1000150517e"),
    ("hard", (0, 64), "f1f1000140417e"),
    ("vibe", (0, 8), "f1f1000108097e"),
    ("alarmQ", (0, 16), "f1f1000110117e"),
    ("move1up", (1, 1), "f1f1010101037e"),
    ("move1down", (2, 1), "f1f1020101047e"),
    ("move3up", (3, 1), "f1f1030101057e"),
    ("move3down", (4, 1), "f1f1040101067e"),
    ("move7up", (25, 1), "f1f11901011b7e"),
    ("move7down", (26, 1), "f1f11a01011c7e"),
    ("move8up", (1, 1), "f1f1010101037e"),
    ("move8down", (2, 1), "f1f1020101047e"),
    ("move9up", (27, 1), "f1f11b01011d7e"),
    ("move9down", (28, 1), "f1f11c01011e7e"),
    ("move10up", (3, 1), "f1f1030101057e"),
    ("move10down", (4, 1), "f1f1040101067e"),
    ("move11up", (1, 1), "f1f1010101037e"),
    ("move11down", (2, 1), "f1f1020101047e"),
    ("move12up", (3, 1), "f1f1030101057e"),
    ("move12down", (4, 1), "f1f1040101067e"),
    ("move13up", (32, 1), "f1f1200101227e"),
    ("move13down", (33, 1), "f1f1210101237e"),
    ("move14up", (35, 1), "f1f1230101257e"),
    ("move14down", (36, 1), "f1f1240101267e"),
    ("move40up", (1, 0, 0), "f1f101020000037e"),
    ("move40down", (2, 0, 0), "f1f102020000047e"),
    ("move41up", (35, 0, 0), "f1f123020000257e"),
    ("move41down", (36, 0, 0), "f1f124020000267e"),
    ("move42up", (32, 0, 0), "f1f120020000227e"),
    ("move42down", (33, 0, 0), "f1f121020000237e"),
    ("move43up", (3, 0, 0), "f1f103020000057e"),
    ("move43down", (4, 0, 0), "f1f104020000067e"),
    ("move44up", (44, 0, 0), "f1f12c0200002e7e"),
    ("move44down", (45, 0, 0), "f1f12d0200002f7e"),
    ("move45up", (42, 0, 0), "f1f12a0200002c7e"),
    ("move45down", (43, 0, 0), "f1f12b0200002d7e"),
    ("release", (78,), "f1f14e004e7e"),
    ("zg0", (7, 1), "f1f1070101097e"),
    ("zg5", (7, 0, 0), "f1f107020000097e"),
    ("flat0", (8, 1), "f1f10801010a7e"),
    ("flat5", (8, 0, 0), "f1f1080200000a7e"),
    ("snore0", (9, 1), "f1f10901010b7e"),
    ("snore5", (9, 0, 0), "f1f1090200000b7e"),
    ("yoga", (40, 0, 0), "f1f1280200002a7e"),
    ("recallA", (11, 0, 0), "f1f10b0200000d7e"),
    ("saveA", (10, 0, 0), "f1f10a0200000c7e"),
    ("recallB", (13, 0, 0), "f1f10d0200000f7e"),
    ("saveB", (12, 0, 0), "f1f10c0200000e7e"),
    ("standardheadincrease0", (18, 8, 2), "f1f1120208021e7e"),
    ("standardheadincrease2", (18, 8, 3), "f1f1120208031f7e"),
    ("standardheadincrease3", (18, 8, 4), "f1f112020804207e"),
    ("standardheaddecrease2", (18, 8, 0), "f1f1120208001c7e"),
    ("standardheaddecrease3", (18, 8, 2), "f1f1120208021e7e"),
    ("standardheaddecrease4", (18, 8, 3), "f1f1120208031f7e"),
    ("standardfootincrease0", (20, 8, 2), "f1f114020802207e"),
    ("standardfootincrease2", (20, 8, 3), "f1f114020803217e"),
    ("standardfootincrease3", (20, 8, 4), "f1f114020804227e"),
    ("standardfootdecrease2", (20, 8, 0), "f1f1140208001e7e"),
    ("standardfootdecrease3", (20, 8, 2), "f1f114020802207e"),
    ("standardfootdecrease4", (20, 8, 3), "f1f114020803217e"),
    ("topleftincrease0", (18, 8, 2), "f1f1120208021e7e"),
    ("topleftincrease2", (18, 8, 3), "f1f1120208031f7e"),
    ("topleftincrease3", (18, 8, 4), "f1f112020804207e"),
    ("topleftdecrease2", (18, 8, 0), "f1f1120208001c7e"),
    ("topleftdecrease3", (18, 8, 2), "f1f1120208021e7e"),
    ("topleftdecrease4", (18, 8, 3), "f1f1120208031f7e"),
    ("toprightincrease0", (34, 8, 2), "f1f1220208022e7e"),
    ("toprightincrease2", (34, 8, 3), "f1f1220208032f7e"),
    ("toprightincrease3", (34, 8, 4), "f1f122020804307e"),
    ("toprightdecrease2", (34, 8, 0), "f1f1220208002c7e"),
    ("toprightdecrease3", (34, 8, 2), "f1f1220208022e7e"),
    ("toprightdecrease4", (34, 8, 3), "f1f1220208032f7e"),
    ("splitleftincrease0", (18, 0, 2), "f1f112020002167e"),
    ("splitleftincrease2", (18, 0, 3), "f1f112020003177e"),
    ("splitleftincrease3", (18, 0, 4), "f1f112020004187e"),
    ("splitleftdecrease2", (18, 0, 0), "f1f112020000147e"),
    ("splitleftdecrease3", (18, 0, 2), "f1f112020002167e"),
    ("splitleftdecrease4", (18, 0, 3), "f1f112020003177e"),
    ("splitrightincrease0", (34, 0, 2), "f1f122020002267e"),
    ("splitrightincrease2", (34, 0, 3), "f1f122020003277e"),
    ("splitrightincrease3", (34, 0, 4), "f1f122020004287e"),
    ("splitrightdecrease2", (34, 0, 0), "f1f122020000247e"),
    ("splitrightdecrease3", (34, 0, 2), "f1f122020002267e"),
    ("splitrightdecrease4", (34, 0, 3), "f1f122020003277e"),
    ("Stop1", (17, 8), "f1f11101081a7e"),
    ("Chan1", (22, 10), "f1f116010a217e"),
    ("Stop6", (17, 0, 0), "f1f111020000137e"),
    ("Chan6", (22, 0, 0), "f1f116020000187e"),
    ("toggle", ("123456", 100, 0, 1), "f1f15207563412640000015a7e"),
    ("toggle", ("FF2200", 100, 1, 0), "f1f152070022ff64003c001a7e"),
    ("toggle2", (15, 0, 0), "f1f10f020000117e"),
    ("human", (41, 0, 0), "f1f1290200002b7e"),
    ("white", ("FFFFFF", 0, 5, 1), "f1f15207ffffff00012c01847e"),
    ("white", ("FFFFFF", 100, 0, 1), "f1f15207ffffff64000001bb7e"),
    ("time", ("123456", 100, 0, 1), "f1f15207563412640000015a7e"),
    ("time", ("FFFFFF", 0, 5, 1), "f1f15207ffffff00012c01847e"),
    ("time", ("A0B0C0", 50, 6, 1), "f1f15207c0b0a032025801f67e"),
    ("time", ("00FF80", 1, 10, 1), "f1f1520780ff0001070801e97e"),
    ("time", ("FFFFFF", 100, 0, 1), "f1f15207ffffff64000001bb7e"),
    ("brightness", ("123456", 100, 0, 1), "f1f15207563412640000015a7e"),
    ("brightness", ("FFFFFF", 0, 5, 1), "f1f15207ffffff00012c01847e"),
    ("brightness", ("A0B0C0", 50, 6, 1), "f1f15207c0b0a032025801f67e"),
    ("brightness", ("00FF80", 1, 10, 1), "f1f1520780ff0001070801e97e"),
    ("brightness", ("FFFFFF", 100, 0, 1), "f1f15207ffffff64000001bb7e"),
    ("rgb", ("123456", 100, 0, 1), "f1f15207563412640000015a7e"),
    ("rgb", ("FFFFFF", 0, 5, 1), "f1f15207ffffff00012c01847e"),
    ("rgb", ("A0B0C0", 50, 6, 1), "f1f15207c0b0a032025801f67e"),
    ("rgb", ("00FF80", 1, 10, 1), "f1f1520780ff0001070801e97e"),
    ("rgb", ("FFFFFF", 100, 0, 1), "f1f15207ffffff64000001bb7e"),
    ("sync", (2026, 12, 15, 2, 23, 59, 58), "f1f15007380c0f02173b3a387e"),
    ("sync", (2023, 1, 1, 0, 0, 0, 0), "f1f15007350101000000008e7e"),
    ("first", (True, (), 7, 0, 2, 1, 1), "f1f151080100000700020101657e"),
    ("enable", (True, (), 7, 0, 2, 1, 1), "f1f151080100000700020101657e"),
    ("disable", (False, (1, 2, 3, 4, 5, 6, 7), 23, 59, 5, 3, 2), "f1f151080001fe173b060302b57e"),
    ("editTime", (True, (), 7, 0, 2, 1, 1), "f1f151080100000700020101657e"),
    ("editTime", (False, (1, 2, 3, 4, 5, 6, 7), 23, 59, 5, 3, 2), "f1f151080001fe173b060302b57e"),
    ("editTime", (True, (1, 7), 6, 30, 0, 0, 0), "f1f15108010182061e030000047e"),
    ("editTime", (True, (2,), 8, 5, 1, 2, 1), "f1f151080101040805040201737e"),
    ("editTime", (True, (3, 4), 10, 15, 3, 1, 0), "f1f151080101180a0f0001008d7e"),
    ("editTime", (True, (5, 6), 0, 1, 4, 0, 3), "f1f151080101600001010003c07e"),
    ("editTime", (True, (), 7, 0, 2, 10, 1), "f1f15108010000070002010016e7"),
    ("editWake", (True, (), 7, 0, 2, 1, 1), "f1f151080100000700020101657e"),
    ("editWake", (False, (1, 2, 3, 4, 5, 6, 7), 23, 59, 5, 3, 2), "f1f151080001fe173b060302b57e"),
    ("editWake", (True, (1, 7), 6, 30, 0, 0, 0), "f1f15108010182061e030000047e"),
    ("editWake", (True, (2,), 8, 5, 1, 2, 1), "f1f151080101040805040201737e"),
    ("editWake", (True, (3, 4), 10, 15, 3, 1, 0), "f1f151080101180a0f0001008d7e"),
    ("editWake", (True, (5, 6), 0, 1, 4, 0, 3), "f1f151080101600001010003c07e"),
    ("editWake", (True, (), 7, 0, 2, 10, 1), "f1f15108010000070002010016e7"),
    ("editDays", (True, (), 7, 0, 2, 1, 1), "f1f151080100000700020101657e"),
    ("editDays", (False, (1, 2, 3, 4, 5, 6, 7), 23, 59, 5, 3, 2), "f1f151080001fe173b060302b57e"),
    ("editDays", (True, (1, 7), 6, 30, 0, 0, 0), "f1f15108010182061e030000047e"),
    ("editDays", (True, (2,), 8, 5, 1, 2, 1), "f1f151080101040805040201737e"),
    ("editDays", (True, (3, 4), 10, 15, 3, 1, 0), "f1f151080101180a0f0001008d7e"),
    ("editDays", (True, (5, 6), 0, 1, 4, 0, 3), "f1f151080101600001010003c07e"),
    ("editDays", (True, (), 7, 0, 2, 10, 1), "f1f15108010000070002010016e7"),
    ("editMassage", (True, (), 7, 0, 2, 1, 1), "f1f151080100000700020101657e"),
    ("editMassage", (False, (1, 2, 3, 4, 5, 6, 7), 23, 59, 5, 3, 2), "f1f151080001fe173b060302b57e"),
    ("editMassage", (True, (1, 7), 6, 30, 0, 0, 0), "f1f15108010182061e030000047e"),
    ("editMassage", (True, (2,), 8, 5, 1, 2, 1), "f1f151080101040805040201737e"),
    ("editMassage", (True, (3, 4), 10, 15, 3, 1, 0), "f1f151080101180a0f0001008d7e"),
    ("editMassage", (True, (5, 6), 0, 1, 4, 0, 3), "f1f151080101600001010003c07e"),
    ("editMassage", (True, (), 7, 0, 2, 10, 1), "f1f15108010000070002010016e7"),
    ("name1", (1, "A"), "41"),
    ("name1", (1, "Bed001"), "426564303031"),
    ("name1", (1, "123456789"), "313233343536373839"),
    ("name1", (1, "ABCDEFGHIJKLMNOP"), "4142434445464748494a4b4c4d4e4f50"),
    ("name1", (1, "12345678901234567890"), "3132333435363738393031323334353637383930"),
    ("name3", (3, "A"), "01fc070141"),
    ("name3", (3, "Bed001"), "01fc0706426564303031"),
    ("name3", (3, "123456789"), "01fc0709313233343536373839"),
    ("name3", (3, "ABCDEFGHIJKLMNOP"), "01fc07104142434445464748494a4b4c4d4e4f50"),
    ("name3", (3, "12345678901234567890"), "01fc07143132333435363738393031323334353637383930"),
    ("alarmStop", (17, 8), "f1f11101081a7e"),
    ("wake18_1", (18, 8, 2), "f1f1120208021e7e"),
    ("wake18_2", (18, 8, 3), "f1f1120208031f7e"),
    ("wake18_3", (18, 8, 4), "f1f112020804207e"),
    ("wake34_1", (34, 8, 2), "f1f1220208022e7e"),
    ("wake34_2", (34, 8, 3), "f1f1220208032f7e"),
    ("wake34_3", (34, 8, 4), "f1f122020804307e"),
    ("wake20_1", (20, 8, 2), "f1f114020802207e"),
    ("wake20_2", (20, 8, 3), "f1f114020803217e"),
    ("wake20_3", (20, 8, 4), "f1f114020804227e"),
    ("wakeRelease", (78,), "f1f14e004e7e"),
    ("wakerecallA", (11, 0, 0), "f1f10b0200000d7e"),
    ("wakerecallB", (13, 0, 0), "f1f10d0200000f7e"),
    ("wakezg0", (7, 1), "f1f1070101097e"),
    ("wakezg5", (7, 0, 0), "f1f107020000097e"),
    ("wakeflat0", (8, 1), "f1f10801010a7e"),
    ("wakeflat5", (8, 0, 0), "f1f1080200000a7e"),
    ("wakesnore0", (9, 1), "f1f10901010b7e"),
    ("wakesnore5", (9, 0, 0), "f1f1090200000b7e"),
    ("editMassage", (True, (), 7, 0, 2, 0, 0), "f1f151080100000700020000637e"),
    ("first", (True, (), 7, 0, 2, 2, 3), "f1f151080100000700020203687e"),
    ("editMassage", (False, (), 7, 0, 2, 0, 0), "f1f151080000000700020000627e"),
    ("white", ("FFFFFF", 100, 6, True), "f1f15207ffffff64025801157e"),
    ("toggle", ("FFFFFF", 100, 0, True), "f1f15207ffffff64000001bb7e"),
)
FROZEN_FRAMES["avanti_motion"] = frozenset(
    literal for _, _, literal in AVANTI_VECTORS if literal.startswith("f1f1") and literal.endswith("7e")
)

# Vitapur RisePro 1.0.1: every frame vector of the frozen report, by its report id.
VITAPUR_VECTORS: dict[str, str] = {
    "OLD-01": "f1f1010101037e",  # head up
    "OLD-02": "f1f1020101047e",  # head down
    "OLD-03": "f1f1030101057e",  # foot up
    "OLD-04": "f1f1040101067e",  # foot down
    "OLD-05": "f1f1050101077e",  # both up (hidden button)
    "OLD-06": "f1f1060101087e",  # both down (hidden button)
    "OLD-19": "f1f11901011b7e",  # neck / hi-low up
    "OLD-1A": "f1f11a01011c7e",  # neck / hi-low down
    "OLD-1B": "f1f11b01011d7e",  # lumbar up
    "OLD-1C": "f1f11c01011e7e",  # lumbar down
    "OLD-20": "f1f1200101227e",  # right head up
    "OLD-21": "f1f1210101237e",  # right head down
    "OLD-23": "f1f1230101257e",  # both heads up
    "OLD-24": "f1f1240101267e",  # both heads down
    "OLD-07": "f1f1070101097e",  # zero gravity
    "OLD-08": "f1f10801010a7e",  # flat
    "OLD-09": "f1f10901010b7e",  # anti snore
    "OLD-28": "f1f1280200002a7e",  # yoga
    "ANY-0A": "f1f10a0200000c7e",  # save memory 1
    "ANY-0B": "f1f10b0200000d7e",  # recall memory 1
    "ANY-0C": "f1f10c0200000e7e",  # save memory 2
    "ANY-0D": "f1f10d0200000f7e",  # recall memory 2
    "ANY-0F": "f1f10f020000117e",  # light toggle
    "ANY-29": "f1f1290200002b7e",  # person-icon toggle
    "ANY-4E0": "f1f14e004e7e",  # release
    "OLD-11": "f1f11101081a7e",  # massage stop
    "OLD-16": "f1f116010a217e",  # massage mode
    "OLD-12-0": "f1f1120208001c7e",  # massage back/left level 0
    "OLD-12-2": "f1f1120208021e7e",  # massage back/left level 2
    "OLD-12-3": "f1f1120208031f7e",  # massage back/left level 3
    "OLD-12-4": "f1f112020804207e",  # massage back/left level 4
    "OLD-14-0": "f1f1140208001e7e",  # massage leg level 0
    "OLD-14-2": "f1f114020802207e",  # massage leg level 2
    "OLD-14-3": "f1f114020803217e",  # massage leg level 3
    "OLD-14-4": "f1f114020804227e",  # massage leg level 4
    "OLD-22-0": "f1f1220208002c7e",  # massage right level 0
    "OLD-22-2": "f1f1220208022e7e",  # massage right level 2
    "OLD-22-3": "f1f1220208032f7e",  # massage right level 3
    "OLD-22-4": "f1f122020804307e",  # massage right level 4
    "Q-software": "f1f100024000427e",  # query software config
    "Q-light": "f1f100020100037e",  # query light status
    "Q-actuator": "f1f1000150517e",  # query actuator status
    "Q-hardware": "f1f1000140417e",  # query hardware config
    "Q-vibration": "f1f1000108097e",  # query vibration intensity
    "Q-alarm": "f1f1000110117e",  # query alarm config
    "NEW-01": "f1f101020000037e",  # left head up
    "NEW-02": "f1f102020000047e",  # left head down
    "NEW-03": "f1f103020000057e",  # left foot up
    "NEW-04": "f1f104020000067e",  # left foot down
    "NEW-07": "f1f107020000097e",  # zero gravity
    "NEW-08": "f1f1080200000a7e",  # flat
    "NEW-09": "f1f1090200000b7e",  # anti snore
    "NEW-0B": "f1f10b0200000d7e",  # memory 1
    "NEW-0D": "f1f10d0200000f7e",  # memory 2
    "NEW-0F": "f1f10f020000117e",  # light toggle
    "NEW-11": "f1f111020000137e",  # massage stop
    "NEW-16": "f1f116020000187e",  # massage mode
    "NEW-20": "f1f120020000227e",  # right head up
    "NEW-21": "f1f121020000237e",  # right head down
    "NEW-23": "f1f123020000257e",  # both heads up
    "NEW-24": "f1f124020000267e",  # both heads down
    "NEW-28": "f1f1280200002a7e",  # yoga
    "NEW-2A": "f1f12a0200002c7e",  # right foot up = SLEEP
    "NEW-2B": "f1f12b0200002d7e",  # right foot down = WAKE UP
    "NEW-2C": "f1f12c0200002e7e",  # both feet up
    "NEW-2D": "f1f12d0200002f7e",  # both feet down
    "NEW-4E": "f1f14e020000507e",  # touch release
    "NEW-12-0": "f1f112020000147e",  # massage left level 0
    "NEW-12-2": "f1f112020002167e",  # massage left level 2
    "NEW-12-3": "f1f112020003177e",  # massage left level 3
    "NEW-12-4": "f1f112020004187e",  # massage left level 4
    "NEW-22-0": "f1f122020000247e",  # massage right level 0
    "NEW-22-2": "f1f122020002267e",  # massage right level 2
    "NEW-22-3": "f1f122020003277e",  # massage right level 3
    "NEW-22-4": "f1f122020004287e",  # massage right level 4
    "LIGHT-1": "f1f15207ffffff64000001bb7e",  # light button after connect: white, 100, no timer, on
    "LIGHT-2": "f1f152070000ff32025801e57e",  # red, 50, slider 6 = 600 s, on
    "LIGHT-3": "f1f15207ff000000070800677e",  # off, blue, 0, slider 10 = 1800 s
    "TIME-1": "f1f15007380c1602150509d67e",  # 2026-12-22 (Tue) 21:05:09
    "ALARM-1": "f1f151080100000700020101657e",  # defaults: on, once, 07:00, ZG, massage 1/1
    "ALARM-2": "f1f1510800013e061e080003c77e",  # off, Mon-Fri, 06:30, wake up, 0/3
    "ALARM-3": "f1f151080101fe173b030300b17e",  # on, every day, 23:59, memory 1, 3/0
    "NAME-1": "01fc070442656431",  # rename Bed1 on FE63
    "NAME-2": "01fc07104142434445464748494a4b4c4d4e4f50",  # rename 16 chars on FE63
    "NAME-3": "42656431",  # rename Bed1 on FF06
}
# Synthetic bed replies laid out from the app's parser.
VITAPUR_REPORTS: tuple[str, ...] = (
    "f2f20f030000000f7e",
    "f2f20e020600167e",
    "f2f20e022000307e",
    "f2f20e02e000f07e",
    "f2f20e020700177e",
    "f2f250010000517e",
    "f2f206050200030040507e",
    "f2f2050500000000000a7e",
    "f2f252073060c032025801767e",
    "f2f2510801013e061e080003c87e",
    "f2f253010000547e",
    "f2f253010100557e",
)
FROZEN_FRAMES["vitapur_risepro"] = frozenset(
    frame for key, frame in VITAPUR_VECTORS.items() if not key.startswith("NAME")
)


# Smart Bed LEA 1.2 and Smart Bed 1.2: every live frame. Both frozen reports list these 40.
LEA_VECTORS: dict[str, str] = {
    "status_query": "f1f10000007e",
    "actuator_status_query": "f1f1000101027e",
    "massage_timer_query": "f1f1000102037e",
    "massage_strength_query": "f1f1000108097e",
    "back_up": "f1f1010101037e",
    "back_down": "f1f1020101047e",
    "foot_up": "f1f1030101057e",
    "foot_down": "f1f1040101067e",
    "back_and_foot_up": "f1f1050101077e",
    "back_and_foot_down": "f1f1060101087e",
    "zero_gravity": "f1f1070101097e",
    "flat": "f1f10801010a7e",
    "anti_snore": "f1f10901010b7e",
    "save_memory_a": "f1f10a01010c7e",
    "recall_memory_a": "f1f10b01010d7e",
    "save_memory_b": "f1f10c01010e7e",
    "recall_memory_b": "f1f10d01010f7e",
    "save_memory_c": "f1f1170101197e",
    "recall_memory_c": "f1f11801011a7e",
    "light_toggle": "f1f10f0101117e",
    "massage_timer_step": "f1f10e000e7e",
    "massage_start": "f1f1100108197e",
    "massage_stop": "f1f11101081a7e",
    "massage_mode_step": "f1f116010a217e",
    "head_massage_strength_0": "f1f1120208001c7e",
    "head_massage_strength_1": "f1f1120208011d7e",
    "head_massage_strength_2": "f1f1120208021e7e",
    "head_massage_strength_3": "f1f1120208031f7e",
    "head_massage_strength_4": "f1f112020804207e",
    "head_massage_strength_5": "f1f112020805217e",
    "head_massage_strength_6": "f1f112020806227e",
    "head_massage_strength_7": "f1f112020807237e",
    "foot_massage_strength_0": "f1f1140208001e7e",
    "foot_massage_strength_1": "f1f1140208011f7e",
    "foot_massage_strength_2": "f1f114020802207e",
    "foot_massage_strength_3": "f1f114020803217e",
    "foot_massage_strength_4": "f1f114020804227e",
    "foot_massage_strength_5": "f1f114020805237e",
    "foot_massage_strength_6": "f1f114020806247e",
    "foot_massage_strength_7": "f1f114020807257e",
}
# Constants the app holds but never sends, and the desk commands it cannot reach.
LEA_DEAD_FRAMES: frozenset[str] = frozenset({
    "f1f100010b0c7e",  # Actuator+timer+vibration query, no reference
    "f1f1160101187e",  # resetCmd, no reference
    "f1f112020808247e",  # Head strength 8, slider max is 7
    "f1f112020809257e",  # Head strength 9, slider max is 7
    "f1f11202080a267e",  # Head strength 10, slider max is 7
    "f1f114020808267e",  # Foot strength 8, slider max is 7
    "f1f114020809277e",  # Foot strength 9, slider max is 7
    "f1f11402080a287e",  # Foot strength 10, slider max is 7
    "f1f10800087e",  # Desk password query
    "f1f10100017e",  # Desk up
    "f1f10200027e",  # Desk down
    "f1f10a000a7e",  # Desk stop
    "f1f10400047e",  # Store sit position
    "f1f10300037e",  # Store stand position
    "f1f10700077e",  # Desk query
})
FROZEN_FRAMES["smart_bed_lea"] = frozenset(LEA_VECTORS.values())


# Dream Motion 2.4.3: all 114 vectors of the frozen report as (action, inputs, expected).
# The "legacy-series2" layout rows belong to a stored setting that a fresh install cannot reach.
DREAM_MOTION_VECTORS: tuple[tuple[str, dict[str, object], str], ...] = (
    ("head_up", {}, "f1f1010101037e"),
    ("head_down", {}, "f1f1020101047e"),
    ("foot_up", {}, "f1f1030101057e"),
    ("foot_down", {}, "f1f1040101067e"),
    ("both_up", {}, "f1f1050101077e"),
    ("both_down", {}, "f1f1060101087e"),
    ("zero_gravity", {}, "f1f1070101097e"),
    ("flat", {}, "f1f10801010a7e"),
    ("anti_snore", {}, "f1f10901010b7e"),
    ("memory1_save", {}, "f1f10a0200000c7e"),
    ("memory1_recall", {}, "f1f10b0200000d7e"),
    ("memory2_save", {}, "f1f10c0200000e7e"),
    ("memory2_recall", {}, "f1f10d0200000f7e"),
    ("light_toggle", {}, "f1f10f020000117e"),
    ("massage_stop", {}, "f1f11101081a7e"),
    ("massage_back_0", {}, "f1f1120208001c7e"),
    ("massage_back_2", {}, "f1f1120208021e7e"),
    ("massage_back_3", {}, "f1f1120208031f7e"),
    ("massage_back_4", {}, "f1f112020804207e"),
    ("massage_leg_0", {}, "f1f1140208001e7e"),
    ("massage_leg_2", {}, "f1f114020802207e"),
    ("massage_leg_3", {}, "f1f114020803217e"),
    ("massage_leg_4", {}, "f1f114020804227e"),
    ("massage_mode", {}, "f1f116010a217e"),
    ("neck_or_hilow_up", {}, "f1f11901011b7e"),
    ("neck_or_hilow_down", {}, "f1f11a01011c7e"),
    ("lumbar_up", {}, "f1f11b01011d7e"),
    ("lumbar_down", {}, "f1f11c01011e7e"),
    ("right_head_up", {}, "f1f1200101227e"),
    ("right_head_down", {}, "f1f1210101237e"),
    ("massage_right_0", {}, "f1f1220208002c7e"),
    ("massage_right_2", {}, "f1f1220208022e7e"),
    ("massage_right_3", {}, "f1f1220208032f7e"),
    ("massage_right_4", {}, "f1f122020804307e"),
    ("split_heads_up", {}, "f1f1230101257e"),
    ("split_heads_down", {}, "f1f1240101267e"),
    ("yoga", {}, "f1f1280200002a7e"),
    ("human_sensor_toggle", {}, "f1f1290200002b7e"),
    ("release", {}, "f1f14e004e7e"),
    ("query_status", {}, "f1f100024000427e"),
    ("query_light", {}, "f1f100020100037e"),
    ("query_actuator", {}, "f1f1000150517e"),
    ("query_hardware", {}, "f1f1000140417e"),
    ("query_vibration", {}, "f1f1000108097e"),
    ("query_alarm", {}, "f1f1000110117e"),
    ("light_set", {"rgb": "FFFFFF", "brightness": 100, "timer_slider": 0, "on": 1}, "f1f15207ffffff64000001bb7e"),
    ("light_set", {"rgb": "FFFFFF", "brightness": 100, "timer_slider": 0, "on": 0}, "f1f15207ffffff64000000ba7e"),
    ("light_set", {"rgb": "FF8000", "brightness": 50, "timer_slider": 5, "on": 1}, "f1f152070080ff32012c01387e"),
    ("light_set", {"rgb": "0000FF", "brightness": 0, "timer_slider": 6, "on": 1}, "f1f15207ff000000025801b37e"),
    ("light_set", {"rgb": "12AB9F", "brightness": 73, "timer_slider": 10, "on": 1}, "f1f152079fab12490708010e7e"),
    ("time_set", {"year": 2026, "month": 12, "day": 23, "weekday_sun0": 3, "hour": 7, "minute": 5, "second": 9}, "f1f15007380c1703070509ca7e"),
    ("time_set", {"year": 2027, "month": 2, "day": 28, "weekday_sun0": 0, "hour": 23, "minute": 59, "second": 59}, "f1f1500739021c00173b3b3b7e"),
    ("alarm_set", {"enabled": 1, "days": ("mon", "tue", "wed", "thu", "fri"), "hour": 7, "minute": 0, "position": "zero_gravity", "back": 0, "leg": 0}, "f1f1510801013e0700020000a27e"),
    ("alarm_set", {"enabled": 0, "days": (), "hour": 23, "minute": 45, "position": "flat", "back": 0, "leg": 0}, "f1f15108000000172d0000009d7e"),
    ("alarm_set", {"enabled": 1, "days": ("mon", "tue", "wed", "thu", "fri", "sat", "sun"), "hour": 6, "minute": 30, "position": "yoga", "back": 3, "leg": 1}, "f1f151080101fe061e060301877e"),
    ("alarm_set", {"enabled": 1, "days": ("sun",), "hour": 0, "minute": 0, "position": "memory1", "back": 1, "leg": 0}, "f1f151080101800000030100df7e"),
    ("alarm_set", {"enabled": 1, "days": ("sat",), "hour": 9, "minute": 59, "position": "memory2", "back": 0, "leg": 2}, "f1f15108010140093b040002e57e"),
    ("alarm_set", {"enabled": 1, "days": ("thu", "wed"), "hour": 16, "minute": 16, "position": "anti_snore", "back": 2, "leg": 2}, "f1f151080101181010010202987e"),
    ("rename route A", {"name": "Bed1"}, "42656431"),
    ("rename route B", {"name": "Bed1"}, "01fc070442656431"),
    ("rename route B", {"name": "BEDROOM12"}, "01fc0709424544524f4f4d3132"),
    ("rename route B", {"name": "Bedroom123"}, "no valid value (odd hex length, setvalue(null))"),
    ("rename route B", {"name": "Bedroom123456789"}, "01fc0710426564726f6f6d313233343536373839"),
    ("layout 2 / HEAD", {"up": "head_up", "down": "head_down"}, "f1f1010101037e | f1f1020101047e"),
    ("layout 2 / FOOT", {"up": "foot_up", "down": "foot_down"}, "f1f1030101057e | f1f1040101067e"),
    ("layout 2 / massage back", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f1120208021e7e f1f1120208031f7e f1f112020804207e f1f1120208031f7e f1f1120208021e7e f1f1120208001c7e"),
    ("layout 2 / massage leg", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f114020802207e f1f114020803217e f1f114020804227e f1f114020803217e f1f114020802207e f1f1140208001e7e"),
    ("layout 3-neck / NECK", {"up": "neck_or_hilow_up", "down": "neck_or_hilow_down"}, "f1f11901011b7e | f1f11a01011c7e"),
    ("layout 3-neck / HEAD", {"up": "head_up", "down": "head_down"}, "f1f1010101037e | f1f1020101047e"),
    ("layout 3-neck / FOOT", {"up": "foot_up", "down": "foot_down"}, "f1f1030101057e | f1f1040101067e"),
    ("layout 3-neck / massage back", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f1120208021e7e f1f1120208031f7e f1f112020804207e f1f1120208031f7e f1f1120208021e7e f1f1120208001c7e"),
    ("layout 3-neck / massage leg", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f114020802207e f1f114020803217e f1f114020804227e f1f114020803217e f1f114020802207e f1f1140208001e7e"),
    ("layout 3-lumber / HEAD", {"up": "head_up", "down": "head_down"}, "f1f1010101037e | f1f1020101047e"),
    ("layout 3-lumber / LUMBER", {"up": "lumbar_up", "down": "lumbar_down"}, "f1f11b01011d7e | f1f11c01011e7e"),
    ("layout 3-lumber / FOOT", {"up": "foot_up", "down": "foot_down"}, "f1f1030101057e | f1f1040101067e"),
    ("layout 3-lumber / massage back", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f1120208021e7e f1f1120208031f7e f1f112020804207e f1f1120208031f7e f1f1120208021e7e f1f1120208001c7e"),
    ("layout 3-lumber / massage leg", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f114020802207e f1f114020803217e f1f114020804227e f1f114020803217e f1f114020802207e f1f1140208001e7e"),
    ("layout 3-hilow / HEAD", {"up": "head_up", "down": "head_down"}, "f1f1010101037e | f1f1020101047e"),
    ("layout 3-hilow / FOOT", {"up": "foot_up", "down": "foot_down"}, "f1f1030101057e | f1f1040101067e"),
    ("layout 3-hilow / HI-LOW", {"up": "neck_or_hilow_up", "down": "neck_or_hilow_down"}, "f1f11901011b7e | f1f11a01011c7e"),
    ("layout 3-hilow / massage back", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f1120208021e7e f1f1120208031f7e f1f112020804207e f1f1120208031f7e f1f1120208021e7e f1f1120208001c7e"),
    ("layout 3-hilow / massage leg", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f114020802207e f1f114020803217e f1f114020804227e f1f114020803217e f1f114020802207e f1f1140208001e7e"),
    ("layout 3-topsplit / LEFT HEAD", {"up": "head_up", "down": "head_down"}, "f1f1010101037e | f1f1020101047e"),
    ("layout 3-topsplit / RIGHT HEAD", {"up": "right_head_up", "down": "right_head_down"}, "f1f1200101227e | f1f1210101237e"),
    ("layout 3-topsplit / HEAD (both sides)", {"up": "split_heads_up", "down": "split_heads_down"}, "f1f1230101257e | f1f1240101267e"),
    ("layout 3-topsplit / FOOT", {"up": "foot_up", "down": "foot_down"}, "f1f1030101057e | f1f1040101067e"),
    ("layout 3-topsplit / massage back", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f1120208021e7e f1f1120208031f7e f1f112020804207e f1f1120208031f7e f1f1120208021e7e f1f1120208001c7e"),
    ("layout 3-topsplit / massage right", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f1220208022e7e f1f1220208032f7e f1f122020804307e f1f1220208032f7e f1f1220208022e7e f1f1220208002c7e"),
    ("layout 4 / NECK", {"up": "neck_or_hilow_up", "down": "neck_or_hilow_down"}, "f1f11901011b7e | f1f11a01011c7e"),
    ("layout 4 / HEAD", {"up": "head_up", "down": "head_down"}, "f1f1010101037e | f1f1020101047e"),
    ("layout 4 / LUMBER", {"up": "lumbar_up", "down": "lumbar_down"}, "f1f11b01011d7e | f1f11c01011e7e"),
    ("layout 4 / FOOT", {"up": "foot_up", "down": "foot_down"}, "f1f1030101057e | f1f1040101067e"),
    ("layout 4 / massage back", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f1120208021e7e f1f1120208031f7e f1f112020804207e f1f1120208031f7e f1f1120208021e7e f1f1120208001c7e"),
    ("layout 4 / massage leg", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f114020802207e f1f114020803217e f1f114020804227e f1f114020803217e f1f114020802207e f1f1140208001e7e"),
    ("layout legacy-series2 / LEFT HEAD", {"up": "head_up", "down": "head_down"}, "f1f1010101037e | f1f1020101047e"),
    ("layout legacy-series2 / RIGHT HEAD", {"up": "right_head_up", "down": "right_head_down"}, "f1f1200101227e | f1f1210101237e"),
    ("layout legacy-series2 / HEAD (both sides)", {"up": "split_heads_up", "down": "split_heads_down"}, "f1f1230101257e | f1f1240101267e"),
    ("layout legacy-series2 / FOOT", {"up": "foot_up", "down": "foot_down"}, "f1f1030101057e | f1f1040101067e"),
    ("layout legacy-series2 / massage back", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f1120208021e7e f1f1120208031f7e f1f112020804207e f1f1120208031f7e f1f1120208021e7e f1f1120208001c7e"),
    ("layout legacy-series2 / massage right", {"plus_from": (0, 2, 3), "minus_from": (4, 3, 2)}, "f1f1220208022e7e f1f1220208032f7e f1f122020804307e f1f1220208032f7e f1f1220208022e7e f1f1220208002c7e"),
    ("parse light state", {"notification": "F2F252079FAB12490708010E7E", "light_config": True}, '{"rgb": "12AB9F", "brightness": 73, "timer_s": 1800, "timer_slider": 10, "light_on": true}'),
    ("parse time request", {"notification": "F2F25000507E", "light_config": True}, '{"request": "send time"}'),
    ("parse capability 02", {"notification": "F2F20E0102117E", "light_config": True}, '{"yoga": true, "color_and_human_buttons": false}'),
    ("parse capability 05", {"notification": "F2F20E0105147E", "light_config": True}, '{"yoga": false, "color_and_human_buttons": true}'),
    ("parse capability A2", {"notification": "F2F20E01A2B17E", "light_config": True}, '{"yoga": true, "color_and_human_buttons": true}'),
    ("parse ready", {"notification": "F2F20F0100107E", "light_config": True}, '{"main_screen": true}'),
    ("parse alarm", {"notification": "F2F251080101820705040200EF7E", "light_config": True}, '{"alarm_tab": true, "alarm_enabled": true, "days": ["mon", "sun"], "time": "07:05", "position": "memory2", "massage_back": 2, "massage_leg": 0}'),
    ("parse human sensor", {"notification": "F2F2530100547E", "light_config": True}, '{"human_sensor_icon_lit": true}'),
    ("parse status 06", {"notification": "F2F206050300040040527E", "light_config": True}, '{"massage_back_or_left": 3, "massage_leg_or_right": 4, "light_on": true}'),
    ("parse status 05", {"notification": "F2F2050500000000000A7E", "light_config": True}, '{"light_on": false}'),
    ("session queries after BLE_NOTIFIED", {"unit": "ms"}, "0:f1f100024000427e 100:f1f100024000427e 800:f1f100020100037e 900:f1f100020100037e 1000:f1f1000150517e 1100:f1f1000150517e 1200:f1f1000140417e 1300:f1f1000140417e 1400:f1f1000108097e 1500:f1f1000108097e 1600:f1f1000110117e 1700:f1f1000110117e 1800:f1f100024000427e 1900:f1f100024000427e"),
    ("tap up, head", {"held_ms": 80, "longpress_ms": 400}, "80:f1f1010101037e 180:f1f14e004e7e"),
    ("hold up 750 ms, head", {"held_ms": 750, "longpress_ms": 400}, "400:f1f1010101037e 500:f1f1010101037e 600:f1f1010101037e 700:f1f1010101037e 750:f1f1010101037e 850:f1f14e004e7e"),
    ("hold flat 750 ms", {"held_ms": 750, "longpress_ms": 400}, "400:f1f10801010a7e 500:f1f10801010a7e 600:f1f10801010a7e 700:f1f10801010a7e 750:f1f10801010a7e"),
)
# The head and foot button ships hidden and no code shows it.
DREAM_MOTION_HIDDEN: frozenset[str] = frozenset({"both_up", "both_down"})
DREAM_MOTION: dict[str, str] = {action: frame for action, inputs, frame in DREAM_MOTION_VECTORS if not inputs}
DREAM_MOTION_REPORTS: dict[str, str] = {
    action.removeprefix("parse "): str(inputs["notification"]).lower()
    for action, inputs, _ in DREAM_MOTION_VECTORS if action.startswith("parse ")
}
FROZEN_FRAMES["dream_motion"] = frozenset(
    frame for action, _, frame in DREAM_MOTION_VECTORS
    if frame.startswith("f1f1") and " " not in frame and action not in DREAM_MOTION_HIDDEN
)
