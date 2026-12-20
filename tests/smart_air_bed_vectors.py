"""Smart Air Bed 1.0.4 P2 examples, with zero-based side and channel arguments."""

TX = (
    ("status", (), b"R>SP\n"),
    ("scale", (), b"R>DPRC\n"),
    ("fill", (0,), b"C>FILL>0\n"),
    ("fill", (3,), b"C>FILL>3\n"),
    ("fast", (0,), b"C>FASTFILL>0\n"),
    ("fast", (1,), b"C>FASTFILL>1\n"),
    ("deflate", (1,), b"C>EXCAPE>1\n"),
    ("deflate", (2,), b"C>EXCAPE>2\n"),
    ("recall", (0,), b"C>MEMORY>0\n"),
    ("recall", (1,), b"C>MEMORY>1\n"),
    ("recall_side", (0,), b"C>MEMORY>C0\n"),
    ("recall_side", (1,), b"C>MEMORY>C1\n"),
    ("save", (0,), b"C>MEM_S>0\n"),
    ("save", (1,), b"C>MEM_S>1\n"),
    ("save", (2,), b"C>MEM_S>2\n"),
    ("save", (3,), b"C>MEM_S>3\n"),
    ("pressure", (0, 0), b"C>SETP>0>0\n"),
    ("pressure", (3, 30), b"C>SETP>3>30\n"),
    ("stop", (0,), b"C>STOPN\n"),
    ("stop", (3,), b"C>STOPN\n"),
)

LAYOUTS = (
    ("2312 2602S 2608S 2618S", ((0,),)),
    ("2608BS 2618BS", ((0, 1),)),
    ("2808 2820", ((0, 1, 2),)),
    ("2602 2606 2608 2618 2618A 2618B 2618BD 2618BL 3605 iZONE 2ZONE FAP", ((0,), (1,))),
    ("2816B", ((0, 1), (2, 3))),
    ("2816 7105 6ZONE", ((0, 1, 0), (2, 3, 2))),
)
