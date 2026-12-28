# Set up your bed by model

**Start with the box the phone talks to.** Check the label where the motor
cables meet, any small plug-in receiver, and the name of the app that actually
controls this base. A retail name can cover several different boxes. If the
bed already works in Home Assistant, keep that setup.

| What do you have? | Where to start |
|---|---|
| Only a handset, or nothing shows up | [Check for Bluetooth and add-on receivers](#does-this-base-have-bluetooth) |
| Two halves, or several beds with the same name | [Identify each side](#one-bed-or-two) |
| Bed Control, TD4, TD5, BLE2LIN, Vindö, AR Connect | [LINAK](#linak) |
| Sleep Number, SleepIQ, FlexFit, Climate360 | [Frame button or pump](#sleep-number) |
| LP Control, LP Comfort, Prodigy, Mattress Firm 700 | [Leggett & Platt](#leggett--platt) |
| OKIN, Clarity, Remedy, Nectar, Ashley, Customatic, Independence, RF ECO BT | [Match the box and watch its light](#okin-and-related-bases) |
| FurniMove, OKIN Smart Remote, Dunlopillo | [Find the handset ID and activation screen](#furnimove-and-dunlopillo) |
| Paramount Bed Operation (ベッド操作) | [Check the type of handset](#paramount-bed-operation) |
| Rize Beds or ISleep asking for a room | [Kaidi room assignment](#rize-beds-and-isleep) |
| RÖWA, RUF, SILVERmotion, Vibradorm, Auping, IPROXX | [Match the app and remote](#european-remotes) |
| OCTO, Micro 2, MC2, Brick 1, CosyLift | [Match the receiver shape](#octo-and-cosylift) |
| HEKA, Smartrest, Mok Planet, ZLEEP AI, SLEEPONE AI, SE SLEEP | [Find the frame or mattress](#frame-mattress-or-accessory) |
| Serta, Ergomotion, Purple, Tempur, Sleeptracker, TiMOTION AHF | [Check the adapter or processor](#adapters-and-processors) |
| Richmat, GM, MLILY, SUTA, ErgoBQ and other apps | [Choose the right controls](#when-the-bed-connects-but-the-controls-look-wrong) |
| Paired on a phone or changing proxies | [What to check in Home Assistant](#before-you-pair) |

For other models, find the app in [Supported beds](../README.md#supported-beds)
and open its guide. A pairing sequence below applies only to the equipment
listed beside it. Check the illustrations in your own manual before using a
button, especially one marked **Reset**.

## Before you pair

1. **Get Home Assistant ready.** Open **Settings → Devices & services → Add
   integration → Adjustable Bed**. Keep the Bluetooth adapter or an
   [active proxy](CONNECTION_GUIDE.md) near the bed, with a free connection
   slot. Moving your phone closer only helps if it is the device connecting.
2. **Release the connection.** Close the bed app on every nearby phone and
   tablet, including an old phone. Disconnect any other system controlling
   the bed. Give the handset a few seconds to let go. Try connecting once
   before unplugging anything.
3. **Choose your receiver.** Select the discovered bed or **Set up by app or
   remote**. Use **Scan again for beds** during the pairing window. If you
   know the exact device, **Pick any Bluetooth device** lets you choose it
   first. **Browse unsupported Bluetooth devices** helps when HA sees a
   signal it cannot identify. A nearby device with a strong signal can be
   something else entirely.
4. **Let HA pair if asked.** When the light or button below indicates that
   the receiver is ready, choose **Pair now** and **Submit** if offered.
   A Bluetooth bond belongs to the adapter or proxy that made it. A phone's
   pairing does not carry over. Keep using the same adapter or proxy and
   check which one actually connected. If HA offers a working existing
   bond, keep it.

If the bed is moving, wait until it stops. Leave power on during an update.
Only disconnect power when your model calls for it and you can do so safely.
Keep clear of moving parts. Never move a bed to find out which device it is.

## Does this base have Bluetooth?

A working wireless remote, a 2.4 GHz label, a blue light or a speaker that
pairs with your phone does not establish Bluetooth Low Energy (BLE) **bed
control**. A missing scan result can also mean that another app is connected,
the pairing window closed or a plug-in module is missing.

| Label or combination | What to check |
|---|---|
| **Beco Ultra Move**, Betronic **MC2** | Look for the separate **Micro 2 App** receiver, article **006966**. Choose [OCTO Smart Control](beds/octo.md) for that module. An RF handset can work alongside it. |
| **Dreams Sleepmotion**, **SUTA-B202B**, WLT8016_S106 | Choose [SUTA Smart Home](beds/suta.md#choosing-a-profile) and keep the full Bluetooth name, including the final letter. A connection was reported. Movement remains unconfirmed. Other Sleepmotion models vary. |
| **Keeson MC120PR** (JLDP.15.020.001) with Motion Air **RF365B** (JLDK.26.04.06) | With no separate BLE receiver identified, treat this combination as handset-only. The blue light and a similar-looking Jerome’s base do not establish compatibility with any Jerome’s app. Check for an optional module with the supplier. |
| **Germany Motions TWINMOT T5-BLACK** | RF handset only. A label shared with T5-GREEN cannot settle that model. T6-Advanced has an app option. |
| **Mulin MLKZWX018-C1** with **MLSK28-D3**, or iBoxspring iExclusive **BoxPower RF HJA1RF** | The reported combinations use the radio handset. Check for a separate BLE module before trying any app profile. |
| **GhostBed** Costco Split King with two Luxury bases and **CB.15.22.02A L** | A pair with this equipment was supplied without Bluetooth. [CB1522 options](https://www.okinamerica.com/products/bedding/control-box/cb1522/) vary. Check each base for a fitted Bluetooth option or an external receiver. |

If your exact configuration has only a radio handset, a Bluetooth proxy
cannot add phone control. Ask the supplier whether a compatible BLE receiver
exists for that control box. Leave motor and sync cables in place.

## One bed or two?

- **Two independently controlled bases.** Match each receiver to its printed
  name or ID. If both look alike, open the pairing window on just one at a
  time. Name each side as you add it. When both entries work independently,
  use [Combine two beds into one (Dual Bed)](CONFIGURATION.md#split-king--controller-sync)
  if offered.
- **One receiver with separate side controls.** Add it once. On supported
  devices **Configure → Add Left, Right and Both controls** exposes the sides.
  Some beds, including older Sleep Number MCR, already have them.
- **Two bases synchronized by the manufacturer.** A handset that moves both
  does not tell you how many Bluetooth receivers there are. If the app and
  manual show one synchronized system, keep it that way. Leave the sync cable
  in place and avoid adding the same receiver twice.

## LINAK

For **Bed Control** or **Bed Connect**, prepare the HA adapter or proxy first.
If a new adapter can see the bed but the bed refuses it, check the drive label.

1. Put only the intended drive into pairing mode. The [Bed Control guide](https://assets.linak.com/asset/590184044899/document_stcobt1p5h44b1j52sp7i1m16o?content-disposition=inline#page=11)
   gives **1 minute** without power. When adding another device to a TD4 or
   TD5 with built-in Bluetooth, wait **2 minutes** instead.
2. Restore power. Connect or select **Check again** in HA while the under-bed
   light flashes, within **3 minutes of power returning**. If a proxy shares
   the outlet it needs time to start too.
3. **Leave the already paired remote alone on both halves.** A key press can
   end pairing early. Repeat the same precautions for the second independent
   drive. If both the handset and the app connection are new, set up the
   handset first as the drive manual describes.

Keep using a working adapter or proxy if you can.
[TD4 Standard](https://assets.linak.com/asset/590184044899/document_u3ehnhkefp323asbtfq0ldmk45?content-disposition=inline#page=21),
[TD4 Advanced](https://assets.linak.com/asset/590184044899/document_uadb7vk6k97u93h5ghl180as56?content-disposition=inline#page=21),
[TD5 Standard](https://assets.linak.com/asset/590184044899/document_743aic1e094bp87vbhocsped00?content-disposition=inline#page=21)
and [TD5 Advanced](https://assets.linak.com/asset/590184044899/document_o50ja3e9od6e11d2k13n6t716k?content-disposition=inline#page=21)
remember up to **eight devices per drive**. Pairing a ninth removes the
oldest pairing.

For a clear **BLE2LIN002** plug-in adapter, check that it is seated and
powered. Allow about 10 seconds for blue flashing, then look for the ID after
`BLE2LIN` during the 3-minute window. An older adapter may have been renamed.
For the original **Vindö** app, check the Bluetooth stick at the back of the
frame. The voice-control edition has a different app. See [LINAK](beds/linak.md).

For [AR Connect](beds/linak.md#ar-connect), choose **Adjustable bed** for
the base. Its setup shows one minute without power. Follow the window above
for the LINAK drive. The button on the side of a **Headboard** is for a
different Bluetooth device.

## Sleep Number

Close SleepIQ or Sleep Number on all phones. Check power to the pump and the
connection to the adjustable base. For a **Fuzion** setup that needs pairing,
match your hardware to [Sleep Number’s button photos](https://support.sleepnumber.com/hc/en-us/articles/360000163334-Connect-Your-Sleep-Number-Smart-Bed-to-Wi-Fi).

| Where the system pairs | What to do |
|---|---|
| **FlexFit adjustable base or Climate360** with a frame button | Hold **Favorite** on the side of the frame near your hip. Release when the light flashes **blue**. |
| **Pump** on the mattress-only, Integrated Base, Foundation or adjustable base with remote pictured in the guide | Hold **Pair** on the pump until the indicator flashes **yellow**. |

Return to HA at that point. The manufacturer's Wi-Fi steps are separate.
Pairing alone cannot tell you which bed features are installed.
Let HA check the receiver. Older **BAM/MCR** systems, including some i8 and
360 FlexFit 2 beds, connect without an OS Bluetooth bond. Check the selected
side on split bases. See [Sleep Number setup](beds/sleep_number.md#detection).

## Leggett & Platt

**LP Comfort Connect (Gen2).** If an existing phone still connects, try
**Pair Another Phone** in LP Control or **Settings → Change Bed Settings →
Re-enable Pairing Mode**. In [LP Comfort](https://lpadjustablebeds.com/document/load/293-0047.pdf#page=6), hold the Bluetooth icon
on Controls to find connection settings. Use the option to reopen pairing if
present, close the app and connect from HA within **2 minutes**. **Connect
New Bed** is for a different receiver.

If the option is missing, follow the [Gen2 power instructions](beds/leggett-platt.md#gen2-variant)
for any backup batteries in the power supply. After restoring power, listen
for a chime and pair while the light underneath pulses blue. This base can
allow just one connection. Leave that opportunity for HA instead of opening
a scanner to test it.

| Other receiver | How to tell when it is ready |
|---|---|
| [Prodigy CE](https://lpadjustablebeds.com/document/load/prodigy-ce-app-guide-1.pdf#page=2) | Follow the manual for removing backup batteries from the power supply. Leave the base unplugged **3 to 5 minutes**. After power returns the under-bed light stays on for a minute. Connect during the **next minute** while the control box flashes blue. |
| [Mattress Firm 700, 2016 Ultra Series guide](https://mattfrmtraining.com/product-sheets/700/700-AppUserGuide.pdf#page=2) | With backup batteries out per the manual, disconnect for **at least 1 minute**. Pair as soon as the blue light flashes, within **2 minutes of restoring power**. |
| [LP Control](https://lpadjustablebeds.com/document/load/293-0076.pdf#page=1) with a Richmat box | Check the supplied handset already works, set it aside and close LP Control on other devices. The handset can be unavailable while the app holds the link. |

Keep the app and remote layout for your model. The CE countdown does not
apply to every Prodigy, U Series or LP Control receiver.

## OKIN and related bases

**Read the model suffix and app name first.** On some boxes **PAIR** only
teaches the handset. On others two short presses start a handset phase and
then a Bluetooth phase. Choose the matching row before pressing anything.
A Bluetooth window lets HA connect. Whether it also needs a saved bond is
a [separate question](CONNECTION_GUIDE.md#beds-requiring-bluetooth-pairing).

| Receiver and manual | First connection |
|---|---|
| OKIN [Clarity II-O](https://cdn.shopify.com/s/files/1/2516/1540/files/Rize_Clarity_II-O_App_Guide_10.31.19.pdf?v=1592933699#page=3) or [Remedy II](https://cdn.shopify.com/s/files/1/2516/1540/files/Rize_Remedy_II_App_Guide_10.31.19.pdf?v=1592933698#page=3) | Press **PAIR twice on the control box** or disconnect and restore power. Blue changes to green after about 20 seconds. Connect within **60 seconds of green**. |
| OKIN [Mattress Firm 900-O](https://cdn.shopify.com/s/files/1/2516/1540/files/Mattress_Firm_900_-_O_Owners_Manual_2021.pdf?v=1643052834#page=14) (MA004MF02), [Aviada-O](https://cdn.shopify.com/s/files/1/2516/1540/files/Rize_Aviada_Owner_s_Manual_04.06.21.pdf?v=1617978100#page=14) (MA004AV01), [Contemporary III-O](https://cdn.shopify.com/s/files/1/2516/1540/files/Rize_Contemporary_III_Owner_s_Manual_04.06.21.pdf?v=1617978100#page=14) (MA004CO01 or MANS505) | Check for an OKIN serial number. Disconnect and restore power as the base manual directs. Blue normally lasts about 20 seconds. Connect during the **60 seconds of green**. |
| [Nectar Move NECFL03](https://linqcdn.avbportal.com/documents/2fe475c1-871e-47a0-9dc8-577b2f719e3a.pdf#page=15) with **OKIN-BLE** | Press **PAIR twice** on the box or restore power. Connect within a minute of green. STAR25 and [Resident Adjustable Base](beds/okin-nframe.md#resident-adjustable-base) are different choices. |
| [Rize Home, Remedy III](https://cdn.shopify.com/s/files/1/2516/1540/files/2023.07.19_Adjustable_Base_Remedy_III_Owner_Manual.pdf?v=1690401396#page=18) or Contemporary IV with the matching box, [Superior Sleep SS350 or SS650](https://cdn.shopify.com/s/files/1/2516/1540/files/Superior_Sleep_Mobile_App_Guide_08.30.23.pdf?v=1701375286#page=3) | Press **PAIR twice** on the control box or restore power. Connect when blue changes to green, usually after about 20 seconds. Use the light as the cue for these boxes. |
| [Customatic Clarity, Jerome's C or Remedy](beds/okin-nframe.md#customatic-family) | Only for the matching app and Bluetooth control box, press **PAIR twice on the box** if missing, then scan again. A Jerome's label alone is insufficient. Check [handset-only combinations](#does-this-base-have-bluetooth) first. |
| [Independence CUSIN02](https://customaticparts.com/manuals/CUSIN02.pdf#page=18) | Disconnect and restore power. When the light turns from blue to green, normally after 20 seconds, connect within **60 seconds**. Look for `OKIN` followed by six digits and select [Independence app](beds/okin-nframe.md#independence-customatic-demo). |
| **iFlex** on Clarity II, Aviada, Contempo III, Power Bob or Mattress Firm 900 | Match the **full iFlex name or number** inside the manual or on the sticker. Close the app on other phones. The handset may be unavailable while connected. Skip the OKIN light sequence. |
| **Ashley** M5X4, M5X5 or M1X12 | Check the exact app. Look for **Star** with AdjustableM5X4 and **STAR25** on the documented AdjustableM5X5 and Adjustable Comfort editions. An M1X12 booklet naming ISleep leads to [room setup](#rize-beds-and-isleep) instead. |
| [Hästens RF eco BT](https://www.hastens.com/on/demandware.static/-/Library-Sites-Hastens_shared_library/default/dwd6455307/product-care/EN_Adjustable_UserManual_210x210_2020.pdf#page=8) with **separate** Pairing and Reset buttons | Press **Pairing** twice on the receiver under the foot end. Match the numbered OKIN device. Leave Reset alone. |
| [RF ECO BT with OKIMAT 4](https://www.dunlopillo.dk/wp-content/uploads/2017/06/RF-ECO-BT_OKIMAT-4-ka-eng-.pdf#page=5) | On the pictured box, tap Pairing twice. The first minute is for the handset. Connect when blue flashes for Bluetooth, normally the next minute. Stop if your buttons differ from the picture. |

## FurniMove and Dunlopillo

**FurniMove / OKIN Smart Remote.** Open the bed details in the working
app and copy the **handset ID**, even if you have no physical handset.
You may also find it on the back of the remote or inside its battery cover.
Choose [that exact ID](beds/furnimove.md#choosing-the-layout) in HA.
For example, two RF ECO BT receivers marked **88802** worked with different
layouts, **12234** and **82417**. If the app shows **82417**, choose it
for Back and Legs. **90167** is a different remote. Choose **00000** only
for the matching [offline two-motor controls](beds/furnimove.md#offline-table-00000)
from FurniMove's Welcome screen. It has a different Flat key.

Finding the box in a scan does not mean it will accept controls. **Only if
the original app asks you to activate the bed**, follow the pictures for
your remote.

- **FurniMove 2.2.0** shows a handset press while the bed is unplugged,
  then a second press after restoring power to the intended bed.
- **[DewertOkin Dunlopillo 2.2](beds/furnimove.md#dunlopillo-offline-controls)**
  shows **2 minutes** without power, then power on and a press of the
  illustrated handset button. [Dunlopillo Remote](beds/keeson.md#dunlopillo-remote)
  is a different app.

Close the app before connecting HA. If verification works but commands
time out, check the [Bluetooth path](CONNECTION_GUIDE.md) as well as the
ID. A nearby active proxy can help. Keep a working bond.

## Paramount Bed Operation

In HA choose [Paramount Bed Operation (ベッド操作)](beds/paramount.md#bed-operation).
If the bed disconnects for registration, let HA reconnect. **Enter registration
mode** can disconnect a working session. Pairing a phone does not pair HA.

If you also need to register the maker's app, use the **bed operation** path.
Call notifications alone do not enable control. [Paramount's guide](https://www.paramount.co.jp/cms/apli/file/family/setup_Android202508.pdf#page=6)
allows three phones per bed. On a button handset with a display, registering
a fourth phone removes the oldest registration.

- **Buttons and numeric display.** Hold **Settings** on the back for
  **3 seconds**. After the dashes, read three pairs of digits. It can take
  up to 30 seconds for the digits to appear. If Android asks you to enter a
  code, enter all six digits and tap **OK**. Only if Android shows the code
  **without an entry field**, check the digits match, confirm on the phone
  and [press **Call** (呼出) once on the handset](https://www.paramount.co.jp/cms/apli/file/family/setup_Android202508.pdf#page=12).
  Wait for **登録完了** (registration complete).
- **Touchscreen.** Press the **Settings gear and the physical top button**
  together. Select **アプリ連携 → ベッド操作アプリ → 登録**. Follow the phone
  prompts, check the codes match, then tap **ペアリング** on the handset.

Close the phone app before connecting from HA.

## Rize Beds and ISleep

A **Kaidi** receiver can belong to a local room. Check the app on the base
manual. **Rize Beds**, **Rize Home** and **iFlex** use different setup steps,
even on bases sold under the same name.

- **Already set up.** Keep the existing room and product for each receiver.
  Close the controlling app. Changing the HA room or area where a device
  appears has no effect on the receiver's room.
- **New receiver.** The [Clarity II Kaidi guide](https://cdn.shopify.com/s/files/1/2516/1540/files/2023.10.26_Mobile_App_Guide_Clarity_II.pdf?v=1701376388#page=3) uses **Scan → +Add
  Device** and a room choice in Rize Beds. If you complete that setup there,
  close the app and use the assigned room in HA. Alternatively, for a new,
  unassigned [Rize Beds](beds/kaidi.md#rize-beds) or [ISleep](beds/kaidi.md#isleep)
  receiver, choose its room during HA setup, then use **Add bed to room**
  on that device once. The connection check alone does not assign it.
- **Interrupted or timed out.** The box may already have accepted the change.
  Wait for it to appear again. Check the actual receiver and room before
  doing anything else. Do not automate or repeat **Add bed to room** on a
  timeout. If ownership is unclear, check in the original app.

## European remotes

| What you see | Which instructions apply |
|---|---|
| **RÖWA remote 1.0**, layouts HS2, HS3 or HS4 | Choose [RÖWA remote app](beds/okin-nframe.md#legacy-röwa-remote) and the matching handset. Use the older receiver's own instructions if they show a power cycle and a blue-to-green light. |
| [RÖWA Remote 1.1.0](https://play.google.com/store/apps/details?id=de.dewertokin.roewaremote) with a two-, three- or four-motor choice | Choose [RÖWA Fernbedienung](beds/okin-nframe.md#röwa-fernbedienung) in HA. Check the selected furniture in the original app, close it and scan. There is no established 30-second unplug or 3-minute deadline for this app. |
| [RUF Betten Motor](beds/okin-nframe.md#ruf-betten-motor) | Prepare one system. Unplug for **15 seconds**, then restore power. Blue flashing can take about a minute to start. Connect within **2 minutes of restoring power**. RUF Betten Motor2 is different. |
| [SILVERmotion](beds/silvermotion.md) | For the matching app, disconnect power for **20 seconds** and connect within **60 seconds** after power returns. Check which SILVERmotion setup your app uses. Keep MOTIONrelax separate. |
| [DEWERT IPROXX 2/SMP/Bluetooth](https://www.dewertokin.com/fileadmin/template/website/manuels/handschalter/EN/dewertokin-manuals-IPROXX2-en.pdf#page=24) | The corded handset provides Bluetooth. Ask care staff to enable it and, for another device, press the Bluetooth button. Look for `IPROXX` while blue flashes. Keep the prescribed movement limits. An eighth pairing can replace the oldest. See [DEWERT smart remote](beds/okin-nframe.md#dewert-smart-remote). |
| **Lattoflex Bluetooth** | Press the receiver's Bluetooth button for about a second. Look for `V-BTM_` and three digits within 30 seconds. Identify one frame at a time. |
| [Vibradorm Remote or V-MAT](beds/vibradorm.md) with the illustrated Bluetooth button | Start the search, then press **Bluetooth** on the motor control box for about a second. Leave the handset's radio pairing and channel controls alone. |
| **Auping Smart Base**, round-button handset | Press **Connect** on the back for a second. Regular and Royal handsets use a different system. |
| [Swissflex _75RF, _85RF or _95RF](https://www.swissflex.com/sites/default/files/downloads/Bedienungsanleitung%2075RF%20und%2075RF%20bridge_0.pdf#page=20) | Confirm the optional Bluetooth RF gateway is installed and powered. Match motor count and head or foot version to the frame. |

## OCTO and CosyLift

Check the **App** marking and compare the receiver with the
[three OF12 illustrations](https://www.elza.de/sites/default/files/images/downloads/Bedienungsanleitung-OF12-EN.pdf#page=18). These are alternatives. Have HA ready
to connect within **60 seconds** of the light or beep.

| Hardware | Open the pairing window |
|---|---|
| Micro 1 or Micro 2 with the small rectangular app receiver and a working handset | Hold the **two top handset buttons** together for **3 seconds**. Watch the receiver light. |
| Round receiver | Tap the **receiver button twice in under 2 seconds**. Watch for the light. |
| Sono2 with flat Brick 1 | Tap the **small side button on Brick 1 twice in under 2 seconds**. Listen for the beep. |
| [CosyLift C07685](https://cosyworld.com/media/b3/7b/1b/1699002755/cosyworld-cosy-smart-receiver-user-manual.pdf#page=2) | Check the Cosy Smart Receiver is seated in the handset socket. Press its button twice and select CosyLift while it flashes. |

**Do not hold the receiver button.** On the documented OF12 receivers a
[long press can lower the bed](https://www.elza.de/sites/default/files/images/downloads/Bedienungsanleitung-OF12-EN.pdf#page=34).
A previously set [OCTO PIN](beds/octo.md#pin-control) is a separate step.
Do not reset the receiver or re-teach a working handset to make it appear.

## Frame, mattress or accessory?

| App | What to look for |
|---|---|
| [HEKA](beds/heka.md#choosing-a-profile) | Under **Adjustable Base**, match the full **Bed Frame Model** name beginning with `L3-`, `L5-` or `L7-`. The mattress has its own receiver. |
| [Smartrest Motion Bed](beds/keeson.md#smartrest-motion-bed) | Check for `FWH` in the Bluetooth name. Match the address of the base. The Smart Lamp is a separate device. |
| [Mok Planet (莫克星球)](beds/mok-planet.md) | On the SDC100 bed, look for an `SDC` serial number and a steady green power light. Keep the HA adapter or proxy within 5 metres. |
| [ZLEEP AI, SLEEPONE AI or SE SLEEP](beds/zleep.md#smart-bed) | After power comes on, allow at least **10 seconds** for startup before scanning. Keep the Bluetooth adapter or proxy within 5 metres. Check which of the bed, mattress or pillow you selected. |

## Adapters and processors

A working handset can coexist with a missing app receiver. Look for the part
shown in your model's wiring diagram. Read the printed port name before
checking a cable. Similar plugs can have different functions.

| Model or app | What to look for |
|---|---|
| [AHF Remote](beds/timotion-ahf.md#app-setup-guidance) with a **TiMOTION TRF2** box | Bring the HA adapter or proxy close to the box. Hold **1 and 3** together on the matching handset for **5 seconds**, then scan. This combination is specific to AHF Remote. |
| **Jiecang**, **LOGICDATA** or **Progressive Sleep** with a plug-in receiver | Check the adapter is seated at **APP**. On Wave and Wave Plus follow the printed label, since diagrams can show the port in different places. Leave **SYNC** and motor sockets alone. |
| [Serta MotionPerfect III](https://manualzz.com/doc/23662189/ergomotion-serta-motion-perfect-iii-owner-s-manual) using [Serta MP Remote](beds/keeson.md#serta-mp-remote) | Match the ID on the adapter sticker. With the base flat and stopped, disconnect power for **30 seconds**. Restore power and connect during **3 minutes** of blue flashing. The light can go out after a successful connection. |
| [Sleep.8 ErgoBed 633](https://askona.ee/upload/iblock/a1d/a1df57d9ef9eee6b13b47a4bda71703a.pdf#page=19) or matching Ergomotion Element Lite | If the adapter already blinks blue, search now. Otherwise leave power off for **10 seconds**, restore it and check again. Match the full `BASE-i4` ID and the A–D picture in the [Ergomotion app](beds/keeson.md#ergomotion-app). Ergomotion 4.0 is a separate app. |
| [Purple Premium and Premium Plus](https://support.purple.com/hc/en-us/articles/15214518389261-How-do-I-pair-to-the-app-to-the-smart-base) | Check the blue power light and match the product QR if more than one base is nearby. On **Premium**, check the Bluetooth dongle is still on the splitter after linking bases. Premium Plus has different cabling. |
| **TEMPUR Zero-G Luxury Adapt AU/NZ** with Tempur ZeroG | Look for the dongle near the power-down box. Match its sticker and the A–E control style in the app. This edition uses a different receiver from Sleeptracker. |

### Tempur Sleeptracker-AI

Look for the processor and Smart Cable. The
[processor light](https://help.tempurpedic.com/hc/en-us/articles/36150633324567-What-does-the-light-on-my-Sleeptracker-AI-processor-convey) tells you what to do.

- **Solid orange** means startup. Allow about 90 seconds.
- **Alternating red and blue** means an update is running. Leave power on.
- **Flashing green** means ready for initial setup. **Solid green** is normal operation.

In [Connection Status](https://sleeptracker.com/en/help/ST00184) check the link between the remote and bed
symbols. An app can work over the cloud alone. HA needs the direct Bluetooth
connection. On a Split King, look at the [processor arrangement](https://sleeptracker.com/en/help/ST00105)
from the foot facing the head. Follow the left processor first and add the
right one only if the arrangement uses both. Use the processor ID or long
hang-tag. See [supported layouts](beds/sleeptracker.md#app-layout-and-sides).

## When the bed connects but the controls look wrong

Stop testing if an arrow moves a different section, the wrong side moves or
Stop behaves unexpectedly. Keep the working remote handy. Check the **app,
controller, remote layout and side** before choosing another profile. Use
[Reconfigure](CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed)
on the existing entry to correct the selection.

### Richmat, GM and MLILY

A name such as `QRRM` or `COOL` helps locate the physical box. It can serve
many different remotes. Use the actual four-character code in the working
app, on the remote, or in the **layout** step of the matching booklet. The
first QR often just downloads the app. See [Richmat setup](beds/richmat.md#home-assistant-setup).

| Printed edition | Layout clue |
|---|---|
| [ZREM-ADJTA-TX, SC or QN, March 2023](https://super-pedic.com/wp-content/uploads/2024/07/EADB150-Owners-Manual.pdf#page=19) | The layout QR gives **EGRM**. Check A and B on independent bases. The FQ booklet uses a different code. |
| [RMControl M455, January 2024](https://linqcdn.avbportal.com/documents/d2b1ce62-b649-4acc-8e33-516a5f0e0cad.pdf#page=6) | The lower QR gives **CORM**, with a final **M**. A [Malouf Base M455](https://cdn.shopify.com/s/files/1/0907/9665/4886/files/M455-Base_Manual.pdf?v=1766086746#page=9) uses the Malouf setup. |
| [BedTech BT6500](https://cdn.shopify.com/s/files/1/0560/3265/7541/files/owners-manual-bedtech-6500.pdf?v=1797012000#page=10) | Check **VERM** against the actual handset. Illustrations vary. Do not switch to VFRM from a picture alone. |
| [Sven & Son Classic SG-NLP300B, Model C](https://help.svenandson.com/hubfs/SG-NLP300B%20Model%20C%20manual-2024.pdf?hsLang=en#page=17) | **GERM**. The numbered 200S–500S series uses its own setup. |

- **GM Bed Control or MLILY Control, ZRS5.** Look at the center button and
  the top row. Older layouts with **TV** and **M3** use KXRM. A later layout
  with **M2**, **Zero-G** and **Anti-snore** uses CORN. If HA does not offer
  your layout for the selected app, stop and [report the exact version](GETTING_HELP.md).
  Avoid choosing a similar remote to get past setup.
- **GMControl, A6RM.** Note the full app name and version. GMControl 3.0.0
  and 3.0.2 differ from GM Bed Control 3.0.5 and 3.0.33, including the
  command for Head Up. Keep a working setup. A6RM alone cannot decide this.
- **SleepMor or Longlife with a separate C8.** Follow the app's three-part
  hardware pairing diagram only for UARM in either app or MLRM in Longlife.
  Skip it when your hardware already works. The same handset combination can
  have a different effect on another model.
- **MLILY PowerCool** on the [3.1.1 profile](beds/richmat.md#mlily-311)
  has head and foot fans with 2, 3 and 5 hour timers. An M2 Pro has different
  controls.

### More ways to identify the hardware

| App or label | What to check |
|---|---|
| **SUTA** | `SUTA-B202B` belongs to SUTA Smart Home. Names like `SUTA 200i` point to [SUTA (Intretech)](beds/suta-intretech.md#choosing-a-profile). King Koil (SUTA) is another app. After a rescan, verify the full name again. |
| **DreamSense Bed** CUSSY01, CUSSY01-SH or CUSHM01 | Match the ID on the control box or head frame. Check the colored circle inside the handset battery cover for the remote layout. |
| **MOTECK or UMEC BLE Adapter**, TBA3 or TBA4 | Copy the exact [layout and motor assignments](beds/avek.md#ble-adapter-and-umec-ble-adapter) shown under **Device Class** in the original app. Counting motors or spotting a tilt control cannot distinguish the memory layouts. |
| **Jensen Adjustable Sleep** | [JMC400](beds/jensen.md) uses the existing four-digit bed PIN. **LinON Entry** belongs to JMC400. A Jensen LinOn bed uses a different setup. |
| **Taly Sleep** | `TL-B` is a bed frame, `TL-Q` a hub. For a [hub](beds/taly.md#taly-sleep), check **Device Management → Binded Devices** for the connected bedstead. Tapping the row can offer to unbind it. A single frame can occupy either slot. |
| **Personal Comfort or Instant Comfort** | **Power-Base** controls movement. **Air Control Unit** controls the mattress pump. Compare the handset and base label with the [app's model selection](beds/personal-comfort.md#instant-comfort). |
| **Malouf Base or Lucid Base** | Use the model printed on the remote. Check whether the setup is single, split or split head. Keep the working handset paired. Use [the matching app and layout](beds/malouf.md#choosing-a-profile). |
| **King Koil Bed** | `KSBT03CK` has one head and massage. `KSBT03CL` has two heads and a shared foot. Two head controls can belong to one receiver. |
| **ErgoBQ BED** | On the matching electric-bed remote, if its setup wizard asks, hold **M1 + PAIR** for **5 seconds** to make the bed visible. Verify the [BED product and section count](beds/ergobq.md#ergobq-bed-profile). A MindLax name alone can also belong to a mattress. A timeout is no reason to unlink an account. |
| **Dreamotion Smart** | A new bed can skip special setup. Only if the matching maker app asks for it, follow its **Head Up + Foot Down** diagram until the beep and two backlight flashes. **Dream Motion** is another app. |

## Still stuck?

- **Visible on a phone only.** Check the phone is actually using Bluetooth
  for bed control, then close it. Confirm that HA has a recent sighting on
  an adapter or an active proxy that can connect. A passive scanner can see
  advertisements without being able to connect.
- **Worked until you changed adapters.** Check the Bluetooth path shown in
  HA, reopen the correct pairing window and follow the pairing repair on
  that path. A timeout by itself is no reason to erase a bond, reset a bed
  or wipe a proxy. See [Bluetooth troubleshooting](TROUBLESHOOTING.md#putting-the-bed-in-pairing-mode).
- **The remote stops responding while HA is connected.** If offered, choose
  **Release right after each command** under **Bluetooth connection**. Let
  HA disconnect before trying the handset again.
- **No matching layout or a command still fails.** Keep the app name and
  version, control-box and remote model, any add-on module, which side you
  chose, and what the lights did. [Generate a support bundle](GETTING_HELP.md#generating-a-support-bundle)
  if possible. Omit PINs and account details, and cover serial numbers and
  QR codes in any photos you share.
