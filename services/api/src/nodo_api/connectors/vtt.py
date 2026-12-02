from __future__ import annotations

import re
from dataclasses import dataclass

_TIMING = re.compile(
    r"(?P<start>\d{2}:\d{2}:\d{2}[.,]\d{3})\s+-->\s+"
    r"(?P<end>\d{2}:\d{2}:\d{2}[.,]\d{3})"
)
_SPEAKER = re.compile(r"^([^:]{1,80}):\s+(.+)$")


@dataclass(frozen=True, slots=True)
class VttCue:
    start_ms: int
    end_ms: int
    speaker: str
    text: str


def parse_vtt(content: bytes) -> tuple[VttCue, ...]:
    text = content.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
    cues: list[VttCue] = []
    blocks = re.split(r"\n{2,}", text)
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        timing_index = next((i for i, line in enumerate(lines) if _TIMING.match(line)), None)
        if timing_index is None:
            continue
        match = _TIMING.match(lines[timing_index])
        assert match is not None
        spoken = " ".join(lines[timing_index + 1 :]).strip()
        if not spoken:
            continue
        speaker_match = _SPEAKER.match(spoken)
        speaker = speaker_match.group(1).strip() if speaker_match else "Speaker 1"
        body = speaker_match.group(2).strip() if speaker_match else spoken
        cues.append(
            VttCue(_milliseconds(match["start"]), _milliseconds(match["end"]), speaker, body)
        )
    if not cues:
        raise ValueError("The Zoom transcript contains no readable captions")
    return tuple(cues)


def _milliseconds(value: str) -> int:
    hours, minutes, seconds = value.replace(",", ".").split(":")
    return int(hours) * 3_600_000 + int(minutes) * 60_000 + int(float(seconds) * 1000)
