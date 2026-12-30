"""What a tool gives back."""
from typing import Any, NamedTuple


LONGEST = 10 * 60  # seconds that a call may take: as long as the longest foreground command of Claude Code
SEEN = "/dev/shm/seen-"  # and the name of a client: the last screen that it got


class Answer(NamedTuple):
    text: str
    pictures: list[bytes] = []  # PNG files, for the client to see
    file: bytes = b""  # for the host to save
    viewer: dict[str, Any] = {}


class Problem(Exception):
    """An error the caller can act on. Its text says what to do next."""

    def __init__(self, text: str, pictures: list[bytes] = [], file: bytes = b"") -> None:
        super().__init__(text)
        self.answer = Answer(text, pictures, file)
