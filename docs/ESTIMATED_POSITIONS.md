# Estimated Positions and Saved Positions

Some beds cannot report where their motors are. For a few of them the
integration can estimate a motor's position from how long it has moved, and
save named positions that you can recall later. This is opt-in per motor and
never replaces real position feedback.

## Estimated Versus Measured

A **measured** position comes from the bed. Beds with position feedback report
angles or percentages, and the integration shows them as they are.

An **estimated** position is a calculation. You time how long each motor takes
to travel fully up and fully down. Starting from flat, the integration adds up
every movement it sends and converts the time into a percentage of full travel.
50% means "moved for half of the full raising time", not half of the maximum
angle. The estimate is always labelled: entity names end in "(estimated)", and
the card shows "≈ 42%".

Estimates drift. Motor speed changes with direction, position and load, and
many short taps add small timing errors. Expect a few percent difference when
you recall a saved position. Set the reference again from time to time, for
example when the bed is flat at night.

## Supported Beds

| Bed | Estimated motors |
|-----|------------------|
| [OCTO Smart Control](beds/octo.md) (Standard variant) | TV lift, back, legs, head and feet; the combined steps update every motor they move |
| [OCTO Smart Control](beds/octo.md#star2-variant-octo-remote-star2) (Star2 variant, such as DA1458X) | Back and legs; **Back + legs** updates both, and a recall moves them one at a time |
| [OCTO Smart Control](beds/octo.md#cosyworld-smart-control) (Cosyworld Smart Control) | The lift of a one-motor receiver; back and legs of a two-motor receiver; head, back, thighs and lower legs of a four-motor receiver. Combined steps update every motor they move |
| [Spirit Adaptix and Swiss Sense](beds/octo-star2.md#spirit-adaptix-and-swiss-sense) | Back and legs; **Back + legs** updates both |
| [OCTO-Intelligent Home](beds/octo-star2.md#octo-intelligent-home) | Back and legs; **Back + legs** updates both |
| [Richmat](beds/richmat.md) remote-code profiles | Head and feet; the combined head and feet step updates both |
| [Casper Base](beds/casper-base.md) and [Hush Base](beds/hush-base.md) | Back, legs and head tilt, as the product has them; the combined step updates both back and legs. Not on products with a hardware alarm, because the alarm can move the bed on its own |

A motor qualifies only when its protocol has reliable directional movement and
a defined end: its own STOP, or, where the motors run only while the movement
frames repeat (OCTO Star2, Spirit Adaptix, Swiss Sense and OCTO-Intelligent
Home), the end of that repeat. A motor without a STOP can run on briefly after
the last frame, so its estimate may drift a little faster.
Other beds may follow once that is established for their protocol. Where motors
run together (concurrent `timed_move` calls), each motor's estimate counts from
the first frame that moves it to the frame that stops it, so motors that stop
at different moments each get their own time. Beds with position feedback do
not need it.

A paired bed with two Bluetooth addresses is supported, and each side is
calibrated on its own. A single-address paired bed (one controller with Left
and Right sides behind one address) does not support estimates, because each
side's STOP and release behavior has not been confirmed.

## Setting Up

For a TV lift, the zero reference is fully lowered, and 100% is fully raised.
Calibrate its raising and lowering times separately. The lift has no measured
height feedback: remote movement and restarts require the same reference
confirmation as bed motors. It remains a standalone device. Saved positions
can be named, for example, **TV open** or **TV closed**.

Open **Settings > Devices & services > Adjustable Bed**, select **Configure**,
then **Estimated positions**. A paired bed with two addresses has one entry per
side, and each side is calibrated on its own.

1. **Choose motors.** Tick the motors to estimate and confirm that you
   understand positions are estimated. Motors whose protocol has no proven stop
   are listed as not offered.
2. **Bring the motor to flat.** Lower it with the card or the remote and select
   **It is fully lowered, raise it now**, or choose **Lower it for me** and
   select **It is fully lowered now** once it stops. Only you can confirm flat.
3. **Raise.** The motor moves up from flat. Select **Reached the top** the moment
   it stops moving.
4. **Lower.** The motor moves down. Select **Reached the bottom** the moment it
   stops.
5. Steps 2 to 4 repeat for every chosen motor.
6. **Review.** The measured seconds are editable. Tapping adds a small delay, so
   fine tune them here, or type times you measured with a stopwatch.

Each time runs from the motor's first movement command. Every calibration
movement stops by itself after 60 seconds, **Stop, something is wrong** stops
it at once, and closing the dialog stops it too. Cancelling keeps your previous
motors and times, but a motor you started measuring needs its reference set
again, because it may have moved. Motors you just measured end flat, so their
reference is set and they start at 0%, unless something moved them before you
saved. Typed times alone set no reference: set it when the bed is flat.

To recalibrate, open **Estimated positions** again and keep **Measure travel
times now** ticked. Saved positions keep their percentages. To turn the feature
off, clear every motor.

## Testing Status

Calibration, estimated moves and their reset by presets are tested on a Casper
Base MAX. The other beds are not yet tested. Reports are welcome on how close a
recall lands to the saved position, how fast the estimate drifts over many short
moves, and whether calibrating by tapping is accurate enough. Report
the target, what the bed actually did and your calibrated times in
[a new issue](https://github.com/kristofferR/ha-adjustable-bed/issues/new/choose).

## States

| State | Meaning | Entity state | Saved positions and sliders |
|-------|---------|--------------|-----------------------------|
| Tracking | Calibrated, the reference is set, and every move since went through the integration and finished | The percentage | Work |
| Unconfirmed | An estimate restored after Home Assistant restarted. Nothing proves the bed is still there | `unknown`, with `last_estimate` | Paused |
| Unknown | No trustworthy estimate | `unknown` | Paused |
| Not calibrated | Enabled, but a travel time is missing. Finish the calibration in Settings | `unavailable` | Paused |

Hold-to-move up and down always works, in every state. It moves relative to
where the bed is and needs no estimate. Pressing STOP during a move keeps the
estimate tracking, because the integration knows when the move ended.

These make an estimate unknown, because the integration cannot tell where the
bed stopped:

- a movement write that fails, or a connection that drops mid-move;
- a hardware preset or a memory recall, including the bed's Flat preset;
- any movement the integration does not time;
- pressing **I used the remote**.

The integration never sees the physical remote or the bed's own app. If you use
them, press **I used the remote** so nothing acts on an outdated estimate.

## Recovering the Reference

Flat is the only reference. To recover:

- **After a restart**, if the bed has not moved, use **It hasn't moved**
  (the `estimate_confirm_unchanged` action). The restored estimate becomes
  tracking again. It is never trusted on its own.
- **When the bed is flat**, press **Set back reference** (one button per
  motor), or use `estimate_set_reference`. The estimate starts again at 0%.
- **When you are not sure**, use **Lower fully, then I confirm** on the card
  (the `lower_to_flat` action). The motors lower for their full travel time plus a margin.
  Check that the bed is flat, then set the reference. The bed only lowers when
  you ask, and it never confirms flat by itself.

Reloading the integration, for example after changing options, keeps tracking
estimates tracking. A Home Assistant restart does not.

## In the Card

The Adjustable Bed card shows estimates in its **Position** rows as "≈ 42%", with
an **Estimated** chip on the section heading. When you have set a maximum angle
for the back or legs in the options, the bed graphic draws the estimate dashed
and translucent, so it never looks like measured feedback. With the card's
[percentage graphic](DASHBOARD_CARD.md#graphics-and-dialog) on,
it draws every estimate as a percentage pose: "≈ 42%" while tracking, grey with
"Was ≈ 42%" when unconfirmed, and faint, flat and "?" when unknown. A compact
card's readouts label estimates the same way, with or without the graphic.

An alert at the top of the card explains when an estimate cannot be trusted:

- **Calibrate now**, when estimated positions are on but not calibrated. It
  opens Settings, where the calibration runs.
- **Position unconfirmed after restart**, with the last estimate, plus **It
  hasn't moved** and **Set reference…**.
- **Position unknown**, with the reason and **Set reference…**.

**Set reference…** opens a dialog: **Fully lowered now**, **Lower fully, then I
confirm**, or one motor only. The bed only moves when you choose to lower it, and
you confirm flat afterwards.

The **Saved positions** section lists your saved positions. Tap one to recall
it. Tiles are disabled while a side they cover is not tracking. **Save…** names
the current position and offers the optional button entity. **Edit** lets you
rename, update to the current position, show or hide the button, or delete.
On a paired bed, the **Both** tab saves both sides and lists every position
with "Both sides", "Left only" or "Right only"; the **Left** and **Right** tabs
save, list and edit only the positions saved for their side. The **Both** tab
also shows **Move left to match right** and **Move right to match left** when
both sides estimate a motor in common. They are disabled while either side is
not tracking. You can hide the section in the card editor.

## Entities

For every estimated motor:

| Entity | Purpose |
|--------|---------|
| `number.<bed>_back_position_estimated` ("Back position (estimated)") | The estimate as 0-100%. Setting it moves the motor for the calculated time. Attributes include `estimate_state`, `estimate_reason`, `last_estimate`, `reference_at`, `full_travel_up_s`, `full_travel_down_s` and `moves_since_reference` |
| `button.<bed>_set_back_reference` | Confirms the motor is flat now |

For every estimated bed, or each side of a paired bed:

| Entity | Purpose |
|--------|---------|
| `button.<bed>_i_used_the_remote` | Marks every estimate of that bed or side unknown |

For the whole bed:

| Entity | Purpose |
|--------|---------|
| `sensor.<bed>_saved_positions` | The number of saved positions, listed in its `positions` attribute |
| `button.<bed>_<saved position>` | Recalls one saved position. Created only when you choose to |
| `button.<bed>_move_left_to_match_right`, `button.<bed>_move_right_to_match_left` | On a paired bed whose sides estimate a motor in common: moves that side to the other side's estimate, like `estimate_match_side`. Its `motors` attribute lists the motors it moves, those calibrated on both sides. Unavailable until there is one |

## Saved Positions

A saved position stores the current estimate of every calibrated motor. Saving
requires every included motor to be tracking. Recalling one moves each motor
for the calculated time. Where the bed has a combined step, such as OCTO's back
and legs together, motors heading the same way share it and the one with
further to go finishes alone; other motors move one after the other. It needs
every motor it covers to be tracking and the bed to be still, and it reports an
error when STOP or a failure left a motor short of its target. On a paired bed,
a failure on one side stops the other side too.

Saved positions are not the bed's hardware memory, and saving one does not
change anything on the bed.

On a paired bed, a position saved for both sides stores both sides and needs
both sides tracking to recall. A position saved for the left or right side
stores and moves only that side. Each side has its own calibration and estimate.

To change the order, select **Edit** under **Saved positions** on the card, tap
a position and use **Move earlier** or **Move later**. On a side of a paired
bed this moves the position among that side's positions; the other side's keep
their places.

To bring one side level with the other without saving anything, tap **Move
left to match right** or **Move right to match left** on the card's **Both**
tab, press the button entity of the same name, or use `estimate_match_side`.
Each moves the named side to the other side's estimate, and the other side
stays still. It covers the motors calibrated on both sides. Both sides need to
be tracking, and the result is as approximate as the two estimates.

Calibration, estimates and saved positions belong to each bed, so they stay
when you combine two beds into a pair or separate a pair. Combining makes each
bed's saved positions positions of its side, with the same IDs, and their
buttons keep their entity IDs. If both beds have a position with the same name,
choose the side or use the position's ID. Separating gives each bed back its
own part of every position. A position of one side keeps its button, with its
entity ID and settings; a position of both sides gets a new button on each bed.
[Swapping left and right](CONFIGURATION.md#swapping-left-and-right) keeps them
with each bed too.
Removing a bed deletes its calibration and saved positions.

## Actions

Every action takes `device_id`, and `side` where it applies to a paired bed. See
[Targeting a Bed or Side](SERVICES.md#targeting-a-bed-or-side).

| Action | Fields | Behavior |
|--------|--------|----------|
| `estimate_save_position` | `name`, optional `create_button` (default on) | Save the current estimates. Returns `position_id` |
| `estimate_rename_position` | `position`, `name`, optional `create_button` | Rename, and show or hide the button entity |
| `estimate_update_position` | `position` | Replace with the current estimates of the sides it covers |
| `estimate_delete_position` | `position` | Delete it and its button |
| `estimate_move_position` | `position`, `direction` (`earlier` or `later`) | Move it one place among the positions of the selected bed or side |
| `estimate_recall_position` | `position` | Move to it |
| `estimate_set_reference` | optional `motors` | Confirm flat now |
| `estimate_confirm_unchanged` | None | Trust a restored estimate |
| `estimate_mark_unknown` | None | Same as **I used the remote** |
| `lower_to_flat` | optional `motors` | Lower past full travel; confirm flat afterwards |
| `estimate_match_side` | `side`, or the device of one side | Move that side of a paired bed to the other side's estimate |

`position` accepts a saved position's name or its ID. Selecting one side of a
paired bed limits the position actions to positions saved for that side.

```yaml
action: adjustable_bed.estimate_recall_position
data:
  device_id: 0123456789abcdef0123456789abcdef
  position: Reading
```
