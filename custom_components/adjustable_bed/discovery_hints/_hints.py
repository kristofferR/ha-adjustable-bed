"""Discovery hint records shared by every family module."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from fnmatch import fnmatchcase
from itertools import product
from typing import NamedTuple

# One entry of the manifest's ``bluetooth`` list.
type Matcher = dict[str, str | int | bool | list[int]]

# Home Assistant indexes local names by their first three characters, which
# therefore must be literal (homeassistant.components.bluetooth.match).
_LITERAL_PREFIX_LENGTH = 3

# App scan prefixes that common non-bed devices also advertise ("TEST-ESP32",
# "SLEEPACE", "1520 printer"). They get no manifest matcher, so they never start
# discovery on their own; detection still reads them for a device another
# matcher admitted, and the apps stay selectable by hand.
TOO_BROAD: frozenset[str] = frozenset({"TEST", "SLEEP", "1320", "1520", "ACTIVE", "LW-"})

# Standard Bluetooth SIG services advertised by unrelated consumer hardware.
_STANDARD_NON_BED_SERVICES: frozenset[str] = frozenset(
    {
        "00001800-0000-1000-8000-00805f9b34fb",  # Generic Access
        "00001801-0000-1000-8000-00805f9b34fb",  # Generic Attribute
        "0000180a-0000-1000-8000-00805f9b34fb",  # Device Information
        "0000180f-0000-1000-8000-00805f9b34fb",  # Battery Service
    }
)


class Advertisement(NamedTuple):
    """The advertisement fields hints match, normalized once."""

    name: str
    service_uuids: frozenset[str]
    manufacturer_data: Mapping[int, bytes]
    local_name: str | None = None
    device_name: str | None = None
    raw: bytes = b""
    service_data_uuids: frozenset[str] = frozenset()


def _bed_types(bed_types: Iterable[str]) -> frozenset[str]:
    if isinstance(bed_types, str) or not (types := frozenset(bed_types)):
        raise TypeError("bed_types is a non-empty collection of bed types")
    return types


def _connectable(matcher: Matcher, connectable: bool | None) -> Matcher:
    if connectable is not None:
        matcher["connectable"] = connectable
    return matcher


@dataclass(frozen=True, slots=True, kw_only=True)
class ServiceHint:
    """An advertised service UUID."""

    uuid: str
    bed_types: frozenset[str]
    connectable: bool | None = None

    def __post_init__(self) -> None:
        if self.uuid != self.uuid.lower():
            raise ValueError(f"service UUID hints are lowercase: {self.uuid}")
        if self.uuid in _STANDARD_NON_BED_SERVICES:
            raise ValueError(f"standard Bluetooth service cannot be a discovery hint: {self.uuid}")

    def matchers(self) -> tuple[Matcher, ...]:
        return (_connectable({"service_uuid": self.uuid}, self.connectable),)

    def matches(self, advertisement: Advertisement) -> bool:
        return self.uuid in advertisement.service_uuids


@dataclass(frozen=True, slots=True, kw_only=True)
class ServiceDataHint:
    """A service data record, for an app that scans for one.

    Home Assistant matches only the UUID, so other makers' records start
    discovery too. Detection must read the record, and nothing else may be
    offered on the strength of this hint.
    """

    uuid: str
    bed_types: frozenset[str]

    def matchers(self) -> tuple[Matcher, ...]:
        return ({"service_data_uuid": self.uuid},)

    def matches(self, advertisement: Advertisement) -> bool:
        return self.uuid in advertisement.service_data_uuids


@dataclass(frozen=True, slots=True, kw_only=True)
class ManufacturerHint:
    """A manufacturer data record, optionally with a payload prefix."""

    company_id: int
    bed_types: frozenset[str]
    data_start: bytes = b""

    def matchers(self) -> tuple[Matcher, ...]:
        matcher: Matcher = {"manufacturer_id": self.company_id}
        if self.data_start:
            matcher["manufacturer_data_start"] = list(self.data_start)
        return (matcher,)

    def matches(self, advertisement: Advertisement) -> bool:
        payload = advertisement.manufacturer_data.get(self.company_id)
        return payload is not None and payload.startswith(self.data_start)


class Case(Enum):
    """How Home Assistant's case-sensitive name matcher must spell a pattern.

    Use the observed spellings for known receivers. An app whose full prefix
    is an explicit case-insensitive admission rule can use character classes
    after the three literal characters HA needs to index the matcher.
    """

    EXACT = "exact"  # only as declared
    FOLD = "fold"  # as declared and in lowercase
    IGNORE_CASE = "ignore_case"


def _spellings(pattern: str, case: Case) -> tuple[str, ...]:
    if case is Case.EXACT:
        return (pattern,)
    if case is Case.FOLD:
        return tuple(dict.fromkeys((pattern, pattern.lower())))

    def letters(char: str) -> tuple[str, ...]:
        if char.isascii() and char.isalpha():
            return char.lower(), char.upper()
        return (char,)

    prefix = pattern[:_LITERAL_PREFIX_LENGTH]
    tail = "".join(f"[{char.lower()}{char.upper()}]" if len(letters(char)) == 2 else char
                   for char in pattern[_LITERAL_PREFIX_LENGTH:])
    return tuple("".join(chars) + tail for chars in product(*(letters(char) for char in prefix)))


@dataclass(frozen=True, slots=True, kw_only=True)
class NameHint:
    """Advertised local names, matched as Home Assistant's gate matches them.

    Each pattern is a glob without its trailing ``*``. ``case`` lists the
    spellings the case-sensitive gate needs. ``anywhere`` records that
    detection also accepts a pattern after the start of the name, which the
    prefix-indexed gate cannot express.
    ``packet_name_only`` requires the local name from the advertisement itself.
    A hint with ``manifest=False`` matches during detection without starting it.
    ``device_name_only`` requires the Bluetooth device name instead. The manifest
    can only match Home Assistant's effective name.
    """

    patterns: tuple[str, ...]
    bed_types: frozenset[str]
    case: Case = Case.EXACT
    anywhere: bool = False
    packet_name_only: bool = False
    manifest: bool = True
    device_name_only: bool = False
    connectable: bool | None = None
    _regex: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.packet_name_only and self.device_name_only:
            raise ValueError("a name hint can require only one name source")
        if any(char in pattern for pattern in self.patterns for char in "?["):
            raise ValueError(f"name hints use only the * wildcard: {self.patterns}")
        for glob in self.globs:
            literal = glob[:_LITERAL_PREFIX_LENGTH]
            if len(glob) <= _LITERAL_PREFIX_LENGTH or "*" in literal or "[" in literal:
                raise ValueError(
                    f"name hints need a {_LITERAL_PREFIX_LENGTH}-character literal prefix: {glob}"
                )
        # A glob ends in "*", so it matches any name that starts with a match.
        patterns = (
            self.patterns if self.case is Case.IGNORE_CASE
            else tuple(glob[:-1] for glob in self.globs)
        )
        regex = "|".join(".*".join(map(re.escape, pattern.split("*"))) for pattern in patterns)
        flags = re.DOTALL
        if self.case is Case.IGNORE_CASE:
            flags |= re.IGNORECASE | re.ASCII
        object.__setattr__(self, "_regex", re.compile(regex, flags))

    @property
    def globs(self) -> tuple[str, ...]:
        """The ``local_name`` globs, every spelling of every pattern."""
        return tuple(
            dict.fromkeys(
                spelling + "*"
                for pattern in self.patterns
                for spelling in _spellings(pattern, self.case)
            )
        )

    def matchers(self) -> tuple[Matcher, ...]:
        """The manifest matchers, leaving out the ``TOO_BROAD`` patterns."""
        if not self.manifest:
            return ()
        return tuple(
            _connectable({"local_name": glob}, self.connectable)
            for glob in dict.fromkeys(
                spelling + "*"
                for pattern in self.patterns
                if pattern.upper() not in TOO_BROAD
                for spelling in _spellings(pattern, self.case)
            )
        )

    def matches(self, advertisement: Advertisement) -> bool:
        if self.packet_name_only:
            name = advertisement.local_name
        elif self.device_name_only:
            name = advertisement.device_name
        else:
            name = advertisement.name
        return isinstance(name, str) and self.matches_name(name)

    def starts_discovery(self, advertisement: Advertisement) -> bool:
        """Whether a manifest matcher of this hint admits the effective name."""
        return any(
            fnmatchcase(advertisement.name, str(matcher["local_name"]))
            for matcher in self.matchers()
        )

    def matches_name(self, name: str) -> bool:
        found = self._regex.search(name) if self.anywhere else self._regex.match(name)
        return found is not None


type Hint = ServiceHint | ServiceDataHint | ManufacturerHint | NameHint


def services(
    *uuids: str, bed_types: Iterable[str], connectable: bool | None = None
) -> tuple[ServiceHint, ...]:
    """One hint per service UUID, all leading to the same bed types."""
    return tuple(
        ServiceHint(uuid=uuid.lower(), bed_types=_bed_types(bed_types), connectable=connectable)
        for uuid in uuids
    )


def names(
    *patterns: str,
    bed_types: Iterable[str],
    case: Case = Case.EXACT,
    anywhere: bool = False,
    packet_name_only: bool = False,
    manifest: bool = True,
    device_name_only: bool = False,
    connectable: bool | None = None,
) -> NameHint:
    """A name hint over one or more patterns that share their bed types and case."""
    return NameHint(
        patterns=patterns,
        bed_types=_bed_types(bed_types),
        case=case,
        anywhere=anywhere,
        packet_name_only=packet_name_only,
        manifest=manifest,
        device_name_only=device_name_only,
        connectable=connectable,
    )


def manufacturer(
    company_id: int, *, bed_types: Iterable[str], data_start: bytes = b""
) -> ManufacturerHint:
    """A manufacturer data hint."""
    return ManufacturerHint(
        company_id=company_id, bed_types=_bed_types(bed_types), data_start=data_start
    )


# The shared platform name as beds advertise it. Several apps read it without
# regard to case; discovery admits only these spellings.
SMARTBED: tuple[str, ...] = ("Smartbed", "SmartBed", "smartbed", "SMARTBED")
