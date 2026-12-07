"""The HHC apps' shared music page, rendered through each app's own writer."""

from collections.abc import Callable

from custom_components.adjustable_bed.beds.bedgear.music import CHANNEL_NAMES, MODES, Music
from custom_components.adjustable_bed.codec import motomotion as codec
from scripts.codec_docs._common import _hex


def sound_rows(
    writer: Callable[[str], bytes | None], start_volume: int
) -> list[tuple[str, str]]:
    """Each slider at its maximum and each sound mode's first send, as written.

    A mode chosen before the volume slider moves sends the page's start volume.
    """

    def frame(text: bytes) -> str:
        written = writer(text.decode("ascii"))
        assert written is not None
        return _hex(written)

    music = Music(volume=start_volume)
    return [
        *(
            (f"{channel.capitalize()} 22", frame(codec.music_command(letter, 22)))
            for channel, letter in zip(CHANNEL_NAMES, "MTBV", strict=True)
        ),
        *(
            (f"Initial {mode} sound, volume {start_volume}", frame(music.aggregate(mode)))
            for mode in MODES
        ),
    ]
