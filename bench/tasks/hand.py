"""What the scripted drivers of the creative tasks share: looking at the picture alone, waiting for it, and clicking."""

import time
from typing import Any

from tasklib import Driver


class Hand:
    def __init__(self, p: dict[str, Any], d: Driver) -> None:
        self.p, self.d = p, d

    def look(self) -> str:
        """Only the picture. The driver's own way to look also reads controls, which takes ten times as long."""
        return self.d.cli.cua(self.d.id, "get_desktop_state")["screenshot_png_b64"]  # type: ignore[no-any-return]

    def calm(self, most: float = 2) -> None:
        """Until four looks in a row are equal, but not long, because a text cursor blinks."""
        end, looks = time.monotonic() + most, [self.look()]
        while time.monotonic() < end and (len(looks) < 4 or len(set(looks[-4:])) > 1):
            time.sleep(0.04)
            looks.append(self.look())

    def changed(self, act: Any, seconds: float = 60) -> None:
        """Until the screen shows what was done."""
        self.calm()
        before = self.look()
        act()
        self.d.until(lambda: self.look() != before, "a change on the screen", seconds)
        self.calm()

    def pixel(self, x: float, y: float) -> str:
        shot = self.d.box.sh(
            f"ffmpeg -v error -f x11grab -video_size 2x2 -i $DISPLAY+{round(x)},{round(y)} -frames:v 1 "
            "-pix_fmt rgb24 -f rawvideo -"
        )
        return "#" + shot.stdout[:3].hex()

    @staticmethod
    def show(v: float) -> str:
        return f"{round(v, 4) + 0:.4f}".rstrip("0").rstrip(".")
