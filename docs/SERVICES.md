# Actions and Automations

Use **Developer Tools → Actions → Adjustable Bed** to inspect the fields for an
action. In YAML the action name is `adjustable_bed.<name>`. The examples below
use `device_id` in `data`; replace each placeholder with the ID of your bed's
device. A device ID is different from an entity ID such as `cover.bed_back`.

Each bed offers only the controls it supports: an action being listed does not
mean that every bed supports it. For ordinary controls you
can also use the bed's `cover`, `button`, `number`, `light`, or other entities in
Home Assistant automations.

For named raise/lower/stop voice commands and Apple Home controls, see
[Apple Home and Siri](HOMEKIT.md), including ready-to-copy scripts and side targeting.

## Action index

| Action | Name | What it does |
|--------|------|--------------|
| [`goto_preset`](#movement-and-memory) | Go to preset | Move bed to a saved memory position. |
| [`save_preset`](#movement-and-memory) | Save preset | Save current bed position to a memory slot. |
| [`stop_all`](#movement-and-memory) | Stop all motors | Immediately stop all bed motors. |
| [`set_position`](#movement-and-memory) | Move motor to position | Move a motor to a specific position and stop when reached. |
| [`set_positions`](#movement-and-memory) | Move motors to positions | Moves several motors to their target positions, one after another. Every target is checked before any motor moves. |
| [`timed_move`](#movement-and-memory) | Move motor for a time | Move a motor for a specified duration. |
| [`cancel_hold`](#cancel_hold) | Cancel held control | End a cancelled gesture without its normal release movement. Targets its Release held control button. |
| [`press_confirmed`](#press_confirmed) | Send confirmed action | Send a button action with explicit confirmation. Targets the button entity. |
| [`hold_control`](#hold_control) | Hold control | Holds one of the bed's controls for a set time, then releases it as the remote does. Every bed is checked before any moves; a control the bed does not have is refused with the list of controls it has. |
| [`l2motion`](#l2motion) | L2 Motion: settings | Sets the light color of an L2 Motion bed, or switches its two bases between wired and wireless sync. |
| [`instant_comfort_firmness`](#instant_comfort_firmness) | Instant Comfort: set firmness | Sets the main or lumbar firmness for one sleeper of an Instant Comfort air unit. |
| [`air_pedic_firmness`](#air_pedic_firmness) | Air-Pedic firmness | Sets one or both firmness zones for one sleeper. |
| [`kingsdown_firmness`](#kingsdown_firmness) | Kingsdown SleepSmart firmness | Sets one or both firmness zones for one side. |
| [`personal_comfort_sequence`](#personal_comfort_sequence) | Personal Comfort / Instant Comfort: run sequence | Runs a full body massage, or moves one base of a pair to a preset while the other base lowers its feet for 30 seconds. |
| [`sleepfunction_settings`](#sleepfunction_settings) | SleepFunction: set fan and aroma | Sets the head fan, foot fan or aroma of a SleepFunction bed. |
| [`name_memory`](#name_memory) | Name a favorite | Saves the favorite label locally for apps that support editable favorites. |
| [`forget_memory`](#forget_memory) | Forget a favorite | Removes the local favorite and clears an alarm using it; does not erase the bed position. |
| [`set_aroma_timers`](#set_aroma_timers) | Set aroma timers | Sets the aromatherapy run times and pause on compatible Smart Base, Bedtech and Easy Rest beds. |
| [`adaptiq_profile`](#adaptiq_profile) | Adaptiq Sleep firmness profile | Apply firmness settings, import a comfort code or manage automatic posture presets on one mattress. |
| [`auto_pilot_2`](#auto_pilot_2) | Auto Pilot 2.0 mattress | Adjust firmness, set profiles, calibrate or read live values. |
| [`aireloom_adapt`](#aireloom_adapt) | Aireloom Adapt / React mattress | Apply firmness, read pressure, manage sleep recordings or test an empty mattress. |
| [`ibedflex_mattress`](#ibedflex_mattress) | iBedFLEX, BlueTec, Rezet and NGmatt mattress | Sets the firmness of each zone, copies one side to the other, or changes the bed key. |
| [`aeroflex_aroma_timers`](#aeroflex_aroma_timers) | Set Aeroflex aroma timers | Sets aromatherapy durations after the receiver reports the accessory. |
| [`set_alarm`](#set_alarm) | Set alarm | Sets or turns off the alarm stored in the bed. Each bed accepts only the options its own app offers; Home Assistant checks every selected bed before changing any. |
| [`baseremote_settings`](#baseremote_settings) | Base Remote: color and receiver group | Sets the light color of a Base Remote bed, or changes the Bluetooth group stored in its receiver. |
| [`taly_bed_comfort`](#taly_bed_comfort) | Taly Bed comfort | Set light and massage controls or save comfort settings. |
| [`taly_airbag`](#taly_airbag) | Taly air chambers | Configure massage, autofit and Sealy Trial pressure or sequences. |
| [`taly_temperature`](#taly_temperature) | Taly temperature | Run or schedule heating or cooling. |
| [`sync_clock`](#sync_clock) | Set bed clock | Sets the clock of each selected bed to Home Assistant's local time. Every bed is checked before any clock changes. |
| [`ar_connect_move_sections`](#ar-connect) | Move bed sections | Holds selected available sections of one AR Connect bed for a bounded duration. |
| [`ar_connect_mood`](#ar-connect) | Set mood colors | Sets five headboard colors, repeat and time per color. |
| [`ar_connect_routine`](#ar-connect) | Manage local routine | Creates, edits, removes or refreshes headboard wake/sleep routines. |
| [`rename`](#rename) | Rename Bluetooth name | Gives each selected bed a new Bluetooth name, on beds that support it. Every bed checks the name against its own rules before any name changes. This does not rename the device in Home Assistant. |
| [`motosleep_configure_receiver`](#motosleep_configure_receiver) | Configure MotoSleep receiver | Writes the product settings encoded in one MOTO receiver's Bluetooth name. |
| [`lower_to_flat`](#estimated-positions) | Lower to flat | Lowers the selected motors for their full travel time plus a margin. It does not mark the bed as flat: use Mark estimated position flat afterwards. |
| [`estimate_save_position`](#estimated-positions) | Save estimated position | Saves the current estimated position under a name. Every included motor needs a known estimate. |
| [`estimate_rename_position`](#estimated-positions) | Rename estimated position | Rename a saved position, and optionally show or hide its button entity. |
| [`estimate_update_position`](#estimated-positions) | Update estimated position | Replace a saved position with the current estimated position of the sides it covers. |
| [`estimate_delete_position`](#estimated-positions) | Delete estimated position | Delete a saved position and its button entity. |
| [`estimate_move_position`](#estimated-positions) | Move saved position | Moves a saved position one place earlier or later in the list. Only the positions of the selected bed or side change places. |
| [`estimate_recall_position`](#estimated-positions) | Recall estimated position | Moves each motor for its calculated time to reach a saved position. Every side it covers needs a known estimate. The result is an estimate. |
| [`estimate_set_reference`](#estimated-positions) | Mark estimated position flat | Confirm the selected motors are flat now. Their estimates start again at 0%. |
| [`estimate_confirm_unchanged`](#estimated-positions) | Confirm estimated position | Trust the estimate restored after a restart because the bed has not moved since. |
| [`estimate_mark_unknown`](#estimated-positions) | Forget estimated position | Report a movement the integration could not see, such as the remote or the bed's app. |
| [`estimate_match_side`](#estimated-positions) | Match the other side | Moves one side of a combined bed to the other side's estimated position. The other side does not move. Both sides need a known estimate. |
| [`generate_support_bundle`](#support-bundle) | Create support bundle | Records what the bed sends over Bluetooth while you use its remote, and saves a file to attach to a bug report or bed support request. Bluetooth addresses keep only their manufacturer prefix, and PINs, typed names, health readings and other nearby devices are left out. |
| [`agingplace_action`](#agingplace_action) | Aging in Place: run control | Run one of the bed's actions. Flat ends a cycle or self check; Release held control stops a held key. In and Out are held with Hold control. |
| [`agingplace_set_setting`](#agingplace_set_setting) | Aging in Place: settings | Set light brightness, massage duration or motion light duration. |
| [`bedtech_app_command`](#bedtech_app_command) | BedTech: press button | Press one of the selected BedTech model's buttons, on the sleeper side the app uses for it. Movement repeats for the configured number of pulses. |
| [`ambient_set_position`](#ambient_set_position) | M3 Ambient position | Send a complete target to one position selector. |
| [`ambient_set_heat`](#ambient_set_heat) | M3 Ambient heat | Set three zones on one side while keeping the other side's reported levels. |
| [`ambient_set_rgb`](#ambient_set_rgb) | M3 Ambient raw RGB | Set the three raw color channels without a light power write. |
| [`bedgear`](#bedgear) | Bedgear: settings | Change Bedgear settings. Values show as unknown until the bed reports them. |
| [`avocado_alarm`](#avocado_alarm) | Manage Avocado Plus alarms | Refresh, switch or delete a stored alarm. |
| [`bedsmart`](#bedsmart) | BedSmart / X-Series: settings | Sets the lighting and aroma of a BedSmart or X-Series bed, or presses a bed button. Use Set alarm for wake-up alarms. |
| [`best_mattress_after_sales`](#best_mattress_after_sales) | Best Mattress after-sales control | Sends a service command with explicit confirmation for the control box lock. |
| [`best_mattress_blanket`](#best_mattress_blanket) | Configure blanket | Changes both zone temperatures or delayed shutoff. |
| [`best_mattress_blanket_sleep`](#best_mattress_blanket_sleep) | Configure blanket sleep schedule | Sets or restores the schedule for one zone. |
| [`best_mattress_strip`](#best_mattress_strip) | Set light strip timer | Sets the strip timer in minutes. |
| [`betterliving2_diagnostic_action`](#betterliving2_diagnostic_action) | BetterLiving2: refresh status | Asks the bed for its current alarm or massage status, so its sensors update. |
| [`betterliving2_massage`](#betterliving2_massage) | BetterLiving2: massage levels | Sets the head and foot massage levels. 0 turns a zone off. |
| [`bryte_control`](#bryte_control) | Bryte programs and maintenance | Start or stop heating, cooling and waves, refresh activity, check the bed and manage local controls. |
| [`bryte_firmness`](#bryte_firmness) | Bryte firmness | Preview, restore or save a mattress setting. |
| [`bryte_preferences`](#bryte_preferences) | Bryte preferences | Set wake times and mattress or side preferences. |
| [`bryte_timeline`](#bryte_timeline) | Bryte Balance timeline | Start or stop a bed motion timeline. |
| [`casper_base`](#casper_base) | Casper Base: settings | Sets the light, alarms and clock of a Casper Base, reads its separate sleep sensor, or finds its remote. Only the options your product has can run. |
| [`cheerssleep`](#cheerssleep) | CheersSleep: run control | Run one of the bed's controls, such as movement, presets, massage or the light. Every selected bed is checked before any of them changes. |
| [`comfort_enhancement3_start_massage`](#comfort_enhancement3_start_massage) | Comfort Enhancement 3: start massage | Starts a massage program. The bed does not report massage back, so the values only describe what was sent. |
| [`customatic_demo_run`](#customatic_demo_run) | Independence: run the demo | Runs one confirmed sitting-up and flat cycle on one receiver. |
| [`customatic_hold_memory`](#customatic_hold_memory) | Customatic: hold memory buttons | Holds one or more buttons of the memory page on a Clarity or Remedy remote, as if pressed together. Combinations with Program can change saved positions. |
| [`customatic_move_simultaneously`](#customatic_move_simultaneously) | Customatic: move motors together | Moves up to three motors together, then stops them. |
| [`dreamsense_delete_alarm`](#dreamsense_delete_alarm) | Dream Sense: delete alarm | Deletes a repeating alarm from the bed's alarm list. |
| [`muuegm_enable_alarm`](#muuegm_enable_alarm) | MUUEGM: enable alarm | Preserve an ABF07 alarm's reported fields while enabling or disabling it. |
| [`dreamsense_light`](#dreamsense_light) | Dream Sense, Likimio and +XP BASE lighting | Set the bed light color or duration after a Dream Sense Bed, Likimio or +XP BASE receiver reports lighting support. |
| [`fsm_relax_calibrate`](#fsm_relax_calibrate) | FSM Relax: calibrate | Calibrate the bed with its configured motor directions. Calibration is sent once; if Home Assistant reports an error, check the bed before you try again. |
| [`fitbed_mattress`](#fitbed_mattress) | FitBed mattress | Sends a body profile, measures or stores body pressure, or reads sleep records. Private data is returned only to the caller. |
| [`floyd_action`](#floyd_action) | Floyd: settings | Moves to a preset, saves over a built-in preset, or links a bed to a room in the app. |
| [`furnimove_action`](#furnimove_action) | FurniMove: press button | Presses one of the handset's buttons, optionally holding it. |
| [`furnimove_massage_duration`](#furnimove_massage_duration) | FurniMove: massage duration | Sets the massage duration shown in Home Assistant. It is not sent to the bed, so massage does not stop when the time is up. |
| [`furnimove_massage_program`](#furnimove_massage_program) | FurniMove: massage program | Select massage program 1, 2, 3 or 4 (Wave), the way the handset does. |
| [`furnimove_move_simultaneously`](#furnimove_move_simultaneously) | FurniMove: move two motors together | Moves two motors together for a set time, then stops them. |
| [`gmmotor`](#gmmotor) | GM Control: settings | Runs a GM Control setting or reading. Use the bed's buttons or Hold control for movement. |
| [`galaxy`](#galaxy) | Galaxy: settings | Sets the alarm, light and anti-snore options of a Galaxy bed. |
| [`goodvibe`](#goodvibe) | Good Vibe Sleep: settings | Sets the alarm, light, massage and anti-snore options of a Good Vibe Sleep bed or its sleep sensor. |
| [`heka_mattress`](#heka_mattress) | HEKA mattress | Run a confirmed setup or sleep operation on a connected mattress. Private data is returned only to the caller. |
| [`hjbed`](#hjbed) | HJBed: settings | Sets the alarm, light and other options of an HJBed bed. The bed must report the feature first. |
| [`hush_base`](#hush_base) | Hush Base: settings | Sets the light, alarms and clock of a Hush Base, reads and sets its separate sleep sensor, or finds its remote. Only the options your product has can run. See the Hush Base guide. |
| [`jerome_repeat_alarm`](#jerome_repeat_alarm) | Jerome’s Adjustable Base: manage repeat alarms | Refresh, enable or delete alarms on SH models. |
| [`motionflex_delete_alarm`](#motionflex_delete_alarm) | MotionFlex: delete repeat alarm | Delete a reported Series 3 alarm by number. |
| [`jerome_bed`](#jerome_bed) | Jerome’s power base: control bed | Run an action from the selected bed layout, or change the receiver's Bluetooth group. Preset saves, long-press controls, Lock, Factory reset and group changes require confirmation. |
| [`jiecang_stop_wake`](#jiecang_stop_wake) | Jiecang: stop wake massage | Stop active wake massage without disabling the stored weekly clock alarm. |
| [`jiecang_wake`](#jiecang_wake) | Jiecang: start wake routine | Move to a preset and start the selected wake massage levels immediately. |
| [`comfy_control`](#comfy_control) | KomfyD and ComfyDS: settings | Moves the bed or runs its timer and lock buttons. |
| [`lp2`](#lp2) | L&P Adjustable Base: settings | Sets the lighting, aromatherapy and fans of an L&P Adjustable Base, or runs one of its remote controls. Use Set alarm for wake-up alarms. |
| [`richmat_resource_bed`](#richmat_resource_bed) | Lady Americana and partner beds: settings | Sets the light and massage timer of a Lady Americana or partner bed, or presses a bed button. Set its alarm with Set alarm. Read the current settings before changing the light. |
| [`leggett_sleep_timer`](#leggett_sleep_timer) | Leggett & Platt: sleep timer | Start a delayed preset or cancel the stored sleep timer. |
| [`limoss_remote_calibrate`](#limoss_remote_calibrate) | Limoss Remote: calibrate | Runs the remote's calibration after you confirm, then releases the motors. |
| [`limoss_remote_features`](#limoss_remote_features) | Limoss Remote: configure controls | Chooses whether the lamp and massage controls are shown. Turning a control off first turns that feature off on the bed. |
| [`limoss_remote_rename_memory`](#limoss_remote_rename_memory) | Limoss Remote: rename memory | Renames a memory in Home Assistant. An empty name is allowed. |
| [`linak_move_simultaneously`](#linak_move_simultaneously) | Linak: move two motors together | Moves two motors together for a set time on Linak Bed Control, Jensen JMC400 or Vindö, then stops them. |
| [`ifit_save_preset`](#ifit-save-preset) | iFit: save named preset | Hold Flat and the selected preset together for three seconds, moving the bed before saving. |
| [`linx_alarm_recall`](#linx_alarm_recall) | Linx: recall alarm position | Moves the bed now using the app’s alarm recall command. |
| [`linx_snore_intervention`](#linx_snore_intervention) | Linx: snore intervention | Run the bed's anti-snore movement once, then ask the bed for its status. It does not listen for snoring. |
| [`logicdata_hold_preset`](#logicdata_hold_preset) | LOGICDATA: hold preset | Holds a flat, preset or memory button for a set time, then releases it. |
| [`luuna`](#luuna) | Luuna: settings | Sets the light of a Luuna bed, or reads the name of its sleep sensor. Set its alarm with Set alarm and its clock with Set bed clock. Only the options your bed reports can run. |
| [`richmat_rise`](#richmat_rise) | Luuna Rise and Power Cool: settings | Sets light, aromatherapy and massage timers for a Luuna Rise or Power Cool bed. Set its alarm with Set alarm. Light and aromatherapy settings require a capability reply from the bed. |
| [`rmt_relax_password`](#rmt_relax_password) | RMT-Relax storage bed password | Enter or change the password of an RMT-Relax storage bed. |
| [`sinca_comfort_command`](#sinca_comfort_command) | Sinca Comfort Bed controls | Refresh settings, read or disable the alarm, adjust automatic anti-snore, or consume local history. |
| [`mattress_self_check`](#mattress_self_check) | Mattress self-check | Runs the self-check of a Smart Bed, MLS Sleep, 瑞梦思Sleep or FitBed mattress and returns what it finds. It can take 20 minutes. |
| [`meise_motion_sleep`](#meise_motion_sleep) | meise.motion sleep settings | Configure automatic anti-snore or read local history on Sleep receivers. |
| [`mline_command`](#mline_command) | M Line: settings | Sets sleep privacy or anti-snore, reads the current settings or alarm, or downloads sleep history. |
| [`mlily`](#mlily) | MLILY: settings | Sets the alarm, light, massage and anti-snore options of an MLILY bed, or reads and sets its separate sleep sensor. |
| [`mlily_classic_set_led_color`](#mlily_classic_set_led_color) | MLILY app (older): set LED color | Sets the color of the LED accessory reported by the bed. |
| [`mlily_classic_set_aroma_timers`](#mlily_classic_set_aroma_timers) | MLILY app (older): set aroma timers | Sets run and pause times for the bed's aromatherapy accessory. |
| [`moteck_bed_control_routine`](#moteck_bed_control_routine) | Moteck Bed Control: run routine | Set a position, massage and the light at once, as the app's reminders do. Use an automation to choose when it runs. |
| [`motion_bed_action`](#motion_bed_action) | Motion Bed: run control | Run a control by its name, such as kuaijie_k2mfragment_flat. The Motion Bed guide lists the common names; the bed's diagnostics list every name it accepts. Saving, clearing, resetting and changing modules need confirmation. |
| [`motion_bed_air_setting`](#motion_bed_air_setting) | Motion Bed: air settings | Reads or saves the air strength and optional timer of one air mode. |
| [`motion_bed_audio`](#motion_bed_audio) | Motion Bed: audio | Select a track, preview a track, or set volume on a target that reports audio support. |
| [`motion_bed_calibration`](#motion_bed_calibration) | Motion Bed: calibrate sleep sensing | Save the app’s flat and side calibration readings. Confirm before changing calibration. |
| [`motion_bed_module`](#motion_bed_module) | Motion Bed: hub modules | Lists, adds or removes the motor, air or heating modules of a Motion Bed hub. Adding and removing need confirmation. |
| [`motion_bed_pressure`](#motion_bed_pressure) | Motion Bed: air pressure | Adjusts one air channel, or saves all twelve air pressures at once. |
| [`motion_bed_sleep_angles`](#motion_bed_sleep_angles) | Motion Bed: sleep positions | Saves the four flat and four side-sleeping positions used by sleep sensing. Use the values shown in the app. |
| [`motion_bed_sleep_report`](#motion_bed_sleep_report) | Motion Bed: sleep report | Reads live, timer, day or month sleep data. |
| [`motion_bed_sleep_timer`](#motion_bed_sleep_timer) | Motion Bed: sleep timer | Chooses a bedtime timer or a fall-asleep timer from the app's list. |
| [`motion_bed_thermal_schedule`](#motion_bed_thermal_schedule) | Motion Bed: heating schedule | Saves a heating or cooling timer with its strength. |
| [`motomotion`](#motomotion) | MotoMotion: postures and users | Save body measurements and your own posture positions on MotoMotion beds whose app has a users tab. Measurements are height, buttocks height and knee height in centimetres. This does not read where the motors are. |
| [`n32_motion_bed_delete_alarm`](#n32_motion_bed_delete_alarm) | N32 Motion Bed: delete alarm | Deletes alarm 1, 2 or 3 from an N32 Motion Bed after confirmation, clearing its time, days and wake action. |
| [`doublesleep_configure`](#doublesleep_configure) | OKIN SleepEase: settings | Sets the alarm, anti-snore and sleep sensor sensitivity of an OKIN SleepEase bed, reads its sleep report, or saves a named position. Reports appear on the bed's report sensors. Send only the fields of the selected setting. |
| [`octo_enroll_pin`](#octo_enroll_pin) | Receiver: set PIN | Set a new four-digit PIN on one unlocked OCTO or Cosyworld Smart Control receiver. Enter the same PIN twice. Home Assistant saves it for reconnects after sending the command. |
| [`octo_reset_defaults`](#octo_reset_defaults) | Receiver: reset settings | Restore receiver defaults after explicit confirmation. The receiver disconnects five seconds after the reset command. |
| [`okimiki`](#okimiki) | Okimiki: settings | Press or save a control, set the light, or read and set the alarms of the selected Okimiki product. Set the clock with Set bed clock. |
| [`ormatek_smartbed_change_wake_up`](#ormatek_smartbed_change_wake_up) | OrmatekSmartBed: change saved wake-up | Enables, disables or deletes a previously programmed wake-up slot. |
| [`bobpowerbase`](#bobpowerbase) | Power Bob Base: settings | Manages repeating alarms and the Ultra light controls when the bed reports light capability. Set the clock with Set bed clock. |
| [`rmcontrol_alarm_list`](#rmcontrol_alarm_list) | RMControl: repeat alarm list | Reads repeat alarms, toggles a reported alarm, or deletes all alarms in a slot. |
| [`rmcontrol_anti_snore`](#rmcontrol_anti_snore) | RMControl: anti-snore | Turns anti-snore on or off, or sets how it responds to snoring. |
| [`reverie_pairlink_alarm_comfort`](#reverie_pairlink_alarm_comfort) | Reverie: set alarm comfort | Sets every comfort value the Pairlink alarm uses, including the ones that stay the same. |
| [`reverie_run_routine`](#reverie_run_routine) | Reverie: run routine | Run a routine of comfort steps on the selected Reverie bed. It replaces any routine the bed is running. |
| [`reverie_set_comfort`](#reverie_set_comfort) | Reverie: set comfort | Sends one comfort setting, with its head, foot, lumbar, massage, timer and mode values, to each selected Reverie bed. |
| [`richmat_classic`](#richmat_classic) | Richmat (classic app): settings | Sets the alarm, light, aroma and massage timer of an Avocado Eco Base, CoasterSleep, Forty Winks, Milemont or Superior bed, or moves its desk. Only the options your bed reports can run. |
| [`richmat_app`](#richmat_app) | Richmat app: settings | Sets the light, alarm, heated blanket, sleep sensing and other options of a Richmat app bed. Only the options your product has can run. Read a setting first before changing it. |
| [`richmat_mh_aroma`](#richmat_mh_aroma) | Richmat app: aroma timing | Sets the three aroma timing sliders of a Richmat app bed. |
| [`richmat_mh_light_color`](#richmat_mh_light_color) | Richmat app: light color | Sets the color of the light, or of the button lights, on a Richmat app bed. |
| [`wsilver_countdown_alarm`](#wsilver_countdown_alarm) | W.Silver countdown alarm | Sets or clears the separate countdown on a W.Silver AMRN bed. |
| [`askona_position`](#askona_position) | Manage Askona saved positions | Saves, recalls, lists or deletes local positions for Askona beds. |
| [`dorsal_alarm`](#dorsal_alarm) | Manage Dorsal alarms | Reads, creates, replaces, toggles or deletes an alarm on a Dorsal receiver. |
| [`majestichome`](#majestichome) | Majestic Home: settings | Read, create, edit, turn on or off, or delete the bed's alarms. Set the clock with Set bed clock. |
| [`richmat_mh_control`](#richmat_mh_control) | Richmat app: run control | Run one of the selected app and model's controls, read one setting from the bed, or set the app mode used by later controls. |
| [`richmat_mh_sleep_mode`](#richmat_mh_sleep_mode) | Nisco: sleep sensor mode | Set the separate sleep sensor for one or two sleepers. |
| [`richmat_legacy`](#richmat_legacy) | Older Richmat apps: run control | Run a control of the SleepEvolution, W.Silver Products (older), ZERO G, MLILY 3.3.5 or RMControl 5 app, as a press or a save. |
| [`gmmotors_302_key`](#gm-bed-control-302) | Press a GM Bed Control key | A numbered key on the selected remote. |
| [`gmmotors_302_recording`](#gm-bed-control-302) | Record or play a sequence | TE00 movement steps, timing and playback controls. |
| [`enso2_light_color`](#enso-2-accessories) | Set bed light color | Sends one RGB update after the receiver reports a color light. |
| [`enso2_aroma_schedule`](#enso-2-accessories) | Set aroma schedule | Saves startup and pause times after the receiver reports an aroma accessory. |
| [`ergosportive_settings`](#ergosportive) | ErgoSportive bed settings | Sets the Flat timer, sleep data storage, anti-snore settings or calibration. |
| [`mlily_remote`](#mlily_remote) | MLILY Remote: settings | Sets the countdown alarm of an MLILY MS600 remote, or runs the anti-snore movement of an MS300-SH remote on the left side. Set the clock with Set bed clock. |
| [`rize_program_preset`](#rize_program_preset) | Rize: set default preset | Store the current position as a default preset on one physical Rize bed. Select one side of a combined bed and explicitly confirm. |
| [`skye_reload_alarms`](#skye_reload_alarms) | Load Skye Nightstand alarms | Program a list of upcoming alarms. On a 110 receiver this clears all existing alarms first. |
| [`skye_wake_up`](#skye_wake_up) | Skye Nightstand wake-up | Run the older receiver’s wake-up sequence now and recheck the positions after movement. |
| [`serta_wake_up`](#serta_wake_up) | Serta Motion Signature and America's Sleep Specialists wake-up | Run selected massage and lift steps, optionally flattening the bed and stopping massage afterwards. |
| [`ghostbed_topper_start`](#ghostbed-topper) | GhostBed Massage Topper: start program | Turns the topper on and starts a massage program with all its settings at once. It replaces a program that is already running. |
| [`king_care`](#king-care) | KINGKOIL King Care, BEREX Smart Mattress | Read, change or delete alarms, or read the hourly tossing and turning. |
| [`mianchong_sleep`](#mianchong-sleep) | Mianchong Sleep bed base | Read, switch or delete alarms, or read the stored sleep data. |
| [`sleepyq`](#sleepyq) | SleepyQ bed | Set the air top-up schedule, automatic firmness or its hours. |
| [`smartlife_command`](#kingkoil-smartlife) | KingKoil Smartlife, iOBED, iOBED Remote, Adaptive Sleep, Auto Pilot | Read sleep history, manage alarms, schedule a self-check or run a relaxation step. |
| [`sleep_number_command`](#sleep_number_command) | Sleep Number: run control | Runs a Sleep Number control or reading. Readings return their results. See the actions guide for each command's options. |
| [`sleep_assist_pro_timed_flat`](#sleep-assist-pro) | Schedule flat position | Lower a Sleep Assist Pro P3 bed after a delay or cancel its existing timer. |
| [`sleep_assist_pro_anti_snore_hours`](#sleep-assist-pro) | Set anti-snore active hours | Set when the bed's automatic anti-snore intervention is active. |
| [`sleep_assist_pro_anti_snore_parameters`](#sleep-assist-pro) | Set anti-snore parameters | Configure the bed's automatic intervention. |
| [`sleep_assist_pro_motion_parameters`](#sleep-assist-pro) | Set bed movement parameters | Apply the lift and lowering settings for the bed model. |
| [`sleep_assist_pro_model_motion_parameters`](#sleep-assist-pro) | Apply selected model movement settings | Apply the configured model's lift and lowering inputs with confirmation. |
| [`sleep_assist_pro_set_sleep_recording`](#sleep-assist-pro) | Set sleep recording | Turn recording on for all sleepers or turn it off. |
| [`sleep_assist_pro_apply_sleep_gain`](#sleep-assist-pro) | Apply sleep sensing gain | Apply the gain supplied by the app for this bed and mattress. |
| [`sleep_assist_pro_apply_bed_leave`](#sleep-assist-pro) | Apply bed-exit settings | Apply both bed-exit settings saved in the app for this receiver. |
| [`sleeptracker_climate`](#sleeptracker_climate) | Sleeptracker: climate | Set the left, right or both fan modes and levels. Level 0 stops the selected fans. Heat runs for one hour and cool for ten hours. The bed does not report the time left. |
| [`sleeptracker_massage`](#sleeptracker_massage) | Sleeptracker: massage | Steps a massage zone or pattern, picks a vibration speed, or stops the massage. |
| [`suta_intretech_alarm`](#suta_intretech_alarm) | SUTA (Intretech): manage stored alarms | Lists stored wake alarms from a SUTA (Intretech) bed or deletes one slot. |
| [`suta_intretech_change_pin`](#suta_intretech_change_pin) | SUTA (Intretech): change Bluetooth PIN | Changes the six-digit Bluetooth PIN on a SUTA (Intretech) bed, saves it on the entry and reconnects. |
| [`sleeptracker_preset`](#sleeptracker_preset) | Sleeptracker: preset | Moves to or saves a preset. The presets depend on the bed. |
| [`sleeptracker_relaxation`](#sleeptracker_relaxation) | Sleeptracker: relaxation | Starts the wind-down routine or the bed's relaxation movement. |
| [`sleeptracker_wave`](#sleeptracker_wave) | Sleeptracker: relaxation wave | Starts a wave massage at the chosen speed and for the chosen time. Use Stop massage to end it early. |
| [`onlysnore_set_alarm`](#onlysnore_set_alarm) | Snore Monitor: set bed alarm | Set or turn off one of the bed's own alarms. |
| [`shus_set_inflation`](#shus_set_inflation) | SHUS: set automatic inflation | Set or turn off the receiver's repeating inflation schedule. |
| [`stagehands_register_user`](#stagehands_register_user) | Stagehands: register user | Send a registration user name (up to 32 UTF-8 bytes) to a Stagehands unit. |
| [`shus_run_firmness_gauge`](#shus_run_firmness_gauge) | SHUS: run firmness gauge | Run the feedback-driven ONE layout sequence on one mattress side. |
| [`shus_cancel_firmness_gauge`](#shus_cancel_firmness_gauge) | SHUS: cancel firmness gauge | End the active gauge before it sends any remaining steps. |
| [`somos_action`](#somos_action) | Somos: press button | Press one of the selected Somos product's buttons. Every bed is checked before any is changed. |
| [`sonicsleep`](#sonicsleep) | SonicSleep: settings | Read the alarms, create or edit an alarm, turn an alarm on or off without changing it, delete an alarm, or read the bed's link name. |
| [`superior_sleep_speech`](#superior_sleep_speech) | Superior Sleep: press button | Sends one bed control: move a motor, move to a preset, stop, turn massage or under-bed motion activation on or off, or toggle the under-bed light. Motor controls run for the duration. |
| [`suta_king_koil_confirm_alarm`](#suta-king-koil-confirm-alarm) | King Koil (SUTA): confirm existing alarm | Send the app’s DA operation for weekdays and a time, with firmware edit/delete effect unverified. |
| [`suta`](#suta) | SUTA Smart Home: run control | Run one control from the bed's SUTA layout, which its Bluetooth name decides. Set alarms with Set alarm and the clock with Set bed clock. |
| [`starcode_move_lifts`](#starcode_move_lifts) | StarCode: move lifts | Moves the lifts set up on one main bed. Flat lowers the main bed first and the lifts a moment later; Stop stops them all. |
| [`svane_release_axis`](#svane_release_axis) | Svane: release motor | Stop one motor while the other keeps moving. |
| [`symphony_anti_snore`](#symphony_anti_snore) | Symphony: anti-snore | Turns anti-snore on or off for the head or the elevation, or runs a demonstration. Some beds take strengths 1, 3 and 6; others take 1, 2 and 3. |
| [`symphony_set_light`](#symphony_set_light) | Symphony: set light | Sets the light color and brightness together. ES700 and SS800 only. |
| [`ai_bed`](#ai_bed) | AI Bed controls | Configure AI Bed inflation, vibration, privacy PIN and Sleep Aid, or query settings. |
| [`ai_mattress`](#ai_mattress) | AI MATTRESS controls | Set firmness, recall saved settings or edit heat schedules and water pad plans. |
| [`ai_bed_qc`](#ai_bed_qc) | AI Bed production-line QC check | Run confirmed hardware checks on an ESP32 M3 AI Bed and return the verdicts. |
| [`mpe_set_firmness`](#mpe_set_firmness) | Set mattress firmness | Apply several adaptive mattress zone settings in one command. |
| [`medeli_lace_anti_snore`](#medeli_lace_anti_snore) | Set automatic anti-snore schedule | Set when a Medeli or Lace Smart Bed responds to snoring. Enter both times even when turning the schedule off. |
| [`leisi_snore_response`](#leisi_snore_response) | Set Leisi snore response | Save the hours in which a Leisi bed reacts to snoring. The bed keeps the setting until you change it or turn it off. |
| [`mpe_set_sleep_schedule`](#mpe_set_sleep_schedule) | Set adaptive sleep schedule | Set the adaptive mattress sleep window. |
| [`ergobq_diy`](#ergobq_diy) | ErgoBQ: DIY mode | Run a saved ErgoBQ DIY mode (11 to 30). |
| [`ergobq_massage`](#ergobq_massage) | ErgoBQ: massage | Set complete head or legs massage parameters on an ErgoBQ bed. |
| [`ergobq_scene`](#ergobq_scene) | ErgoBQ: scene | Recall, save or restore an ErgoBQ scene. Saving and restoring require confirmation. |
| [`ergobq_schedule`](#ergobq_schedule) | ErgoBQ: schedule | Create, update, disable or delete a complete ErgoBQ schedule record. |
| [`ergobq_unlink`](#ergobq_unlink) | ErgoBQ: unlink | Unlink one ErgoBQ receiver after explicit confirmation. |
| [`flexx_motion_delete_alarm`](#flexx_motion_delete_alarm) | Flexx Motion: delete alarm | Delete a reported repeating alarm on a Flexx Motion bed. |
| [`flexx_motion_enable_alarm`](#flexx_motion_enable_alarm) | Flexx Motion: enable alarm | Enable or disable a reported repeating alarm while preserving its other fields. |
| [`homezone`](#homezone) | Home Zone Adjustable: settings | Refresh accessories or set light color, lamp timeout, aroma schedule or massage timer. |
| [`innova_control`](#innova_control) | Innova Control and Richmat's download-page apps: settings | Refresh accessories, set light, aroma or massage timer, or join/leave a receiver group. |
| [`linak_move_sections`](#linak_move_sections) | Linak: move selected sections | Move selected sections of a Carpe Diem or Tempur Relax Control bed for a bounded duration. |
| [`myside`](#myside) | My Side: alarms and sleep name | Manage Coaxing repeat alarms or query the Sleep linkage name. |
| [`thrivesleep`](#thrivesleep) | Thrive Sleep: settings | Set RGB light color, query or delete alarms, or query snore settings on a Thrive Sleep bed. |
| [`lattoflex_apply_position`](#lattoflex_apply_position) | Apply Lattoflex drawing position | Move a Lattoflex bed to a drawing position. |
| [`sensai_set_firmness`](#sensai_set_firmness) | Set SensAI mattress firmness | Set several mattress zones to one level. |
| [`sensai_set_sleep_window`](#sensai_set_sleep_window) | Set SensAI sleep window | Set sleep and wake times for one side. |
| [`smart_mattress_pro_adjust_cells`](#smart_mattress_pro_adjust_cells) | Adjust mattress cells | Raise or lower selected air cells on a Smart Mattress Pro mattress. |
| [`stareep_set_firmness`](#stareep_set_firmness) | Set Stareep mattress firmness | Set several S3 mattress zones to one level. |
| [`stareep_set_heating_timer`](#stareep_set_heating_timer) | Set Stareep heating timer | Heat one side of an S3 Pro or S3 Ultra on selected days, or turn its timer off. |
| [`stareep_set_sleep_schedule`](#stareep_set_sleep_schedule) | Set Stareep bedtime | Set the start and end of sleep for one side of an S3. |
| [`vibradorm_set_mood_color`](#vibradorm_set_mood_color) | Vibradorm: set mood light color | Set the RGB mood light color on Froli Control remotes 02 and 03. |
| [`cnzxa_sleep_report`](#cnzxa_sleep_report) | ZXA sleep report | Read one private report from a connected bed. |

| [`yzm_mode_time`](#yzm-p1) | Set the mode schedule | Set one side's start and end time on Yunzhimian. |
| [`yzm_p1_air_fill`](#yzm-p1) | Set air-fill schedule | Schedule weekly air fill on MindCloud or Yunzhimian. |
| [`yzm_p1_firmness`](#yzm-p1) | Set scoped firmness | Adjust firmness on selected mattress zones. |
| [`yzm_p1_fit`](#yzm-p1) | Run firmness fitting | Run feedback-driven fitting on one mattress side. |
| [`yzm_p1_heat`](#yzm-p1) | Set heat level | Set heat on MindCloud, CISleep or Yunzhimian. |
| [`yzm_p1_lift`](#yzm-p1) | Set scoped lift targets | Adjust lift targets with the supported scopes. |
| [`yzm_snore`](#yzm-p1) | Set anti-snore level and duration | Set anti-snore behavior on Yunzhimian or LDFY OKIN. |

# General actions
## Targeting a Bed or Side


| Target | Default behavior |
|--------|------------------|
| Standalone bed device | Operate that bed, on the side chosen in its setup |
| Combined bed device | Operate both sides |
| Left or Right device of a combined bed | Operate that side |

For control actions, an optional `side: left`, `right` or `both` narrows a
combined bed. A side that disagrees with a selected side's device, including
`both`, is refused before anything moves. Selecting both sides' devices in one
call acts on both sides together. The two sides may not start at exactly the
same moment. If a combined movement fails, both sides are stopped.

If left and right are the wrong way round, [swap the
sides](CONFIGURATION.md#swapping-left-and-right).

`generate_support_bundle` is different: it accepts exactly one `device_id` or
`target_address` and has no `side` parameter. For a combined bed with two
receivers, select one side's device. See [support capture](GETTING_HELP.md#generating-a-support-bundle).

## Movement and Memory


| Action | Required fields besides `device_id` | Behavior |
|--------|------------------------------------|----------|
| `goto_preset` | `preset` | Move to a saved memory position. Optional `duration` holds the memory button where the bed recalls by holding |
| `save_preset` | `preset`, `confirmed` (for beds that require confirmation) | Save the current position to a memory slot, replacing what was there |
| `stop_all` | None | Stop any movement now, as the bed's own Stop does |
| `set_position` | `motor`, `position` | Move one motor to a position |
| `set_positions` | `positions` | Move several motors, one after another; every target is checked before any motor moves |
| `timed_move` | `motor`, `direction`, `duration_ms` | Move one motor up or down for 100 to 30000 ms |
| `lower_to_flat` | None (optional `motors`) | Lower selected motors for their full calibrated travel time plus a margin (does not mark flat) |

`preset` is a memory slot from 1 up to the number of memory slots the bed has;
a slot the bed does not have is refused. Named presets such as Flat or Zero G
are buttons where the bed has them. On [Limoss](beds/limoss.md) receivers,
`save_preset` stores the motor positions in Home Assistant for that receiver.
Other beds can store the memory in the bed itself.

`goto_preset` accepts an optional `duration`, 0.1 to 60 seconds, on beds that
recall a memory by holding its button, such as Bedgear, Caresse (Limoss), Dreams by Hollywood, FSM Relax, stawett Remote, Limoss
Remote, M Line, MoodBase, MotoMotion, Nerum, Octo, Paramount, PM Control, Sealy and Symphony Sleep.
Other beds refuse it before any bed moves. Leave it unset to use the bed's own
recall.

M1X12 beds use the `m1x12_part_1` (head), `m1x12_part_2` (foot),
`m1x12_part_4` (lumbar), `m1x12_part_8` and `m1x12_part_16` motors. ELEVATE
uses `elevate_actuator_1`, `elevate_actuator_2` and `elevate_both`. Only the
motors your bed declares are accepted. The motor selector also accepts a custom
controller group key, such as EasyCtrl’s `all`, `back_head`, `both_legs` or
`seat_1`. Every selected target must declare that key before any bed moves.

[Simmons Blue](beds/okin-nframe.md#simmons-blue) uses slots 1–2 for memory recall and save. The bed receives a longer press to save.

[OKIN motion Bed (Coway)](beds/keeson.md#okin-motion-bed-coway) uses slots 1
and 2. Set `confirmed: true` for `save_preset`. The save holds the key for
seven seconds. Separate confirmation buttons save Zero gravity and Watching.

[Saatva](beds/richmat.md#saatva) supports `goto_preset` and `save_preset` slots
1 and 2, `timed_move` for `back` and `legs`, and `stop_all` to end held movement.
On a split top, head actions follow the selected side; the foot motor and the
memory slots are shared. Stop ends a held movement but not a preset that is
already moving. Plus massage and light controls are buttons, with a 10/20 minute
**Massage timer** select showing the last value sent.

[Shuda](beds/okin-nframe.md#shuda) supports `goto_preset` and `save_preset`
for memory slot 1, `timed_move` for `back` and `legs`, and `stop_all`.
Save buttons for zero gravity and TV send the app's long press.

[ENSO Sleep Control](beds/richmat.md#enso-sleep-control) supports `goto_preset` and
`save_preset` on the selected layout’s available numeric memories, `timed_move`
on its numbered motor covers and `stop_all` for the current receiver mode.
A duration is available only for a memory the selected layout can hold.

Positions are in degrees or percent, depending on the bed: check its position
entity and its [guide](README.md#bed-guides). Moving to a position needs the
bed's position readings turned on. Older Sleep Number beds (i8, 360 FlexFit 2)
use `left_back`, `right_back`, `left_legs` and `right_legs` with targets from 0
to 100%. A `set_positions` list cannot repeat a motor. Every target is checked
before movement starts, but if the bed drops the connection on the way, it can
stop part way.

A bed accepting a command does not confirm that it reached the target.

Beds without position feedback can opt in to calibrated travel-time estimates
and saved positions. Their actions (`estimate_save_position`,
`estimate_recall_position`, `estimate_set_reference` and others) are described in
[Estimated positions](ESTIMATED_POSITIONS.md#actions).

### Renewable holds


`timed_move` and `hold_control` accept two optional fields, `hold_owner` and
`hold_generation`, that keep a movement going for as long as you repeat the
call, on beds whose remote keeps moving while a button is held. `timed_move` on
other beds refuses the fields before anything moves. `hold_control` accepts them
on its other held controls too, such as Good Vibe Sleep's short, long and
short-and-long presses: the control then runs as it does without them, for at
most 30 seconds. A call without the fields behaves as before.

| Field | Meaning |
|-------|---------|
| `hold_owner` | Who holds, for example one dashboard card (1 to 64 characters) |
| `hold_generation` | Number of this press. Use a new, higher number for each press |

The call's duration is how long the movement continues without another call:
100 to 30000 ms (`duration_ms`) or 0.1 to 30 seconds (`duration`). The bed keeps
moving while calls with the same owner, number, motor and direction (or
control) arrive within that time. Each call restarts the duration, so a shorter
duration shortens the hold. A repeated call sends nothing to the bed and returns
at once. When the time runs out, the bed stops as it does on release.

A hold ends when its time runs out, when Stop or another move interrupts it,
when the Bluetooth connection drops, or when the integration reloads. A call
with an ended, older or different hold number is refused, so a late call can
never start the bed again. Nothing restarts after a reconnect or a restart.
One hold never runs longer than 30 seconds in total, however often it is
repeated. Solace, BedSense, Reverie, Kaidi, iSleep and Remacro beds keep moving
until they are told to stop, so their holds stop after 10 seconds in total. A
call holds one bed or one combined bed; on a combined bed both sides must hold
the same way, and one call keeps both sides moving.

The dashboard card uses this for its held controls. To do the same in your own
card or script, repeat the call every 250 ms with a 750 ms duration while the
button is held, and call `stop_all` on release. Entities of a bed that supports
it carry a `hold_lease_mode` attribute (`stream` or `latched`), and
`hold_lease_motor` names the `timed_move` motor where there is one. A combined
control on a combined bed carries them only when both sides hold the same way.

Pass the same `hold_owner` and `hold_generation` to `stop_all` to release only
that admitted hold. An expired or replaced hold does nothing. For a cancelled
gesture (for example, focus loss), also pass `hold_cancelled: true` to suppress
any normal release movement. Leave the hold fields unset for an explicit Stop.

```yaml
# Repeat every 250 ms while a button is held; send stop_all on release.
action: adjustable_bed.timed_move
data:
  device_id: abc123
  motor: back
  direction: up
  duration_ms: 750
  hold_owner: bedroom-card
  hold_generation: 42
```

Renewable holds are not yet confirmed on real beds. Reports are welcome on
whether a held motor moves smoothly through your Bluetooth adapter or proxy, and
how long it keeps moving after the calls stop.

### Examples


Recall memory 1 on the left side of a combined bed:

```yaml
action: adjustable_bed.goto_preset
data:
  device_id: <combined bed device ID>
  side: left
  preset: 1
```

Set two positions on a bed that supports these axes and targets:

```yaml
action: adjustable_bed.set_positions
data:
  device_id: <bed device ID>
  positions:
    - motor: back
      position: 30
    - motor: legs
      position: 15
```

Raise the back for up to one second:

```yaml
action: adjustable_bed.timed_move
data:
  device_id: <bed device ID>
  motor: back
  direction: up
  duration_ms: 1000
```

The time starts once the bed is connected and ready to move, and the bed may
stop a little earlier. The action waits until the bed has stopped, so it can
take longer than `duration_ms`. See [command lifecycle](COMMAND_LIFECYCLE.md).

Stop both sides of a combined bed:

```yaml
action: adjustable_bed.stop_all
data:
  device_id: <combined bed device ID>
  side: both
```

On [trueMotion](beds/suta.md#truemotion), Stop all sends the motor-only
release on motion-only layouts. On layouts with a dedicated Stop button it
sends motor STOP followed by separate Head and Foot massage timer-off bursts.

The dashboard card's automatic hold release calls `stop_all` with the original
`hold_owner` and `hold_generation`. Both fields must be supplied together. This
ends only that admitted hold and runs its own release cleanup; an expired hold or
a replaced Bluetooth connection receives no new STOP frame. An ordinary
`stop_all` call without those fields remains an explicit bed-wide Stop.

## Held Controls, Rename and Clock


The button actions below target `entity_id`. The remaining general actions take
`device_id` and an optional `side`. Each bed offers only what it supports, and
every selected bed is checked before any of them changes.

### `cancel_hold`

Targets a **Release held control** button and cancels its gesture without
performing the normal release movement tail; required movement cleanup still
runs. The dashboard card uses this when a pointer or native gesture is cancelled
or loses focus. A normal pointer or key release uses the button's regular Press
action. Other buttons refuse this action.

### `press_confirmed`

Send a button action that asks for confirmation. Target the button entity and
set `confirmed: true` only after you have acknowledged the action. The dashboard
card does this after its confirmation dialog. An ordinary `button.press` cannot
change the wired or wireless synchronization mode of a VivaSleep or Dreams by Hollywood bed.

When saving positions on several beds, select one Save button per receiver.
A Both sides button includes every receiver in the pair. If another button
in the same call targets a receiver you selected for a Save, the integration
rejects the entire request before writing. To save two slots on one bed,
confirm them separately.

### `hold_control`


Holds one of the bed's controls for `duration` seconds (0.1 to 60), then
releases it as the remote does. A control the bed does not have is refused with
the list of controls it has. Save controls can change saved positions. Svane
Remote and Limoss Remote beds cannot share one call with other beds.

Sleepy's Elite beds offer their fixed buttons here. Their number and select
entities, including the light colors, are separate.

| Bed | Controls | Notes |
|-----|----------|-------|
| [Leva Bed Remote](beds/okin-nframe.md#leva-bed-remote) | `back_up`, `back_down`, `legs_up`, `legs_down`; Ascent, Evolution LX and Quest Elite with Nordic UART also have `pillow_up`, `pillow_down`, `lumbar_up` and `lumbar_down` | Remote motor directions only. Presets, light and massage run once. |
| [Sleep Smarter](beds/sleep-smarter.md#controls) | `head_up`, `head_down`, `feet_up`, `feet_down` | At most 10 seconds. Presets, light and massage run once |
| [Super Colchones](beds/richmat.md#super-colchones) | `head_up`, `head_down`, `foot_up`, `foot_down`; AFEG350 also `lumbar_up`, `lumbar_down` | |
| [BedSmart / X-Series](beds/richmat.md#bedsmart--x-series) | The `richmat_classic_<node>` controls of the selected remote layout that can be held | Saves cannot be held |
| [Early Richmat remote apps](beds/richmat.md#early-richmat-remote-apps) | The presets the layout repeats while held (`flat`, `tv`, `memory_1` and so on), and `back_legs_up` on U8RM, V5RM, V6RM and VARM | Saves and massage keys cannot be held |
| [TSS Remote](beds/richmat.md#tss-remote) | The available `tss_<node>` controls with a held gesture | Saves and one-shot controls cannot be held |
| [Dreamlab Control](beds/richmat.md#dreamlab-control) | The available `dreamlab_<node>` controls with a held gesture | Saves and one-shot controls cannot be held |
| [Base Remote](beds/richmat.md#base-remote) | The held controls of the selected layout and mode | Saves cannot be held |
| [Maxprime](beds/richmat.md#maxprime) | The selected layout's held controls, listed as `held_control` on the buttons | Applies the receiver mode selected when the hold starts. Save actions use confirmed buttons |
| [Dream Sense Bed](beds/richmat.md#dream-sense-bed) | The selected product's held controls, such as `HeadUp` | Save buttons are separate |
| [MoodBase](beds/motomotion.md#moodbase) | The layout’s motor directions, presets and memory recalls, prefixed with `moodbase_` | Up to 60 seconds. Motor release follows the layout’s STOP behavior |
| [Dreams by Hollywood](beds/motomotion.md#dreams-by-hollywood) | The panel's motor directions, presets, memory recalls and panel Zero's massage buttons, prefixed with `hollywood_dreams_` | Up to 60 seconds |
| [Sleepy's Elite app](beds/sleepys.md#explicit-sleepys-elite-app-profile) | Motor directions and app buttons that can be held | 100 to 60000 ms. Motion sensor actions end after five seconds. BOX25 voice positions run once |
| [OKIN motion Bed (Coway)](beds/keeson.md#okin-motion-bed-coway) | `back_up`, `back_down`, `legs_up`, `legs_down`, `head_up`, `head_down` (head tilt) | All six directions support renewable holds. Repeating a preset can overwrite it, so only confirmed saves repeat preset keys. |
| [Glideaway Motion / Montion](beds/keeson.md#glideaway-motion) | Axes, presets, memories, light and massage controls by model, listed in the guide | At most 30 seconds. Memory recalls take under 5 seconds; save with `save_preset` |
| [Leggett Okin app profiles](beds/okin-nframe.md#leggett-okin-family) | `flat`, `snore`, `lights_toggle`, `massage_toggle`, `massage_wave`, `massage_head_up`, `massage_head_down`, `massage_foot_up`, `massage_foot_down`; U Series adds `memory_1`, `memory_2`, `store` | |
| [Jordan's Serenity](beds/okin-nframe.md#app-commands) | 31 of the app's controls | |
| [Jordan's Tranquil](beds/okin-nframe.md#app-commands-1) | 30 of the app's controls | |
| [Customatic Z-Series](beds/okin-nframe.md#app-commands-2) | The Z-230 or Z-280 controls | A Z-230 refuses Z-280-only controls and the other way round |
| [Simmons Blue](beds/okin-nframe.md#simmons-blue) | `first_up`, `first_down`; iD Motion adds `second_up`, `second_down`, `flat`, `relax`, `tv`, `anti_snore`; 3 and 4 motors add `combined_up`, `combined_down`; 4 motors adds `incline` | Use `goto_preset` and `save_preset` for memories 1–2. |
| [SIMMONS](beds/okin-nframe.md#simmons) | `head_up`, `head_down`, `legs_up`, `legs_down`, `flat`, `memory`, `light`, plus `zero_g`, `tv`, `anti_snore` on a regular bed or `inclined_left`, `inclined_middle`, `inclined_right` on an inclined bed | Holding `memory` for 5 seconds saves Custom Mode, as in the app; not yet confirmed on a real bed |
| [AdjustaMattress](beds/keeson.md#adjustamattress) | The app's control names, such as `headUp`, `footDown`, `unionUp`, `neckTiltUp`, `lumbarDown`, `flatPosition`, `zeroGravity`, `m1`, `underbedLighting`, `headStrengthAdd`, `timer10`, by model and layout | |
| [Adjustable bed (Lumbar)](beds/okin-nframe.md#timing-and-controls) | `head_up`, `head_down`, `feet_up`, `feet_down`, `lumbar_up`, `lumbar_down`, `flat`, `zero_g`, `lounge`, `incline`, `anti_snore`, `save_zero_g`, `save_lounge`, `save_incline`, `save_anti_snore`, `light`, `wave_1`, `wave_2`, `wave_3`, `massage_up`, `massage_down` | Not yet confirmed on a real bed whether a save stores the position |
| [Simon Li / Heal Every Night / OKIN-Seating](beds/keeson.md#simon-li-heal-every-night-and-okin-seating-profiles) | Simon Li: `back_up`, `back_down`, `foot_up`, `foot_down`, `lumbar_up`, `lumbar_down`, `home`, `memory_1`, `memory_2`. OKIN-Seating: `back_up`, `back_down`, `foot_up`, `foot_down`, `home`. Heal Every Night: `head_up`, `head_down`, `foot_up`, `foot_down`, plus `tilt_up`, `tilt_down`, `lumbar_up`, `lumbar_down` on Healing 7 and 8 | Holding a Simon Li memory for 2.1 seconds or more saves it, as in the app |
| [Restonic BT (Keeson)](beds/keeson.md#restonic-bt-profiles) | Remote A: `head_up`, `head_down`, `feet_up`, `feet_down`, `flat`, `zero_g`. Remote B adds `back_legs_up`, `back_legs_down`, `light`, `zzz` | Directions, remote B's back and legs and remote A's `zero_g` keep going while held; the others run once |
| [Bed Tech](beds/richmat.md#bed-tech) | The selected model's held `mh_XX` controls, such as `mh_24` (head up) and `mh_25` (head down) on 5I | At most 30 seconds. Save buttons cannot be held. The separate intervention receiver has no held controls |
| [ENSO Sleep Control](beds/richmat.md#enso-sleep-control) | The current layout’s held directions and recalls, such as `motor_1_up` and E3RM `memory_1` | Save and alternate actions have separate buttons |
| [Dunlopillo Remote](beds/keeson.md#dunlopillo-remote) | `head_up`, `head_down`, `feet_up`, `feet_down`; D1 also `tilt_up`, `tilt_down`, `lumbar_up`, `lumbar_down`; B1 also `massage_screen`, `massage_contour`; C1/D1 also `reclined`, `raised` | Reset is a confirmed, bounded button and has no held action. |
| [Enso Remote](beds/keeson.md#enso-remote) | `head_up`, `head_down` (back), `feet_up`, `feet_down`, plus `both_up`/`both_down` (2 motors), `lumbar_up`/`lumbar_down` (3 and 4 motors) and `tilt_up`/`tilt_down` (waist, 4 motors); `memory_A`, `memory_B`, `timer_memory_page`, and `massage_mode` on 3 motors | |
| [Jerome's Adjustable Base](beds/richmat.md#jeromes-adjustable-base) | `jerome_adjustable_base_head_up`, `jerome_adjustable_base_feet_up`, `jerome_adjustable_base_head_feet_up` and their down directions | Sends STOP on the admitted side |
| [Jerome's power base](beds/richmat.md#jeromes-power-base) | `jerome_` controls of the selected layout that can be held, such as `jerome_head_up` | Saves cannot be held |
| [INNOVA](beds/keeson.md#innova-profile) | `back_up`, `back_down`, `legs_up`, `legs_down`, `memory_a`, `memory_b`, `memory_timer`, plus `combined_up`/`combined_down` (2M), `lumbar_up`/`lumbar_down` (3M, 4M) and `waist_up`/`waist_down` (4M) | |
| [INNOVA Sleep System](beds/innova-sleep-system.md#bed-types) | The bed type's motors, such as `back_up` or `bed_tilt_down`, plus `flat`, `memory_1` to `memory_3` (`memory_4` on M5W), `light` and the massage keys | Save memories with the Save buttons |
| [M-Motion Bed](beds/innova-sleep-system.md#m-motion-bed) | The layout's motors, such as `back_up`, `waist_down` or `back_feet_up`, plus `flat`, `memory_1` to `memory_3`, `zero_g`, `tv`, `anti_snore`, `light` and the massage keys | Save positions with the Save buttons |
| [AdjustableM5X4](beds/okin-nframe.md#adjustablem5x4) | Movement, preset, save and massage controls | Flat runs 600 ms; save and reset always take six seconds. Massage controls work only while massage is on. One receiver at a time |
| [Adjustable Comfort M1X12](beds/starcode-m1x12.md) | Parts 1, 2, 4, 8, 16 and combined movement, massage wave and intensity, plus the ELEVATE controls | |
| [Caresse / Werkmeister](beds/vibradorm.md#caresse-and-werkmeister) | Motor directions, `all_up`, `all_down`, `memory_1` to `memory_6`, Werkmeister `sync` | All down is a held direction, not a flat preset. Save memories with the Save buttons |
| [riposa remote](beds/vibradorm.md#riposa-remote) | Motor directions, `all_up`, `all_down`, `memory_1` to `memory_4`, `anti_snore`, `zero_g`, `sync` | The bed moves only while held. `sync` acts once the bed answers |
| [V-MAT Basic](beds/vibradorm.md#v-mat-basic) | `all_up`, `all_down`, `back_up`, `back_down`, `legs_up`, `legs_down`, XT-only `floor_hold` | Both sides need two ready receivers. `floor_hold` acts on one receiver |
| [OCTO Smart Control](beds/octo.md) | The bed's motor directions and `memory_1` up to its memory count | At most 60 seconds per call. The card starts another call only while you still hold the control |
| [Sleeptone](beds/okin-nframe.md#sleeptone) | `back_up`, `back_down`, `legs_up`, `legs_down`, `neck_up`, `neck_down`, `flat`, `zero_g`, `anti_snore`, `tv`, `lounge`, `light_toggle`, `massage_head`, `massage_foot`, `massage_wave`, `massage_timer` | A motor or massage hold shorter than 200 ms sends only STOP. |
| [Shuda](beds/okin-nframe.md#shuda) | `head_up`, `head_down`, `feet_up`, `feet_down`, `flat`, `light`, `zero_g`, `tv`, `memory_1` | Hold zero gravity, TV and memory 1 for less than five seconds. Use their Save buttons to store a position |
| [Superior sleep](beds/okin-nframe.md#superior-sleep-ss350--ss650) | The SS350/SS650 button controls that can be held | Saves, reset and the five-second motion activation are separate buttons |
| [Svane Remote](beds/svane.md) | `head_up`, `head_down`, `feet_up`, `feet_down`, the four `head_*_feet_*` combinations, `light_adjust` | See [Svane Remote held controls](#svane-remote-held-controls) |
| [Limoss Remote](beds/limoss.md#limoss-remote) | The controls of the remote's layout | |
| [Relax Motion](beds/relax-motion.md) | The motors your model has: `back_up/down`, `legs_up/down`, `lumbar_up/down` or `all_motors_up/down` | |
| [stawett Remote](beds/limoss.md#stawett-remote) and [PM Control](beds/limoss.md#pm-control) | The [held controls](beds/limoss.md#stawett-remote-controls) on your bed or chair layout | Release ends the active key. Memory recall has its own release. |
| [FSM Relax](beds/limoss.md#fsm-relax) | `command_` plus an opcode from your configuration's row in the [FSM Relax key tables](beds/limoss.md#fsm-relax-key-tables), such as `command_12` | The bed does not confirm that it moved |
| [TiMOTION AHF](beds/timotion-ahf.md) | `control_1_up`/`control_1_down` through `control_5_up`/`control_5_down`, `night`, `light`, `chair` | |

Customatic Clarity, Remedy and Jerome's C use
[`customatic_hold_memory` and `customatic_move_simultaneously`](beds/okin-nframe.md#customatic-family),
which select their memory and motor combinations as lists.

### `rename`


Gives each selected bed a new Bluetooth name, on beds that support it. This
does not rename the device or its entities in Home Assistant. Every bed checks
the name against its own rules before any name changes:

| Bed | Name rule |
|-----|-----------|
| [Linak Bed Control](beds/linak.md) | Up to 17 UTF-8 bytes. The bed then disconnects so it can show the new name |
| [AA Control My Bed](beds/linak.md#aa-control-my-bed) | Up to 17 UTF-16 code units. Most characters use one unit and supplementary characters such as emoji use two |
| [LOGICDATA app profiles](beds/jiecang.md#logicdata-app-family) | Phone and tablet: 1 to 255 plain letters, digits, spaces and punctuation. Sleep Smart [beds](beds/jiecang.md#sleep-smart-air-mattress-bed) and [pumps](beds/logicdata-sleep-smart.md): 1 to 20 letters, digits, ä, ö, ü or ß |
| [ERGOBALANCE](beds/jiecang.md#ergobalance-dreamask), [Dream Motion](beds/jiecang.md#dream-motion-dreamotion), [Dream Motion 2](beds/jiecang.md#dream-motion-2), [Dream Comfort](beds/jiecang.md#dream-comfort) and [Dream Relax](beds/jiecang.md#dream-relax) | 1 to 20 plain letters or digits |
| [Dream Motion HD](beds/jiecang.md#dream-motion-hd) | 1 to 20 plain letters, digits, spaces and punctuation |
| [Ativitá family](beds/ativita.md) | 1 to 13 UTF-16 code units after the bed reports rename support. Only the low byte of each unit is sent |
| [Comfort Motion app](beds/jiecang.md#comfort-motion-app) | 1 to 18 plain letters, digits, dots or underscores, on beds that report a renameable name |
| [Dunlopillo Remote](beds/keeson.md#dunlopillo-remote) | 1 to 14 characters after outer spaces are removed; ASCII recommended because multibyte names can be cut short |
| [Softide BLE H and Softide BLE M](beds/softide-eebb.md) | 1 to 14 printable ASCII characters after outer spaces are removed |
| [Enso Remote](beds/keeson.md#enso-remote) | 1 to 14 characters after leading and trailing spaces are removed; names with accented letters are cut short (see the guide) |
| [Titan by Enso](beds/keeson.md#titan-by-enso) and [Sherwood Bedding](beds/keeson.md#sherwood-bedding) | 1 to 14 characters after leading and trailing spaces are removed; names with accented letters are cut short (see the guide) |
| [INNOVA](beds/keeson.md#innova-profile) | At most 14 characters as typed, not empty after leading and trailing spaces are removed |
| [FurniMove](beds/furnimove.md#controls-and-actions) | One bed at a time; a name of at most 18 characters, after leading and trailing spaces are removed, that no other bed uses |
| [DEWERT smart remote](beds/okin-nframe.md#dewert-smart-remote) and [Hästens remote](beds/okin-nframe.md#hästens-remote) | One receiver at a time; 1 to 18 UTF-8 bytes on receivers with the CSS settings service, otherwise 1 to 20 |
| [HILDING ANDERS](beds/okin-nframe.md#hilding-anders) | One receiver at a time; 1 to 30 UTF-16 code units after leading and trailing spaces are removed. Most characters use one unit and some emoji, such as 😀, use two |
| [V-MAT Basic](beds/vibradorm.md#v-mat-basic) | One receiver at a time; at most 10 characters after leading and trailing spaces are removed (empty allowed), and fewer for some special characters |
| [swissflex and Grand Luxe](beds/okin-nframe.md#swissflex) and [rummel remote](beds/okin-nframe.md#rummel-remote) | 1 to 30 UTF-16 code units after leading and trailing spaces are removed. Most characters use one unit and supplementary characters such as emoji use two. The receiver needs a writable name characteristic |
| [BicoFlex](beds/okin-nframe.md#bicoflex) and [RUF Betten Motor](beds/okin-nframe.md#ruf-betten-motor) | 1 to 18 UTF-8 bytes on receivers with the settings service, otherwise 1 to 20 on the name characteristic |

```yaml
action: adjustable_bed.rename
data:
  device_id: YOUR_DEVICE_ID
  name: Bedroom
```



### `name_memory`

Use `device_id`, `preset` (1–255, restricted by the selected bed) and `name`.
Tempur Relax Control saves the label locally before a later programming write.
For a Tempur pair, the parent targets the primary (Left) receiver.

### `forget_memory`

Use `device_id` and `preset` to remove an app-local favorite. The bed's stored
position is not erased. Tempur clears an enabled alarm that uses the removed
favorite after saving the local change.

### `sync_clock`


Sets the clock of each selected bed to Home Assistant's local time. Beds that
set their clock here include [Ativitá family](beds/ativita.md),
[BTvibro massage mattresses](beds/btvibro.md#services), [RMControl](beds/richmat.md#rmcontrol), [SleepMor, Longlife, Position Beds](beds/richmat.md#richmat-remote-apps-family) and
[Nisco Base, Velocity Sleep and Perdormire](beds/richmat.md#richmat-brand-apps-family) products
with a clock, the [Malouf Base / Lucid Base](beds/malouf.md#malouf-base--lucid-base-family)
app beds, [OKIN motion Bed (Coway)](beds/keeson.md#okin-motion-bed-coway),
[Member's Mark Base Remote](beds/keeson.md#members-mark-base-remote),
[LACLOUD Pharaoh](beds/keeson.md#pharaoh-alarm-and-clock),
[Glideaway Motion / Montion](beds/keeson.md#alarm-and-clock),
[Minamoto Bed](beds/okin-nframe.md#minamoto-bed), [SIMMONS](beds/okin-nframe.md#alarms-and-clock),
[Simmons Blue](beds/okin-nframe.md#simmons-blue), and
[Customatic Z-Series](beds/okin-nframe.md#customatic-z-series) beds with an alarm
page (see [`set_alarm`](#set_alarm)); Z-Series beds cannot share a call with
other beds. SUTA Smart Home, SonicSleep, MLILY Remote, Good Vibe Sleep, Galaxy,
MLILY, Power Bob Base, Majestic Home and Okimiki products with an alarm, GM
Control products with an alarm, OKIN SleepEase, HJBed, Richmat app beds and
their separate sleep sensor, Bed Tech (including its separate intervention
receiver), Dream Sense Bed, Luuna +, [ErgoBed Control](beds/motomotion.md#ergobed-control) on alarm layouts,
[Power Bob](beds/motomotion.md#power-bob-status-clock-and-alarm) on names with `E` at index 11,
[Langjue](beds/langjue.md#clock-and-alarm),
[INNOVA Sleep System](beds/innova-sleep-system.md#alarm-and-clock), [M-Motion Bed](beds/innova-sleep-system.md#m-motion-bed) and
[Leva Bed Remote on the Ascent route](beds/okin-nframe.md#leva-bed-remote) set
their clock here too. On a Motion Bed it sets the clock of the motor or heating
module; on a hub, select the module first.
[Sleeptone](beds/okin-nframe.md#sleeptone) sets the local clock on request on either Bluetooth route.
[Shuda](beds/okin-nframe.md#shuda) also sets the bed clock on connection.
[SHUS](beds/shus.md) sets the guest clock when the connection opens and offers
this action to resynchronize it.
[SleepyQ](beds/sleepyq.md#setup) offers this action once you have entered your app
phone number, which the bed receives with the clock.
[Stareep R3 with the 1.1.0 app profile](beds/stareep.md#r3-fi) uses this action
to set its wake alarm's local clock.
[TSC SensAI Mattress](beds/stareep.md#tsc-sensai-mattress) also sets its clock after an alarm is turned on.
HJBed's own `hjbed` action also keeps its Set bed clock operation, which does
the same. A bed whose two sides share one receiver has its clock set once.
The [GhostBed Massage Topper](beds/ghostbed-topper.md) keeps its clock in UTC. It is
also set on every connection.

### `set_aroma_timers`

Sets aromatherapy timers on a Smart Base, Bedtech Bed Control or Richmat Easy Rest
receiver that reports the accessory on its current connection.

| Field | Values |
|-------|--------|
| `device_id` | One or more bed devices |
| `mode_2_minutes` | 1 to 60 minutes |
| `mode_3_minutes` | 1 to 60 minutes |
| `pause_hours` | 1 to 12 hours between runs in mode 3 |
| `side` | Optional side of a combined bed |

### `aeroflex_aroma_timers`

Sets the aromatherapy schedule on a connected Aeroflex Bed that reports
the accessory. The receiver confirms the result of the save.

| Field | Values |
|-------|--------|
| `device_id` | One or more Aeroflex bed devices |
| `mode_2_minutes` | 1 to 60 minutes |
| `mode_3_minutes` | 1 to 60 minutes |
| `pause_hours` | 1 to 12 hours between mode 3 runs |
| `side` | Optional side of a combined bed |

### `set_alarm`

Sets or turns off the alarm stored in the bed itself, for the beds in the table
below; the beds in its last row keep the alarm in their own action. Each bed
accepts only the options its own app offers, and Home Assistant checks every
selected bed before changing any of them. An option a bed does not have is
refused with a message naming it. An empty `weekdays` list, `massage: false`
`light: false` and `gentle_wake: false` ask nothing of the bed and are not refused as options it lacks.

| Field | Meaning |
|-------|---------|
| `enabled` | Required. `false` cancels the alarm (or the selected alarm number) |
| `time` | When the alarm goes off, in whole minutes. Required to turn it on |
| `weekdays` | Days to repeat on (`monday` … `sunday`). Empty means once, at the next occurrence |
| `wake_action` | What the bed does at the alarm, for example `flat`, `zero_g`, `memory_1`, `massage` or `none`. Leave empty for the bed's usual choice |
| `slot` | Alarm number on beds that store more than one |
| `massage`, `massage_zone`, `massage_intensity`, `massage_duration`, `head_massage_level`, `foot_massage_level` | Wake-up massage, where the bed has one |
| `head_position`, `foot_position`, `lumbar_position` | Where the alarm moves the bed, on Purple Powerbase. `lumbar_position` is the third motor: 0 to 100, or -100 to 100 on a Tilt base, where 0 is level |
| `sleep_timer` | Sleep-timer choice in minutes, on OkimattMotion. Leave it empty for off |
| `duration` | Complete wake-routine duration in minutes. Required for AR Connect headboards: 1, 2, 5, 10, 20, 30, 60 or 120 |
| `light`, `sound` | Turn on the light or play a sound at the alarm, where available |
| `light_color`, `massage_mode` | Color or massage mode to use at the alarm on supported Sleep Spa layouts |
| `gentle_wake` | Use gentle wake where the receiver supports it |
| `mattress_side` | Set the alarm of a vibrating mattress topper on that side instead of the bed's. On a two-sided air mattress, the side the alarm belongs to |
| `confirm_custom_position` | Required for SIMMONS saved custom positions and saved-memory wake actions on BANVILLE, Minamoto Bed P2, Shuda, Sleeptone, Jerome's power base, Dream Sense Bed, OrmatekSmartBed, SLEEPONE AI / SE SLEEP and ZLEEP AI |
| `side` | Side of a combined bed |

```yaml
action: adjustable_bed.set_alarm
data:
  device_id: YOUR_DEVICE_ID
  enabled: true
  time: "07:30:00"
  weekdays: [monday, tuesday, wednesday, thursday, friday]
  wake_action: zero_g
```

| Bed | Wake actions | Other options |
|-----|--------------|---------------|
| [Auping](beds/auping.md#alarm) | None; the bed raises the back | Once, at the next occurrence. Setting one side clears the other side's alarm, and turning it off clears both |
| [BTvibro massage mattresses](beds/btvibro.md#services) | None | One weekly alarm. Choose at least one weekday to turn it on. |
| [BANVILLE SMART CONTROL](beds/banville.md) | `memory_1`, `memory_2`, `massage` | One app-default alarm schedule, optional `gentle_wake`. Saved positions need `confirm_custom_position: true`. |
| Bed Tech | From the selected model's alarm choices | Countdown or three-slot alarms on supported models. Calendar models use a uniquely reported `slot`, with `weekdays` or once. `mattress_side` selects the separate vibrating mattress alarm, with intensity 1–3 |
| Bedgear | None | Once; leave `slot` out. `massage_intensity` 1 or 2 |
| [SHUS](beds/shus.md) | None | Automatic awakening. Supply a local time when enabling or turning off. Choose at least one weekday when enabling. |
| ErgoBed Control | None | Once on E-name layouts; leave `slot` out. `massage_intensity` 1 or 2. Turning off keeps the reported time unless you supply one. Supply a time if the current connection has no valid report |
| BF and Cherish | `none`, `memory_1`, `memory_2` | Once only |
| BedSmart / X-Series | From the selected layout's alarm page; left out, the layout's first wake action is used. `none` only with `massage: true` and a supported zone | The layout's `massage` zones and combinations. Once, at the next occurrence: leave out `weekdays` and `slot` |
| BetterLiving2 | `massage`, `memory_1`, `memory_2` | `weekdays` or once, at the next occurrence |
| Comfort Enhancement 3 | Depends on the remote: `none`, `memory_1`, `memory_2`, `zero_g`, `tv`, `anti_snore` | `slot` 1–99, `massage` with zone, intensity and 10/20/30-minute duration, `light`. Once, at the next occurrence |
| Comfort Enhancements | `none`, `memory_1`, `memory_2` | `massage`. Once, at the next occurrence |
| ComfortBase | `memory_1`, `memory_2` | Once only |
| Customatic Z-Series | `massage`, `memory_1` (required to turn on) | Once. Needs a Z-Series bed with an alarm page |
| [DAUPHIN SMART CONTROL](beds/dauphin.md#clock-and-alarm) | `memory_1`, `memory_2`, and `massage` on CONFORT and SIGNATURE | Daily. Select all seven weekdays and set `confirm_custom_position: true` when using a saved position |
| Dream Sense Bed | The selected product's presets. Choose one to turn an alarm on. Saved memories need `confirm_custom_position: true` | One-time alarms go off at the next occurrence of the time. Products with repeating alarms accept `weekdays`. Use a reported `slot` to edit or turn off an alarm, or leave it out to add an alarm to the first free number from 1 to 7 on this connection |
| ENSO Sleep Control (Enso 2) | Choices from the layout, including `tv`, `zero_g`, `anti_snore` and supported memories | One-time countdown. Optional `massage_zone` follows the layout and supported position combinations |
| [Alya Smart Furnishing](beds/alya.md#clock-and-alarms) | From the selected BLE layout, including its supported presets, massage or light | `weekdays` or the app route's no-weekday repeat flag. P1 and DACHENG two-motor have no alarm. Use `sync_clock` separately |
| [AR Connect headboard](beds/linak.md#ar-connect) | Creates a wake light routine | `duration`, time and `weekdays`. Use the routine action and its returned id to disable, edit or remove an existing record; `set_alarm` rejects `enabled: false` |
| [Sleep Spa Technology](beds/okin-5a.md#sleep-spa-technology) | Flat or Anti-snore on advanced layouts. The ordinary Wake Up layout also offers saved positions, light or massage | Daily. Advanced layouts use slot 1 for Sleep and 2 for Wake Up. Receiver and layout determine the available light, massage, sound and duration options |
| [Ativitá family](beds/ativita.md#configuration-clock-and-alarm) | One alarm | Time and optional `weekdays`. Include `time` with `enabled: false` to set a time and keep the alarm off. Time edits and enabling also set the local clock |
| [Dream Comfort](beds/jiecang.md#dream-comfort) | `flat`, `zero_g`, `anti_snore`, `memory_1`, `memory_2`, `yoga` where reported | `weekdays` or once. Massage levels 0–3 when fitted; on left and right massage layouts it is not known which side each level runs. |
| [Dream Motion 2](beds/jiecang.md#dream-motion-2) | `flat`, `zero_g`, `anti_snore`, `memory_1`, `memory_2`, `yoga` where reported | `weekdays` or once. Massage levels 0–3 when fitted; on Top Split it is not known which side each level runs. |
| eShine | `zero_g`, `flat`, `massage` (by model) | Once; the bed clock is set first |
| [Silk & Snow](beds/richmat.md#silk--snow) | From the selected product's alarm list. Hush L400, Hush L500 and Nisco Base Plus also accept `last_saved` after a confirmed save. CORE, ENHANCED and PREMIER offer cancellation only | Once on countdown products. Repeating products require an explicit `slot` 1–7 when enabling and accept `weekdays`. Alarm availability must be reported on the current connection |
| Glideaway Motion | `none`, `memory_1`, `memory_2` | Once |
| [Harlequin adjustable mattress](beds/okin-nframe.md#harlequin-adjustable-mattress) | `zero_g`, `flat`, `memory_1`, `memory_2`, `massage` (vibration) | Once or selected weekdays. Okin 24 Split uses Controlled side. Saved positions need `confirm_custom_position: true`. |
| [INNOVA Sleep System](beds/innova-sleep-system.md#alarm-and-clock) | `none`, `memory_1` to `memory_3`, and `memory_4` on M5W. Memories need `confirm_custom_position: true` | One alarm, `weekdays` or once. `massage`, or `massage_zone` for `head`, `feet` or `both`; required with `none`. The bed clock is set first |
| [M-Motion Bed](beds/innova-sleep-system.md#m-motion-bed) | `none`, `memory_1` to `memory_3`, `zero_g`, `tv` or `anti_snore`, required to turn it on. Positions need `confirm_custom_position: true` | One alarm, `weekdays` or once. `massage`, or `massage_zone` for `head`, `feet` or `both`. The bed clock is set first |
| Jiecang apps | `flat`, `zero_g`, `anti_snore`, `memory_1`, `memory_2`, `yoga` where reported | `weekdays`, head and foot massage levels 0–3 |
| [Progressive Sleep Drift Pro and Elite](beds/jiecang.md#progressive-sleep-a80) | `flat`, `anti_snore`, `zero_g`, `memory_1`, `memory_2` | Requires `slot` 1–5. Choose `weekdays` or leave them empty for once. Head and foot massage levels 0–3, `light`. The bed clock is set first |
| [Keeson app layouts](beds/keeson.md#alarm-tables) (Ergomotion 4.0, Q-Plus and others) | None | `slot` 1–6: up to three with `weekdays` and three once (today only), `massage` (wake vibration). Turning off a slot rewrites its table; with no slot set it clears both |
| [Member's Mark Base Remote](beds/keeson.md#members-mark-base-remote) | `none`, `zero_g`, `lounge`, `tv` | Slots 1–6 hold up to three weekly alarms and three one-time alarms. One-time alarms must be later today. Both sides share the receiver's schedule. |
| L2 Motion | None | Once; leave `slot` out. `massage_intensity` 1 or 2 |
| [SleepSpa S9000AI (SLEEPSTAR)](beds/sleepstar.md#alarms) | `none`, `anti_snore`, `flat` | `slot` 1 (sleep alarm) or 2 (wake-up alarm), every day. `light` (white) or `light_effect: turn_off`, `massage` with `massage_intensity` 1–3, `duration` 10, 20 or 30. The bed clock is set first |
| [Dreams by Hollywood](beds/motomotion.md#dreams-by-hollywood) | None | Once, on names with `E` as character 11 (from 0); leave `slot` out. `massage_intensity` 1 or 2. Turning off keeps the time the bed reported unless you supply one |
| MoodBase | None | Once on E-name layouts; leave `slot` out. `massage_intensity` 1 or 2 |
| [Power Bob](beds/motomotion.md#power-bob-status-clock-and-alarm) | None | Once on names with `E` at index 11; leave `slot` out. `massage_intensity` 1 or 2. Turning off keeps the last known time unless you supply one, otherwise 00:00 |
| [Best Mattress Power Base](beds/richmat.md#best-mattress-power-base) | Model-specific wake positions and actions | BM4000 uses a one-time countdown. BM400 and BM500 use slots 1–7 with optional weekdays and overwrite confirmation. |
| Jerome's Adjustable Base | TV, Anti-snore, Zero gravity and Memory 1. Wave models add Lounge and Memory 2. | Countdown on non-SH models. SH models use slots 1–7 and optional weekdays. Saved-memory actions need `confirm_custom_position: true`. |
| [MotionFlex](beds/richmat.md#motionflex) | Series 3 offers `zero_g`, `anti_snore` and `memory_1`. Memory needs `confirm_custom_position: true`. | Series 3 requires a live clock report. Omit `slot` to add, provide a reported `slot` to update or disable. Choose `weekdays` or leave them empty for once. |
| Jerome's power base | The selected layout's wake positions; `none` only with `massage: true` and a supported zone | `massage` with the layout's zones. `memory_1` to `memory_3` need `confirm_custom_position: true`. Once, as a countdown to the time. Standalone beds and the physical sides of a two-address pair only, not a one-address combined bed |
| Lady Americana and partner beds | From the selected layout's alarm controls; required to turn the alarm on | `massage` with the layout's zones (then `none` is allowed). Once, at the next occurrence |
| L&P Adjustable Base | From the selected layout's alarm page; required to turn the alarm on | `massage` with the layout's zones (then `none` is allowed). Once, at the next occurrence: leave out `weekdays` and `slot` |
| Leggett & Platt (Okin app) | None | Once; the bed counts down to the time |
| [Leisi](beds/leisi.md#saved-times) | `wake_up` (default), `flat` | One time to wake up and one to lie flat, each turned on and off by its own `wake_action`. No days: the app does not show whether the bed repeats them |
| Linak Bed Control | `none`, `memory_1` … `memory_4` | `massage`, `light`. Once; the bed counts down to the time |
| [AA Control My Bed](beds/linak.md#aa-control-my-bed) | `none`, `memory_1` … `memory_4` | `massage`. Leave `weekdays` empty for a one-time alarm or select all seven for a 24-hour recurrence |
| Linx | None | Turn off only (`enabled: false`), `slot` 1–6 |
| Logicdata app | `flat`, `zero_g`, `anti_snore`, `memory_1`, `memory_2` | `weekdays`, head and foot massage levels 0–3 |
| Luuna + | The product's alarm positions: `tv`, `zero_g`, `anti_snore`, `memory_1`, `memory_2`; required to turn the alarm on | Once, at the next occurrence. Needs the bed to report its alarm on the current connection |
| [Early Richmat remote apps](beds/richmat.md#early-richmat-remote-apps) | The selected layout's `tv`, `zero_g` and `anti_snore`; required to turn the alarm on | `massage` on V4RM (then `none` is allowed). Once, at the next occurrence. The bed must report its alarm on the current connection |
| TSS Remote | From the selected layout; required to turn the alarm on | One occurrence with optional supported massage zones. Availability must be reported on this connection unless the layout has a direct alarm button |
| Dreamlab Control | From the selected layout; required to turn the alarm on | One occurrence with optional supported massage zones. The receiver reports availability on the current connection, or the layout has a direct alarm button |
| Luuna Rise and Power Cool | From the selected layout's alarm controls; required to turn the alarm on | `massage` with the layout's zones (then `none` is allowed). Once, at the next occurrence. Needs the bed to report its alarm on the current connection |
| M Line | `zero_g`, `flat`, `memory_1`, `memory_2`, `massage`, `anti_snore` | `weekdays` |
| [Sinca Comfort Bed](beds/mline.md#sinca-comfort-bed) | `zero_g`, `memory_1`, `memory_2`, and except on Smart Sainuo `tv`, `reading`, `anti_snore`, `massage` | `weekdays` |
| meise.motion | Layout and receiver determine the available wake positions | `weekdays` |
| [Maxprime](beds/richmat.md#maxprime) | From the selected layout's alarm controls | One countdown alarm, with the layout's massage combinations. Layouts that open the alarm through Settings require a reply on the current connection |
| Malouf / Lucid app | `zero_g`, `lounge`, `tv`, `anti_snore`, memories | `weekdays` |
| Motion Bed | `none` (rings only), `zero_g`, `memory_1` | `weekdays`, `massage`, `sound` (the alarm tone by default; music 1 by default where the bed has audio) |
| [Movita AI-1000](beds/keeson.md#movita-ai-1000) | `none`, `zero_g`, `anti_snore`, `massage` | `weekdays` or once at the next occurrence. Supply `time` when enabling or disabling. The action queries the bed after writing |
| [Skye Nightstand](beds/reverie.md#skye-nightstand) | Give `head_position` and `foot_position` from 0 to 100 | Optional `lumbar_position` for the third motor and massage levels from 0 to 10. Newer 108 stores a single setting. On 110, omit the slot and pass `confirm_slot_overwrite: true` to clear **all** alarms. Older 108 uses [wake-up](#skye_wake_up). |
| [Purple Powerbase](beds/reverie.md#alarms) | None; give `head_position` and `foot_position` | `lumbar_position`, head and foot massage levels 0–10. Once, at the next occurrence. A 110 module has several alarms (`slot`) and `enabled: false` clears them all; a 108 module has one and cannot turn it off |
| [Simmons Blue](beds/okin-nframe.md#simmons-blue) | `flat`, `lounge` (Relax), `tv`, `anti_snore`, `memory_1`, `memory_2` | `slot` 1–3, `weekdays`. Turning off keeps the time reported by the bed. |
| N32 Motion Bed | `none`, `memory_1` … `memory_3`, `flat` | `slot` 1–3, `weekdays`; turning off keeps the slot's time |
| [Minamoto Bed P2](beds/okin-nframe.md#minamoto-bed) | `memory_1` or `memory_2`, with `confirm_custom_position: true` | Target one receiver and choose `slot` 1 or 2. Setting an alarm requires a time and at least one weekday. Turn off the selected slot with `enabled: false` |
| Nerum (P2, P3) | `none`, `memory_1`, `memory_2`, `light` | `slot` 1–3, `weekdays` or once. The other two alarms are read from the bed first |
| [OKIN motion Bed (Coway)](beds/keeson.md#okin-motion-bed-coway) | `none`, `tv` (Watching), `memory_1`, `head_up`, `foot_up`, `memory_2`, `zero_g` | One alarm. Choose `weekdays` for weekly repeats or omit them for the next occurrence. Enabling sets the bed clock first. |
| OKIN Smart Sleep | `memory_1`, `memory_2`, `zero_g`, `flat`, `massage`, plus `lounge`, `tv`, `anti_snore`, `light` on newer models | `weekdays`, or once at the next occurrence; `gentle_wake` on legacy model 67 |
| [OkimattMotion](beds/keeson.md#okimattmotion) | `none`, `wake_mode_1` | One clock setting with optional `sleep_timer` of 10, 20 or 30 minutes |
| OkinComfortBed II (bed) | `none`, `memory_1`, `memory_2`, `massage` | `weekdays` |
| OkinComfortBed II (Jalon) | By app version | `weekdays` |
| OrmatekSmartBed | Depends on the remote: `zero_g`, `tv`, `anti_snore`, `memory_1`, `memory_2`, `none`. Saved positions need `confirm_custom_position: true`. | `slot` 1–99, `light`, `massage` with zone, intensity and 10/20/30-minute duration. One wake-up, on a quarter-hour in the next 24 hours. |
| OrmatekTechnoSmart | New: `massage`, `memory_1`, `flat`. Lite: `zero_g`, `tv` | Daily, one alarm |
| Richmat app beds | From the model's alarm page | Once (the bed counts down), `slot` 1–3 on three-alarm models, `massage` with zone. `mattress_side` sets the vibrating mattress alarm, once or every day, with intensity 1–3 |
| [iOBED, iOBED Remote, Adaptive Sleep and Auto Pilot](#iobed-remote-adaptive-sleep-and-auto-pilot) | None | Provide `time`, `enabled: true`, `mattress_side` and optional `weekdays`. |
| [KINGKOIL King Care](#king-care) | None | Provide `time` in steps of 10 minutes and at least one of `weekdays`. With two sleepers, also `mattress_side`. Set alarm adds an alarm, up to five. |
| [BEREX Smart Mattress](#king-care) | None | Deluxe and DeluxePlus. Provide `time` and at least one of `weekdays`. With two sleepers, also `mattress_side`. Set alarm adds an alarm, up to five. |
| [SleepyQ](beds/sleepyq.md#controls) | None | `slot` 1–5 and at least one of `weekdays`. Split heads also need `mattress_side`. The bed rings by its own clock, which Home Assistant can only set with the optional app phone number. `confirm_slot_overwrite` replaces alarms set elsewhere. |
| [KingKoil Smartlife](#kingkoil-smartlife) | None | Provide `time` and `mattress_side`. Set alarm adds a new record, optionally repeating on `weekdays`. |
| [Langjue](beds/langjue.md#clock-and-alarm) | From the bed's preset list, required to turn on | One-time or repeating on `weekdays`. For sequential pairs, set each side in a separate action. |
| [Mianchong Sleep bed base](#mianchong-sleep) | None | `slot` 1–5 is required, with `weekdays`. Alarms are numbered without gaps. A `time` with `enabled: false` stores an alarm that is off. |
| Dorsal saved projects with alarm modes | [From the project’s wake actions](beds/richmat.md#dorsal--roomi) | `slot` 1–7, `weekdays` or once. Turning off preserves the stored time, mode and weekdays. |
| Richmat app calendar models | From the model's alarm list | `slot` 1–7, `weekdays`; `mattress_side` for the vibrating mattress |
| RMControl | From the product's alarm list; required to turn an alarm on | Repeating products require `slot` 1–7 and at least one weekday. Others: once, as a countdown |
| [SleepMor and Longlife](beds/richmat.md#richmat-remote-apps-family) | From the product's alarm list; required to turn an alarm on. QKRN also takes `wake_up` and `none` | Weekly products: `slot` 1–7, with optional `weekdays`. Others: once, as a countdown. QKRN: `massage`, `light` and `sound: music_1` to `music_3` with `wake_up` or `none` |
| [Nisco Base, Velocity Sleep, Perdormire](beds/richmat.md#richmat-brand-apps-family) and [Position Beds](beds/richmat.md#position-beds) | From the product's alarm list; required to turn an alarm on | Weekly products: `slot` 1–7, with optional `weekdays`. Base Plus and IQRM: once, as a countdown |
| [Sleeptone](beds/okin-nframe.md#sleeptone) | `memory_1`, `memory_2`, `massage` | Choose one when enabling the alarm. Both memory choices require `confirm_custom_position: true`. No weekday or slot choice. |
| Shuda | `memory_1`, `flat`, `zero_g` (required to turn on) | Slots 1 and 2, optionally repeating on `weekdays`. Memory 1 needs `confirm_custom_position: true`. Turning off keeps the reported schedule |
| SIMMONS | `custom_position`, `flat`, `anti_snore` (regular bed) | `slot` 1–2, `weekdays`, `confirm_custom_position`. Both alarms are read from the bed first |
| [SIMMONS+](beds/keeson.md#alarms-and-clock) and [SIMMONS HK](beds/keeson.md#simmons-hk) | `zero_g`, `head_up` (required to turn on) | `slot` 1–3, `weekdays` or once. All three alarms are sent together. The first change, also one that turns an alarm off, needs `confirm_slot_overwrite: true` because it erases the alarms set in the app |
| [LACLOUD Pharaoh](beds/keeson.md#pharaoh-alarm-and-clock) | `memory_1` (A), `memory_2` (B) (required to turn on) | One daily alarm. Select all seven weekdays and set `confirm_custom_position: true` |
| Solace | `none`, `zero_g`, `memory_1` | `weekdays`, `massage`, `sound` |
| Sophie (Solace) | `none`, `zero_g`, `memory_1`; side models `none`, `zero_g_left`, `zero_g_right`, `zero_g` | `weekdays`, `massage` (not QMS2), `sound: alarm` rings. Once the bed reports alarm support |
| [Stareep S3](beds/stareep.md#s3-mi) | None | On S3 Air, S3, S3 Pro and S3 Ultra, choose `slot` 1 to 3 and `mattress_side` (default left). Optional `weekdays`. The other alarms stay unchanged. To turn an alarm off without its time, the bed must have reported it. |
| [Stareep R3 with the 1.1.0 app profile](beds/stareep.md#r3-fi) | `none`, `zero_g` | One alarm with optional `weekdays` and `massage`. Choose `sound: alarm` to use the buzzer. Use `sync_clock` to set the bed clock |
| Superior sleep | `wake_mode_1`, `wake_mode_2` (the app's M1 and M2) | `weekdays`. Turning the alarm off clears its time and days |
| SUTA Smart Home (models whose app has an alarm) | None | `weekdays` or once. To turn an alarm off, send the same `time` and `weekdays` it was set with |
| Symphony Sleep | `none`, `memory_1`, `memory_2` | Once |
| Symphony Sleep Sense | By product | `weekdays` |
| [Tempur China](beds/keeson.md#tempur-china) | `zero_g`, `tv` (required to turn on) | `slot` 1–3, `weekdays` or once, `massage` (foot vibration). All three alarms are sent together and replace the ones set in the app |
| ComfortBase (Elevation, Ascend, Triton, Regal, KD400, SS500) | `none`, `memory_1`, `memory_2` | Optional `massage_intensity` 1–3 and `massage_duration` 10/20/30. Intensity enables the massage options and wave uses the current bed control selection. Omit `massage`, and omit intensity to leave massage off |
| Hestia Motion | `none`, `memory_1`, `memory_2` | Optional `massage`, `massage_intensity` 1–3 and `massage_duration` 10/20/30; wave uses the native selector. No weekdays. Native controls also support intensity zero |
| Ultramatic (ORE) | `none`, `massage`, `memory_1`, `memory_2` on the older bed route; `tv`, `massage`, `zero_g` on the newer | `weekdays` or once. Turning it on needs a `wake_action`; connect once first so the route is known |
| [AI MATTRESS](beds/stareep.md#ai-mattress) | None | On alarm models, choose a `slot` from 1 to 3 and a `mattress_side` (default left). Wait for that side’s list before editing. Optional `weekdays`. |
| [TSC SensAI Mattress](beds/stareep.md#tsc-sensai-mattress) | None | On alarm models, choose `slot` 1 to 3 and `mattress_side` (default left). Optional `weekdays`. Wait for the alarm list before editing. The other slots stay unchanged. |
| Ultramatic Smart Bed | `massage`, `zero_g`, `memory_1` (required to turn on) | `weekdays` or once. Left, Right and Both set the A, B and AB alarms; a standalone bed uses its configured side. Turning off without a time keeps the reported alarm's other fields; refresh the alarm first |
| [Vitapur RisePro](beds/jiecang.md#vitapur-risepro) | `flat`, `zero_g`, `anti_snore`, `yoga`, `sleep`, `wake_up`, `memory_1`, `memory_2` | `weekdays` or once. Massage levels 0–3 when fitted; on left and right layouts head is the right side and foot the left. |
| Yamada | By app version | `slot` 1–2, `weekdays`. Refresh the bed's alarms first |
| [ZLEEP AI](beds/zleep.md) SMART BED | `zero_g`, `reading`, `tv`, `flat`, `anti_snore`, `sleep`, `leisure`, `memory_1`, `memory_2` (required to turn on) | `slot` 1–5, `weekdays` or once. Saved memories need `confirm_custom_position: true`. Turning off keeps the stored alarm |
| [SLEEPONE AI and SE SLEEP](beds/zleep.md) SMART BED | `zero_g`, `reading`, `tv`, `flat`, `anti_snore`, `sleep`, `leisure`, `sleep_aid`, `memory_1`, `memory_2`, and from firmware revision 14 `get_up`, `gaming`, `yoga` (required to turn on) | As ZLEEP AI |
| [ZLEEP AI, SLEEPONE AI and SE SLEEP](beds/zleep.md) AI MATTRESS | `wave`, `breath`, `undulation`; `wave` when left out | `slot` 1–5, `weekdays` or once. `mattress_side` chooses the side, and is required on the A8 and A12 |
| [ZLEEP AI, SLEEPONE AI and SE SLEEP](beds/zleep.md) AI PILLOW | None | `slot` 1–5, `weekdays` or once |
| Casper Base, classic Richmat apps, Galaxy Bed Control, GM Control, Good Vibe Sleep, HJBed, Hush Base, Majestic Home, MLILY, MLILY Remote, OKIN SleepEase, Okimiki, Power Bob Base, Richmat app (`richmat_app` bed type), Snore Monitor, SonicSleep | Use the bed's own action | See [Casper Base](#casper_base), [classic Richmat apps](#richmat_classic), [Galaxy](#galaxy), [GM Control](#gmmotor), [Good Vibe Sleep](#good-vibe-sleep), [HJBed](#hjbed), [Hush Base](#hush_base), [Majestic Home](#majestichome), [MLILY](#mlily), [MLILY Remote](#mlily-remote), [OKIN SleepEase](#doublesleep_configure), [Okimiki](#okimiki), [Power Bob Base](#bobpowerbase), [Richmat app](#richmat_app), [`onlysnore_set_alarm`](#onlysnore_set_alarm) and [SonicSleep](#sonicsleep) |

### Estimated positions

Beds without position feedback can learn travel times and save positions.
Their actions all start with `estimate_` (`estimate_save_position`,
`estimate_recall_position`, `estimate_set_reference` and others) and are
described in [Estimated positions](ESTIMATED_POSITIONS.md#actions).

## Support Bundle


`generate_support_bundle` records the bed's settings, its connection and
pairing details, what it sends over Bluetooth, nearby beds and the recent
commands, and saves a file to attach to a bug report. Only an administrator can
run it. `capture_duration` is 10 to 300 seconds (default 120); `include_logs`
defaults to `true`. Give exactly one bed (`device_id`) or a Bluetooth address
(`target_address`) for a bed that is not set up yet. The logs include recent
Home Assistant Bluetooth messages, messages from reachable ESPHome Bluetooth
proxies, and the latest setup or pairing attempt for that address. Debug logging
is turned on during setup, pairing and the capture, then put back as it was. The
action is available as soon as setup starts, before a bed is added.

In **Browse unsupported Bluetooth devices**, a possible match for AI智眠
shows **AI智眠?**. The report's advertisement section includes the app's
scan result and any protocol or bed version it can infer from that packet.
Several apps use these Bluetooth names and services. This hint helps identify
the receiver without selecting a controller or enabling AI智眠 commands.

**Delavender AI?** in the same browser means the device advertised a name
starting with `M3`, `M6`, `H1`, `D4`, `D2` or `L2` and manufacturer data.
The report's `delavender_scan` section describes the layout the iPhone app
would show, including the side choices, firmness zones and visible tabs.
For example, an M61S has two adjustment groups even though the app hides the
pressure side picker. A match on the shared Bluetooth service and both
characteristics appears as `shared_gatt_match` when the capture can check it.
Other apps use the same names and service. This is identification only.
Home Assistant offers no Delavender controls and omits the receiver ID and
raw notifications from the capture.

See [Getting Help](GETTING_HELP.md) for the capture procedure, privacy details,
and how to download the report.

# Bed-specific actions
These actions also accept the optional `side` of a combined bed. Each checks every
selected bed before changing any.
## Adaptiq Sleep

<a id="adaptiq_profile"></a>
Use `adjustable_bed.adaptiq_profile` with one mattress `device_id`. For a combined
bed choose one physical `side`. The separate `posture` setting means how you sleep.

```yaml
action: adjustable_bed.adaptiq_profile
data:
  device_id: YOUR_MATTRESS_DEVICE_ID
  operation: apply
  body: square
  weight_kg: 80
  posture: back
  confirmed: true
```

Supply `body` and `weight_kg` together to start a new profile. This replaces
the previous profile and its assignments, so set `confirmed: true` unless previewing.
Turn off detection before replacing an active profile or use `select_profile`
to update the presets and detection together. Later calls can
reuse its calculated levels. Home Assistant automations and traces can retain
action inputs. Keep personal details out of shared examples. The integration
stores the calculated settings separately for each mattress.

| Operation | What it does |
|---|---|
| `apply`, `select_posture` | Send all five zones. Choose `back`, `belly`, `side` or `undefined` for calculation. A new posture uses the selected adjustments until you save its own. Replace `general` with an integer from −5 through 5 or supply five integer `adjustments`. |
| `edit_zone`, `store_edit` | Set a visible `zone` (1–5 on V1, 1–4 on V2) to an absolute `level` (0–1 in tenths), even if the suggested firmness exceeds the slider range. The first sends all recalculated targets. The store version sends only that zone. |
| `onboarding_edit` | Reproduce the app's initial setup. Sliders 1–4 set the next zone's adjustment to zero or one. V1's slider 5 sends all five unchanged. Use `edit_zone` for ordinary changes. |
| `preview_code`, `import_code` | Supply a seven-digit `comfort_code` as text. Preview needs a defined body shape and immediately changes the bed without saving. Import sends the targets again and selects the result. Neither writes the automatic presets. |
| `reset_zones`, `reset` | Clear zone adjustments while keeping the overall adjustment, or clear both. Both send all targets. |
| `assign`, `remove`, `unassign` | Assign or delete the selected posture and send all three presets. Use `unassign` to keep its saved values. Missing assignments send zeros. Removing a required preset disables detection. |
| `onboarding_assign`, `onboarding_remove` | Send only this posture's calculated values, even when removing its assignment. Incomplete assignments disable detection. |
| `onboarding_toggle` | Set `enabled` to assign available saved postures and enable detection when all three exist. Setting it to false disables detection. Newly assigned presets are written before detection is enabled. |
| `generate` | Copy the selected adjustments to missing postures and send all presets. Existing presets stay intact. Assign the source first to assign the generated postures too. |
| `save_main` | Send the selected preset and current targets. Set `assigned` to true to assign this position, or false to preserve a different assignment. An unassigned preset sends zeros. |
| `save_profile`, `save_position` | Send all presets. Saving a position also sends the current targets. Use `assign` to replace an automatic preset with a different imported position. |
| `select_profile` | Update presets, detection and targets. Set `enabled` to request detection with three assigned presets. Set `reapply` to true to send the presets on subsequent connections and send targets when Flow is off. Set it to false to turn off replay. |

Before clearing any unassigned preset, the integration turns off detection.
If that write fails, it leaves the presets untouched. This also applies when
restoring an incomplete profile on reconnect.

Posture presets always contain five firmness values. A V2 sweep sends the fifth
target if the mattress exposes it. Use `apply` without extra fields to resend
your saved firmness after previewing a comfort code.

If a change is interrupted after a preset clear starts, the saved posture
is kept, but its assignment and automatic replay are disabled. Assign the
posture again before enabling detection. To resume automatic replay, use
`select_profile` with `reapply: true`.

Set `confirmed: true` for import, reset, assignment, removal, generation, saves
and profile selection. For the calculations and feedback see
[Adaptiq Sleep](beds/adaptiq.md).

## Aging in Place

<a id="agingplace_action"></a>
**`agingplace_action`**: Run one of the bed's actions. Flat ends a cycle or self check; Release held control stops a held key. In and Out are held with Hold control.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Action | The action to run. Read and Anti-snore send the same command. One of `light` (Under-bed light), `massage` (Massage cycle), `zero_g` (Zero gravity), `anti_snore` (Anti-snore), `read`, `flat`, `release` (Release held control), `circulation` (Circulation cycle), `sleep` (Sleep cycle), `relax_cycle`, `diagnostic` (Self check), `device_info` (Refresh device information) or `cancel` (Cancel cycle or self check). |

<a id="agingplace_set_setting"></a>
**`agingplace_set_setting`**: Set light brightness, massage duration or motion light duration.

| Field | Name | Meaning |
|-------|------|---------|
| `setting` | Setting | The setting to change. One of `brightness` (Light brightness), `massage_minutes` (Massage duration) or `motion_minutes` (Motion light duration). |
| `value` | Value | Light brightness 0 to 100, massage duration 1 to 60 minutes, or motion light duration 1 to 30 minutes. |

See [Aging in Place / Dawn House](beds/keeson.md#aging-in-place--dawn-house) for the bed's controls.

## AI Bed controls

<a id="ai_bed"></a>

`adjustable_bed.ai_bed` supports `inflation`, `vibration_apply`,
`vibration_preview`, `privacy_pin` and `settings_query` on the explicitly selected
primary 305 subset. Use `set_alarm` for wake schedules and `sync_clock` for local
MCU time. Inflation weekdays accept weekday names `monday` through `sunday` (or integers 0–6). An
enabled schedule needs at least one weekday. Disabling inflation first reads
a fresh schedule so its hour/minute are preserved.

Vibration strengths are 1–15 with mode 0–2, on M2/M3 names. Preview durations
are 3, 5, 10, 15 or 30 seconds. Preview requires current original strengths,
ends with both channels off and restores strengths on the original connection.
Privacy accepts a three-digit `pin` with `confirmed: true` and disconnects after delivery.

Use `sleep_aid` with `head` and `foot` gears from 0 to 10 and a `duration` of
0 to 60 minutes. Zero minutes leaves timed ending off. Set `confirmed: true`
when all three values are zero; the Sleep aid reset button restores the app's
defaults instead. Like the app's Save, the action first writes the Sleep Aid
music and writes the gears 5 seconds later. Set `music_stop: true` with a
`music_track` (1 to 12, or 10 when the bed reports 10 tracks), `music_volume`
(0 to 30) and `music_minutes` (1 to 60) to stop the bed's music after that
time; without it the timed music stop is turned off. The action is available
on the primary route, on 202, 207 and 209 with an M1, M2 or M3 Bluetooth name,
and on MPE Smart Bedding 309 and on its 202, 207, 209, 305 and 307 with an M1,
M2 or M3 name. `settings_query` sends the app's Settings queries wherever it
has that page: the primary route, MPE 305, 307 and 309, and 202, 207 and 209
with an M1, M2 or M3 name. All five AI Bed V2 models accept `set_alarm` for
wake schedules. Models 201 and 203 also accept `sync_clock`.

Bed music, voice prompt volume and bone conduction are entities; see
[Bed music, voice and bone conduction](beds/ai_bed.md#bed-music-voice-and-bone-conduction).

See [AI Bed](beds/ai_bed.md) for controls, limits and untested hardware status.

<a id="ai_bed_qc"></a>

`adjustable_bed.ai_bed_qc` runs the production-line diagnostic for a single
receiver. Select the bed or one side of a pair and set `confirmed: true` after
clearing the bed. The selected checks can move the bed, inflate its airbags,
and operate its heat, vibration and light. Both lift checks run together when
selected. The other checks run in the order you select them.

The action requires a live ESP32 M3 Bluetooth name on the primary route or
shared V2 models 202, 207 and 209. Use Stop to cancel a check. Stop and
accessory cleanup are sent on the link that ran the check. If a lift stalls or
times out, the action stops both lifts. An interrupted lift check returns
`untested`.

`items` accepts `head_lift`, `foot_lift`, `head_vibration`, `foot_vibration`,
`left_waist`, `right_waist`, `constant_heat`, and `under_bed_light`. Capture the
action response to read `verdicts`, keyed by check. Each entry includes
`result`, `reason`, and `presence`. Missing or incomplete feedback can return
`untested` or `needsManual`. A receiver that reports the requested accessory
as absent returns `notEquipped`.

## AI MATTRESS

`stop_all` cancels queued commands and reports that physical Stop is
unavailable. A target already sent to the bed may keep moving.

<a id="ai_mattress"></a>

`adjustable_bed.ai_mattress` takes one `device_id`, an `action` and its
`settings`. The [Bluetooth name](beds/stareep.md#ai-mattress-models)
selects the controls. Times are local and use whole minutes. Use
`mattress_side` for `left` or `right` on one mattress. Use `left` when
pad zones are linked. Use full lowercase day names in `weekdays`.

```yaml
action: adjustable_bed.ai_mattress
data:
  device_id: YOUR_BED_DEVICE_ID
  action: firmness
  settings:
    zones: [left_shoulder, left_waist]
    level: 50
```

| Action | Settings |
|---|---|
| `sleep_window` | `mattress_side`, `start`, `end` |
| `firmness` | `zones` and one `level` from 15 to 100 in steps of 5 |
| `step_firmness` | One `zone` and `increase` (true or false). Steps by 5 from the reported value. |
| `recall_pressure` | `levels` mapping zones to individual values from 15 to 100 |
| `recall_motor` | `mattress_side`, `head` and `foot` levels from 0 to 20 |
| `recall_heat` | `temperatures` mapping tiles to degrees Celsius from 30 to 42 |
| `heat_schedule` | Tile `zone`, `enabled`, `start`, `end`, `weekdays`, `preset` and current `temperature` in degrees Celsius from 30 to 42 |
| `pad_temperature` | `mattress_side` and `temperature` in the pad’s current unit, 16 to 40 °C or 60 to 104 °F. Turn the pad on first. |
| `reserve` | `enabled`, `start` and `hours` (4, or 2 on eligible firmware) for the next anti-mite cycle |
| `edit_plan` | `mattress_side`, `slot`, `start`, `end`, `weekdays`, `enabled`, `ai`, `temperatures` and optional `durations` |
| `toggle_plan` | `mattress_side`, `slot`. Activating a plan disables the other slots. |
| `delete_plan` | `mattress_side`, `slot`. Linked deletion affects both sides. |
| `upload_curve` | `mattress_side`, `slot`, `points` (1 to 36 values from 0 to 6553.5, sent to one decimal place) |

Prefix firmness zones with `left_` or `right_`. Choose `shoulder`, `waist`
or `hip`. Six-zone models also have `back`, `spine` and `leg`. Heat tiles
are `left_1`, `left_2`, `right_1` and `right_2`. The schedule editor uses
all four tiles even on beds with one manual heat side. Recall actions take the
settings themselves. No online library is needed.

Set `confirmed: true` alongside `settings` to write a heat schedule, edit,
toggle or delete a plan, or upload a curve. Wait for the pad to report its three
slots before editing. Choose a `slot` from 1 to 3. Linked edits replace both
lists using the left side. Each plan has three `temperatures` from 16 to
40 °C. Manual plans take three integer `durations` from 0 to 255, defaulting
to `[2, 0, 0]`. With `ai: true`, choose 19, 24 or 28 for the first and last
temperatures. The interval determines the durations. Supply any curve
points separately.

## Air-Pedic

<a id="air_pedic_firmness"></a>
**`air_pedic_firmness`** sets one sleeper's firmness in one adjustment.
Supply at least one zone. The mattress is read first to preserve an omitted zone.
It also works with the air units of the Instant Comfort 1.6 and Personal Comfort 1.6 apps.

| Field | Name | Meaning |
|-------|------|---------|
| `sleeper` | Sleeper | `left` or `right` as the app shows it. Air-Pedic views the bed from its foot. |
| `middle` | Middle firmness | A whole number from 10 to 50 for ANM or 10 to 99 for RAS. |
| `head_foot` | Head and foot firmness | The same range, applied to both ends. Omit on two-port ANM. |

Use [Stop](#movement-and-memory) to interrupt an adjustment. On RAS this stops the
whole pump. See the [Air-Pedic guide](beds/air-pedic.md).

## Aireloom Adapt / React

<a id="aireloom_adapt"></a>

Use `adjustable_bed.aireloom_adapt` on one [pressure mattress](beds/aireloom-adapt.md).
Choose the operation and save the response privately. Action inputs, responses,
and enabled sensors can contain health data and can remain in Home Assistant
history or automation traces. Avoid sharing them.

```yaml
action: adjustable_bed.aireloom_adapt
data:
  device_id: your_mattress_device_id
  operation: status
response_variable: mattress
```

- `status` returns pressures in mbar, presence, movement, session state, targets
  with units, display levels and device information. `configuration` reads
  calibration and model settings. Use the shared `sync_clock` action for time.
- `measure` takes the third status sample as the baseline. It waits for five of
  the next ten samples to show at least two selected chambers occupied. The
  response gives nonnegative pressure changes, with each value repeated for
  a one-sided measurement. Allow fresh readings to arrive within 30 seconds.
- `apply_profile` requires `confirmed: true`. Choose `mattress_side` for F4
  (`left`, `right`, or `both` for saved settings). Other layouts select their
  own side. Supply `levels` as a **quoted string** of eight or twelve digits.
  Manual entries use 1–6. For example, `"11223456"` applies the six levels
  in order. Use 0–5 for `saved`, `edit`, `physical` or `virtual`. A mapped
  result uses digits 2, 4 and 5–8. The other sources use 1, 3 and 5–8.
  Mapping itself is external. The mattress reports settings before the clock
  sync. Check actual pressure with `status`.
- To calibrate during a profile change, include both `weight` and `height`
  in kg and cm. Nonpositive inputs skip calibration. With `imperial: true`,
  supply pounds, whole feet and `inches`. Mapped results convert to whole kg
  and cm. **Fresh manual profiles send pounds and whole feet directly** and
  require the inches field even though it is omitted on the wire. Saved and
  edited profiles use the stored values as given. Calibration truncates to
  one byte and replaces 255 with zero. A failed calibration halts the change.
- `stop_session` requires `confirmed: true` and, on F4, `mattress_side`.
  It synchronizes the clock and requests the end of sleep recording.
- `download` synchronizes the clock and returns recording status, available
  stop choices, proposed corrections when idle and sleep history. Use
  `correct` with `confirmed: true` to apply needed corrections before download.
  End an active session separately and wait for standby before correcting.
- **Erase permanently removes sleep history.** Save the complete download
  first. If the first session contains movements and recording is idle, copy
  its `archive` value to a separate `erase` call with `saved: true` and
  `confirmed: true`. The integration checks the same mattress again and
  refuses to erase changed or incomplete data or proceed if it observes new
  recording activity. Keep the mattress unused throughout. The device erases
  all sessions and cannot lock a specific download. After a reload or a failed
  check, download again. Check the response for `erased` or `erase_failed`.

### Supervised pressure test

Keep everyone off the mattress. The test changes pressure across both sides
even on F2 or F3. On Single it changes the first six chambers only. Each step
requires both `empty: true` and `confirmed: true`. Stay present throughout.
Leaving the sequence early can leave the mattress at the high setting.

1. Run `quality_high` to request 127 mbar. Read the returned baseline.
   `SE` means at least one reading was below 140 mbar. Otherwise it returns `S`.
2. Accept that result with `quality_wait`. Wait at least ten minutes.
3. Run `quality_compare`. A drop greater than 10 mbar returns `X`, otherwise `E`.
4. Accept the comparison with `quality_low` to request 10 mbar. Each active
   returned setting must equal 10. A separate live reading determines whether
   to retry chambers outside 5–14 mbar, up to three times. Check the result
   and restore your preferred settings explicitly.

Each step reconnects as needed. The baseline stays in memory for this mattress
and layout. A reload loses it. No results are sent to an account or server.

## AR Connect
Choose the native-bed or independent headboard route in setup. These actions
accept the selected device, with the shared `side` field when needed. The
[AR Connect guide](beds/linak.md#ar-connect) describes the controls and limits.

`ar_connect_move_sections` takes `directions`, a map of available sections to
`up` or `down`, and `duration_ms` (1–60000). It preserves the app's pair
precedence; selecting more sections does not create an arbitrary motor bitmask.
Select one physical receiver: a combined parent requires `side: left` or `right`,
or target its child device. Shared timed, held and preset actions apply the
same recipient limit. Whole-bed STOP remains available.

```yaml
action: adjustable_bed.ar_connect_move_sections
data:
  device_id: YOUR_DEVICE_ID
  directions:
    back: up
    legs: down
  duration_ms: 2000
```

`ar_connect_mood` takes `repeat`, `delay` in minutes (1, 2, 5, 10, 20, 30, 60
or 120), and exactly five `colors` objects. Each object has `hue` (0–1), `tint`
(0.5–1) and `brightness` (0–1). Hue follows the app's blue-to-green palette.
Use the normal RGBW light for live color and power.

`ar_connect_routine` takes `action: create`, `update`, `delete` or `refresh`. Update/delete
require an `id` returned in the headboard's routine list, available as attributes
of its disabled-by-default routine sensor. `refresh` reads a complete list on
the current connection. The sensor's `ar_headboard_last_created_routine_id`
attribute retains a device-returned creation id independently of the list;
readback must establish the stored record before editing or deleting it.
Creation/update accept `enabled`,
`mode` (`wake` or `sleep`), `hour`, `minute`, `duration` and `weekdays`. The same
minute durations apply as mood delay. On headboards with sound, `track` picks one
of the sounds listed in the routine sensor's `ar_headboard_soundtracks`
attribute and `volume` sets 0–100. The headboard lists its sounds after it
connects; a routine with a sound waits up to 10 seconds for that list. A new
routine starts at volume 50, as in the app; without `track` it has no sound. An update keeps the sound and
volume it does not set. Light-only headboards refuse both fields. Update removes
the old record before creating its replacement, so a failed creation can leave
it removed. Its new id comes from the headboard, never from a local counter.

Use shared `set_alarm` to create a wake routine with `enabled: true`, time,
duration and optional weekdays. To turn an existing routine off, update its real
id with `enabled: false`; `set_alarm` cannot guess the record to cancel.

## Askona

### `askona_position`
Choose one Askona receiver. Home Assistant stores its named
positions by receiver and model, so they survive a restart. Save and recall
require position feedback from the current Bluetooth connection. Save stores
the reported head and foot angles. Recall uses the receiver's model to reach
both saved angles.
List and delete work while the bed is offline.

| Field | Meaning |
|---|---|
| `device_id` | The Askona bed or the device for one side. |
| `side` | Choose `left` or `right` when targeting the parent device of a combined bed. |
| `operation` | `save`, `recall`, `list` or `delete`. |
| `name` | Required for save, recall and delete. Use 1 to 40 characters. Saving with the same name replaces the position. |

The `list` response contains `positions`. Each entry contains `name`, `back`
and `legs`, with both angles in degrees.

## Auto Pilot 2.0

<a id="auto_pilot_2"></a>

Use `adjustable_bed.auto_pilot_2` on one [Diamond mattress](beds/auto-pilot-2.md).
Capture its response. Home Assistant includes the `people` and `profiles`
inputs in `call_service` events. By default Recorder can retain these even
for a one-time call. Check event recording and access to automation traces
before entering personal measurements. The integration does not contact
a vendor service or store sleeper profiles in the configuration entry.

```yaml
action: adjustable_bed.auto_pilot_2
data:
  device_id: YOUR_DEVICE_ID
  operation: firmness
  mattress_side: left
  firmness: medium_firm
response_variable: adjustment
```

Use `mattress_side` for a side within the mattress. Omitting it uses the
current selection. A one-person mattress always selects `both`.

| Operation | Inputs and result |
|-----------|-------------------|
| `status` | Latest status, firmware, occupancy, sleep readings, live pressures and touched sides |
| `pressures`, `stop_pressures` | Start a 30-second live stream or stop it early. Read the samples with `status`. |
| `firmness` | Select `soft`, `medium`, `medium_firm`, `firm` or `extra_firm`. Optional `offsets` maps each side or `default` to all five named values. Complete sets are rounded and limited to 0–40. |
| `stop_firmness` | Stop ordinary level application on the currently selected side, including both. Returns `idle` when inactive, `cancelled` before submission or `sent` after the stop write succeeds. |
| `fine` | Set `shoulder` and `lumbar` to −5 through 5. Only the change from the previous setting is sent. |
| `calibrate_sensors` | Confirm calibration of the mattress motion sensors. |
| `configure`, `rotate` | Confirm and supply `people` as described below. |
| `prepare`, `guided_levels`, `guided_fine`, `back`, `lateral`, `finish` | Run the guided measurements below on an eligible side. |
| `save`, `discard`, `restore` | Finalize changed realtime profiles on an empty bed. |

### Sleeper setup

Set `confirmed: true` and provide `people` keyed by the selected side.
Use the measurements shown in the app, for example
`left: {weight: 70, height: 175, age: 36, sex: female}`. Software 0.1.5 and
later requires age and sex. On a legacy model add the optional `chambers`
list of up to twelve integers. Rotation accepts the owned left and/or right
profiles, in their original positions. It puts the right user first and the
left user second, using zeros for an absent sleeper.

### Guided calibration

Set `confirmed: true` and `eligible: true` for each step only after checking
that the app allows calibration on that side. Stay on the same connection.

1. Leave the mattress empty. Call `prepare` with `empty: true`.
2. For guided adjustments use `guided_levels` with the four app `levels`
   (default 2 each), or `guided_fine` with shoulder and lumbar values.
   Guided fine settings are absolute.
3. Call `back` when lying on your back and `lateral` when lying on your side.
   Each call measures and stores that posture.
4. When measurements are complete, leave the bed and call `finish` with
   `empty: true`. For one person, measurements come from the left but
   the stored selector remains both. Check `reply_received` in the response.

### Realtime changes

For `save`, `discard` or `restore`, check the bed is empty, then set
`confirmed: true` and `empty: true`. The selected side's angle is checked
once, even when earlier adjustments touched another side. Supply `profiles`
for each touched key in `status`. Use real values from your existing
calibration in place of these examples.

```yaml
profiles:
  both:
    owned: true
    calibrated: true
    identified: true
    initial: soft
    override: true
    effective: [10, 10, 10, 10]
    baseline: [12, 12, 12, 12]
    current: [15, 15, 15, 15]
    effective_levels: [1, 1, 1, 1]
    baseline_levels: [2, 2, 2, 2]
```

All touched profiles must be yours and calibrated, with effective and
baseline pressure arrays. A setting or pressure must have changed. Provide
`initial` to count a change in firmness selection.
Save also requires current pressures. Set `identified` only if the profile
and device are both identified in the app. Leave out the identifiers
themselves. Save skips unidentified sides and returns average pressures in
first-touch order. For one person both sampling and storage use left.
Discard replays effective levels. Restore requires an existing override
and replays baseline levels. Neither operation stores calibration.
A side without the corresponding levels is skipped.

## Avocado Adjustable Base

### `avocado_alarm`

On [Plus](beds/richmat.md#avocado-adjustable-base), call this action with
`operation: list` and no slot after the bed reports clock support. Check the
**Bed alarm status** sensor's `avocado_alarms` attribute. For an existing slot
(1–7), choose `enable`, `disable`, `delete` or `delete_and_refresh`. A switch
preserves the stored schedule. Both delete operations remove the alarm, and
the last also requests an updated list. Confirm each change. If the bed
disconnected while idle, Home Assistant reconnects and requests the schedule
before changing it.

If a combined bed connects to one side at a time, choose **Left** or **Right**
for each change, including `set_alarm`. Home Assistant must read and change
the slot on the same connection. You can list both sides together or use
**Refresh alarms** on one side. Home Assistant collects replies for up to
two seconds per side. Each side's **Bed alarm status** keeps the last list
for display after disconnect.
Changing a slot requires a fresh report on the new connection.

[Avocado 2.0](beds/richmat.md#avocado-20) supports alarms only on the Plus
model (P4RN). It receives schedules without a list request. Use `enable`,
`disable` or `delete` with `confirmed: true` on a slot the bed has reported
since connecting. Neither list operation is available. To write a schedule
with [Set alarm](#set_alarm), supply the slot (1–7), time, wake action and
`confirm_slot_overwrite: true`. Confirm a memory position separately with
`confirm_custom_position: true`. With a time, `enabled: false` writes a
disabled schedule. Without a time it disables the reported alarm in place.

```yaml
action: adjustable_bed.avocado_alarm
data:
  device_id: YOUR_DEVICE_ID
  operation: enable
  slot: 3
  confirmed: true
```

Use [Set alarm](#set_alarm) with a reported `slot` to edit it. The bed
sends no end marker for its list, so a missing slot may still be occupied.
To create an alarm, check the list, specify the slot and pass
`confirm_slot_overwrite: true` only if replacing any alarm there is safe.
Omitting the slot reuses the first available slot only when Home Assistant
has cleared it on this connection.

Choose `tv`, `anti_snore`, `zero_g`,
`lounge`, `memory_1` or `memory_2` as the wake action. Check a saved position
before passing `confirm_custom_position: true` for a memory. Omit weekdays
for a one-time alarm. To disable a slot, pass its number and `enabled: false`.

## Base Remote

<a id="baseremote_settings"></a>
**`baseremote_settings`**: Sets the light color of a Base Remote bed, or changes the Bluetooth group stored in its receiver. The receiver does not confirm a group change and disconnects afterwards.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Setting | What to change. One of `set_color` (Set light color), `set_group` (Set Bluetooth group) or `remove_group` (Remove Bluetooth group). |
| `rgb_color` | Light color | Required for Set light color: the color. |
| `group` | Group | Required for Set Bluetooth group: exactly four printable characters. |

The light color needs the bed to report its light on the current connection.
A group change needs a receiver with the group setting. It goes to the selected
receivers one after another, within twelve seconds in total, and each receiver
disconnects afterwards. Use [`set_alarm`](#set_alarm) for alarms; the light
timeout and aroma times are entities. See the
[Base Remote guide](beds/richmat.md#base-remote).

```yaml
action: adjustable_bed.baseremote_settings
data:
  device_id: YOUR_DEVICE_ID
  operation: set_group
  group: "1234"
```

## Bed Tech

For the [Bed Tech app](beds/richmat.md#bed-tech), use the native movement,
preset, memory, light and massage entities for everyday controls. This is
separate from the newer [BedTech app](#bedtech).

Bed Tech shares `richmat_mh_control` with Nisco and MLILY Supreme, and
`richmat_mh_sleep_mode` with Nisco; their fields are listed under
[Nisco and MLILY Supreme](#richmat_mh_control).

- **[`richmat_mh_control`](#richmat_mh_control)** presses a control, reads a
  setting or sets the app mode used by later controls. On Bed Tech, `action` is
  `press`, `query` or `app_mode` (not `remote_long`), and `motor_group` is
  offered only where the model has it.
- **[`richmat_mh_sleep_mode`](#richmat_mh_sleep_mode)** sets the separate sleep
  and intervention receiver for one or two sleepers. It does not move the bed.

Use [`set_alarm`](#set_alarm) for bed and mattress alarms, and
[`sync_clock`](#sync_clock) for the clock. Calendar alarms need the number of an
alarm the bed reported. **Refresh alarms** reads the alarms, and the **Delete
alarm** button deletes one after you confirm; both start disabled. Each side of
a combined bed keeps its own settings. Light color and aroma timing use
[`richmat_mh_light_color`](#richmat_mh_light_color) and
[`richmat_mh_aroma`](#richmat_mh_aroma) where the bed has them.

## Bedgear

<a id="bedgear"></a>
**`bedgear`**: Change Bedgear settings. Values show as unknown until the bed reports them.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Control | Choose the supported setting or save action. One of `rgb` (Light color), `light_timer`, `sync_mode`, `toggle_sync` (Turn sync on or off), `save_snore` (Save anti-snore position) or `save_memory`. |
| `rgb` | Light color | For Light color: red, green and blue, each 0 to 255. |
| `brightness` | Brightness | For Light color: scales the color, from 0 to 1. Default 1. |
| `minutes` | Light shutdown timer | For Light timer: turns the light off after this many minutes, from 0 (never) to 1439. |
| `wired` | Wired synchronization | For Sync mode: on if the two bases are connected with a cable, off for wireless. |
| `confirm` | Confirm synchronization change | Required to change the sync mode. |
| `slot` | Memory slot | For Save memory: memory slot 1 or 2. |
| `recall_on_release` | Recall after saving | When saving a memory, also move to it afterwards, as the remote does. Not available when saving the anti-snore position. |

### Bedgear settings


Use `adjustable_bed.bedgear` for the light color, the light timer, the sync
between two bases, and saving memories and the anti-snore position. Set the
alarm with [`set_alarm`](#set_alarm), its strength as `massage_intensity`. See
the [Bedgear guide](beds/motomotion.md#bedgear).
Motor covers and the card use the generic held and timed movement actions.

## BedSmart / X-Series

<a id="bedsmart"></a>
**`bedsmart`**: Sets the lighting and aroma of a BedSmart or X-Series bed, or presses a bed button. Use Set alarm for wake-up alarms.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Setting | What to set or press. Each setting needs its own fields. One of `color` (Light color), `light_duration` (Light timeout), `aromatherapy` (Aroma times) or `bed_command`. |
| `rgb_color` | Light color | For Light color: the color. |
| `seconds` | Light duration (seconds) | For Light timeout: seconds, 0 to 300. |
| `aroma_times` | Aromatherapy times | For Aroma times: three numbers, 1 to 60 minutes, 1 to 60 minutes and 1 to 12 hours. |
| `duration_ms` | Movement duration (milliseconds) | For Bed command: how long to repeat a movement button, 1 to 60000 milliseconds. Default 1000. |
| `command` | Bed command | For Bed command: the button to press. Stop turns massage off and ends movement. One of `head_up`, `head_down`, `foot_up`, `foot_down`, `tv`, `lounge`, `zero_gravity`, `anti_snore` (Anti-snore), `memory_one` (Memory 1), `memory_two` (Memory 2), `memory_three` (Memory 3), `flat` or `voice_stop_request` (Stop). |

Each bed of a combined pair keeps its own layout. Light and aroma settings need
the bed to report them first. Use [`set_alarm`](#set_alarm) for wake-up alarms
with the layout's positions and massage. BedSmart has no clock or Bluetooth
rename action. See the [BedSmart guide](beds/richmat.md#bedsmart--x-series) for
the layout controls.
Not yet confirmed on a real bed.

## BedTech

<a id="bedtech_app_command"></a>
**`bedtech_app_command`**: Press one of the selected BedTech model's buttons, on the sleeper side the app uses for it. Movement repeats for the configured number of pulses.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Button | Press a button the model supports. BT9000 adds `frame_front_up`, `frame_front_down`, `frame_rear_up`, `frame_rear_down`, `frame_both_up`, `frame_both_down`, `audio_previous`, `audio_play_pause`, and `audio_next`. |
| `sleeper` | Sleeper | See the sleeper choices below. |
| `side` | Side | Optional side of a combined bed. It must agree with any sleeper selection. |
| `confirm` | Confirm memory overwrite | Set to `true` to save a memory position. |

### BedTech app

`bedtech_app_command` presses a button of the selected
[BedTech model](beds/richmat.md#bedtech). Both receivers of a combined bed
must use the same model. Existing camel-case action names such as `headUp`
continue to work. Use `confirm: true` with `memory1_save` or `memory2_save`
to replace the stored position. `connection_test` raises the first head for
two seconds. A regular movement action uses the configured pulse count.

| `sleeper` | Two receivers | FH model with one receiver |
|---|---|---|
| `1` / `2` | First / second receiver | First head |
| `3` | Both receivers | Both heads; shared commands go out once |
| `4` / `5` | First / second head with foot buttons and Stop on both receivers | First / second head and shared foot |

With no sleeper selection, a combined BT9000 targets its left side for position
controls and stops all assigned receivers with `stop`. Commands such as
`audio_previous`, `audio_play_pause` and `audio_next`
use the first assigned BT9000 receiver. Earlier models default to both sleepers.
An explicit side target must agree with the sleeper selection.

```yaml
action: adjustable_bed.bedtech_app_command
data:
  device_id: YOUR_PAIRED_BED_DEVICE_ID
  action: foot_up
  sleeper: 4
```

## Best Mattress Power Base

Choose the [Power Base 2.0.1 profile](beds/richmat.md#best-mattress-power-base)
and pass its `device_id`. The receiver must support the selected control.

<a id="best_mattress_after_sales"></a>
**`best_mattress_after_sales`** sends an after-sales command. Set
`developer_mode` to true and choose `flat`, `head_up`, `head_down`,
`foot_up`, `foot_down` or `stop_massage` as the `operation`. To toggle
the control box lock, choose `control_box_lock` and set `confirmed` to
true. For a sequential pair, target one side at a time.

<a id="best_mattress_blanket"></a>
**`best_mattress_blanket`** changes both zones on a powered blanket.
For `operation: condition`, set `zone_a` and `zone_b` in degrees Celsius
and select a `mode` of `warm` (25 to 55) or `cool` (16 to 25).
For `operation: delay`, supply `enabled` and `minutes` (0 to 1092).

<a id="best_mattress_blanket_sleep"></a>
**`best_mattress_blanket_sleep`** changes the sleep schedule for `zone`
`a` or `b`. To restore defaults, refresh the blanket settings first and
use `operation: restore`. The current mode and enable setting are retained.

For `operation: set`, supply `enabled`, local `start` and `end` times,
`automatic`, `keep` and the four temperatures (`rem`, `light`, `deep`,
`awake`). Set `mode` to `warm` for 25 to 40 °C or `cool` for 16 to
25 °C. Leave `weekdays` empty to run once. When `keep` is false, supply
`delay_minutes` (1 to 60) for the time to keep running after sleep ends.

<a id="best_mattress_strip"></a>
**`best_mattress_strip`** sets the light strip timer. Groove strips
receive the entered `minutes` value from 0 to 65535. On older RGB and
warm/cool strips, 0 sends the same command as 65535. Use the light's
off control to switch it off immediately.

## BetterLiving2

<a id="betterliving2_diagnostic_action"></a>
**`betterliving2_diagnostic_action`**: Asks the bed for its current alarm or massage status, so its sensors update.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Status | Which status to read. Massage status needs a P2 or P3 control box. One of `refresh_alarm` or `refresh_massage`. |

<a id="betterliving2_massage"></a>
**`betterliving2_massage`**: Sets the head and foot massage levels. 0 turns a zone off.

| Field | Name | Meaning |
|-------|------|---------|
| `head` | Head massage level | Head massage level, 0 to 3. |
| `feet` | Foot massage level | Foot massage level, 0 to 3. |

### BetterLiving2 actions

`betterliving2_massage` works on the P1 control box. Set alarms with
[`set_alarm`](#set_alarm) (`wake_action` `massage`, `memory_1` or `memory_2`;
an empty `weekdays` list means the next occurrence) and the clock with
[`sync_clock`](#sync_clock). See the [BetterLiving2 guide](beds/keeson.md#betterliving2).

## Bryte

Select one [Bryte mattress](beds/bryte.md) with `device_id`. If it belongs
to a combined pair, `side` selects the physical mattress. Always specify
`surface` as `left`, `right` or `both` within that mattress. The actions serve
Bryte Balance and the first-generation BRYTE Bed & Sleep Service mattress, and
refuse what the selected mattress has no request for.

### bryte_control

Use `action: refresh` to query operations or `package` to read the feature
package on firmware 3.6 or later. Use `stop_motion` for the current motion,
`stop_wake` for wake motion only or `stop_surface` for a surface STOP.
`restart` and `reset` require both surfaces. `reset_side` resets the selected
surface settings. On Bryte Balance both resets stop the entire mattress first.

A first-generation mattress also takes:

| `action` | Effect |
|---|---|
| `max_heat`, `heat`, `cool`, `max_cool` | Heat or cool for two hours (firmware 1.0 or later) |
| `automatic` | Start the before-bed temperature setting now (firmware before 1.0) |
| `temperature_off` | Stop every heating or cooling program on the surface |
| `warmer`, `cooler`, `adjustment_off` | Adjust the running overnight program |
| `resume_temperature` | End a pause for poor air quality (firmware 1.0.5 or later) |
| `wave` | Run the wave for `minutes`: 5, 10, 15, 20, 25 or 30 |
| `stop_motion`, `stop_wake` | Stop the wave, or skip today's wake program |
| `check_sensors`, `check_air`, `check_temperature` | Run a bed check on both surfaces, with `confirmed: true` and nothing on the bed |
| `stop_checks` | Stop running bed checks |

Development mode adds `bed_info`, `occupied`, `empty`, `rebalance` and
`disable_rebalancing`. Rebalancing takes a single surface. Restart, resets,
occupancy overrides and rebalancing changes require `confirmed: true`.

### bryte_firmness

Set `mode` to `preview` or `save` with eight `zones` in bed order, each 0–100.
Use `restore` with explicit zones or the last local save. Preview and restore
accept an optional preference `code`. For `equalize` supply a `target` from
0 to 100. For `accentuate` also supply `level`, encoded in tenths.
All modes except preview require `confirmed: true`. A first-generation mattress
has `preview`, `restore` and `save`, without a `code`. Its restore uses the values
saved in the mattress.

### bryte_preferences

Set `confirmed: true`. Send `bed_name` and `time_zone` only with both surfaces.
Side settings include `adaptive`, `mode` (zones, equalize or accentuate),
`privacy`, `country`, `wake_assist`, `wake_surface` (none or wave) and
`offset` (0, 5 or 10 minutes). Assigning a `profile` requires `privacy`,
defaults the country to US, stops both surfaces and refreshes activity.

Providing `days` replaces the schedule. Each row has a `day` (Monday 1 to
Sunday 7) and optional `wake` and `bed` times in minutes after midnight.
Missing times and unlisted days are cleared. An empty list clears the week.
A first-generation mattress accepts `bed_name`, `time_zone`, `privacy`,
`wake_assist`, `wake_surface` and `days`, and keeps the days and times you leave out.

### bryte_timeline

Use `operation: start` with a printable ASCII `content_id`, optional `device`
identity and `duration` in seconds (default 0). Supply the original motion
`timeline` text unless the mattress reports it can obtain the content itself.
The bed receives compact text, compressed from firmware 2.3.6. To stop, use
`operation: stop` with the same device identity. An omitted identity uses the
bed serial. Audio stays on the phone.

## Casper Base

<a id="casper_base"></a>
**`casper_base`**: Sets the light, alarms and clock of a Casper Base, reads its separate sleep sensor, or finds its remote. Only the options your product has can run.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. Light, alarm and clock options run on the bed, sleep data options on the separate sleep sensor, and Find remote on the remote. Only the options your product has can run. One of `remote_find` (Find remote), `light_rgb` (Light color), `light_seconds` (Light timer), `light_off`, `rgb_power` (Light strip on or off), `rgb_color` (Light strip color), `rgb_timer` (Light strip timer), `rgb_mode` (Light strip mode), `rgb_groove` (Light strip rhythm), `rgb_breathe` (Light strip breathing), `alarm` (One-time alarm), `alarm_cancel` (Cancel alarm), `repeat_alarm` (Repeating alarm), `repeat_delete` (Delete repeating alarm), `repeat_query` (Read repeating alarms), `time_sync` (Set bed clock), `sleep_name` (Sleeper name), `snore_detector` (Snore detection), `sensor_time` (Set sleep sensor clock), `sensor_info` (Sleep sensor details), `sensor_part` (Sleep data by period), `sensor_query_part` (Read sleep data by period), `sensor_live` (Live sleep data), `sensor_report` (Sleep report) or `sensor_stop` (Stop sleep data). |
| `value` | Value | Number for the selected option: light timer in seconds (0 keeps the light on), light strip timer (5, 8, 10, 13, 15, 18, 21, 24, 27, 30, 120, 210, 300, 390 or 480), light strip mode (2, 3 or 5) or light strip rhythm (1 to 4). Default 0. |
| `rgb_color` | Light color | Color for Light color and Light strip color. |
| `enabled` | Enabled | On or off for Light strip on or off, a repeating alarm, Snore detection and Live sleep data. Default on. |
| `hour` | Alarm hour | Hour the alarm goes off, 0 to 23. |
| `minute` | Alarm minute | Minute the alarm goes off, 0 to 59. |
| `mode` | Alarm preset | Position the bed moves to when a one-time or repeating alarm goes off. Only your product's alarm positions are accepted. One of `tv`, `zero_g` (Zero gravity), `anti_snore` (Anti-snore), `lounge`, `memory_1`, `memory_2` or `memory_3`. |
| `slot` | Repeating alarm number | Number of the repeating alarm to set or delete, 0 to 255. Default 1. |
| `days` | Weekdays | Days the repeating alarm runs. Any of `monday`, `tuesday`, `wednesday`, `thursday`, `friday`, `saturday` or `sunday`. |
| `part` | Sleep data setting | For Sleep data by period and Sleep report: 1 or 2 on a sleep sensor whose name starts with RM-, or 11, 12 or 13 on one whose name starts with HJ-. Default 1. |
| `report_type` | Report type | Sleep report length: 1 for a day, 2 for a month. Default 1. |
| `year` | Report year | Year of the sleep report, 1970 to 2225. |
| `month` | Report month | Month of the sleep report, 1 to 12. |
| `day` | Report day | Day of the month for a daily report. Use 1 for a monthly report. |
| `source` | Snore sensor | For Snore detection: an entity whose state is 1 while you snore and 0 otherwise. After five snoring readings in a row the bed runs anti-snore. |

### Casper Base

On products with the ordinary under-bed light, `light_rgb`, `light_seconds`
and `light_off` wait for a moving preset to finish. The most recent light and
timer requests are kept during that wait.
The [Casper Base guide](beds/casper-base.md#configuration-actions) explains
each operation and how to add the separate sleep sensor and remote.

## CheersSleep

<a id="cheerssleep"></a>
**`cheerssleep`**: Run one of the bed's controls, such as movement, presets, massage or the light. Every selected bed is checked before any of them changes.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Control | A control this model offers. The controls marked for older models work only on models that use the older app screens. One of `query` (Read bed state), `query_shared` (Read shared state), `position_light_toggle` (Toggle light (position screen)), `color_light_toggle` (Toggle light (color screen)), `light_brightness` (Set color light brightness), `massage_head` (Cycle head massage), `massage_foot` (Cycle foot massage), `massage_mode` (Cycle massage mode), `sonic_back` (Sonic back zone), `sonic_foot` (Sonic foot zone), `sonic_toggle` (Toggle sonic massage), `sonic_mode_1` (Sonic massage mode 1), `sonic_mode_2` (Sonic massage mode 2), `sonic_switch` (Switch sonic control mode), `sonic_increase` (Increase sonic level), `sonic_decrease` (Decrease sonic level), `sonic_level` (Set sonic level), `rgb_preview` (Preview light color), `rgb2_preview` (Preview white light), `rgb_commit` (Save light color), `rgb2_commit` (Save white light), `snore_setting` (Snore response setting), `out_of_bed_setting` (Out-of-bed setting), `yb_massage` (Timed massage), `seven_motion` (Move one side (older models)), `ten_motion` (Move by part (older models)), `ten_recall` (Recall memory (older models)), `ten_save` (Save memory (older models)), `newten_motion` (Move by part (older models, second layout)), `newten_recall` (Recall memory (older models, second layout)) or `newten_save` (Save memory (older models, second layout)). |
| `value` | Value | Number for the selected control: head or foot massage level 1 to 4 (0 steps to the next level; some models only step), sonic level or color light brightness 0 to 100, light color save delay 10 to 120, snore response or out-of-bed setting 0 or 1, timed massage speed 1 to 3, or memory 1 or 2. |
| `rgb` | Color | Red, green and blue, each 0 to 255. |
| `brightness` | Brightness | Light brightness, 0 to 255, for the light color controls of older models. |
| `duration_ms` | Duration | How long to hold the control, in milliseconds; the move controls take up to 10000. For Timed massage, 300 sets 5 minutes and 900 sets 15 minutes. |
| `axis` | Part | For Move one side: which part moves. One of `all`, `back`, `legs` or `lumbar`. |
| `up` | Move up | For the move controls: on moves up, off moves down. |
| `position` | Part number | For Move by part: which part moves, 1 all, 2 back, 3 feet or 4 waist. |
| `sleeper` | Side to move | For Move one side: left or right. It must match the selected side. One of `left` or `right`. |

### CheersSleep bed controls

Choose a control your model offers. The controls marked for older models only
work on models that use the older app screens; Move one side takes `axis` and
an optional `sleeper` that must match the selected side, and Move by part takes
`position`, `up` and `duration_ms`. The light color controls take `rgb`,
`brightness` and a save delay in `value`. For AS-100, AS-200 and CS-400I,
`light_brightness` takes `value` from 0 to 100 while the color light is on.
The [CheersSleep guide](beds/cheerssleep.md) lists which models have which
controls and which settings each side keeps. Not yet confirmed on a real bed.

## Comfort Enhancement 3

<a id="comfort_enhancement3_start_massage"></a>
**`comfort_enhancement3_start_massage`**: Starts a massage program. The bed does not report massage back, so the values only describe what was sent.

| Field | Name | Meaning |
|-------|------|---------|
| `duration` | Massage duration (minutes) | How long the massage runs. Default 10 minutes. One of `10` (10 minutes), `20` (20 minutes) or `30` (30 minutes). |
| `intensity` | Intensity steps | How many steps to raise the intensity, 1 to 3. Wave ignores it. Default 1. |
| `kind` | Massage area or wave | Head, feet, both or a wave massage. Default head. One of `head`, `feet`, `both` or `wave`. |

### Comfort Enhancement 3 / Comfort Plus3


Wake-up programs use [`set_alarm`](#set_alarm) with `slot`, `time`, and the
massage, light and wake position options the selected remote offers. Turning
the alarm off deletes that program. The programs stay stored in the bed while
Home Assistant is disconnected, but Home Assistant cannot list the programs
already stored in it.

## Customatic

<a id="customatic_demo_run"></a>
**`customatic_demo_run`** runs one sitting-up and flat cycle on an
[Independence receiver](beds/okin-nframe.md#independence-customatic-demo).
The phases are two minutes apart. Select one physical bed, set `confirm: true`
and stay with the bed. Use the bed's **Stop** control to end the demo. For a
combined bed, target one side. During the pause, STOP sends fresh neutral
before a sequential pair releases that receiver's link.

<a id="customatic_hold_memory"></a>
**`customatic_hold_memory`**: Holds one or more buttons of the memory page on a Clarity or Remedy remote, as if pressed together. Combinations with Program can change saved positions.

| Field | Name | Meaning |
|-------|------|---------|
| `actions` | Buttons | One to five buttons to hold together: Flat, Zero gravity, Anti-snore, Program and Incline. Jerome's C remote has no memory page. Any of `flat`, `zg` (Zero gravity), `anti` (Anti-snore), `program` or `incline`. |
| `duration` | Duration | How long to hold, 0.1 to 60 seconds. |

<a id="customatic_move_simultaneously"></a>
**`customatic_move_simultaneously`**: Moves up to three motors together, then stops them.

| Field | Name | Meaning |
|-------|------|---------|
| `actions` | Motor directions | Back, legs and optionally lumbar, each set to up or down. Lumbar needs the Remedy remote. |
| `duration` | Duration | How long to move, 0.1 to 60 seconds, then the motors stop. |

## DoctorSleep

Choose the [DoctorSleep profile](beds/richmat.md#doctorsleep) for one receiver.
Use `richmat_mh_control` for a named press, a supported status query or a local
transmit mode. Choose a mode while connected. It resets on disconnect.
Use the confirmed entity for saving or resetting. A light page
accepts `richmat_mh_light_color` and an aroma page accepts `richmat_mh_aroma`.

Use `set_alarm` with a local time and an available wake action or massage.
An ordinary countdown runs once. The 7IRM and AMRN feedback pages take
slots 1–3 and recall the corresponding memories automatically. Omit the wake
action there. With a powered waist panel choose `mattress_side`, intensity
1–3 and either no weekdays or all seven.

On AMRN, B1RN, KJRM, N2RM, N3RM, N4RM and N5RM the original page also
supports weekly schedules. Set a slot from 1 to 7 to edit a reported row.
A new schedule requires `confirm_slot_overwrite: true` because an incomplete
reply can hide an occupied slot. Omit the slot to choose the first missing
number. Choose a wake action and optional weekdays. A per-slot switch keeps
the saved time and weekdays. The confirmed delete button removes the row.
Refresh reloads the list. `sync_clock` sets the weekly clock or the clock
on a feedback alarm page.

## Dorsal / Roomi

Use [`hold_control`](#hold_control) for a held movement. Its control value is the
`held_control` attribute of the button, or `held_control_open` /
`held_control_close` on the cover. Use [`set_alarm`](#set_alarm) to edit an
alarm the bed reported on a saved project with alarm modes. Omit the wake action to keep a
reported slot's mode when changing its time or weekdays. The [Dorsal guide](beds/richmat.md#dorsal--roomi)
lists the project-specific choices.

### `dorsal_alarm`
Choose one physical Dorsal receiver. The optional response to `list` gives
each reported slot's time, weekdays and on/off state. The bed sends records
individually, so an empty response can also mean that no records arrived
during the read window. Use `create_or_replace` only for a slot you intend
to overwrite if it already holds an alarm. The integration refuses to
replace a reported alarm that carries extra firmware settings.

| Field | Label | Meaning |
|---|---|---|
| `device_id` | Bed | The Dorsal bed. |
| `side` | Bed side | Select the left or right receiver of a combined bed. |
| `operation` | Operation | `list`, `toggle`, `delete` or `create_or_replace`. |
| `slot` | Alarm slot | A slot from 1 to 7. Required for every operation except `list`; `toggle` and `delete` require a reported slot. |
| `enabled` | On | Used only for `toggle`. All other stored alarm settings are preserved. |
| `time` | Wake time | Required for `create_or_replace`, in whole minutes. |
| `weekdays` | Weekdays | Days to repeat the new alarm. Omit them to run once. |
| `wake_action` | Wake action | Required for `create_or_replace`. The project must support it. |
| `confirm_custom_position` | Confirm saved position | Required if the wake action recalls a saved memory position. |

## Dream Sense Bed

Select **Dream Sense Bed** and its product in setup. The
[guide](beds/richmat.md#dream-sense-bed) lists each product's controls. Light,
clock, alarm, split mode and vibration settings apply to the whole bed, without
a side. Held controls follow the selected side where the bed supports it. The
app has no Bluetooth rename.

<a id="dreamsense_delete_alarm"></a>
**`dreamsense_delete_alarm`**: Deletes a repeating alarm from the bed's alarm list.

| Field | Name | Meaning |
|-------|------|---------|
| `alarm_number` | Alarm number | The number of an alarm the bed reported. Use Refresh alarms first. |

Turn on the **Refresh alarms** button and the **Alarm response** sensor first;
both start disabled. Press **Refresh alarms**, then read the alarm numbers from
the **Alarm response** sensor's attributes. Every selected bed must have that
alarm.

<a id="dreamsense_light"></a>
**`dreamsense_light`**: Set the bed light color or duration after a Dream Sense Bed, Likimio or +XP BASE receiver reports lighting support.

| Field | Name | Meaning |
|-------|------|---------|
| `rgb_color` | Color | Red, green and blue, each 0–255. |
| `seconds` | Duration | 0 keeps the light on; otherwise up to 900 seconds (15 minutes). On +XP BASE, use whole minutes. On the Blue product: 30, 40 or 50 minutes or 1 to 8 hours, in seconds, or as before up to 300 seconds sent as given. |

Give `rgb_color`, `seconds` or both. The bed must report lighting support first.

Use [`hold_control`](#hold_control) for held controls,
[`sync_clock`](#sync_clock) for products with a clock and
[`set_alarm`](#set_alarm) for one-time alarms and the repeating alarms the bed
reported.

AW MOTION (SilentNight SN300/SN500 and HighClare HC800) also uses
`adjustable_bed.dreamsense_light` for capability-gated RGB and light duration,
and the generic single countdown alarm action. These settings require a physical
bed target and do not accept logical-side routing.

## Enso 2 accessories
Use `enso2_light_color` with the bed’s `device_id` and `rgb_color` as three
channels from 0 to 255. The light timer entity sets 0 to 300 seconds. Zero keeps
the light on.

Use `enso2_aroma_schedule` with `device_id`, `mode_2_minutes` and
`mode_3_minutes` (1 to 60), and `pause_hours` (1 to 12). Each action can target
the side of a two-address pair through the standard `side` field. The receiver
must report the corresponding accessory over Bluetooth.

## ErgoBQ BED actions

<a id="ergobq_scene"></a><a id="ergobq_massage"></a><a id="ergobq_schedule"></a><a id="ergobq_diy"></a><a id="ergobq_unlink"></a>


These actions target `device_id` and accept the common paired `side` field.
ErgoBQ's own A/B/AB route is selected on the receiver; it does not create HA
paired children. See the [bed guide](beds/ergobq.md).

| Action | Parameters |
|--------|------------|
| `ergobq_scene` | `operation`: recall, save or restore (`save` and `restore` require `confirmed: true`); `scene`: flat, tv, zero_g, sleep_aid, memory_1, memory_2, yoga or reading |
| `ergobq_massage` | `zone`: head or legs; complete `on`, `intensity` 0–5, `mode`: wave, pulse, continuous or intermittent, and `minutes` 0–60 |
| `ergobq_schedule` | `task` 1–5; `status` 0 delete, 1 disabled, 2 enabled; `hour`, `minute`, optional `weekdays` (empty is once); `kind`: custom, diy, or reported (1.9) |
| `ergobq_diy` | Saved `mode` 11–30, or a custom mode with existing app `program_hex`. On 1.9, repeat the latest Home Assistant selection after the receiver reports it as playing to stop it |
| `ergobq_unlink` | Explicit association `phase` 2 or 3 on one bed at a time with `confirmed: true`; requires fresh authentication afterward |

A custom schedule includes `position` and `scene`, `massage` and
`sync_massage`, complete `head` and `legs` massage objects (same fields as the
massage action), plus a `light` object with `on`, `brightness` 0–100, `red`,
`green`, `blue` 0–255 and auto-off `minutes` 0–120. Omitted action objects are
off with zero levels. Synchronized head/legs parameters must match.
ErgoBQ BED 1.9 also accepts `scene: none` and preserves the 0–255 byte
values reported for scheduled massage intensity, duration, light brightness
and light auto-off.

A DIY schedule takes a saved `mode` or existing app `program_hex`. On 1.9,
`mode_type: 1` selects a saved mode (11–30). Other numeric types use the
full program. If omitted, the action infers the type from the supplied data.
An explicit null type prevents enabling or disabling a DIY task.

On 1.9, set `kind: reported` to reuse the task's settings. Omit `hour`, `minute`
and `weekdays` to keep their reported values. The action can reconnect and
wait for the startup schedule report, which may arrive after the link is ready. If the task changes
before the write, refresh the list and retry. On a sequential Bluetooth pair,
edit one side at a time. Enable **Reported schedules**
and press **Refresh bed state** to see the receiver's schedules. Optional
`catalog` and `refreshed_catalog` entries are lists of local objects with
`mode`, `mode_type` and `program_hex`. The action matches mode first and
falls back to the program hex. Initialization retains the previous type
when a match has no type. A refreshed match can clear the type and keeps the
previous program when its hex is blank.

Set `confirmed: true` to delete a 1.9 task. A DIY deletion uses the selected
full program or saved mode when available. A DIY call with omitted program
fields defaults to saved mode 11. Set `mode: null` with no program data to
use default custom actions and keep the task, time and weekdays. A successful deletion
requests state after one second if the receiver has yet to report it. A
sequential pair keeps the edited side connected through confirmation or that
refresh attempt.
`sync_clock` sends the local Home Assistant time.

```yaml
action: adjustable_bed.ergobq_schedule
data:
  device_id: YOUR_DEVICE_ID
  task: 1
  status: 2
  hour: 7
  minute: 30
  weekdays: [monday, tuesday, wednesday, thursday, friday]
  position: true
  scene: tv
```

## ErgoSportive

Use `set_alarm` with a slot from 1 to 5. Older ErgoSportive firmware accepts
`zero_g` and `massage`. Firmware with MCU above 2.00 and Bluetooth 2.17 or
later adds `backrest` and the `turn_on` and `turn_off` light effects.
With MCU 2.05 and Bluetooth 2.18 or later, use `fade_on` or `fade_off`.
`light_duration` accepts 1–60 minutes and defaults to 15. These receivers also
accept `wake_action: none` with a light effect.

Use `ergosportive_settings` with the bed's `device_id` and an operation.

| Operation | Fields |
|---|---|
| `timed_flat` | `minutes` of 20, 40, 60, 80, 100, 120, or 240. Zero cancels the Flat timer. |
| `storage` | `enabled`, optional `storage_side` (left, right, or both). Split writes use the receiver's current reported storage settings. |
| `refresh_anti_snore` | Optional `bed_layout` (single or double), used for decoding the head angle. |
| `anti_snore` | `level` (off, low, medium, or high). Active levels need the bed's `intensity`, `samples`, `period`, and `movement` values. Optional `head_angle` is a whole degree from 5 to 30. |
| `anti_snore_schedule` | Sets the app's fixed 06:00 to 21:00 time limit. |
| `massage_timer` | `massage_zone` (head, feet or all) and `massage_minutes` from 1 to 30, as a long press on that zone's massage button in the app. The zone needs its massage control enabled; all zones also needs Hardware218 firmware and a newer control box. |
| `calibrate_motion` | `lift_time`, `lift_speed`, `down_time`, and `down_speed` from the bed model. |
| `calibrate_magnitude` | `magnitude`, two hexadecimal digits from the saved sensor calibration. |
| `calibrate_leave_bed` | `queen_parameters` and `king_parameters`, each 16 hexadecimal digits from the saved leave-bed calibration. |

Calibration and turning off storage require `confirmed: true`. A head angle uses the
selected `bed_layout` (single by default) to choose the lift time. Provide
the model's `lift_speed`, `down_time`, and `down_speed` when they differ
from the app's defaults of 50, 1800, and 50.

## FitBed

### `fitbed_mattress`

Run one confirmed operation on a connected [FitBed](beds/fitbed.md) mattress.
Use an administrator account, supply `device_id`, `operation` and
`confirmed: true`, and request response data. Send inputs in `settings`.

**The profile, pressure and records are private.** They are returned only to
the caller and removed from Home Assistant's service event. Use a one-time
call, since scripts and automation traces keep what you type.

| Operation | Settings and effect |
|---|---|
| `send_profile` | Sends any of the three groups below to the mattress. |
| `level` | Levels the mattress for up to 60 seconds before a measurement. Returns `level`. Keep the bed empty. |
| `capture_pressure` | Measures the person lying in `posture`: `back`, `left_side` or `right_side`. Returns 30 `pressures`, in five rows of six. |
| `upload_pressure` | Stores 30 `pressures` for a `posture`, for example ones measured before. `levels` optionally adds the high and low value, each from 0 to 99, that the mattress reported for a saved position. |
| `read_records` | Returns the stored in and out of bed, movement and pressure records with their times, then sets the clock. |
| `erase_records` | Permanently erases the stored records. Read them first. |

The record operations need **Adjustment speed and sleep records** in the bed's
settings. A record's `mode` and `value` are the mattress's own numbers.

| Profile group | Fields |
|---|---|
| `body` | `sex` (`male` or `female`), `height` 50 to 200 cm, `weight` 20 to 200 kg, `age` |
| `bedding` | `pillow_height` (`high`, `medium`, `low`), `pillow_firmness`, `mattress_feel`, `shoulder_preference`, `waist_preference` and `leg_preference` (`firm`, `medium`, `soft`), all `medium` unless set, and a list of `conditions` |
| `clothing` | `shirt` from `xxs` to `xxxxl`, `trousers` 0 to 100 inches |

The conditions are `cervical_spondylosis`, `left_shoulder_periarthritis`,
`right_shoulder_periarthritis`, `lumbar_pain`, `lumbar_muscle_strain`,
`lumbar_disc_herniation`, `left_rib_pain` and `right_rib_pain`.

```yaml
action: adjustable_bed.fitbed_mattress
data:
  device_id: YOUR_DEVICE_ID
  operation: capture_pressure
  settings:
    posture: back
  confirmed: true
response_variable: pressure
```

## Flexx Motion

<a id="flexx_motion_enable_alarm"></a><a id="flexx_motion_delete_alarm"></a>
Use shared `set_alarm` to create or replace a repeating alarm in slots 1–7,
with a wake action from the selected model. Refresh the bed's alarm list before
`flexx_motion_enable_alarm` (`alarm_number`, `enabled`) or
`flexx_motion_delete_alarm` (`alarm_number`). Both actions take `device_id`,
require a fresh current record and preserve its other fields. They target one
physical bed without an explicit side. See [Flexx Motion](beds/richmat.md#flexx-motion).

## Floyd

<a id="floyd_action"></a>
**`floyd_action`**: Moves to a preset, saves over a built-in preset, or links a bed to a room in the app.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Action | Move to a preset, save over a built-in preset, link the bed to a room, or confirm a newly added bed. One of `zero_g` (Zero gravity), `flat`, `anti_snore` (Anti-snore), `memory_1`, `memory_2`, `memory_3`, `save_zero_g` (Save zero gravity), `save_anti_snore` (Save anti-snore), `assign_room` or `confirm_add` (Confirm new bed). |
| `internal_side` | Preset page | Leave at First, the normal Floyd page. Both and Second are alarm pages, not the left and right sides. One of `first` (First side), `both` or `second` (Second side). |
| `confirm` | Confirm configuration write | Required to save over a preset or to link the bed to a room. |
| `room_id` | Room number | Room to link this bed to, for a bed not yet in a room. Does not change the bed's Wi-Fi. |

### Floyd Home actions


`adjustable_bed.floyd_action` moves to a preset, saves over Zero gravity or
Anti-snore after you confirm, and links a new bed to a room in the app. See the
[Floyd action table](beds/kaidi.md#floyd-action) before saving a preset or
linking a room. To move head and feet together, use `hold_control` with
`head_feet_up` or `head_feet_down` for up to 30 seconds. Use Home Assistant
automations to move to a preset at a set time: the app's alarms live on the
phone, not on the bed.

## FSM Relax

<a id="fsm_relax_calibrate"></a>
**`fsm_relax_calibrate`**: Calibrate the bed with its configured motor directions. Calibration is sent once; if Home Assistant reports an error, check the bed before you try again.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm | Explicitly confirm calibration before invoking this action. |

### FSM Relax app actions


[`hold_control`](#hold_control) takes one of the bed's `command_XX` controls
with a `duration` in seconds. The guide's
[FSM Relax services](beds/limoss.md#services-1) explain the names. `goto_preset` recalls
a memory up to the number the bed reports, and accepts an optional `duration`.
`fsm_relax_calibrate` needs `confirmed: true` and sends the calibration once.
The Save and Memory buttons cover up to eight memories, as many as the bed
reports. The bed does not confirm that it moved. See
[FSM Relax](beds/limoss.md#fsm-relax).

## FurniMove

<a id="furnimove_action"></a>
**`furnimove_action`**: Presses one of the handset's buttons, optionally holding it.

| Field | Name | Meaning |
|-------|------|---------|
| `row_index` | Button number | The button's number, shown at the end of the bed's button entity IDs (for example 3 in furnimove_action_3). |
| `duration` | Hold duration | Seconds to hold movement and memory buttons. Other buttons use their own timing. |

<a id="furnimove_massage_duration"></a>
**`furnimove_massage_duration`**: Sets the massage duration shown in Home Assistant. It is not sent to the bed, so massage does not stop when the time is up.

| Field | Name | Meaning |
|-------|------|---------|
| `minutes` | Duration shown | Massage duration to show, in minutes. One of `10` (10 minutes), `15` (15 minutes), `20` (20 minutes) or `30` (30 minutes). |

<a id="furnimove_massage_program"></a>
**`furnimove_massage_program`**: Select massage program 1, 2, 3 or 4 (Wave), the way the handset does.

| Field | Name | Meaning |
|-------|------|---------|
| `program` | Program | Massage program 1, 2, 3 or 4 (wave). |

<a id="furnimove_move_simultaneously"></a>
**`furnimove_move_simultaneously`**: Moves two motors together for a set time, then stops them.

| Field | Name | Meaning |
|-------|------|---------|
| `first_motor` | First motor | The first motor to move. Only motors your handset has. One of `head`, `back`, `legs` or `feet`. |
| `second_motor` | Second motor | The second motor, different from the first. One of `head`, `back`, `legs` or `feet`. |
| `first_direction` | First direction | Direction of the first motor. One of `up` or `down`. |
| `second_direction` | Second direction | Direction of the second motor. One of `up` or `down`. |
| `duration_ms` | Duration in milliseconds | How long to move, 1 to 60000 milliseconds. |

### FurniMove app controls


The [FurniMove guide](beds/furnimove.md#controls-and-actions) describes these
actions; renaming uses [`rename`](#rename) on one bed at a time. The button
numbers follow the handset and appear at the end of the button entity IDs. A
hold of 0.1 to 60 seconds applies to movement and memory buttons; other buttons
keep their own timing. The massage duration is only shown in Home Assistant: it
is not sent to the bed, and massage does not stop when the time is up.

## Galaxy

<a id="galaxy"></a>
**`galaxy`**: Sets the alarm, light and anti-snore options of a Galaxy bed.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. Only the options your product has can run. One of `single` (One-time alarm), `cancel_single` (Cancel one-time alarm), `repeat` (Repeating alarm), `enable_alarm` (Turn alarm on or off), `delete` (Delete alarm), `alarms` (Read alarms), `light_color`, `light_duration` (Light timer), `light_off`, `massage_timer`, `snore_switch` (Anti-snore on or off), `snore_count` (Anti-snore count), `snore_time` (Anti-snore duration) or `snore_query` (Read anti-snore settings). |
| `action` | Alarm action | For a one-time or repeating alarm: what the alarm does, an alarm action ID from your product's list in the Richmat guide. |
| `datetime` | Alarm date and time | For a one-time or repeating alarm: when it goes off, with a time zone. A repeating alarm uses only the hour and minute. |
| `alarm_id` | Alarm slot | Alarm number, 1 to 7. Leave unset when adding a repeating alarm to use the first free number. Turning an alarm on or off and Delete need it. |
| `weekdays` | Repeat weekdays | For a repeating alarm: the days it repeats, 0 Monday to 6 Sunday. Leave empty for once. Any of `0` (Monday), `1` (Tuesday), `2` (Wednesday), `3` (Thursday), `4` (Friday), `5` (Saturday) or `6` (Sunday). |
| `enabled` | Enabled | On or off for the selected option, such as an alarm or anti-snore. |
| `seconds` | Light duration | For Light timer: the light duration in seconds, one of your product's durations. 0 keeps the light on. |
| `rgb_color` | Light color | For Light color: the color. A product with an eight-color palette accepts only those colors. |
| `value` | Number | For Massage timer: 0, 10, 20 or 30 minutes. For Anti-snore count: 1 to 30. For Anti-snore duration: 5 to 30 in steps of 5. |

### Galaxy Bed Control configuration


`adjustable_bed.galaxy` sets the alarms, the light, the massage timer and the
anti-snore options of a Galaxy bed, with the same fields as `goodvibe`. Choose
alarm action IDs from the [Galaxy command table](beds/richmat.md#galaxy-bed-control).
The bed must report each feature first. Turn alarm on or off takes the number
of an alarm the bed reported and `enabled`, and keeps the rest of that alarm as
it is. Galaxy has no separate sleep sensor.

## GhostBed
GhostBed app beds support `set_alarm` slots 1–4 with weekdays and `wake_mode_1` (Basic) or `wake_mode_2` (Pro). Both bank reports must be available before editing. `sync_clock` writes HA local time. Confirmed native Delete alarm buttons compact the four records; see [GhostBed](beds/flexispot.md#ghostbed).

## GhostBed topper

<a id="ghostbed_topper_start"></a>
**`ghostbed_topper_start`**: Turns a [GhostBed Massage Topper](beds/ghostbed-topper.md)
on and starts a program with all its settings at once. It replaces a program that is
already running. Every field is required, so heating is always your choice.

| Field | Values |
|-------|--------|
| `device_id` | One or more toppers |
| `program` | `sleep`, `stretch`, `wave`, `shoulder_back`, `thigh_lumbar`, `legs` or `meditate` |
| `vibration` | 0 (off) to 3 |
| `heating` | `true` or `false` |
| `intensity` | 1 to 3 |
| `duration` | 10, 20 or 30 minutes. The topper itself ends the program |

```yaml
action: adjustable_bed.ghostbed_topper_start
data:
  device_id: 0123456789abcdef0123456789abcdef
  program: shoulder_back
  vibration: 1
  heating: false
  intensity: 2
  duration: 20
```

## Glamour and FitBed mattresses

### `mattress_self_check`

Runs the self-check of a [Smart Bed, MLS Sleep or 瑞梦思Sleep](beds/glamour.md)
or [FitBed](beds/fitbed.md) mattress and returns its findings. Set
`confirmed: true` and request response data. Choose one receiver of a combined
bed with `side`.

**Clear the bed first.** The mattress inflates and deflates its zones, for up
to 20 minutes on a Smart Bed, MLS Sleep or 瑞梦思Sleep mattress. A new command
to the same mattress ends the check.

| Field | Meaning |
|---|---|
| `check` | `empty` (default), or `load` on a FitBed with a person lying still |
| `ignore_warnings` | Go on when someone is found on the bed, or when the load check warns. Off by default, which ends the check with an error |

On a Smart Bed, MLS Sleep or 瑞梦思Sleep mattress the result lists the faults
and values of the zones, sensors and pumps. `unanswered` names the parts the
mattress did not finish. A FitBed returns its temperature, sensor, switch and
motor faults, or the load, movement and torque findings.

## GM Bed Control 3.0.2

Use `adjustable_bed.gmmotors_302_key` with `device_id` and the number in the
[remote's Key column](beds/richmat.md#germany-motions-gm-bed-control).
For example, `key: 1` on B8TT raises the head. The same number can have a
different effect on another remote. Memory buttons recall their position.
Use `save_preset` with the corresponding slot and `confirmed: true` to save.

For IDRM, V4RM, X1RM and ZR10, use `adjustable_bed.set_alarm` with one
`device_id`, `enabled: true`, a local `time` such as `"07:15"` and a
`wake_action` from the [remote's alarm table](beds/richmat.md#germany-motions-gm-bed-control).
The time must differ from the current minute. The alarm runs once. On V4RM,
set `massage: true` with a position or choose `wake_action: massage` alone.
IDRM sends the same command for both positions. To clear the alarm, send
only `device_id` and `enabled: false`. Both operations check alarm support first.

TE00 uses `adjustable_bed.gmmotors_302_recording`. Supply `device_id` and
`operation` for each call. Select one standalone receiver per call.

1. Start with `record` and `confirmed: true` to replace the old sequence.
2. Add one step per call, such as `head_up` with `duration: 1`. See the TE00
   table for all movements. Use `gap` before each step after the first. Each
   recorded duration or gap counts from zero, so zero runs for one tick.
3. Send `finish` with an optional final `gap`.
4. Send `play` with a limit of 1 to 30 seconds in `duration`. The sequence
   loops within that limit. `pause` saves the time left in the current step.
   The next `play` resumes there. `stop` rewinds the sequence.
   Use `clear` with `confirmed: true` to erase the sequence.

## GM Control

<a id="gmmotor"></a>
**`gmmotor`**: Runs a GM Control setting or reading. Use the bed's buttons or Hold control for movement.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. Only the options your product has can run; a product with repeating alarms has no countdown alarm. One of `alarm` (Alarm after a countdown), `alarm_at` (Alarm at a time), `alarm_cancel` (Cancel alarm), `repeat_alarm` (Repeating alarm), `repeat_delete` (Delete repeating alarm), `repeat_query` (Read repeating alarms), `light_color`, `light_timeout` (Light timer), `light_off`, `snore_enabled` (Anti-snore on or off), `snore_count` (Anti-snore count), `snore_time` (Anti-snore duration), `snore_query` (Read anti-snore settings), `sleep_name` (Sleeper name), `refresh`, `massage_timer`, `sensor_time` (Set sleep sensor clock), `sensor_part` (Sleep data by period), `sensor_query_part` (Read sleep data by period), `sensor_live` (Live sleep data), `sensor_report` (Sleep report), `sensor_sensitivity` (Sleep sensor sensitivity), `sensor_stop` (Stop sleep data), `desk_height`, `desk_unit` (Desk height unit) or `desk_query` (Read desk height). |
| `value` | Operation value | Number for the selected option: minutes until Alarm after a countdown, light timer in seconds (0 to 900), anti-snore count (1 to 30), anti-snore duration (5 to 30), massage timer choice (0 to 3), or for Sleep data by period 1 or 2 on a sleep module whose name starts with RM-, or 11, 12 or 13 on one whose name starts with HJ-. Default 0. |
| `mode` | Alarm action | What the alarm does: one of your product's alarm actions, such as deviceFunctionItemZeroGravity. The bed's status sensor lists them in its gmmotor_alarm_choices attribute. |
| `slot` | Alarm number | Number of the repeating alarm to set or delete, 0 to 255. Default 1. |
| `hour` | Hour | Hour for Alarm at a time and Repeating alarm, 0 to 23. |
| `minute` | Minute | Minute for Alarm at a time and Repeating alarm, 0 to 59. |
| `enabled` | Enabled | On or off for Anti-snore on or off and Live sleep data. Default on. |
| `rgb_color` | Light color | Color for Light color. A product with an eight-color palette accepts only those colors. |
| `part` | Report side | Side of the sleep report: left or right. Default left. One of `left` or `right`. |
| `report_type` | Report period | Length of the sleep report: a day or a month. Default day. One of `day` or `month`. |
| `report_date` | Report date | Date of the sleep report. Leave unset for today. |
| `height` | Desk height | Desk height to move to, in the selected unit. It must lie within the height range the desk reports, or 60 to 125 cm (23.6 to 49.21 inches) before it reports one. |
| `unit` | Height unit | Unit of the desk height, and the unit Desk height unit sets on the desk. Default centimeters. One of `cm` (Centimeters) or `inch` (Inches). |

### GM Control


`adjustable_bed.gmmotor` runs the settings and readings your product supports.
Movement uses the bed's buttons or `hold_control`.

The [GM Control guide](beds/gmmotor.md#specialized-actions) lists the alarm,
light, anti-snore, massage timer and sleeper name operations. The bed's status
sensor lists the alarm actions your product accepts in its
`gmmotor_alarm_choices` attribute. Alarm after a countdown takes `value` in
minutes; Alarm at a time takes `hour` and `minute`. Repeating alarms take
`slot`, `hour`, `minute` and `mode`. Alarm and light options need the bed to
report them first. Set the clock with [`sync_clock`](#sync_clock).

A separate GM Control sleep module offers the sleep options: set or read the
sleep data setting (`value` 1 or 2 on a module whose name starts with RM-, 11,
12 or 13 on one whose name starts with HJ-), live data (`enabled`), a sleep
report (`part`, `report_type` and optional `report_date`) and, on HJ- modules,
the sensitivity. Stop sleep data only stops reading; it does not move the bed.
See the [sleep module guide](beds/gmmotor.md#sleep-modules).

## Good Vibe Sleep

<a id="goodvibe"></a>
**`goodvibe`**: Sets the alarm, light, massage and anti-snore options of a Good Vibe Sleep bed or its sleep sensor.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. Only the options your product has can run. One of `single` (One-time alarm), `cancel_single` (Cancel one-time alarm), `repeat` (Repeating alarm), `delete` (Delete alarm), `alarms` (Read alarms), `light_color`, `light_duration` (Light timer), `light_off`, `massage_timer`, `snore_switch` (Anti-snore on or off), `snore_count` (Anti-snore count), `snore_time` (Anti-snore duration), `snore_query` (Read anti-snore settings), `part` (Sleep data by period), `time` (Read sleep sensor clock), `realtime` (Live sleep data), `report` (Sleep report), `anti_snore` (Anti-snore) or `sensitivity` (Sensor sensitivity). |
| `action` | Alarm action | For a one-time or repeating alarm: what the alarm does, an alarm action ID from your product's list in the Richmat guide. |
| `datetime` | Alarm date and time | For a one-time or repeating alarm: when it goes off, with a time zone. A repeating alarm uses only the hour and minute. |
| `alarm_id` | Alarm slot | Alarm number, 1 to 7. Leave unset when adding a repeating alarm to use the first free number. Delete needs it. |
| `weekdays` | Repeat weekdays | For a repeating alarm: the days it repeats, 0 Monday to 6 Sunday. Leave empty for once. Any of `0` (Monday), `1` (Tuesday), `2` (Wednesday), `3` (Thursday), `4` (Friday), `5` (Saturday) or `6` (Sunday). |
| `enabled` | Enabled | On or off for the selected option, such as an alarm or anti-snore. |
| `seconds` | Light duration | For Light timer: the light duration in seconds, one of your product's durations. 0 keeps the light on. |
| `rgb_color` | Light color | For Light color: the color. A product with an eight-color palette accepts only those colors. |
| `value` | Number | For Massage timer: 0, 10, 20 or 30 minutes. For Anti-snore count: 1 to 30. For Anti-snore duration: 5 to 30 in steps of 5. |
| `part` | Sleep data setting | For Sleep data by period: 1 or 2 on a sleep sensor whose name starts with RM-, or 11, 12 or 13 on one whose name starts with HJ-. For Sleep report: 1 or 2. |
| `date` | Report date | For Sleep report: the date to read. |
| `report_type` | Report type | For Sleep report: a day or a month. Default day. One of `1` (Day) or `2` (Month). |

### Good Vibe Sleep configuration


`adjustable_bed.goodvibe` sets the alarms, the light and the anti-snore options
your product has, and reads the separate sleep sensor. Choose alarm action IDs
from the [Richmat guide's tables](beds/richmat.md#alarms-and-snore-settings). A
sleep report takes `operation: report`, a `date`, `part` and `report_type`; the
status sensor keeps the reports and each side's live values. Use the bed's
buttons for everyday controls and `hold_control` for held buttons. See the
[Good Vibe Sleep guide](beds/richmat.md#good-vibe-sleep).

## HEKA

### `heka_mattress`

Run one confirmed operation on a connected [HEKA mattress](beds/heka.md).
Use an administrator account. Supply `device_id`, `operation` and
`confirmed: true` and request response data. Send operation inputs in the
`settings` object. Use `side` to select a single physical mattress on a pair.
Group operations require both receivers connected at once and target both
sides. Results are keyed by `primary` or `secondary`.

**Confirm only when you have permission to change the bed or read its data.**
Keep the mattress clear during leveling. Do not automate activation, erasure
or study without supervision. A study requires the user on the mattress for
the posture steps. The action can return private data. Avoid saving these
responses in logs, traces or entity states. The action removes settings
from Home Assistant's service event. Use a one-time call for personal
measurements to avoid saving them in scripts or automation traces.

| Operation | Settings and effect |
|---|---|
| `scene` | Group. Set `scene` to `display` or `home`. Home also sends the profile described below. Requires major 48 or the AC model. |
| `profile` | Send adult profiles to one or both receivers. |
| `exchange` | Group. Swap the supplied left and right profiles on an AL/AR pair. |
| `prepare`, `activate` | Group. Check occupancy and level the mattress. On major 48 or AC, supply the scene settings too. Only `activate` also opens and starts the mattress. Failure during activation can send close. |
| `calibrate` | Group. Level the bed and return available pressure measurements. Major 48 also initializes the new settings. |
| `lock`, `unlock` | Change the selected mattress's activation lock. |
| `study` | Primary only. Supply `study_side` 0 or 1. Use `confirm_adjustment: true` only if the bed may proceed when asked for confirmation. Returns the lumbar and posture measurements. |
| `lumbar` | Primary only. Supply `lumbar` as five nonnegative integers. The first is 5, 6 or 7. Other values are capped at 255. |
| `temperature` | On eligible AL, AR and AM primaries, pass the receiver's actual `production_date` (YYYY-MM-DD, from 2022-11-01). Turn on the flag only if the bed reports it off. |
| `status`, `resume` | Check one receiver's ready flag, or send the status and restart sequence to the group. |
| `bind` | Check activation and firmware, then synchronize the clock. Requires `companion_ready: true`. |
| `check_clock` | Return whether the bed's time is within one hour of local time. |
| `read_report` | Return stored mattress records. Requires `companion_ready: true`. Set `allow_invalid_clock: true` only to read despite an earlier clock warning. |
| `clear_report` | Permanently erase the mattress's stored reports. Optionally set `calibrate_before_clear: true` to write the local time first. |
| `monitor` | Set `companion_ready: true` and optionally `samples` from 1 to 60 (default 1). Synchronizes the clock, collects live mattress readings and stops the stream. |

Adult profiles use `left` and `right` arrays with three integers each, in
order of height in cm, weight in kg and leg ratio. A single receiver takes
`left`. For one shared profile supply `left` and `same_profile: true`.
For an AC home scene supply `child` with `gender` (`male` or `female`),
`birth_year`, `height` in cm and `weight` in kg. The bed receives the
age limited to 21 or 19 respectively. Values must fit the app's height and
rounded BMI ranges.

Only set `companion_ready` after confirming the matching devices are set
up and available in the HEKA app. This is a local confirmation. The action
cannot check the companion, account or permissions in the HEKA app itself.

## HJBed

<a id="hjbed"></a>
**`hjbed`**: Sets the alarm, light and other options of an HJBed bed. The bed must report the feature first.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. A product with repeating alarms has no one-time alarm, and the other way round. One of `single` (One-time alarm), `cancel_single` (Cancel one-time alarm), `repeat` (Repeating alarm), `delete` (Delete alarm), `query` (Read current settings), `toggle` (Turn alarm on or off), `sync` (Set bed clock), `light_timeout` (Light timer), `light_color` or `mode`. |
| `action` | Alarm action | For a one-time or repeating alarm: what the alarm does, an alarm action such as zero_gravity from your product's list in the Richmat guide. |
| `time` | Time | For a one-time or repeating alarm: when it goes off, in whole minutes. |
| `alarm_id` | Alarm number | Alarm number, 1 to 7. Delete and Turn on or off need a number the bed has reported. For a repeating alarm, leave it unset only to reuse a number deleted during this Bluetooth connection. |
| `weekdays` | Weekdays (empty means once) | For a repeating alarm: the days it repeats. Leave empty for once. Any of `monday`, `tuesday`, `wednesday`, `thursday`, `friday`, `saturday` or `sunday`. |
| `enabled` | Enabled | On or off for a repeating alarm or Turn on or off. Default on. |
| `seconds` | Light timeout in seconds | For Light timer: seconds, 0 to 900, or 1800 to 28800 on products with the long light timer. |
| `rgb_color` | Light color | For Light color: the color. |
| `mode` | Control mode | For Mode: move both heads together, or separately. Only some products have it. One of `split_head` (Separate heads) or `standard`. |

### HJBed configuration


`adjustable_bed.hjbed` sets the one-time or repeating alarms your product has,
reads, deletes and turns them on or off, and sets the light timer, the light
color and, on some products, whether both heads move together. Each product's
alarm actions are listed under
[HJBed alarm actions](beds/richmat.md#hjbed-alarm-actions). See the
[HJBed guide](beds/richmat.md#hjbed) for each product's options.

## Home Zone Adjustable

### `homezone`

Home Zone Adjustable settings use the configured bed and optional `side`.
`operation: query` refreshes accessory availability; `rgb` takes `rgb_color`,
`lamp_timeout` takes `seconds` (0 to 300, zero keeps the light on), and `aroma`
takes `aroma_times` (mode 2 minutes, mode 3 minutes, pause hours). The ranges
are 1 to 60, 1 to 60 and 1 to 12. `massage_timer` takes `progress` (0 to 5)
for the selected layout’s slider; `massage_popup` takes `popup` (`15`, `30`,
`45` or `toggle`) for layouts offering that popup. Its timer buttons display
10, 20 and 30 minutes. Lighting and aroma require a reply on the current link.
Use [`set_alarm`](#set_alarm) for the layout’s alarm.

## Hush Base

<a id="hush_base"></a>
**`hush_base`**: Sets the light, alarms and clock of a Hush Base, reads and sets its separate sleep sensor, or finds its remote. Only the options your product has can run. See the Hush Base guide.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. Light, alarm and clock options run on the bed, sleep data options on the separate sleep sensor, and Find remote on the remote. Only the options your product has can run. One of `remote_find` (Find remote), `light_rgb` (Light color), `light_seconds` (Light timer), `light_off`, `rgb_power` (Light strip on or off), `rgb_color` (Light strip color), `rgb_timer` (Light strip timer), `rgb_mode` (Light strip mode), `rgb_groove` (Light strip rhythm), `rgb_breathe` (Light strip breathing), `alarm` (One-time alarm), `alarm_cancel` (Cancel alarm), `repeat_alarm` (Repeating alarm), `repeat_delete` (Delete repeating alarm), `repeat_query` (Read repeating alarms), `time_sync` (Set bed clock), `sleep_name` (Sleeper name), `snore_detector` (Snore detection), `sensor_time` (Set sleep sensor clock), `sensor_part` (Sleep data by period), `sensor_query_part` (Read sleep data by period), `sensor_live` (Live sleep data), `sensor_report` (Sleep report), `sensor_stop` (Stop sleep data), `sensor_query_time` (Read sleep sensor clock), `sensor_sensitivity` (Sleep sensor sensitivity), `sensor_query_anti_snore` (Read anti-snore setting) or `sensor_anti_snore` (Anti-snore setting). |
| `value` | Value | Number for the selected option: light timer in seconds (0 keeps the light on), light strip timer (5, 8, 10, 13, 15, 18, 21, 24, 27, 30, 120, 210, 300, 390 or 480), light strip mode (2, 3 or 5) or light strip rhythm (1 to 4). Default 0. |
| `rgb_color` | Light color | Color for Light color and Light strip color. |
| `enabled` | Enabled | On or off for Light strip on or off, a repeating alarm, Snore detection, Live sleep data, and the sleep sensor's Anti-snore setting, which applies to both sleepers. Default on. |
| `hour` | Alarm hour | Hour the alarm goes off, 0 to 23. |
| `minute` | Alarm minute | Minute the alarm goes off, 0 to 59. |
| `mode` | Alarm preset | Position the bed moves to when a one-time or repeating alarm goes off. Only your product's alarm positions are accepted. One of `tv`, `zero_g` (Zero gravity), `anti_snore` (Anti-snore), `lounge`, `memory_1`, `memory_2` or `memory_3`. |
| `slot` | Repeating alarm number | Number of the repeating alarm to set or delete, 0 to 255. Default 1. |
| `days` | Weekdays | Days the repeating alarm runs. Any of `monday`, `tuesday`, `wednesday`, `thursday`, `friday`, `saturday` or `sunday`. |
| `part` | Sleep data setting | For Sleep data by period: 1 or 2 on a sleep sensor whose name starts with RM-, or 11, 12 or 13 on one whose name starts with HJ-. For Sleep report: 1, 2 or 3 (RM-) or 1 or 2 (HJ-). Default 1. |
| `report_type` | Report type | Sleep report length: 1 for a day, 2 for a month. Default 1. |
| `year` | Report year | Year of the sleep report, 1970 to 2225. |
| `month` | Report month | Month of the sleep report, 1 to 12. |
| `day` | Report day | Day of the month for a daily report. Use 1 for a monthly report. |
| `source` | Snore sensor | For Snore detection: an entity whose state is 1 while you snore and 0 otherwise. After five snoring readings in a row the bed runs anti-snore. |

### Hush Base


The [Hush Base guide](beds/hush-base.md#configuration-actions) explains each
operation and how to add the separate sleep sensor and remote.

## iBedFLEX, BlueTec, Rezet and NGmatt

### `ibedflex_mattress`

Run one operation on a connected [iBedFLEX, BlueTec, Rezet or NGmatt](beds/aireloom-adapt.md#ibedflex)
mattress. Use an administrator account. Send the inputs in `settings`, which Home
Assistant keeps out of its service event.

| Operation | Settings and effect |
|---|---|
| `set_zones` | Sets each zone of a side. `levels` lists one firmness for each zone from head to foot: six on a 12-tube mattress, two on a 4-tube one. Mattresses with readings only have none. `mattress_side` is `left`, `right` or `both`, and is needed when you control both sides. `weight` (kg) and `height` (cm) optionally send body data first. |
| `copy_side` | Gives the other half the firmness of `mattress_side`. For the `NGmatt` and `WTC-X1` types and Rezet's `NGM-WF`, set to one sleeper across both sides. |
| `set_user_code` | Sets a new four-digit bed key, `user_code`, on the mattress and in Home Assistant. Needs `confirmed: true`. |
| `reset_user_code` | Removes the bed key from the mattress and from Home Assistant. Needs `confirmed: true`. |

The levels are `supersoft`, `very_soft`, `soft`, `medium`, `firm` and `extra_firm`.
A firmness change cannot be stopped and can take up to 13 minutes. A second one is
refused until it ends.

```yaml
action: adjustable_bed.ibedflex_mattress
data:
  device_id: YOUR_DEVICE_ID
  operation: set_zones
  settings:
    mattress_side: left
    levels: [soft, soft, medium, firm, medium, soft]
```

## iFit

### iFit save preset

**`ifit_save_preset`** reproduces the [iFit](beds/okin-5a.md#ifit) Flat-plus-preset
save gesture. It moves the bed: Flat and the selected preset refresh together
for three seconds before the save command. A preset hold alone only recalls.

| Field | Required | Values |
|-------|----------|--------|
| `device_id` | Yes | One or more iFit device IDs |
| `preset` | Yes | `zero_g`, `anti_snore`, `lounge`, `incline` |
| `side` | No | `left`, `right`, `both` for a paired bed |
| `confirmed` | Yes | Set `true` to confirm moving the bed and saving |

Every target is validated before any moves. STOP and cancellation clear the
combined gesture. No programming latch carries into another action. Hardware
save persistence is unverified. The native Save buttons ask for confirmation;
automations calling this service should account for the movement.

## Innova Control

<a id="innova_control"></a>
`adjustable_bed.innova_control` accepts `device_id` and paired `side`, with
`operation`: `query`, `rgb` (`rgb_color`), `lamp_timeout` (`seconds`, 0–300, up to
900 in Genesis Control, or whole minutes up to 900 in OHKAWA), `aroma` (`aroma_times`, startup 2/startup 3 minutes and pause 3 hours),
`massage_timer` (`progress`, exact slider position 0–5), `massage_popup`
(`popup`, widget ID `15`, `30`, `45` or `toggle`), `join_group` (`group`, four
printable ASCII characters, requires `confirmed: true`) or `leave_group` (requires `confirmed: true`). Grouping disconnects each receiver
after writing. Physical timer durations and group synchronization are unverified.
It also works for [Richmat's download-page apps and Genesis Control](beds/richmat.md#richmat-download-page-apps),
which has no `massage_timer` or `massage_popup`;
Dezzen, MIKA and OHKAWA have no groups.
Use Set alarm for the selected layout’s preset/massage alarm combinations.

## Instant Comfort

<a id="instant_comfort_firmness"></a>
**`instant_comfort_firmness`**: Sets the main or lumbar firmness for one sleeper of an Instant Comfort air unit. When both change, the lumbar firmness is sent after the main adjustment has finished.

| Field | Name | Meaning |
|-------|------|---------|
| `sleeper` | Sleeper | The left or the right sleeper of the air unit. One of `left` or `right`. |
| `firmness` | Main firmness | Main firmness, a whole number from 5 to 50. |
| `lumbar_firmness` | Lumbar firmness | Lumbar firmness, a whole number from 5 to 50. Only for an ANM V5 air unit set up with four channels. |

Give at least one of the two. An ANM V5 air unit must be idle and report the
layout it was set up with before a firmness is sent: wait for a running
adjustment to finish, or use `stop_all` first. If the main adjustment does not
finish, the lumbar firmness is not sent, and Stop cancels it. ANM V3 and RA air
units take only `firmness` and cannot stop the pump. See the
[Instant Comfort guide](beds/personal-comfort.md#instant-comfort).

Bases set up with the Instant Comfort app also run
[`personal_comfort_sequence`](#personal_comfort_sequence).

## iOBED Remote, Adaptive Sleep and Auto Pilot

These actions also work with iOBED, except where the table says otherwise.
Choose one mattress by `device_id`. Use `mattress_side: left` or
`mattress_side: right` for side actions. Single sleepers use left.
Use `set_alarm` to add an enabled alarm with a local `time` and optional
`weekdays`. Leave `slot` empty. The first free slot from 1 through 19 across
both sleepers is used. A full list rejects the addition.

Use `smartlife_command` for these actions. Do not share the responses or
automation traces containing schedules, dates or sleep readings.

| Action | Fields and effect |
|---|---|
| `status` | Select `mattress_side` for periodic updates and refresh relaxation, firmness and calibration. If received, the response includes the side’s four `pressure_samples` and four mattress `today_samples` in receiver order. iOBED returns nothing and has [sleep sensors](beds/smartlife.md#iobed) instead. |
| `save_firmness` | Auto Pilot only. Reapply the current idle reading for `mattress_side`. A reported zero causes two reads. |
| `self_check` | Set a whole-minute `time` for `mattress_side`. |
| `alarms` | List alarms with their times, weekdays, side, slot and enabled state. |
| `toggle` | Supply the listed `slot`, its `mattress_side` and the new `enabled` value. |
| `edit` | Supply the listed `slot`, its `mattress_side`, `time`, optional `weekdays` and `confirmed: true`. Editing preserves the enabled state. |
| `delete` | Supply the listed `slot`, its `mattress_side` and `confirmed: true`. |
| `day`, `month`, `year` | Not on iOBED. Read the selected `mattress_side`. The response contains the first available period and records with date, quality, deep sleep, light sleep, tossing and parent average. Supply `date` to return only its period. |

## Jerome's Adjustable Base

<a id="jerome_repeat_alarm"></a>
**`jerome_repeat_alarm`** refreshes, enables or deletes stored alarms on ELEVATE
2.0 SH and WAVE SH. The clock capability reply must arrive first. Use
[`set_alarm`](#set_alarm) to add, replace or disable a slot.
Enable and delete check every selected receiver before sending the first
change. Each enable or delete call can select at most one receiver from a
pair that connects to one side at a time. After editing or deleting a slot,
`list` may reconnect to distinguish new reports from replies still arriving
on the previous connection. If the connection cannot be renewed, the refresh
fails and the integration keeps blocking ambiguous records.

| Field | Value |
|-------|-------|
| `device_id` | One or more adjustable beds |
| `operation` | `list` refreshes the **Bed alarm status** sensor's reported records. `enable` turns on a stored record. `delete` removes it. |
| `slot` | From 1 to 7. Required for enable and delete. |
| `side` | Optional physical target in a two-address combination. The alarm belongs to the receiver. |

## Jerome's power base

<a id="jerome_bed"></a>
**`jerome_bed`**: Run an action from the selected bed layout, or change the receiver's Bluetooth group. Preset saves, long-press controls, Lock, Factory reset and group changes require confirmation.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Action | Named layout action, such as head_up, zero_gravity or save_m1. Available actions are listed in the bed guide. join_group and leave_group change the receiver's Bluetooth group. |
| `keep` | Keep moving | Keep moving until the duration ends, on controls that support it. |
| `mode` | Operating mode | Mode 0, 1 or 2 on layouts with Mode 1, Mode 2 and Mode 3 controls. Use Side for layouts labeled Left and Right. |
| `confirm` | Confirm action | Required for preset saves, long-press actions, Lock, Factory reset and group changes. |
| `duration_ms` | Movement duration | How long a continuous control runs, 1 to 60000 milliseconds. Default 1000. |
| `rgb_color` | Light color | For light_color: red, green and blue values. |
| `aroma_times` | Aroma settings | For aroma_settings: mode 2 time in minutes, mode 3 time in minutes, and mode 3 pause in hours. |
| `group` | Group | For join_group: the group's four digits, such as 1234. |
| `long_press` | Long press | Use the control's long press when the layout also has a separate save button. Needs Confirm. |

Run a control of your [Jerome's power base](beds/richmat.md#jeromes-power-base)
layout, such as `head_up`, `zero_gravity` or `save_m1`; the guide lists each
layout's controls. Saves, long-press-only controls, `lock` and Factory reset need `confirm: true`.
`long_press: true` picks the long press when the same save is also a short press.
Saves cannot use `keep: true`.

`keep: true` keeps a control going for `duration_ms` (1 to 60000) where the
control supports it; held controls also support renewable holds. `mode` applies
only to layouts with Mode 1, Mode 2 and Mode 3 buttons. Use `side` for layouts
labelled Left and Right.

Use `action: light_color` with `rgb_color: [255, 68, 68]` once the bed reports
a light, or `action: aroma_settings` with `aroma_times: [1, 1, 2]` once it
reports aroma. The aroma values are the mode 2 and mode 3 times in minutes (1 to
60), then the mode 3 pause in hours (1 to 12). These settings also have number
entities. Alarms use [`set_alarm`](#set_alarm), with the choices of your layout.

`action: join_group` with `group: "1234"` adds the receiver to a local Bluetooth
group, and `action: leave_group` removes it. Both need `confirm: true` and a
receiver with the group service; the app only offers four digits. Like the
app, Home Assistant makes the change on a separate connection and closes it half
a second after the write; the receiver does not confirm the change. Several
selected beds are changed one after another.
This changes the receivers themselves and is separate from combining beds in
Home Assistant.

```yaml
action: adjustable_bed.jerome_bed
data:
  device_id: <bed device ID>
  action: join_group
  group: "1234"
  confirm: true
```

## Jiecang

[Avanti Motion](beds/jiecang.md#avanti-motion) supports the immediate wake
actions below. For its stored alarm, use [set_alarm](#set_alarm). On a split
Livlt, the stored alarm’s head level controls the right side and its foot
level controls the left side. The same goes for [Vitapur
RisePro](beds/jiecang.md#vitapur-risepro) beds with left and right massage, which
have a stored alarm but no immediate wake actions. [Dream Motion
2](beds/jiecang.md#dream-motion-2) and [Dream Comfort](beds/jiecang.md#dream-comfort)
beds have a stored alarm too, but the apps do not say consistently which side each
level controls.

<a id="jiecang_stop_wake"></a>
**`jiecang_stop_wake`**: Stop active wake massage without disabling the stored weekly clock alarm.

<a id="jiecang_wake"></a>
**`jiecang_wake`**: Move to a preset and start the selected wake massage levels immediately.

| Field | Name | Meaning |
|-------|------|---------|
| `preset` | Bed preset | The position the bed moves to. One of `flat`, `zero_g` (Zero gravity), `anti_snore` (Anti-snore), `memory_1` or `memory_2`. |
| `head_level` | Head massage level | Wake massage intensity, with 0 for off and 1 to 3 for increasing intensity. |
| `foot_level` | Foot massage level | Wake massage intensity, with 0 for off and 1 to 3 for increasing intensity. |

## JobsAI

JobsAI sleep and wake alarms use `adjustable_bed.set_alarm`, with slot 1 for
sleep and slot 2 for wake. See the [JobsAI guide](beds/okin-nframe.md#jobsai).

## Keeson app layouts

### Ergomotion 4.0


The [Ergomotion 4.0](beds/keeson.md#ergomotion-40) beds have a button for each
control of your product. Held buttons also work with `hold_control` (1 to 60000
ms); the guide lists each control name. Selecting one side's device moves that
side; selecting the combined bed moves both. Some products have no sides.

[`rename`](#rename), [`sync_clock`](#sync_clock) and [`set_alarm`](#set_alarm)
work on these beds. A new name is 1 to 16 characters after leading and trailing
spaces are removed. To end a wake vibration, press the **Dismiss wake
vibration** button; `jiecang_stop_wake` does not work on these beds. The bed
keeps three weekly and three one-time alarms. A one-time alarm must be later
today. Alarm and clock settings apply to the whole bed: select it once, not each
side.

The light color needs a product with a color light that is on; while it is off,
use its light button. The high, medium and low buttons set 100, 60 and 20%
brightness. Meditation Start and Stop are on the products the guide lists; an
automation can repeat Start to keep it going.

## King Care

Choose one [King Care](beds/king-care.md) or [BEREX](beds/smartlife.md#berex) mattress by `device_id`. Use
[`set_alarm`](#set_alarm) with `enabled: true`, `time`, `weekdays` and, with two
sleepers, `mattress_side` to add an alarm. On King Care the time must be in steps
of 10 minutes, and a side cannot have two alarms at the same time on the same day.
BEREX takes any minute, but only one alarm a side at the same time. BEREX Standard
mattresses have no alarms or history.

<a id="king_care"></a>
**`king_care`**: Reads or changes the mattress's alarms, or reads the tossing and
turning it has stored.

| Action | Fields and effect |
|---|---|
| `alarms` | Return the alarms with number, time, weekdays, enabled state and side. |
| `toggle` | Turn the alarm in `slot` on or off with `enabled`. |
| `edit` | Change `time`, `weekdays` or `enabled` of the alarm in `slot`. Omitted fields keep their value. Needs `confirmed: true`. |
| `delete` | Delete the alarm in `slot`. Needs `confirmed: true`. |
| `history` | Return the hourly tossing and turning for each sleeper, from `date` to `end_date`. Omit both for everything stored. |

`total` is empty for a day the mattress sent only in part. The responses are
private. Avoid publishing them or sharing automation traces that include them.

## KingKoil Smartlife

Choose one [Smartlife mattress](beds/smartlife.md) by `device_id`. Its own
`mattress_side` identifies a sleeper. Use `left` or `right` for separate
sides and `both` for a combined mattress or to add an alarm to both sides.

Use `set_alarm` with `time`, `enabled`, `mattress_side` and optional
`weekdays` to add an alarm. Leave `slot` empty. The receiver profile determines
the next index. Adding, editing or toggling an alarm is rejected if another
slot on that side would have the same time, weekdays and enabled state.
To change existing alarms or read records, call
**`smartlife_command`** with the same device and an `action` below.

| Action | Fields and effect |
|---|---|
| `alarms` | Return the current rows with times, weekdays, enabled state, side and slot numbers. |
| `toggle` | Supply a listed `slot`, its `mattress_side` and the desired `enabled` value. |
| `edit` | Supply a listed `slot`, its `mattress_side`, `enabled`, `time`, optional `weekdays` and `confirmed: true`. For a merged two-slot row, set `keep_side` to `left` or `right` to edit that slot and remove the other. Omit it to keep both. |
| `delete` | Supply a listed `slot`, its `mattress_side` and `confirmed: true`. Either slot in a merged row selects the entire row for any change. |
| `self_check` | Standard only. Schedule a whole-minute `time` for the left or right `mattress_side`. |
| `day`, `month` | Standard only. Return coverage and both sleepers' summary for `date` or today. A monthly request uses the month containing that date. |
| `overview` | Standard only. Return today, up to seven previous days and the previous month for both sleepers. |
| `turns` | COW only. Return both sleepers' hourly turns between `date` and `end_date`, inclusive. Omit both for the available range. |
| `scenario_start`, `scenario_stop`, `scenario_level` | Run a single scheduled step on the left or right `mattress_side`. Supply `level` from 1 to 9 for firmness. The step checks current activity before starting. |
| `stop_scenario`, `stop_and_calibrate` | Stop active relaxation on left and right. The second action also starts pressure calibration and requires `confirmed: true`. |

Use a Home Assistant automation for the timing of steps. Cancel future steps
before stopping the routine. Read actions return private data. Avoid publishing
their responses or sharing automation traces that include them.

## Kingsdown SleepSmart

<a id="kingsdown_firmness"></a>
**`kingsdown_firmness`** sets one side of a SleepSmart mattress in one adjustment.
Supply at least one zone. The mattress is read first to preserve an omitted zone.

| Field | Name | Meaning |
|-------|------|---------|
| `mattress_side` | Mattress side | `left` or `right`, as in the app. |
| `middle` | Middle firmness | A whole number from 5 to 50. |
| `head_foot` | Head and foot firmness | The same range, applied to both ends. |

It waits for a running adjustment and fails if the pump is busy. Use
[Stop](#movement-and-memory) to interrupt it. See the
[SleepSmart guide](beds/air-pedic.md#kingsdown-sleepsmart).

## KomfyD and ComfyDS

<a id="comfy_control"></a>
**`comfy_control`**: Moves the bed or runs its timer and lock buttons.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Button | The button to press, or read the current settings. One of `zero` (Flat), `h_increase` (Head up), `h_decrease` (Head down), `f_increase` (Foot up), `f_decrease` (Foot down), `timer_start` (Start timer), `timer_stop` (Stop timer), `lock`, `unlock` or `query` (Read current settings). |

### KomfyD / ComfyDS


The timer duration is the Timer duration select; the Control lock and Timer
switches lock, unlock and start or stop the timer. The head, foot and timer
buttons work as in the app. See the [KomfyD and ComfyDS guide](beds/kaidi.md#komfyd-and-comfyds).

## L&P Adjustable Base

<a id="lp2"></a>
**`lp2`**: Sets the lighting, aromatherapy and fans of an L&P Adjustable Base, or runs one of its remote controls. Use Set alarm for wake-up alarms.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Setting | What to set or run. Each setting needs its own fields. Light and aromatherapy settings need the bed to report them first. One of `color` (Set light color), `light_duration` (Set light duration), `aromatherapy` (Set aromatherapy times), `fan` (Set fan) or `control` (Run control). |
| `rgb_color` | Light color | For Set light color: the color. |
| `seconds` | Light duration (seconds) | For Set light duration: seconds, 0 to 300. |
| `aroma_times` | Aromatherapy times | For Set aromatherapy times: three numbers, 1 to 60 minutes, 1 to 60 minutes and 1 to 12 hours. |
| `fan` | Fan | For Set fan: the head or foot fan. One of `head` or `foot`. |
| `intensity` | Intensity (%) | For Set fan: 0 to 100 percent in steps of 20. |
| `duration` | Fan duration | For Set fan: duration choice 0 to 6, required for either fan. Only the head fan uses it. |
| `confirm` | Confirm programming, saving, reset or lock | Required for a control's long press, save, factory reset or lock. |
| `control` | Control | For Run control: the control's number in your bed's remote layout, from the layout's list in the Richmat guide. A number that cannot send the chosen press on your bed is refused. |
| `mode` | Control mode | For Run control: the layout's control mode, 0 to 2, one your layout offers. Default 0. |
| `long` | Long press | For Run control: send the control's long press. Needs Confirm. |
| `held` | Continuous movement | For Run control: hold the control for the movement duration. Controls that repeat on their own, such as motor movement, run for the duration without it. |
| `head` | Head selection | For Run control: the head selection, as in the app. Default on. |
| `motor` | Motor | For Run control: the motor a selected-motor control uses, 3 to 5. Default 3. |
| `duration_ms` | Movement duration (milliseconds) | For Run control: how long a held or repeating control runs, 1 to 60000 milliseconds. Default 1000. |

The [L&P Adjustable Base guide](beds/richmat.md#lp-adjustable-base) lists what
each layout accepts, including the
[control numbers](beds/richmat.md#lp-control-numbers) for Run control. Set wake-up alarms with [`set_alarm`](#set_alarm).

## L2 Motion

<a id="l2motion"></a>
**`l2motion`**: Sets the light color of an L2 Motion bed, or switches its two bases between wired and wireless sync.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Control | Choose light color or synchronization mode. One of `rgb` (Light color) or `sync_mode` (Synchronization mode). |
| `rgb` | Light color | For Light color: red, green and blue, each 0 to 255. |
| `brightness` | Brightness | For Light color: scales the color, from 0 to 1. Default 1. |
| `wired` | Wired synchronization | For Synchronization mode: on if the two bases are connected with a cable, off for wireless. |
| `confirm` | Confirm synchronization change | Required to change the synchronization mode. |

Every selected bed must support the request before any changes. Use the Light
timer number to change the timer, and [`set_alarm`](#set_alarm) for the alarm
time and strength (`massage_intensity: 1` or `2`, or `enabled: false` to turn it
off). The [L2 Motion guide](beds/motomotion.md#l2-motion) explains which beds
are set up as L2 Motion.

## Lady Americana and partner beds

<a id="richmat_resource_bed"></a>
**`richmat_resource_bed`**: Sets the light and massage timer of a Lady Americana or partner bed, or presses a bed button. Set its alarm with Set alarm. Read the current settings before changing the light.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set, read or press. One of `query` (Read current settings), `rgb` (Light color), `lamp_timeout` (Lamp timer), `massage_timer` or `bed_command` (Bed button). |
| `rgb_color` | Light color | For Light color: the color. |
| `seconds` | Light timeout | For Lamp timer: seconds, 0 to 300. 0 keeps the light on. |
| `progress` | Massage timer choice | For Massage timer: slider position, 0 to 5. Only models with the massage timer slider accept it. |
| `command` | Bed button | For Bed button: the button to press. Stop ends movement and massage. One of `head_up`, `head_down`, `foot_up`, `foot_down`, `tv`, `lounge`, `zero_gravity`, `anti_snore` (Anti-snore), `memory_one` (Memory 1), `memory_two` (Memory 2), `memory_three` (Memory 3), `flat` or `voice_stop_request` (Stop). |
| `duration_ms` | Hold duration | For Bed button: how long to hold Head up, Head down, Foot up or Foot down, 1 to 60000 milliseconds. Default 1000. |

### Lady Americana / ACAA / STA Homecare / Zero Gravity


`adjustable_bed.richmat_resource_bed` uses the app and layout chosen in setup.

| Operation | Fields | Notes |
|-----------|--------|-------|
| `query` | none | Reads the layout's alarms and whether the bed has a light |
| `rgb` | `rgb_color` | Needs the bed to report its light first |
| `lamp_timeout` | `seconds` (0 to 300) | Needs the bed to report its light first; 0 keeps the light on |
| `massage_timer` | `progress` (0 to 5) | Only models with the massage timer slider |
| `bed_command` | `command`, optional `duration_ms` (1 to 60000) | Presses the app's bed buttons, whatever the remote layout |

Set the alarm with [`set_alarm`](#set_alarm): one position and optional
massage, as your layout offers them. For example, zero gravity with head and
foot massage:

```yaml
action: adjustable_bed.set_alarm
data:
  device_id: YOUR_BED_DEVICE_ID
  enabled: true
  time: "07:00:00"
  wake_action: zero_g
  massage: true
  massage_zone: both
```

`bed_command` offers head and foot up and down, TV, lounge, zero gravity,
anti-snore, memory one to three, flat and Stop. Memory buttons are sent even if
your bed has fewer memories. Other controls and saving use the layout's buttons,
and held buttons work with `hold_control` and the dashboard card.

If you press Stop while the action is still connecting to a later bed, that bed
is not moved. Holding both sides at once needs a combined bed that stays
connected to both; other combined beds move one side at a time. Timer values and
alarm choices show what was sent; the bed does not report them back. See the
[Lady Americana guide](beds/richmat.md#lady-americana--acaa--sta-homecare--zero-gravity-family).

## Leggett & Platt

<a id="leggett_sleep_timer"></a>
**`leggett_sleep_timer`**: Start a delayed preset or cancel the stored sleep timer.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Action | Start the sleep timer, or cancel the one that is set. One of `start` or `cancel`. |
| `minutes` | Delay | Required to start. Prodigy and LP Control accept 1 to 1439 minutes; U Series accepts 15, 30, 45, 60, 75, or 90 minutes. |
| `preset` | Sleep action | Prodigy beds use memory 1 to 4. U Series beds use 0 for flat or memory 1 to 3; memory 3 is only reachable through this timer. LP Control uses 0 for flat, or memory 1 or 2. |

## Leisi

<a id="leisi_snore_response"></a>

`adjustable_bed.leisi_snore_response` saves the hours in which a
[Leisi bed](beds/leisi.md) reacts to snoring.

| Field | Name | Description |
|-------|------|-------------|
| `device_id` | Bed | One or more beds used with the Leisi app |
| `side` | Side | `left`, `right` or `both`, for a bed with Left and Right controls |
| `enabled` | Turn on | Turn the response on or off |
| `start_time`, `end_time` | Start time, End time | Required to turn it on. Seconds are ignored |
| `sensitivity` | Sensitivity | `low`, `medium` (default) or `high` |

```yaml
action: adjustable_bed.leisi_snore_response
data:
  device_id: YOUR_BED_DEVICE_ID
  enabled: true
  start_time: "22:00"
  end_time: "06:30"
  sensitivity: medium
```

Set the times to wake up and to lie flat with [`set_alarm`](#set_alarm).

## Limoss Remote

<a id="limoss_remote_calibrate"></a>
**`limoss_remote_calibrate`**: Runs the remote's calibration after you confirm, then releases the motors.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm calibration | Required: confirms that the remote calibrates the bed. |
| `duration` | Duration | How long to hold calibration, 0.1 to 60 seconds. |

<a id="limoss_remote_features"></a>
**`limoss_remote_features`**: Chooses whether the lamp and massage controls are shown. Turning a control off first turns that feature off on the bed.

| Field | Name | Meaning |
|-------|------|---------|
| `underbed_light` | Lamp controls | Show the lamp controls. |
| `massage` | Massage controls | Show the massage controls. |

<a id="limoss_remote_rename_memory"></a>
**`limoss_remote_rename_memory`**: Renames a memory in Home Assistant. An empty name is allowed.

| Field | Name | Meaning |
|-------|------|---------|
| `preset` | Memory slot | Memory slot 1 to 8, up to the number of memories the remote has. |
| `name` | Name | The name to show. It can be empty. |

### Limoss Remote app


The [Limoss Remote app](beds/limoss.md#limoss-remote) beds also support
[`hold_control`](#hold_control) (0.1 to 60 seconds) and `goto_preset` with an
optional `duration`. Calibration needs `confirmed: true`. Memories 1 to 8 work
up to the number the remote has, for `goto_preset`, `save_preset` and renaming.
A memory name can be empty. Each side of a combined bed keeps its own settings.

## Linak

<a id="linak_move_simultaneously"></a>
**`linak_move_simultaneously`** moves two motors together for a set time on Linak Bed Control, AA Control My Bed, Jensen JMC400 or Vindö, then stops them.

| Field | Name | Meaning |
|-------|------|---------|
| `first_motor` | First motor | The first motor to move. One of `base`, `feet`, `head`, `legs` or `back`. |
| `first_direction` | First direction | Direction of the first motor. One of `up` or `down`. |
| `second_motor` | Second motor | The second motor, different from the first. One of `base`, `feet`, `head`, `legs` or `back`. |
| `second_direction` | Second direction | Direction of the second motor. One of `up` or `down`. |
| `duration_ms` | Duration | How long to move before stopping, 100 to 30000 milliseconds. |

AA Control My Bed requires both motors to move in the same direction. Back
and Legs are always selectable. Head, Feet and Base depend on the Advanced
receiver's actuator mask. On a receiver that reports no motors, Head and Feet
follow the number of motors in setup. On a two-receiver bed, targeting both sides uses
the primary receiver's available motors.
Vindö accepts the back and legs axes and limits movement to 20,000 milliseconds.
At the elapsed limit, it finishes any write already in progress and sends STOP.

<a id="linak_move_sections"></a>
<a id="carpe-diem-selected-sections"></a>
### Linak selected sections

`adjustable_bed.linak_move_sections` moves selected `sections` (`back`, `legs`,
`head`, `feet`, and `base` for Tempur Relax Control) in one `direction` (`up` or `down`) for `duration_ms` (100–30000).
It accepts `device_id` and optional `side` as the other movement actions do.
Available sections follow the configured motor count for Carpe Diem, or the live
reference mask for [Tempur Relax Control](beds/linak.md#tempur-relax-control). Three-section selection
uses the app's ordered pair; see [Carpe Diem Beds](beds/linak.md#carpe-diem-beds).

## Linx

<a id="linx_alarm_recall"></a>
**`linx_alarm_recall`** moves the bed now using the app’s alarm recall
command. Use it with a Home Assistant time trigger for a scheduled recall.

| Field | Name | Meaning |
|-------|------|---------|
| `device_id` | Bed | One or more Linx beds. |
| `side` | Side | Optional side of a combined bed. |
| `position` | Position | `zero_g` on either model, `memory_1` through `memory_4` on Quest, or `anti_snore` (Sleep / anti-snore) on Orbes. |

<a id="linx_snore_intervention"></a>
**`linx_snore_intervention`**: Run the bed's anti-snore movement once, then ask the bed for its status. It does not listen for snoring.

| Field | Name | Meaning |
|-------|------|---------|
| `hold_minutes` | Hold duration | Minutes the bed holds the anti-snore position. Default 10. |
| `up_speed` | Up speed | The app's up-speed setting for this movement. Default 10. |
| `lift_time` | Lift time | The app's lift-time setting for this movement. Default 10. |

The bed is asked for its status once, on the same connection. See the
[Linx guide](beds/linx.md).

## Logicdata

<a id="logicdata_hold_preset"></a>
**`logicdata_hold_preset`**: Holds a flat, preset or memory button for a set time, then releases it.

| Field | Name | Meaning |
|-------|------|---------|
| `preset` | Preset | The button to hold. One of `flat`, `zero_g` (Zero gravity), `anti_snore` (Anti-snore), `memory_1` or `memory_2`. |
| `duration` | Duration | How long to hold, 0.2 to 60 seconds. |

## Luuna

<a id="luuna"></a>
**`luuna`**: Sets the light of a Luuna bed, or reads the name of its sleep sensor. Set its alarm with Set alarm and its clock with Set bed clock. Only the options your bed reports can run.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. One of `light_rgb` (Light color), `light_seconds` (Light timer), `light_off`, `light_warm` (Warm light), `light_cold` (Cool light) or `sleep_name` (Sleeper name). |
| `value` | Value | Light timer in seconds (0, 300, 600 or 900; 0 keeps the light on), or brightness of Warm light and Cool light in percent (0 to 100). |
| `rgb_color` | Light color | Color for Light color. |

### Luuna +


`adjustable_bed.luuna` works with the Rise, Rise Pro and Rise Pro Light. See
the [Luuna + guide](beds/richmat.md#luuna-) for what each has. The light takes
a color (`light_rgb` with `rgb_color`), warm or cool light with a brightness of
0 to 100 percent in `value`, a timer of 0, 300, 600 or 900 seconds (0 keeps it
on), or off. `sleep_name` reads the name of the Rise or Rise Pro Light sleep
sensor. Set the one-time alarm with [`set_alarm`](#set_alarm) and the clock
with [`sync_clock`](#sync_clock). Not yet confirmed on a real bed.

## Luuna Rise and Power Cool

<a id="richmat_rise"></a>
**`richmat_rise`**: Sets light, aromatherapy and massage timers for a Luuna Rise or Power Cool bed. Set its alarm with Set alarm. Light and aromatherapy settings require a capability reply from the bed.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. One of `query` (Read current settings), `rgb` (Light color), `lamp_timer`, `aroma` (Aromatherapy times), `massage_timer` or `massage_popup` (Massage menu). |
| `rgb_color` | Light color | For Light color: the color. |
| `seconds` | Lamp timer | For Lamp timer: seconds, 0 to 300. |
| `timer_save` | Save the lamp timer | For Lamp timer: save the timer as the app's Save button does, instead of as releasing its slider does. |
| `aroma_times` | Aromatherapy times | For Aromatherapy times: mode 2 and mode 3 run times, each 1 to 60 minutes, and mode 3 pause, 1 to 12 hours. |
| `progress` | Massage timer index | For Massage timer: slider position, 0 to 5. Only models with the massage timer slider accept it. |
| `popup` | Timer popup choice | For Massage menu: a 15, 30 or 45 minute timer, or turn massage on or off. One of `15` (15 minutes), `30` (30 minutes), `45` (45 minutes) or `toggle` (Turn on or off). |

### Luuna Rise / Power Cool bed settings


`adjustable_bed.richmat_rise` uses the app and layout chosen in setup. Use
`query` to ask which settings the bed supports, `rgb` for light color, and
`lamp_timer` with `seconds` (0 to 300) and optional `timer_save`. Use `aroma`
with `aroma_times` such as `[5, 10, 2]` for the run times and pause. Set the
one-time alarm with [`set_alarm`](#set_alarm): one of the layout's positions,
optional `massage` with a zone, or `none` with `massage` for massage alone. A
position and massage combination the layout does not have is refused before
anything is sent. The bed does not report the alarm back.

`massage_timer` takes `progress` 0 to 5 on models with the massage timer slider.
`massage_popup` takes `popup` (`15`, `30`, `45` or `toggle`) on models with the
massage timer menu. Alarm, lamp and aroma settings need the bed to report
support on the current connection, including after reconnecting.

See the [Luuna Rise and Power Cool guide](beds/richmat.md#luuna-rise--power-cool).

## M Line

<a id="mline_command"></a>
**`mline_command`**: Sets sleep privacy or anti-snore, reads the current settings or alarm, or downloads sleep history.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Setting | What to set or read. Sleep history works on one bed at a time. One of `privacy`, `anti_snore` (Anti-snore), `anti_snore_demo` (Anti-snore demo), `settings_refresh` (Read settings), `alarm_refresh` (Read alarm), `live_query` (Read live data), `history_read` (Read sleep history) or `history_ack` (Confirm sleep history received). |
| `enabled` | Enabled | For Privacy, Anti-snore and Anti-snore demo: on or off. Default on. |
| `angle` | Angle | For Anti-snore and Anti-snore demo: how far the bed moves. Default low. One of `1` (Low), `3` (Medium) or `6` (High). |
| `position` | Position | For Anti-snore and Anti-snore demo: which part of the bed moves. Default head. One of `1` (Head) or `2` (Elevation). |
| `all_records` | All records | For Read sleep history: read all stored nights instead of only the new ones. Default off. |
| `transfer` | Transfer | The transfer code from a finished sleep history download, to confirm you received it. |

### M Line


Choose the M Line app and your bed's layout in setup or Configure. Covers and
preset buttons can be held, also from the dashboard card. Set the clock with
`sync_clock` and the wake alarm with [`set_alarm`](#set_alarm).

`mline_command` takes `device_id`, optional `side`, and an `action`:

| Action | Fields and notes |
|---|---|
| `privacy` | Beds with sleep sensing; `enabled` |
| `anti_snore` | Beds with sleep sensing; `enabled`, `angle` `1`, `3` or `6`, `position` `1` (head) or `2` (elevation) |
| `anti_snore_demo` | Beds with sleep sensing; `position` |
| `settings_refresh` | Reads the settings page |
| `alarm_refresh` | Sets the clock, then reads the alarm |
| `live_query` | Beds with sleep sensing; reads the sensor once |
| `history_read` | Beds with sleep sensing; one side at a time, optional `all_records`. Returns the stored nights and a `transfer` code |
| `history_ack` | Confirms, on the same connection, that you received the `transfer` from a finished read |

A history read ends after one second without new data, or after 30 seconds or
8192 records. It does not confirm itself or create sleep reports: save the
result first, then confirm it with `history_ack`. The `transfer` code expires 30
seconds after the read finishes, and when the bed reconnects or the read is
cancelled. See the [M Line guide](beds/mline.md) for what each reading holds.

## M3 Ambient

The [M3 Ambient profile](beds/ambient.md) uses one device for either layout.
Select the bed with `device_id` for each action.

### ambient_set_position

Provide `head` (0–60), `feet` (0–24) and `neck` (0–7) as whole raw target
values. Set `position_side` to `left` or `right` on a split bed, and omit it
on a one-piece bed. Each call sends one position target per selected device.

### ambient_set_heat

Provide `heat_side` (`left` or `right`) and raw `shoulder`, `torso` and `legs`
levels (0–30). The bed must report a fresh six-zone snapshot before the action
writes the new levels. Leave `timer_hours` blank to use the app's automatic
timer on heat power changes. You can set an explicit timer of 2 or 12 hours
for both sides. A 12-hour timer requires heat on and every zone below level
24. The timer waits until the bed confirms all six levels.

### ambient_set_rgb

Provide `red`, `green` and `blue` (0–255) as raw whole channel bytes. This
action sends three acknowledged writes. For the app's 0–120 color range, use
the Home Assistant light color picker.

## Majestic Home

<a id="majestichome"></a>
**`majestichome`**: Read, create, edit, turn on or off, or delete the bed's alarms. Set the clock with Set bed clock.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to read or change. Read the alarms first to see their numbers. One of `list` (Read alarms), `new` (New alarm), `set` (Edit alarm), `toggle` (Turn alarm on or off) or `delete` (Delete alarm). |
| `alarm_id` | Alarm number | Needed to create, edit, turn on or off, or delete an alarm: 1 to 7 for a new alarm, or the number the bed reported. A partial list cannot show which numbers are free. |
| `hour` | Hour | For New alarm and Edit alarm: hour, 0 to 23. Default 7. |
| `minute` | Minute | For New alarm and Edit alarm: minute, 0 to 59. Default 30. |
| `preset` | Alarm position | For New alarm and Edit alarm: the position the bed moves to, one your product has. Default memory 1. One of `zero_gravity`, `anti_snore` (Anti-snore), `memory_1` or `memory_2`. |
| `weekdays` | Weekdays | Leave empty for a one-time alarm. Any of `0` (Monday), `1` (Tuesday), `2` (Wednesday), `3` (Thursday), `4` (Friday), `5` (Saturday) or `6` (Sunday). |
| `enabled` | Enabled | Whether the alarm is on. Default on. |

### Majestic Home settings

`adjustable_bed.majestichome` reads (`list`), adds (`new`), edits (`set`),
turns on or off (`toggle`) or deletes (`delete`) the bed's alarms; set the clock
with [`sync_clock`](#sync_clock). Alarm operations need the bed to report its
clock on the current connection. FARM and JLRM beds take `preset`
(`zero_gravity`, `anti_snore`, `memory_1` or `memory_2`), `hour`, `minute`,
`weekdays` (0 Monday to 6 Sunday; empty means once) and `enabled`.

Every operation except `list` needs `alarm_id`: 1 to 7 for a new alarm, or the
number the bed reported. The bed's replies never show which numbers are free,
so Home Assistant does not pick one for you. Turn on or off reads that alarm
first and changes nothing else; if it changed meanwhile, nothing is sent.

`list` listens for five seconds. In a script it can return `targets`, one
result per bed and `side`, with the alarms it heard and `complete: false`: the
bed may have more alarms than it sent. The alarms are also attributes of the
diagnostic Model sensor, which is disabled by default; turn it on to see them.
See the [Majestic Home guide](beds/richmat.md#majestic-home).

## Medeli and Lace Smart Bed

<a id="medeli_lace_anti_snore"></a>

`adjustable_bed.medeli_lace_anti_snore` configures the snore response on the
selected Medeli or Lace Smart Bed. Supply both times when enabling or disabling
the schedule. Sensitivity can be `low`, `medium` or `high`.

```yaml
action: adjustable_bed.medeli_lace_anti_snore
data:
  device_id: your_bed_device_id
  enabled: true
  start_time: "23:00:00"
  end_time: "05:00:00"
  sensitivity: high
```

## meise.motion

<a id="meise_motion_sleep"></a>

### `meise_motion_sleep`

Use this action for a meise.motion Sleep receiver. Use the Privacy switch for
privacy and the shared alarm action for wake schedules.

| Field | Use |
| --- | --- |
| `device_id` | Select the bed. A history request takes one physical receiver. |
| `side` | Select the receiver in a two-address bed. |
| `operation` | `anti_snore` or `history`. |
| `enabled` | Turn automatic anti-snore on or off. Defaults to on. |
| `position` | `head` or `elevation` for automatic anti-snore. |
| `level` | `low`, `medium` or `high` for automatic anti-snore. |
| `all_records` | For history, request all stored records. The default requests only new records. |
| `acknowledge` | Send acknowledgement after a completed history reply. Defaults to off. |

History returns whether the bed replied, the decoded `records` in received
order, and `reports`. Each report contains its start and end timestamps
and chronologically grouped records, with the app's interpolation at
two-minute gaps. Reports span at least ten minutes.

If requested, Home Assistant sends both acknowledgement writes after
preparing the response, including when the bed replied with no qualifying
report. A request with no history reply or a failed read sends no acknowledgement.
The service response is the history output. Home Assistant keeps no separate
copy of these reports.

The **Test anti-snore head lift** and **Test anti-snore elevation** buttons
run the corresponding demo after confirmation.

## Mianchong Sleep

Choose one [Mianchong Sleep bed base](beds/mianchong.md#bed-base) by `device_id`. Use
[`set_alarm`](#set_alarm) with `slot`, `enabled`, `time` and `weekdays` to add or change
an alarm.

<a id="mianchong_sleep"></a>
**`mianchong_sleep`**: Reads, switches or deletes the bed's alarms, or reads the sleep
data it has stored.

| Action | Fields and effect |
|---|---|
| `alarms` | Return the alarms with number, time, weekdays and enabled state. |
| `toggle` | Turn the alarm in `slot` on or off with `enabled`. |
| `delete` | Delete the alarm in `slot`. Needs `confirmed: true`. The alarms after it move up one number. |
| `history` | Return each stored day with one value for every minute: `heart_rate` and `breathing_rate` (0 is no reading), `snoring` and `stage_codes`. |

Older firmware stores no heart and breathing rates. The app does not say what the sleep
stage numbers mean. The responses are private. Avoid publishing them or sharing
automation traces that include them.

## MLILY

<a id="mlily"></a>
**`mlily`**: Sets the alarm, light, massage and anti-snore options of an MLILY bed, or reads and sets its separate sleep sensor.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. Only the options your product has can run. One of `single` (One-time alarm), `cancel_single` (Cancel one-time alarm), `repeat` (Repeating alarm), `delete` (Delete alarm), `alarms` (Read alarms), `light_color`, `light_duration` (Light timer), `light_off`, `massage_timer`, `snore_switch` (Anti-snore on or off), `snore_count` (Anti-snore count), `snore_time` (Anti-snore duration), `snore_query` (Read anti-snore settings), `part` (Sleep data by period), `time` (Read sleep sensor clock), `realtime` (Live sleep data), `report` (Sleep report), `anti_snore` (Anti-snore), `sensitivity` (Sensor sensitivity), `init` (Start sleep sensing) or `toggle` (Turn alarm on or off). |
| `action` | Alarm action | For a one-time or repeating alarm: what the alarm does, an alarm action ID from your product's list in the Richmat guide. |
| `datetime` | Alarm date and time | For a one-time or repeating alarm: when it goes off, with a time zone. A repeating alarm uses only the hour and minute. |
| `alarm_id` | Alarm slot | Alarm number, 1 to 7. Required to add a repeating alarm, unless you give the alarm as the bed reported it. Delete needs it. |
| `weekdays` | Repeat weekdays | For a repeating alarm: the days it repeats, 0 Monday to 6 Sunday. Leave empty for once. Any of `0` (Monday), `1` (Tuesday), `2` (Wednesday), `3` (Thursday), `4` (Friday), `5` (Saturday) or `6` (Sunday). |
| `enabled` | Enabled | On or off for the selected option, such as an alarm or anti-snore. |
| `seconds` | Light duration | For Light timer: the light duration in seconds, one of your product's durations. 0 keeps the light on. |
| `rgb_color` | Light color | For Light color: the color. A product with an eight-color palette accepts only those colors. |
| `value` | Number | For Massage timer: 0, 10, 20 or 30 minutes. For Anti-snore count: 1 to 30. For Anti-snore duration: 5 to 30 in steps of 5. |
| `part` | Sleep data setting | For Sleep data by period and Sleep report: the setting to send to the sleep sensor. |
| `date` | Report date | For Sleep report: the date to read. |
| `report_type` | Report type | For Sleep report: a day or a month. Default day. One of `1` (Day) or `2` (Month). |
| `alarm_record` | Alarm as reported | For editing or turning on or off an existing alarm: its six numbers as the bed reported them, so the same alarm changes. |
| `left` | Left anti-snore setting | For Anti-snore on the sleep sensor: the left side's setting, a number or a list of numbers. |
| `right` | Right anti-snore setting | For Anti-snore on the sleep sensor: the right side's setting, a number or a list of numbers. |

### MLILY Control configuration


`adjustable_bed.mlily` sets the alarms, light and massage timer of your MLILY
product, and reads and sets its separate sleep sensor. Light and alarm options
need the bed to report them first. Use your product's alarm action IDs, and to
change an existing alarm, the six numbers of `alarm_record` from the status
sensor. Turn alarm on or off changes only whether it is on; editing without an
action keeps the alarm's action. Saving a repeating alarm needs `alarm_id` (1 to
7), or `alarm_record` for an edit: the bed never says when its alarm list is
complete, so Home Assistant cannot pick a free number. Saving and deleting
refresh the list. See the [MLILY Control guide](beds/richmat.md#mlily-control).

MLILY 3.1.1 uses **Set alarm** for its product-specific
wake actions and once/daily repeat, and **Set bed clock** for local time. See
[MLILY 3.1.1](beds/richmat.md#mlily-311).

### MLILY 1.0.3 accessories

Use [Set alarm](#set_alarm) on layouts with wake presets or massage alarm
options. The available combinations follow the selected remote.

These actions use a capability reply from the current Bluetooth connection.

<a id="mlily_classic_set_led_color"></a>

**Set LED color** (`mlily_classic_set_led_color`) requires `device_id` and
`rgb_color`, an RGB triplet from 0 to 255 per channel. It addresses the
reported LED accessory's color setting.

<a id="mlily_classic_set_aroma_timers"></a>

**Set aroma timers** (`mlily_classic_set_aroma_timers`) requires `device_id`,
`mode_2_minutes` and `mode_3_minutes` (1 to 60 each), and `pause_hours` (1 to 12
for mode 3). The timers are write-only.

Both actions accept `side` for a paired bed. The [MLILY 1.0.3 guide](beds/richmat.md#mlily-103)
lists the remote layouts that expose a control-side or mode selector.

## MLILY Remote

<a id="mlily_remote"></a>
**`mlily_remote`**: Sets the countdown alarm of an MLILY MS600 remote, or runs the anti-snore movement of an MS300-SH remote on the left side. Set the clock with Set bed clock.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | Set or cancel the alarm, or run the anti-snore movement. One of `alarm` (Set alarm), `alarm_cancel` (Cancel alarm) or `anti_snore` (Anti-snore intervention). |
| `hour` | Alarm hour | Hour the alarm goes off, 0 to 23. |
| `minute` | Alarm minute | Minute the alarm goes off, 0 to 59. |
| `mode` | Alarm position | Position the bed moves to when the alarm goes off. One of `zero_g` (Zero gravity), `anti_snore` (Anti-snore), `tv`, `memory_1`, `memory_2` or `memory_3`. |

### MLILY Remote settings

`adjustable_bed.mlily_remote` sets or cancels the MS600 countdown alarm and runs
the anti-snore movement on the left side; set the clock with
[`sync_clock`](#sync_clock). The [MLILY Remote guide](beds/richmat.md#mlily-remote)
lists the alarm positions. Two separate receivers keep their own side. When both
sides share one receiver, select the bed: the alarm runs once, and the
anti-snore movement runs on the left.

## MoodBase

MoodBase uses the shared [hold control](#hold_control) action for the controls
offered by its layout. Examples include `moodbase_head_up`,
`moodbase_foot_down` and `moodbase_preset_flat`. On layouts with numbered
memories, [recall memory](#movement-and-memory) holds the preset and
[save preset](#movement-and-memory) saves it separately. Panel E has a separate
**Save anti-snore position** button that the card asks you to confirm.

Use [set alarm](#set_alarm) on a layout with an alarm. Enable it with a time
and massage intensity 1 or 2, or turn it off with `enabled: false`. Light
color, the light timer, vibration and base synchronization use their own
Home Assistant entities when the layout supports them. The synchronization
controls change how the bases move together. To change the bed's display
name in Home Assistant, use its device settings. See [MoodBase](beds/motomotion.md#moodbase).

## Moteck Bed Control

<a id="moteck_bed_control_routine"></a>

`adjustable_bed.moteck_bed_control_routine` sets a position, massage and the light of a
[Moteck Bed Control bed](beds/moteck-bed-control.md) at once, as the app's reminders do. Use an
automation to choose when it runs.

| Field | Name | Description |
|-------|------|-------------|
| `device_id` | Bed | One or more beds used with the Moteck Bed Control app. With Left and Right controls, choose the bed itself: a routine names no side |
| `position` | Position | `flat`, `zero_g`, `sleep`, `tv`, `memory_1` or `memory_2`. Leave out to keep the bed where it is |
| `massage` | Massage | `none` (default, no change), `head`, `legs`, `head_and_legs`, `wave` or `off` |
| `level` | Massage level | 1 (default) to 3, when a massage starts |
| `duration` | Massage time | 10 (default), 20 or 30 minutes, when a massage starts |
| `light` | Light | Required: `on`, `off` or `toggle`. The command has no way to leave the light alone, and `toggle` presses the light key |

```yaml
action: adjustable_bed.moteck_bed_control_routine
data:
  device_id: YOUR_BED_DEVICE_ID
  position: zero_g
  massage: head_and_legs
  level: 2
  duration: "20"
  light: "off"
```

## Motion Bed

<a id="motion_bed_action"></a>
**`motion_bed_action`**: Run a control by its name, such as kuaijie_k2mfragment_flat. The Motion Bed guide lists the common names; the bed's diagnostics list every name it accepts. Saving, clearing, resetting and changing modules need confirmation.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm stored change | Required for saving, clearing, resetting and changing modules. |
| `action` | Action | Name of the control to run. The Motion Bed guide lists the common names; the bed's diagnostics list every name it accepts. |
| `branch` | Preset step | For a preset you can program: recall it, save the current position to it, or clear it. Default recall. One of `app`, `save` or `clear`. |
| `duration` | Duration | How long a movement control runs, 0.01 to 10 seconds. Default 1. |

<a id="motion_bed_air_setting"></a>
**`motion_bed_air_setting`**: Reads or saves the air strength and optional timer of one air mode.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm stored change | Required for changes the bed stores. |
| `mode` | Air mode | Air mode by number: 3 full body, 18 back, 4 neck, 5 waist or 12 yoga. |
| `query` | Read only | Read the mode's current settings instead of saving. Default off. |
| `gear` | Strength | Required to save: air strength, 1 to 8. |
| `timer` | Timer | Optional when saving: 0 for 10 minutes, 1 for 20 minutes or 2 for 30 minutes. |

<a id="motion_bed_audio"></a>
**`motion_bed_audio`**: Select a track, preview a track, or set volume on a target that reports audio support.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm stored change | Required for changes the bed stores. |
| `operation` | Operation | Choose a track or set the volume. One of `track` or `volume`. |
| `value` | Value | Track number or volume, 1 to 5. |
| `preview` | Preview | For Track: play a preview of the track. Default off. |

<a id="motion_bed_calibration"></a>
**`motion_bed_calibration`**: Save the app’s flat and side calibration readings. Confirm before changing calibration.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm stored change | Required for changes the bed stores. |
| `flat` | Flat | Reading while lying flat, as the app shows it, 0 or more. |
| `side_position` | Side position | Reading while lying on your side, as the app shows it, 0 or more. |

<a id="motion_bed_module"></a>
**`motion_bed_module`**: Lists, adds or removes the motor, air or heating modules of a Motion Bed hub. Adding and removing need confirmation.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm stored change | Required to add or delete a module. |
| `operation` | Operation | List the hub's modules, add one, or delete one. One of `query` (Read current settings), `bind` (Add) or `delete`. |
| `module_type` | Module type | For Add and Delete: 10 for a motor, 11 for air or 12 for heating. |
| `address` | Address | For Add: the module's Bluetooth address, six pairs of hexadecimal digits separated by colons. |

<a id="motion_bed_pressure"></a>
**`motion_bed_pressure`**: Adjusts one air channel, or saves all twelve air pressures at once.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm stored change | Required for changes the bed stores. |
| `operation` | Operation | Adjust one channel now, or save all twelve. One of `live` or `save`. |
| `channel` | Channel | For Live: the air channel, 0 to 11. |
| `value` | Pressure | For Live: pressure, 0 to 9. |
| `values` | Pressures | For Save: twelve pressures, 0 to 9 each, one per channel. |

<a id="motion_bed_sleep_angles"></a>
**`motion_bed_sleep_angles`**: Saves the four flat and four side-sleeping positions used by sleep sensing. Use the values shown in the app.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm stored change | Required for changes the bed stores. |
| `page` | Motor count | Number of motors on the app page the positions come from: 2, 3 or 4. |
| `flat` | Flat positions | Four numbers, 0 to 255 each: the flat positions the app shows. |
| `side_positions` | Side positions | Four numbers, 0 to 255 each: the side-sleeping positions the app shows. |

<a id="motion_bed_sleep_report"></a>
**`motion_bed_sleep_report`**: Reads live, timer, day or month sleep data.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm stored change | Not used when reading a report. |
| `kind` | Report | Which sleep data to read. One of `month`, `real` (Live), `timer` or `day`. |
| `offset` | Days back | For Day: how many days back, 0 to 29. Default 0. |
| `window_offset` | Chart start | For Day: start the 12-hour chart 0 to 4 hours after 20:00. Default 0. |

<a id="motion_bed_sleep_timer"></a>
**`motion_bed_sleep_timer`**: Chooses a bedtime timer or a fall-asleep timer from the app's list.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm stored change | Required for changes the bed stores. |
| `slot` | Timer | Timer number from the app's list: 0 to 8, or 0 to 4 for the fall-asleep timer. |
| `fall` | Fall-asleep timer | Choose from the fall-asleep timers instead of the bedtime timers. Default off. |

<a id="motion_bed_thermal_schedule"></a>
**`motion_bed_thermal_schedule`**: Saves a heating or cooling timer with its strength.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm stored change | Required for changes the bed stores. |
| `hour` | Hour | Hour the timer runs, 0 to 23. |
| `minute` | Minute | Minute the timer runs, 0 to 59. |
| `mode` | Mode | 1 for heating, 2 for cooling. |
| `gear` | Strength | Strength, 1 to 4. |

### Motion Bed app actions


The [Motion Bed guide](beds/ff_frame.md#services-2) covers all of the Motion
Bed actions, including the alarm, sleep calibration and reports, hub modules, air
pressure, heating schedules and audio. The guide lists the
[control names](beds/ff_frame.md#control-names-for-motion_bed_action) for
`motion_bed_action`. Changes the bed stores need `confirmed:
true`. Selecting one side's device acts on that side.

## MotionFlex

<a id="motionflex_delete_alarm"></a>
**`motionflex_delete_alarm`** removes a stored alarm from one MotionFlex Series 3
receiver. The receiver must report clock support on the current connection and
return the numbered alarm in its list. Confirm the deletion with `confirmed: true`.
Use [`set_alarm`](#set_alarm) to add, update or disable alarms.

| Field | Value |
|-------|-------|
| `device_id` | One physical adjustable bed |
| `alarm_number` | A number reported by the bed's repeat alarm list |
| `confirmed` | Must be `true` to delete the stored alarm |

## MotoMotion

<a id="motomotion"></a>
**`motomotion`**: Save body measurements and your own posture positions on MotoMotion beds whose app has a users tab. Measurements are height, buttocks height and knee height in centimetres. This does not read where the motors are.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | Save, select or delete a user, or recall, save, reset or fine tune a posture. One of `save_user`, `select_user`, `delete_user`, `recall`, `save_posture`, `reset_posture` or `fine_tune` (Fine-tune). |
| `user` | User | Name of the local user to save or select. |
| `dimensions` | Body measurements | Three numbers in order: height, buttocks height and knee height, in centimetres. |
| `posture` | Posture | Upright, recline, TV or lay posture. One of `upright`, `recline`, `tv` or `lay` (Lie flat). |
| `targets` | Posture positions | Position for each of the five motors (head, base, back, lumbar and tilt), within the app's slider range. |

## MotoSleep

### `motosleep_configure_receiver`

Select one MOTO receiver and explicitly confirm the product settings. Supply
the complete `name` with a numeric page and the fixed `NN0` ending. For
example, `MOTOB0005DRNN0` encodes bed, serial 00, page 0, five motors, RGB
light, delay and STOP. The receiver uses the name to choose its controls.
Update the saved Bluetooth name in Home Assistant if the receiver starts
advertising the new one.

## MPE Smart Bedding

<a id="mpe_set_firmness"></a>

`adjustable_bed.mpe_set_firmness` works on H122, M62BS and M61S adaptive
mattresses set up with either app. It takes `mattress_side` (`left` or `right`) and
one or more levels from 15 to 100 for `shoulder`, `back`, `waist`, `lumbar`, `hip`
and `leg`. Values round to steps of five and omitted zones keep their current
settings. Save the action in a script to recall a firmness preset. The usual
`side` field still targets a physical receiver in a combined bed.

<a id="mpe_set_sleep_schedule"></a>

`adjustable_bed.mpe_set_sleep_schedule` takes `start_time` and `end_time` as local
hours and minutes. Use it for H122, M62BS or M61S, set up with either the AI
Bed or the MPE Smart Bedding app. The sleep schedule frame carries one window
for the addressed receiver. See the
[adaptive mattress guide](beds/ai_bed.md#adaptive-mattresses) for model setup.

## MUUEGM

Select MUUEGM and ABF03, ABF07 or NUPG400 in setup. ABF03 and ABF07 require
clock and light acknowledgements from the current connection for dedicated
controls. NUPG400 supports neither dedicated feature.

`set_alarm` sets ABF03's single countdown alarm or saves an ABF07 repeat alarm
in an explicit `slot` from 1 to 7. ABF07 accepts `weekdays`; no days means once.
Both products use the selected product's preset as `wake_action`, and saved
memory actions require `confirm_custom_position: true`. Alarms do not generate
movement STOP packets. `sync_clock` synchronizes either clock-capable product.

<a id="muuegm_enable_alarm"></a>
**`muuegm_enable_alarm`** takes `device_id`, `alarm_number` (1–7) and `enabled`.
Refresh the bed's alarm list first. This action preserves the reported reserved
byte, time, wake mode and repeat days. `dreamsense_delete_alarm` also deletes
reported ABF07 alarms. Enable, delete and save request a fresh list afterwards.

`dreamsense_light` sets ABF03/ABF07 color or duration. Duration uses 60-second
steps from 0 to 900, where 0 means always on. The native color selector and
duration number expose the same settings. ABF03 also has an ordinary toggle.
Dedicated light off is unavailable. See the [MUUEGM guide](beds/richmat.md#muuegm).

## My Side

<a id="myside"></a>
`adjustable_bed.myside` supports Coaxing repeat alarms (`query`, `add`, `edit`,
`delete`, `enable`) and Sleep linkage
name queries (`name`). Select one or more devices and optionally a paired side.
Query alarms and receive list replies during the current BLE connection before
changing an existing `alarm_id`. After a mutation, receive fresh readback before
changing that alarm again. Add uses the lowest unused number from 1 to 7 based
on reports and submitted writes on this connection. With an empty cache, it
starts at 1. All seven numbers in use require deleting an alarm first.
Set `hour`, `minute`, `mode`, `weekdays` (`monday` through `sunday`, or numbers 0–6; empty for once), and `enabled`. Use the shared `sync_clock` action for
Coaxing local-calendar synchronization. See [My Side](beds/richmat.md#my-side).

## N32 Motion Bed

<a id="n32_motion_bed_delete_alarm"></a>
**`n32_motion_bed_delete_alarm`** deletes one of the bed's three alarms, as the
app's delete does: it clears the alarm's time, days and wake action, then asks
the bed for that alarm again so its sensor updates. Confirm the deletion with
`confirmed: true`. Use [`set_alarm`](#set_alarm) to set an alarm or turn one off
while keeping its time. See [N32 Motion Bed](beds/okin-nframe.md#n32-motion-bed).

| Field | Value |
|-------|-------|
| `device_id` | One or more N32 Motion Beds |
| `slot` | The alarm to delete: 1, 2 or 3 |
| `confirmed` | Must be `true` to delete the stored alarm |
| `side` | Optional side of a combined bed |

## Nisco and MLILY Supreme

<a id="richmat_mh_control"></a>
**`richmat_mh_control`**: Run one of the selected app and model's controls, read one setting from the bed, or set the app mode used by later controls.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Action | Press a control, save with a remote button, read one setting, or set the app mode used by later controls. One of `press` (Press control), `remote_long` (Save with remote button), `query` (Read setting) or `app_mode` (Set app mode). |
| `control` | Control | The control's name, as its button or the app shows it, such as Flat, Memory 1, Save M1 or Massage: Mode. Add up or down for a motor, such as Back up. |
| `confirmed` | Confirm reset or lock | Required to run Factory reset or a lock control. |
| `query` | Setting to read | For Read setting: the setting to read. One of `version` (Firmware version), `exit_one_minute` (Leave one-minute mode), `alarm`, `light`, `mattress`, `waist_mattress`, `snore` (Snore intervention), `diagnostics` (Component check), `motor_mode`, `motor1_angle` (Motor 1 angle), `motor2_angle` (Motor 2 angle), `motor3_angle` (Motor 3 angle), `motor4_angle` (Motor 4 angle), `massage` or `light_lock`. |
| `transmit_mode` | Transmit mode | For Set app mode: the app's transmit mode setting, which later controls use. Default 0. One of `mode_0` (Transmit mode 0 (default)), `mode_1` (Transmit mode 1) or `mode_2` (Transmit mode 2). |
| `motor_group` | Motor group | For Set app mode: the app's motor group, which decides the motor mode choices. One of `single`, `group_sync` (Synchronized group) or `group_split` (Split group). |

<a id="richmat_mh_sleep_mode"></a>
**`richmat_mh_sleep_mode`**: Set the separate sleep sensor for one or two sleepers.

| Field | Name | Meaning |
|-------|------|---------|
| `mode` | Sleepers | Set the separate sleep sensor for one or two sleepers. One of `single` (One sleeper) or `double` (Two sleepers). |

### Nisco and MLILY Supreme controls

`adjustable_bed.richmat_mh_control` takes `action: press` with a `control`
named as its button or the app shows it (add `up` or `down` for a motor, such as
`Back up`), `action: remote_long` to save with an attached remote's button, or
`action: query` with the setting to read. A control your model does not have is
refused. Saving with the remote button waits three seconds before it saves and
releases; Stop cancels it. `action: app_mode` sets the app's `transmit_mode`
(`mode_0`, `mode_1` or `mode_2`) and `motor_group` (`single`, `group_sync` or
`group_split`, as the model offers) for later controls on that side. It sends
nothing to the bed itself. The motor group decides the Motor mode choices.

`richmat_mh_sleep_mode` works with the separate sleep receiver of Nisco and Bed
Tech beds; MLILY Supreme does not have it. Alarms use [`set_alarm`](#set_alarm)
with the alarm page the bed reports; the light color uses
`richmat_mh_light_color`. A mattress alarm needs its mattress chosen and
switched on. The separate HJ_Bed receiver has sensing and anti-snore entities
and no motor actions.

Every selected bed is checked before any control is sent, and one side's
device keeps its side. The transmit mode and the mattress pad choices do not
pick another Bluetooth device.

### Posh+ Lavish controls

Select your model in setup, then use `richmat_mh_control` to press a named
control or query a setting. With **BT2000 (split controls)**, use
`action: app_mode` with `transmit_mode: mode_0`, `mode_1`, or `mode_2`.
Use the confirmed buttons to save positions or reset the bed.

## Octo

<a id="octo_enroll_pin"></a>
**`octo_enroll_pin`**: Set a new four-digit PIN on one unlocked OCTO or Cosyworld Smart Control receiver. Enter the same PIN twice. Home Assistant saves it for reconnects after sending the command.

| Field | Name | Meaning |
|-------|------|---------|
| `octo_pin` | New PIN | The four digits to set on the receiver. |
| `octo_pin_confirmation` | Confirm PIN | Enter the same four digits again. |

<a id="octo_reset_defaults"></a>
**`octo_reset_defaults`**: Restore receiver defaults after explicit confirmation. The receiver disconnects five seconds after the reset command.

| Field | Name | Meaning |
|-------|------|---------|
| `confirmed` | Confirm reset | Set to true only when you intend to reset this receiver. |

## Okimiki

<a id="okimiki"></a>
**`okimiki`**: Press or save a control, set the light, or read and set the alarms of the selected Okimiki product. Set the clock with Set bed clock.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to press, set or read. A product with one-time alarms has no repeating alarms, and the other way round. One of `press`, `save`, `light_color`, `light_duration`, `light_off`, `single` (Set one-time alarm), `cancel_single` (Cancel one-time alarm), `alarms` (Read alarms), `repeat` (Set alarm), `enable` (Turn alarm on or off) or `delete` (Delete alarm). |
| `control` | Control | For Press and Save: the control, one your product has. One of `head_up`, `head_down`, `foot_up`, `foot_down`, `head_foot_up` (Head and foot up), `head_foot_down` (Head and foot down), `flat`, `memory_1`, `memory_2`, `lounge` or `zero_gravity`. |
| `duration_ms` | Press duration | For Press: how long to hold the control, 0 to 60000 milliseconds. Default 1000. Save always holds for 3 seconds. |
| `datetime` | Alarm time | For an alarm: when it goes off, with a time zone. A repeating alarm uses only the hour and minute. |
| `alarm_id` | Alarm slot | Choose 1 through 7 explicitly when creating an alarm. Read the alarms first (the Alarms sensor lists them) before editing, turning on or off, or deleting one. |
| `mode` | Wake action | For an alarm: the position the bed moves to. One-time alarms take Lounge only. Leave unset when editing to keep the alarm's position. One of `lounge`, `zero_gravity`, `memory_1` or `memory_2`. |
| `weekdays` | Weekdays | Days the alarm repeats. An empty list sets a one-time alarm; leaving the field out keeps an edited alarm's days. Any of `monday`, `tuesday`, `wednesday`, `thursday`, `friday`, `saturday` or `sunday`. |
| `enabled` | Enabled | For Turn alarm on or off: whether the alarm is on. |
| `seconds` | Light duration | For Light duration: seconds, 0 to 900. 0 keeps the light on. |
| `rgb_color` | Light color | For Light color: the color. |

### Okimiki controls and alarms


Use `adjustable_bed.okimiki` with one or more beds, or one side's device, and an
`operation`; your product decides which operations it has. `press` takes
`control` and `duration_ms`; `save` holds the preset for three seconds. Covers,
memory buttons and `hold_control` work too.

The light takes `light_color` (`rgb_color`), `light_duration` (`seconds`, 0 to
900; 0 keeps it on) and `light_off`, once the bed reports its light. Set the
clock with [`sync_clock`](#sync_clock).

IQRM beds have a one-time alarm (`single` with `datetime`, Lounge only) and
`cancel_single`. KWRN beds have `alarms`, `repeat` (`datetime`, `mode`, optional
`weekdays` and `enabled`), `enable` and `delete`. Read the alarms with `alarms`
before changing one by `alarm_id`; the Alarms diagnostic sensor (disabled by
default) lists them with time, wake action, days and on or off. An edit keeps
the fields you leave out. An empty `weekdays` list means once; leaving the field
out keeps an edited alarm's days. Alarm operations need the bed to report its
clock first. The bed does not confirm the alarm back.

Okimiki alarms are not on [`set_alarm`](#set_alarm) yet: editing this bed's
alarms needs safeguards that action does not have yet.

## OKIN SleepEase

<a id="doublesleep_configure"></a>
**`doublesleep_configure`**: Sets the alarm, anti-snore and sleep sensor sensitivity of an OKIN SleepEase bed, reads its sleep report, or saves a named position. Reports appear on the bed's report sensors. Send only the fields of the selected setting.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Setting | What to set or read. Each setting takes only its own fields. One of `alarm` (Set alarm), `anti_snore` (Anti-snore), `anti_snore_demo` (Anti-snore demo), `sensitivities` (Sensitivity), `report` (Sleep report), `save_preset` or `capabilities` (Read features). |
| `hour` | Alarm hour | For Set alarm: hour, 0 to 23. |
| `minute` | Alarm minute | For Set alarm: minute, 0 to 59. |
| `weekdays` | Repeat on | For Set alarm: days the alarm repeats. Leave empty for a one-time alarm at the next occurrence of the time. Any of `sun` (Sunday), `mon` (Monday), `tue` (Tuesday), `wed` (Wednesday), `thu` (Thursday), `fri` (Friday) or `sat` (Saturday). |
| `alarm_preset` | Alarm action | For Set alarm: what the bed does when the alarm goes off. One of `zero_g` (Zero gravity), `flat`, `memory_1`, `memory_2` or `vibration`. |
| `alarm_massage` | Alarm massage | For Set alarm: also start massage when the alarm goes off. Default off. |
| `mode` | Anti-snore level | For Anti-snore and Anti-snore demo: level, 1 to 3. |
| `pwm` | Anti-snore strength | For Anti-snore and Anti-snore demo: movement strength, 0 to 255. Only beds with the slow anti-snore setting accept it. Leave unset to keep the bed's setting. |
| `timer` | Anti-snore time | For Anti-snore and Anti-snore demo: movement time, 0 to 255. Only beds with the slow anti-snore setting accept it. Leave unset to keep the bed's setting. |
| `sensor_side` | Sensor sides | For Sensitivity: which sensor sides are used, 1, 2 or 3. Leave unset to keep the bed's setting. Some models can only read it. |
| `left_sensitivity` | Left sensitivity | For Sensitivity: left sensor sensitivity. Leave unset to keep the bed's setting. One of `1` (Low), `2` (Medium) or `3` (High). |
| `right_sensitivity` | Right sensitivity | For Sensitivity: right sensor sensitivity. Leave unset to keep the bed's setting. One of `1` (Low), `2` (Medium) or `3` (High). |
| `date` | Report date | For Sleep report: the date to read. |
| `report_side` | Report sensor side | For Sleep report: the sensor side to read. One of `left` or `right`. |
| `report_kind` | Report period | For Sleep report: a day or a month. One of `day` or `month`. |
| `preset` | Preset to program | For Save preset: the position that stores where the bed is now. One of `memory_1`, `memory_2`, `anti_snore` (Anti-snore), `lounge`, `tv` or `zero_g` (Zero gravity). |
| `capability_page` | Feature list | For Read features: which feature list to read, 0 to 255. Default 0. |

### OKIN SleepEase / DoubleSleep


`doublesleep_configure` sets the alarm, runs or tries out anti-snore, sets the
sensor sensitivity, reads a day or month sleep report, saves a named position or
reads the bed's features. The [SleepEase guide](beds/okin-nframe.md#configuration-and-reports)
lists which models have which settings. `report_side` picks the sensor to read,
separately from the combined bed's `side`. The report sensors keep the results
for automations.

```yaml
action: adjustable_bed.doublesleep_configure
data:
  device_id: YOUR_BED_DEVICE_ID
  action: report
  report_side: left
  report_kind: day
  date: "2026-11-03"
```

## OrmatekSmartBed

<a id="ormatek_smartbed_change_wake_up"></a>
**`ormatek_smartbed_change_wake_up`** changes a saved wake-up for a bed and slot.
The `enable` operation uses the saved position, light and massage settings at the
next occurrence of the saved local time. `disable` clears the bed slot and keeps
the configuration. `delete` clears the slot and removes the saved configuration.
Set `confirmed: true` to delete a wake-up or to enable one that moves the bed
to Memory 1 or Memory 2. Check the saved position before enabling it.
Use [Set alarm](#set_alarm) to add or edit a wake-up.

For Wave, all three levels schedule a single Wave command. After the wake-up,
**Step massage intensity** starts from the selected `massage_intensity`
(default 3). Each press lowers the level by one. At level 1, the next press
turns massage off.

```yaml
action: adjustable_bed.ormatek_smartbed_change_wake_up
data:
  device_id: YOUR_BED_DEVICE_ID
  slot: 2
  operation: enable
```


## Personal Comfort

<a id="personal_comfort_sequence"></a>
**`personal_comfort_sequence`**: Runs a full body massage, or moves one base of a pair to a preset while the other base lowers its feet for 30 seconds.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Sequence | The sequence to run. The two preset sequences need a combined pair: the selected side moves to the preset and the other side lowers its feet. One of `full_body_massage`, `flat_with_peer_foot` (Flat, other side lowers its feet) or `anti_snore_with_peer_foot` (Anti-snore, other side lowers its feet). |

Full body massage starts the head massage, then the foot massage half a second
later. The two preset sequences need a combined pair that connects to both bases at
once, and a `left` or `right` side: the selected base moves to the preset and the other base lowers its feet
for 30 seconds. Every base is checked before anything starts, and Stop ends the
sequence. See the [Personal Comfort guide](beds/personal-comfort.md).

The same action runs on Instant Comfort bases. Instant Comfort Malouf and Reverie
V2 bases take `goto_preset` and `save_preset` for memories 1 and 2; Reverie V1
bases and air units have no bed memory.

## Power Bob Base

<a id="bobpowerbase"></a>
**`bobpowerbase`**: Manages repeating alarms and the Ultra light controls when the bed reports light capability. Set the clock with Set bed clock.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. Only the options your product has can run. One of `repeat` (Save repeating alarm), `delete` (Delete alarm), `alarms` (Read alarms), `light_color` (Set light color), `light_duration` (Set light duration) or `light_off` (Turn light off). |
| `action` | Alarm preset | For Save repeating alarm: the position the bed moves to when the alarm goes off. One of `anti_snore` (Anti-snore), `zero_gravity`, `tv`, `memory_1` or `memory_2`. |
| `datetime` | Alarm date and time | For Save repeating alarm: when it goes off, with a time zone. Only the hour and minute count. |
| `alarm_id` | Alarm slot | Alarm number, 1 to 7. Leave unset when adding a repeating alarm to use the first free number. Set it when the bed's alarm list may be incomplete. Delete needs it. |
| `confirmed` | Confirm deletion | Set to `true` to delete the selected alarm. |
| `weekdays` | Repeat weekdays | For a repeating alarm: the days it repeats, 0 Monday to 6 Sunday. Leave empty for once. Any of `0` (Monday), `1` (Tuesday), `2` (Wednesday), `3` (Thursday), `4` (Friday), `5` (Saturday) or `6` (Sunday). |
| `enabled` | Enabled | For Save repeating alarm: whether the alarm is on. Default on. |
| `seconds` | Light duration | For Set light duration: whole minutes from 0 to 15, given in seconds. 0 keeps the light on. |
| `rgb_color` | Light color | For Set light color: the color of the Ultra light. |

### Power Bob Base configuration

`adjustable_bed.bobpowerbase` manages repeating alarms on all four models.
A split-head bed with one Bluetooth receiver shares its settings and alarm slots
across both sides. Each action runs once on that receiver.
Set the clock with [`sync_clock`](#sync_clock). The alarm
positions are `anti_snore`, `zero_gravity`, `tv`, `memory_1` and `memory_2`; a
new alarm takes a `datetime` with a time zone. Days run from 0 Monday to 6
Sunday, an empty list means once, and `enabled` turns the alarm on or off. Give
`alarm_id` when the bed's alarm list may be incomplete. The light duration is
whole minutes from 0 to 15, given in seconds, with 0 for always on. Ultra and
Ultra SH provide color, duration and Off after a fresh light capability reply.
Off uses the default left address of each receiver. Elite and Elite SH have a
separate bed-light button that follows the selected side.

The bed's buttons move it, recall and save positions. Held movement uses
`hold_control` with the bed's `goodvibe_` control names. To program a position, send
[`press_confirmed`](#press_confirmed) to its Save button or use a fixed-duration preset
hold of at least three seconds with `confirmed: true`.
SH products have left
and right controls. Holding both sides with a renewable hold needs a combined
bed that moves both sides at once. See [Power Bob Base](beds/richmat.md#power-bob-base).

## PowersBedding
The standard movement, memory programming, `sync_clock` and `set_alarm` actions
apply. Alarms support weekdays, the next occurrence, memory A/B or massage.
Only the P1 route accepts massage alongside a memory wake action. Use the
shared massage timer select on P1; P2/P3 expose timer-cycle buttons.
[Protocol and controls](beds/keeson.md#powersbedding).

## Reverie

<a id="reverie_pairlink_alarm_comfort"></a>
**`reverie_pairlink_alarm_comfort`**: Sets every comfort value the Pairlink alarm uses, including the ones that stay the same.

| Field | Name | Meaning |
|-------|------|---------|
| `comfort` | Comfort values | All seven Pairlink comfort values. Every selected bed is checked before any changes. |

<a id="reverie_run_routine"></a>
**`reverie_run_routine`**: Run a routine of comfort steps on the selected Reverie bed. It replaces any routine the bed is running.

| Field | Name | Meaning |
|-------|------|---------|
| `steps` | Steps | The comfort settings to apply, in order, each with a duration in minutes. Pairlink beds skip settings you leave out and use at least one minute per step; other Reverie beds need a duration for every step. Use an automation to choose when the routine starts. |

<a id="reverie_set_comfort"></a>
**`reverie_set_comfort`**: Sends one comfort setting, with its head, foot, lumbar, massage, timer and mode values, to each selected Reverie bed.

| Field | Name | Meaning |
|-------|------|---------|
| `comfort` | Comfort values | Head, foot, lumbar, massage, timer and mode values. Each selected bed is checked before any changes. |

### Reverie comfort actions


`reverie_set_comfort` takes a `comfort` object with optional `head_position`,
`foot_position`, `lumbar_position`, `head_massage`, `foot_massage`, `timer_byte`
and `mode`. Each bed checks the values it supports before any bed changes. A
bed with the Nightstand receiver needs all five position and massage values.
A bed with the older receiver applies the changed values once its position
readings settle. Purple Powerbase and Skye Nightstand need a value for every motor and massage
zone the base has. Pairlink beds send only the values that changed. `timer_byte`
is the app's timer setting, 0 to 255, not a number of minutes.

`reverie_run_routine` takes `steps` in order, each with a whole number of
`duration_minutes` and an optional `comfort` object, and replaces the bed's
running routine. Use automations to choose when it starts. Pairlink beds skip
settings you leave out and use at least one minute per step; other Reverie beds
need a duration for every step. The `side` field picks the side of a combined
bed as usual.

Stop ends the routine as well as the movement. On a combined bed with two
receivers, routines and the older receiver's comfort settings need the bed to
stay connected to both receivers at once.

Use automations to run `reverie_set_comfort`, `reverie_run_routine`,
`goto_preset` and `save_preset` at set times. The app's phone alarms are not
part of the integration.

## Richmat (classic apps)

<a id="richmat_classic"></a>
**`richmat_classic`**: Sets the alarm, light, aroma and massage timer of an Avocado Eco Base, CoasterSleep, Forty Winks, Milemont or Superior bed, or moves its desk. Maxprime uses `query`, `rgb` and `aroma`. Settings depend on receiver replies.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. One of `query` (Read current settings), `alarm` (One-time alarm), `cancel_alarm`, `rgb` (Light color), `lamp_slider` (Light timer), `lamp_save` (Light timer, unconverted minutes), `lamp_timeout`, `aroma`, `massage_timer`, `massage_popup` (Massage menu), `desk_target` (Desk target height), `desk_unit` (Desk height unit), `desk_recall` or `desk_reset`. |
| `action` | Alarm action | For One-time alarm: what the alarm does, a name such as node_1. The Richmat guide lists the names for the common layouts; for other layouts, the bed's diagnostics do. |
| `time` | Alarm time | For One-time alarm: the time it goes off, at its next occurrence, in whole minutes. |
| `minutes` | Light timer minutes | For Light timer: minutes until the light turns off, 0 to 15; 0 keeps it on. The unconverted choice sends the number the way the app's Save button does, without turning it into seconds. |
| `seconds` | Lamp seconds | For Lamp timeout: seconds, 0 to 300. For SVEN & SON, zero selects automatic mode. |
| `rgb_color` | Light color | For Light color: the color. |
| `aroma_times` | Aroma times | For Aroma: three numbers, 1 to 60 minutes, 1 to 60 minutes and 1 to 12 hours. |
| `progress` | Massage timer slider | For Massage timer: slider position, 0 to 5. Only models with the massage timer slider accept it. |
| `height` | Desk target | For Desk target height: the height, within the range the desk reports. |
| `unit` | Desk unit | For Desk height unit: centimeters or inches. One of `cm` (Centimeters) or `inches`. |
| `slot` | Desk button | For Desk recall: desk button, 1 to 4. |
| `popup` | Massage popup choice | For Massage menu: a 15, 30 or 45 minute timer, or turn massage on or off. One of `15` (15 minutes), `30` (30 minutes), `45` (45 minutes) or `toggle` (Turn on or off). |
| `duration_ms` | Desk button duration | For Desk recall: how long to hold the desk button, 1 to 60000 milliseconds. Default 1000. |

### Classic Richmat app settings


`adjustable_bed.richmat_classic` works with the Avocado Eco Base, CoasterSleep,
Forty Winks, Milemont and Superior apps.

| Operation | Fields | What it does |
|---|---|---|
| `alarm` | `action`, `time` | Sets one [alarm action](beds/richmat.md#classic-alarm-actions), such as `node_1`, for a time in whole minutes |
| `cancel_alarm` | None | Cancels the bed's alarm |
| `lamp_slider` / `lamp_save` | `minutes`, 0 to 15 | Changes the lamp timer, as moving or saving the app's slider does |
| `massage_popup` | `popup`: `15`, `30`, `45` or `toggle` | Picks a choice from the layout's massage timer menu |
| `massage_timer` | `progress`: 0 to 5 | Sets the massage timer slider, on models that have it |
| `desk_target` | `height` | Moves the desk to a height within the range it reports |
| `desk_unit` | `unit`: `cm` or `inches` | Sets the desk's height unit |
| `desk_recall` | `slot`: 1 to 4, optional `duration_ms`: 1 to 60000 | Holds a desk button; button 4 is reset |
| `desk_reset` | None | Confirms a new desk error once; the last error stays visible |

Alarm, light and aroma options need the bed to report them first. The alarm goes
off at the next occurrence of the time; the current minute means tomorrow. It
does not repeat. Desk operations work only with a desk set up as one. Wi-Fi and
cloud settings are not available. See the
[classic Richmat guide](beds/richmat.md#classic-richmat-apps).

[Dreamlab Control](beds/richmat.md#dreamlab-control) also uses this action for
receiver-wide settings. Select `query` to check for accessories, `rgb` with
`rgb_color` on a receiver that reports LED support, or `aroma` with
`aroma_times` on a receiver that reports aroma support. Pass two durations
(1 to 60 minutes each) and the mode 3 pause (1 to 12 hours) in order. Use
[Set alarm](#set_alarm) for its alarm and the native entities for the light
timeout and layout-dependent massage timers.


[AxisDrive Bed Control](beds/richmat.md#axisdrive-bed-control) accepts `query`,
`rgb`, `lamp_timeout` and `aroma`. Run `query` before `rgb` or `lamp_timeout`;
`aroma` asks the receiver for its aroma accessory itself and saves nothing on a
receiver that does not report one.

TSS Remote uses `richmat_classic` only for `query` and `rgb`, with lighting writes gated by the receiver's current capability reply. RGB reconnects idle receivers and checks every selected connection before the first color write. Use the shared light and timer entities and `set_alarm` for its other settings. See [TSS Remote](beds/richmat.md#tss-remote).

[SVEN & SON 2.0.1](beds/richmat.md#sven--son-201) accepts `query`, `rgb`,
`lamp_timeout` and `aroma`. The bed must confirm each accessory before its
settings can be written. Use [Set alarm](#set_alarm) to schedule or cancel the
bed's countdown alarm. The selected handset determines the wake actions and
massage zones it accepts.

## Richmat app

<a id="richmat_app"></a>
**`richmat_app`**: Sets the light, alarm, heated blanket, sleep sensing and other options of a Richmat app bed. Only the options your product has can run. Read a setting first before changing it.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to set or read. Sleep options run on the separate sleep sensor; all other options run on the bed. One of `detection` (Bed detection), `toggle_alarm` (Turn alarm on or off), `query` (Read current settings), `single_alarm` (One-time alarm), `cancel_alarm`, `repeat_alarm` (Repeating alarm), `delete_alarm`, `light_timer`, `light_rgb` (Light color), `strip_rgb` (Light strip color), `strip_timer` (Light strip timer), `strip_groove` (Light strip rhythm), `strip_color_mode` (Light strip color mode), `strip_breathe` (Light strip breathing), `strip_power` (Light strip on or off), `therapy_light`, `therapy_sound`, `therapy_timer`, `music_source`, `white_noise`, `snore` (Anti-snore), `get_off_bed` (Out-of-bed alert), `snore_intervention` (Anti-snore response), `blanket_power` (Heated blanket on or off), `blanket_mode` (Heated blanket mode), `blanket_temperature` (Heated blanket temperature), `blanket_delay` (Heated blanket delay), `blanket_mite` (Heated blanket mite mode), `blanket_settings` (Heated blanket settings), `blanket_sleep` (Heated blanket sleep mode), `usb` (USB power), `demo` (Run a demo), `sleep_time` (Read sleep sensor clock), `sleep_part` (Sleep data by period), `sleep_realtime` (Live sleep data), `sleep_report`, `sleep_snore` (Snore data), `sleep_sensitivity` (Sleep sensor sensitivity), `sleep_init` (Start sleep sensing), `sleep_cancel` (Stop sleep sensing) or `sleep_poll` (Read sleep data). |
| `value` | Value | Number for the selected option: light or light strip timer in seconds (0 to 900), therapy timer (30, 60 or 480), heated blanket delay (1 to 12), anti-snore response (0 to 255), music source (3), sleep data by period (0 reads it, 11 off, 12 automatic, 13 on), or snore data (0 reads it, any other number sets it). Default 0. |
| `mode` | Mode | Choice for the selected option: heated blanket mode (1 cool, 2 warm), therapy light, therapy sound or white noise (0 off, 1 to 3), light strip rhythm (1 to 4), light strip color mode (2, 3 or 5), or music source (1). Default 0. |
| `enabled` | Enabled | Turns the selected option on or off: a repeating alarm or Turn alarm on or off, light strip, anti-snore, out-of-bed alert, heated blanket, mite mode, delay, bed detection, reading sleep data, or snore data when its Value is not 0. To stop a one-time alarm, use Cancel alarm. Default on. |
| `rgb_color` | Light color | Color for Light color and Light strip color. A bed without warm and cold lighting accepts only the colors of its own palette. |
| `opacity` | Brightness | Brightness of Light color, 10 to 100 percent. Default 100. |
| `zone` | Blanket zone | Heated blanket zone: A, B or both. A sleep schedule takes A or B. Default A. One of `1` (A), `2` (B) or `3` (Both). |
| `temperature` | Temperature | Heated blanket temperature in °C: 16 to 25 in cool mode, 25 to 55 in warm mode. Default 25. |
| `flags` | Blanket settings | Heated blanket settings: six on or off values, all required. The bed's status shows the current six. |
| `sleep` | Blanket sleep schedule | Heated blanket sleep schedule for zone A or B, with enabled, mode (1 cool, 2 warm), start_hour, start_minute, end_hour and end_minute (5 to under 16 hours apart), days (0 Monday to 6 Sunday), after_mode (1 keeps the blanket on, 0 turns it off after the delay), delay (1 to 60), four temperatures (16 to 25 cool, 25 to 40 warm) and automatic. |
| `weekdays` | Weekdays | Days for a repeating alarm: 0 Monday to 6 Sunday, or 7 for once. |
| `steps` | Demo steps | Steps of a demo, run in order. Each step has an action (a control name from the Richmat guide), sustain (hold it), seconds (0 to 60) and a delay before the next step (0 to 600 seconds). Leave empty to repeat the last demo you ran. |
| `action` | Alarm action | What a one-time or repeating alarm does: one of your product's alarm actions from the Richmat guide. |
| `query` | Setting to read | For Read current settings: alarms, snore, blanket, blanket_power, blanket_settings, sleep_name, blanket_sleep_a or blanket_sleep_b. Default alarms. |
| `datetime` | Alarm time or report date | Time of a one-time or repeating alarm (only the hour and minute count), or the date of a sleep report. |
| `alarm_id` | Alarm number | Repeating alarm number, 1 to 7. Turning an alarm on or off needs a number the bed has reported. Default 1. |
| `cycle` | Repeat demo | Repeat the demo until you stop it. A repeating demo needs a delay or a bed action. |
| `part` | Sleep report part | Part of the sleep report to read: 11, 12 or 13. Default 12. |
| `report_type` | Report type | Sleep report length: 1 for a day, 2 for a month. Default 1. |

<a id="richmat_mh_aroma"></a>
**`richmat_mh_aroma`**: Sets the three aroma timing sliders of a Richmat app bed.

| Field | Name | Meaning |
|-------|------|---------|
| `mode2_startup_minutes` | Mode 2 startup | Minutes, 1 to 60. |
| `mode3_startup_minutes` | Mode 3 startup | Minutes, 1 to 60. |
| `mode3_pause_hours` | Mode 3 pause | Hours, 1 to 12. |

<a id="richmat_mh_light_color"></a>
**`richmat_mh_light_color`**: Sets the color of the light, or of the button lights, on a Richmat app bed.

| Field | Name | Meaning |
|-------|------|---------|
| `rgb_color` | Color | Red, green and blue, 0 to 255. |

<a id="wsilver_countdown_alarm"></a>
**`wsilver_countdown_alarm`** sets or clears the countdown on a W.Silver AMRN
bed after it reports support. The weekly alarm on the same receiver uses
[`set_alarm`](#set_alarm).

A STOP on any selected bed cancels the pending countdown settings before the
first Bluetooth write.

| Field | Meaning |
|-------|---------|
| `device_id` | One or more AMRN beds. |
| `slot` | Slot 1, 2 or 3 recalls memory position 1, 2 or 3. |
| `time` | Local wake time to the minute. Omit it to clear the slot. |
| `side` | Which side of a combined bed to use. |

### Maxprime settings

Use `richmat_classic` with `operation: query` to refresh the alarm, light and
aroma options. Once the bed has reported support on the current connection,
`operation: rgb` takes `rgb_color: [red, green, blue]` and `operation: aroma`
takes `aroma_times: [mode_2_minutes, mode_3_minutes, pause_hours]`.
Run times accept 1–60 minutes and the pause accepts 1–12 hours. For a combined
bed with sequential connections, target each side in a separate settings call,
including when another selected bed uses Maxprime.
Use the **Light duration** number for 0–300 seconds, with 0 for keep-on. Use
[`set_alarm`](#set_alarm) for the bed's one-time countdown alarm.
See the [Maxprime guide](beds/richmat.md#maxprime).

### Richmat app aroma, light and alarms

Bed and vibrating-mattress alarms use [`set_alarm`](#set_alarm); the bed counts
down to the alarm time, and the mattress alarm runs once or every day.
`richmat_mh_aroma` sends the aroma page's three timing settings, and
`richmat_mh_light_color` sets the color of supported under-bed or button lights.

For either action, a call that includes a W.Silver bed checks every selected
receiver on its current Bluetooth connection before writing the settings. On
a combined bed that connects to one side at a time, call the action separately
for each side.

For W.Silver **ESRN**, use `set_alarm` with `wake_action: alarm_mode`, a time,
and `confirm_custom_position: true`. Use `enabled: false` on its own to clear
the alarm. The receiver's behavior at alarm time is undocumented.

### Richmat 4.2.0 configuration


`adjustable_bed.richmat_app` sets the light, alarms, heated blanket, bed
detection, anti-snore and out-of-bed alert, USB power and demos your product
has; Stop ends a demo. The sleep options act on a separate Richmat sleep
sensor, added as its own device. See the [Richmat guide](beds/richmat.md#richmat-420).

## Rize

<a id="rize_program_preset"></a>
**`rize_program_preset`**: Store the current position as a default preset on one physical Rize bed. Select one side of a combined bed and explicitly confirm.

| Field | Name | Meaning |
|-------|------|---------|
| `preset` | Preset | The preset that stores where the bed is now. Only presets your product can save are accepted. One of `zero_g` (Zero gravity), `anti_snore` (Anti-snore), `book` or `leisure`. |
| `confirm` | Confirm programming | Required: confirms that the preset is overwritten. |

### Rize Beds default-preset programming


`adjustable_bed.rize_program_preset` saves where the bed is now as one of its
default presets (`zero_g`, `anti_snore`, `book` or `leisure`), with `confirm:
true`. It works on one bed at a time, on Rize products that can save presets;
`book` (reading) needs a product with a reading button, as the
[Rize guide](beds/kaidi.md#rize-beds) lists. For a combined bed, select one
side's device or give `side: left` or `side: right`; Both is refused.

## RMBed and RMSmart Bed

Choose the [RMBed or RMSmart Bed profile](beds/richmat.md#rmbed-and-rmsmart-bed)
for one receiver.

- `set_alarm` sets the bed's alarm. The one-shot alarm takes a time and a wake
  action, a massage, or both where the bed has that combination. The weekly
  layouts take a wake action and weekdays: give a slot from 1 to 7 to change an
  alarm the bed has reported, or leave it out for the first free number. A new
  weekly alarm needs `confirm_slot_overwrite: true`, because a missing reply can
  hide a used slot. 7IRM and AMRN on a version 1 bed take slot 1 to 3 and
  recall the memory with that number, so leave the wake action out there.
- With a mattress that reports itself, `set_alarm` with `mattress_side` sets the
  mattress alarm: intensity 1 to 3, once or on all seven days. The waist
  mattress takes left, right or both, RMBed's air mattress left or right.
- `sync_clock` sets the clock of the weekly and slot alarms. Home Assistant also
  sets it when it connects.
- `richmat_mh_light_color` sets the light's colour and `richmat_mh_aroma` the
  aroma times, when the bed reports them.
- `richmat_mh_control` presses a control by its name, asks the bed for a status,
  or picks the side or mode with `action: app_mode`. Saving and resetting need
  their own button, which asks for confirmation.

## RMControl

<a id="rmcontrol_alarm_list"></a>
**`rmcontrol_alarm_list`** reads the bed's repeat alarms, enables or disables a
reported alarm, or deletes every alarm in a slot. Enable the **Repeat alarms**
diagnostic sensor to see the slot, occurrence, local time, weekdays and enabled
state of each reported row. Home Assistant rereads the list after a change. If
the receiver sends no readable list, the sensor shows an unknown state.

| Field | Meaning |
|-------|---------|
| `operation` | `query`, `toggle`, or `delete`. |
| `slot` | The reported slot from 1 to 7, required for `toggle` and `delete`. |
| `occurrence` | For `toggle`, the row number within the slot, starting at 1. Required if several alarms share the slot. Leave it out for `delete`. |
| `enabled` | The new state for `toggle`. |
| `confirm` | Set to `true` to delete all alarms in the selected slot. |

Read the list before choosing an alarm to change. If the list changes while
the action waits, read it again before retrying. Toggling requires the selected
row to have a distinct command. If several rows share a slot, use confirmed
slot deletion to clear that slot before assigning a new alarm to it.

Use the shared [Set alarm](#set_alarm) action for the alarm's time and wake
action. Leave weekdays empty for a one-time alarm on RMControl 21.4.1.
Omit `slot` and set `confirm_slot_overwrite` to `true` to query the receiver
and use the first slot absent from its replies. A call targeting multiple
receivers needs a readable list from each before saving. Provide a slot if a
receiver doesn't return a readable list. The receiver can leave a used slot
out of its replies. On a paired setup that connects to one receiver at a time,
choose one side when toggling an alarm or deleting a slot.

<a id="rmcontrol_anti_snore"></a>
**`rmcontrol_anti_snore`**: Turns anti-snore on or off, or sets how it responds to snoring.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | Turn anti-snore on or off, change how it responds, or read its current settings. One of `switch` (Turn on or off), `configure` (Settings) or `query` (Read current settings). |
| `enabled` | Enabled | Required for Turn on or off: turn anti-snore on or off. |
| `mode` | Response type | Required for Settings: respond with a number of nudges, or for a duration. One of `count` (Number of nudges) or `time` (Duration). |
| `value` | Nudges or duration | Required for Settings: how many nudges, or how long, depending on the response type, 0 to 255. |

RMControl 21.4.1 and [SleepMor and Longlife](beds/richmat.md#richmat-remote-apps-family)
beds allow 1 to 30 nudges or 5 to 30 minutes in steps of 5.

## RMT-Relax

<a id="rmt_relax_password"></a>
**`rmt_relax_password`**: Enter or change the password of an RMT-Relax storage bed (model 16). The action fails when the bed refuses the password or does not answer.

| Field | Name | Meaning |
|-------|------|---------|
| `password` | Password | Six digits. Leave it empty for a bed without a password. |
| `change` | Change password | Save this as the bed's new password. Do this within five minutes after turning on the bed's power. |
| `password_confirmation` | Confirm new password | The same password again, needed when you change it. |

## Ronco Motion
Use `adjustable_bed.set_alarm` with a Ronco Motion `device_id` and optional paired
`side`. Set `enabled: true`, `time: "07:15:00"`, and `wake_action: zero_g`,
`anti_snore` or `memory_1`. Equal local times schedule tomorrow. Set
`enabled: false` to delete the once alarm. The last alarm result records a
received acknowledgement. See [Ronco Motion](beds/richmat.md#ronco-motion).

## Serta Motion Signature

<a id="serta_wake_up"></a>
**`serta_wake_up`** runs a wake-up sequence now, on a Serta Motion Signature
or America's Sleep Specialists bed. Use a Home Assistant automation to choose
the start time. Target one bed by `device_id` and optionally choose `side`. To
run on both King receivers together, use a combined bed that can keep both
connections open.

| Optional field | What it does |
|---|---|
| `head_massage`, `foot_massage` | Set each selected massage level from 1 to 10, head first. |
| `head_target`, `foot_target` | Move to each selected target from 0 to 100 on the app's scale. Zero is a movement request. |
| `auto_off_seconds` | Wait 0 to 1439 seconds after the last selected step, then flatten and stop massage. Omit to leave the bed as it is. |

Leave a field out to skip that step. Auto-off alone does nothing.
The first lift follows massage by two seconds. If both lifts are selected,
the foot follows the back by 30 seconds. A new combined wake-up cancels
the previous sequence, including its pending auto-off, before checking both
connections for the next lift or massage. Stop cancels the remaining steps.
Stopping one King side leaves the other running.
If either receiver disconnects during a wait, the combined action cancels
the remaining steps on both halves.

```yaml
action: adjustable_bed.serta_wake_up
data:
  device_id: your_bed_device_id
  head_massage: 5
  head_target: 25
  foot_target: 10
  auto_off_seconds: 300
```

See [Serta Motion Signature](beds/reverie.md#serta-motion-signature) for setup
and individual controls.

## SHUS

### `shus_set_inflation`

Set automatic inflation on one [SHUS receiver](beds/shus.md). Set `enabled` to
`true` with `hour` (0–23), `minute` (0–59), and one or more `weekdays` from
`monday` to `sunday`. To disable, set `enabled` to `false` and supply both time
fields or omit both to keep the time reported by this connection.

### `shus_run_firmness_gauge`

Run the [SHUS firmness gauge](beds/shus.md#shus-comfort) on a receiver with the
ONE layout. Select `mattress_side` (`left` or `right`), optional paired `side`,
the final `level` from 30 to 85 in steps of 5, and `confirmed: true`. The opposite side keeps its reported setpoint
through each step. The receiver's feedback controls progression.

### `shus_cancel_firmness_gauge`

Cancel the remaining steps of the running gauge on the selected SHUS receiver.

## Sinca Comfort Bed

Use [`goto_preset`](#movement-and-memory) for either memory and [`save_preset`](#movement-and-memory)
to run the app's long memory press. Use [`sync_clock`](#sync_clock) to set bed time.
Alarm queries and disable use the action below. See the [bed guide](beds/mline.md#sinca-comfort-bed).

<a id="sinca_comfort_command"></a>
**`sinca_comfort_command`** refreshes settings, reads or disables the wake alarm,
adjusts automatic anti-snore, or handles a local history transfer.

| Field | Name | Description |
|---|---|---|
| `device_id` | Devices | Select one or more Sinca Comfort Bed devices. Choose one physical receiver for history. |
| `side` | Side | Select the left or right side of a combined bed. |
| `action` | Action | Choose `refresh_settings`, `refresh_alarm`, `disable_alarm`, `anti_snore`, `demo_anti_snore`, or `consume_history`. |
| `enabled` | Enable anti-snore | Turn automatic anti-snore on or off. Defaults to on. |
| `position` | Adjustment | Choose `head` or `elevation`. Defaults to `head`. |
| `level` | Level | Choose `low`, `medium`, or `high` for automatic anti-snore. Defaults to `low`. |
| `all_records` | All records | Request all stored history. The default asks for new records. |
| `confirmed` | Confirm action | Required (`true`) to run `demo_anti_snore` or to let the bed mark report-length history as received in `consume_history`. Home Assistant does not save a sleep report. Defaults to false. |

Anti-snore settings and demonstrations require the Sleep receiver. A demonstration
only uses the selected adjustment and requires `confirmed: true`. Disable writes the alarm-off frame and then
queries the resulting alarm state.

History runs on one current connection. An aligned transfer with no report-length
groups is acknowledged automatically. To also acknowledge a report-length
group, run the action with `confirmed: true`. The optional response gives
`acknowledged` and the number of distinct admitted `records`. A transfer with
no aligned data returns zero records and leaves the bed's history unchanged.

## Skye Nightstand

Target one [Skye Nightstand](beds/reverie.md#skye-nightstand) bed by
`device_id` and optionally choose `side`. Each comfort setting needs
`head_position` and `foot_position` in percent and `head_massage` and
`foot_massage` from 0 to 10. Include `lumbar_position` from 0 to 100 for a
third motor, including pillow and dual tilt. Leave out `mode` and `timer_byte`.
Each step of `reverie_run_routine` needs a setting and at least one minute.

<a id="skye_wake_up"></a>
**`skye_wake_up`** starts the older 108 receiver's wake-up sequence now.
Pass one `comfort` setting. Home Assistant checks the positions again after
the estimated travel time plus two seconds, then reapplies the setting.
Use an automation for the start time or to run a routine at wake-up.

<a id="skye_reload_alarms"></a>
**`skye_reload_alarms`** programs the newer 108 or 110 receiver. Confirm with
`confirmed: true`. **On 110 this clears every stored alarm first**, even if
the list is empty or all entries are skipped. To set just one alarm use
[`set_alarm`](#set_alarm).

Each entry in `alarms` has a local `time`, a list of `weekdays`, an optional
`enabled` flag (default true) and a list of `comforts`. Home Assistant checks
today, or tomorrow if the time has passed. It skips disabled entries and
days outside the list. Run the automation again to load later days.

An empty comfort list takes an index without programming movement. All settings
in one entry use the same time and index. On 110 the first accepted entry
uses receiver slot 12. Firmware 1.0 waits two seconds per preceding accepted
entry and keeps the original interval. The receiver's capacity is unknown.
Newer 108 has no index or clear command.

```yaml
action: adjustable_bed.skye_reload_alarms
data:
  device_id: your_bed_device_id
  confirmed: true
  alarms:
    - time: "07:00:00"
      weekdays: [monday, tuesday, wednesday, thursday, friday]
      comforts:
        - head_position: 25
          foot_position: 10
          lumbar_position: 4
          head_massage: 5
          foot_massage: 3
```

## Sleep Assist Pro

The alarm, anti-snore, recording and calibration controls target P3 beds in the
[Sleep Assist Pro profile](beds/sleep-assist-pro.md).
Use [Set alarm](#set_alarm) for alarm slots 1–5. **Schedule flat position** uses
slot 6 for delays in 20-minute steps through 120 minutes. Use 0 to cancel the timer.
The action is `sleep_assist_pro_timed_flat`.

- `sleep_assist_pro_anti_snore_hours` takes 0–23 for each end of the local-time
  window. Use -1 for the unset value.
- `sleep_assist_pro_anti_snore_parameters` takes a sensitivity (0 off, 1 high,
  2 medium, 3 low) and the trigger intensity, sample count, sampling period and
  movement settings for your bed.
- `sleep_assist_pro_motion_parameters` takes the bed model's lift and lowering
  time and speed values and requires confirmation. It uses Nordic 0001 on
  P1, P2 and P3.
- `sleep_assist_pro_model_motion_parameters` applies the selected model's four
  movement values to one receiver on the same routes. Both motion actions
  accept `enable_recording: true` to send the setup recording-on command
  900 ms after the movement write.
- `sleep_assist_pro_set_sleep_recording` takes `enabled: true` to enable both
  sides or `enabled: false` with `confirmed: true` to turn recording off.
  **Refresh sleep recording** reads the receiver's current mode.
- `sleep_assist_pro_apply_sleep_gain` takes the app's two-digit hexadecimal
  `gain` and `confirmed: true`. It applies to both gain fields. Use the gain
  supplied for this specific bed and mattress profile.
- `sleep_assist_pro_apply_bed_leave` takes both `queen` and `king` groups of 16
  hexadecimal digits from the same receiver and `confirmed: true`. This action
  needs a Bluetooth connection that can send one 38-byte write. Both calibration
  actions wait briefly for a configuration report on the active connection.

## Sleep Number

<a id="sleep_number_command"></a>
**`sleep_number_command`**: Runs a Sleep Number control or reading. Readings return their results. See the actions guide for each command's options.

| Field | Name | Meaning |
|-------|------|---------|
| `command` | Command | Only commands supported by the selected bed can run. One of `bind_foundation` (Pair base), `cancel_current_diagnostic_run` (Cancel bed diagnostics), `cancel_target_preset`, `create_temperature_program`, `delete_temperature_program`, `firmness_favorite`, `firmness_favorites`, `foot_warming`, `foot_warming_status`, `foundation_status`, `get_active_temperature_programs`, `get_actuator_movement_status`, `get_actuator_position`, `get_bed_configuration`, `get_central_devices_metadata` (Read paired devices), `get_current_preset`, `get_favorite_sleep_number`, `get_footwarming_presence`, `get_footwarming_settings`, `get_fuzion_remote_mac_addresses` (Read paired remotes), `get_manifest_name` (Read software manifest), `get_responsive_air_enabled_status`, `get_simple_diagnostic_run_results` (Read bed diagnostic results), `get_sleep_number_controls` (Read Sleep Number settings), `get_sleepiq_privacy_state`, `get_system_configuration` (Read bed features), `get_system_settings_applied_status` (Read installation status), `get_target_preset_with_timer`, `get_temperature_program_info`, `get_temperature_program_settings`, `get_temperature_programs`, `get_underbed_light_auto_mode_status`, `get_underbed_light_settings`, `gets_actuator_homing_state` (Read calibration status), `halt_all_actuators`, `head_tilt`, `interrupt_sleep_number_adjustment`, `kid_outlet`, `kid_outlet_status`, `light_intensity`, `massage`, `massage_status`, `mcr_status` (Read bed status), `migrate_routines_to_temperature_programs` (Convert temperature schedules), `outlet`, `outlet_status`, `pinch_status` (Read obstruction status), `position`, `preset_reset`, `preset_save`, `preset_timer`, `reset_articulation_presets` (Reset saved positions), `responsive_air`, `responsive_air_status`, `routine_migration_status` (Read schedule conversion status), `run_diagnostics` (Run bed diagnostics), `sense_and_do`, `sense_and_do_status`, `set_actuator_target_position`, `set_actuator_target_position_with_timer`, `set_articulation_preset_settings`, `set_bed_presence`, `set_favorite_sleep_number`, `set_footwarming_settings`, `set_responsive_air_enabled_status`, `set_sleepiq_privacy_state`, `set_target_preset_with_timer`, `set_target_preset_without_timer`, `set_temperature_program`, `set_underbed_light_auto_mode`, `set_underbed_light_settings`, `software_versions` (Read software versions), `start_sleep_number_adjustment`, `stop`, `underbed_auto`, `underbed_auto_status` or `underbed_intensity` (Set under-bed light brightness). |
| `parameters` | Parameters | The command's own options, as listed in the Sleep Number guide. Unknown options and values are refused, and a side given here must match the selected side. |

See the [Sleep Number command guide](beds/sleep-number-services.md) for the
supported commands and parameter values. Use **Set bed clock**
([`sync_clock`](#sync_clock)) for the clock, and the diagnostic **Calibrate bed
position** and **Restart bed** buttons for homing and restarting.

## SleepEvolution and other older Richmat apps

<a id="richmat_legacy"></a>
**`richmat_legacy`**: Run a control of the SleepEvolution, W.Silver Products (older), ZERO G, MLILY 3.3.5 or RMControl 5 app, as a press or a save.

| Field | Name | Meaning |
|-------|------|---------|
| `control` | Control | Name of a control on your bed's remote, as listed in the Richmat guide. |
| `operation` | Operation | Press holds the control for the requested duration. Some controls save when held long enough. Save runs only the save step. One of `gesture` (Press) or `program` (Save). |
| `duration_ms` | Press length | Milliseconds, 1 to 60000. Applies to a press only. |
| `confirmed` | Confirm save | Set to true for ZERO G, MLILY 3.3.5, RMControl 5 and W.Silver Products 3.5.6 when the control can overwrite a position, and for every app's Factory reset. |

### Controls of the older Richmat apps

`adjustable_bed.richmat_legacy` runs a `control` of your bed's remote. The
control names depend on the app and the start of the bed's Bluetooth name, as
the guides for [SleepEvolution and W.Silver Products 3.x](beds/richmat.md#sleepevolution--wsilver-products-3x), [ZERO G](beds/richmat.md#zero-g-remfit), [MLILY 3.3.5](beds/richmat.md#mlily-335) and [RMControl 5](beds/richmat.md#rmcontrol-5) list.

| Field | What it does |
|---|---|
| `operation: gesture` (default) | Presses the control as the app's button does. Presets that use a hold counter can save after a long press. ZERO G V1 uses a separate Save operation. |
| `duration_ms` | How long the press lasts, 1 to 60000 ms, default 1000 |
| `operation: program` | Only for a control that can save. Saves, then releases; `duration_ms` is not used |
| `confirmed` | Set to true for ZERO G, MLILY 3.3.5, RMControl 5 and W.Silver Products 3.5.6 saves, including Set position and gestures long enough to save, and for Factory reset in every app. Short recalls leave this off. |

On ZERO G, MLILY 3.3.5, RMControl 5 and the layouts of W.Silver Products 3.5.6 (GV
3.5.6, A6, T1, U3, U5 and X1), use a confirmed save button or `richmat_legacy` with
`confirmed: true` to save a position. There, [`hold_control`](#hold_control) rejects
a hold that could save. On SleepEvolution and the other W.Silver Products layouts it
does not: holding a preset or memory for a few seconds can overwrite its position, as
on the remote. Keep recalls short there.

For example, this recalls the displayed M1 control on the **A1** profile:

```yaml
action: adjustable_bed.richmat_legacy
data:
  device_id: YOUR_BED_DEVICE_ID
  control: h26_lounge
  operation: gesture
  duration_ms: 100
```

For that same A1 control, `operation: program` saves M1. Control names and
memory numbers differ by profile, so the general memory actions are not
available. `hold_control` keeps the same difference between recall and save.
Renewable holds work only for movement, not for saving, timers or massage.

A bed whose two sides share one receiver cannot be controlled by side, and a
combined bed that connects to one side at a time cannot hold both sides at
once. Not yet confirmed on a real bed.

## SleepFunction

<a id="sleepfunction_settings"></a>
**`sleepfunction_settings`**: Sets the head fan, foot fan or aroma of a SleepFunction bed. The app sends no foot fan time, so the bed keeps its own.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Setting | What to set. One of `head_fan`, `foot_fan` or `aroma`. |
| `hours` | Fan duration | Required for Head fan and Foot fan: hours, 0 to 6. |
| `speed` | Fan speed | Required for Head fan and Foot fan: speed in percent, 0 to 100 in steps of 20. |
| `mode_2_minutes` | Aroma mode 2 duration | Required for Aroma: minutes, 1 to 60. |
| `mode_3_minutes` | Aroma mode 3 duration | Required for Aroma: minutes, 1 to 60. |
| `pause_hours` | Aroma pause | Required for Aroma: hours, 1 to 12. |

Aroma needs the bed to report it on the current connection. The foot fan speed
is sent twice, as the app does. See the
[SleepFunction guide](beds/richmat.md#sleepfunction-bed-control).

## Sleeptracker

<a id="sleeptracker_climate"></a>
**`sleeptracker_climate`**: Set the left, right or both fan modes and levels. Level 0 stops the selected fans. Heat runs for one hour and cool for ten hours. The bed does not report the time left.

| Field | Name | Meaning |
|-------|------|---------|
| `fan_side` | Fan zone | Which fans to set: left, right or both. Default both. One of `both`, `left` or `right`. |
| `mode` | Mode | Heat or cool. One of `heat` or `cool`. |
| `level` | Level | Fan level, 1 to 3. 0 stops the selected fans. |
| `constant` | Constant level | Keep the level constant. Turn off to follow the bed's curve instead. Default on. |

<a id="sleeptracker_massage"></a>
**`sleeptracker_massage`**: Steps a massage zone or pattern, picks a vibration speed, or stops the massage.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Massage step | Step the head or foot massage or the pattern, pick a vibration speed, or stop the massage. One of `head`, `foot` (Feet), `pattern`, `28hz` (28 Hz vibration), `40hz` (40 Hz vibration) or `off`. |

<a id="sleeptracker_preset"></a>
**`sleeptracker_preset`**: Moves to or saves a preset. The presets depend on the bed.

| Field | Name | Meaning |
|-------|------|---------|
| `preset` | Preset | The preset to move to or save. Only your bed's presets work. One of `all_flat` (Flat), `zero_g` (Zero gravity), `anti_snore` (Anti-snore), `user_favorite` (Favorite), `tv_pc` (TV and computer) or `favorite_2`. |
| `save` | Save current position | Save where the bed is now to the preset instead of moving to it. Default off. |

<a id="sleeptracker_relaxation"></a>
**`sleeptracker_relaxation`**: Starts the wind-down routine or the bed's relaxation movement.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Routine | Which wind-down routine or light animation to start. One of `wind_down_1`, `wind_down_2` or `local_animation` (Light animation). |

<a id="sleeptracker_wave"></a>
**`sleeptracker_wave`**: Starts a wave massage at the chosen speed and for the chosen time. Use Stop massage to end it early.

| Field | Name | Meaning |
|-------|------|---------|
| `frequency` | Frequency (Hz) | Massage speed in Hz. One of `28` (28 Hz), `40` (40 Hz), `52` (52 Hz), `68` (68 Hz) or `88` (88 Hz). |
| `minutes` | Duration (minutes) | How long the massage runs, 5 to 105 minutes in steps of 5. Default 30. |

### Sleeptracker Smart Bed


These actions need a bed set up with the [Sleeptracker processor](beds/sleeptracker.md);
beds set up as Adjustable Lite cannot use them. `fan_side` picks the
ActiveBreeze fans, separately from the combined bed's `side`.

| Action | Fields besides `device_id` | Notes |
|--------|---------------------------|----------|
| `sleeptracker_preset` | `preset`; optional `save: false` | Moves to `all_flat`, `zero_g`, `anti_snore`, `user_favorite`, `tv_pc` or `favorite_2`, as your layout has them. `save: true` saves a preset that can be saved; Flat cannot. Some processor types cannot save |
| `sleeptracker_climate` | `mode: heat` or `cool`, `level: 0` to `3`; optional `fan_side: both`, `constant: true` | ActiveBreeze only. Level 0 turns the selected fan off. Heat runs for one hour and cool for ten hours; you cannot change these times |
| `sleeptracker_wave` | `frequency`; optional `minutes: 30` | Premium layouts: 28, 40, 52, 68 or 88 Hz, 5 to 105 minutes in steps of five |
| `sleeptracker_massage` | `action` | `head`, `foot`, `pattern`, `28hz`, `40hz` or `off`, as your layout has them (`28Hz` and `40Hz` still work). `off` stops the massage |
| `sleeptracker_relaxation` | `action` | Premium layouts: `wind_down_1`, `wind_down_2` or `local_animation` |

```yaml
action: adjustable_bed.sleeptracker_climate
data:
  device_id: YOUR_PROCESSOR_DEVICE_ID
  fan_side: left
  mode: cool
  level: 2
  constant: false
```

```yaml
action: adjustable_bed.sleeptracker_massage
data:
  device_id: YOUR_PROCESSOR_DEVICE_ID
  action: 40hz
```

```yaml
action: adjustable_bed.sleeptracker_wave
data:
  device_id: YOUR_PROCESSOR_DEVICE_ID
  frequency: 52
  minutes: 30
```

Use `sleeptracker_massage` with `action: "off"` to stop massage, wave or
wind-down. Use `stop_all` to stop movement and the light animation. Whether the
wave minutes and sides match the app is not yet confirmed on a real bed. The
climate timers show what was sent; the bed does not report the time left.

## SleepyQ

`stop_all` cancels what has not been sent and reports that the
[SleepyQ bed](beds/sleepyq.md#stop-and-release-behavior) has no stop. A target it
has already received goes on.

<a id="sleepyq"></a>
**`sleepyq`**: Sets one bed's air top-up or automatic firmness.

| Action | Fields and effect |
|---|---|
| `air_top_up` | With `enabled: true`, tops up the air at `time` on `weekdays`. With `enabled: false`, turns the schedule off. |
| `automatic` | Sets the `mode` of a `mattress_side`: `adaptive`, `sleep`, `sleep_aid` or `off`. All but `off` need the sleeper's `sex`, `age`, `height` in centimeters and `weight` in kilograms. The integration sends them to the bed and does not store them. An automation keeps the ones you write in it. |
| `automatic_hours` | Automatic firmness of a `mattress_side` works from `time` to `end_time` and rests outside those hours. |

```yaml
action: adjustable_bed.sleepyq
data:
  device_id: abc123
  action: automatic
  mattress_side: left
  mode: sleep
  sex: female
  age: 34
  height: 168
  weight: 61
```

Avoid sharing automation traces that include these values.

## Smart Mattress Pro

<a id="smart_mattress_pro_adjust_cells"></a>
`adjustable_bed.smart_mattress_pro_adjust_cells` raises or lowers one or more
air cells on a single [Smart Mattress Pro](beds/smart-mattress-pro.md) device.
Give one `device_id`, a nonempty list of `cells` (1 to 33), a `direction`
(`raise` or `lower`) and an optional `strength` (`low`, `medium` or `high`,
default `low`). The first 16 rows each have two cells in numerical order.
Cell 33 sits alone. To adjust the whole mattress, select all 33 cells.
A call sends one tap. There is no Bluetooth stop or release.

```yaml
action: adjustable_bed.smart_mattress_pro_adjust_cells
data:
  device_id: your_mattress_device_id
  cells: [1, 2, 33]
  direction: raise
  strength: low
```

## Snore Monitor

<a id="onlysnore_set_alarm"></a>
**`onlysnore_set_alarm`**: Set or turn off one of the bed's own alarms.

| Field | Name | Meaning |
|-------|------|---------|
| `slot` | Alarm slot | 1, or 1 to 3 when the bed reports three alarms. |
| `enabled` | Enabled | Turn the alarm on or off. |
| `time` | Time | Alarm time, to the minute. |
| `weekdays` | Repeat on | Leave empty for a one-time alarm. Any of `monday`, `tuesday`, `wednesday`, `thursday`, `friday`, `saturday` or `sunday`. |
| `soft_wake` | Soft wake | Only when the bed reports three alarms. |
| `wake_action` | Wake action | What the bed does when the alarm goes off: `zero_g` (the default), `flat`, `memory_1`, `memory_2` or `massage`. |

Snore Monitor beds keep their own alarm action instead of
[`set_alarm`](#set_alarm). On a combined pair, both beds are prepared and
checked before either changes. See the
[Snore Monitor guide](beds/onlysnore.md#settings-and-alarms) for how one-time
alarms use the weekday.

## Solace

Choose a MotionFlex or FlexiRest track with the **Music track** select and set
the volume with `media_player.volume_set` on the **Speaker** media player, which
shows the volume the bed reports and asks the bed for it by itself. With the
**Release** Bluetooth connection the link can close before the startup query, so
the volume can stay unknown until the first change. There is no `solace_audio`
action, so a call to it fails as an unknown action. Once Home Assistant has
started, a repair lists the automations and scripts that call
`adjustable_bed.solace_audio` by name (templated action names are not checked),
with the replacement where there is one. The Speaker takes a level from 0 to 1
instead of the old 1-5 `volume`, so `volume: 1` becomes `volume_level: 0` and
`volume: 5` becomes `volume_level: 1`: use `volume_level` = (`volume` - 1) / 4.
Remove its `query` calls. On Sealy MotionFlex, replace `preview` calls with
`button.press` on the corresponding **Preview alarm sound** button. See
[MotionFlex audio](beds/ff_frame.md#audio).

## Somos

<a id="somos_action"></a>
**`somos_action`**: Press one of the selected Somos product's buttons. Every bed is checked before any is changed.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Action | Which button to press, or ask the bed for its status. Availability depends on the product. One of `flat`, `zero_g` (Zero gravity), `anti_snore` (Anti-snore), `memory_1`, `memory_2`, `memory_3`, `head_massage`, `foot_massage`, `massage_timer_cycle` (Cycle massage timer), `light` or `status_query` (Read status). |

Massage and light actions press the app's button; the bed does not report the
result. Use `hold_control`, `timed_move` and `stop_all` for movement. Signature
Split Head and Ultra Split Head lifts are `axis_1` to `axis_3`. See
[Somos](beds/keeson.md#somos--somosbeds).

## SonicSleep

<a id="sonicsleep"></a>
**`sonicsleep`**: Read the alarms, create or edit an alarm, turn an alarm on or off without changing it, delete an alarm, or read the bed's link name.

| Field | Name | Meaning |
|-------|------|---------|
| `operation` | Operation | What to read or change. Read the alarms first: editing, turning on or off and deleting need an alarm the bed reported. One of `list` (Read alarms), `new` (New alarm), `edit` (Edit alarm), `toggle` (Turn alarm on or off), `delete` (Delete alarm) or `link_name` (Read link name). |
| `alarm_id` | Alarm number | The alarm to edit, turn on or off, or delete, as the bed reported it. New alarms get their own number. |
| `hour` | Hour | For New alarm and Edit alarm: hour, 0 to 23. Default 6. |
| `minute` | Minute | For New alarm and Edit alarm: minute, 0 to 59. Default 30. |
| `mode` | Alarm position | For New alarm and Edit alarm: the position the bed moves to. Default zero gravity. One of `zero_gravity`, `lounge`, `tv`, `anti_snore` (Anti-snore), `memory_1` or `memory_2`. |
| `weekdays` | Weekdays | Leave empty for a one-time alarm; select all seven for every day. Any of `0` (Monday), `1` (Tuesday), `2` (Wednesday), `3` (Thursday), `4` (Friday), `5` (Saturday) or `6` (Sunday). |
| `enabled` | Enabled | Whether the alarm is on. Default on. |

### SonicSleep bed settings


`adjustable_bed.sonicsleep` reads the alarms (`list`), adds (`new`), edits
(`edit`), turns on or off (`toggle`) or deletes (`delete`) one, or reads the
link name (`link_name`); set the clock with [`sync_clock`](#sync_clock). An alarm
takes `hour`, `minute`, `mode`, `weekdays` (0 Monday to 6 Sunday) and `enabled`.
Edit, turn on or off and delete need the `alarm_id` the bed reported; turning on
or off changes nothing else. Home Assistant reads the alarm from the bed first if it
has to; if that alarm changes meanwhile, nothing is sent. A new alarm needs the
bed to report its alarm list first. See the [SonicSleep guide](beds/richmat.md#sonicsleep).

## Stagehands

<a id="stagehands_register_user"></a>
**`stagehands_register_user`**: Write a UTF-8 registration user name (up to 32 bytes) to one [Stagehands](beds/stagehands.md) unit.

| Field | Required | Meaning |
|---|---|---|
| `device_id` | Yes | A configured Stagehands unit |
| `side` | No | Side of a paired entry (`left` or `right`). This action targets one receiver at a time: on a two-receiver paired entry, select `left` or `right` or target one child device; omitting `side` on the combined device or selecting `both` is rejected. |
| `name` | Yes | Non-empty user name (at most 32 UTF-8 bytes) |

## Starcode

<a id="starcode_move_lifts"></a>
**`starcode_move_lifts`**: Moves the lifts set up on one main bed. Flat lowers the main bed first and the lifts a moment later; Stop stops them all.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Action | Raise or lower the lifts, flatten the bed and its lifts, or stop. One of `up`, `down`, `flat` or `stop`. |

### `starcode_move_lifts`


Moves the lifts set up on an AdjustableM5X5 or Adjustable Comfort M1X12 main
bed. AdjustableM5X5 takes up to three lifts; M1X12 takes up to two ELEVATE lifts
set up as M1X12. Choose the main bed and `action`: `up`, `down`, `flat` or
`stop`. Moving stops the main bed first. `flat` moves the main bed flat, waits
1.6 seconds, then moves the lifts flat; Stop, a reload or a changed selection
cancels the wait. If one lift fails, all of them stop. Light, massage and saving
apply to each bed on its own.

```yaml
action: adjustable_bed.starcode_move_lifts
data:
  device_id: YOUR_MAIN_DEVICE_ID
  action: flat
```

The main bed also has Ascent/TV, Zero Gravity, Anti-Snore, Lounge, two memory
buttons, three save buttons and reset. Saving is sent several times; the bed
does not confirm that it kept the setting. The light color and brightness are
select and number entities. The alarm, sound, sonic and kneading readings can
only be read.

## Stareep S3

These actions work on S3 Air, S3, S3 Pro and S3 Ultra
([Stareep](beds/stareep.md#s3-mi)). All take `device_id`.

<a id="stareep_set_firmness"></a>
`adjustable_bed.stareep_set_firmness` applies one `level` (30 to 100) to a list of
`zones` in a single write. Prefix each zone with `left_` or `right_` for the side of
the bed, for example `[left_waist, right_waist]`.

| Model | Zones |
|---|---|
| S3 Air | `shoulder`, `waist`, `hip` |
| S3 | `left_shoulder`, `right_shoulder`, `waist`, `left_hip`, `right_hip` |
| S3 Pro | `left_shoulder`, `right_shoulder`, `back_and_calf`, `waist_and_thigh`, `left_hip`, `right_hip` |
| S3 Ultra | `left_shoulder`, `right_shoulder`, `back`, `waist`, `left_hip`, `right_hip`, `thigh`, `calf`, `overall` |

<a id="stareep_set_sleep_schedule"></a>
`adjustable_bed.stareep_set_sleep_schedule` takes `mattress_side` (`left` or `right`),
`start_time` and `end_time` in whole minutes. The other side stays unchanged. Use
[Set alarm](#set_alarm) for wake alarms.

<a id="stareep_set_heating_timer"></a>
`adjustable_bed.stareep_set_heating_timer` heats one `mattress_side` of an S3 Pro or S3
Ultra from `start_time` to `end_time` on the selected `weekdays`, at a `temperature`
from 30 to 42 °C. Set `enabled` to `false` to turn that side's timer off; the other
fields are then not needed.

## Superior Sleep

<a id="superior_sleep_speech"></a>
**`superior_sleep_speech`**: Sends one bed control: move a motor, move to a preset, stop, turn massage or under-bed motion activation on or off, or toggle the under-bed light. Motor controls run for the duration.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Control | The control to send. One of `head_up`, `head_down`, `foot_up`, `foot_down`, `back_up`, `back_down`, `lumbar_up`, `lumbar_down`, `speech_stop` (Stop), `lounge`, `zero_g` (Zero gravity), `anti_snore` (Anti-snore), `flat`, `memory_1`, `memory_2`, `massage_on`, `massage_off`, `light` (Toggle under-bed light), `motion_on` (Under-bed motion activation on) or `motion_off` (Under-bed motion activation off). |
| `duration_ms` | Motor duration | How long a motor control runs, 1 to 60000 milliseconds. Default 1000. Other controls keep their own timing. |

Preset, light and massage controls keep their own fixed timing. A motor
control runs for `duration_ms`. Under-bed motion activation on and off run for five seconds. The
massage adjustment buttons are not offered here; use the bed's buttons, and
[`hold_control`](#hold_control) for held buttons.

## SUTA (Intretech)

<a id="suta_intretech_change_pin"></a>
**`suta_intretech_change_pin`**: Change the six-digit Bluetooth PIN on one `A4:0D:BC` [SUTA (Intretech)](beds/suta-intretech.md) receiver, persist the new PIN to the config entry and disconnect so the bed restarts Bluetooth with the new PIN.

| Field | Required | Meaning |
|---|---|---|
| `device_id` | Yes | A configured SUTA (Intretech) bed |
| `side` | No | Side of a paired bed (`both`, `left`, or `right`) |
| `suta_intretech_pin` | Yes | New six-digit numeric PIN |
| `suta_intretech_pin_confirmation` | Yes | Matching confirmation of the new PIN |
| `confirmed` | Yes | Set `true` to confirm changing the bed's Bluetooth PIN |

<a id="suta_intretech_alarm"></a>
**`suta_intretech_alarm`**: List stored wake alarms or delete one stored alarm slot on an `A4:0D:BC` [SUTA (Intretech)](beds/suta-intretech.md) bed. Use [`set_alarm`](#set_alarm) to create, modify, enable or disable an alarm, and [`sync_clock`](#sync_clock) to synchronize the clock.

| Field | Required | Meaning |
|---|---|---|
| `device_id` | Yes | A configured SUTA (Intretech) bed |
| `side` | No | Side of a paired bed (`both`, `left`, or `right`) |
| `action` | Yes | `list` (returns `alarms` collected during a short settle window and `stream_complete_confirmed: false`, since the receiver sends `0x51` records without a count or end marker) or `delete` |
| `slot` | For `delete` | Alarm slot number (`1`, `2`, or `3`) |
| `bed_side` | No | Target side (`left`, `right`, or `both`) when deleting an alarm on a split bed |
| `confirmed` | For `delete` | Set `true` to confirm deleting the stored alarm |

## SUTA Smart Home

<a id="suta"></a>
**`suta`**: Run one control from the bed's SUTA layout, which its Bluetooth name decides. Set alarms with Set alarm and the clock with Set bed clock.

| Field | Name | Meaning |
|-------|------|---------|
| `action` | Command | Command key from the SUTA guide, such as both_tv, massage_timer_10 or temperature_setpoint. |
| `suffix` | Step | Two-digit step for massage, massage level or fan commands, such as 00 or 20. |
| `logical_side` | Mattress side | For mattress and heating commands that target one side. One of `left` or `right`. |
| `value` | Value | Needed when a mattress or heating command offers several values. |
| `confirmed` | Confirm action | Required (`true`) for `reset_on` on ES204 or `delete_alarm` with Smart Home 3.23.37. Defaults to false. |

## SUTA Smart Home commands


`adjustable_bed.suta` runs the commands of your bed's layout, which its
Bluetooth name decides. Some commands also take a `suffix`, or `logical_side`
and `value`. Running `reset_on` on an ES204 bed requires `confirmed: true` and
is excluded from `hold_control`. `snore_cycle` runs the anti-snore movement and then moves the bed
flat; it does not listen for snoring. Alarms use [`set_alarm`](#set_alarm). The
[SUTA guide](beds/suta.md) lists the commands, their values and what each needs
first. The newer controls are not yet confirmed on a real bed.

### King Koil (SUTA) confirm alarm

<a id="suta-king-koil-confirm-alarm"></a>
**`suta_king_koil_confirm_alarm`** sends the [King Koil (SUTA)](beds/suta.md#king-koil-suta)
app's existing-alarm Confirm operation. Its firmware edit/delete effect is
unverified. Use `set_alarm` for adding, enabling or disabling an alarm, and
`sync_clock` to set the bed's local clock.

| Field | Required | Meaning |
|---|---|---|
| `device_id` | Yes | A configured King Koil (SUTA) bed or paired child |
| `side` | No | `left`, `right` or `both` (default); each receiver has its own alarms |
| `weekdays` | Yes | Weekday names (`monday` through `sunday`; numbers 0–6 also accepted) |
| `hour` | Yes | 0–23 |
| `minute` | Yes | 0–59 |
| `confirmed` | Yes | Set `true` to confirm sending the unverified DA operation |

Set the bed clock and wait for a clock reply before confirming existing alarms.
The action sends each selected weekday, then queries the receiver's alarm list.

## Svane

<a id="svane_release_axis"></a>
**`svane_release_axis`**: Stop one motor while the other keeps moving.

| Field | Name | Meaning |
|-------|------|---------|
| `motor` | Motor | The motor to stop: head or feet. One of `head` or `feet`. |

### Svane Remote held controls


[`hold_control`](#hold_control) holds a Svane head or feet motor, or both, for
`duration` seconds (0.1 to 60). Feet-only controls and some combinations need
more than 0.1 seconds, because the feet start a moment later; shorter requests
are refused before anything moves. If the time runs out before the feet start,
the action fails and stops what started. `light_adjust` steps the lamp
brightness up and down, as holding the app's lamp button does.

`svane_release_axis` stops the head or the feet during that hold while the other
keeps moving; releasing the hold stops both. The [Svane guide](beds/svane.md)
describes the bed's other buttons and entities.

## Symphony

<a id="symphony_anti_snore"></a>
**`symphony_anti_snore`**: Turns anti-snore on or off for the head or the elevation, or runs a demonstration. Some beds take strengths 1, 3 and 6; others take 1, 2 and 3.

| Field | Name | Meaning |
|-------|------|---------|
| `enabled` | Enabled | Turn anti-snore on or off. |
| `axis` | Moves | Which part of the bed anti-snore moves: the head or the elevation. Default head. One of `head` or `elevation`. |
| `strength` | Strength | Strength level. Some beds take 1, 3 and 6 (low, medium, high); others take 1, 2 and 3. A level your bed does not take is refused. Default 1. One of `1` (Low), `2` (Level 2), `3` (Level 3: medium or high, depending on the bed) or `6` (High). |
| `demo` | Run demonstration | Run the anti-snore movement once to show it. Default off. |

<a id="symphony_set_light"></a>
**`symphony_set_light`**: Sets the light color and brightness together. ES700 and SS800 only.

| Field | Name | Meaning |
|-------|------|---------|
| `color` | Color (1 to 7) | Light color, numbered 1 to 7 as in the app. |
| `brightness` | Brightness (20 to 80) | Light brightness, 20 to 80. |

### Symphony Sleep Sense


The [Symphony guide](beds/okin-soundwave.md#symphony-sleep-sense) describes
these actions; alarms use [`set_alarm`](#set_alarm). On split beds the other
side's alarm is read first and kept as it is; split SoundWave beds cannot give
both sides the same alarm time. Combined beds that connect to one side at a time
offer renewable holds on Left or Right, while timed Both moves still work. The
motor covers support renewable holds through `timed_move` and `hold_control`;
presets run once.

## Taly Sleep

The three Taly actions optionally return the latest feedback from the selected
receiver and accept optional `slot: left` or `right` for hub accessories. See
[Taly Sleep controls](beds/taly.md#controls) for full device-specific rules.

<a id="taly_bed_comfort"></a>
**`taly_bed_comfort`**: Control frame light and massage settings (`light_power`,
`light_level`, `light_timer`, `massage_power`, `massage_timer`,
`massage_back_up`, `massage_back_down`, `massage_legs_up`, `massage_legs_down`,
`massage_frequency_up`, `massage_frequency_down`) or save comfort settings
(`save_light`, `save_massage`, both requiring `confirmed: true`).

<a id="taly_airbag"></a>
**`taly_airbag`**: Configure airbag pump count (`pumps`), massage
(`read_massage`, `massage`), autofit pressure targets (`pressure`,
`save_pressures`, `timer`), and Sealy Trial controls (`target_pressure`, `reset`,
`interval`, `tolerance`, `autofit_now`, `read_sequence`, `save_sequence`,
`run_sequence`).

<a id="taly_temperature"></a>
**`taly_temperature`**: Refresh status (`refresh`), run or schedule heating and
cooling (`run`, `save_alarm` on v1; `start`, `save_schedule`, `subordinate` on
v2), trigger `super_cool`, or `stop`.

## Thrive Sleep

<a id="thrivesleep"></a>
**`thrivesleep`**: Configure lighting, alarms and snore queries on a
[Thrive Sleep](beds/richmat.md#thrive-sleep) bed (Cool flow, Level 5, Eco
Comfort). Accepts `device_id`, optional paired `side`, and `operation`:

- `light_rgb`: set under-bed light color with `rgb_color`.
- `query_alarms`: query stored alarms from the receiver.
- `delete_alarm`: delete stored `alarm_id` (1 to 7).
- `query_snore`: query receiver snore settings.

Use [`set_alarm`](#set_alarm) to create or edit alarms and
[`sync_clock`](#sync_clock) to sync the bed calendar.

## TSC SensAI Mattress

Both actions take `device_id`. The [Bluetooth name](beds/stareep.md#sensai-models)
determines which sides and zones exist.

<a id="sensai_set_firmness"></a>
`adjustable_bed.sensai_set_firmness` applies one `level` (15 to 100, step 5)
to a list of `zones` in a single write. Prefix each zone with `left_` or
`right_`, for example `[left_waist, right_hip]`. Three-zone sides have
`shoulder`, `waist` and `hip`. Six-zone sides also have `back`, `spine` and
`leg`. Wait for a volume report before adjusting firmness.

<a id="sensai_set_sleep_window"></a>
`adjustable_bed.sensai_set_sleep_window` takes `mattress_side` (`left` or
`right`), `start_time` and `end_time`. Use whole minutes. For example,
`22:15` to `07:30` sets an overnight window. This leaves the other side
unchanged. Use [Set alarm](#set_alarm) for wake alarms.

## Vibradorm

<a id="lattoflex_apply_position"></a>
`adjustable_bed.lattoflex_apply_position` takes `device_id` and five whole
percentages from 0 to 100: `head`, `back`, `legs`, `feet`, and
`bed_height`. These are the Lattoflex app's drawing values. All selected beds
must use the Lattoflex Bluetooth profile. The bed only moves while the position is
being sent, as it only moves while you hold the button in the app. Set `duration_ms`
(100 to 30000, default 1000) long enough for the bed to get there.

<a id="vibradorm_set_mood_color"></a>
`adjustable_bed.vibradorm_set_mood_color` sets an RGB color on Froli Control
remotes 02 and 03. Other app profiles are rejected. Set `device_id`, `rgb_color`
(three integers from 0 to 255), and
optionally `side` (`left`, `right` or `both`). All targets are checked before
any write. This changes color without claiming the mood light's power state
and clears the palette selection to unknown.

## ZXA

<a id="cnzxa_sleep_report"></a>
`adjustable_bed.cnzxa_sleep_report` reads one report from the bed's integrated
sensors. Only an administrator can request the response. Give one `device_id`
and choose the `sleeper` (`single`, `left` or `right`) for the configured
monitoring sides. On ZXAM, ZXAO, ZXAN2 and frames, set `period` to `day`,
`week` or `month` and optionally give a `date` (default today). A month
starts on the first. On legacy air beds choose `single` and `hourly` or,
where the bed uses daily archives, `daily`. Set `days_ago` from 0 to 2.
The response contains the report text or hourly records. Keep it private.

### YZM P1

Choose one receiver. Lift and firmness scopes refer to its built-in sides.

| Action | Parameters and behavior |
| --- | --- |
| `adjustable_bed.yzm_p1_lift` | Set, raise, lower or flatten selected axes. See the [preset scopes](beds/mindcloud-cisleep.md#presets). Some one-sided presets also move both feet. |
| `adjustable_bed.yzm_mode_time` | For Yunzhimian, choose `mattress_side` (`left` or `right`) and supply `start_hour`, `start_minute`, `end_hour` and `end_minute` in 24-hour time. |
| `adjustable_bed.yzm_snore` | Set `level` (3, 5 or 7) and `seconds`. For Yunzhimian set `sensitivity` to 0 or 8. For LDFY OKIN use 0–20, rounded up to an even value. The default is 8. |
| `adjustable_bed.yzm_p1_firmness` | Set or adjust firmness for a side, a zone or the whole bed. Absolute levels are 20–100 for MindCloud and 15–100 for CISleep, Yunzhimian and LDFY. |
| `adjustable_bed.yzm_p1_fit` | Fit one MindCloud or CISleep mattress side. Set `confirmed: true` and supply a final level or all four local table inputs. `alternative` chooses the second table entry and `sleep_position` is the app's adjustment selector, 0–2. Each cycle waits for current firmness before sending the next target. |
| `adjustable_bed.yzm_p1_heat` | Set heat from 0 to 5 on MindCloud, CISleep or Yunzhimian. Fractions round down. Level 0 turns heat off. |
| `adjustable_bed.yzm_p1_air_fill` | Supply the hour and minute for MindCloud or Yunzhimian. Supply weekdays to schedule air fill, or set `enabled: false` to turn it off. Off preserves the supplied time and sends a zero weekday mask. An explicit empty weekday list also turns it off when `enabled` is omitted. |

For lift or firmness, choose a `scope`. Both accept `all`, `left` and `right`.
Lift supports `head` and `foot`. Firmness uses `head_foot` and `waist`.
Prefix a zone with `left_` or `right_` for one side. Choose `set` and
supply an absolute `level`, or use a positive amount with `raise` or
`lower` for lift and `increase` or `decrease` for firmness. For lift
presets, including `flat`, omit the level.

On LDFY, scoped actions apply to the direct P1 and ECBed receivers. For
a combined head-and-foot change, raise or lower by one step. Set a
specific head or foot when using an absolute level. Use `foot` to lower
both feet. The app cannot lower the right foot alone. The `highest` and
`lowest` actions address one head, both heads or both feet.
For an absolute `set` on ECBed, use `head` in the single-head layout or
`left_head` and `right_head` individually in the independent layout.
Use `foot` for the shared foot motor in either layout.
For ECBed orders that preserve a zone, supply `reference` with the four
current levels. Verify them before sending, since a wrong reference can
move an unintended part of the bed.

| Reference | Order |
| --- | --- |
| Lift (0–20) | Left head, left foot, right head, right foot |
| Firmness (0–100) | Left head and foot, right head and foot, left waist, right waist |

The anti-snore action uses whole minutes from 1 to 9, multiples of 10
minutes from 10 to 50, or whole hours from 1 to 8, expressed in seconds.
It sets both sides together. Only if your Yunzhimian app has separate
controls, supply `right_level` and `right_seconds` together and optionally
`right_sensitivity`. LDFY P1 uses the anti-snore number instead.
For LDFY P1 wake alarms, supply a time and a `wake_action` of `wake_low`,
`wake_medium` or `wake_high` even when disabling the alarm. Select at
least one weekday when enabling it.
