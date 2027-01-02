# Configuration Guide

Options depend on the selected controller and its reported capabilities; not
every bed shows every field. The integration requires Home Assistant 2026.11.0 or
newer.

## Table of Contents

- [Accessing Configuration](#accessing-configuration)
- [Profile recommendations](#profile-recommendations)
- [Basic Settings](#basic-settings)
- [Toggle-Only Under-Bed Lights](#toggle-only-under-bed-lights)
- [Advanced Settings](#advanced-settings)
- [Movement per tap](#movement-per-tap)
- [Bed Model or Remote](#bed-model-or-remote)
- [Bed-Specific Settings](#bed-specific-settings)
- [Troubleshooting Tips](#troubleshooting-tips)
- [Single-Address Left / Right Controls](#single-address-left--right-controls)
- [Split-King / Controller sync](#split-king--controller-sync)

---

## Accessing Configuration

You can configure the integration in two places:

### Initial Setup

The first screen lists the discovered beds, each named with its family, then:

- **Set up by app or remote** asks which app controls the bed: one searchable
  list of the apps, remotes and brands in the bed-type list. A row of a family
  names its family after a dot, such as **Heal Every Night app · Keeson**, and
  a family's own row lists its apps the same way. Good Vibe Sleep, HJBed,
  Casper Base and Comfort Enhancements have one row each, which then asks the
  exact product or layout. Its last answer,
  **My app isn't listed, or I don't know**, asks which brand is on the bed:
  every row of the bed-type list named brand first, where a family's row
  opens its own question. **Not sure, or not listed** offers the detected
  controls when you picked the device first, and otherwise runs diagnostics.
  You then pick the Bluetooth device, or type its address.
- **Pick any Bluetooth device** lets you choose any device first, then asks the
  same app question. A confidently detected bed suggests its own row.
- **Scan again for beds** and **Browse unsupported Bluetooth devices**, and
  **Combine two beds into one (Dual Bed)** when two beds are set up.

A discovered bed asks first which app or remote controls it, from its detected
family: that family's own question, or the detected bed type's rows. **Another
app or remote: search every app** opens the full app list for the same bed. The family question's
**Keep the detected or saved controls** answer saves the detected route, after a screen that says its controls
are generic, whether it needs pairing, and that **Reconfigure** can choose the
app later; its **Back** returns to the question. Detection never picks an app by
itself, because a bed's name and Bluetooth services do not tell these apps
apart. The Reverie and Sleep Number rows settle the receiver from the bed's
advertised service, and ask only when it does not.

The app or remote you choose then asks its own questions, such as a layout,
handset ID or remote style. The final settings come last, drawn for the route
you chose:

- **Name**, **Bluetooth adapter** and **Bluetooth connection** (with its
  seconds when it stays connected for a while);
- the settings the app or remote does not set itself, such as the motor count,
  massage or **Read bed position**, and a bed type's own fields, such as the
  Octo PIN. A setting the bed ignores is not shown;
- **Advanced: bed model or remote**, collapsed, for a bed type with several
  models or remotes (see [Bed Model or Remote](#bed-model-or-remote)). An app
  sets its own;
- **Movement**, collapsed: **Movement per tap**.

Some apps need a choice no advertisement can make, such as the model in the
Glideaway Motion app. Each bed guide's setup section says what to pick.

**Older ORE remote**, under **Okin (other beds and remotes)** in the brand list, keeps
older ORE setups working. Beds you control
with the Dynasty Bases, MaxCoil Una, Bedsense Bases, Avanti Bases,
AMERICANSTAR, SIALIY or INNOVA app use [that app's row](beds/keeson.md#ore-comfort-bed-profiles)
instead. Home Assistant does not discover ORE beds automatically, because their
Bluetooth service is shared with unrelated devices such as Apple TVs
([#577](https://github.com/kristofferR/ha-adjustable-bed/issues/577)); add them
with **Pick any Bluetooth device**.

For [SIALIY](beds/keeson.md#sialiy), pick the bed's Bluetooth device and select
the same motor layout as in the app. The
[芝华仕 (CHEERS Bluetooth Bed Remote)](beds/keeson.md#芝华仕-cheers-bluetooth-bed-remote)
app needs only the device.

### Options (After Setup)

To adjust settings after setup:

1. Go to **Settings > Devices & services**
2. Find "Adjustable Bed" and select **Configure** (gear icon)
3. Choose **Change settings** from the menu
4. Adjust settings and click **Submit**

![Configuration options location](https://github.com/user-attachments/assets/8d6dc2b9-7df2-48dc-9ea5-61aaadce6c63)

Configure changes the settings of the bed type and app the entry already runs.
To change the bed type, app or route, use **Reconfigure** (below).

Beds that support [estimated positions](ESTIMATED_POSITIONS.md) also show
**Estimated positions** in this menu, or one entry per side on a paired bed with
two addresses. It enables and calibrates travel-time estimates for beds without
position feedback. Single-address paired beds do not support estimates yet; see
[Supported Beds](ESTIMATED_POSITIONS.md#supported-beds) for why.

### Changing the bed type, app or layout of an existing bed

Every bed changes its bed type, app or layout from the entry's three-dots menu,
**Reconfigure**, or from the bed's repair. A bed in a family with a guided
change gets that family's question. Any other bed first sees the
[apps made for beds like it](#apps-made-for-beds-like-yours), where there are
any, and otherwise the full bed-type list; then its route where the bed type
has several, then the questions a new bed of that type would answer. Guided
changes cover the
[Vibradorm family](beds/vibradorm.md#guided-setup-and-migration), the
[Jiecang family](beds/jiecang.md#home-assistant-setup), the
[Okin family](beds/okin-nframe.md#home-assistant-setup), the
[Keeson family](beds/keeson.md#home-assistant-setup), the
[Solace family](beds/ff_frame.md#home-assistant-setup), the
[Leggett & Platt family](beds/leggett-platt.md#home-assistant-setup), the
[Sleepy's Elite family](beds/sleepys.md#home-assistant-setup), the
[Customatic and Jordan's apps](beds/okin-nframe.md#customatic-family), the
[Malouf / Lucid family](beds/malouf.md#malouf-base--lucid-base-family), the
[LOGICDATA family](beds/logicdata.md#detection--setup), the
[Jensen / Svane family](beds/jensen.md#home-assistant-setup) and the
[Limoss family](beds/limoss.md#home-assistant-setup). Reconfigure also asks
the Okin question for an Okin CST entry, and the L&P question for an L&P
legacy app entry or a Richmat entry on the L&P QRRM remote, so they can move
to that family's other routes.

1. Choose the app you use, then the layout or remote the app shows. The
   question's keep answer, **Keep the detected or saved controls**, leaves the
   entry exactly as it is; when you add a bed it keeps the route detection
   chose.
2. Where the family has exact Bluetooth endpoint or pairing requirements,
   Home Assistant releases its connection and checks the chosen setup. The
   check screen lists its steps. Nothing is saved yet.
3. A review lists the controls that are added and removed, the kept controls
   that change meaning (the same entity under another name), how many keep
   their entity IDs, and the automations and scripts that use a removed
   control.
4. **Apply this change** saves it, only if nobody changed the entry meanwhile.
   The last screen names the new setup and the previous one; to return to it,
   [switch back](#switching-back). **Keep the current setup** is the other
   answer on the review.

A failed check shows **Nothing was changed** with **Try again** and **Keep
the current setup**. A failed check, a closed window, the keep answer, **Keep
the current setup** or a concurrent edit leaves the saved setup unchanged and
working. Choosing a label that resolves to
the saved setup changes nothing. A passed check does not prove the bed's
physical layout or presets, so test the controls after applying a change.

#### Apps made for beds like yours

Several apps are often made for the same Bluetooth receiver, and one can fit a
bed better than another. Where no family question applies, Reconfigure starts
with the apps whose beds share this bed's Bluetooth name, manufacturer record
or services, read from its latest advertisement and, while it is connected,
from the services it offers. The most specific match comes first.

The list narrows what is worth trying. It does not prove that an app works:
two apps on the same receiver can send different commands. Choose the app or
remote you use and test the controls after the change. **Another app or
remote: search every app** opens the full bed-type list, and **Keep the
current setup** changes nothing. A Reconfigure opened from a repair goes
straight to the list the repair preselects.

#### Switching back

Applying a change remembers the setup it replaces, with the answers that
setup was saved with. The next time you open **Reconfigure** it offers
**Switch back to the previous setup** beside **Choose another app or remote**.
Switching back passes the same check and review as any other change, then
remembers the setup it leaves, so you can go back and forth between two apps.
The Bluetooth adapter or proxy, the **Bluetooth connection** setting and the
pairing state stay as they are now. Only the latest setup is remembered. It
goes with the entry, and is not offered after the bed is combined or
separated.

#### Combined beds

A combined bed changes in place, both sides together, when the new app can
run it combined:

- **Two Bluetooth addresses:** you answer the app's questions once, and each
  side's receiver is paired and checked in turn where the app needs that. The
  review lists the changes of both sides. Controls for both sides at once
  follow what the two sides share. Each side keeps its own name, address,
  adapter, PIN and pairing state; change one side's own app settings afterwards
  under **Configure > Change left side settings** or **Change right side
  settings**.
- **One Bluetooth address:** the Left, Right and Both controls stay when the
  new app has them for this receiver.

Reconfigure says why when a change needs the beds separated first: the two
sides run different apps or models, the app only controls a bed set up on its
own, it asks you to confirm each Bluetooth receiver, it reads what each bed
offers once connected on its own, the two sides would have different motors,
or the app has no Left and Right controls on one receiver. Nothing changes
until you tick the box on that screen.

**Separate into two beds** keeps the Bluetooth adapter or proxy and
**Bluetooth connection** you chose while combined. The bed type, app and side
settings are restored from before the beds were combined, or from the last
change applied to the combined bed.

---

## Profile recommendations

Every configured bed is checked against the integration's existing Bluetooth
identity and app-profile metadata. Under **Settings > System > Repairs**, Home
Assistant may suggest **A better profile may be available**, or ask you to **Check
the app or remote** when several profiles fit. Weak or unknown identities
stay quiet. A shared Bluetooth service or a new app alone does not prove that
another profile works better.

**Review profile settings** opens **Reconfigure**, with a single suggested app
or bed type preselected; an ambiguous match starts from your current selection so
you can check your app, physical remote and product. For a bed in a family with a
[guided change](#changing-the-bed-type-app-or-layout-of-an-existing-bed), the
family's question opens, and its **Another app or remote: search every app** answer reaches every
other bed type. Applying a change there confirms the review; choosing the current
setup again, or the question's keep answer, keeps the current profile. Closing it
leaves the notice open. A review about a Richmat remote setting alone opens
Configure, where saving the settings confirms it.

**Keep the current setup** (or Ignore) dismisses the assessment across restarts and
updates. Only a materially different profile or candidate set may ask again.
Notices for a combined bed name the physical bed and say whether you need to
separate the beds or remove the Left, Right and Both controls first; neither
side changes automatically. See the
[how the matching works and its limits](design/profile-recommendations.md).

## Basic Settings

| Setting | Options | Default | Description |
|---------|---------|---------|-------------|
| **Number of motors** | Profile-dependent | 2 | Number of controllable motor sections when the profile uses a generic count |
| **Massage controls** | On/Off | Off | Enable massage controls if your bed supports it |
| **Bluetooth adapter** | Automatic / a specific adapter or proxy | Automatic | Which Bluetooth adapter or proxy to use |

Some app profiles add settings that several apps share. Each has one name and
label wherever it appears:

| Setting | Offered by | Description |
|---------|------------|-------------|
| **Enable light controls** (`has_light`) | Logicdata and Jiecang bed apps (default on), Caresse (Limoss), FSM Relax, Limoss Remote, stawett Remote and PM Control (default off) | Expose the app's light controls |
| **App product, model or layout** (`product_type`) | Caresse (Limoss), FSM Relax, Limoss Remote, stawett Remote and PM Control | The product chosen in the app |
| **Reverse motor 1** to **Reverse motor 4** (`reverse_motor_1` to `reverse_motor_4`) | FSM Relax, Limoss Remote, stawett Remote and PM Control, Caresse (Limoss, first two only) | The app's per-channel direction flags, sent with every movement |
| **Exact Bluetooth name** (`ble_device_name`) | Motion Bed, MotoMotion, AdjustableM5X5, Adjustable Comfort M1X12 | The unchanged advertised name that identifies the app profile |
| **Sleep readings** (`sleep_assist_pro_sleep_layout`) | Sleep Assist Pro | Off by default. On a compatible KSPSBED or KSSLBED receiver with built-in sleep readings, select one sleeper or both sides separately. |
| **Sleep recording side** (`sleep_assist_pro_recording_side`) | Sleep Assist Pro | On a two-sleeper bed with a 13-character KSBT Bluetooth ID, choose the side shown in the app to interpret side-only recording reports. |
| **Bed model** (`sleep_assist_pro_model`) | Sleep Assist Pro | Match the app release and model number. The Bluetooth ID selects the receiver, and the model determines the exposed layout. |

The adapter choice is a preference. Home Assistant can select another path when
connecting; diagnostics record the actual adapter or proxy used.

### Motor Count Details

| Motors | Controllable Sections |
|--------|----------------------|
| 1 | A single section, such as a TV or bed lift, a stair lift or a sofa; offered only where the app or remote has one motor |
| 2 | Back + Legs |
| 3 | Head + Back + Legs |
| 4 | Head + Back + Legs + Feet |

Standard OCTO reads its motor count from the bed. Its **Octo motor count**
setting defaults to **Automatic** and can be set to one to four motors.

For other beds that show **Number of motors**, count the distinct moving sections
on the physical remote.

### Malouf/Lucid Layout and Memory

Malouf and Lucid receiver entries (Nordic UART or FFE5) have two additional
settings because BLE command framing does not reveal the physical remote layout:

| Setting | Options | Default | Description |
|---------|---------|---------|-------------|
| **Malouf/Lucid motor layout** | Back + legs; add head tilt; add lumbar; four motor; Hi-Lo | Automatic | Controls which motor entities are exposed |
| **Malouf/Lucid memory positions** | Automatic, 1, 2 | Automatic | Must match the memory buttons on the physical remote |

Automatic uses back + legs for a two-motor entry, head tilt for a three-motor entry,
and the standard head-tilt + lumbar layout for a four-motor entry. Hi-Lo must be
chosen by hand, because the bed does not report it. A two-motor layout defaults to one memory
position; other layouts default to two.

These settings do not depend on which receiver setup detected. Lucid L600 has
been sold with two different Okin controllers, so the model name alone does
not decide the receiver.

---

## Toggle-Only Under-Bed Lights

Beds whose existing light control is the **Toggle light** button, including
Tempur/Keeson profiles without light-state feedback, also offer an optional
**Under-bed lights** light entity. It is disabled by default because its on/off state is an estimate.
To enable it, open the bed's device page under **Settings > Devices & services**,
show disabled entities, select **Under-bed lights**, and enable it.

On first use, set the physical light off with the remote before enabling the
entity. Home Assistant initially assumes off and restores its last estimate on
later loads. Enabling or loading the entity sends no light command. Use
`light.turn_on`, `light.turn_off`, and `light.toggle` for subsequent control.
Repeated on or off requests do not toggle the light again; a failed command
leaves the estimate unchanged. The bed card uses the light once enabled.

Home Assistant marks this entity's state as **assumed**. It cannot detect changes
made with the physical remote, the manufacturer's app, the existing Toggle light
button, or a hardware auto-off timer. Those changes can make its estimate wrong,
and later on/off actions then rely on that incorrect estimate. Keep the existing
toggle button if you need direct control without an estimated state. For a
combined bed, each side has its own optional light and estimate.

This option uses the existing toggle command. It does not add physical state
feedback or change which commands a bed supports. On Linak beds set up for the
AA Control My Bed or Tempur Relax Control app it sends separate on and off
commands, so a wrong estimate cannot invert the light.

---

## Advanced Settings

| Setting | Range | Default | Description |
|---------|-------|---------|-------------|
| **Read bed position** | On/Off, beds that report a position | On | Shows the position and allows moving to a set position |
| **Refresh positions while idle** | On/Off, Linak only | On | Periodically reconcile positions when idle polling is allowed |
| **Bluetooth connection** | Release right after each command / Stay connected for a while / Always stay connected | Bed-specific | How long the link stays open after a command |
| **Seconds to stay connected** | 1-300 | 40 | Shown for "Stay connected for a while" |
| **Movement per tap** | Usually 1-100; a few beds allow more | Bed-specific | How many times a tap repeats its command |
| **Maximum back angle (degrees)** | Greater than 0, up to 180° | 68° | Back/head range for controllers reporting angles |
| **Maximum legs angle (degrees)** | Greater than 0, up to 180° | 45° | Legs/feet range for controllers reporting angles |

A form shows only the settings the bed uses. **Massage controls** is left
out for beds with no massage commands or that turn massage on themselves; the
maximum angles are left out where the frame's travel is fixed (for example
Paramount, Serta MP Remote, Q-Plus and BedJet); a motor count with only one
choice is left out; **Movement per tap** is left out for beds that never
repeat a tap; and **Bluetooth connection** is left out for beds that
must stay connected (DoubleSleep, GM Sleep, Okin RF Eco BT, Richmat sleep
receivers and Sleep Number MCR).

### Setting Details

**Read bed position**

- On by default for beds that report their position. Turn it off if position
  monitoring interferes with the physical remote. The controller can still
  require notifications for authentication or other state.
- Shown only for beds that can report positions. A bed that reports none
  stores nothing.
- Releasing the BLE link is separate: use **Bluetooth connection** or the
  Disconnect button to let a remote or app reconnect.
- When a command asks for a position read afterwards, it happens in the
  background while the link stays open, or before the link is released with
  **Release right after each command**. No read is made when another command
  is waiting. An accepted target is never treated as a measured position;
  missing or stale feedback can prevent a seek, see
  [position troubleshooting](TROUBLESHOOTING.md#position-commands-and-reported-state).

**Refresh positions while idle**

- Linak can periodically reconnect to catch up with moves made using the physical remote.
- This requires **Read bed position** and a **Bluetooth connection** other than
  **Release right after each command**.
- Turn it off to avoid background position connections. Positions still refresh during supported Home Assistant operations.

**Bluetooth connection**

Most beds accept one Bluetooth connection at a time, so the link Home
Assistant holds blocks the physical Bluetooth remote and the bed's app.

- **Release right after each command**: keeps the link for one second between
  rapid commands, then releases it. New commands restart that window. This is
  the default for most beds. Periodic position polling stays off while idle,
  and initial position and light-state hydration get one attempt.
- **Stay connected for a while**: keeps the link for **Seconds to stay
  connected** after the last command (40 by default), so commands in that
  window respond without reconnecting. This is the default for beds whose
  controls keep state on the connection, and for LP Comfort Connect (Leggett
  & Platt Gen2), whose reconnects need its bond. If an LP Comfort Connect
  reconnect stalls, it keeps the link until you disconnect it or Home
  Assistant restarts.
  If the bed drops the link during that window, Home Assistant reconnects it
  once, and the window still ends at the same time. If that link drops too,
  or after the window, the next command reconnects.
- **Always stay connected**: keeps the link while Home Assistant runs. Use it
  only for mains-powered beds: it blocks the vendor app and any Bluetooth
  remote (RF remotes are unaffected) and keeps the bed's radio active. Casper
  Base and some other models retry an unexpected drop automatically. Most
  models reconnect on the next command.
- Concurrent combined-bed actions retain both links until both sides finish,
  including STOP cleanup, then start the handoff window together. Sequential
  pairs still release one side before connecting the other.
- The explicit Disconnect button releases the link immediately.
- Diagnostics list the connection setting the bed actually uses, including
  the bed's own default when you have not changed it.

Connection attempts use one timing for every bed: a 25-second connect timeout
(shorter on a few beds whose app uses one) and three attempts with 3 and 6 second backoff. Multiple usable Bluetooth paths
receive a larger bounded retry budget; see
[connection routing](CONNECTION_GUIDE.md#multiple-adapters-and-proxies).

**Maximum Angles**

- These fields appear only for controllers using degree-based feedback, not percentage-based controllers, and not where the frame's travel is fixed.
- Match the range supported by your bed. They control position conversion and validation, not the hardware's mechanical limits.

**Timed Move**
- `adjustable_bed.timed_move` moves for at most the time you give it, counted once the bed is connected and ready, so the whole action can take a little longer. See [the command lifecycle](COMMAND_LIFECYCLE.md) for the details.

### Finding new beds automatically

Home Assistant suggests nearby beds as it sees them. To stop that once all your
beds are added, go to **Settings > Devices & services > Add Integration >
Adjustable Bed**, choose **Find new beds automatically** and turn off
**Suggest newly found beds**. It applies to the whole integration. Adding a bed
from that list still works either way.

---

## Movement per tap

A tap on a movement control repeats its command a number of times, a fixed
interval apart. **Movement per tap** (usually 1-100) sets the number of repeats; the
interval is each bed's own and is not a setting.

### Default Values by Bed Type

These are configuration defaults for ordinary movement pulses. App/product
profiles and detected controller variants can have their own timing. Presets,
memory programming, and release sequences can use different controller-defined
timing; these settings do not replace it. See the bed's [guide](README.md#bed-guides).
For TiMOTION AHF, these defaults apply to finite app-labelled `button.press`
actions; its bounded `hold_control` behavior has separate timing in the
[AHF guide](beds/timotion-ahf.md).

<!-- generated:pulse-defaults -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Bed type | Key | Pulse count | Pulse delay |
|---|---|---|---|
| 1500 Tilt Base (Rondure) | `rondure` | 25 | 50 ms |
| 7Connect app | `seven_connect` | 1 | 300 ms |
| AdjustaMattress app | `adjustamattress` | 5 | 200 ms |
| Aeroflex app | `aeroflex` | 1 | 70 ms |
| Aging in Place / Dawn House app | `agingplace` | 5 | 200 ms |
| AHB MyBed app (adjustable base) | `ahb_mybed` | 5 | 200 ms |
| Aireloom Remote | `aireloom_remote` | 2 | 90 ms |
| Alya Smart Furnishing app | `alya` | 10 | 300 ms |
| AMINACH Basic | `aminach_basic` | 10 | 170 ms |
| AMINACH Platinum | `aminach` | 10 | 170 ms |
| Ativitá app | `ativita` | 1 | 300 ms |
| Ativitá Lite app | `ativita_lite` | 1 | 300 ms |
| Avanti Motion app | `avanti_motion` | 1 | 100 ms |
| AVEK Ergo System | `avek` | 10 | 90 ms |
| BANVILLE SMART CONTROL app | `banville` | 1 | 200 ms |
| Baroni app | `baroni` | 1 | 300 ms |
| BedFlex app (adjustable bed) | `bedflex` | 1 | 0 ms |
| Bell’Arte app | `bell_arte` | 1 | 300 ms |
| Bevmarks app | `bevmarks` | 5 | 200 ms |
| BicoFlex (OKIN smart remote) | `bicoflex` | 4 | 90 ms |
| BLE Adapter (MOTECK) | `moteck_tba3` | 1 | 80 ms |
| Calma / 까르마 app | `calma` | 4 | 100 ms |
| Caresse app (Limoss) | `caresse_limoss` | 10 | 60 ms |
| Comfort Enhancements app | `comfort_enhancements` | 5 | 200 ms |
| Comfort Smart Bed app | `langjue` | 2 | 500 ms |
| ComfortBase app | `comfortbase_ore` | 1 | 100 ms |
| Cosyworld Smart Control | `cosyworld` | 3 | 350 ms |
| Customatic Clarity app (Rize Clarity) | `customatic_clarity` | 8 | 120 ms |
| Customatic Jerome's C app | `customatic_jeromes` | 8 | 120 ms |
| Customatic Remedy app (Rize Remedy) | `customatic_remedy` | 8 | 120 ms |
| Damie app | `damie` | 1 | 300 ms |
| DANDY HOME app | `dandy_home` | 1 | 300 ms |
| DAUPHIN SMART CONTROL app (FJORA) | `dauphin` | 1 | 200 ms |
| Diamond Mattress app (AF-DM05 and AF-DM06 bases) | `diamond_mattress` | 7 | 150 ms |
| Dream Comfort app | `dream_comfort` | 1 | 100 ms |
| Dream Motion app (version 2) | `dream_motion` | 1 | 100 ms |
| Dream Relax app | `dream_relax` | 1 | 100 ms |
| Dreamotion Smart (DreamMotion Pro app) | `dreamotion_smart` | 4 | 300 ms |
| Duroflex Wave app | `duroflex_wave` | 1 | 100 ms |
| Easy Rest app (OKIN) | `easy_rest` | 2 | 100 ms |
| Ergo Wellness app | `ergo_wellness` | 5 | 200 ms |
| Ergomotion Sync 1.1 | `ergomotion_sync` | 1 | 300 ms |
| eShine app (E2000 to E5000) | `eshine_okin` | 10 | 300 ms |
| Fisiosonno app | `fisiosonno` | 1 | 300 ms |
| Flex Remote app | `flex_remote` | 2 | 90 ms |
| Flexispot app | `flexispot` | 5 | 200 ms |
| Froli remote app | `froli_remote` | 1 | 90 ms |
| FSM Relax app | `fsm_relax` | 10 | 60 ms |
| Gardaflex app | `gardaflex` | 1 | 100 ms |
| GhostBed app | `ghostbed` | 5 | 200 ms |
| Haiflex app | `haiflex` | 1 | 300 ms |
| Hugel / Motion Plus | `hugel` | 1 | 300 ms |
| iCtrl B1 app | `ictrl_b1` | 20 | 50 ms |
| iCtrl X1 app | `ictrl_x1` | 20 | 50 ms |
| iCtrlK1 app | `ictrl_k1` | 20 | 50 ms |
| iFit app | `ifit` | 10 | 220 ms |
| iFit Transformer app | `ifit_transformer` | 3 | 200 ms |
| Jensen Adjustable Sleep app, JMC400 bed | `jensen` | 4 | 300 ms |
| Jerome's C3 app | `jerome_c3` | 3 | 200 ms |
| JobsAI智能助眠床 / Jobs AI app | `jobs` | 10 | 200 ms |
| JunaSleep app | `junasleep` | 10 | 300 ms |
| Kenko Light app | `kenko_light` | 1 | 300 ms |
| Kenko Patto Relax app | `kenko_patto_relax` | 1 | 300 ms |
| King Koil (SUTA) app | `suta_king_koil` | 1 | 150 ms |
| King Koil Bed app | `kingkoil` | 10 | 300 ms |
| KONFURT app | `konfurt` | 4 | 300 ms |
| Lace Smart Bed (蕾丝智能床) | `lace_smart_bed` | 1 | 100 ms |
| Lattoflex app | `lattoflex` | 1 | 100 ms |
| Leggett & Platt MlRM remote | `leggett_wilinke` | 10 | 110 ms |
| Limoss and Stawett remotes | `limoss` | 12 | 80 ms |
| Linak (Bed Control, Bed Connect and Performance Series apps): Carpe Diem Beds app | `linak` `carpe_diem` | 4 | 300 ms |
| Linak (Bed Control, Bed Connect and Performance Series apps): Performance Series app (older bases) | `linak` `performance_legacy` | 4 | 300 ms |
| Linx app | `linx` | 334 | 3 ms |
| Logicdata SimplicityFrame (SILVERmotion) | `logicdata` | 10 | 30 ms |
| LP Comfort (Prodigy, Flight and Gen2 beds) | `lp_comfort` | 4 | 250 ms |
| LUFFABENZPRO3 app | `luffabenzpro3` | 1 | 100 ms |
| Luxury 2.0 Remote app | `luxury_20_remote` | 3 | 190 ms |
| M-Firm 900 app | `m_firm_900` | 3 | 200 ms |
| M-Motion Bed app | `m_motion` | 5 | 200 ms |
| Malouf Base / Lucid Base apps | `malouf_app` | 7 | 150 ms |
| Malouf remote, older receiver | `malouf_legacy_okin` | 7 | 150 ms |
| Mattress1st Remote app | `mattress1st` | 1 | 100 ms |
| Medeli Smart Bed (美得丽智能床) | `medeli` | 1 | 100 ms |
| meise.motion app | `meise_motion` | 1 | 200 ms |
| MOBE Motion Bed (MOBE 모션베드) app | `mobe_motionbed` | 2 | 300 ms |
| Morpheus Bed app | `morpheus` | 1 | 300 ms |
| MOTECK TBA5 / SIGMA BK | `moteck_tba5` | 10 | 80 ms |
| myisense app (adjustable base) | `myisense` | 1 | 150 ms |
| N32 Motion Bed app | `n32_motion_bed` | 5 | 200 ms |
| NeomotionF app | `neomotion` | 1 | 100 ms |
| NipponBrasil app | `nippon_brasil` | 1 | 300 ms |
| OCTO Smart Control | `octo` | 3 | 350 ms |
| OCTO Smart Control: Octo Remote Star2 | `octo` `star2` | 3 | 50 ms |
| OKIN Motion Bed app | `okin_motionbed` | 5 | 200 ms |
| OKIN motion Bed app (Coway, 1.1) | `okin_coway` | 1 | 100 ms |
| OKIN smart remote app (DewertOkin) | `okin_remote_bts` | 1 | 90 ms |
| Older ORE remote | `okin_ore` | 1 | 300 ms |
| OrmatekSmartBed app | `ormatek_smartbed` | 1 | 100 ms |
| Plenosono app | `plenosono` | 1 | 300 ms |
| PMT (SMART CONTROL) app | `pmt` | 17 | 60 ms |
| Power Bob Ultra app | `power_bob_ultra` | 3 | 200 ms |
| Probel Controle app | `probel_controle` | 1 | 300 ms |
| Progressive Sleep app | `progressive_sleep` | 4 | 200 ms |
| RelaxMag Infinity app | `relaxmag_infinity` | 1 | 300 ms |
| Resident Adjustable Base app | `resident` | 4 | 300 ms |
| Restonic app | `restonic` | 10 | 200 ms |
| Richmat / RMControl app | `richmat` | 7 | 150 ms |
| Rize Aviada app | `rize_aviada` | 1 | 200 ms |
| Rize Clarity II app | `rize_clarity_ii` | 3 | 200 ms |
| Rize Contempo III app | `rize_contempo_iii` | 3 | 200 ms |
| Rize Home app | `rize_home` | 3 | 200 ms |
| RMBed app | `rmbed` | 12 | 80 ms |
| RMSmart Bed app | `rm_smart_bed` | 12 | 80 ms |
| RUF Betten Motor (DewertOkin) | `ruf_betten_motor` | 4 | 90 ms |
| Rummel remote | `rummel_remote` | 4 | 90 ms |
| RÖWA Fernbedienung | `roewa` | 10 | 80 ms |
| RÖWA remote app | `roewa_legacy` | 1 | 90 ms |
| Sealy Posturematic or DewertOkin Star bed | `okin_cb35` | 3 | 300 ms |
| Sealy Smart Life China app | `sealy_smart_life` | 2 | 400 ms |
| Secret Motion Bed (시크릿 모션베드) app | `secret_motionbed` | 2 | 300 ms |
| Sherwood Bedding app | `sherwood` | 1 | 100 ms |
| Shuda app | `shuda` | 5 | 200 ms |
| SIMMONS app | `simmons` | 4 | 300 ms |
| Simmons Blue app | `simmons_blue` | 5 | 200 ms |
| SIMMONS+ app: SIMMONS HK | `simmons_plus` `simmons_hk` | 5 | 200 ms |
| Sleep Assist Pro | `sleep_assist_pro` | 10 | 250 ms |
| Sleep AZ app | `sleep_az` | 1 | 300 ms |
| Sleep Spa Technology (S5000 / S9000) | `sleep_spa` | 3 | 100 ms |
| Sleeptime Australia app | `sleeptime` | 4 | 300 ms |
| Sleeptone app (S5000) | `sleeptone` | 3 | 200 ms |
| Smart Bed and Smart Bed LEA apps | `smart_bed_lea` | 1 | 200 ms |
| Smartrest Motion Bed app | `smartrest` | 1 | 100 ms |
| Soflier app | `soflier` | 1 | 100 ms |
| Softide (舒福德) app | `softide_335` | 3 | 300 ms |
| Softide app | `softide` | 3 | 300 ms |
| Softide BLE H | `softide_ble_h` | 3 | 190 ms |
| Softide BLE M | `softide_ble_m` | 3 | 190 ms |
| Somos / SomosBeds app | `somos` | 10 | 300 ms |
| Sono Quality app | `sono_quality` | 1 | 300 ms |
| Spirit Adaptix / Swiss Sense app | `swiss_sense` | 17 | 60 ms |
| Stagehands app (Ceily / Wally) | `stagehands` | 1 | 0 ms |
| stawett Remote and PM Control apps | `stawett_remote` | 10 | 60 ms |
| SUTA (Intretech) app | `suta_intretech` | 1 | 300 ms |
| SUTA Smart Home app | `suta` | 7 | 150 ms |
| Sven & Son app | `sven` | 1 | 50 ms |
| Swissflex / Grand Luxe | `swissflex` | 4 | 90 ms |
| Symphony Sleep app | `symphony_sleep` | 4 | 300 ms |
| Takeda Colchões app | `takeda_colchoes` | 1 | 300 ms |
| Tempur China app | `tempur_china` | 1 | 100 ms |
| Titan by Enso | `titan_enso` | 1 | 100 ms |
| Trinomio app | `trinomio` | 1 | 300 ms |
| Ultramatic Smart Bed app | `ultramatic_smart_bed` | 4 | 300 ms |
| UMEC BLE Adapter | `umec_tba3` | 1 | 120 ms |
| V-MAT Basic app | `vmatbasic` | 34 | 30 ms |
| Vida Mais app | `vida_mais` | 1 | 300 ms |
| Vindö (Carpe Diem Beds) | `vindo` | 4 | 300 ms |
| Vispring Remote | `vispring` | 2 | 90 ms |
| Vitapur RisePro app | `vitapur_risepro` | 1 | 100 ms |
| Zinus智能 app | `zinus` | 1 | 150 ms |
| アシステック / ASSISTEC / Yamada app | `yamada` | 4 | 300 ms |
| 花花卡莎 (Fafacasa) app | `fafacasa` | 8 | 120 ms |
| 라클라우드 파라오 모션케어 app (BODYFRIEND LACLOUD Pharaoh) | `lacloud_pharaoh` | 10 | 120 ms |

Every other bed type defaults to 10 pulses 100 ms apart.
<!-- /generated -->

Svane Remote app profiles hold a control for its duration instead of a
configurable repeat count: the source refreshes every 100 ms, and the
feet/separate fallback adds 100 ms.

The **Sleepy's Elite app** profile uses its selector-specific app timing and
release behavior; the BOX15/BOX24 defaults describe the existing protocol
profiles. **Movement per tap** does not change its timing.

### When to Adjust

| Symptom | Solution |
|---------|----------|
| Motors stop moving too soon | Increase Movement per tap |
| A tap moves in several short bursts | Decrease Movement per tap |

---

## Bed Model or Remote

Some bed types have several models or remotes that need different commands.
Setup asks for one only when the bed type you chose has several, in a collapsed
**Advanced: bed model or remote** section of the final settings, or as a
question after a family's own question. An app chosen from the list sets its
own. **Automatic (recommended)** is right for most beds. The model or remote of
an existing bed changes only in
[Reconfigure](#changing-the-bed-type-app-or-layout-of-an-existing-bed).

The older Okin controllers (Okin Handle, 7-Byte, Nordic, CB35, FFE,
64-Bit and ORE) are not rows of the app list: a discovered bed shows its
detected controller, the brand list under **My app isn't listed, or I don't know** lists them,
and Reconfigure's bed-type list keeps them by name.

| Bed type | Choices covered by its guide |
|----------|-----------------------------|
| [Sleepy's Elite app](beds/sleepys.md#explicit-sleepys-elite-app-profile) | The control box, suggested from the Bluetooth name and asked after the [Sleepy's question](beds/sleepys.md#home-assistant-setup) |
| [Linak](beds/linak.md#profiles-and-model-variants) | Bed Control, Bed Connect, AA Control My Bed and Performance Series |
| [Vindö](beds/vindo.md#detection--setup) | Carpe Diem Beds Vindö |
| [Kaidi](beds/kaidi.md#command-families) | Seat 1, Seat 2, Seat 3, Seat 1+2 |
| [Okin CST](beds/okin-nframe.md#okin-cst) | The Rize and Support products, asked by app name in the Okin question |
| [Sleepy's BOX25](beds/sleepys.md#box25-protocol-nordic-uart) | Automatic, StarCode or Legacy CB25, under **Advanced** after the Sleepy's question |
| [Rondure](beds/keeson.md#side-selection-split-king) | Both, Side A, Side B |
| [Okin 64-bit](beds/okin-nframe.md#okin-64-bit) | The connection type |

### Keeson Models

New setups answer the [Keeson question](beds/keeson.md#home-assistant-setup).
Its answers save one of these, and **No app: another Keeson remote**
lists the remotes.

| Choice | Use for |
|--------|---------|
| **Automatic (recommended)** | Most beds |
| **Member's Mark base (BaseI4 / BaseI5)** | Member's Mark, Purple, some Ergomotion |
| **Juna, Linx or Ergo Health base** | Juna, Linx, Ergo Health |
| **KSBT receiver (some Ergomotion Sync beds)** | KSBT03 and KSBT04 receivers |
| **KSBT03CR receiver**, **KSBT04C receiver** | Those receivers |
| **Ergomotion base (reports positions)** | Ergomotion-branded beds |
| **OKIN 13 or 15 series control box** | OKIN 13 and 15 series |
| **BetterLiving base (Sino)** | Dynasty, BetterLiving |
| **Purple Smart Base (Premium / Premium Plus)** | Purple Smart Base |
| An app, such as **Sleep Harmony app**, **INNOVA app**, **Restonic BT app, remote A** or **Member's Mark app, MMKDT remote (KSBT03C, pillow tilt)** | Beds you control with that app. Apps that offer 2M, 3M and 4M screens take the screen from the motor count |

### Leggett & Platt Models

Setup asks the [L&P question](beds/leggett-platt.md#home-assistant-setup),
which picks the model from the app you use and saves it as that model's bed
type.

| Model | Chosen by the L&P answer |
|-------|--------------------------|
| [LP Comfort](beds/leggett-platt.md#lp-comfort-prodigy-hf) | Prodigy, Flight and Gen2 catalogs, with explicit Bluetooth receiver selection |
| [Gen2](beds/leggett-platt.md#gen2-variant), needs Bluetooth pairing | LP Control app with an LP Comfort Connect base |
| [Leggett Okin](beds/okin-nframe.md#leggett-okin-family), needs Bluetooth pairing | Prodigy CE, Prodigy 2, Prodigy 2L or U Series app, or LP Control with an LP BED receiver |
| [MlRM](beds/leggett-platt.md#mlrm-variant) | L&P Adjustable Base app with an MlRM base |

An older bed set up on **Automatic** keeps that setup, shown as **Gen2 or
MlRM, found automatically (Leggett & Platt)**: each time it connects it uses MlRM
when the bed has the WiLinke service and Gen2 otherwise. To fix its model, open
**Reconfigure** and answer the L&P question.

### Richmat Receivers

Setup asks the receiver under **Advanced** after the
[Richmat question](beds/richmat.md#home-assistant-setup)'s RMControl,
SleepFunction, SVEN & SON or Richmat remote answer. Leave it on **Automatic
(recommended)** unless the bed does not respond; the other choices are
**Nordic receiver**, **WiLinke receiver**, **Other receiver, type A** and
**Other receiver, type B**.

### Octo Models

**Automatic (recommended)**, **Standard Octo (most common)** or **Octo Remote
Star2** for Star2 receivers.

### Sleep Number Side

For newer Sleep Number Fuzion bases (`Smart bed *`), setup asks the side once
the [Sleep Number question](beds/sleep_number.md#detection) has settled on a
Fuzion base: **Automatic (recommended)**, which controls the left side,
**Left side** or **Right side**. Older BAM/MCR beds, such as some i8 and 360
FlexFit 2 models, control both firmness sides from one entry and do not ask.

A Fuzion base with a single chamber uses the right-side channel whatever side
you choose. Optional motors, lighting and climate controls follow what the bed
reports. Other settings, including temperature programs, use the
[Sleep Number command action](beds/sleep-number-services.md).

### Okimat Handsets

Okimat beds use different handset codes that decide the available controls.
Setup reaches them through the Okin row's question: **No app: Okimat or OKIN
handset code (requires pairing)**, then the code printed on the handset. The table below gives
common examples; the setup selector contains the complete handset list. For
beds controlled by the FurniMove app, including RF ECO BT receivers, answer
**FurniMove / OKIN Smart Remote app** for the separate
[FurniMove profile](beds/furnimove.md) with its exact handset selector. For example, RF-TOPLINE `82620` exposes Back, Legs, Flat, and the
receiver's under-bed light toggle.

| Handset code | Remote model | Motors |
|---------|--------------|--------|
| **Automatic (recommended)** | Tries 82417 first | Varies |
| **76688, 78375, 78378, 78386, 80599, 80602, 80608, 80616** | RFS-ELLIPSE/06 | Back, Legs |
| **82417, 82620, 82757, 82760, 82764, 82767, 82770, 83358, 83462, 83489, 84931, 84963, 92461, 93305** | RF-TOPLINE basic | Back, Legs |
| **82418, 85058, 92471, 93306** | RF-TOPLINE/11 | Back, Legs, 2 Memory |
| **88875, 88877, 89137, 89138, 89139, 92535** | RF-LITELINE/07 | Back, Legs |
| **91244** | RF-FLASHLINE/07 | Back, Legs |
| **91246, 92591, 94238** | RF-FLASHLINE/09 | Back, Legs, 2 Memory |
| **93329** | RF TOPLINE | Head, Back, Legs, 4 Memory |
| **93332** | RF TOPLINE | Head, Back, Legs, Feet, 2 Memory |

---

## Bed-Specific Settings

### App and Product Profiles

An app profile is the integration's description of one app or remote: its
layouts, controls, timing and setup questions. Apps that send the same wire
format share one codec guide, with a section per profile; beds with their own
format have their own guide. Each profile's **Setup** part explains the
questions setup asks and which settings it hides. The
[codec and profile architecture](design/protocol-codecs.md) explains the split.

Choose the app, model or remote supplied with your bed when setup asks for it.
These choices determine which controls are available. The table below lists
what each app or brand asks, alphabetically, with links to the setup steps in
its bed guide.

1. Let automatic discovery identify the controller where possible.
2. If adding manually, find your brand or app in [Supported Beds](../README.md#supported-beds).
   You can type an app's name to search the bed-type list, for example
   **INNOVA app**, **Power Bob** or **HomeKobo**. Not every app is named in
   the list. If yours is not found, its guide's **Apps** table names the
   profile it uses. Choosing an app sets its bed model or remote for you.
3. Match any requested model or remote to your physical bed. Shared Bluetooth
   names and services do not always identify the right layout.

Existing entries keep their selection until you change it. A bed on a generic
route that has since gained app profiles can be asked once, through a repair,
which app it uses; see [the app profiles repair](TROUBLESHOOTING.md#new-app-profiles-are-available-repair).
For a combined bed with two addresses, settings belong to each physical bed.
Each receiver's own app settings, such as its motor count, massage or light
settings, are under **Configure > Change left side settings** or **Change
right side settings**. **Reconfigure** changes the bed type or app of
[both sides together](#combined-beds). To give one side another bed type or
app, separate the beds, Reconfigure that bed, then combine them again.

| Bed or brand | Model and remote settings |
|--------------|---------------------------|
| 7Connect | Choose the [7Connect app](beds/ativita.md#7connect) and Bluetooth address. The bed reports the available controls. |
| Adaptiq Sleep | Confirm the mattress address and allow Bluetooth pairing. [Firmness and posture presets](beds/adaptiq.md) are configured after setup. |
| Adjustable bed (Lumbar) | [Automatic, or the layout your bed uses](beds/okin-nframe.md#adjustable-bed-lumbar). |
| Adjustable bed 8.0 (QMS / Tri-mix) | [Confirm the app model and Bluetooth address](beds/ff_frame.md#adjustable-bed-80). |
| Adjustable Lift Bed | Choose the app, enter the Bluetooth address you confirmed in the app and copy the exact Bluetooth name from its device picker. Use an adapter or proxy that supplies the raw advertisement for the live receiver check. See [Adjustable Lift Bed setup](beds/motomotion.md#adjustable-lift-bed). |
| AdjustaMattress | [Choose the app, BLE model and product layout](beds/keeson.md#adjustamattress). Four models and seven layouts; the layout sets the controls. Each bed of a combined pair keeps its own. |
| AHB MyBed | Add the [base](beds/keeson.md#ahb-mybed-base) and the [mattress pump](beds/ahb-mybed.md) as separate devices. A split king has two bases to combine. |
| AI MATTRESS | Select the app and exact Bluetooth name. The live name and the [model table](beds/stareep.md#ai-mattress-models) determine the available controls. The scanner must pass through the raw advertisement. |
| Air-Pedic, Instant Comfort 1.6 and Personal Comfort 1.6 | Select the [mattress or base receiver](beds/air-pedic.md) for your app. ANM detects the port count. For REV choose whether the base has lumbar controls, and for Instant Comfort 1.6 whether it has an adjustable pillow. |
| Aireloom Adapt / React | Select the [mattress layout](beds/aireloom-adapt.md#choosing-a-profile) by width and sleeper arrangement. Use [Aireloom Remote](beds/okin-nframe.md#aireloom-remote) for a motorized base. |
| AR Connect | Choose Adjustable bed or Headboard, then the bed's actual sections. Native beds require a bond on the active Bluetooth route; headboards have their own light/routine capability read. See [AR Connect setup](beds/linak.md#ar-connect). |
| Ativitá | Choose the [Ativitá app](beds/ativita.md#ativitá) and Bluetooth address. The bed reports the available controls. |
| Ativitá Lite | Choose the [Ativitá Lite app](beds/ativita.md#ativitá-lite) and Bluetooth address. The bed reports the available controls. Choose it only for a bed you control with this older app. |
| Auping | Choose **Auping Connect app (Smart Base remote)**. The bed [reports its motors and sides](beds/auping.md#choosing-a-profile). Double beds offer Left and Right controls on one address. The Regular and Royal remotes use Wi-Fi and do not work. |
| Auto Pilot 2.0 | Select the exact [Diamond Mattress model](beds/auto-pilot-2.md#choosing-a-profile), sleeper arrangement and available sides. |
| Avanti Motion | [Choose the model shown in the app](beds/jiecang.md#avanti-motion). The model sets the motors, massage and lighting. Choose direct entry only for the address-only screen with four motors and massage. |
| Baroni | Choose the [Baroni app](beds/ativita.md#baroni) and Bluetooth address. The bed reports the available controls. |
| BedFlex | Choose **BedFlex app (adjustable bed)**. It has no other questions. See [BedFlex](beds/richmat.md#bedflex). |
| BedSense | [Layout, or the Bluetooth-name layout rule](beds/ff_frame.md#bedsense). |
| BedTech | [The exact model, or **Older BedTech controls, without a model**](beds/richmat.md#bedtech). Existing entries keep the legacy controls until you choose a model. |
| Bedtech Bed Control | Choose Bedtech Bed Control, then the layout matching the receiver or the layout selected in the app. Setup verifies the receiver's name and GATT routes. Refresh bed settings to enable RGB and timeout when the bed responds. See the [Bedtech Bed Control guide](beds/richmat.md#bedtech-bed-control). |
| Bell’Arte | Choose the [Bell’Arte app](beds/ativita.md#bellarte) and Bluetooth address. The bed reports the available controls. |
| BEREX Smart Mattress | Select the mattress address and enter the [18-character product ID](beds/smartlife.md#berex) from its label once. It selects the model, for one or two sleepers. Setup discards the ID. One receiver serves both sides. |
| Bevmarks | Choose **Bevmarks app**, then the S5-V1 or S5-V2 layout you pick in the app. Use **Reconfigure** to change it later. See [Bevmarks](beds/flexispot.md#bevmarks). |
| Beyosa | [Beyosa](beds/jiecang.md#beyosa) is a Jiecang app choice for one receiver. Enter the address from the stock app and choose its receiver service and motor layout. |
| BF / Cherish | [The exact app](beds/keeson.md#bf-and-cherish); it sets the layout. |
| Bryte Balance | [Existing local authorization input](beds/bryte.md#setup) for software 4.0 and later, registered mattress, development controls and environment. |
| BRYTE Bed & Sleep Service | [No questions](beds/bryte.md#bryte-bed--sleep-service-profile). Choose it by hand if the mattress is suggested as a Jensen bed. |
| BTvibro massage mattresses | [Choose your app](beds/btvibro.md#choosing-a-profile). It decides which controls you get. |
| Casper Base | [PRO/MAX product](beds/casper-base.md#home-assistant-setup); sleep sensors and the RCRM handset are separate entries. |
| CHEERS 5-Star Mattress | Choose the [storage bed receiver](beds/cheers-smart-bed.md#cheers-5-star-mattress) shown in the app. Setup checks it over Bluetooth. |
| CHEERS Smart Butler | The exact Bluetooth address and numeric model, or [Adjustable mattress](beds/cheers-smart-butler.md#detection--setup). |
| CHEERS Z series (BG200 and BH200) | Choose the [model](beds/cheerssleep.md#cheers-z-series-bg200-and-bh200) the bed advertises. It sets the motors and controls. |
| CHEERS Z series (Z007 to Z009) | Your [bed's model](beds/motomotion.md#cheers-z-series), filled in from its Bluetooth name when Home Assistant can see it. |
| CheersSleep | See the [setup steps](beds/cheerssleep.md#cheerssleep-profile). |
| Comfort Enhancement 3 / Comfort Plus3 | See the [setup steps](beds/okin-nframe.md#comfort-enhancement-3). |
| Comfort Enhancements | [Choose MC2/MC3/MC4/MC5](beds/keeson.md#comfort-enhancements). The layout sets the controls, massage, light and memories. Each bed of a combined pair keeps its own. |
| ComfortBase | [ComfortBase](beds/keeson.md#comfortbase-elevation-ascend-triton-regal-kd400-ss500): Confirm the Bluetooth receiver and select the model shown in ComfortBase. The model sets the third movement control and whether the light is available. Change the selection in **Reconfigure**. |
| Cosyworld Smart Control | Asks for the receiver PIN only. Motor layout and accessory controls come from each receiver's current Bluetooth capability list; see [Cosyworld Smart Control](beds/octo.md#cosyworld-smart-control). |
| Customatic / Jordan's | One question per brand: [Clarity / Jerome's / Remedy](beds/okin-nframe.md#customatic-family), [Independence](beds/okin-nframe.md#independence-customatic-demo) or [Z-Series](beds/okin-nframe.md#customatic-z-series) with its model; [Serenity](beds/okin-nframe.md#jordans-serenity), [Tranquil](beds/okin-nframe.md#jordans-tranquil) or [Restful](beds/okin-nframe.md#jordans-restful). Change an existing bed's app with **Reconfigure**. |
| Damie | Choose the [Damie app](beds/ativita.md#damie) and Bluetooth address. The bed reports the available controls. |
| Diamond Mattress | Choose **Diamond Mattress app (AF-DM05 and AF-DM06 bases)**, then the AF-DM05 or AF-DM06 layout you picked in the app. Use **Reconfigure** to change it later. See [Diamond Mattress](beds/richmat.md#diamond-mattress). |
| DoctorSleep | [Choose the model code](beds/richmat.md#doctorsleep) or use Automatic for a named receiver. QRRM and Cool Touch need a model. Use the unsaved layout for a receiver without a saved number. |
| Dorsal app / Roomi | Choose CPRN, CORN, a saved Dorsal project, or Roomi controls. Enter the exact case-sensitive code for a saved project. Roomi needs a receiver with QRRM in its Bluetooth name and accepts an optional saved code. See the [Dorsal guide](beds/richmat.md#dorsal--roomi). |
| Dream Comfort | [Choose the motor layout you picked in the app](beds/jiecang.md#dream-comfort), then whether the bed has massage and a light. |
| Dream Motion (version 2) | [Choose the motor layout you picked in the app](beds/jiecang.md#dream-motion-2), then whether the bed has massage and a light. |
| Dream Relax | [Choose the bed you picked in the app](beds/jiecang.md#dream-relax). It sets whether the bed has massage and a light. A Middle Rail and the other two beds need different commands, so the wrong choice is refused when the bed connects. |
| Dreams by Hollywood | Choose **Dreams by Hollywood app** and enter the bed's exact Bluetooth name. It selects the remote panel and the optional light, music, alarm and synchronization controls. Each receiver keeps its own name when combined. See [Dreams by Hollywood](beds/motomotion.md#dreams-by-hollywood). |
| Dunlopillo | Choose **Dunlopillo app** and select the bed's receiver. Home Assistant uses the app's [two-motor offline layout](beds/furnimove.md#dunlopillo-offline-controls). |
| Easy Rest (Richmat) | Choose **Easy Rest app · Richmat**, then confirm A8RM, A0RM or A1RM. Setup checks the complete Bluetooth name and the current connection's GATT roles. See the [Richmat Easy Rest guide](beds/richmat.md#richmat-easy-rest). |
| ENSO Sleep Control (Enso 2) | Choose the layout shown in the app. The Bluetooth name suggests a layout when it has a recognized prefix. For a generic name, Cool Touch or 209A05, choose the app’s manual layout code. Enable **Property-based Bluetooth receiver** only for receivers that use the third-service fallback. See the [Enso 2 profile](beds/richmat.md#enso-sleep-control). |
| Enwo | Choose the [bed model](beds/cheerssleep.md#enwo) the bed advertises. It sets the motors and controls. |
| ErgoBed Control | Choose the app and enter the exact Bluetooth name. The name selects the motor layout and optional controls. See [ErgoBed Control setup](beds/motomotion.md#ergobed-control). |
| ErgoBQ BED | Select the BED product ID explicitly, with optional six-byte hex serial (byte 4 = 4 selects four motors; blank defaults to two) and optional channel stamp. See [ErgoBQ BED](beds/ergobq.md). |
| ErgoGuest | Choose the [ErgoGuest app](beds/sleep-assistant.md#ergoguest) and the exact Bluetooth address of a receiver you already know is compatible and have permission to control. |
| Ergomotion 4.0 | [Exact product, or another catalog product by name and feature keys](beds/keeson.md#ergomotion-40-home-assistant-setup). |
| ErgoSportive | Choose the [remote subset](beds/sleep-assistant.md#ergosportive-subset), explicit standard or Hardware221 release, and only controls your remote offers. Sensor readings require the confirmed OldDSP normal stream; automatic firmware/model selection is unavailable. |
| Eshine | [Explicit app profile](beds/richmat.md#eshine) with a fixed head, feet, lumbar, pillow, massage and light layout. |
| eShine E2000 / E3000 / E3100 / E3101G / E5000 | [The product the app shows](beds/okin-nframe.md#eshine). E3000 and E3100 are one choice. Each bed of a combined pair keeps its own product. |
| Fafacasa (花花卡莎) | [Choose the app, then the four characters of your remote or control box](beds/richmat.md#fafacasa), or Automatic to read them from the Bluetooth name. |
| Fangchuibo (纺锤波) | Only the Bluetooth address. The [mattress](beds/fangchuibo.md#choosing-a-profile) reports whether it is set for one or two sleepers. |
| Fisiosonno | Choose the [Fisiosonno app](beds/ativita.md#fisiosonno) and Bluetooth address. The bed reports the available controls. |
| FitBed | [Single or double mattress](beds/fitbed.md#setup), and whether the app shows an adjustment speed button. Double mattresses use Left and Right controls on one address. |
| FSM Relax | Answer the [Limoss question](beds/limoss.md#home-assistant-setup) with the FSM Relax app, then its [bed/chair layout, light/massage, reversal settings and memory names](beds/limoss.md#fsm-relax). |
| FurniMove / OKIN Smart Remote | Answer the [Okin question](beds/okin-nframe.md#home-assistant-setup) with **FurniMove / OKIN Smart Remote app**, then the [exact handset ID](beds/furnimove.md); also includes a guided repair for older RF ECO BT entries. |
| Galaxy Bed Control | The product code and remote; V9RM and RNRN also ask base, standard or split head. Each bed of a combined pair keeps its own. See [Galaxy](beds/richmat.md#galaxy-bed-control). |
| GERBRSI / Sofaland | Choose the [bed or sofa model](beds/cheerssleep.md#gerbrsi-and-sofaland) the bed advertises. It sets the motors and controls. |
| Germany Motions GM Bed Control 3.0.2 | [Choose a remote](beds/richmat.md#germany-motions-gm-bed-control) by name, ZRS list or QR result. |
| GhostBed Massage Topper | Choose **GhostBed Massage Topper app**. The [topper](beds/ghostbed-topper.md) has one layout and nothing else to choose. |
| GM Bed Control | Choose **Germany Motions GM Bed Control (3.0.0)** and confirm the [four-character screen code](beds/richmat.md#gm-bed-control) from the original Bluetooth name. |
| GM Control | [The product, configuration and app side](beds/gmmotor.md#detection--setup). Sleep modules (MM or SXB) are added as their own beds. |
| Good Vibe Sleep | [The exact product, configuration or remote alias](beds/richmat.md#good-vibe-sleep); sleep sensors (RM- or HJ-) are added as their own beds. Split beds use Left and Right controls on one address; light duration and snore settings are entities on the device. |
| Haiflex | Choose the [Haiflex app](beds/ativita.md#haiflex) and Bluetooth address. The bed reports the available controls. |
| HEKA | Choose the [receiver and connection role](beds/heka.md#setup) matching the Bluetooth name and the HEKA app. |
| HILDING ANDERS | [Choose the app and confirm the Bluetooth address](beds/okin-nframe.md#hilding-anders). Home Assistant checks the selected receiver before saving. |
| HJBed | [The exact app product](beds/richmat.md#hjbed). |
| Home Zone Adjustable | Choose the app and an explicit four-character bed layout (layout picker destinations are in the same field). Its exact Bluetooth name controls the refresh interval. See [Home Zone Adjustable](beds/richmat.md#home-zone-adjustable). |
| HomeLink | [Select the electric bed](beds/homelink.md#setup), a local BlueZ adapter, the source family and an existing network address or a new device ID. Registration requires separate confirmation. |
| iBedFLEX, BlueTec, Rezet and NGmatt | The [mattress type and who sleeps where](beds/aireloom-adapt.md#ibedflex). Setup asks for the four-digit bed key only if the mattress refuses the default one. |
| iCtrl | Choose [iCtrl X1, iCtrlK1 or iCtrl B1](beds/ictrl-x1.md#choosing-a-profile). The bed reports its layout when it connects. |
| iLift, ZaoZuo, Fule, Brentwood Base, Platinum by MLILY, Dezzen, MIKA, OHKAWA, Genesis Control | [Choose your app, then the four characters of your remote or control box](beds/richmat.md#richmat-download-page-apps). Setup suggests the ones in the Bluetooth name. |
| Innova Control | Choose **Innova Control app**, then the remote layout or concrete model-picker choice. It is a different app from INNOVA. Mode tabs remain logical modes, not paired bed sides. Optional light and aroma entities require capability replies on the current connection. See [Innova Control](beds/richmat.md#innova-control). |
| INNOVA Sleep System | Choose the [bed type](beds/innova-sleep-system.md#bed-types) the app shows in its settings. It is a different app from INNOVA and Innova Control. |
| Instant Comfort | Select **Instant Comfort app** and the [air-unit or base route](beds/personal-comfort.md#instant-comfort). Air units and bases are separate devices. Base setup asks for its model; ANM V5 asks for its two- or four-channel pressure layout. Combine only two Instant Comfort base entries, each with its own model and route; the air unit stays separate. |
| INTEX Air Mattress Remote | Confirm the [model detected from the Bluetooth device](beds/intex.md). Both sides of AIRBED-10 share one pump connection. |
| iOBED | Select your app and confirm the receiver address. The [text in the mattress QR code](beds/smartlife.md#iobed) matches the last seven characters of the Bluetooth name and chooses one or two sleepers. Setup discards the code. |
| iOBED Remote, Adaptive Sleep, Auto Pilot | Select your app and confirm the receiver address. The [registration code](beds/smartlife.md#mobile-family) matches the last five characters of the Bluetooth name and chooses one or two sleepers. Setup discards the code. |
| JD Jingzao | [JD Jingzao](beds/keeson.md#jd-jingzao): Confirm the selected stock app Bluetooth receiver and choose the Normal or Plus layout shown in the app. Change the selection in **Reconfigure**. |
| Jensen / Svane | Answer the [Jensen / Svane question](beds/jensen.md#home-assistant-setup) with your app and bed: the Jensen Adjustable Sleep app with a [JMC400](beds/jensen.md) bed (then its PIN) or a [LinOn](beds/jensen.md#linon) bed, or the [Svane Remote](beds/svane.md) app with a Svane Bed or a JMC400 bed. Change an existing bed's app or bed with **Reconfigure**. |
| Jerome's C3 | [Jerome's C3](beds/okin-5a.md#jerome-c3): Choose the iFlex app manually and confirm the Bluetooth address you control with it. Setup checks the live receiver. |
| Jiecang | [App profiles](beds/jiecang.md#choosing-a-profile): choose the app ([ERGOBALANCE](beds/jiecang.md#ergobalance-dreamask), [Dream Motion](beds/jiecang.md#dream-motion-dreamotion), [Dream Motion HD](beds/jiecang.md#dream-motion-hd) or [Comfort Motion](beds/jiecang.md#comfort-motion-app)), then layout and local light/massage presence, with the transport under **Advanced**. Comfort Motion supports three layouts. The [profile tables](beds/jiecang.md#choosing-a-profile) list each app's layouts and connections. |
| JobsAI | Choose **JobsAI智能助眠床 / Jobs AI app** and mode 1 or mode 2. See [JobsAI](beds/okin-nframe.md#jobsai). |
| Kaidi | [ISleep](beds/kaidi.md#isleep): product, room number and actuator number. [Floyd Home](beds/kaidi.md#floyd-home): product 139. |
| Keeson | Answer the [Keeson question](beds/keeson.md#home-assistant-setup) with your app: [Adjustable Lite](beds/keeson.md#adjustable-lite-profile), [Simon Li / Heal Every Night / OKIN-Seating](beds/keeson.md#simon-li-heal-every-night-and-okin-seating-profiles), [INNOVA](beds/keeson.md#innova-profile), [MaxCoil Una / Dynasty Bases / Bedsense Bases / Avanti Bases / AMERICANSTAR](beds/keeson.md#ore-comfort-bed-profiles), [SIALIY](beds/keeson.md#sialiy), [芝华仕 (CHEERS Bluetooth Bed Remote)](beds/keeson.md#芝华仕-cheers-bluetooth-bed-remote), or [Restonic BT](beds/keeson.md#restonic-bt-profiles). It then asks the app's 2M, 3M or 4M screen, or the Restonic remote style, where the app has one. |
| Keeson app family | Choose the [app and its layout](beds/keeson.md#keeson-layout-app-family). [Q-Plus](beds/keeson.md#q-plus-adjustable-remote) and [Member's Mark Base Remote](beds/keeson.md#members-mark-base-remote) also offer Both, Side A and Side B. |
| Kenko Light | Choose the [Kenko Light app](beds/ativita.md#kenko-light) and Bluetooth address. The bed reports the available controls. |
| Kenko Patto Relax | Choose the [Kenko Patto Relax app](beds/ativita.md#kenko-patto-relax) and Bluetooth address. The bed reports the available controls. |
| King Koil (SUTA) app | [One M510 control layout](beds/suta.md#king-koil-suta), explicitly selected by app; Back/Foot control, no position feedback. Combine two physical receivers for side controls. |
| King Koil Bed | Choose the [remote layout](beds/keeson.md#king-koil-bed) by its visible controls. |
| KINGKOIL King Care | Choose [S5 or S7](beds/king-care.md#choosing-a-profile), for one or two sleepers. Setup selects it from the Bluetooth name or the product code when it can. One receiver serves both sides. |
| KingKoil Smartlife | Select the mattress address and enter its 18-character registration code once. The [registration](beds/smartlife.md#setup) selects standard or COW controls. One receiver serves both sides. |
| Kingsdown SleepSmart | Choose the [pump or base](beds/air-pedic.md#kingsdown-sleepsmart) at this address. For a ZedBed base choose Epitome, Body Motion or Lifted. |
| KomfyD / ComfyDS | See the [bed setup steps](beds/kaidi.md#komfyd-and-comfyds) or [KomfyD seating](beds/kaidi.md#komfyd-seating). |
| KONFURT | Choose the [2-, 3- or 4-motor app layout](beds/keeson.md#konfurt). All layouts include light and massage; no position sensing or app inference from advertisements. |
| L2 Motion | See the [setup steps](beds/motomotion.md#l2-motion). |
| Lace Smart Bed (蕾丝智能床) | Choose [Lace Smart Bed](beds/medeli-lace.md#lace-smart-bed) if you use 蕾丝智能床. Setup asks the bed whether it has a lumbar motor. For 蕾丝智慧睡眠V8, choose [Leisi](beds/leisi.md#choosing-a-profile). |
| LACLOUD Pharaoh | Choose **라클라우드 파라오 모션케어 app (BODYFRIEND LACLOUD Pharaoh)**. Setup asks because many beds have `OKIN` in their name. See [LACLOUD Pharaoh](beds/keeson.md#lacloud-pharaoh). |
| LDFY (乐德飞翼) | Choose a single head or independent heads with a shared foot. The [LDFY](beds/mindcloud-cisleep.md#ldfy) Bluetooth receiver determines the available actions. |
| Leggett & Platt | Answer the [L&P question](beds/leggett-platt.md#home-assistant-setup) with your app: [Prodigy CE, Prodigy 2, Prodigy 2L or U Series](beds/okin-nframe.md#leggett-okin-family) sets the layout; LP Control and the L&P Adjustable Base app also name the receiver or remote. [L&P legacy](beds/richmat.md#lp-legacy-app): model, connection mode and characteristic IDs. |
| Leisi (蕾丝智慧睡眠V8) | Choose the [controls your bed has](beds/leisi.md#choosing-a-profile): back and legs, with lumbar, or with a left and right side. Setup preselects them from a known serial number. Turn on massage if the bed has it. |
| Leva Bed Remote (Leva Smart App) | Choose the model and Bluetooth receiver for each bed. See the [setup steps](beds/okin-nframe.md#leva-bed-remote). |
| Limoss | [One question](beds/limoss.md#home-assistant-setup) offers [Limoss Remote](beds/limoss.md#limoss-remote), FSM Relax, [Caresse](beds/limoss.md#caresse-limoss), [stawett Remote](beds/limoss.md#stawett-remote), [PM Control](beds/limoss.md#pm-control) and the older controls. Choose the app for its bed or chair layout, accessories and motor directions. Change an existing bed's app with **Reconfigure**. |
| Linx | See the [setup steps](beds/linx.md#setup). |
| LOGICDATA | One question for the app ([SILVERmotion / SimplicityFrame](beds/logicdata.md), [MOTIONrelax phone or tablet](beds/jiecang.md#motionrelax-phone-and-tablet), or [Sleep Smart](beds/jiecang.md#sleep-smart-air-mattress-bed) bed base or [separate air pump](beds/logicdata-sleep-smart.md)), then the app's command family, the layouts it offers, the light and the connection. Configure keeps the light; another app or layout goes through Reconfigure. |
| Longlife (朗乐福智能床) | The product, filled in from the Bluetooth name when it says it. See the [setup steps](beds/richmat.md#richmat-remote-apps-family). |
| M Line | See the [setup steps](beds/mline.md#m-line-family). |
| M-Motion Bed | Choose the [number of motors](beds/innova-sleep-system.md#m-motion-bed) picked in the app's POSITION menu. |
| Malouf / Lucid | Answer the [Malouf question](beds/malouf.md#choosing-a-profile) with your app or receiver: the [Malouf Base and Lucid Base apps](beds/malouf.md#malouf-base--lucid-base-family) ask the exact model, primary/secondary role and transport; [Dr Oz Base](beds/malouf.md#dr-oz-base) asks the Good Life model and confirmation of its Bluetooth address; the Nordic UART and FFE5 receivers ask the [layout and memory positions](#malouflucid-layout-and-memory). Change an existing bed's app with **Reconfigure**. |
| MattressPoint | Select **MattressPoint** and explicitly choose **BOX2422** (back, legs, combined) or **BOX2442** (adds head tilt and lumbar). See [MattressPoint](beds/okin-nframe.md#mattresspoint). |
| Medeli Smart Bed (美得丽智能床) | Choose [Medeli Smart Bed](beds/medeli-lace.md#medeli-smart-bed) and confirm the Bluetooth address. Setup adds lumbar controls when the bed reports three motors. |
| meise.motion | Choose the app manually, then select the Bluetooth device and layout you use in the app. Turn on light and massage controls if your bed has them. See [meise.motion setup](beds/mline.md#meisemotion). |
| Mianchong Sleep | Choose the [bed base or the AI air mattress](beds/mianchong.md#choosing-a-profile). Two bases can be combined. |
| MLILY 3.3.5 | Choose the first two characters of the Bluetooth name. See the [setup steps](beds/richmat.md#mlily-335). |
| MLILY Control | The product the app shows, or the remote. Sleep sensors (RM- or HJ-) are added as their own beds. See the [product table](beds/richmat.md#mlily-control). |
| MLILY Remote | See the [setup steps](beds/richmat.md#mlily-remote). |
| MLS Sleep | [Left or right receiver](beds/glamour.md#mls-sleep) by Bluetooth name. Add both and combine them. |
| MOBE Motion Bed | Choose **MOBE Motion Bed (MOBE 모션베드) app**. There is one layout, with back and legs. See [MOBE Motion Bed](beds/okin-soundwave.md#mobe-motion-bed). |
| Mok Planet | Choose **Mok Planet app (莫克星球, SDC100 bed)**. There is one model, with back and legs. See [Mok Planet](beds/mok-planet.md#mok-planet-app). |
| MoodBase | Choose the MoodBase app and enter its exact Bluetooth name. That name controls which motors, presets and optional features appear. Each Bluetooth receiver keeps its own name when combined. See [MoodBase setup](beds/motomotion.md#moodbase). |
| Moteck Bed Control | Choose the [remote that looks like yours](beds/moteck-bed-control.md#choosing-a-profile), T1 to T5. It decides the motors and massage controls. First hold **Settings** and **Flashlight** on the remote for 3 seconds. |
| Motion Bed | [Layout and saved app settings](beds/ff_frame.md#motion-bed), and the bed's exact Bluetooth name. |
| MotoMotion | [The exact Bluetooth name](beds/motomotion.md#motomotion), which selects the panel and its feature flags; preserve its case. |
| My Side | Choose **My Side app** and the Deep Relax Smart product (standard, with Sleep, with Coaxing, or with Coaxing and Sleep). Each receiver in a two-address pair keeps its own product choice. See [My Side](beds/richmat.md#my-side). |
| myisense | Pick the [base layout](beds/keeson.md#myisense-base) explicitly. Add the [pump](beds/myisense.md) separately for both chambers. |
| Nerum | See the [setup steps](beds/nerum.md#detection--setup). |
| Neuma By Duroflex | Choose [Queen or King](beds/neuma.md#setup) for the local adjustment timer. Both chambers share one device. |
| NipponBrasil | Choose the [NipponBrasil app](beds/ativita.md#nipponbrasil) and Bluetooth address. The bed reports the available controls. |
| Nisco / MLILY Supreme | Select the app, then its model, or **Automatic (recommended)** from the Bluetooth name. MLILY Supreme also offers six short model names and a normal-mattress option. Add the separate HJ_Bed sleep receiver for sleep sensing. Which side the app sends to is set with the `richmat_mh_control` action. See [Nisco](beds/richmat.md#nisco) and [MLILY Supreme](beds/richmat.md#mlily-supreme). |
| Nisco Base | The product, by the name and series the app shows. See [Nisco Base](beds/richmat.md#nisco-base). |
| Nowsleep, Nova & Sleep, Bed Stay, Motion Shop | The [control box](beds/nowsleep.md#detection--setup), Richmat or OKIN, filled in from the Bluetooth name when Home Assistant can see the bed. |
| OkimattMotion | [Choose the app manually and select its layout](beds/keeson.md#okimattmotion). The extended layout adds combined movement and Book. |
| Okimiki | See the [setup steps](beds/richmat.md#okimiki). |
| OKIN SleepEase / DoubleSleep | [SleepEase setup](beds/okin-nframe.md#okin-sleepease): choose the model the app shows; the bed's advertisement decides the control box type. Each bed of a combined pair keeps its own settings. |
| OKIN Smart Sleep | See the [setup steps](beds/smart-sleep.md#setup). |
| ORE Ultramatic | See the [setup steps](beds/keeson.md#ore-ultramatic). |
| OrmatekSmartBed | Choose one of 15 remotes or type its exact code. See the [setup steps](beds/okin-nframe.md#ormateksmartbed). |
| OrmatekTechnoSmart | [Techno Smart setup](beds/keeson.md#ormatek-technosmart): choose New or Lite, and the Okin or SmartBed remote. Each bed of a combined pair keeps its own. Use **Reconfigure** to change the app or model. |
| Ortho-Well | Pick the app by what the pump controls: [shoulder and pelvic zones](beds/orthowell.md#ortho-well), or the [left and right side](beds/orthowell.md#orthowell-smart). For the second, choose how the Bluetooth name starts. |
| Perdormire (普托米亚) | The iCare product shown in the app. See [Perdormire](beds/richmat.md#perdormire). |
| Plenosono | Choose the [Plenosono app](beds/ativita.md#plenosono) and Bluetooth address. The bed reports the available controls. |
| PMT | Choose **PMT (SMART CONTROL) app** and the 6-, 4- or 2-button remote layout (default 6). Use **Reconfigure** to change the layout later. See [PMT](beds/octo-star2.md#pmt). |
| Position Beds | `IPRM` or `IQRM`, filled in from the Bluetooth name when it says it. See [Position Beds](beds/richmat.md#position-beds). |
| Power Bob Base | Choose Elite, Elite SH, Ultra or Ultra SH, then Standard, Split head or Split installation. Each bed of a combined pair keeps its own product and layout. SH products can control one side, except over the Nordic connection. See [Power Bob Base](beds/richmat.md#power-bob-base). |
| PowersBedding | Choose **PowersBedding app** for its fixed two-motor screen. The Bluetooth name and manufacturer query select the receiver route automatically; each receiver in a pair keeps its own name and massage levels. See [PowersBedding](beds/keeson.md#powersbedding). |
| Probel Controle | Choose the [Probel Controle app](beds/ativita.md#probel-controle) and Bluetooth address. The bed reports the available controls. |
| Purely Sleep | Choose the PS, BT or NXPS product shown in the app. See [controls and limits](beds/richmat.md#purely-sleep). |
| Purple Powerbase | Choose the base from the [app's list](beds/reverie.md#purple-powerbase). Home Assistant finds the Bluetooth module when it connects. |
| Relax Motion | Numeric advertisement model, preserved across reconnects, and the exact app page / label language. See [setup](beds/relax-motion.md#detection--setup). |
| RelaxMag Infinity | Choose the [RelaxMag Infinity app](beds/ativita.md#relaxmag-infinity) and Bluetooth address. The bed reports the available controls. |
| Remacro | [One question for Slumberland, The Brick or Jerome's](beds/remacro.md#home-assistant-setup), offering the apps that list the model the bed advertises, or all three when none does. Reconfigure changes the app, and checks that it lists the bed's model. |
| Resident Adjustable Base | See the [setup steps](beds/okin-nframe.md#resident-adjustable-base). |
| Restonic app | Choose the **Prime**, **Lombar** or **Infinity** layout and its BLE branch independently. Both choices belong to the physical bed and are configured per side of a two-address pair. See [Restonic](beds/restonic.md). |
| Reverie | [Setup confirms the receiver](beds/reverie.md#setup-and-model-selection) from its advertised service (Protocol 110 or 108), then asks the model the app shows. Reconfigure lists both receivers. |
| Richmat | [Avocado 2.0](beds/richmat.md#avocado-20) asks which base you use (Eco V2, Eco Plus V2 or Avocado Plus Adjustable Base). [Avocado Adjustable Base (Plus)](beds/richmat.md#avocado-adjustable-base) has a fixed three-motor layout. [One question](beds/richmat.md#home-assistant-setup) for the app: [RMControl](beds/richmat.md#rmcontrol) then asks its product code and side; [Revive Control / Best Mattress / Blvd Home / HARMONY / Idealbed](beds/richmat.md#richmat-mh-apps) the app's model, or **Automatic (recommended)** from the Bluetooth name; [Avocado Eco Base / CoasterSleep / Forty Winks / Milemont / Superior / Dynasty DM9000](beds/richmat.md#classic-richmat-apps), [Luuna Rise / Power Cool Sleep System](beds/richmat.md#luuna-rise--power-cool), [Lady Americana / ACAA / STA Homecare / Zero Gravity](beds/richmat.md#lady-americana--acaa--sta-homecare--zero-gravity-family), [Jerome's power base](beds/richmat.md#jeromes-power-base), [Maxprime](beds/richmat.md#maxprime) [Dreamlab Control](beds/richmat.md#dreamlab-control) [TSS Remote](beds/richmat.md#tss-remote) and [AxisDrive Bed Control](beds/richmat.md#axisdrive-bed-control) ask for the app's layout code. The [early Richmat remote apps](beds/richmat.md#early-richmat-remote-apps) (older RMControl and Bailey's Bed Control, INNOVA, LP Adjustable Base 2.0 and W.Silver Products 1.1) ask for the layout too, and read it from the Bluetooth name when they can. [Jerome's Adjustable Base](beds/richmat.md#jeromes-adjustable-base) asks for ELEVATE 2.0, ELEVATE 2.0 SH, WAVE or WAVE SH. [Base Remote](beds/richmat.md#base-remote) asks its layout code and, for a layout with Left and Right tabs, whether the bed is one base. Without one of these apps, the [Richmat remotes](beds/richmat.md#richmat-remotes) ask the remote code. Reconfigure changes the app and lists each one by name, so an entry can switch apps or opt in to RMControl and out of it; Configure changes the app's own settings. |
| Richmat or DOCK 86 app | See the [setup steps](beds/richmat.md#richmat-420). |
| Rize Aviada app | Confirm the exact address controlled by the app. See the [receiver requirements](beds/okin-5a.md#rize-aviada). |
| Rize Beds | See the [setup steps](beds/kaidi.md#rize-beds). |
| Rize Remedy II | See the [setup steps](beds/okin-nframe.md#rize-remedy-ii). |
| RMBed / RMSmart Bed | [Choose your app, then the four characters of your remote or control box](beds/richmat.md#rmbed-and-rmsmart-bed). In RMSmart Bed, Automatic reads them from the Bluetooth name; QRRM and Cool Touch names need a number. In RMBed, Automatic is the layout that app opens by itself. If pillow and lumbar move the wrong way around, choose the entry with **(no saved number)**, or the one without it. |
| RMControl 5 | Choose the first two characters of the Bluetooth name. See the [setup steps](beds/richmat.md#rmcontrol-5). |
| RMT-Relax | Choose the [model](beds/cheerssleep.md#rmt-relax) the bed advertises. It sets the motors and controls. |
| Ronco Motion | Choose **Ronco Motion app**, then **ECONOMY (Fk9rm)** or **PREMIUM (Fk8rm)** (adds Pillow and light toggle). Layout settings belong to one physical side of a two-address pair. See [Ronco Motion](beds/richmat.md#ronco-motion). |
| ROOMI bed (S655 Plus) | Choose the S655 Plus profile and a receiver with QRRM in its Bluetooth name. No project code is needed. See the [ROOMI bed guide](beds/richmat.md#roomi-bed-s655-plus). |
| RÖWA Fernbedienung | Select the two-, three- or four-motor remote during setup or **Reconfigure**. The layout controls which motor rows appear independently of generic motor count. See [RÖWA Fernbedienung](beds/okin-nframe.md#röwa-fernbedienung). |
| Scott Living | [A (8 buttons), B (13 buttons), or C (17 buttons)](beds/keeson.md#scott-living). Existing entries default to A. The layout sets the motors and utility controls. |
| Sealy Posturematic | [Element, Ascent or Apex](beds/okin-5a.md#sealy-posturematic-app), stored per physical side. |
| Serta Motion Signature, America's Sleep Specialists | Select [Serta Motion Signature Remote and America's Sleep Specialists apps](beds/reverie.md#serta-motion-signature) for each receiver. For King, combine the two entries. |
| Shuda | Choose the [Shuda app](beds/okin-nframe.md#shuda). The profile sets the fixed head and foot layout. |
| SILVERmotion Android | Choose the LOGICDATA row, then **SILVERmotion app: SimplicityFrame bed with zero gravity and anti-snore presets**, then product type (Queen, King, Twin XL; default Queen) and **Massage controls** (default enabled). Each physical entry retains its own size and massage setting in a pair. See [SILVERmotion Android](beds/silvermotion.md). |
| SIMMONS | [Regular/inclined bed and packet format](beds/okin-nframe.md#simmons). |
| SIMMONS HK | Choose **SIMMONS HK app**. It has one remote, so there is nothing more to choose. See [SIMMONS HK](beds/keeson.md#simmons-hk). |
| SIMMONS+ | Choose **SIMMONS+ app** and the basic or full remote the app shows. Use **Reconfigure** to change it. See [SIMMONS+](beds/keeson.md#simmons). |
| Sinca Comfort Bed | Choose the receiver and motor layout from the [Sinca Comfort Bed setup steps](beds/mline.md#sinca-comfort-bed). Shared Bluetooth names and services leave the app choice to you. |
| Skye Nightstand | Choose the [iPhone app](beds/reverie.md#skye-nightstand) and the half-second or quarter-second massage panel. Home Assistant detects the receiver and third motor on connection. |
| Sleep AZ | Choose the [Sleep AZ app](beds/ativita.md#sleep-az) and Bluetooth address. The bed reports the available controls. |
| Sleep Number | [Setup confirms the transport](beds/sleep_number.md#detection) from its advertised service (Fuzion or BAM/MCR), then a Fuzion entry asks its side. Reconfigure lists both transports. |
| Sleep Sophie | Keep the exact Bluetooth name to select the [startup queries](beds/ff_frame.md#sleep-sophie). |
| SleepEvolution / W.Silver Products 3.x | See the [setup steps](beds/richmat.md#sleepevolution--wsilver-products-3x). |
| SleepMor | The product, filled in from the Bluetooth name when it says it. See the [setup steps](beds/richmat.md#richmat-remote-apps-family). |
| Sleeptone app (S5000) | [Confirm the connection](beds/okin-nframe.md#sleeptone) by checking whether the Bluetooth device name begins with `Smartbed`, including the exact capitalization. Each side can use its own connection. |
| Sleepy's Elite | [One question](beds/sleepys.md#home-assistant-setup) for the MFRM Sleepy's Elite app or the BOX15, BOX24 or BOX25 receiver. The [app profile](beds/sleepys.md#explicit-sleepys-elite-app-profile) asks the control box the app lists, for each physical receiver. Change an existing bed's app, control box or BOX25 dialect with **Reconfigure**. |
| SleepyQ (星港智能) | Choose the [lift your bed has](beds/sleepyq.md#choosing-a-profile): none, head and foot, or split heads. The app phone number is optional. The bed receives it with the clock. One receiver serves both sides. |
| Smart Air Bed | Confirm the [Bluetooth name prefix](beds/smart-zone-bed.md#smart-air-bed) of the nearby pump. The prefix sets the side and zone choices. |
| Smart Base | Choose the layout shown in the app. Refresh bed settings to check for optional light, alarm and aroma controls on the current connection. See the [Smart Base guide](beds/richmat.md#smart-base). |
| Smart Bed (Glamour) | [Left or right receiver](beds/glamour.md#smart-bed) by Bluetooth name. One receiver controls both sides, with Left and Right controls on one address. |
| Smart Bed and Smart Bed LEA | [Choose the bed type](beds/jiecang.md#smart-bed-and-smart-bed-lea) you picked in the app. It sets whether the bed has massage and a light. |
| Smart Mattress Pro | Enter the [exact Bluetooth name](beds/smart-mattress-pro.md#setup) used by 智能床垫专业版 for the MED mattress. |
| SmartBed app | The receiver, the motor count and the bed's Bluetooth name. A CB24AB receiver also asks which side of a split bed the entry controls. See [choosing a profile](beds/smartbed.md#choosing-a-profile). |
| Sofasis | Choose **Sofasis Home app (also Sofasis Home Bluetooth)** for the main unit. Additional units [appear on their own](beds/sofasis.md#setup). The furniture cannot be combined into a pair. |
| Softide | Choose the [local model and ordinary or care remote](beds/sleep-assistant.md#softide), exact Bluetooth name and sleep sensor selection. First-use massage initialization is optional and stored after completion. A/B labels never select physical Left/Right sides; Reading mode is a named preset, with no memory programming. |
| Solace / Woosa | Answer the [Solace question](beds/ff_frame.md#home-assistant-setup) with your app: HomeKobo, Sealy MotionFlex or Sweet Night, which follow the bed's Bluetooth name (HomeKobo also adds massage on QMS-MQ and QMS2 beds), or [Woosa Sleep](beds/ff_frame.md#woosa-sleep). |
| Somos / SomosBeds | See the [setup steps](beds/keeson.md#somos--somosbeds). |
| SonicSleep | See the [setup steps](beds/richmat.md#sonicsleep). |
| Sono Quality | Choose the [Sono Quality app](beds/ativita.md#sono-quality) and Bluetooth address. The bed reports the available controls. |
| Sophie | See the [setup steps](beds/ff_frame.md#sophie). |
| SS-Sleep | Your [bed's model](beds/motomotion.md#ss-sleep), filled in from its Bluetooth name when Home Assistant can see it. |
| StarCode apps | One question for the app, then its own settings. Reconfigure lists each StarCode app, so an entry can move to another without being removed. [M5X4](beds/okin-nframe.md#adjustablem5x4): control box and connection type, under **Advanced**. [M5X5](beds/starcode-m5x5.md): layout and up to three configured lift entries. [M1X12](beds/starcode-m1x12.md): layout and up to two ELEVATE accessories. |
| Stareep | Choose the [model and Stareep app version](beds/stareep.md#choosing-a-profile), then confirm that the selected address controls a standalone bed. |
| Super Colchones | Choose **Super Colchones app · Richmat**, then **AFEG302** or **AFEG350**. Choose the product printed on your bed; Bluetooth discovery cannot identify it. See [Super Colchones](beds/richmat.md#super-colchones). |
| Superior sleep | Choose **SS350** or **SS650**, then the **Exact Bluetooth name**. A case-sensitive `BLE` prefix selects the 1000 route; other named beds use Nordic UART. Each side of a two-receiver pair owns its own product/name. See [Superior sleep](beds/okin-nframe.md#superior-sleep-ss350--ss650). |
| SUTA (Intretech) | Choose the model layout (`200i`/`i200`, `500i`, `800l`, `800h`, `900i`) or **Automatic** (resolved from the Bluetooth name), and optionally enter a six-digit Bluetooth PIN for `A4:0D:BC` receivers (blank uses factory default `123456`). See [SUTA (Intretech)](beds/suta-intretech.md). |
| Sven & Son | Choose Classic (200S), Harmony (300S), Bliss (400S), Platinum (500S), or Not sure. This model selects the actuators and light control; Bluetooth names do not select it. See [Sven & Son](beds/richmat.md#sven--son). |
| Symphony Sleep Sense | Choose the product shown by the app, including Rooms To Go 2950 and 4200. SMARTBED466 suggests the control box, and the model is a separate choice. Split-Head and Kingsdown ES500-SHQ/SHK beds offer Left and Right controls. See [Symphony setup](beds/okin-soundwave.md#symphony-sleep-sense). |
| Takeda Colchões | Choose the [Takeda Colchões app](beds/ativita.md#takeda-colchões) and Bluetooth address. The bed reports the available controls. |
| TEC MOON / Shindo | Unplug the mattress unit, plug it back in and add it [within a minute](beds/tec-moon.md#setup), so setup can read its access ID. Add each side of a double mattress separately. |
| Tempur Sleeptracker-AI | Choose [this app](beds/sleeptracker.md) for ProSmart / ProSmart Air and ActiveBreeze, then the layout the app shows. The processor's own fields are under **Advanced**. Motors and massage follow the layout. Some processors report [motor positions in pulses and wireless sync](beds/sleeptracker.md#motor-positions-and-wireless-sync); premium layouts can also [move back and legs to a position](beds/sleeptracker.md#position-targets). |
| Teralife / Controle Bioquântico | No questions. Both sides share [one device](beds/teralife.md#setup). |
| Thomas Cole Sleep | Select the receiver you use in the app and confirm its layout. A recognized Bluetooth name can suggest the layout. Choose **Waist mattress only** for that accessory. Add an older HJ_Bed receiver by its separate Bluetooth address. [Thomas Cole Sleep](beds/richmat.md#thomas-cole-sleep) |
| Trinomio | Choose the [Trinomio app](beds/ativita.md#trinomio) and Bluetooth address. The bed reports the available controls. |
| trueMotion app | [Complete case-sensitive Bluetooth name](beds/suta.md#truemotion). Each receiver keeps its own name in a pair, and the left receiver selects the split editor. |
| TSC SensAI Mattress | Confirm the exact Bluetooth name. It selects the [mattress layout](beds/stareep.md#sensai-models). The bed reports its motor count and firmness format. |
| Velocity Sleep | VIP 3.0 or VIP 3.0-SH, as in the app. See [Velocity Sleep](beds/richmat.md#velocity-sleep). |
| Vibradorm | [Caresse / Werkmeister](beds/vibradorm.md#caresse-and-werkmeister), [VMAT](beds/vibradorm.md#vmat), [Froli Control](beds/vibradorm.md#froli-control), [riposa remote](beds/vibradorm.md#riposa-remote), [V-MAT Basic](beds/vibradorm.md#v-mat-basic): app, exact remote or product, and offered light settings. [Lattoflex app](beds/vibradorm.md#lattoflex): confirm the exact Bluetooth receiver and verify it using a BlueZ adapter or an active ESPHome Bluetooth proxy. |
| Vida Mais | Choose the [Vida Mais app](beds/ativita.md#vida-mais) and Bluetooth address. The bed reports the available controls. |
| Vitapur RisePro | [Choose the motor layout you picked in the app](beds/jiecang.md#vitapur-risepro), then whether the bed has massage and a light. |
| VivaSleep | Choose VivaSleep and enter the exact original Bluetooth name. It selects all motor and optional controls. Each receiver keeps its own name when combined. See [VivaSleep setup](beds/motomotion.md#vivasleep). |
| whaleSLEEP | Whether the [Bluetooth name](beds/nowsleep.md#detection--setup) starts with SmartBed and has 18 characters, filled in when Home Assistant can see the bed. |
| Yunzhimian (云智眠3.0) | Select the [Yunzhimian](beds/mindcloud-cisleep.md#yunzhimian) layout shown in the iPhone app. Only direct receivers are supported. |
| ZLEEP AI, SLEEPONE AI, SE SLEEP | Home Assistant reads the [model](beds/zleep.md#choosing-a-profile) from the Bluetooth advertisement. Choose it by its name in the app if it does not. |
| ZXA | Choose the [layout and side](beds/cnzxa.md#choosing-a-profile) shown in 众信安智能设备. |
| アシステック / Yamada | See the [setup steps](beds/keeson.md#アシステック--yamada). |
| 瑞梦思Sleep | [One mattress on its own, or the left or right one of two](beds/glamour.md#瑞梦思sleep). |

### Octo PIN

**Setting:** 4-digit PIN code

Standard OCTO reports whether PIN control is enabled, whether a PIN is set, and
whether the receiver is unlocked. Configure a four-digit PIN only when the
receiver reports one is required. Star2 uses a separate protocol and has no
Standard OCTO PIN exchange.

**How to configure:**
1. Go to **Settings > Devices & services**
2. Find your Adjustable Bed and select **Configure** (gear icon)
3. Choose **Change settings** from the menu
4. Enter your 4-digit PIN in the "Octo PIN" field

**Finding your PIN:**
- Use the PIN set in the OCTO Smart Control app; it is not the OS Bluetooth pairing code.
- If your bed works without a PIN, leave this field empty

Standard OCTO setup verifies PIN acceptance without moving the bed. A PIN the
bed requires or rejects must be entered or corrected first. An inconclusive
check can be retried, or setup can finish without it; it does not mean the PIN
is wrong. After a PIN lock challenge, the integration retries the
configured PIN once after one second. It does not use a periodic PIN timer. See
[OCTO Smart Control](beds/octo.md#pin-control).

### Jensen PIN

**Setting:** 4-digit PIN code (default: 3060)

Jensen JMC400 beds require PIN authentication for BLE control.

**How to configure:**
1. Go to **Settings > Devices & services**
2. Find your Adjustable Bed and select **Configure** (gear icon)
3. Choose **Change settings** from the menu (or a side's own settings, for a
   two-address pair)
4. Enter your 4-digit PIN in the "Jensen PIN" field

Setup asks the PIN when you choose the Jensen Adjustable Sleep app with a JMC400 bed.

**Finding your PIN:**
- Default PIN is `3060` (used if field left empty)
- Check your Jensen remote's settings menu for custom PIN

### Richmat Remote

**Setting:** Remote model code

Richmat beds have different feature sets based on the remote model. Selecting your remote ensures only supported features are shown.

| Remote Code | Features |
|-------------|----------|
| **Automatic (recommended)** | All features enabled |
| **AZRN** | Head, Pillow, Feet |
| **BT6500** | Head, Feet, Pillow, Lumbar, memory/presets, Massage, Lights |
| **BURM** | Head, Feet, Massage, Lights |
| **BVRM** | Head, Feet, Massage |
| **GGRM / HJH89** | Head, Feet, Pillow (head tilt), Lumbar, Flat, Zero G, Anti-snore, Memory, Massage, Lights |
| **VIRM** | Head, Feet, Pillow, Lumbar, Massage, Lights |
| **V1RM** | Head, Feet |
| **W6RM** | Head, Feet, Massage, Lights |
| **X1RM** | Head, Feet |
| **ZR10** | Head, Feet, Lights |
| **ZR60** | Head, Feet, Lights |
| **I7RM / HJH85 / Sleep Function 2.0** | Head, Feet, Pillow, Lumbar, Massage, Lights |
| **190-0055** | Head, Pillow, Feet, Massage, Lights |
| **L&P QRRM** | Head, Feet, Flat, Zero G, Custom 1/2 |

**Note:** The remote code is usually printed on the back of your physical remote.
A bed that advertises as `QRRM` does not identify its remote, so check the
label. The HJH89 remote, for example, prints `GGRM` beside a QR code that
encodes the same code; select **GGRM / HJH89 (Head, Feet, Pillow, Lumbar, M1,
ZG, Anti-snore, Lights, Massage)** for it.
For an L&P bed that advertises as `QRRM` and has Flat, Zero G, Custom 1, and
Custom 2 buttons, select **L&P QRRM (Head, Feet, Flat, Zero G, Custom 1/2)**. Current L&P and Richmat apps also require
a physical remote or product selection for QRRM devices. The BLE name and GATT
services do not identify that profile, so the integration cannot select it
safely on its own.

---

## Troubleshooting Tips

### Physical Remote Stops Working

This is expected when Home Assistant is connected. Most beds only support one BLE connection.

**Solutions:**
1. Set **Bluetooth connection** to "Release right after each command" where it is offered, or press Disconnect
2. With "Stay connected for a while", lower **Seconds to stay connected** to free the link sooner
3. Turn off **Read bed position** if position monitoring causes conflicts

### Commands Are Slow or Unresponsive

1. Move your Bluetooth adapter or ESPHome proxy closer to the bed
2. Check **Bed model or remote** in **Reconfigure**
3. Reduce interference from other 2.4GHz devices

### Motors Move Too Briefly

Increase **Movement per tap**. Start with +10 and test.

### Wrong Features Showing

- **Richmat beds:** Select your remote code in **Configure**
- **Other beds:** Verify motor count matches your bed's actual motors
- **Massage not showing:** Turn on **Massage controls** in **Configure**, where it is offered

---

## Single-Address Left / Right Controls

Some split beds reach both sides through one Bluetooth address, for example
Auping, Leisi, Moteck (Remote T1), Q-Plus, Rondure, SmartBed CB24AB receivers, Sleep Number Fuzion and some Keeson,
Ergomotion 4.0, Kaidi, CheersSleep, Symphony and Ultramatic beds. If the bed's
**Configure** menu offers **Add Left, Right and Both controls**, choose it to
get the same Left, Right and Both controls as two combined beds.

This keeps the existing entry, Bluetooth address, device and entity history.
**Remove Left, Right and Both controls** in the same menu turns it back, and
keeps the Bluetooth adapter and **Bluetooth connection** you chose meanwhile.
Existing entries do not change by themselves.

- Before you add Left and Right controls, the entry controls the side it was
  set up for, and sends the same commands as before.
- Some beds cannot tell which side reports a position, so their position
  feedback is off while Left and Right controls are on. The bed guide says so.
- Sleep Number BAM/MCR beds already have controls for each side and do not
  offer this.
- Beds whose commands have no side, such as the SmartBed receivers other than
  CB24AB, do not offer it.

## Split-King / Controller sync

The **Controller sync** switch sends a sync command
to the bed controller. Any resulting synchronization depends on the controller's
firmware and its existing relationship with the other frame. Turning it on does
not discover another Home Assistant bed entry or mirror commands between entries.
It does not establish a hardware pairing or replace a sync cable.

For example, the Richmat HJC9 report in
[discussion #503](https://github.com/kristofferR/ha-adjustable-bed/discussions/503)
found that enabling the switch on both frames did not make movement mirror.
Use Home Assistant's paired-bed controls for two independently controlled frames.

### State and Availability

The switch is exposed only when the selected controller supports it and is
**disabled by default**. Where the bed reports its sync setting, the switch shows
it; otherwise it shows the last successful on or off request, and it can be
unknown after a reload. Neither state confirms that both frames move together.
Physical-remote changes may not be reflected, and a toggle-only controller cannot
reliably enforce a requested on/off state. Do not assume that reloading Home
Assistant resets the bed's own sync setting.

To enable it, open **Settings > Devices & services > Adjustable Bed**, select the
bed, and enable **Controller sync** under **Entities**.

### Two Independent Frames

Add each frame as its own Adjustable Bed entry and confirm that each controls
only its intended side. For compatible entries, start **Add Integration >
Adjustable Bed**, then choose **Combine two beds into one (Dual Bed)** and select
Left and Right. The resulting parent device provides
combined controls; the child devices provide side-specific controls. The card
also offers Left/Both/Right selection. This does not require Controller sync.

Each receiver keeps its own **Bluetooth connection** setting. Selecting one
side does not disconnect the other, and Both can operate the two receivers
concurrently. This also applies to OCTO/Star2 pairs. If the active adapter
reports that the second link exhausted its connection slots, the pair falls
back to switching between the receivers one at a time for that runtime. A
receiver that no connectable adapter or proxy can currently see does not
trigger this, even though Home Assistant reports it with the same
connection-slot error.

The wizard checks protocol and motor-layout compatibility. Some controllers need
a successful connection first to discover their capabilities. One-motor OCTO
TV/bed lifts remain standalone. Combined controls use capabilities shared by both
sides; side-specific controls retain each side's own features. For two receivers,
they include each app button both sides have, except buttons that ask for
confirmation and controls for one half of a receiver.

For two receivers, open **Configure > Change left side settings** or
**Change right side settings** to adjust its adapter, Bluetooth connection, Movement per tap and its own app's
settings.
These changes apply only to the selected receiver, without separating the bed. **Change settings**
retains the shared form; changed values there apply to both receivers.
The card's **Both** view also offers each receiver's Connect and Disconnect
buttons next to its connection status.

On concurrent two-receiver OCTO pairs, holding Back or Legs in **Both** uses
one-second timed movement windows for both receivers, each at its own existing
command cadence. This avoids waiting out the slower receiver's configured pulse
after the faster one has finished. Releasing the control or selecting Stop
cancels both sides. Single-side controls, discrete button presses, other motors,
and explicitly sequential pairs keep their existing movement behavior. Commands
and cleanup remain bounded; connection delays and brief cleanup gaps can still
occur, and simultaneous physical movement is not guaranteed.

Beds whose extra controls require live discovery, including Sleepy's BOX25,
can also be combined. Each such side must connect during paired setup, including
after a Home Assistant restart or integration reload. Otherwise setup retries
instead of loading with missing controls. During conversion, the original
standalone entries remain intact until this check succeeds. Once loaded, an
ordinary disconnect does not remove the side's controls. Beds with saved or
offline-safe capabilities still support setup with one side unavailable.

Existing side entity IDs, device IDs, names, areas, and history are retained when
combining entries. To undo it, choose **Separate into two beds** in the pair's options;
the side entries are restored and combined controls are removed. Update any
automation that targeted the combined controls.

Use the [service targeting rules](SERVICES.md#targeting-a-bed-or-side) for
automations. A child device defaults to its side; a parent defaults to both.

#### Swapping left and right

If you picked the sides the wrong way round, open **Configure > Swap left and
right** on the combined bed. The two receivers trade sides without being
separated or set up again:

- **Changes sides:** the card's left and right, `side` in actions, **Change left
  side settings** and **Change right side settings**, and the **Move left to
  match right** and **Move right to match left** buttons. An action with
  `side: left` moves the other bed after the swap. An action that names both a
  side's device and its old `side` is refused until you change the `side`.
- **Stays with each bed:** its entities with their entity IDs, custom names,
  history and areas, its device, app, settings, Bluetooth bond and adapter, and
  its calibration and saved positions. An automation that uses an entity or a
  side's device keeps moving the same bed. An entity ID that contains `left` or
  `right` keeps that word, so rename it if you want it to match.
- **Device names:** a device name with the word "left" or "right" follows the
  swap, so "Bed left" becomes "Bed right". Other names stay.

A running movement stops first, both beds reconnect, and other open settings and
repair dialogs for the Dual Bed close. If the bed cannot start with its sides
swapped, the old sides come back. Swap again to undo it.

The option is not shown for a bed with one Bluetooth address, where left and
right are part of the bed's own commands. It is also not shown for Aeroflex,
TrueMotion, Tempur Relax Control and AA Control My Bed pairs, where the app gives
the left receiver a role of its own, or for Smart Bed (Glamour), MLS Sleep and
瑞梦思Sleep pairs, whose receivers are made for one side. To change those, separate
the beds and combine them again.

If a sync cable or the bed's firmware already makes either frame control both
sides, keep a single entry rather than combining those frames as independent
sides.

### Keeping Two Standalone Entries

You can instead use a script or automation to send an action to both entries.
For example, this script raises both back motors using their existing movement
actions. Replace the example entity IDs with your own:

```yaml
alias: Raise both bed backs
sequence:
  - parallel:
      - action: cover.open_cover
        target:
          entity_id: cover.left_bed_back
      - action: cover.open_cover
        target:
          entity_id: cover.right_bed_back
```

This runs each cover's normal movement action; it does not make movement
continuous or synchronize positions. To stop, call `cover.stop_cover` targeting
both covers. Unlike the paired-bed controls, this simple script does not stop
the other side automatically if one side fails.

---

## Next Steps

- **Having connection issues?** See [Troubleshooting](TROUBLESHOOTING.md)
- **Want to know more about your bed?** Find its guide in the [documentation index](README.md#bed-guides)
- **Setting up Bluetooth?** See [Connection Guide](CONNECTION_GUIDE.md)
- **Changing the card's graphics or opening it in a dialog?** See [Graphics and dialog](DASHBOARD_CARD.md#graphics-and-dialog)
