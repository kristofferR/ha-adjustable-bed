"""S-Matic 2.0 (2.1) literals from its frozen report. Never build these from the codec."""

# (shoulder, hip): the frame the app writes.
FIRMNESS = {
    (1, 1): "01010000020000",
    (20, 1): "01011300020000",
    (1, 20): "01010000021300",
    (20, 20): "01011300021300",
    (11, 16): "01010a00020f00",
    (2, 3): "01010100020200",
}
RECALIBRATE = "02010000020000"
# The read after connecting, on its own scale.
READS = {
    "01010000020000": (1, 1),
    "01015f00025f00": (20, 20),
    "01013200024b00": (11, 16),
    "01010100020600": (2, 3),
}
STARTED, ENDED = "03", "05"
