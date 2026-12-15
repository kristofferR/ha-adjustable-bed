"""Render HomeLink's one direct advertising route."""

from custom_components.adjustable_bed.codec import homelink as codec
from custom_components.adjustable_bed.const import BED_TYPE_HOMELINK
from custom_components.adjustable_bed.profiles import homelink as app

from ._common import Block, _block, _hex, _table


def profile() -> str:
    return _block(
        _table(
            ("Bed type", "Pending model", "Actuators", "Connection"),
            [
                (
                    f"`{BED_TYPE_HOMELINK}`",
                    str(app.MODEL),
                    "Back and legs",
                    f"Local BLE advertising, company `0x{codec.COMPANY:04X}`",
                )
            ],
        ),
        _table(
            ("Operation", "Schedule", "Advertising window per submission"),
            [
                (
                    "Discover",
                    f"Every {app.DISCOVERY_INTERVAL_S:g} s during selection",
                    f"{app.DISCOVERY_WINDOW_S} s",
                ),
                (
                    "Register",
                    f"Every {app.REGISTER_INTERVAL_S:g} s, up to {app.REGISTER_ATTEMPTS} sends",
                    f"{app.CONTROL_WINDOW_S} s",
                ),
                (
                    "Setup query",
                    f"Three attempts {app.SETUP_INTERVAL_S:g} s apart",
                    f"{app.QUERY_WINDOW_S:g} s",
                ),
                (
                    "Poll",
                    f"Every {app.POLL_S} s, two attempts {app.POLL_INTERVAL_S:g} s apart",
                    f"{app.QUERY_WINDOW_S:g} s",
                ),
                ("Control", "Once per press", f"{app.CONTROL_WINDOW_S} s"),
                (
                    "Release",
                    f"Stop after {app.RELEASE_S:g} s and {2 * app.RELEASE_S:g} s",
                    f"{app.CONTROL_WINDOW_S} s",
                ),
            ],
        ),
        f"Both queries wait {app.QUERY_FLUSH_S * 1000:g} ms before transmission. A new submission replaces the preceding advertisement. Closing the session ends advertising except for a final Stop.",
    )


def commands() -> str:
    def sender() -> codec.Sender:
        return codec.Sender(40, 8)

    address = 17
    key = bytes.fromhex("10203040")
    pending = codec.Pending(bytes.fromhex("010203040506"), app.MODEL, bytes.fromhex("deadc0de"))
    rows = [
        ("Discover", "–", sender().discover()),
        ("Register", "–", sender().register(address, key, pending)),
        ("Setup query", "–", sender().query(address, key, setup=True)),
        ("Poll", "–", sender().query(address, key, setup=False)),
    ]
    commands = {
        **app.DIRECTIONS,
        "stop": app.STOP,
        **{name: codec.angles(*pair) for name, pair in app.PRESETS.items()},
        "saved_position": codec.angles(15, 40),
    }
    rows.extend(
        (name.replace("_", " ").capitalize(), _hex(data), sender().control(address, key, data))
        for name, data in commands.items()
    )
    return _block(
        f"Each example starts independently at sequence 40 after eight sends. The synthetic network address is {address} and the family key is {_hex(key)}. Registration uses device ID {_hex(pending.did)} and temporary key {_hex(pending.temporary)}. The saved position example uses 15° back and 40° legs.",
        _table(
            ("Action", "Inner command", "Manufacturer value"),
            [(label, inner, _hex(value)) for label, inner, value in rows],
        ),
    )


BLOCKS: list[Block] = [
    ("docs/beds/homelink.md", "homelink-profile", profile),
    ("docs/beds/homelink.md", "homelink-commands", commands),
]
