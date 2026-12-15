"""Germany Motions GM Bed Control, com.desarketing.gmmotors 3.0.2 (5)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from ..codec import richmat
from ..execution import STREAM_HOLD

POLL_MS: Final = 100
STORE_POLL: Final = 32
READY: Final = richmat.frame(richmat.BED, 2, 1, 0)
RECOVER: Final = richmat.frame(richmat.BED, 3, 1, 0)
STATUS: Final = richmat.frame(richmat.BED, 9, 1, 0)
ALARM: Final = {
    richmat.frame(richmat.BED, 7, 1, 1): True,
    richmat.frame(richmat.BED, 7, 1, 2): False,
}
ALARM_QUERY: Final = richmat.frame(richmat.BED, 8, 1, 1)
ALARM_POLLS: Final = 50
ALARM_POLL_MS: Final = 100
ALARM_GAP_MS: Final = 50
CLEAR: Final = richmat.countdown(0, 0)
# IDRM strips its single-letter labels before parsing. Both selectors are zero.
ALARM_ACTIONS: Final = {
    "IDRM": {"zero_g": 0, "tv": 0},
    "V4RM": {"zero_g": 0x45, "tv": 0x58, "anti_snore": 0x46, "massage": 0x5D},
    "X1RM": {"zero_g": 0x45, "anti_snore": 0x46},
    "ZR10": {"zero_g": 0x45, "tv": 0x58},
}
V4RM_WITH_MASSAGE: Final = {"tv": 0x77, "anti_snore": 0x78, "zero_g": 0x79}
CHILDREN: Final = {"ZRS0": ("B8TT", "B9TT"), "ZRS1": ("ZRI0", "I4RM", "I5RM")}
PLAYBACK: Final = {
    "stop": "n",
    "head_up": "$0024",
    "head_down": "%0025",
    "pillow_up": "?003F",
    "pillow_down": "@0040",
    "foot_up": "&0026",
    "foot_down": "'0027",
    "flat": "10031",
    "lumbar_up": "q0071",
    "lumbar_down": "r0072",
    "head_massage_up": "L004C",
    "head_massage_down": "M004D",
    "foot_massage_up": "N004E",
    "foot_massage_down": "O004F",
}
EXECUTION: Final = STREAM_HOLD


def frame(token: str, *, raw: bool) -> bytes:
    """A missing glyph supplies empty text. Missing hex pairs independently give zero."""
    if raw:
        return richmat.encode("nordic", ord(token[0])) if token else b""
    return richmat.command(int(token[3:5] or "0", 16), int(token[1:3] or "0", 16))


@dataclass(frozen=True, slots=True)
class Key:
    mode: Literal["hold", "tap", "choice", "prefix", "memory", "double"]
    tokens: tuple[str, ...]
    label: str = ""
    recall: str = ""
    select: int | None = None

    @property
    def repeats(self) -> bool:
        return self.mode in ("hold", "prefix")

    @property
    def raw_only(self) -> bool:
        # The framed worker would read a previous buffer in both special paths.
        return self.mode in ("choice", "prefix")


def hold(*tokens: str, label: str = "") -> Key:
    return Key("hold", tokens, label)


def tap(*tokens: str, label: str = "") -> Key:
    return Key("tap", tokens, label)


def memory(store: str, recall: str, label: str = "", select: int | None = None) -> Key:
    return Key("memory", (store,), label, recall, select)


def double(token: str) -> Key:
    return Key("double", (token,), recall=token)


def prefix(token: str) -> Key:
    return Key("prefix", (token,))


# Labels and control order are local to each remote. Keep duplicates, including empty inputs.
# fmt: off
LAYOUTS: Final[dict[str, tuple[Key, ...]]] = {
    "6BRM": (
        hold('4'), hold('7'), hold('6'), hold('A'), hold('8'), hold('9'),
    ),
    "A2RM": (
        memory(',', '0'), hold('$'), hold(')'), hold('&'), hold('%'), hold('*'), hold("'"),
        tap('3'), tap('7'), tap('4'), tap('6'), memory('+', '.'), memory('-', '/'), tap('2'),
        tap('5'), tap('9'), tap('8'), tap(':'),
    ),
    "A3RM": (
        hold('4'), hold('5'), hold('6'), hold('7'), hold('8'), hold('9'), hold('A'),
        memory('C', 'B'), memory('E', 'D'), tap('1'), tap('J'), tap('K'), tap('_'), tap('c'),
        tap('a'), tap('L'), tap('F'), tap('H'), hold('2', label='Lounge'), hold('3'),
    ),
    "A6RM": (
        hold('$'), hold('%'), hold('&'), hold("'"), hold('1'), memory('f', 'E'),
    ),
    "A7RM": (
        hold('$'), hold("'"), hold('%'), hold('&'), tap('1'), memory('+', '.'),
    ),
    "B1RM": (
        hold('2'), hold('Z'), hold('3'), hold('$'), hold('h'), hold('&'), hold('%'), hold('g'),
        hold("'"), hold('1'), hold('<'),
    ),
    "B2RM": (
        hold('$'), hold('%'),
    ),
    "B6RM": (
        hold('$'), hold('%'), hold('&'), hold("'"), hold(')'), hold('*'),
    ),
    "B6RU": (
        hold('$'), hold('%'), hold('&'), hold("'"), hold(')'), hold('*'),
    ),
    "B7RM": (
        hold('$'), hold('%'), hold('&'), hold("'"), hold(')'), hold('*'), hold('1'),
    ),
    "B8RM": (
        hold('$'), hold('&'), hold('%'), hold("'"), tap('1'), memory('f', 'E'), tap('H'), tap('K'),
    ),
    "B8TT": (
        hold('$0024', label='Head up'), hold('&0026', label='Foot up'), hold('%0025', label='Head down'), hold("'0027", label="Foot down"), tap('10031', label='Flat'),
        memory('f0066', 'E0045'), tap('N004E', label='Foot massage up'), tap('O004F', label='Foot massage down'),
    ),
    "B9TT": (
        hold('$0024'), hold('&0026'), hold('%0025'), hold("'0027"), tap('10031'),
        memory('f0066', 'E0045'), tap('b0062'), tap('N004E'), tap('O004F'),
        memory('+002B', '.002E'), memory('G0047', ']005D'),
    ),
    "BERM": (
        prefix('5'), prefix('1'), prefix('7'), prefix('3'), prefix('B'), prefix('2'), prefix('D'),
        prefix('F'), prefix('G'), prefix('H'), prefix('I'), prefix('J'), prefix('K'), prefix('6'),
        prefix('8'), prefix('A'), prefix('C'), prefix('E'), prefix('4'), tap('b'), prefix('_'),
        prefix('c'), prefix('a'),
    ),
    "BZRM": (
        memory('f', 'E'), hold('$'), hold('p'), hold('&'), hold('%'), hold('1'), hold("'"),
        memory('+', '.'), memory('-', '0'), memory(',', '/'), hold('5'), hold('_'), hold('c'),
        hold('a'), hold('_'), hold('4'), memory('d', 'X'), memory('e', 'Y'), hold('<'), hold('H'),
    ),
    "D2RM": (
        hold("'"), hold('1'), hold('X'), hold('H'), hold('L'), hold('N'), hold('<'), hold('_'),
        hold('$'), hold('%'), hold(')'), hold('*'), memory('+', '.'), hold('E'), memory(',', '/'),
        hold('&'),
    ),
    "D4RM": (
        hold('B'), hold('$'), hold('?'), hold('&'), hold('%'), hold('@'), hold("'"),
        memory('+', '.'), hold('1'), hold('<'), hold('_'), hold('H'), hold('A'), hold('E'),
        hold('F'), memory(',', '/'), hold('X'), hold('N'), hold('L'),
    ),
    "GMRM": (
        hold('4', label="GM1"), hold('7', label="GM2"), hold('6', label="GM3"),
        hold('A', label="GM4"), hold('8', label="GM5"), hold('9', label="GM6"),
    ),
    "GVRM": (
        hold('7', '9'), hold('B', 'B'), hold('1', '3'), hold('5', '6'), hold('C', 'C'),
        hold('D', 'D'), hold('8', 'A'), hold('E', 'E'), hold('F', 'F'), hold('G', 'G'),
        hold('2', '4'),
    ),
    "I1RM": (
        memory('d', 'X'), memory('f', 'E'), hold('$'), hold('%'), hold('&'), hold("'"),
        memory('i', 'F'), memory('+', '.'), hold('1'), memory(',', '/'), tap('L'), tap('H'),
        tap('N'), tap('_'), tap('c'), tap('a'), tap('<', 'u', label="Light"), tap('^'),
    ),
    "I2RM": (
        memory('+', '.'), hold('$'), hold('%'), memory('d', 'X'), memory('i', 'F'),
        memory(',', '/'), hold(')'), memory('f', 'E'), hold('*'), hold('<'), tap('1'), hold('&'),
        hold("'"), tap('L'), tap('H'), tap('N'), tap(']'),
    ),
    "I3RM": (
        memory('+', '.'), hold('$'), hold('%'), hold("'"), hold('*'), hold(')'), hold('&'),
        memory(',', '/'), hold('1'), memory('d', 'X'), memory('f', 'E'), memory('e', 'Y'),
        memory('i', 'F'),
    ),
    "I4RM": (
        tap('<003C'), tap('10031'), hold('$0024'), hold('?003F'), hold('&0026'), tap('M004D'),
        tap('O004F'), tap('L004C'), tap('N004E'), hold('%0025'), hold('@0040'), hold("'0027"),
        tap(''), tap('b0062'), memory('i0069', 'F0046'), memory('f0066', 'E0045'),
        memory('+002B', '.002E'), memory('G0047', '90039'),
    ),
    "I5RM": (
        tap('<003C'), tap('10031'), hold('$0024'), hold('&0026'), hold('%0025'), hold("'0027"),
        hold('?003F'), hold('@0040'), memory('f0066', 'E0045'), memory('i0069', 'F0046'),
        tap('M004D'), tap('L004C'), tap('O004F'), tap('N004E'), memory('G0047', '90039'),
        memory('+002B', '.002E'), tap('b0062'), tap(''), memory(',002C', '/002F'), hold('A0041'),
        hold('B0042'),
    ),
    "I6RM": (
        hold(''), hold(''), memory('+', '.'), memory(',', '/'),
    ),
    "I7RM": (
        memory('i', 'F'), hold('$'), hold('&'), hold('%'), hold("'"), tap('.'), memory('f', 'E'),
        tap('1'), tap('L'), tap('N'), tap('H'), tap('<'), tap(']'),
    ),
    "I8RM": (
        hold('$'), hold('&'), hold('%'), hold("'"), memory('+', '.'), tap('1'), tap('L'), tap('N'),
        tap('H'), tap(']'), tap('<'), memory('i', 'F'), hold('?'), hold('@'),
    ),
    "I9RM": (
        memory('i', 'F'), hold('$'), hold('&'), hold('%'), hold("'"), hold('2'), memory('+', '.'),
        hold('1'),
    ),
    "IARM": (
        memory('f', 'E'), hold('$'), hold(')'), hold('&'), hold('%'), hold('*'), hold("'"),
        memory('+', '.'), memory('d', 'X'), hold('1'), memory(',', '/'), tap('<'), tap('L'),
        tap('H'), tap('N'), tap('_'),
    ),
    "IBRM": (
        memory('d', 'X'), hold('$'), hold('%'), hold('&'), hold("'"), hold('1'), memory('+', '.'),
        tap('L'), tap('H'), tap('N'), tap('_'), tap('c'), tap('a'), tap('u', label="Light"),
        tap('^'), memory('i', 'F'), memory('f', 'E'),
    ),
    "ICRM": (
        hold('$'), hold('&'), hold('%'), hold("'"), tap('1'), tap('L'), tap('N'), tap('H'),
        tap(']'), tap('<'), memory('i', 'F'), hold('?'), hold('@'), memory('f', 'E'),
        memory('+', '.'),
    ),
    "IDRM": (
        memory('f', 'E', label='Zero gravity'), hold('$'), hold(')'), hold('&'), hold('%'),
        hold('*'), hold("'"), memory('d', 'X', label='TV'), tap('<'), tap('1', label="Flat"),
        memory('+', '.', 'Memory 1'),
    ),
    "IERM": (
        memory('i', 'F'), hold('$'), hold('&'), hold('%'), hold("'"), tap('.'), memory('f', 'E'),
        tap('1'), tap('L'), tap('N'), tap('H'), tap(']'), tap('<'), tap('^'),
    ),
    "M3RM": (
        memory('f', 'E'), hold('$'), hold('?'), hold('&'), hold('%'), hold('@'), hold("'"),
        memory('+', '.'), memory(',', '/'), tap('1'), tap('H'), tap('_'), tap('c'), tap('a'),
        tap('L'), tap('N'), memory('d', 'X'), memory('e', 'Y'), tap('<'), tap('_'),
    ),
    "M5RM": (
        memory('d', 'X'), memory('e', 'Y'), memory('f', 'E'), hold('$'), hold('?'), hold('&'),
        hold('%'), hold('@'), hold("'"), memory('+', '.'), memory(',', '/'), memory('-', '0'),
        hold('r'), hold('t'), hold('q'), hold('<'), hold('s'),
    ),
    "M9RM": (
        hold('$'), hold("'"), memory('+', '.'), tap('b'), memory('j', 'k'), hold('1'), hold('&'),
        hold('%'),
    ),
    "MLRM": (
        memory('+', '.'), memory('i', 'F'), memory('f', 'E'), hold('$'), tap('b'), hold('&'),
        hold('%'), hold('1'), hold("'"), hold('M'), hold('O'), hold('_'), hold('9'), hold('a'),
        hold('L'), hold('<'), hold('N'), tap('b'),
    ),
    "MMRM": (
        hold('3'), hold('8'), hold('A'), hold('1'), hold('5'), hold('4'), hold('6'), hold('7'),
        hold('2'), hold('9'), hold('B'), hold('E'), hold('C'), hold('I'), hold('F'), hold('H'),
        hold('J'), hold('K'), hold('_', label="Light"), hold('c'), hold('a'), hold('D'),
    ),
    "MRRM": (
        memory('f', 'E'), hold('$'), hold('&'), hold('%'), hold("'"), memory('+', '.'),
        memory(',', '/'), hold('1'), hold('H'), hold('_'), hold('c'), hold('a'), hold('L'),
        hold('N'), memory('d', 'X'), memory('e', 'Y'), hold('<'), hold('_'), hold('?'), hold('@'),
    ),
    "O1RM": (
        memory('f', 'E'), hold('$'), hold('&'), hold('%'), hold("'"), memory('+', '.'),
        memory(',', '/'), tap('1'), tap('H'), tap('_'), tap('c'), tap('a'), tap('L'), tap('N'),
        memory('d', 'X'), memory('i', 'F'), tap('<'), hold('?'), hold('@'), tap('_'),
    ),
    "O2RM": (
        hold('X'), hold('Y'), hold('$'), hold(')'), hold('&'), hold('%'), hold('*'), hold("'"),
        memory('+', '.'), memory(',', '/'), hold('1'), tap('H'), tap('5'), tap('_'), tap('c'),
        tap('a'), tap('_'), tap('<'), tap('4'), memory('f', 'E'),
    ),
    "O3RM": (
        hold('$'), hold(')'), hold('&'), hold('%'), hold('*'), hold("'"), tap('H'), tap('L'),
        tap('N'), memory('d', 'X'), memory('e', 'Y'), tap('1'), tap('_'), memory('+', '.'),
        memory(',', '/'), memory('f', 'E'), tap('_'), tap('c'), tap('a'), memory('-', '0'),
    ),
    "O4RM": (
        tap('<'), memory('+', '.'), memory(',', '/'), tap('1'), tap('X'), tap('F'), tap('E'),
        tap('M'), tap('H'), tap('O'), tap('G'), tap('6'), tap('7'), tap('L'), tap('N'), hold("'"),
        hold('$'), hold('%'), hold('&'),
    ),
    "OMRM": (
        tap('!'), hold('$'), hold('%'), hold('&'), hold("'"), tap('.'), tap('1'), tap('+'),
        tap(':'), tap('<'), tap('8'), tap('9'), tap('4'), tap('6'), tap('5'), tap('7'), hold('2'),
        hold('3'), tap('"'), tap('#'),
    ),
    "ONRM": (
        hold('1'), hold('2'), hold('3'), hold('5'), hold('4'), hold('6'), hold('7'), hold('A'),
        hold('B'), hold('C'), hold('D'), hold('E'), hold('F'), hold('G'), hold('H'), hold('I'),
        hold('J'), hold('K'), hold('8'), hold('9'),
    ),
    "OORM": (
        tap('!'), hold('$0024'), hold('%0025'), tap('40034'), tap('20032'), tap('50035'),
        hold('&0026'), hold("'0027"), tap('60036'), tap('70037'), tap('30033'), tap('<003C'),
        tap('10031'), memory('+002B', '.002E'), hold('80038'), hold('90039'), hold(':003A'),
        tap('#'), tap('"'),
    ),
    "P9RM": (
        hold('$'), hold('%'), hold('&'), hold("'"), memory(',', '/'), memory('+', '.'), hold('1'),
    ),
    "R2RM": (
        hold('3'), hold('8'), hold('A'), hold('1'), hold('5'), hold('4'), hold('6'), hold('7'),
        hold('2'), hold('9'), hold('B'), hold('E'), hold('C'), hold('I'), hold('F'), hold('H'),
        hold('J'), hold('P'), hold('K'), hold('L', label="Light"), hold('M'), hold('N'), hold('D'),
    ),
    "R5RM": (
        memory('f', 'E'), hold('$'), hold(')'), hold('&'), hold('%'), hold('*'), hold("'"),
        memory('+', '.'), memory(',', '/'), tap('1'), tap('H'), tap('_'), tap('c'), tap('a'),
        tap('L'), tap('N'), memory('d', 'X'), memory('e', 'Y'), tap('<'), tap('_'),
    ),
    "R6RM": (
        memory('-', '0'), hold('$'), hold(')'), hold('&'), hold('%'), hold('*'), hold("'"),
        hold('7'), hold('2'), hold('3'), hold('4'), hold('6'), memory('+', '.'), memory(',', '/'),
        hold('5'), hold('8'), hold('9'), hold(':'), hold('1'),
    ),
    "S9RM": (
        hold('$'), hold("'"), memory('i', 'F'), tap('b'), memory('f', 'E'), hold('1'), hold('&'),
        hold('%'),
    ),
    "T1RM": (
        Key("choice", (".", "+"), "Choice 1"), Key("choice", ("/", ","), "Choice 2"), hold('$'), hold('%'),
        hold('&'), hold("'"), hold('?'), hold('@'), hold('<'), hold('A'), hold('B'),
    ),
    "THRM": (
        prefix('1'), prefix('2'), prefix('3'), prefix('5'), prefix('4'), prefix('6'), prefix('7'),
        prefix('A'), prefix('B'), prefix('C'), prefix('D'), prefix('E'), prefix('F'), prefix('G'),
        prefix('H'), prefix('I'), prefix('J'), prefix('K'), prefix('8'), prefix('9'),
    ),
    "TLRM": (
        hold('$'), hold('%'), hold('&'), hold("'"), tap('9'), hold('8'), hold('1'),
    ),
    "TWRM": (
        hold('4'), hold('7'), hold('6'), hold('A'), hold('9'), hold('1'), hold('8'), hold('2'),
    ),
    "TZRM": (
        hold('4'), hold('7'), hold('6'), hold('A'), hold('C'), hold('B'), hold('2'),
    ),
    "U1RM": (
        hold('X'), hold('Y'), memory('-', 'E'), hold('$'), hold(')'), hold('&'), hold('%'),
        hold('*'), hold("'"), memory('+', '.'), memory(',', '/'), tap('1'), tap('H'), tap('5'),
        tap('_'), tap('c'), tap('a'), tap('_'), tap('<'), tap('4'),
    ),
    "U2RM": (
        memory('d', 'X'), memory('e', 'Y'), memory('f', 'E'), hold('$'), hold('?'), hold('&'),
        hold('%'), hold('@'), hold("'"), memory('+', '.'), memory(',', '/'), hold('1'), hold('H'),
        hold('5'), hold('_'), hold('c'), hold('a'), hold('_'), hold('<'), hold('4'),
    ),
    "U3RM": (
        memory('e', 'Y', 'Lounge', 2), hold('$'), hold('?', 'A', 'q', label="Selected motor up"),
        hold('&'), hold('%'), hold('@', 'B', 'r', label="Selected motor down"), hold("'"),
        memory('+', '.'), tap('_'), tap('c'), tap('a'), memory('f', 'E', 'Zero gravity', 1),
        memory('d', 'X', 'Tilt', 1), memory('j', 'k', 'Head and lumbar', 0), tap('<'), tap('L'),
        tap('_'), memory('b', '1'), tap('N'), tap('H'), memory('i', 'F', 'Anti-snore', 1),
    ),
    "U5RM": (
        memory('d', 'X'), memory('f', 'E'), hold('?'), hold('@'), hold('&'), hold("'"),
        memory('i', 'F'), memory('+', '.'), hold('1'), memory(',', '/'), tap('L'), tap('H'),
        tap('N'), tap('_'), tap('c'), tap('a'), tap('^'), hold('$'), hold('A'), hold('%'),
        hold('B'), tap('<', 'u', label="Light"),
    ),
    "U7RM": (
        hold('$'), hold('&'), hold('%'), hold("'"), memory('+', '.'), hold('<'), memory('f', 'E'),
        memory('i', 'F'), tap('b'), hold('1'),
    ),
    "U8RM": (
        hold('$'), hold('&'), hold('%'), hold("'"), memory('i', 'F'), memory('+', '.'), hold('<'),
        memory('f', 'E'), hold('1'), hold(')'), tap('b'),
    ),
    "U9RM": (
        tap('b'), memory('f', 'E'), hold('$'), hold('?'), hold('&'), hold('M'), hold('9'),
        hold('O'), hold('L'), hold('<'), hold('N'), hold('A'), hold('1'), hold('B'), hold('%'),
        hold('@'), hold("'"), tap('b'),
    ),
    "UARM": (
        hold('<'), hold('1', label="Flat"), hold('$'), hold('?'), hold('&'), memory('G', '9'),
        hold('M'), hold('O'), hold('L'), hold('N'), tap('b'), memory('f', 'E', 'Zero gravity'),
        memory('i', 'F', label='Anti-snore'), hold('%'), hold('@'), hold("'"), hold('_'), hold('a'),
        tap(''),
    ),
    "UBRM": (
        hold('<'), hold('1'), hold('$'), hold('?'), hold('&'), hold('9'), hold('M'), hold('O'),
        hold('L'), hold('N'), tap('b'), memory('f', 'E'), memory('i', 'F'), hold('%'), hold('@'),
        hold("'"), hold('_'), hold('a'), tap('b'),
    ),
    "UCRM": (
        hold('$'), hold('&'), hold('%'), hold("'"), tap('1'), hold(')'), memory('e', 'Y'),
        memory('f', 'E'), memory('d', 'X'), memory('i', 'F'), hold('*'),
    ),
    "UERM": (
        memory('f', 'E'), hold('$'), hold('?'), hold('&'), hold('%'), hold('@'), hold("'"),
        memory('+', '.'), memory(',', '/'), memory('-', '0'), hold('H'), hold('_'), hold('c'),
        hold('a'), hold('L'), hold('N'), memory('d', 'X'), memory('e', 'Y'), hold('_'), hold('1'),
    ),
    "UFRM": (
        memory('f', 'E'), hold('$'), hold(')'), hold('&'), hold('%'), hold('*'), hold("'"),
        memory('+', '.'), memory(',', '/'), hold('1'), hold('H'), hold('_'), hold('c'), hold('a'),
        hold('L'), hold('N'), memory('d', 'X'), memory('e', 'Y'), hold('<'), hold('_'),
    ),
    "UGRM": (
        memory('f', 'E'), hold('$'), hold('&'), hold('%'), hold("'"), memory('+', '.'),
        memory(',', '/'), hold('1'), hold('H'), hold('_'), hold('c'), hold('a'), hold('L'),
        hold('N'), memory('d', 'X'), memory('i', 'F'), hold('<'), hold('_'), hold('?'), hold('@'),
    ),
    "UHRM": (
        memory('f', 'E'), hold('$'), hold('&'), hold('%'), hold("'"), hold('A'), hold('1'),
        hold('B'), hold('H'), hold('_'), hold('c'), hold('a'), hold('L'), hold('N'),
        memory('d', 'X'), memory('e', 'Y'), hold('<'), hold('_'), hold('?'), hold('@'),
    ),
    "UIRM": (
        hold('$'), memory('+', '.'), memory('f', 'E'), memory('d', 'X'), hold('&'),
        memory('e0065', 'Y0059'), tap('1'), memory('i', 'F'), hold('%'), memory(',', '/'),
        hold("'"),
    ),
    "UJRM": (
        hold('<'), hold('1'), hold('$'), hold('&'), memory('G', '9'), hold('M'), hold('O'),
        hold('L'), hold('N'), tap('b'), memory('f', 'E'), memory('i', 'F'), hold('%'), hold("'"),
        hold('_'), hold('a'), tap(''), hold(')'), hold('*'),
    ),
    "UKRM": (
        tap('E'), hold('$'), hold(')'), hold('&'), hold('%'), hold('*'), hold("'"),
        memory('+', '.'), memory(',', '/'), tap('H'), tap('5'), tap('_'), tap('c'), tap('a'),
        tap('<'), tap('4'), tap('1'), double('F'), memory('-', '0'), tap('_'),
    ),
    "ULRM": (
        memory('f', 'E'), hold('$'), hold(')'), hold('&'), hold('%'), hold('*'), hold("'"),
        memory('+', '.'), memory(',', '/'), tap('<'), tap('1'), tap('G0047'), memory('i', 'F'),
        tap('L'), tap('N'), tap('H'), memory('-', '0'),
    ),
    "UMRM": (
        memory('f0066', 'E0045'), hold('$0024'), hold('&0026'), hold('%0025'), hold("'0027"),
        memory('d0064', 'X0058'), memory('e0065', 'Y0059'), memory('+002B', '.002E'),
        memory(',002C', '/002F'), tap('10031'), hold('<003C'),
    ),
    "UNRM": (
        hold('$'), hold('&'), hold('%'), hold('@'), hold("'"), memory('+', '.'), tap('_'), tap('c'),
        tap('a'), memory('f0066', 'E0045', 'Zero gravity'), tap('L'), tap('_'), tap('1'), tap('N'), tap('H'),
        memory('i0069', 'F0046', 'Anti-snore'), tap('<'), hold('?', label='Head and lumbar'), memory(',', '/'), tap('b'),
        memory('d0064', 'X0053'),
    ),
    "V1RM": (
        memory('i', 'F'), hold('$'), hold('&'), hold('%'), hold("'"), memory('+', '.'),
        memory('f', 'E'), hold('1'),
    ),
    "V2RM": (
        memory('f', 'E'), hold('$'), hold('&'), hold('%'), hold("'"), hold('A'), hold('1'),
        hold('B'), hold('H'), hold('_'), hold('c'), hold('a'), hold('L'), hold('N'),
        memory('d', 'X'), memory('e', 'Y'), hold('<'), hold('_'), hold('?'), hold('@'),
    ),
    "V3RM": (
        hold('8'), hold('9'), hold('6'), hold('A'), hold('4'), hold('7'), hold('.'), hold('<'),
    ),
    "V4RM": (
        memory('f0066', 'E0045', label='Zero gravity'), hold('$0024'), hold(')0029'), hold('&0026'),
        hold('%0025'), hold('*002A'), hold("'0027"), memory('+002B', '.002E', 'Memory 1'),
        memory(',002C', '/002F', 'Memory 2'), tap('10031', label="Flat"), tap('H0048'), tap('_005F'),
        tap('c0063'), tap('a0061'), tap('L004C'), tap('N004E'),
        memory('d0064', 'X0058', label='TV'), memory('i0069', 'F0046', label='Anti-snore'),
        tap('<003C'), tap('_005F'),
    ),
    "V5RM": (
        hold('$'), hold('%'), hold("'"), tap('<'), hold(')'), tap('1'), hold('&'),
    ),
    "V6RM": (
        hold('$'), hold('&'), hold('%'), hold("'"), memory('i', 'F'), hold('<'), hold('1'),
        hold(')'), memory('f', 'E'), tap('b'), hold('L'), hold('N'), hold('G'),
    ),
    "V7RM": (
        hold('<'), hold('$'), hold('?'), hold('&'), memory('G', '9'), hold('L'), hold('N'),
        hold('%'), hold('@'), hold("'"), memory('+', '.'), memory('-', '0'), hold('M'), hold('O'),
        memory(',', '/'), memory('i', 'F'), memory('f', 'E'), hold('1'), tap(''), tap('b'),
    ),
    "V8RM": (
        tap('E0045'), hold('$0024'), hold('?003F'), hold('&0026'), hold('%0025'), hold('@0040'),
        hold("'0027"), memory('+002B', '.002E'), memory(',002C', '/002F'), tap('10031'),
        tap('H0048'), tap('_005F'), tap('c0063'), tap('a0062'), tap('L004C'), tap('N004E'),
        tap('X0053'), tap('Y0059'), tap('<003C'), tap('_005F'),
    ),
    "V9RM": (
        memory('+', '.'), hold('$'), hold('%'), hold('@'), hold('?'), tap(']'), tap('H'),
        memory('d', 'X'), memory('i', 'F'), memory(',', '/'), memory('f', 'E'), tap('<'), hold('&'),
        hold("'"), tap('N'), tap('L'), tap('1'),
    ),
    "VARM": (
        hold('$'), hold('&'), hold('%'), hold("'"), memory('i', 'F'), hold('<'), hold('1'),
        hold(')'), memory('f', 'E'), tap('b'),
    ),
    "VBRM": (
        hold('$'), memory('+', '.'), memory('f', 'E'), memory('d', 'X'), hold('&'), tap('1'),
        memory('i', 'F'), hold('%'), memory(',', '/'), hold("'"), tap('L'), tap('<'), tap('N'),
        tap('H'), tap('^'), memory('e', 'Y'),
    ),
    "VCRM": (
        memory('f', 'E'), hold('$'), hold('&'), hold('%'), hold("'"), memory('+', '.'),
        memory(',', '/'), tap('H'), tap('_'), tap('c'), tap('a'), tap('L'), tap('N'),
        memory('d', 'X'), memory('e', 'Y'), tap('<'), hold('1'), tap('_'), hold('?'), hold('@'),
    ),
    "VDRM": (
        memory('f', 'E'), hold('$'), hold('&'), hold('%'), hold("'"), memory('+', '.'),
        memory('d', 'X'), hold('1'), memory(',', '/'), tap('<'), tap('L'), tap('H'), tap('N'),
        tap('_'), hold('?'), hold('@'),
    ),
    "VERM": (
        hold('$'), hold('&'), hold('%'), hold("'"), memory('+', '.'), tap('1'), memory(',', '/'),
        tap('<'), tap('L'), tap('H'), tap('N'), tap('_'), hold('?'), hold('@'), memory('f', 'E'),
        memory('d', 'X'), memory('i', 'F'), hold('A'), hold('B'),
    ),
    "VFRM": (
        memory('f', 'E'), hold('$'), hold('&'), hold('%'), hold("'"), tap('H'), tap('_'), tap('c'),
        tap('a'), tap('L'), tap('N'), memory('d', 'X'), tap('<'), hold('?'), hold('@'), hold('A'),
        hold('B'), memory('+', '.'), hold('1'), tap('_'),
    ),
    "VGRM": (
        memory('i', 'F'), hold('$'), hold('&'), hold('%'), hold("'"), hold('2'), hold('1'),
        memory('f', 'E'),
    ),
    "VHRM": (
        hold('$'), hold('&'), hold('%'), hold("'"), memory('+', '.'), hold('1'), memory('i', 'F'),
        memory('f', 'E'), memory('d', 'X'),
    ),
    "VIRM": (
        memory('f', 'E'), tap('1'), memory('i', 'F'), memory('+', '.'), tap('<'), hold('&'),
        tap('H'), tap(']'), tap('N'), hold("'"), hold('?'), hold('@'), tap('L'), hold('A'),
        hold('B'), hold('$'), hold('%'),
    ),
    "VJRM": (
        hold('$'), hold('%'), hold('&'), hold("'"), tap('1'), memory('+', '.'),
    ),
    "VKRM": (
        hold('$'), memory('+', '.'), memory('f', 'E'), memory('d', 'X'), hold('&'), tap('1'),
        memory('i', 'F'), hold('%'), memory(',', '/'), hold("'"), tap('L'), tap('<'), tap('N'),
        tap('H'), tap('^'), tap('b'),
    ),
    "VLRM": (
        hold('$'), memory('+', '.'), hold('&'), tap('1'), memory('i', 'F'), hold('%'),
        memory(',', '/'), hold("'"), tap('L'), tap('<'), tap('N'), tap('H'), tap('^'),
        memory('f', 'E'), hold('?'), hold('@'),
    ),
    "VMRM": (
        memory('+', '.'), hold('$'), hold('%'), memory('d', 'X'), memory('i', 'F'), hold('?'),
        hold('@'), memory(',', '/'), memory('f', 'E'), tap('<'), hold('&'), hold("'"), tap('1'),
    ),
    "VNRM": (
        memory('+', '.'), hold('?'), hold('@'), memory(',', '/'), hold('$'), tap('1'),
        memory('f', 'E'), memory('i', 'F'), hold('%'), hold('&'), tap('<'), hold("'"), tap('L'),
        tap('N'), tap('H'), tap(']005D'),
    ),
    "W2RM": (
        memory('f', 'E'), hold('$'), hold('&'), hold('%'), hold("'"), memory('+', '.'),
        memory(',', '/'), hold('1'), hold('H'), hold('_'), hold('c'), hold('a'), hold('L'),
        hold('N'), memory('d', 'X'), memory('e', 'Y'), hold('<'), hold('_'), hold(')'), hold('*'),
    ),
    "X1RM": (
        hold('10031', label="Flat"), hold("'0027"), hold('$0024', label='Head up'), hold('&0026'),
        memory('f0066', 'E0045', label='Zero gravity'),
        memory('i0069', 'F0046', label='Anti-snore'), hold('%0025', label='Head down'),
    ),
    "Y2RM": (
        hold('$'), hold('%'), hold('&'), hold("'"), hold('o'), hold('<'), hold('1'),
        memory('-', 'E'),
    ),
    "Y3RM": (
        hold('$'), hold('&'), hold('%'), hold("'"), hold('?'), hold('@'), tap('<'), tap('O'),
        tap('L'), tap('N'), memory('d', 'X'), tap('_'), tap('M'), hold(')'), hold('*'),
        memory('f', 'E'), hold('1'),
    ),
    "ZR10": (
        memory('f0066', 'E0045', label='Zero gravity'), hold('$0024'), hold(')0029'), hold('&0026'),
        hold('%0025'), hold('*002A'), hold("'0027"), memory('d0064', 'X0058', label='TV'),
        tap('<003C'), tap('10031', label="Flat"), memory('+002B', '.002E', 'Memory 1'),
    ),
    "ZR20": (
        hold('$0024'), hold('%0025'), hold('&0026'), hold("'0027"), hold(')0029'), hold('*002A'),
    ),
    "ZR30": (
        hold('$0024'), hold('%0025'), hold('&0026'), hold("'0027"), hold(')0029'), hold('*002A'),
    ),
    "ZRI0": (
        tap('<003C'), tap('10031'), hold('$0024'), hold('?003F'), hold('&0026'), tap('M004D'),
        tap('O004F'), tap('L004C'), tap('N004E'), hold('%0025'), hold('@0040'), hold("'0027"),
        tap(''), tap('b0062'), memory('i0069', 'F0046'), memory('f0066', 'E0045'),
        memory('+002B', '.002E'), memory('G0047', '90039'),
    ),
    "TE00": (),
}
# fmt: on

# The remaining registered four-character key, TEST, opens a diagnostic form.
PREFIXES: Final = (*LAYOUTS, *CHILDREN, "QRRM")
CODE: Final = "gmmotors_302_code"
CHILD: Final = "gmmotors_302_child"
QR: Final = {"QRRM": "QRRM · Enter the remote name", "QRRM_scan": "QRRM · Paste the scan result"}


def prefix_key(name: str | None) -> str:
    """The registry key uses four characters and folds only ASCII a-z."""
    text = (name or "")[:4]
    return text.upper() if text.isascii() else ""


def child_key(text: str, *, scanned: bool) -> str | None:
    """The manual entry checks length first. A successful scan goes straight to lookup."""
    value = text.strip("".join(map(chr, range(33))))
    if not scanned and len(value) < 4:
        return None
    key = prefix_key(value)
    return key if key in PREFIXES else None


def choices(name: str | None) -> dict[str, str]:
    key = prefix_key(name)
    if key in LAYOUTS:
        return {key: key}
    if children := CHILDREN.get(key):
        return {key: key for key in children}
    if key == "QRRM":
        return QR
    # Manual address setup can precede the first observed device name.
    return {**QR, **{key: key for key in sorted(LAYOUTS)}}


def matches_layout(name: str | None, layout: str) -> bool:
    """Only QRRM can resolve an arbitrary remote on an existing device row."""
    key = prefix_key(name)
    return layout in LAYOUTS and (key == "QRRM" or key == layout or layout in CHILDREN.get(key, ()))


def release(layout: str) -> str:
    return "n006E" if layout in ("I4RM", "ZRI0") else "n"
