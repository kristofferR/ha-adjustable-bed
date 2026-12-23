"""Neuma By Duroflex 1.0.1 (7) on one receiver. Set and recall share all ten values."""

SERVICE = "1b7e8251-2877-41c3-b46e-cf057c562023"
WRITE = "5e9bf2a8-f93f-4481-a67e-3b2f4a07891a"
READ = "00002a19-0000-1000-8000-00805f9b34fb"
# The tuples are independent of the side and level calculation.
FIRMNESS = {
    "left": bytes.fromhex("03 04 05 06 07 08 09 0a 0b 0c"),
    "right": bytes.fromhex("0f 10 11 12 13 14 15 16 17 18"),
}
# Pressure query, status query and completion reply.
QUERIES = {"left": (b"\x1b", b"\x1d", b"\x8c"), "right": (b"\x1c", b"\x1e", b"\xb4")}
# Role-restricted operations must never appear in the user path.
RESTRICTED = {
    ("queen", "left"): (b"\x23", b"\x0d"),
    ("king", "left"): (b"\x25", b"\x0d"),
    ("queen", "right"): (b"\x1f", b"\x01"),
    ("king", "right"): (b"\x21", b"\x01"),
}
TIMERS = (
    (10, 100, "queen", 260),
    (100, 10, "king", 340),
    (60, 40, "queen", 78),
    (50, 60, "custom", 68),
    (10, 20, "Queen", 68),
)
