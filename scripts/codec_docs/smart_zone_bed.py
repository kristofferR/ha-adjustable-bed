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
