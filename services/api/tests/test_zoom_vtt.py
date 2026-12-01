from nodo_api.connectors.vtt import parse_vtt


def test_parse_zoom_vtt_with_speakers() -> None:
    cues = parse_vtt(
        b"""WEBVTT

1
00:00:01.000 --> 00:00:03.250
Alice: We should ship this week.

2
00:00:04.000 --> 00:00:06.000
Bob: I will prepare the release.
"""
    )

    assert [(cue.speaker, cue.start_ms, cue.text) for cue in cues] == [
        ("Alice", 1000, "We should ship this week."),
        ("Bob", 4000, "I will prepare the release."),
    ]
