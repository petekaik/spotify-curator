"""Tests for the weekly gift message (issue #10)."""

import re

from src.daemon.gift import MOOD_EMOJI, render_gift

MOODS = ["cheerful", "calming", "stimulating", "focus", "melancholic", "energetic"]

ARTISTS = {
    "cheerful": ["Alvvays", "Ichiko Aoba", "Hovvdy", "Beach House", "Real Estate"],
    "calming": ["Ichiko Aoba", "Grouper", "Hiroshi Yoshimura", "Nala Sinephro"],
    "stimulating": ["Bicep", "Jon Hopkins", "Four Tet", "Floating Points"],
    "focus": ["Nils Frahm", "Ólafur Arnalds", "Hania Rani", "GoGo Penguin"],
    "melancholic": ["Phoebe Bridgers", "Sufjan Stevens", "Novo Amor", "Bon Iver"],
    "energetic": ["IDLES", "Fontaines D.C.", "Viagra Boys", "Squid"],
}


def _playlist(mood, artists=None, url=None):
    return {
        "mood": mood,
        "name": f"Weekly {mood.title()}",
        "url": url or f"https://open.spotify.com/playlist/{mood}",
        "n_tracks": 12,
        "artists": ARTISTS[mood] if artists is None else artists,
    }


def _run(playlists, run_id="20261129T090000123456", **extra):
    return {"id": run_id, "dry_run": False, "playlists": playlists, **extra}


class TestRenderGift:
    def test_six_playlists_render_six_three_line_blocks(self):
        """Criterion 1."""
        text = render_gift(_run([_playlist(m) for m in MOODS]))

        assert "🎁 Fresh picks for your week" in text
        assert "Six new mixes, curated for you this Sunday." in text
        for mood in MOODS:
            names = ", ".join(ARTISTS[mood][:3]) + " and more"
            block = f"{MOOD_EMOJI[mood]} {mood.title()}\n{names}\nhttps://open.spotify.com/playlist/{mood}"
            assert block in text

    def test_styles_render_under_their_own_heading(self):
        """Issue #27: style playlists get a generic heading, not an emoji or a blank line."""
        run = _run(
            [
                _playlist("cheerful"),
                {
                    "style": "post-rock",
                    "name": "Weekly Post-Rock",
                    "url": "https://open.spotify.com/playlist/pr",
                    "n_tracks": 10,
                    "artists": ["Slint", "Tortoise"],
                },
            ]
        )
        text = render_gift(run)

        assert "♪ Post-Rock" in text
        assert "Slint, Tortoise" in text
        assert "https://open.spotify.com/playlist/pr" in text
        assert "Two new mixes" in text

    def test_failed_moods_are_left_out_without_mention(self):
        """Criterion 2."""
        playlists = [_playlist(m) for m in ("cheerful", "calming", "stimulating", "energetic")]
        text = render_gift(
            _run(
                playlists,
                warnings=[
                    "Mood focus failed: listenbrainz_down (API down)",
                    "Mood melancholic failed: x",
                ],
                errors=["Fatal: something"],
            )
        )

        assert "Four new mixes" in text
        assert text.count("https://open.spotify.com/playlist/") == 4
        lowered = text.lower()
        for word in ("error", "warning", "failed"):
            assert word not in lowered

    def test_no_playlists_returns_empty_string(self):
        """Criterion 3."""
        assert render_gift(_run([])) == ""
        assert render_gift({}) == ""

    def test_no_technical_detail_leaks(self):
        """Criterion 4."""
        run_id = "20261129T090000123456"
        text = render_gift(_run([_playlist(m) for m in MOODS], run_id=run_id))

        assert run_id not in text
        assert not re.search(r"\d", re.sub(r"https?://\S+", "", text))
        lowered = text.lower()
        for leak in ("dry", "warning", "error", "/opt", "data_dir"):
            assert leak not in lowered

    def test_start_here_is_reproducible_and_from_the_run(self):
        """Criterion 5."""
        playlists = [_playlist(m) for m in MOODS]
        first = render_gift(_run(playlists))
        second = render_gift(_run(playlists))
        assert first == second

        match = re.search(r"Start here: (.+), from your (\w+) mix\.", first)
        assert match
        artist, mood = match.groups()
        moods_for_artist = {p["mood"] for p in playlists if artist in p["artists"]}
        assert mood in {m.title() for m in moods_for_artist}

    def test_fewer_than_three_artists_has_no_and_more(self):
        """Criterion 6."""
        text = render_gift(_run([_playlist("calming", artists=["A", "B"])]))

        assert "A, B" in text
        assert "and more" not in text
