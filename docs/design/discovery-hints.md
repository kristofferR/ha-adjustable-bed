# Bluetooth discovery hints

Home Assistant starts a discovery flow only for advertisements that match the
manifest's `bluetooth` list. Detection then decides which bed it is. Both steps
read the same declared hints ([#780](https://github.com/kristofferR/ha-adjustable-bed/issues/780)).

## Declaring hints

Each family owns `custom_components/adjustable_bed/discovery_hints/<family>.py`
and declares `HINTS`, built with the helpers in `_hints.py`:

- `services(uuid, ..., bed_types=...)`: advertised service UUIDs.
- `manufacturer(company_id, data_start=..., bed_types=...)`: a manufacturer
  record, optionally with a payload prefix.
- `ServiceDataHint(uuid=..., bed_types=...)`: a service data record, for an app
  that scans for one. Home Assistant matches only its UUID, so detection must read
  the record, and discovery offers nothing but the hint's own bed types when no
  other matcher admitted the device.
- `names(pattern, ..., bed_types=..., case=...)`: local names. A pattern is a
  glob without its trailing `*`, with a literal first three characters as Home
  Assistant requires. The gate is case-sensitive, so `case` lists the
  spellings it needs: `EXACT` or `FOLD` (as declared and lowercase).
  `IGNORE_CASE` is for an app's explicit case-insensitive prefix rule.
  It uses up to eight literal spellings of the first three characters
  and case pairs for the rest of the prefix.
  `anywhere=True` records that detection also accepts the
  pattern after the start of the name, which the gate cannot express.

`bed_types` names the bed types a hint can lead to. Take hints from the app's
scan filter or a catalog where one exists. The GM Control hints read
`SCAN_KEYWORDS` in `beds/gmmotor/catalog.py`, which `tools/generate_gmmotor_catalog.py`
writes, so a regenerated catalog leaves no stale matcher.

`_hints.TOO_BROAD` lists app scan prefixes that common non-bed devices also
advertise (`TEST`, `SLEEP`, `1320`, `1520`). They stay in the hints, so
detection still reads them, but get no matcher: they never start discovery on
their own, and their apps stay selectable by hand.

Aireloom Adapt uses a masked service with a device-specific suffix. Its hint
checks the complete 128-bit list after the first advertising record, or the
normalized UUID when the adapter omits raw data. It offers the app in the
device picker. The manifest only accepts exact service UUIDs, so this hint
contributes no automatic matcher.

`_excluded.py` holds the shared service UUIDs and the name fragments of
non-bed devices that advertise them. Detection rejects such a name only when
nothing but those UUIDs and standard Bluetooth services (Battery, Device
Information, Heart Rate, HID and the other assigned `0x18xx` services) is
advertised.

## The manifest

`scripts/generate_bluetooth_matchers.py` writes the manifest's `bluetooth` list
from the hints: service UUIDs, service data UUIDs, manufacturer records, then
names, sorted.
Families may declare the same signal, but must agree on `connectable`. A name a
shorter declared prefix already admits gets no matcher of its own. Four-character
names with the same three literal index characters and the same connection
requirement share a glob for the fourth character. For example, `ABCR*` and
`ABCS*` become `ABC[RS]*`. Model digits after the index can also share a glob
when the prefix, suffix and connection requirement agree. For example,
`MDL-2[mM]*` and `MDL-3[mM]*` become `MDL-[23][mM]*`.
Detection still uses the individual family hints. CI runs
the script with `--check`, and `tests/test_bluetooth_matchers.py` checks that:

- the manifest holds exactly the hints' matchers, less the covered prefixes;
- every matcher maps to a declared hint;
- Home Assistant's own matcher admits every hint's signal, and detection's
  first pass sees it;
- every hint names known bed types, and name spellings only vary case.

Never edit the list by hand. Change a hint and regenerate.

## Detection's first pass

`first_pass(service_info)` returns the hints an advertisement matched, with
Home Assistant's matching rules. Detection reads it for the app candidate
passes (GM Control, its sleep sessions, HJBed, the AdjustableM5X4 Star scan,
the FurniMove gateway and the Casper Base sleep sensors). The Casper names run
after a bed's own service and the non-bed exclusions, and where another sleep
module shares the name they are one candidate among several. Refinement from
names, GATT, model or device info stays in `detection.py`, because it is
ordered and often needs more than one signal.

Several detection name rules are wider than the gate: they ignore case, accept
a pattern inside the name, or have no matcher at all. Such a bed is discovered
only when it also advertises a matched service UUID or manufacturer record.
The Good Vibe Sleep scan filter and the eShine `Smartbed` name rule are such
rules: as hints they would add matchers the manifest has never had.
Changing what is discovered needs evidence and its own change.

## A new bed

Discovery and the device list use `detect_new_bed()`. When nothing but shared
services (and standard Bluetooth services) led to a bed type, with no declared
name or manufacturer hint matched and no `name:` signal from a detection name
rule, a device without a name is not offered, and one with a name is offered
as uncertain: the flow then says it may not be a bed.
Reviews of a configured bed's route use `detect_bed_type_detailed()`, without
that rule. A new bed is saved under the current route, never a compatibility
ID such as `dewertokin`; entries that already have one keep it.

Auto Pilot 2.0 uses the case-sensitive name prefixes `WTC-`, `BCG`, `RZT-`
and `IoT-`. They offer the app at low confidence. Only the exact trimmed
model or the explicit IoT-Mattress alias seeds the model picker. Shared
mattress services alone do not select this app.

ZLEEP AI scans for service data under `FEC5` and takes the product from the
program number in it. The UUID belongs to a chip maker, so only the app's own
program numbers count. SLEEPONE AI and SE SLEEP have the same products and
numbers, and Luna reads the product ID in the same record, so a new device with a
known number is offered all of them. SLEEPONE AI / SE SLEEP is left out when the
device also sends manufacturer data, because those apps then do not find it. A bed already set up
is reviewed as before.
