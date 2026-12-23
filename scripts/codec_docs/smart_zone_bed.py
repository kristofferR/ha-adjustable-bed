"""Generate the Smart Zone Bed profile, transport and command tables."""

from custom_components.adjustable_bed.codec import smart_zone_bed as codec
from custom_components.adjustable_bed.profiles import smart_zone_bed as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/smart-zone-bed.md"


def profiles() -> str:
    return _block(_table(
        ("App model and name prefix", "Pressure zones", "Whole-side selectors"),
        (
            (
                f"[`{model.name}`](#{model.name.lower()})",
                ", ".join(zone.label.lower() for zone in model.zones),
                ", ".join(f"`{selector}`" for selector in model.side_selectors),
            )
            for model in app.MODELS.values()
        ),
    ))


def transport() -> str:
    first, second = app.NOTIFIERS
    return _block(_table(("Role", "UUID"), (
        ("Service", f"`{app.SERVICE}`"),
        ("First notification characteristic", f"`{first}`"),
        ("Writer and second notification characteristic", f"`{second}`"),
        ("Notification CCCD", f"`{app.CCCD}`"),
    )))


def commands() -> str:
    return _block(_table(
        ("Command", "Example frame", "Scope"),
        (
            ("Poll mattress pressure", _hex(codec.STATUS_QUERY),
             f"Once per {app.POLL_INTERVAL * 1000:g} ms while connected"),
            ("Increase pressure", _hex(codec.channel_frame(codec.ChannelCommand.FILL, 0)),
             "Numeric chamber on press"),
            ("Decrease pressure", _hex(codec.channel_frame(codec.ChannelCommand.DEFLATE, 0)),
             "Numeric chamber on press"),
            ("Select pressure chamber", _hex(codec.channel_frame(codec.ChannelCommand.SELECT, 0)),
             "Numeric chamber"),
            ("End pressure adjustment", _hex(codec.STOP), "On release, no selector"),
            *(
                (label,
                 _hex(codec.side_frame(command, app.MODELS["2ZONE"].side_selectors[0])),
                 "One side on 2ZONE and iZONE")
                for label, command in (
                    ("Auto-fill", codec.SideCommand.AUTO_FILL),
                    ("Recall pressure memory", codec.SideCommand.RECALL),
                    ("Save pressure memory", codec.SideCommand.SAVE),
                )
            ),
            *(
                (label,
                 _hex(codec.side_frame(command, app.MODELS["6ZONE"].side_selectors[0])),
                 "Whole side on 6ZONE")
                for label, command in (
                    ("Auto-fill", codec.SideCommand.AUTO_FILL),
                    ("Recall pressure memory", codec.SideCommand.RECALL),
                    ("Save pressure memory", codec.SideCommand.SAVE),
                )
            ),
        ),
    ))


def channels() -> str:
    return _block(_table(
        ("Model", "Pressure zone", "Numeric selector"),
        (
            (model.name, zone.label, f"`{zone.channel}`")
            for model in app.MODELS.values()
            for zone in model.zones
        ),
    ))


BLOCKS: list[Block] = [
    (GUIDE, "smart-zone-profiles", profiles),
    (GUIDE, "smart-zone-transport", transport),
    (GUIDE, "smart-zone-commands", commands),
    (GUIDE, "smart-zone-channels", channels),
]


def solaire_layouts() -> str:
    profile = app.SOLAIRE
    return _block(
        _table(
            ("Mattress choice", "Pressure channels"),
            (
                (layout.label, ", ".join(f"{z.label} = {z.channel}" for z in layout.zones))
                for layout in app.SOLAIRE_LAYOUTS.values()
            ),
        ),
        _table(
            ("Name prefix", "Minimum characteristics", "Write and notify", "Retry delay", "Poll interval"),
            ((f"`{app.SOLAIRE_PREFIX}`", str(profile.min_characteristics), f"`{profile.notifiers[0]}`",
              f"{(profile.subscribe_retry or 0) * 1000:g} ms", f"{app.POLL_INTERVAL * 1000:g} ms"),),
        ),
    )


def solaire_commands() -> str:
    rows = []
    for ch, selector, scope in ((0, "0", "Single or side 2"), (1, "1", "Side 1")):
        rows.extend((
            ("Check pressure", "Side 1" if ch else "Side 2",
             _hex(codec.channel_frame(codec.ChannelCommand.SELECT, ch))),
            ("Increase pressure", scope, _hex(codec.channel_frame(codec.ChannelCommand.FILL, ch))),
            ("Decrease pressure", scope, _hex(codec.channel_frame(codec.ChannelCommand.DEFLATE, ch))),
        ))
        for label, command in (
            ("Recall memory 1", codec.SideCommand.RECALL),
            ("Save memory 1", codec.SideCommand.SAVE),
            ("Recall memory 2", codec.SideCommand.RECALL_SECOND),
            ("Save memory 2", codec.SideCommand.SAVE_SECOND),
        ):
            rows.append((label, scope, _hex(codec.side_frame(command, selector))))
    rows.extend((
        ("Automatic fill on", "Mattress", _hex(codec.AUTO_FILL[True])),
        ("Automatic fill off", "Mattress", _hex(codec.AUTO_FILL[False])),
        ("Settings query", "Mattress", _hex(codec.STATUS_QUERY)),
        ("Pressure query", "Mattress", _hex(codec.EXTENDED_QUERY)),
    ))
    return _block(_table(("Command", "Scope", "Frame"), rows))


BLOCKS.extend([
    (GUIDE, "solaire-layouts", solaire_layouts),
    (GUIDE, "solaire-commands", solaire_commands),
])
