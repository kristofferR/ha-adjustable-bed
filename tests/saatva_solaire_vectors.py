"""Solaire 2.0.0 (5) PV20 writes and synthetic notification probes.

Digital Sleep 2.0.0 (10) sends exactly the same 18 writes.
"""

TX = {
    "check_0": b"C>TPCH>0\n",
    "check_1": b"C>TPCH>1\n",
    "increase_0": b"C>FILL>0\n",
    "increase_1": b"C>FILL>1\n",
    "decrease_0": b"C>EXCAPE>0\n",
    "decrease_1": b"C>EXCAPE>1\n",
    "recall_1_0": b"C>MEMORY>0\n",
    "recall_1_1": b"C>MEMORY>1\n",
    "save_1_0": b"C>MEM_S>0\n",
    "save_1_1": b"C>MEM_S>1\n",
    "recall_2_0": b"C>MEMORY_X2>0\n",
    "recall_2_1": b"C>MEMORY_X2>1\n",
    "save_2_0": b"C>MEM_S_X2>0\n",
    "save_2_1": b"C>MEM_S_X2>1\n",
    "on": b"SET>AFILL>ON\n",
    "off": b"SET>AFILL>OFF\n",
    "settings": b"R>SP\n",
    "pressure": b"R>SP2\n",
}

RX = (
    (b"RET>SP>0180420A141E28\n",),
    (b"RBD>SP>000142010203", b"0405060708\n"),
    (b"RET>SP2>0000420A141E280B151234ABCD\n",),
    (b"RET>SP2>0000420A141E280B151234ABCD\n\n",),
    (b"RET>SP2>0182FF42211010110A0B1234ABCD\n",),
    (b"RET>SP2>0182FF4221FF", b"10110A0B1234ABCD3040\n"),
    (b"RBD>SP2>" + b"0" * 54 + b"\n",),
    (b"RBD>SP2>0102420102030405060708\n00102030405060708090A0B0C0D0E0F\n",),
    (b"RET>XID>123\n",),
    (b"RBD>TIME_SYS>20261220131415\n",),
    (b"RET>MCNT>0003\n",),
    (b"RET>", b"SP>", b"0000420A141E28\n"),
    (b"RBD>OTHER>01\n",),
    (b"RBD>SP2>0\n",),
    (b"RET>TIME_SYS>0\n",),
    (b"RET>\n",),
    (b"RET>SP>0000420A141E28\x00\n",),
)

# Digital Sleep's reply layouts, each with the raw pressures and memories it holds.
DIGITAL_SLEEP_RX = (
    (b"RET>SP>0081632123211B\n", (33, 35), (33, 27), None),
    (b"RET>SP2>0001632123211B212301000101\n", (33, 35), (33, 27), None),
    (b"RET>SP2>010204632123211B212301000101\n", (33, 35), (33, 27), None),
    (b"RET>SP2>018000632123211B2123010001011B1B\n", (33, 35), (33, 27), (27, 27)),
    (b"RBD>SP>0000632122232421222324\n", (33, 34, 35, 36), (33, 34, 35, 36), None),
)
# A 2618BD pump's extended reply. The app reads no field from it.
UNREADABLE = b"RBD>SP2>" + b"00" * 27 + b"\n"
