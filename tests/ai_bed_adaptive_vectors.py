"""AI Bed 5.7.9 (128) adaptive mattress frames, frozen from the app's builders.

Every write is a complete frame: the three-byte prefix, the AES-128-ECB body and
the two-table CRC trailer. The monitor chunks are the addendum's synthetic
example; the receive path strips its header and trailer unchecked.
"""

from __future__ import annotations

# (mode, side, enabled): complete frame. Side 0 is left, side 1 is right.
MODE_FRAMES = {
    ("auto", 0, True): "aa1015d3fff93deafed0f4ee55a33d26d968e3dad1",
    ("auto", 0, False): "aa1015ea01e5519d10078aafaabb9880e8a146d073",
    ("auto", 1, True): "aa1015000338a81c6f5418f0bff1d29903a836d83d",
    ("auto", 1, False): "aa10155c006633e4565f7b2c01fe9bb76e31bf2524",
    ("sleep_aid", 0, True): "aa101529ca884b8476fca2a48ddf75de171b18d53d",
    ("sleep_aid", 0, False): "aa1015e41942649d659dd898a4654153d2c4b10fbc",
    ("sleep_aid", 1, True): "aa1015a52a78c8ce6eb1e8ca04061379d371d3693b",
    ("sleep_aid", 1, False): "aa101528f2650ac7568edebc167f63d3580dc2c74b",
    ("floating", 0, True): "aa10151555bdaef7b57f50764ee65c198a7087e44e",
    ("floating", 0, False): "aa1015e41942649d659dd898a4654153d2c4b10fbc",
    ("floating", 1, True): "aa10155df78b27cbc4672f484bea8576bc77ff4b90",
    ("floating", 1, False): "aa101528f2650ac7568edebc167f63d3580dc2c74b",
}
# Adjustment mode option: complete frame (Light 1, Standard 0, Experience 2).
ADJUSTMENT_FRAMES = {
    "light": "aa1015cc11b7cc755536a4281831a8f420ee1392de",
    "standard": "aa10150393f6c1f1d63fc8efdc091aa44ff341bd61",
    "experience": "aa101582f1c21e2d41416acf426d911d158c136c1f",
}
# Sleep time 22:30 to 07:15.
SCHEDULE_FRAME = "aa1015aeb2bb6db4ce439d2fc68871b9d0c382ef3e"
HEARTBEAT_FRAME = "aa1015d3e3e3194c0a0e31b57244aafb875ce987eb"
# (side, zone): (H122 frame, M62BS/M61S frame) with that one zone at 25.
ZONE_FRAMES = {
    ("left", "shoulder"): (
        "aa102592b73a4dde40d15ee252903a35da8f1382475777fa03375683e27d4315315612e5e2",
        "aa1025daffc69c1e38823061498eba053555ac82475777fa03375683e27d43153156120602",
    ),
    ("right", "shoulder"): (
        "aa1025795cb718c1f8c0958256ce40f99c4064c5bd629ef3f9dc15d4febb257c9d579e6b0a",
        "aa1025aad4df3bd13f71f9e639472f921bb2e0c5bd629ef3f9dc15d4febb257c9d579e85e5",
    ),
    ("left", "back"): (
        "aa10251e6177b1ff8ed941cb6f29ba4b29aa3f82475777fa03375683e27d4315315612ce70",
        "aa10254b3285609540a78ccbea75bf55278ba082475777fa03375683e27d4315315612d451",
    ),
    ("right", "back"): (
        "aa1025133dfeb91d983556f9056a9fc0c649636d752aa6b1a2b21655db0e854b14c34b2ba4",
        "aa102510f75e6e5636a07b618f2f7065b43e076d752aa6b1a2b21655db0e854b14c34bd7ea",
    ),
    ("left", "waist"): (
        "aa10256fae36dcaf33344b12f090fae845c40482475777fa03375683e27d4315315612c48f",
        "aa1025e6b106ff2f55bab818fd4edcd2e905d582475777fa03375683e27d431531561255fe",
    ),
    ("right", "waist"): (
        "aa1025133dfeb91d983556f9056a9fc0c64963d148c79fbd7037ab7060409e53dfa33ee26d",
        "aa102510f75e6e5636a07b618f2f7065b43e07d148c79fbd7037ab7060409e53dfa33e1e23",
    ),
    ("left", "lumbar"): (
        "aa10251a59cc8b1d633d51533c3c88bbc9380582475777fa03375683e27d4315315612d7b2",
        "aa10250166a5773b6acb305a3681daa29e85bb82475777fa03375683e27d4315315612329f",
    ),
    ("right", "lumbar"): (
        "aa1025133dfeb91d983556f9056a9fc0c64963c512ebe560c7e58306ec3597b8a3cfb8c00a",
        "aa102510f75e6e5636a07b618f2f7065b43e07c512ebe560c7e58306ec3597b8a3cfb83c44",
    ),
    ("left", "hip"): (
        "aa1025b005b5475db4f8303fb41daaf12e242f82475777fa03375683e27d43153156124ee2",
        "aa10254fae66d6accc51afe7d4dd8f96aefd0982475777fa03375683e27d4315315612d11f",
    ),
    ("right", "hip"): (
        "aa1025133dfeb91d983556f9056a9fc0c649630009549ba3b37bd614b158c2b6d1f6f63b9a",
        "aa102510f75e6e5636a07b618f2f7065b43e070009549ba3b37bd614b158c2b6d1f6f6c7d4",
    ),
    ("left", "leg"): (
        "aa10254e8af80b791f88166bf18620f7f0c40182475777fa03375683e27d431531561250d6",
        "aa102599e21cfbb1109b7c9653198d45ac35d282475777fa03375683e27d43153156125308",
    ),
    ("right", "leg"): (
        "aa1025133dfeb91d983556f9056a9fc0c6496384787f3fbe7180407f85289f1c117353336e",
        "aa102510f75e6e5636a07b618f2f7065b43e0784787f3fbe7180407f85289f1c117353cf20",
    ),
}
# A saved memory 15, 20, 25, 30, 35, 40, written to p1-p6 (left) or p7-p12 (right).
RECALL_FRAMES = {
    ("left", True): "aa10255e89b78f4baabd2b24b5925f011ba98e82475777fa03375683e27d43153156125d80",
    ("left", False): "aa10258eeacdc674e307d1b61ec29a158d63e282475777fa03375683e27d43153156120872",
    ("right", True): "aa1025795cb718c1f8c0958256ce40f99c4064e6ad2ee78c46e7a8e0eeadb052b2c0e6a994",
    ("right", False): "aa1025aad4df3bd13f71f9e639472f921bb2e0e6ad2ee78c46e7a8e0eeadb052b2c0e6477b",
}
MONITOR_CHUNKS = (
    "aa1075b969a050097c6650a0353eaceee6e1ec2a",
    "17ccd54ddb2c23db10dc4468b454ea03d4d76453",
    "ecb740405e5a6d42184985c3b3ca81dc5998a703",
    "05a3ce4a5c946c049883b2ce9b1ea952b68e8bf2",
    "6bcadaf2d66de7841440405a8d8abe5ecb861a08",
    "eef30111a6f366ecf67c214728ae6b56ef",
)
# Left Auto, right Floating, 60 and 120 s, and the 75, 1a62, 63 and 8c tags.
MONITOR_PLAINTEXT = (
    "680100000000000069000200000000006c00003c000078007501ff00001a62000f00140019001e"
    "00230028002d00320037003c0041004663012d0019001e00230028002d00320037003c00410046"
    "004b8cffff0019001e00230028002d00320037003c00410046004b"
)
