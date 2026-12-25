# GM Control

**Status:** Not yet tested

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed)

## Known Models

- GM Control product codes, selected in setup.
- `V9RM`, `V9RM (standard)` and `V9RM (split head)` have different controls. Pick the one your app uses.
- `FWRM` and `WFRM` are desk controllers.
- MM and SXB sleep modules are separate Bluetooth devices and are added as separate beds.
- Another app's bed with a similar Bluetooth name does not use these controls.

## Apps

| Analyzed | App | Package ID |
|----------|-----|------------|
| ✅ | [GM Control](https://play.google.com/store/apps/details?id=com.desarketing.gmmotor) 4.6.6 (46600) | `com.desarketing.gmmotor` |

## Features

| Feature | Product controller | FWRM / WFRM desk | MM / SXB module |
|---------|--------------------|------------------|-----------------|
| Motor Control | The app's controls for your product, with the app's names | Up, down, reset | None |
| Position Feedback | ❌ Not shown as bed positions | **Desk height** sensor; unit, limits and state on the **Status** sensor | None |
| Memory Presets | Your product's recall and save controls; where the app saves with a long press, you get a **Save …** button | Three memory recalls; no save | None |
| Massage | Your product's controls; a countdown where the product has one; **Massage timer** select for products with several fixed timers | None | None |
| Lights | Your product's controls; the RGB and timeout controls appear once the bed reports it has them | None | None |
| Alarms | Countdown or repeating alarms, by product; appear once the bed answers a clock request | None | None |
| Anti-snore Settings | HNRN, HQRN, HSRN, HURN, M7RN, MJRN | None | ❌ |
| Sleep Monitoring | `sleep_name` request on products with sleep monitoring | None | **Live sleep data** switch; heart rate, breathing rate, in bed, snoring and body movement; on SXB also settings, day and month reports and clock |
| Paired Beds | Two addresses each keep their own product and side; one address offers the sides its product has | Separate devices | Separate devices |
| Firmware updates, cloud and bed Wi-Fi | ❌ | ❌ | ❌ |

## Protocol Details

### Product and desk GATT roles

| Service UUID | Selected write UUID |
|--------------|---------------------|
| `0000fee9-0000-1000-8000-00805f9b34fb` | `d44bc439-abfd-45a2-b575-925416129600` |
| `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` |
| `0000e0ff-3c17-d293-8e48-14fe2e4da212` | `00000002-3c17-d293-8e48-14fe2e4da212` |
| `0000fff0-0000-1000-8000-00805f9b34fb` | `0000fff2-0000-1000-8000-00805f9b34fb` |
| `0000ffe0-0000-1000-8000-00805f9b34fb` | `0000ffe2-0000-1000-8000-00805f9b34fb` |
| `0000fee9-0000-1000-8000-00805f9b34bb` | `d44bc439-abfd-45a2-b575-925416129622` |

Only the services above are searched. Each one is matched against its own write
UUID, and the first match with WRITE is kept. Notifications use the first NOTIFY
characteristic in those services; a declared notification UUID does not replace
this property selection. The last accepted service in discovery order selects
the mode, even when the write characteristic came from an earlier service.
WRITE_NO_RESPONSE alone does not satisfy WRITE admission.

### Packet Format

Most framed product controls are `6E 01 SIDE OPCODE SUM8`. `SIDE` is 0 for Left,
1 for Right and 2 for Both, subject to the selected product's choices. `SUM8` is
the sum of preceding bytes modulo 256. Special controls have their own three-byte
prefix. Short overrides, long overrides and Nordic single-byte overrides remain
separate values in the shipped catalog.

The Nordic service sends the selected one-byte opcode. Other modes send their
framed packet. This does not make product catalogs interchangeable.

### Write Mode

The selected product characteristic uses without-response writes when it also
has WRITE_NO_RESPONSE; otherwise it uses with-response writes. A frame must fit
the negotiated ATT payload (`MTU - 3`, at most 512 bytes). Failed writes abort
without retry. Product and sleep sessions share one native-write mutex within HA.

## Detection / Setup

1. Choose **GM Control app**, then the exact product code and its app side. A matching
   raw Bluetooth name supplies a suggestion; it cannot resolve a remote picker.
2. For an app remote picker or QR code, select its resulting concrete product.
   `QRRM` itself is not a final controller profile.
3. Choose **GM Control sleep module (name starts with RM-)** (MM) or **GM Control
   sleep module (name starts with HJ-)** (SXB) for an independent module. Never select a sensor mode from the bed's transport UUID.

The app's name filter is a case-sensitive substring test, with uppercase product
selection and explicit aliases afterward. HA background matchers require a
literal prefix, so background advertisements use the corresponding prefix
patterns. Manual discovery and the callback retain the substring rule. Existing
receiver matches keep priority and offer the app as an additional explicit choice.

For a single Bluetooth address, **Add Left, Right and Both controls** in
**Configure** appears only for exact products
that admit Right. If the product has Left and Right without Both, HA serializes
the two admitted sides. Separate physical receivers retain independent products,
side settings and session state.

New product entries default to **Stay connected for a while**. Product UI
flags remain local to the physical address, exact product and app side when HA
replaces a BLE controller, including when it releases the link after each command.
Changing product or restarting HA starts a fresh app view. Live capability
replies are still obtained separately for each connection.

### Home Assistant setup

Choose **GM Control app**, its exact product/configuration and the app bed side.
Standard and split-head catalogs remain distinct. Remote pickers and QR codes
require the resulting concrete product; shared services cannot select it.
Product-owned controls use their exact labels and gestures, without generic
motor-count or axis settings. FWRM/WFRM select a dedicated desk route.

**GM Control MM sleep module** and **GM Control SXB sleep module** are separate
Bluetooth entries. Each physical address owns its session, and a paired bed
retains each receiver's product and wire side. **Add Left, Right and Both
controls** for one address
requires the selected product's actual side choices. This guide
covers commands, raw state and static-only status.

## Commands

The named buttons come from the selected catalog, named the way the app names
them. The card places motor, preset, memory, massage and light buttons in their
own sections and the rest under Utility, disabled by default, with continuous
holds for sustain actions and separate buttons for finite short/long callbacks.
A preset's or memory's own long operand saves it, so that long press is its
**Save …** button. So is a tap that sends a save operand: HCRM, OMRM, VXRM, MMRM and
R2RM list it as a second control under the preset's name, and APRM, AQRM, BRRM,
C2RM, C9RM, EORN, YFRM and YGRM as their hold control. On BRRM, YFRM and YGRM
those **Save …** buttons are unavailable until **Press and hold** has been
pressed: before that, the app sends an empty command for them. FIRM and FRRM swap the two for
Reading and Deep sleep (a tap saves, a long press recalls), so their recall button
sends the long press. While **Memory** is on, a held position sends its save once,
as in the app. The app's **Motor reset** button shows its flat icon; where it sends the Flat command (`0x31`) on both links, it is the **Flat** preset, enabled in the card's presets, and a Motor reset that sends another command keeps its name. An earlier release created it as a disabled "Motor reset" button; startup enables that row unless you disabled it yourself. Another long operand is a disabled "(long press)" button; a
long press that writes only what its short press writes has no button. Empty
app slots and menu headings that send no command have none either; an empty
slot that sends one takes that command's name. A control the app lists twice
has one button. The `hold_control` action
accepts the button's `held_control` identifier and a bounded duration.

### Example: 6BRM product, framed Left

| App command | Exact bytes | Gesture |
|-------------|-------------|---------|
| Head Up | `6E 01 00 24 93` | Sustain |
| Head Down | `6E 01 00 25 94` | Sustain |
| Foot Up | `6E 01 00 26 95` | Sustain |
| Foot Down | `6E 01 00 27 96` | Sustain |
| Head and Foot Up | `6E 01 00 29 98` | Sustain |
| Head and Foot Down | `6E 01 00 2A 99` | Sustain |
| Release | `6E 01 00 6E DD` | Fresh, uncancelled cleanup |
| Stop | `6E 01 00 47 B6`, then the release | [How Stop ends a position](richmat.md#how-stop-ends-a-position) |

These values describe 6BRM only. Other exact products can override opcodes,
gestures, visibility or the material captured by a callback. Raw button labels
do not prove physical motor axes. Long-only, short/long and state-dependent
memory actions remain distinct.

### Desk commands

| Command | Exact body before SUM8 | Behavior |
|---------|------------------------|----------|
| Up / Down | `6E 01 00 01` / `6E 01 00 02` | Sustain, then `6E 01 00 6E DD` |
| Reset | `6E 95 00 00` | Sustain, then release |
| Memory 1 / 2 / 3 | `6E 01 00 04` / `6E 01 00 08` / `6E 01 00 10` | Short recall, no release; long callback sends nothing |
| Height | `6E 88 HIGH LOW` | Height in cm × 10, split by decimal 100; inch input first × 2.54 |
| Unit | `6E 91 00 UNIT` | 0 cm, 1 inch |
| Query | `6E 94 00 00` | Single request |

Desk height is checked against reported bounds, or the source defaults
60–125 cm / 23.6–49.21 inches. The decimal height bytes are not a binary uint16.

### Specialized actions

Use `adjustable_bed.gmmotor`. Service preflight validates every selected product
and the operation fields. Before sending a light or alarm action, the executing
connection waits up to five seconds for its required capability reply, including
after an idle reconnect. A missing reply rejects the action without sending its
commands.

| Operation | Exact construction / field meaning |
|-----------|------------------------------------|
| Clock ([`sync_clock`](../SERVICES.md#sync_clock)) | `6E 20 0C 08 02 01 UNIX_BE32 ZONE_HOURS SUM8`, then `6E 20 0D 08 03 01 YEAR_MINUS_1970 MONTH DAY HOUR MINUTE SECOND SUM8` |
| `alarm` | `6E 05 MINUTES_LOW 00 SUM8`, then `6E 06 MINUTES_HIGH MODE SUM8` |
| `alarm_at` | Same countdown frames; minutes to the next time the local clock shows the hour and minute |
| `alarm_cancel` | The two countdown frames with minutes/mode zero |
| `repeat_alarm` | `6E 20 0D 05 01 01 ID REPEAT HOUR MINUTE MODE STATUS SUM8`; the action sends `REPEAT` 0 and `STATUS` 1, whose other values have no established meaning |
| `repeat_delete` | `6E 20 08 05 02 01 ID SUM8` |
| `repeat_query` | `6E 20 08 05 01 00 00 SUM8` |
| `light_color` | `6E 0C FF RED SUM8`, then `6E 0D GREEN BLUE SUM8`, concatenated in one write |
| `light_timeout` | `6E 0B SECONDS_HIGH SECONDS_LOW SUM8`; 0–900 seconds, zero encodes the unlimited `FFFF` sentinel |
| `light_off` | Product material opcode `75` hex, using the current app side / single-byte mode |
| `snore_enabled` | `6E 20 09 06 01 01 00 ENABLED SUM8` |
| `snore_query` | `6E 20 08 06 01 00 00 SUM8`, then `6E 20 09 06 05 00 00 00 SUM8` |
| `snore_count` / `snore_time` | `6E 20 0A 06 05 01 SELECTOR 00 VALUE SUM8`; selector 1 count (1–30), 2 time (5–30) |
| `massage_timer` | Source choices 0–3; D9RM opcodes `8B,5F,63,61`, D1RM `5E,5F,63,61` |
| `sleep_name` | `6E 20 08 06 03 00 00 SUM8`; only when the selected profile admits BLE sleep monitoring |
| `refresh` | CheckClock `6E 08 01 01 78`, then CheckLight `6E 0A 00 01 79` (framed modes); single-byte mode sends `01` for each |

`mode` is the exact action name listed in that product's alarm catalog. Alarm
mode overrides are independent of the same visible control's ordinary opcode.
Repeat-capable products open the repeat page; other alarm products use countdowns.
Both menus require the live clock capability reply. Light settings additionally
require the selected product's light flag and the live light capability reply.

The eight-color layout admits RGB values `(255,255,0)`, `(0,255,0)`, `(0,127,255)`,
`(0,0,255)`, `(139,0,255)`, `(255,255,255)`, `(255,0,0)`, `(255,165,0)`.

## Sleep Modules

Both modules accept service `2320567c-05cf-6eb4-c341-772851827e1b` or
`0000e0ff-3c17-d293-8e48-14fe2e4da212`. MM chooses WRITE_NO_RESPONSE and NOTIFY by
properties. SXB requires WRITE UUID `00000002-3c17-d293-8e48-14fe2e4da212` and
NOTIFY UUID `00000003-3c17-d293-8e48-14fe2e4da212`. WRITE wins a dual-property
characteristic, and candidate roles can carry across accepted services.

The 14-byte header is `00 ID TOTAL SEQUENCE (PAYLOAD_LEN+7) 00 00 11 03 43 55 44
LEN_LOW LEN_HIGH`, with native byte masking, followed by compact UTF-8 JSON.
[`codec/sleep_envelope.py`](../../custom_components/adjustable_bed/codec/sleep_envelope.py)
builds it, as it does for the Casper Base, Hush Base and Good Vibe Sleep sensors.
There is no packet checksum. IDs run 1–254. Each queued frame waits 100 ms and
is written in sequential `MTU - 3` chunks without a delay between chunks.

| Action | MM JSON command | SXB JSON command |
|--------|-----------------|------------------|
| `sensor_time` | `s_time`, `{ts,tz}` | `s_time`, `{ts,utc}` (whole hours) |
| `sensor_query_part` | `s_part` with null value, the source query-name quirk | `q_part` with null value |
| `sensor_part` | `s_part`, value 1 or 2 | `s_part`, value 11, 12 or 13; skips a choice already reported |
| `sensor_live` | `q_realtime`, `{type:0,time:1}` every 2 seconds | Same command and cadence |
| `sensor_report` | `q_report`, `{part,type,y,m,d}` | Same initial request |
| Transfer follow-up | `q_report` retains report parameters and adds `allow:1` | `q_report`, `{allow:1}` |
| `sensor_sensitivity` | Unavailable | `q_sens`, null value; no inferred setter |
| `sensor_stop` | Local polling / receive cancellation, no wire STOP | Same |

`value` supplies the device part setting. `part` takes the report side, `left`
or `right` (sent as 1 or 2); `report_type` takes `day` or `month` (sent as 1 or
2). `report_date` defaults to HA's local
date. `sensor_live` uses `enabled` to start or stop polling. Clock synchronization
uses HA's configured timezone. SXB time replies publish in source order and
follow up with `q_time`, then `q_part`. MM's compiled `q_time` selector consumes
an ID and sends no bytes.

An unexpected BLE drop schedules coordinator recovery. Active live monitoring
resumes once on the replacement controller. `sensor_stop`, intentional
disconnect, unload and canceled startup clear that intent, so a later explicit
connection does not restart polling. Timers, receive buffers and queued callbacks
belong to their original connection and are invalidated when it ends.
Cleanup after a recoverable startup failure keeps the monitoring request for
the coordinator's next connection attempt.

## Position Feedback / Notifications

- A desk's **Desk height** sensor is the height the app's desk page shows, in
  cm; Home Assistant shows it in the unit you choose for the sensor. A 7-byte
  height report (`90` at byte 1) carries the unit and one value. A 16-byte
  report, or an extended category `0F` report, carries both readings and the
  unit selects one: the cm reading, or for a desk in inches the inch reading,
  which is multiplied by 2.54 as the page does to place its ruler.
- The disabled-by-default **Status** sensor exposes parsed event values, raw indexed motor and
  desk reports, alarm records and the selected catalog's local UI state.
- The sleep-module state sensor exposes raw stream DTOs, clock state, separate
  live-side values and decoded day/month reports. These have no validated
  physiological accuracy or medical interpretation.
- P1 `20`/`21` outer frames use their length byte and SUM8. `40` framing retains
  its BE16 length and CRC16/XMODEM even though firmware payloads are excluded.
- Legacy frames split at the next `6E` or the end of the current notification;
  no extra legacy checksum or invented fixed length is imposed.
- Sleep ordinary replies use the source low length byte; SXB report transfer
  strips 14 bytes from each notification. SXB dispatch retains whole-text
  substring precedence. Compressed reports use gzip and Latin1 code points,
  including the distinct old/new SXB day layouts and normal-mode cache keys.
- SXB live display uses five-second windows. A valid side reply marks its window
  as seen; an empty window clears that side's displayed values and online flag.
  MM does not inherit this display timer.

## Command Timing

- Product write cadence: at least 100 ms between writes.
- Sustain: first command at 100 ms, then 100 ms ticks; release uses a fresh cancel
  event. A release before the first tick sends nothing.
- Long gestures: 3 seconds; the selected callback determines whether any release
  exists. Ending a long action does not invent an extra release frame.
- Initial menu queries: 300 ms steps; partial P1 remainder expires after 500 ms.
- SDK write timeout: 15 seconds. Failed writes are not retried.

## Notes

HA safely drops malformed notifications that make the app's extractor loop
without progress. It also guarantees callback cleanup after required-field
failures, limits sleep report memory/decompression to 8 MiB and cancels stale
session follow-ups on stop/disconnect. These are explicit HA safety behaviors;
raw diagnostic observer faults are isolated so parsing can continue.

### Analysis provenance

Based on GM Control 4.6.6 (code 46600).
