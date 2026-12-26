# Sleepy's Elite (MFRM)

**Status:** Partly tested (BOX25 STAR receivers work; BOX15, BOX24 and the Sleepy's Elite app profile need testing)

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed) and [SethCalkins](https://github.com/SethCalkins) (BOX25 Star, ported from [ha-dewertokin-bed](https://github.com/sethcalkins/ha-dewertokin-bed))

**Testing:** BOX25 STAR receivers in [#413](https://github.com/kristofferR/ha-adjustable-bed/issues/413), [#617](https://github.com/kristofferR/ha-adjustable-bed/issues/617) and [#702](https://github.com/kristofferR/ha-adjustable-bed/issues/702).

## Known Models

- MFRM Sleepy's Elite adjustable beds
- Mattress Firm adjustable beds using the Sleepy's Elite app
- DewertOkin BOX25 Star controller beds (BLE name: `Star*`)

## Apps

| Analyzed | App | Package ID |
|----------|-----|------------|
| ✅ | [MFRM Sleepy's Elite](https://play.google.com/store/apps/details?id=com.okin.bedding.sleepy) | `com.okin.bedding.sleepy` |
| ✅ | Adjustable Comfort M1X12 | `com.starcode.adjustablem1x12` |
| ✅ | AdjustableM5X4 / AdjustableM5X5 | `com.starcode.abm5_4` / `com.starcode.abm5_5` |
| ✅ | MFRM Luxe / Ultra | `com.okin.bedding.luxe` / `com.okin.bedding.ultra` |

## Protocol Variants

The Sleepy's Elite app supports multiple control box types. This integration implements three BLE protocols:

`SLEEPSTAR` is not one of these variants. It is the SleepSpa S9000AI CB37
sleep-monitor protocol, which tunnels StarCode inside an additional envelope.
Use the separate [SleepSpa S9000AI protocol](sleepstar.md) for that device name.

| Variant | Packet Size | Checksum | Lumbar | Neck | Lights | Massage | Positions | Service UUID |
|---------|-------------|----------|--------|------|--------|---------|-----------|--------------|
| BOX15 | 9 bytes | Yes | ✅ | ❌ | ❌ | ❌ | ❌ | FFE5 |
| BOX24 | 7 bytes | No | ❌ | ❌ | ❌ | ❌ | ❌ | 62741523 (OKIN 64-bit) |
| BOX25 (StarCode or legacy) | 2-20 bytes | No | ✅ | ✅ | ✅ | ✅ | ✅ | 6e400001 (Nordic UART) |

BOX15 sends the nine-byte E6 frame of the [Keeson codec](keeson.md#controller-profiles).

### Explicit Sleepy's Elite app profile

Answer **MFRM Sleepy's Elite app** in the [setup question](#home-assistant-setup)
when the bed is operated with the `com.okin.bedding.sleepy` app. This is a separate, app-findable profile. It is
never inferred from a shared BLE service or transport, and it does not replace
the existing BOX15, BOX24, or BOX25 integrations above. For a paired bed, choose
the selector independently for each physical receiver.

The app never shows the control box. It picks it from the Bluetooth name, and
setup suggests the same one: names starting with `Star` are `BOX25`, which
becomes `BOX25_STAR` when the bed names its maker as `star`, names starting with
`BLE` are `BOX1220`, and all others are `BOX3633`. The other boxes exist in the
app's code, but no name leads to them in 1.1.5. The base an owner chooses in the
app, SS350 or SS650, makes no difference to what it sends.

The selector list follows the app's code: `none`, `BOX15`, `BOX24`, `BOX1220`,
`BOX1221`, `BOX2422`, `BOX2442`, `BOX3633`, `BOX25`, and `BOX25_STAR`.
Selectors control the app's exact GATT route and packet builders. Setup writes
`5A 0B 00 A5` with response before enabling the selected notification target;
an initial setup-write error triggers one retry of the same frame. Once the
notification channel is ready, this profile checks Device Information and
best-effort reads manufacturer name `2A29`, followed by software revision
`2A28`. These optional metadata reads do not gate readiness. A disconnect ends
the sequence, so a prior session cannot store metadata from a stale response.
Other Sleepy's profiles keep their existing generic `2A29`/`2A24` behavior.

| Selector | Write characteristic | Notification characteristic | App-only additions |
|----------|----------------------|-----------------------------|--------------------|
| `none`, `BOX24`, `BOX1221`, `BOX2422`, `BOX2442` | Nordic UART `6E400002` | Nordic UART `6E400003` | Position target sliders, [massage and lights](#massage-and-lights-on-the-other-control-boxes) and raw app state where the app uses them |
| `BOX15` | `FFE9` in `FFE5` | `FFE4` in `FFE0` | Position target sliders, [massage and lights](#massage-and-lights-on-the-other-control-boxes) and raw app state where the app uses them |
| `BOX1220` | `1001` in `1000` | `1002` in `1000` | Position target sliders, [massage and lights](#massage-and-lights-on-the-other-control-boxes) and raw app state where the app uses them |
| `BOX3633` | `62741525` in `62741523` | `62741625` in `62741523` | [Massage and lights](#massage-and-lights-on-the-other-control-boxes); the position slider the app shows only after a screen race is left out |
| `BOX25`, `BOX25_STAR` | Nordic UART `6E400002` | Nordic UART `6E400003` | Position sliders that show the reported position, and the app's light, massage, timer-code, and voice actions |

Each selector's frames come from the [Okin N-frame](okin-nframe.md#wire-codec),
[Okin 5A](okin-5a.md#starcode-frames) or [Keeson](keeson.md#controller-profiles)
codec, except BOX1220's `A5 5A` frames, which no codec builds.

Held movement and held app actions accept a
[renewable hold](../SERVICES.md#renewable-holds): the app's 100 ms refresh
continues until the lease runs out, then the selector STOP follows.

The profile exposes head, feet, lumbar, and selector-supported neck
movement, the app's preset and memory actions, position refresh, and eligible
light/massage actions. The app's position axes `0`, `1` and `2` belong to its
head, foot and lumbar controllers, over the logical `0..100` range on nine of
the app's selectors. `BOX25` and `BOX25_STAR` report those positions, so there
they are head, feet and lumbar [position sliders](#app-position-feedback) that
show the reported percentage. The seven other selectors report no position, so
there they are head, foot and lumbar target numbers that show the last target
sent.
Unlabelled app state fields stay in diagnostics. The app's voice shortcuts
(stop, one-step brightness and position targets `0` and `100`) repeat existing
controls and are not separate entities; see [Stop](#stop). Stable BOX3633
continues to expose its direction controls before target-event creation; its
conditional navigation-race target slider remains excluded.

The accepted position input domain is axes `0`, `1`, and `2` with slider
targets truncated to integer `0..100`; the app's tagged `0xc8` argument is
integer `100`, not `200`.
The app's 25-position layouts commit the requested target once at drag end or
active cancellation, with no appended STOP. Its seven 36-position selectors
commit the changed target, send STOP at interaction end, then recentre the
slider at `50` through the same handler, which drops a change within 500 ms of
the last one it accepted. A Home Assistant number is one commit, so it sends
the target and then STOP, and never the midpoint. The app's private StoppedState delta thresholds (3/3/5),
running-axis queue and deduplication, same-axis reset `(7, 0)`, event-4
queue-clear without reset, STOP, or transition, and event-5 completion/replay
are source facts; the final duplicate target event is ignored. Event
consumption reads the manager's then-current selector.
HA commits do not create that private gesture queue; they run as finite
per-controller commands through the integration's command lane using the
physical side's explicit selector.

#### App position feedback

| | `BOX25`, `BOX25_STAR` | Other control boxes |
|---|---|---|
| Position reports | Head, foot and lumbar, 0-100% | None |
| Entities | Head, feet and lumbar position sliders; each cover shows its position | Head, foot and lumbar target numbers |
| `set_position` action | Head, feet and lumbar | Refused |
| Position request | The app's `queryPosition` frame | Never sent, except by the refresh button |
| After a target | One frame, then the move is followed | Target, then STOP |

- The reports are the `A5 0D` frames of [Notification Parsing](#notification-parsing):
  bytes 4, 6 and 8, each limited to 100. The app's head, foot and lumbar
  controllers compare their targets with exactly these three values.
- The request is `00 D0` on `BOX25` and `5A B0 00 A5` on `BOX25_STAR`. It is
  sent after connecting, before a slider commit and once a followed move has
  gone quiet, not while reports keep arriving.
- A slider is the target number's own entity: it keeps its entity ID and
  settings, and now shows the reported position instead of the last target. The
  head, foot and lumbar position sensors stay and show the same value.
- A slider commit and the preset and memory buttons are followed: the command
  stays running until the reported positions have been unchanged for 2 seconds;
  it then asks once, and an answer that changes nothing ends the move. Stop, a
  newer command or a lost link end it at once.
  Held gestures, saves, lights and massage are not followed.
- A new bed still hands the connection back after each command (connection mode
  `release`); the sliders and covers keep the last reported position.

On `BOX25` and `BOX25_STAR`, lights and massage follow the app's actual callers.
The brightness number spans `0..6`: positive values send one brightness
frame, while zero uses the separate light-off route. The controller brightness
setter still supports the distinct source value-zero brightness frame. Slider
and palette changes require the light to be on. Either the bed's report sets
that state, through a nonzero color code, or Home Assistant's own light On or
Off does, including the slider's zero, until the bed reports again: Home
Assistant does not always receive a report after its own command (#1808).
Brightness can be zero while the light remains enabled. The **Under-bed
lights** entity shows this state, which outlasts the connection.
HA commits require the active BLE
controller session but do not reproduce the app's UI-only debounce or local
preview. Combined massage intensity spans `0..7` and maps to builder value
`0` or `2..8`. The **Massage timer** select offers 10, 20 and 30 minutes
(timer codes `1`, `2` and `3`) and no off. Intensity and timer commits require
a positive reported massage intensity, independent of the light and remaining
time. After Massage on and the three mode buttons Home Assistant asks for that
report 300 ms later, as the app does after its mode buttons. Timer selection also skips the already-selected code. The source sends
brightness after slider end/active cancellation, timer choices on button up/cancel, and
intensity on slider end/active cancellation or button up/cancel; its intensity
down callback is inert. HA numbers/selects are single commits, each sending
one frame with no implicit STOP. The color select offers the app's seven swatches (white, red, orange,
yellow, green, blue, purple), sent as codes `1..7`.
Palette/cycle up and cancel are speak-mode callers: each commit attempts one
frame, starts no repeat timer, and sends no STOP. The app's event-4 interrupt
clears only its pending position-event queue before massage time/intensity
writes; the HA adapter has no retained app gesture queue and does not invent a
reset or STOP for those commits. Selector-specific button repeats use the
app's 100 ms refresh and STOP release paths. The card honors each direction's
declared 100 ms start and release delays. Native Home Assistant button and
cover actions use a bounded 300 ms adapter window with the same refresh and
release behavior. Voice position calls are one-shot.
Motion-sensor refresh ends after five seconds by cancelling its repeat; this
path sends no fabricated STOP frame. The app's
`setAlarm` and `queryAlarm` routes have no control in the app UI and are not
exposed. BOX15's two empty writer calls stay exact empty-value writes. The
`massageMode` one has no control; the massage level below 3 sends the
`meanwhileStrengthReduce` one as a zero-length write, which some Bluetooth
transports refuse. No payload bytes are inferred for either.


Raw RX state is parsed atomically: malformed or bounds-faulting packets, and
callbacks without a current BLE notification session, leave the prior state
unchanged. Unknown fields are surfaced with neutral raw
field names instead of guessed physical labels. The protocol follows the app;
physical behavior has not been verified on a bed.

#### Massage and lights on the other control boxes

For every control box but `BOX25` and `BOX25_STAR`, the app shows its own
massage and light screens (`MassageView36` and `LightView36`), and they send
the same sequence on each box, from that box's own rows. The control box
reports neither, so the app keeps massage and light state itself, and so does
Home Assistant: every control shows what it last sent. Each frame is written
once, with the app's pauses between frames.

| Control | Home Assistant | Frames and timing |
|---|---|---|
| Massage on | **Massage** switch on | `massageMode1` once; massage runs Steady at level 3 |
| Massage off | **Massage** switch off, **Massage off** | `massageOff` once |
| Mode (Steady, Pulse, Wave) | **Massage mode** select | `massageOff`; 300 ms later `massageMode1`, `2` or `3`; 600 ms after `massageOff`, the level steps below. A running massage keeps its level, one that is off starts at level 3, and the running mode does nothing |
| Level 0-7 | **Massage intensity** | The mode change above with the running mode, or Steady when massage is off. Each level above 3 is one `meanwhileStrengthAdd` and each below 3 one `meanwhileStrengthReduce`, each followed by STOP, 200 ms apart. Level 0 ends with `massageOff` instead |
| Light on | **Under-bed lights** on | `underbedLighting` once, STOP 200 ms later. The button toggles, so nothing is sent while the light was last sent on |
| Light off | **Under-bed lights** off | `underbedLighting` every 100 ms for 3 seconds, then STOP |
| Brightness 0-5 | **Light level** | Five `lightReduce` steps to the lowest brightness, then one `lightAdd` per level, each followed by STOP, 200 ms apart |

Every box sends `massageOff` `05 02 02 00 00 00 00` and `massageMode1`-`3`
`08 02 00 00 00 00 00 08|10|20 00 00`. The other rows depend on the box:

| Box | `meanwhileStrengthAdd` | `meanwhileStrengthReduce` | `underbedLighting` | `lightAdd` | `lightReduce` | STOP |
|---|---|---|---|---|---|---|
| `none`, `BOX24`, `BOX1221`, `BOX2422`, `BOX2442` | `05 02 00 00 0C 00 00` | `05 02 01 80 00 00 00` | `08 02 00 02 00 00 00 00 00 00` | `05 02 20 00 00 00 00` | `05 02 00 40 00 00 00` | `05 02 00 00 00 00 00` |
| `BOX15` | `E6 FE 16 00 00 00 0C 00 F9` | empty | `E6 FE 16 00 00 02 00 00 03` | `05 02 20 00 00 00 00` | `05 02 00 40 00 00 00` | `E6 FE 16 00 00 00 00 00 05` |
| `BOX1220` | `05 02 00 00 0C 00 00` | `05 02 01 80 00 00 00` | `A5 5A 5F 00 00 20 80` | `05 02 20 00 00 00 00` | `05 02 00 40 00 00 00` | `A5 5A DF 00 00 20 00` |
| `BOX3633` | `05 02 00 00 0C 00 00` | `05 02 01 80 00 00 00` | `05 02 00 02 00 00 00` | `08 02 20 00 00 00 00 00 00 00` | `08 02 00 40 00 00 00 00 00 00` | `05 02 00 00 00 00 00` |

`BOX15`'s level step down is the empty frame the app writes, so below level 3
only its STOPs change anything on the wire. Stop ends a sequence early and
still sends STOP after a step it cut off. The app's light colour swatches on
these screens send nothing, and they have no massage timer.

## Home Assistant setup

The bed-type list has one **MFRM Sleepy's Elite app, BOX15, BOX24 and BOX25
control boxes · Sleepy's Elite** row, and the brand list's **Sleepy's Elite: MFRM
Sleepy's Elite app, BOX15, BOX24 and BOX25 control boxes** row opens the same
question. The BOX15, BOX24 and BOX25 routes are answers of that question, not
rows of their own. Setup asks which app or receiver runs the bed:

| Answer | Route |
|---|---|
| MFRM Sleepy's Elite app | The [explicit app profile](#explicit-sleepys-elite-app-profile), then the control box, suggested from the Bluetooth name |
| No app: control box labelled BOX25 | [BOX25](#box25-protocol-nordic-uart) on the Nordic UART service, then the motor count, massage, whether to read positions and, under **Advanced**, the packet dialect (Auto reads Device Information) |
| No app: control box labelled BOX24 | [BOX24](#box24-protocol-7-byte-packets) on the OKIN 64-bit service, then the motor count |
| No app: control box labelled BOX15 | [BOX15](#box15-protocol-9-byte-packets-with-checksum) on the FFE5 service, then the motor count |
| An app the profile review suggests | That app's own setup, for example [Adjustable bed (Lumbar)](okin-nframe.md#adjustable-bed-lumbar) on a BOX25 receiver |
| Keep the detected or saved controls | The detected route and its questions |

Choose a receiver by the Bluetooth service the bed advertises. A `Star` name or
a lumbar motor does not identify the receiver: other apps use `Star` names, and
both BOX15 and BOX25 have lumbar. The question has nothing to keep when you
chose the row yourself, because no route was detected.

For an existing bed, open the entry's three-dot menu and **Reconfigure** (see
[Changing the app or layout](../CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed));
**Keep the detected or saved controls** leaves the entry as it is. A change first checks the link: the app's
control box needs its setup and response characteristics, and each receiver
route needs the one characteristic it writes. A review then lists the added and
removed controls before **Apply this change** saves it. **Configure** keeps
routine settings, such as the motor count or massage; the app, control box and
dialect change only through **Reconfigure**. Every saved bed type and control
box keeps working.

## Features

| Feature | BOX15 | BOX24 | BOX25 Star |
|---------|-------|-------|------------|
| Motor Control | ✅ | ✅ | ✅ |
| Lumbar Motor | ✅ | ❌ | ✅ |
| Neck Tilt Motor | ❌ | ❌ | ✅ |
| Position Feedback | ❌ | ❌ | ✅ (0-100%) |
| Direct Position Control | ❌ | ❌ | ✅ (protocol: head/feet/lumbar) |
| Memory Presets | ❌ | ❌ | ✅ (2 slots) |
| Memory Programming | ❌ | ❌ | ✅ |
| Flat Preset | ✅ | ✅ | ✅ |
| Zero-G Preset | ✅ | ✅ | ✅ |
| Anti-Snore Preset | ❌ | ❌ | ✅ |
| Lounge Preset | ❌ | ❌ | ✅ |
| Under-Bed Lights | ❌ | ❌ | ✅ (RGB color, on/off and level 0-6; legacy CB25: on/off and level) |
| Massage | ❌ | ❌ | ✅ (toggle/off, 3 wave modes, timer) |
| Massage Intensity | ❌ | ❌ | ✅ (head/foot steps and combined level 0-7) |
| Hold until release | ❌ | ❌ | ✅ (both dialects; renewable `timed_move`) |

The [Sleepy's Elite app profile](#app-position-feedback) has the BOX25 column's
position feedback and direct position control on its `BOX25` and `BOX25_STAR`
control boxes. Its other control boxes report no position.

## Protocol Details

### BOX15 Protocol (9-byte packets with checksum)

**Service UUID:** `0000FFE5-0000-1000-8000-00805F9B34FB`

**Write Characteristic:** `0000FFE9-0000-1000-8000-00805F9B34FB`

The nine-byte E6 frame: `E6 FE 16`, four key bytes, `00`, then the
[checksum](#checksum-calculation-box15-only). The key bytes `10` and `20` are this
box's head tilt, which this receiver has no control for; the
[app profile](#explicit-sleepys-elite-app-profile) does.

### BOX24 Protocol (7-byte packets)

**Service UUID:** `62741523-52F9-8864-B1AB-3B3A8D65950B` (OKIN 64-bit)

**Write Characteristic:** `62741525-52F9-8864-B1AB-3B3A8D65950B`

The seven-byte [Okin N-frame](okin-nframe.md#wire-codec): `05 02`, four key bytes,
`00`. On this service the app sends the same frames to its `BOX3633`. The bed
reports on `62741625`.

### BOX15 and BOX24 Commands

| Control | BOX15 | BOX24 |
|---------|-------|-------|
| Stop | `E6 FE 16 00 00 00 00 00 05` | `05 02 00 00 00 00 00` |
| Head up | `E6 FE 16 01 00 00 00 00 04` | `05 02 00 00 00 01 00` |
| Head down | `E6 FE 16 02 00 00 00 00 03` | `05 02 00 00 00 02 00` |
| Feet up | `E6 FE 16 04 00 00 00 00 01` | `05 02 00 00 00 04 00` |
| Feet down | `E6 FE 16 08 00 00 00 00 FD` | `05 02 00 00 00 08 00` |
| Lumbar up | `E6 FE 16 40 00 00 00 00 C5` | ❌ |
| Lumbar down | `E6 FE 16 80 00 00 00 00 85` | ❌ |
| Flat | `E6 FE 16 00 00 00 08 00 FD` | `05 02 08 00 00 00 00` |
| Zero gravity | `E6 FE 16 00 10 00 00 00 F5` | `05 02 00 00 10 00 00` |

### BOX25 Protocol (Nordic UART)

**Service UUID:** `6E400001-B5A3-F393-E0A9-E50E24DCCA9E` (Nordic UART)

**Write Characteristic (TX):** `6E400002-B5A3-F393-E0A9-E50E24DCCA9E`

**Notify Characteristic (RX):** `6E400003-B5A3-F393-E0A9-E50E24DCCA9E`

**BLE Device Name:** Starts with `Star25` (e.g., `Star252201154718`)

**Integration motor surface:** `head`, `feet`, `lumbar`, `tilt`

**Integration direct-position surface:** `head`, `feet`, and `lumbar`, exposed both as number sliders and through the `set_position` service. Neck tilt does not currently have a protocol-backed position zone.

The Sleepy's app first classifies `Star25...` as BOX25, reads manufacturer name
characteristic `2A29`, then promotes it to `BOX25_STAR` only when the decoded
text starts with `star`. The M1X12/M5X5 implementations corroborate the same
runtime split using a case-insensitive `contains("star")` test. Fixed F23 and
kneading product identifiers (`STAR254203/4205/4255/4256/4257`,
`STAR255401/5402/5403`) are StarCode-only.

`BOX25_STAR` uses StarCode, built by the
[Okin 5A codec](okin-5a.md#starcode-frames), for every motor, preset, light, and
massage action:

```text
5A 01 03 10 [category] [command] A5
```

Normal commands are written to Nordic UART without response. The integration
sends the app's `5A 0B 00 A5` wake frame once **with response**, before enabling
RX notifications, exactly matching the Sleepy's app session. There is no
application-level delay after wake. The legacy
`00 D0` / `00 B0` subsystem initializers and `05 02`, `08 02`, and `04 E0`
command families do not apply to `BOX25_STAR`.

#### Motor Commands (category `0x30`)

| Command | Action |
|---------|--------|
| `0x00` | Head up |
| `0x01` | Head down |
| `0x02` | Foot up |
| `0x03` | Foot down |
| `0x06` | Lumbar up |
| `0x07` | Lumbar down |
| `0x0A` | Neck tilt up |
| `0x0B` | Neck tilt down |
| `0x0F` | Stop |

#### Preset and Memory Recall Commands (StarCode, 7 bytes)

The Adjustable Comfort M1X12 app uses StarCode framing for presets:

```text
5A 01 03 10 30 [command] A5
```

| Preset | Command |
|--------|---------|
| Flat | 0x10 |
| Zero Gravity | 0x13 |
| Anti-Snore | 0x16 |
| Lounge/Reading | 0x17 |
| Memory 1 | 0x1A |
| Memory 2 | 0x1B |

Each preset frame is sent three times at 100 ms intervals, followed 100 ms
later by the StarCode commit frame `5A 01 03 10 30 0F A5`. Without that final
frame the bed remains armed until STOP or BLE disconnect (issue #372).

Saving Memory 1/2 uses command `0x94`/`0x95`, respectively. The app models this
as a long press: it repeats the save frame 110 times at 100 ms intervals and
does not append the preset commit frame.

#### Position Commands

```text
5A F0 03 [zone] [position 0-100] 00 A5
```

Zones are `0x00` for head, `0x01` for foot, and `0x02` for lumbar. The status
query is `5A B0 00 A5`.

#### Lighting Commands (category `0x30`)

| Command | Action |
|---------|--------|
| `0x71` | Toggle under-bed light |
| `0x73` | Turn under-bed light on |
| `0x74` | Turn under-bed light off |

Direct brightness uses `5A E0 04 00 [level 1-6] 00 00 A5`. The app's slider sends
the light-off command (`0x74`) at zero, and so does the light level number.

Arbitrary color uses `5A E0 04 02 [R] [G] [B] A5`, for example
`5A E0 04 02 00 FF FF A5` for cyan. These observations come from a reporter's
hardware tests on a Sleepy's Elite (#557), not from the Sleepy's app, which only
offers preset colors:

- The ON frame (`0x73`) resets the LEDs to white. On that reporter's base an
  RGB frame also lights the LEDs from OFF, but a split Sleepy's Elite with two
  STAR `252201` controllers (hardware 22, software 103) ignores RGB and
  brightness frames while the LEDs are off (#702). The integration therefore
  always sends ON first, then the selected color, then the last selected level
  1-6. Bases that reset to white on ON show a brief white flash.
- Brightness frames keep the current color.
- Levels above 6 (`07` through `FF`) had no effect on the hardware.
- The RGB light entity maps Home Assistant brightness onto levels 1-6. The light
  level number entity covers 0-6, where 0 turns the light off.
- RX notifications appear to carry the current RGB value and brightness. The
  reported fragments (`... 18 11 00 FF FF ...` at level 1, `... 68 11 00 FF FF ...`
  at level 6) lack a frame header and offsets, so the integration does not parse
  them. Light state stays assumed.

The legacy CB25 dialect has no color frame. Its extended frame carries
only two values, so legacy beds keep the on/off light. With the auto variant, a
later connection that resolves the other dialect reloads the entities once the
link is released.

#### Massage Commands

| Category | Command | Action |
|----------|---------|--------|
| `0x30` | `0x52` / `0x53` / `0x54` | Massage modes 1-3 |
| `0x30` | `0x5A` | Toggle massage on/off |
| `0x30` | `0x6F` | Massage off |
| `0x30` | `0x60` / `0x61` | Head strength up/down |
| `0x30` | `0x62` / `0x63` | Foot strength up/down |
| `0x40` | `0x60` / `0x61` | Overall strength up/down |

The direct combined-intensity slider is normalized as 0-7 in the app. Zero is
encoded as zero; positive levels are encoded as 2-8:

```text
5A E0 04 06 [encoded] [encoded] 00 A5
```

The 10/20/30 minute timer maps to values 1/2/3. The app has no timer off; its
Massage off control stops massage:

```text
5A E0 04 07 [1-3] 00 00 A5
```

#### Legacy CB25 Runtime Dialect

When `2A29` is missing, unreadable, empty, or does not contain `star`, Auto mode
uses the legacy packet builders from the same BOX25 class in the app.
They are Okin N-frames; the generated key table is in the
[Sleepy's legacy CB25 profile](okin-nframe.md#sleepys-legacy-cb25):

```text
normal:   05 02 [32-bit key, big-endian] 00
extended: 04 E0 [subcommand] [value] [value 2] 00
position: 03 F0 [zone] [position] 00
query:    00 B0 (massage/light), 00 D0 (motor position)
```

The app builds both queries. The integration sends only `00 D0`: it translates
the StarCode status query `5A B0 00 A5`, which serves both purposes, to the
legacy position query, and never sends `00 B0`.

Movement keys are `1/2` head, `4/8` foot, `10/20` lumbar, `40/80` neck,
and zero for STOP. Preset keys are `08000000` flat, `00004000` TV,
`00001000` zero-G, `00008000` anti-snore, `00002000` lounge,
`00010000` memory 1, and `00040000` memory 2. The integration preserves the
same three-repeat plus STOP recall sequence and the app's long-press memory
programming behavior.

Legacy light on/off uses `04 E0 01 01/00 00 00`; toggle and wave modes use the
10-byte `08 02` family. Direct brightness, combined massage intensity, and the
timer use the same subcommands as StarCode without the `5A ... A5` wrapper.
Feedback uses the shared BOX25 parser below.

#### Notification Parsing

Both legacy `BOX25` and `BOX25_STAR` route Nordic UART RX notifications through
the same parser. A legacy `00 D0` position query and the StarCode
`5A B0 00 A5` query therefore produce the same 20-byte position packet family:

```text
A5 0D ... [head at byte 4] ... [foot at byte 6] ... [lumbar at byte 8] ...
```

Each motor position is clamped to the app's 0-100 range. Issue #372's captured
notification `A5 0D 11 01 16 00 00 ...` therefore reports head position 22.
Parsing is selected by this notification header, not by a pending-query token
or the runtime dialect.

The app asks for positions once, 500 ms after connecting and when its position
tab opens, and never while the bed moves: after a target it only listens for the
reports the bed sends. Home Assistant does the same after a preset, a memory
recall or a target. The command stays running until the reported positions have
been unchanged for 2 seconds; it then asks once, and an answer that changes
nothing ends the move. Stop, a newer command or a lost link end it at once.

`A5 0B` is the massage/status branch. Remaining duration is the big-endian
value `(byte[4] << 8) | byte[5]`; 1-600, 601-1200, and 1201-1800 seconds map to
the 10, 20, and 30 minute timer choices. The OEM parser consumes each BLE value
event directly and does not reassemble fragments.

## Stop

STOP only lets a key go, so a position the box runs by itself runs on. A pressed
Stop, also a single cover's, ends it as
[Scheduling and cancellation](../COMMAND_LIFECYCLE.md#stop) describes:

| Control box | A pressed Stop sends |
|---|---|
| BOX25 Star | STOP, then the app's `voiceStop`, `5A 01 03 10 30 1F A5`, then, while a position may run, `5A F0 03 07 00 00 A5` |
| BOX25 | STOP, then the app's `voiceStop`, `03 F0 07 00 00`, while a position may run |
| BOX24, BOX1221, BOX2422, BOX2442, BOX3633, None | Head up, then STOP, while a position may run |
| BOX15 (standalone or Sleepy's Elite app profile) | Two Head up writes 100 ms apart, then STOP, while a position may run |
| BOX1220 | STOP |

On BOX15 and BOX1220, Save Zero Gravity, Save Lounge and Save TV share the
recall frame. Home Assistant refreshes it every 100 ms for the app's
three-second hold, then sends STOP. A shorter interrupted save can recall the
position. The other receivers use their distinct save frames.

The app's `voiceStop` has a frame for every box, but only the two BOX25 screens
send it. On the others a spoken "stop" is the ordinary STOP. `F0 03 07 00 00` is
how the app itself ends a section on its way to a number before it sends the
next number, on both BOX25 screens.

## Checksum Calculation (BOX15 only)

The BOX15 protocol uses an inverted 8-bit sum (one's complement):

```python
checksum = (~sum(bytes[0:8])) & 0xFF
```

## Command Timing

From app disassembly:

- **Repeat Interval:** Continuous while button held
- **Pattern:** Send command repeatedly with ~100ms delay
- **Stop Required:** Yes, explicit stop after motor release
- **BOX25 Star normal write mode:** write without response
- **BOX25 Star wake:** one write with response before notifications, no app delay
- **BOX25 renewable hold:** on both BOX25 dialects, `timed_move` accepts a
  renewable hold lease ([Renewable holds](../SERVICES.md#renewable-holds)); the
  motor key refreshes until the lease runs out or a Stop arrives, then the STOP
  frame follows.

## Detection

Sleepy's Elite beds are detected by name plus BLE services:

- Device names starting with `star25` (case-insensitive) plus Nordic UART → BOX25, then `2A29` selects StarCode or legacy packets at connection time
- `ELEVATE*` plus Nordic UART → the separate [ELEVATE controller](okin-5a.md#dewertokin-elevate),
  never BOX25
- Device names starting with "star" without Nordic UART are treated as a low-confidence BOX25 match because Octo Star2 uses similar names
- Device names containing "sleepy" or "mfrm" (case-insensitive):
  - OKIN 64-bit service (62741523-...) → BOX24
  - FFE5 service (0000FFE5-...) → BOX15

**If detection fails:** scan the bed with the nRF Connect app and answer
the [setup question](#home-assistant-setup) with the receiver whose service it
advertises: Nordic UART `6e400001-...` for BOX25, `62741523-...` for BOX24, or
`0000FFE5-...` for BOX15. If you use the app, choose the app and the control
box it lists instead.

## Related Protocols

- **[DewertOkin](okin-nframe.md#dewertokin)** - Different command format, uses handle writes
- **[Okin 64-bit](okin-nframe.md#okin-64-bit)** - Similar service UUID but different packet format
- **[Keeson](keeson.md)** - Same FFE5 service but different command encoding
- **[Adjustable bed (Lumbar) app](okin-nframe.md#adjustable-bed-lumbar)** - Also serves `Star` names over Nordic UART, but selects its own tables from an exact `STAR` manufacturer reply; choose that explicit profile for beds using that app

## AdjustableM5X5

Beds controlled by AdjustableM5X5 1.2.3 use the dedicated [app profile](starcode-m5x5.md). Its exact manufacturer selector, lumbar/massage keys, RGB overrides, feedback and accessory grouping differ from the generic BOX25 route. Select the app and confirmed CB25, F23 or kneading class explicitly.
