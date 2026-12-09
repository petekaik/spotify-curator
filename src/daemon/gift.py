"""Render the weekly gift message (issue #10).

Pure template: a run dict (playlists.json shape, or the dict `run_weekly_digest`
returns) in, plain text out. Hermes cron runs this with `--no-agent`, so the
text is delivered verbatim -- no run ids, counts, warnings or paths.
"""

from __future__ import annotations

import random

# The only place mood emoji live.
MOOD_EMOJI = {
    "cheerful": "☀️",
    "calming": "🌊",
    "stimulating": "⚡",
    "focus": "🎯",
    "melancholic": "🌧",
    "energetic": "🔥",
}

_NUMBER_WORDS = {1: "One", 2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six"}


def _artist_line(artists: list[str]) -> str:
    if len(artists) >= 3:
        return ", ".join(artists[:3]) + " and more"
    return ", ".join(artists)


def render_gift(run: dict) -> str:
    """Return the gift message, or "" when the run produced no playlists."""
    playlists = run.get("playlists") or []
    if not playlists:
        return ""

    blocks = []
    for playlist in playlists:
        mood = playlist.get("mood", "")
        style = playlist.get("style", "")
        if mood:
            heading = f"{MOOD_EMOJI.get(mood, '')} {mood.title()}".strip()
        elif style:  # styles share one generic note instead of a per-mood emoji
            heading = f"♪ {style.title()}"
        else:
            heading = ""
        lines = [heading] if heading else []
        names = _artist_line(playlist.get("artists") or [])
        if names:
            lines.append(names)
        if playlist.get("url"):
            lines.append(playlist["url"])
        blocks.append("\n".join(lines))

    count = _NUMBER_WORDS.get(len(playlists), str(len(playlists)))
    parts = [
        "🎁 Fresh picks for your week",
        f"{count} new mixes, curated for you this Sunday.",
        *blocks,
    ]

    pairs = [
        (artist, playlist.get("mood") or playlist.get("style") or "")
        for playlist in playlists
        for artist in (playlist.get("artists") or [])
    ]
    if pairs:
        seed = str(run.get("id") or run.get("run_id") or "")
        artist, label = random.Random(seed).choice(pairs)
        parts.append(f"Start here: {artist}, from your {label.title()} mix.")

    parts.append("Enjoy the listening. 🎧")
    return "\n\n".join(parts)
