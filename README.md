<p align="center">
  <img src="docs/header.png" alt="Adjustable Bed Integration for Home Assistant">
</p>

<p align="center">
  <a href="https://github.com/kristofferR/ha-adjustable-bed/releases"><img src="https://img.shields.io/github/v/release/kristofferR/ha-adjustable-bed" alt="GitHub Release"></a>
  <a href="https://github.com/kristofferR/ha-adjustable-bed/actions/workflows/validate.yml"><img src="https://img.shields.io/github/actions/workflow/status/kristofferR/ha-adjustable-bed/validate.yml?label=validation" alt="Validation"></a>
  <img src="https://img.shields.io/badge/Home%20Assistant-2026.11%2B-blue" alt="Home Assistant 2026.11+">
  <a href="https://github.com/sponsors/kristofferR"><img src="https://img.shields.io/badge/Sponsor-%E2%99%A1-ec6cb9" alt="Sponsor"></a>
</p>

<p align="center">
  A Home Assistant custom integration for controlling smart adjustable beds via Bluetooth.
</p>

## Quick Start

1. **Install** from the Marketplace: under **Settings > Marketplace**, search for "Adjustable Bed" and install it
2. **Discover** your bed automatically, or add it under **Settings > Devices & services > Add Integration**
3. **Control** your bed from Home Assistant dashboards, automations, and voice assistants!

## Features

- **Set up by app** - Pick the app or remote you use; setup asks only the questions that app needs
- **Dashboard card** - A card that adapts to your bed and loads automatically ([details](docs/DASHBOARD_CARD.md))
- **Paired beds** - Left, Right and Both controls for compatible split beds
- **Motor control** - Raise and lower the head, back, legs and feet
- **Hold to move** - On beds that move while a button is held, a held control keeps moving and stops when you let go ([details](docs/SERVICES.md#renewable-holds))
- **Several motors at once** - A standalone bed whose app moves several motors together does so here too ([details](docs/COMMAND_LIFECYCLE.md#merged-stream-for-concurrent-motors))
- **Position control** - Position sliders in degrees or percent
- **Estimated positions** - Position estimates for beds that don't report their position ([details](docs/ESTIMATED_POSITIONS.md))
- **Memory presets** - Jump to saved positions with one tap
- **Easy changes** - Switch a bed to another app or layout with **Reconfigure**, and switch back with your earlier answers ([details](docs/CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed))
- **Under-bed lights** - RGB color control on supported beds, on and off on others
- **Climate controls** - Cooling, heating and foot warming on supported beds
- **Massage control** - Adjust massage intensity and patterns
- **Position feedback** - See current angles on supported beds
- **Sleep sensors** - In bed, heart rate, breathing rate, snoring and body movement on supported beds
- **Firmness controls** - Sleep Number settings on supported beds
- **Automations** - "Flat when leaving", "TV mode at 8pm" and more

## Need Help?

| Guide | What's Inside |
|-------|---------------|
| **[Troubleshooting](docs/TROUBLESHOOTING.md)** | Connection issues, commands not working |
| **[Getting Help](docs/GETTING_HELP.md)** | Bug reports, support requests, diagnostics |
| **[Connection Guide](docs/CONNECTION_GUIDE.md)** | ESPHome proxy setup, finding your bed's address |
| **[Configuration](docs/CONFIGURATION.md)** | Settings, choosing your remote, combining and splitting beds |
| **[Dashboard Card](docs/DASHBOARD_CARD.md)** | Adding the card, compact room cards, editor and YAML options |
| **[Actions and Automations](docs/SERVICES.md)** | Movement, memory, side targeting, and bed-specific actions |
| **[Wake-up automation](docs/WAKE_UP.md)** | Import a scheduled bed raise, memory recall or saved position with optional lighting |
| **[Apple Home and Siri](docs/HOMEKIT.md)** | Raise, lower, and stop commands through HomeKit scenes or Siri Shortcuts |
| **[Brand lookup](docs/SUPPORTED_ACTUATORS.md)** | Which bed family a brand uses |

See the [documentation index](docs/README.md) for migration and developer guides.

| | |
|---|---|
| 🐛 **[Report a Bug](https://github.com/kristofferR/ha-adjustable-bed/issues/new?template=bug-report.yml)** | Broken controls, connection failures, or regressions |
| 💡 **[Request a Feature](https://github.com/kristofferR/ha-adjustable-bed/issues/new?template=feature-request.yml)** | Missing capabilities and improvements |
| 🛏️ **[Request Bed Support](https://github.com/kristofferR/ha-adjustable-bed/issues/new?template=new-bed-support.yml)** | Unsupported bed brands or models |
| 💬 **[Ask a Question](https://github.com/kristofferR/ha-adjustable-bed/discussions/new?category=help-questions)** | How to configure or use the integration |
| ❤️ **[Praise and Feedback](https://github.com/kristofferR/ha-adjustable-bed/discussions/131)** | Share your experience or say thanks |

Issues track work; Discussions host help and community conversations. You do not
need to prove a problem is a bug before reporting it. See [how reports are
handled](docs/GETTING_HELP.md#how-reports-are-handled).

<details>
<summary><b>Quick troubleshooting</b></summary>

1. **Check range** - Bluetooth adapter or proxy within ~10m of bed
2. **Disconnect other apps** - Most beds allow only one Bluetooth connection
3. **Reload integration** - **Settings > Devices & services > Adjustable Bed**, then **Reload** in the entry's three-dots menu
4. **Enable debug logs** - **Settings > Devices & services > Adjustable Bed**, then **Enable debug logging** in the three-dots menu. Reproduce the issue, then disable it to download the log

</details>

## ❤️ Support the project

Enjoying Adjustable Bed? Sponsoring its development is a lovely way to say thanks and help keep the project growing.

[![Sponsor on GitHub](https://img.shields.io/badge/Sponsor_on_GitHub-%E2%99%A1-ec6cb9?style=for-the-badge)](https://github.com/sponsors/kristofferR)

<p align="center">
  <img src="https://files.kristofferr.com/artifacts/adjustable-bed-v4-dual-controls.png?k=HdLGHefHqT2P" alt="Adjustable Bed dashboard with independent left and right positions" width="432">
</p>

## Supported Beds

Find the app you use, the remote on your bed, or the brand on the base, then
open its guide. Each guide says whether the bed has been tested.

| Family | Apps, remotes and receivers | Brands |
|--------|-----------------------------|--------|
| [Active Sleep](docs/beds/active-sleep.md) | [Active Sleep](docs/beds/active-sleep.md#active-sleep-profile) | Paramount |
| [Adaptiq Sleep](docs/beds/adaptiq.md) | Adaptiq Sleep | Swiss Sense |
| [AHB MyBed](docs/beds/ahb-mybed.md) | [AHB MyBed adjustable base](docs/beds/keeson.md#ahb-mybed-base), AHB MyBed mattress pump | A H Beard |
| [AI Bed / MPE Smart Bedding](docs/beds/ai_bed.md) | AI Bed, [MPE Smart Bedding](docs/beds/ai_bed.md#mpe-smart-bedding) | AI Bed, MPE Smart Bedding |
| [Air-Pedic and Kingsdown SleepSmart](docs/beds/air-pedic.md) | Air-Pedic Adjustable Air Bed, [Instant Comfort 1.6](docs/beds/air-pedic.md#instant-comfort-16), [Kingsdown SleepSmart](docs/beds/air-pedic.md#kingsdown-sleepsmart), [Personal Comfort 1.6](docs/beds/air-pedic.md#personal-comfort-16) | Air-Pedic, Instant Comfort, Kingsdown, Personal Comfort, ZedBed |
| [Aireloom Adapt / React](docs/beds/aireloom-adapt.md) | Aireloom Adapt / React, [iBedFLEX, BlueTec, Rezet and NGmatt](docs/beds/aireloom-adapt.md#ibedflex) | Aireloom pressure mattresses, Flex iBedFLEX Smart and Smart Pro mattresses, BlueTec, Rezet, NGmatt |
| [AirWavy](docs/beds/airwavy.md) | AirWavy | AirWavy air mattresses |
| [Alya Smart Furnishing](docs/beds/alya.md) | Alya Smart Furnishing | Alya |
| [AMINACH Basic and Platinum](docs/beds/aminach.md) | AMINACH Basic, AMINACH Platinum | AMINACH |
| [Ativitá family](docs/beds/ativita.md) | Ativitá, Sono Quality, Kenko Light, NipponBrasil, Probel Controle, Kenko Patto Relax, Fisiosonno, Bell’Arte, Takeda Colchões, RelaxMag Infinity, Vida Mais, Haiflex, Sleep AZ, Damie, Trinomio, Plenosono, 7Connect, Baroni, Ativitá Lite | Ativitá, Sono Quality, Kenko Light, NipponBrasil, Probel, Kenko Patto, Fisiosonno, Bell’Arte, Takeda, RelaxMag, Vida Mais, Haiflex, Sleep AZ, Damie, Trinomio, Plenosono, Eko’7, Baroni |
| [Auping](docs/beds/auping.md) | Auping Connect with the Smart Base remote | Auping |
| [Auto Pilot 2.0](docs/beds/auto-pilot-2.md) | Auto Pilot 2.0 | Diamond Mattress |
| [AVEK Ergo System](docs/beds/avek.md) | AVEK Ergo System | AVEK |
| [BedJet PowerLayer](docs/beds/bedjet-powerlayer.md) | BedJet PowerLayer adjustable frame | BedJet |
| [BERUN](docs/beds/berun.md) | BERUN | OKIN, Smartbed |
| [Beyond Sleep](docs/beds/beyond-sleep.md) | Beyond Sleep, [vibrasonic](docs/beds/beyond-sleep.md#vibrasonic-app) | Beyond Sleep, Vibra Sonic |
| [Bryte](docs/beds/bryte.md) | Bryte Balance S1, S2, S4 and S5, first-generation BRYTE Bed (BRYTE Bed & Sleep Service app) | Bryte |
| [BTvibro massage mattresses](docs/beds/btvibro.md) | Therapy BTvibro, Keiko BTvibro, Vida&Saúde BTvibro, KenkoLight BTvibro, mills power, Photon BTvibro, Perfect Spine BTvibro, Sol BTvibro, Olpe BTvibro, Beaumont BTvibro, Eko'7, Relaxtek BTvibro, Maca Desejo BTvibro, Ciclo do Sono BTvibro, Revigore BTvibro | Therapy, Keiko, Vida&Saúde, Kenko Light, Mills, Photon, Perfect Spine, Sol, Olpe, Beaumont, Eko’7, Relaxtek, Maca Desejo, Ciclo do Sono, Revigore |
| [Casper Base](docs/beds/casper-base.md) | Casper Base, [Casper Base remote finder](docs/beds/casper-base.md#remote-finder), [Casper Base sleep sensor](docs/beds/casper-base.md#separate-sleep-sensors-and-remote-finder) | Casper |
| [CHEERS Smart Bed](docs/beds/cheers-smart-bed.md) | CHEERS Smart Bed / 芝华仕智能床, [CHEERS 5-Star Mattress / 芝华仕5星床垫](docs/beds/cheers-smart-bed.md#cheers-5-star-mattress) | CHEERS |
| [CHEERS Smart Butler](docs/beds/relax-motion.md#cheers-smart-butler-motors) | CHEERS Smart Butler / 芝华仕智能管家, [CHEERS Smart Butler adjustable mattress](docs/beds/cheers-smart-butler.md) | CHEERS |
| [CheersSleep / EasyCtrl](docs/beds/cheerssleep.md) | CheersSleep, [EasyCtrl](docs/beds/cheerssleep.md#easyctrl), [RMT-Relax](docs/beds/cheerssleep.md#rmt-relax), [芝华仕智能床-Z系](docs/beds/cheerssleep.md#cheers-z-series-bg200-and-bh200), [博蕊斯](docs/beds/cheerssleep.md#gerbrsi-and-sofaland), [索菲尼 (Sofaland)](docs/beds/cheerssleep.md#gerbrsi-and-sofaland), [恩沃智能家居](docs/beds/cheerssleep.md#enwo) | CHEERS, CheersSleep, EasyCtrl, Enwo, GERBRSI, RMT, Sofaland |
| [CISleep, MindCloud, Yunzhimian and LDFY](docs/beds/mindcloud-cisleep.md) | CISleep, 智慧云, 云智眠3.0, 乐德飞翼 | Direct YZM P1, LDFY ECBed and OKIN receivers |
| [Customatic](docs/beds/okin-nframe.md#customatic-family) | [Clarity](docs/beds/okin-nframe.md#customatic-clarity), [Jerome's C](docs/beds/okin-nframe.md#customatic-jeromes), [Remedy](docs/beds/okin-nframe.md#customatic-remedy), [Z-Series](docs/beds/okin-nframe.md#customatic-z-series) | Customatic, Jerome's, Rize |
| [DAUPHIN SMART CONTROL](docs/beds/dauphin.md) | DAUPHIN SMART CONTROL | FJORA |
| [DewertOkin ELEVATE](docs/beds/okin-5a.md#dewertokin-elevate) | [Adjustable Comfort M1X12](docs/beds/starcode-m1x12.md), DewertOkin ELEVATE lift | DewertOkin |
| [Emma Motion](docs/beds/emma-motion.md) | Emma Remote Control | Emma |
| [Emons Motion Bed](docs/beds/emons.md) | Emons Motion Bed | Emons |
| [ErgoBQ BED](docs/beds/ergobq.md) | ErgoBQ BED | ErgoBQ |
| [Fangchuibo](docs/beds/fangchuibo.md) | 纺锤波 | Fangchuibo mattresses |
| [FitBed](docs/beds/fitbed.md) | FitBed | FitBed AI Mattress |
| [Flexispot](docs/beds/flexispot.md) | [Bevmarks](docs/beds/flexispot.md#bevmarks), Flexispot, [GhostBed](docs/beds/flexispot.md#ghostbed) | Bevmarks, Flexispot, GhostBed |
| [Flexsteel Pulse](docs/beds/okin-seating.md) | Flexsteel Pulse | Flexsteel Sonic and Rush, Okin seating and speaker receivers |
| [GhostBed Massage Topper](docs/beds/ghostbed-topper.md) | GhostBed - Massage Topper | GhostBed |
| [Glamour air mattresses](docs/beds/glamour.md) | [Smart Bed (Glamour)](docs/beds/glamour.md#smart-bed), [MLS Sleep](docs/beds/glamour.md#mls-sleep), [瑞梦思Sleep](docs/beds/glamour.md#瑞梦思sleep) | Glamour, MLS, Ruimengsi |
| [GM Control](docs/beds/gmmotor.md) | GM Control, [GM Control sleep module](docs/beds/gmmotor.md#sleep-modules) | GM Control |
| [HEKA](docs/beds/heka.md) | HEKA | HEKA electric bases and mattresses |
| [HomeLink](docs/beds/homelink.md) | HomeLink | LinkJapan |
| [Hush Base](docs/beds/hush-base.md) | Hush Base, [Hush Base remote finder](docs/beds/hush-base.md#remote-finder), [Hush Base sleep sensor](docs/beds/hush-base.md#sleep-transport) | Hush |
| [iCtrl](docs/beds/ictrl-x1.md) | iCtrl X1, iCtrlK1 and iCtrl B1 | Choose the app for receivers with `iCtrl` in the Bluetooth name |
| [INNOVA Sleep System](docs/beds/innova-sleep-system.md) | INNOVA Sleep System | INNOVA (M5W to M9RB) |
| [Intellibed Sleep Genius](docs/beds/keeson.md#intellibed-sleep-genius-old) | [Silver remote](docs/beds/motomotion.md#intellibed-sleep-genius-hhc), White remote | Intellibed |
| [INTEX Air Mattress Remote](docs/beds/intex.md) | INTEX Air Mattress Remote | INTEX |
| [Jensen / Svane](docs/beds/jensen.md) | Jensen Adjustable Sleep, [Svane Remote](docs/beds/svane.md) | Jensen, Svane |
| [Jiecang](docs/beds/jiecang.md) | [Avanti Motion](docs/beds/jiecang.md#avanti-motion), [Beyosa](docs/beds/jiecang.md#beyosa), [Comfort Motion](docs/beds/jiecang.md#comfort-motion-app), [Comfort Motion remotes](docs/beds/jiecang.md#legacy-route), [Dream Comfort](docs/beds/jiecang.md#dream-comfort), [Dream Motion](docs/beds/jiecang.md#dream-motion-dreamotion), [Dream Motion 2](docs/beds/jiecang.md#dream-motion-2), [Dream Motion HD](docs/beds/jiecang.md#dream-motion-hd), [Dream Relax](docs/beds/jiecang.md#dream-relax), [Dreamotion Smart](docs/beds/jiecang.md#dreamotion-smart), [Duroflex Wave](docs/beds/jiecang.md#duroflex-wave), [ERGOBALANCE](docs/beds/jiecang.md#ergobalance-dreamask), [Glide remotes](docs/beds/jiecang.md#legacy-route), [Lierda remotes](docs/beds/jiecang.md#legacy-route), [NeomotionF](docs/beds/jiecang.md#neomotionf), [Progressive Sleep](docs/beds/jiecang.md#progressive-sleep-a80), [Smart Bed](docs/beds/jiecang.md#smart-bed-and-smart-bed-lea), [Smart Bed LEA](docs/beds/jiecang.md#smart-bed-and-smart-bed-lea), [Vitapur RisePro](docs/beds/jiecang.md#vitapur-risepro) | Avanti, Cosmo, Dream Motion, Duroflex, Glideaway, Jiecang, LEA, LOGICDATA, NeomotionF, Vitapur |
| [Jordan's](docs/beds/okin-nframe.md#jordans-serenity) | [Jordan's Restful](docs/beds/okin-nframe.md#jordans-restful), Jordan's Serenity, [Jordan's Tranquil](docs/beds/okin-nframe.md#jordans-tranquil) | Jordan's |
| [Kaidi](docs/beds/kaidi.md) | [ComfyDS](docs/beds/kaidi.md#komfyd-and-comfyds), [Floyd Home](docs/beds/kaidi.md#floyd-home), [ISleep](docs/beds/kaidi.md#isleep), [KomfyD](docs/beds/kaidi.md#komfyd-and-comfyds), [KomfyD seating](docs/beds/kaidi.md#komfyd-seating), [Rize / Rize Beds](docs/beds/kaidi.md#apps) | Floyd, Rize |
| [Keeson](docs/beds/keeson.md) | [1500 Tilt Base](docs/beds/keeson.md#rondure), [Adjustable Lite](docs/beds/keeson.md#adjustable-lite-profile), [AdjustaMattress](docs/beds/keeson.md#adjustamattress), [AdjustaMattress (Jalon)](docs/beds/keeson.md#okincomfortbed-ⅱ-jalon), [Aging in Place / Dawn House](docs/beds/keeson.md#aging-in-place--dawn-house), [AMERICANSTAR](docs/beds/keeson.md#ore-comfort-bed-profiles), [Askona](docs/beds/keeson.md#askona), [ASSISTEC / アシステック / Yamada](docs/beds/keeson.md#アシステック--yamada), [Avanti Bases](docs/beds/keeson.md#ore-comfort-bed-profiles), [Axis Adjustable Base](docs/beds/keeson.md#axis-adjustable-base), [Bedsense Bases](docs/beds/keeson.md#ore-comfort-bed-profiles), [BetterLiving / BetterLiving2](docs/beds/keeson.md#betterliving2), [BF](docs/beds/keeson.md#bf-and-cherish), [Cherish](docs/beds/keeson.md#bf-and-cherish), [CHEERS Bluetooth Bed Remote / 芝华仕](docs/beds/keeson.md#芝华仕-cheers-bluetooth-bed-remote), [Comfort Enhancements](docs/beds/keeson.md#comfort-enhancements), [ComfortBase](docs/beds/keeson.md#comfortbase-elevation-ascend-triton-regal-kd400-ss500), [ComfortBaseForBluetooth](docs/beds/keeson.md#comfortbaseforbluetooth), [ComfortFurniture](docs/beds/keeson.md#comfortfurniture), [Cool Base](docs/beds/keeson.md#cool-base), [Dunlopillo Remote](docs/beds/keeson.md#dunlopillo-remote), [Dynasty Base A](docs/beds/keeson.md#dynasty-base-a), [Dynasty Bases](docs/beds/keeson.md#ore-comfort-bed-profiles), [Emmas Remote](docs/beds/keeson.md#emmas-remote), [Enso Remote](docs/beds/keeson.md#enso-remote), [Ergo Slim](docs/beds/keeson.md#ergo-slim), [Ergo Wellness](docs/beds/keeson.md#ergo-wellness), [Ergomotion](docs/beds/keeson.md#apps), [Ergomotion Sync](docs/beds/keeson.md#ergomotion-sync-11), [Gardaflex](docs/beds/keeson.md#gardaflex), [Glideaway Motion](docs/beds/keeson.md#glideaway-motion), [Heal Every Night](docs/beds/keeson.md#simon-li-heal-every-night-and-okin-seating-profiles), [Hestia Motion](docs/beds/keeson.md#hestia-motion), [Hugel / Motion Plus](docs/beds/keeson.md#hugel--motion-plus), [INNOVA](docs/beds/keeson.md#innova-profile), [JD Jingzao](docs/beds/keeson.md#jd-jingzao), [JunaSleep](docs/beds/keeson.md#junasleep), [Keeson remotes](docs/beds/keeson.md#base-basei4i5), [King Koil Bed](docs/beds/keeson.md#king-koil-bed), [KONFURT](docs/beds/keeson.md#konfurt), [LACLOUD Pharaoh](docs/beds/keeson.md#lacloud-pharaoh), [Leva Sleep](docs/beds/keeson.md#leva-sleep), [Lotus Slimflex III](docs/beds/keeson.md#lotus-slimflex-iii), [LUFFABENZPRO3](docs/beds/keeson.md#luffabenzpro3), [MaxCoil Una](docs/beds/keeson.md#ore-comfort-bed-profiles), [Member's Mark Base Remote](docs/beds/keeson.md#members-mark-base-remote), [Member's Mark (older Base)](docs/beds/keeson.md#base-basei4i5), [Member's Mark MMKDT](docs/beds/keeson.md#members-mark-mmkdt), [Movita](docs/beds/keeson.md#movita-ai-1000), [OkimattMotion](docs/beds/keeson.md#okimattmotion), [OKIN 13 or 15 series](docs/beds/keeson.md#okin-ffe), [OKIN Comfort Bed](docs/beds/keeson.md#okin-comfort-bed), [OKIN motion Bed (Coway)](docs/beds/keeson.md#okin-motion-bed-coway), [OKIN-Seating](docs/beds/keeson.md#simon-li-heal-every-night-and-okin-seating-profiles), [OkinComfortBed II](docs/beds/keeson.md#okincomfortbed-ⅱ-jalon), [OkinComfortBed II N](docs/beds/keeson.md#okincomfortbed-ii), [Omazz Adjusto III](docs/beds/keeson.md#omazz-adjusto-iii), [ORE Ultramatic](docs/beds/keeson.md#ore-ultramatic), [OrmatekTechnoSmart](docs/beds/keeson.md#ormatek-technosmart), [Ortho Falcon](docs/beds/keeson.md#ortho-falcon), [Ortho Titan](docs/beds/keeson.md#ortho-titan), [PowersBedding](docs/beds/keeson.md#powersbedding), [Purple](docs/beds/keeson.md#purple-variant), [Q-Plus Adjustable Remote](docs/beds/keeson.md#q-plus-adjustable-remote), [Restonic BT](docs/beds/keeson.md#restonic-bt-profiles), [ROW Control](docs/beds/keeson.md#row-control), [Scott Living](docs/beds/keeson.md#scott-living), [Serta MP Remote](docs/beds/keeson.md#serta-mp-remote), [Sherwood Bedding](docs/beds/keeson.md#sherwood-bedding), [SIALIY](docs/beds/keeson.md#sialiy), [Simon Li](docs/beds/keeson.md#simon-li-heal-every-night-and-okin-seating-profiles), [Sino and BetterLiving](docs/beds/keeson.md#sino-and-betterliving), [Sleep Harmony](docs/beds/keeson.md#sleep-harmony-variant), [SIMMONS+](docs/beds/keeson.md#simmons), [SIMMONS HK](docs/beds/keeson.md#simmons-hk), [Smartrest Motion Bed](docs/beds/keeson.md#smartrest-motion-bed), [Soflier](docs/beds/keeson.md#soflier), [Somos / SomosBeds](docs/beds/keeson.md#somos--somosbeds), [Symphony Sleep](docs/beds/keeson.md#symphony-sleep), [TEMPUR AU](docs/beds/keeson.md#tempur-au), [Tempur China](docs/beds/keeson.md#tempur-china), [Tempur Curve](docs/beds/keeson.md#tempur-curve), [Titan by Enso](docs/beds/keeson.md#titan-by-enso) | Beautyrest, BetterLiving, BODYFRIEND, Corsicana Mancini, Costco, Dawn House, Emmas, Ergo Wellness, Ergomotion, ErgoSportive, GhostBed, Glideaway, King Koil, Member's Mark, OKIN, Purple, Restonic, Rondure, Serta, Simmons, Tempur |
| [King Care](docs/beds/king-care.md) | KINGKOIL King Care | King Koil, Coway |
| [KingKoil Smartlife](docs/beds/smartlife.md) | KingKoil Smartlife, [iOBED](docs/beds/smartlife.md#iobed), [iOBED Remote](docs/beds/smartlife.md#iobed-remote), [Adaptive Sleep](docs/beds/smartlife.md#adaptive-sleep), [Auto Pilot](docs/beds/smartlife.md#auto-pilot), [BEREX Smart Mattress](docs/beds/smartlife.md#berex) | King Koil, iOBED, Adaptive Sleep, Diamond Mattress, Coway |
| [Langjue](docs/beds/langjue.md) | Alya Smart Bed, Comfort Smart Bed, [Rest Assist](docs/beds/langjue.md#rest-assist) | Langjue, Rondure |
| [Leggett & Platt](docs/beds/leggett-platt.md) | [L&P Adjustable Base](docs/beds/leggett-platt.md#home-assistant-setup), [LP Comfort](docs/beds/leggett-platt.md#lp-comfort-prodigy-hf), [LP Comfort Connect](docs/beds/leggett-platt.md#gen2-variant), [LP Control](docs/beds/leggett-platt.md#home-assistant-setup), [Prodigy 2](docs/beds/okin-nframe.md#prodigy-2), [Prodigy 2L](docs/beds/okin-nframe.md#prodigy-2l), [Prodigy CE / Prodigy 4](docs/beds/okin-nframe.md#prodigy-ce-prodigy-4), [U Series](docs/beds/okin-nframe.md#u-series) | Leggett & Platt, Prodigy Comfort Elite, Prodigy LBR, Ultra Series |
| [Leisi](docs/beds/leisi.md) | 蕾丝智慧睡眠V8 | Restonic (China) |
| [Lenart wall bed](docs/beds/lenart-wall-bed.md) | Lenart - Electric Bed Concept | Lenart |
| [Limoss / Stawett](docs/beds/limoss.md) | [Caresse](docs/beds/limoss.md#caresse-limoss), [FSM Relax](docs/beds/limoss.md#fsm-relax), [Limoss Remote](docs/beds/limoss.md#limoss-remote), [PM Control](docs/beds/limoss.md#pm-control), [stawett Remote](docs/beds/limoss.md#stawett-remote), [Stawett and older Limoss remotes](docs/beds/limoss.md#legacy-route) | Limoss, Stawett |
| [Linak](docs/beds/linak.md) | AA Control My Bed, [AR Connect](docs/beds/linak.md#ar-connect), Bed Connect, Bed Control, Carpe Diem Beds, [iloom bed control](docs/beds/linak.md#iloom-bed-control), Performance Series, Tempur Relax Control | AR Connect, Bedre Nætter, Carpe Diem Beds, Jensen, Tempur-Pedic |
| [Linx](docs/beds/linx.md) | Linx | Linx |
| [LOGICDATA](docs/beds/logicdata.md) | [MOTIONrelax](docs/beds/jiecang.md#motionrelax-phone-and-tablet), [SILVERmotion](docs/beds/silvermotion.md), SimplicityFrame, [Sleep Smart Air Mattress](docs/beds/logicdata-sleep-smart.md) | LOGICDATA, SILVERmotion, Sleep Smart |
| [LowRider](docs/beds/lowrider.md) | [iFLEX Remote](docs/beds/lowrider.md#iflex-remote), LowRider, [Power Bob Plus / Bob Remote](docs/beds/lowrider.md#power-bob-plus) | Customatic, Kingtronic, Power Bob |
| [Luna](docs/beds/luna.md) | 智眠Luna | Luna, Yuanfang |
| [M Line / Sinca Comfort Bed / meise.motion](docs/beds/mline.md) | M Line, [meise.motion](docs/beds/mline.md#meisemotion), [Sinca Comfort Bed / The Comfort Bed App](docs/beds/mline.md#sinca-comfort-bed) | M Line, meise.motion, OKIN, Sinca |
| [M-Motion Bed](docs/beds/innova-sleep-system.md#m-motion-bed) | M-Motion Bed | M-Motion |
| [M3 Ambient](docs/beds/ambient.md) | M3 Ambient | M3 Ambient |
| [Malouf / Lucid](docs/beds/malouf.md) | [Dr Oz Base](docs/beds/malouf.md#dr-oz-base), [Lucid Base](docs/beds/malouf.md#lucid-base), [Malouf Base](docs/beds/malouf.md#malouf-base), [Malouf remotes](docs/beds/malouf.md#choosing-a-profile) | Dr Oz Good Life, Lucid, Malouf, Structures |
| [Massage Mattress](docs/beds/massage-mattress.md) | Massage Mattress for iPhone (read-only) | Solex |
| [Medeli / Lace Smart Bed](docs/beds/medeli-lace.md) | Medeli Smart Bed (美得丽智能床), Lace Smart Bed (蕾丝智能床) | Medeli, Lace |
| [Mianchong Sleep](docs/beds/mianchong.md) | 眠虫睡眠 (Mianchong Sleep), bed base and AI air mattress | Ogawa |
| [Mok Planet](docs/beds/mok-planet.md) | 莫克星球 (Mok Planet) | SDC100 |
| [Moteck Bed Control](docs/beds/moteck-bed-control.md) | Moteck Bed Control for iPhone, remotes T1 to T5 | MOTECK |
| [MOTECK BLE Adapter / UMEC BLE Adapter](docs/beds/avek.md#ble-adapter-and-umec-ble-adapter) | MOTECK BLE Adapter, UMEC BLE Adapter | MOTECK, UMEC |
| [MOTECK TBA5](docs/beds/avek.md#moteck-tba5) | MOTECK TBA5, SIGMA BK | MOTECK, SIGMA BK |
| [MotoMotion](docs/beds/motomotion.md) | [Adjustable Lift Bed](docs/beds/motomotion.md#adjustable-lift-bed), [Bedgear](docs/beds/motomotion.md#bedgear), [CHEERS Z series / 芝华仕智能床Z系](docs/beds/motomotion.md#cheers-z-series), [Dreams by Hollywood](docs/beds/motomotion.md#dreams-by-hollywood), [ErgoBed Control](docs/beds/motomotion.md#ergobed-control), [L2 Motion](docs/beds/motomotion.md#l2-motion), [MoodBase](docs/beds/motomotion.md#moodbase), MotoMotion, [SS-Sleep](docs/beds/motomotion.md#ss-sleep), [VivaSleep](docs/beds/motomotion.md#vivasleep) | Bedgear, Bob Mills Furniture, CHEERS, Hollywood Bed, Leon's, MotoMotion, SS-Sleep |
| [MotoSleep / Power Bob](docs/beds/motomotion.md#motosleep-and-power-bob-family) | MotoSleep / Power Bob | HHC, Power Bob |
| [myisense](docs/beds/myisense.md) | [myisense adjustable base](docs/beds/keeson.md#myisense-base), myisense mattress pump | iSense |
| [Nerum](docs/beds/nerum.md) | Nerum | Nerum |
| [Neuma](docs/beds/neuma.md) | Neuma By Duroflex | Duroflex |
| [Nowsleep and whaleSLEEP](docs/beds/nowsleep.md) | Bed Stay (베드스테이), Motion Shop (모션샵), Nova & Sleep (노바앤슬립), Nowsleep (나우슬립), whaleSLEEP (웨일슬립) | Bed Stay, Motion Shop, Nova & Sleep, Nowsleep, whaleSLEEP |
| [OCTO Smart Control](docs/beds/octo.md) | [Cosyworld Smart Control](docs/beds/octo.md#cosyworld-smart-control), [Octo Remote Star2](docs/beds/octo.md#star2-variant-octo-remote-star2), [OCTO Smart Control](docs/beds/octo.md#standard-variant-most-common), [TV lift](docs/beds/octo.md#one-motor-tv-lift) | Cosyworld, OCTO |
| [Octo Star2 receivers](docs/beds/octo-star2.md) | [OCTO-Intelligent Home](docs/beds/octo-star2.md#octo-intelligent-home), [PMT](docs/beds/octo-star2.md#pmt), [Spirit Adaptix](docs/beds/octo-star2.md#spirit-adaptix-and-swiss-sense), [Swiss Sense](docs/beds/octo-star2.md#spirit-adaptix-and-swiss-sense) | OCTO, PMT, Spirit, Swiss Sense |
| [Okin](docs/beds/okin-nframe.md) | [Adjustable bed](docs/beds/okin-nframe.md#adjustable-bed-app), [Adjustable bed (Lumbar)](docs/beds/okin-nframe.md#adjustable-bed-lumbar), [Aireloom Remote](docs/beds/okin-nframe.md#aireloom-remote), [Amada Smart](docs/beds/okin-nframe.md#amada-smart), [BANVILLE SMART CONTROL](docs/beds/banville.md), [BicoFlex](docs/beds/okin-nframe.md#bicoflex), [Calma](docs/beds/okin-nframe.md#calma), [Comfort Enhancement 3 / Comfort Plus3](docs/beds/okin-nframe.md#comfort-enhancement-3), [DANDY HOME](docs/beds/okin-nframe.md#dandy-home), [DEWERT smart remote](docs/beds/okin-nframe.md#dewert-smart-remote), [Dunlopillo](docs/beds/furnimove.md#dunlopillo-offline-controls), [Easy Rest](docs/beds/okin-nframe.md#easy-rest), [eShine](docs/beds/okin-nframe.md#eshine), [Flex Remote](docs/beds/okin-nframe.md#flex-remote), [Froli remote](docs/beds/okin-nframe.md#froli-remote), [Grand Luxe](docs/beds/okin-nframe.md#swissflex), [FurniMove / OKIN Smart Remote](docs/beds/furnimove.md), [Harlequin adjustable mattress](docs/beds/okin-nframe.md#harlequin-adjustable-mattress), [Hästens remote](docs/beds/okin-nframe.md#hästens-remote), [HILDING ANDERS](docs/beds/okin-nframe.md#hilding-anders), [iFit](docs/beds/okin-5a.md#ifit), [Jerome's C3](docs/beds/okin-5a.md#jerome-c3), [JobsAI智能助眠床 / Jobs AI](docs/beds/okin-nframe.md#jobsai), [Leva Bed Remote](docs/beds/okin-nframe.md#leva-bed-remote), [Lucid remotes](docs/beds/okin-nframe.md#okimat), [M-Firm 900](docs/beds/okin-5a.md#m-firm-900), [Mattress Firm 900](docs/beds/okin-5a.md#mattress-firm-900--iflex), [MattressPoint](docs/beds/okin-nframe.md#mattresspoint), [Meisemobell / 마이저모벨](docs/beds/okin-nframe.md#meisemobell--마이저모벨), [Minamoto Bed](docs/beds/okin-nframe.md#minamoto-bed), [MOBE Motion Bed / MOBE 모션베드](docs/beds/okin-soundwave.md#mobe-motion-bed), [Morpheus Bed](docs/beds/okin-nframe.md#morpheus-bed), [N32 Motion Bed](docs/beds/okin-nframe.md#n32-motion-bed), [Nectar](docs/beds/okin-5a.md#nectar), [Okimat remotes](docs/beds/okin-nframe.md#okimat), [OKIN Motion Bed](docs/beds/okin-nframe.md#okin-motion-bed), [OKIN SleepEase / DoubleSleep](docs/beds/okin-nframe.md#okin-sleepease), [OKIN smart remote](docs/beds/okin-nframe.md#okin-smart-remote-21), Older ORE remotes, [OrmatekSmartBed](docs/beds/okin-nframe.md#ormateksmartbed), [Power Bob Ultra](docs/beds/okin-5a.md#power-bob-ultra), [Resident Adjustable Base](docs/beds/okin-nframe.md#resident-adjustable-base), [RF ECO BT stair lift](docs/beds/okin-nframe.md#rf-eco-bt-stair-lift), [Rize Aviada](docs/beds/okin-5a.md#rize-aviada), [Rize Clarity II](docs/beds/okin-5a.md#rize-clarity-ii), [Rize Contempo III](docs/beds/okin-5a.md#rize-contempo-iii), [Rize Home](docs/beds/okin-nframe.md#rize-home-remedy-iii--contempo-iv), [RÖWA Fernbedienung](docs/beds/okin-nframe.md#röwa-fernbedienung), [RÖWA remote](docs/beds/okin-nframe.md#legacy-röwa-remote), [RUF Betten Motor](docs/beds/okin-nframe.md#ruf-betten-motor), [Rummel remote](docs/beds/okin-nframe.md#rummel-remote), [Sealy Posturematic](docs/beds/okin-5a.md#apps), [Secret Motion Bed / 시크릿 모션베드](docs/beds/okin-soundwave.md#secret-motion-bed), [Shuda](docs/beds/okin-nframe.md#shuda), [SIMMONS](docs/beds/okin-nframe.md#simmons), [Simmons Blue](docs/beds/okin-nframe.md#simmons-blue), [Sleeptime Australia](docs/beds/okin-nframe.md#sleeptime), [Sleeptone](docs/beds/okin-nframe.md#sleeptone), [Superior sleep](docs/beds/okin-nframe.md#superior-sleep-ss350--ss650), [Swissflex](docs/beds/okin-nframe.md#swissflex), [Symphony Sleep Sense](docs/beds/okin-soundwave.md#symphony-sleep-sense), [Ultramatic Smart Bed](docs/beds/okin-nframe.md#ultramatic-smart-bed), [Vispring Remote](docs/beds/okin-nframe.md#vispring-remote), [iFit Transformer](docs/beds/okin-5a.md#ifit-transformer) | A H Beard, Amada, CVB, DewertOkin, Elda BTH / MEGAMAT, eShine, Hankook Gallery, iFlex, JobsAI, Leva, Lucid, Mattress Firm, Nectar, Okimat, Resident, Rize, Sealy, Simmons, Smartbed, Symphony ([all DewertOkin brands](docs/beds/okin-nframe.md#dewertokin-brands)) |
| [Okin CST](docs/beds/okin-nframe.md#okin-cst) | Carefree, [Independence](docs/beds/okin-nframe.md#independence-customatic-demo), Jordan's Sanctuary - O, MFirm 900 - O, Nectar Move, POWER BOB ULTRA-O, Resident Adjustable Bed, Rize Aviada - O, Rize Clarity II - O, Rize Contemporary III - O, [Rize Remedy II](docs/beds/okin-nframe.md#rize-remedy-ii), Support 挺你 科技調整床 | Jordan's, Mattress Firm, Nectar, Power Bob, Resident, Rize |
| [OKIN Smart Sleep](docs/beds/smart-sleep.md) | OKIN Smart Sleep | OKIN |
| [OKIN SmartOffice](docs/beds/smartoffice.md) | DotDesk, DeskBt, TopSky, TopSky 73P and Dot TV | OKIN, TopSky |
| [Ortho-Well air mattresses](docs/beds/orthowell.md) | [Ortho-Well](docs/beds/orthowell.md#ortho-well), [OrthoWell Smart](docs/beds/orthowell.md#orthowell-smart) | Ortho-Well |
| [Paramount](docs/beds/paramount.md) | [Bed Operation / ベッド操作](docs/beds/paramount.md#bed-operation) | Paramount |
| [Personal Comfort / Instant Comfort](docs/beds/personal-comfort.md) | [Instant Comfort](docs/beds/personal-comfort.md#instant-comfort), Personal Comfort | Instant Comfort, Personal Comfort |
| [Relax Motion](docs/beds/relax-motion.md) | Relax Motion | Relax Motion |
| [Remacro](docs/beds/remacro.md) | Jerome's, Slumberland, The Brick | Jerome's, Slumberland, The Brick |
| [Restonic](docs/beds/restonic.md) | Restonic | Restonic |
| [Reverie](docs/beds/reverie.md) | [America's Sleep Specialists](docs/beds/reverie.md#serta-motion-signature), [Mattress1st Remote](docs/beds/reverie.md#mattress1st-remote), [Purple Powerbase](docs/beds/reverie.md#purple-powerbase), [Reverie](docs/beds/reverie.md#protocol-108), [Reverie Nightstand](docs/beds/reverie.md#protocol-110-and-stk), [Reverie Pairlink](docs/beds/reverie-pairlink-sdk.md), [Reverie Remote](docs/beds/reverie.md#reverie-remote-12), [Serta Motion Signature Remote](docs/beds/reverie.md#serta-motion-signature), [Skye Nightstand](docs/beds/reverie.md#skye-nightstand) | America's Sleep Specialists, Harmoniq, Purple, Reverie, Serta, Skye |
| [Richmat](docs/beds/richmat.md) | [智能床遥控器](docs/beds/richmat.md#智能床遥控器), [ACAA](docs/beds/richmat.md#lady-americana--acaa--sta-homecare--zero-gravity-family), [Aeroflex](docs/beds/richmat.md#aeroflex), [Aeroflex Bed](docs/beds/richmat.md#aeroflex-bed), [AMERICANSTAR](docs/beds/ruf-richmat-apps.md), [Aminach Control](docs/beds/richmat.md#aminach-control), [Atlas Lift](docs/beds/richmat.md#atlas-lift), [Avocado 2.0](docs/beds/richmat.md#avocado-20), [Avocado Adjustable Base (Plus)](docs/beds/richmat.md#avocado-adjustable-base), [Avocado Eco Base](docs/beds/richmat.md#classic-richmat-apps), [AW MOTION](docs/beds/richmat.md#aw-motion), [AxisDrive Bed Control](docs/beds/richmat.md#axisdrive-bed-control), [Bailey's Bed Control](docs/beds/ruf-richmat-apps.md), [Base Remote](docs/beds/richmat.md#base-remote), [Bed Tech](docs/beds/richmat.md#bed-tech), [BedFlex](docs/beds/richmat.md#bedflex), [BedSmart / X-Series](docs/beds/richmat.md#bedsmart--x-series), [BedTech](docs/beds/richmat.md#bedtech), [Bedtech Bed Control](docs/beds/richmat.md#bedtech-bed-control), [Best Mattress](docs/beds/richmat.md#richmat-mh-apps), [Best Mattress Power Base](docs/beds/richmat.md#best-mattress-power-base), [Blvd Home](docs/beds/richmat.md#richmat-mh-apps), [Brentwood Base](docs/beds/richmat.md#richmat-download-page-apps), [CoasterSleep](docs/beds/richmat.md#classic-richmat-apps), [Comfort Bed](docs/beds/richmat.md#comfort-bed), [Dezzen](docs/beds/richmat.md#richmat-download-page-apps), [DoctorSleep](docs/beds/richmat.md#doctorsleep), [Dorsal](docs/beds/richmat.md#dorsal--roomi), [Dream Sense Bed](docs/beds/richmat.md#dream-sense-bed), [Dreamlab Control](docs/beds/richmat.md#dreamlab-control), [Dynasty](docs/beds/richmat.md#dynasty-dm9000), [early RMControl, Bailey's, INNOVA, LP and W.Silver apps](docs/beds/richmat.md#early-richmat-remote-apps), [ENSO Sleep Control](docs/beds/richmat.md#enso-sleep-control), [eShine](docs/beds/richmat.md#eshine), [Fafacasa (花花卡莎)](docs/beds/richmat.md#fafacasa), [FLEXX LINK](docs/beds/richmat.md#flexx-link), [Flexx Motion](docs/beds/richmat.md#flexx-motion), [Forty Winks](docs/beds/richmat.md#classic-richmat-apps), [Fule (福乐智能)](docs/beds/richmat.md#richmat-download-page-apps), [Galaxy Bed Control](docs/beds/richmat.md#galaxy-bed-control), [Garvee](docs/beds/richmat.md#garvee), [Genesis Control](docs/beds/richmat.md#richmat-download-page-apps), [GM Bed Control](docs/beds/richmat.md#gm-bed-control), [Germany Motions GM Bed Control](docs/beds/richmat.md#germany-motions-gm-bed-control), [Good Vibe Sleep](docs/beds/richmat.md#good-vibe-sleep), [HARMONY](docs/beds/richmat.md#richmat-mh-apps), [HJBed](docs/beds/richmat.md#hjbed), [Home Zone Adjustable](docs/beds/richmat.md#home-zone-adjustable), [Idealbed](docs/beds/richmat.md#richmat-mh-apps), [iLift](docs/beds/richmat.md#richmat-download-page-apps), [Innova Control](docs/beds/richmat.md#innova-control), [Jerome's Adjustable Base](docs/beds/richmat.md#jeromes-adjustable-base), [Jerome's power base](docs/beds/richmat.md#jeromes-power-base), [Lady Americana](docs/beds/richmat.md#lady-americana--acaa--sta-homecare--zero-gravity-family), [Likimio](docs/beds/richmat.md#likimio), [Lunio Smart+](docs/beds/richmat.md#lunio-smart), [Luuna +](docs/beds/richmat.md#luuna-), [Luuna Rise and Power Cool Sleep System](docs/beds/richmat.md#luuna-rise--power-cool), [Majestic Home](docs/beds/richmat.md#majestic-home), [Maxprime](docs/beds/richmat.md#maxprime), [MIKA](docs/beds/richmat.md#richmat-download-page-apps), [Milemont](docs/beds/richmat.md#classic-richmat-apps), [MLILY](docs/beds/richmat.md#apps), [MLILY Control](docs/beds/richmat.md#mlily-control), [MLILY Remote](docs/beds/richmat.md#mlily-remote), [MLILY Supreme](docs/beds/richmat.md#mlily-supreme), [MotionFlex](docs/beds/richmat.md#motionflex), [MUUEGM](docs/beds/richmat.md#muuegm), [My Side](docs/beds/richmat.md#my-side), [Nisco](docs/beds/richmat.md#nisco), [Nisco Base](docs/beds/richmat.md#nisco-base), [Nordic-Ergo](docs/beds/richmat.md#nordic-ergo), [OHKAWA](docs/beds/richmat.md#richmat-download-page-apps), [Okimiki](docs/beds/richmat.md#okimiki), [Perdormire (普托米亚)](docs/beds/richmat.md#perdormire), [Platinum by MLILY](docs/beds/richmat.md#richmat-download-page-apps), [Position Beds](docs/beds/richmat.md#position-beds), [Posh+ Lavish](docs/beds/richmat.md#posh-lavish), [Power Bob Base](docs/beds/richmat.md#power-bob-base), [Purely Sleep](docs/beds/richmat.md#purely-sleep), [Revive Control](docs/beds/richmat.md#richmat-mh-apps), [Richmat](docs/beds/richmat.md#richmat-420), [Richmat Easy Rest](docs/beds/richmat.md#richmat-easy-rest), [Richmat remotes](docs/beds/richmat.md#richmat-remotes), [RMBed](docs/beds/richmat.md#rmbed-and-rmsmart-bed), [RMControl](docs/beds/richmat.md#rmcontrol), [RMSmart Bed](docs/beds/richmat.md#rmbed-and-rmsmart-bed), [Ronco Motion](docs/beds/richmat.md#ronco-motion), [ROOMI bed](docs/beds/richmat.md#roomi-bed-s655-plus), [RUF Betten](docs/beds/ruf-richmat-apps.md), [Saatva](docs/beds/richmat.md#saatva), [Silk & Snow / S&S Base](docs/beds/richmat.md#silk--snow), [SleepEvolution](docs/beds/richmat.md#sleepevolution--wsilver-products-3x), [SleepFunction Bed Control](docs/beds/richmat.md#sleepfunction-bed-control), [Smart Base](docs/beds/richmat.md#smart-base), [SonicSleep / 소닉슬립](docs/beds/richmat.md#sonicsleep), [STA Homecare](docs/beds/richmat.md#lady-americana--acaa--sta-homecare--zero-gravity-family), [Super Colchones](docs/beds/richmat.md#super-colchones), [Superior](docs/beds/richmat.md#classic-richmat-apps), [Sven & Son](docs/beds/richmat.md#apps), [Thomas Cole Sleep](docs/beds/richmat.md#thomas-cole-sleep), [Thrive Sleep](docs/beds/richmat.md#thrive-sleep), [TOP CARE](docs/beds/richmat.md#top-care), [TSS Remote](docs/beds/richmat.md#tss-remote), [TX](docs/beds/ruf-richmat-apps.md), [Velocity Sleep](docs/beds/richmat.md#velocity-sleep), [W.Silver Products](docs/beds/ruf-richmat-apps.md), [ZaoZuo (造作新家)](docs/beds/richmat.md#richmat-download-page-apps), [+XP BASE](docs/beds/richmat.md#xp-base), [ZERO G](docs/beds/richmat.md#zero-g-remfit), [Zero Gravity](docs/beds/richmat.md#lady-americana--acaa--sta-homecare--zero-gravity-family), [Diamond Mattress](docs/beds/richmat.md#diamond-mattress), [DOCK 86](docs/beds/richmat.md#richmat-420), [Longlife (朗乐福)](docs/beds/richmat.md#longlife), [SleepMor](docs/beds/richmat.md#sleepmor) | Aeroflex, Aminach, Avocado, BedFlex, BedTech, Brentwood, Casper, Dezzen, Diamond Mattress, Dorsal, Dream Sense, ENSO Sleep, eShine, Fafacasa, Fule, Germany Motions, Good Vibe Sleep, HighClare, HJBed, iLift, Jerome's, Likimio, Luuna, Majestic Home, MIKA, MLILY, MotionFlex, MUUEGM, My Side, Nisco, Nordic-Ergo, OHKAWA, Okimiki, Power Bob, Remfit, Roomi, Saatva, SilentNight, Silk & Snow, Star International, Super Colchones, Sven & Son, ZaoZuo |
| [S-Matic](docs/beds/smatic.md) | S-Matic 2.0 | Starsprings |
| [Sealy Smart Life China](docs/beds/sealy-smart-life.md) | Sealy Smart Life China | Sealy |
| [SHUS](docs/beds/shus.md) | SHUS | SHUS |
| [Sleep Assist](docs/beds/sleep-assistant.md) | [ErgoGuest](docs/beds/sleep-assistant.md#ergoguest), [ErgoSportive](docs/beds/sleep-assistant.md#ergosportive-subset), Sleep Assist, [Smart Life Base](docs/beds/sleep-assistant.md#smart-life-base), [Softide](docs/beds/sleep-assistant.md#apps), [Wellness Retreat](docs/beds/sleep-assistant.md#wellness-retreat) | ErgoSportive, Softide |
| [Sleep Assist Pro](docs/beds/sleep-assist-pro.md) | Sleep Assist Pro | Sleep Assist Pro |
| [Sleep Number](docs/beds/sleep_number.md) | [Climate 360 and FlexFit](docs/beds/sleep_number.md#fuzion--climate-360--flexfit), [Older i8 and 360 bases](docs/beds/sleep_number.md#bam--mcr-older-i8--360-flexfit-2), SleepIQ | Sleep Number |
| [Sleep Smarter](docs/beds/sleep-smarter.md) | Sleep Smarter | Ormatek |
| [Sleep Spa Technology](docs/beds/okin-5a.md#sleep-spa-technology) | S5000, S9000 and S9000AI with supported STAR25, SMARTBED or ELEVATE receivers | Sleep Spa |
| [SleepSpa S9000AI](docs/beds/sleepstar.md) | SleepSpa S9000AI | SleepSpa |
| [Sleepy's Elite](docs/beds/sleepys.md) | [MFRM Sleepy's Elite](docs/beds/sleepys.md#explicit-sleepys-elite-app-profile), [Sleepy's Elite receivers](docs/beds/sleepys.md#protocol-variants) | Mattress Firm, Sleepy's |
| [SleepyQ](docs/beds/sleepyq.md) | 星港智能 (SleepyQ) | |
| [Smart Comfort seats](docs/beds/smart-comfort.md) | [Smart Comfort](docs/beds/smart-comfort.md#synergy), [Smart Comfort by SYNARGY](docs/beds/smart-comfort.md#synargy) | Smart Comfort, SYNARGY |
| [Smart Mattress Pro](docs/beds/smart-mattress-pro.md) | 智能床垫专业版 (Smart Mattress Pro) | MED air mattresses |
| [Smart Zone Bed](docs/beds/smart-zone-bed.md) | [Saatva Solaire](docs/beds/smart-zone-bed.md#saatva-solaire), [Digital Sleep](docs/beds/smart-zone-bed.md#saatva-solaire), Smart Zone Bed, Smart Air Bed | Saatva, Digital Sleep, Smart Zone Bed, [Smart Air Bed](docs/beds/smart-zone-bed.md#smart-air-bed) |
| [SmartBed](docs/beds/smartbed.md) | SmartBed | Amada, Lucid, OKIN |
| [Snore Monitor](docs/beds/onlysnore.md) | Snore Monitor | OKIN |
| [Sofasis](docs/beds/sofasis.md) | Sofasis Home, Sofasis Home Bluetooth | Sofasis sofa beds, recliners and bars |
| [Softide BLE remotes](docs/beds/softide-eebb.md) | Luxury 2.0 Remote, Softide BLE H, Softide BLE M | Softide |
| [Solace](docs/beds/ff_frame.md) | [Adjustable bed](docs/beds/ff_frame.md#adjustable-bed-80), [BedSense](docs/beds/ff_frame.md#bedsense), [ELECTROBED](docs/beds/ff_frame.md#electrobed-s3-4), [HomeKobo](docs/beds/ff_frame.md#solace-name-routes), [Motion Bed](docs/beds/ff_frame.md#motion-bed), [Sealy FlexiRest](docs/beds/ff_frame.md#sealy-flexirest), [Sealy MotionFlex](docs/beds/ff_frame.md#solace-name-routes), [Sleep Sophie](docs/beds/ff_frame.md#sleep-sophie), [Solace remotes](docs/beds/ff_frame.md#solace-name-routes), [Sophie](docs/beds/ff_frame.md#sophie), [Sweet Night](docs/beds/ff_frame.md#solace-name-routes), [Woosa Sleep](docs/beds/ff_frame.md#woosa-sleep) | Sealy, Solace, Woosa |
| [Stagehands](docs/beds/stagehands.md) | Stagehands (Ceily, Wally) | Stagehands, Ceily, Wally |
| [StarCode](docs/beds/okin-nframe.md#adjustablem5x4) | [Adjustable Comfort M1X12](docs/beds/starcode-m1x12.md), AdjustableM5X4, [AdjustableM5X5](docs/beds/starcode-m5x5.md) | StarCode |
| [Stareep](docs/beds/stareep.md) | Stareep, 希瑞智能床, [TSC SensAI Mattress](docs/beds/stareep.md#tsc-sensai-mattress), [AI MATTRESS](docs/beds/stareep.md#ai-mattress) | Stareep, TSC |
| [SUTA](docs/beds/suta.md) | [King Koil](docs/beds/suta.md#king-koil-suta), SUTA Smart Home, [trueMotion](docs/beds/suta.md#truemotion), [Zinus智能](docs/beds/suta.md#zinus-m666) | King Koil, SUTA, Zinus |
| [SUTA (Intretech)](docs/beds/suta-intretech.md) | SUTA (Intretech) | SUTA |
| [Taly Sleep](docs/beds/taly.md) | Taly Sleep | Sealy, Taly Sleep, Trimix |
| [TEC MOON and Shindo](docs/beds/tec-moon.md) | Shindo, TEC MOON | Shindo, TEC MOON |
| [Tempur Sleeptracker-AI](docs/beds/sleeptracker.md) | Sleeptracker-AI | ActiveBreeze, Tempur ProSmart |
| [Teralife](docs/beds/teralife.md) | Teralife, Controle Bioquântico | Teralife / Bioquantico massage mattress |
| [TiMOTION AHF](docs/beds/timotion-ahf.md) | TiMOTION AHF | TiMOTION |
| [TSI RFP](docs/beds/tsi-rfp.md) | TSI RFP | TSI RFP |
| [Vibradorm](docs/beds/vibradorm.md) | [Caresse Diamant](docs/beds/vibradorm.md#caresse-and-werkmeister), [Froli Control](docs/beds/vibradorm.md#froli-control), [Lattoflex](docs/beds/vibradorm.md#lattoflex), [riposa remote](docs/beds/vibradorm.md#riposa-remote), [V-MAT Basic](docs/beds/vibradorm.md#v-mat-basic), Vibradorm remotes, [VMAT](docs/beds/vibradorm.md#vmat), [Werkmeister](docs/beds/vibradorm.md#caresse-and-werkmeister) | Caresse, Lattoflex, riposa, Vibradorm, Werkmeister |
| [Vindö](docs/beds/vindo.md) | Vindö | Carpe Diem Beds |
| [Zinus智能](docs/beds/zinus.md) | Zinus智能 | Zinus |
| [ZLEEP AI, SLEEPONE AI and SE SLEEP](docs/beds/zleep.md) | SE SLEEP, SLEEPONE AI, ZLEEP AI | SLEEPONE and ZLEEP motor beds, air mattresses and pillows |
| [ZXA](docs/beds/cnzxa.md) | 众信安智能设备 | Zhong Xin An |

When setup asks for an app or remote, choose the one that came with your bed.
Some brands appear in more than one family: let setup detect the bed, or look
up the brand in the [brand lookup](docs/SUPPORTED_ACTUATORS.md).

**Have one of these?** [Let us know](https://github.com/kristofferR/ha-adjustable-bed/issues) how well it works!

## Will This Work With My Bed?

**Just try it!** Install the integration, add your bed and pick the app or
remote you use. Home Assistant usually discovers the bed and suggests its
family; you confirm the app.

**Not discovered, or not sure which app?** Look up the brand on the base in the
[brand lookup](docs/SUPPORTED_ACTUATORS.md), then add the bed with **Set up by
app or remote**.

**Still stuck?** [Request bed support](https://github.com/kristofferR/ha-adjustable-bed/issues/new?template=new-bed-support.yml) with your bed brand/model and we'll help!

**Other beds:** [Eight Sleep](https://github.com/lukas-clarke/eight_sleep) has its own integration.

**WiFi and cloud-based beds [won't be supported](https://github.com/kristofferR/ha-adjustable-bed/issues/167).** This is a Bluetooth-only integration, for the reasons stated in the link.

## Installation

Requires **Home Assistant 2026.11.0 or newer**.

### Marketplace (Recommended)

1. Open **Settings > Marketplace** in Home Assistant
2. Search for "Adjustable Bed" and open it
3. Select **Install**, check the version and select **Install** again
4. Restart Home Assistant

### Installed through HACS?

Home Assistant 2026.11 replaces HACS with the Marketplace and moves what HACS
installed into it, so Adjustable Bed keeps working and gets its updates from
**Settings > Marketplace**.

### Manual

Download the latest
[release archive](https://github.com/kristofferR/ha-adjustable-bed/releases),
copy `custom_components/adjustable_bed` to your `config/custom_components/`
directory and restart.

## Configuration

Your bed should auto-discover via Bluetooth. If not:

1. Go to **Settings > Devices & services > Add Integration**
2. Search for "Adjustable Bed"
3. Choose **Set up by app or remote**, or **Pick any Bluetooth device**

Setup asks which app or remote controls the bed, then that app's own questions,
such as a layout or handset ID. The final settings come last. See
[Initial Setup](docs/CONFIGURATION.md#initial-setup) for the whole journey.

To adjust settings after setup, open the entry under **Settings > Devices &
services > Adjustable Bed**, select **Configure** (the gear icon), then
**Change settings**.
To change the bed type, app or layout, use **Reconfigure** in the entry's
three-dot menu; see [Changing the bed type, app or layout](docs/CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed).

<details>
<summary><b>Quick reference</b></summary>

| Setting | Description |
|---------|-------------|
| App or remote | Asked first. It decides the commands, layout and features. Change it later with **Reconfigure** |
| App questions | The layout, product, handset ID or remote style the app shows |
| Name, Bluetooth adapter | The entry's name, and a preferred adapter or proxy. Home Assistant may still reroute |
| Bluetooth connection | Release right after each command, stay connected for a while (with its seconds), or always stay connected |
| Motor count, massage | Asked only when the app or remote does not set them |
| Bed-specific fields | Fields one bed type needs, such as a PIN |
| Advanced: bed model or remote | For a bed type with several models or remotes. An app sets its own |
| Movement per tap | How many times a tap repeats its command |
| Read bed position | Turn it off if reading the position stops the physical remote from working |
| Estimated positions | Calibrate travel-time estimates on beds without position feedback |

See the [Configuration Guide](docs/CONFIGURATION.md) for all options.

</details>

## Dashboard Card

The integration ships a native Lovelace card, **Adjustable Bed Card**. It loads
automatically and shows only the controls your bed has: positions, presets,
memory, lighting, massage, climate and connection. Paired beds get Left, Both
sides and Right, and compact room cards give a glance or quick actions.

To add it, edit a dashboard, select **Add Card** and search for
**Adjustable Bed**. Or in YAML:

```yaml
type: custom:adjustable-bed-card
device_id: <your bed device>
```

The [Dashboard Card guide](docs/DASHBOARD_CARD.md) covers holds and tap to
move, paired beds, compact cards, the editor and every YAML option.

## Bluetooth Setup

Works with Home Assistant's native Bluetooth:
- **Local adapter** on your HA host
- **[ESPHome Bluetooth Proxy](https://esphome.io/components/bluetooth_proxy.html)** for extended range

See the [Connection Guide](docs/CONNECTION_GUIDE.md) for setup help.

## Contributing

**We'd love your help!** This integration is actively developed and we're especially looking for:

- **Testers** - Own a bed we haven't fully tested? Your feedback is invaluable
- **Bug reports** - Found something wrong? [Open an issue](https://github.com/kristofferR/ha-adjustable-bed/issues)
- **Code contributions** - PRs welcome!

See the [developer documentation](docs/README.md#development-and-validation)
for environment setup, validation and architecture.

## Credits

Massive thanks to the [smartbed-mqtt](https://github.com/richardhopton/smartbed-mqtt) developers for their pioneering work reverse-engineering bed protocols!

<details>
<summary><b>Migrating from smartbed-mqtt?</b></summary>

This integration replaces smartbed-mqtt with several advantages:
- Uses Home Assistant's native Bluetooth (no ESPHome API issues)
- Works seamlessly with ESPHome Bluetooth proxies
- No MQTT broker required
- Native HA entities

To migrate: Install this integration, configure your bed, verify it works, then remove smartbed-mqtt.

</details>

## License

MIT License - see [LICENSE](LICENSE) for details.
