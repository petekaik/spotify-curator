"""Unit tests for the ranking algorithm (FP-4)."""

import math
from datetime import datetime

import pytest

from src.analyzer.types import TrackFeatures, UserProfile
from src.discovery.ranking import (
    Candidate,
    TuningConfig,
    deduplicate_candidates,
    discovery_bonus_score,
    emerging_signal_score,
    feature_match_score,
    genre_match_score,
    geo_bonus_score,
    mainstream_penalty,
    rank_artists,
    score_artist,
)

# ────────────────────────────────────────────────────────────
# Fixtures
# ────────────────────────────────────────────────────────────


@pytest.fixture
def profile():
    """User profile that loves indie rock and dream pop."""
    return UserProfile(
        user_id="u1",
        updated_at=datetime(2026, 7, 8),
        genre_weights={
            "indie rock": 0.30,
            "dream pop": 0.20,
            "shoegaze": 0.15,
            "post-rock": 0.10,
            "ambient": 0.05,
            "noise pop": 0.05,
            # rest sums to ~0.15 across less-weighted genres
        },
        artist_weights={"phoebe bridgers": 0.5, "big thief": 0.3, "radiohead": 0.2},
        features_centroid=TrackFeatures(
            tempo=110.0,
            energy=0.6,
            valence=0.5,
            danceability=0.4,
            acousticness=0.6,
            instrumentalness=0.2,
            speechiness=0.05,
            liveness=0.2,
        ),
    )


@pytest.fixture
def candidate_matching_genres():
    """Artist that perfectly matches the user's genres."""
    return Candidate(
        name="New Indie Artist",
        mbid="abc",
        genres=["indie rock", "dream pop"],
        listeners=5_000,
        playcount=50_000,
        album_count=2,
        source="musicbrainz:tag",
    )


@pytest.fixture
def candidate_wrong_genres():
    """Artist that plays a totally different genre."""
    return Candidate(
        name="Country Singer",
        mbid="def",
        genres=["country", "outlaw country"],
        listeners=2_000,
        playcount=20_000,
        album_count=5,
        source="musicbrainz:tag",
    )


@pytest.fixture
def candidate_mainstream():
    """Very popular artist — should get mainstream penalty."""
    return Candidate(
        name="Taylor Swift",
        mbid="ghi",
        genres=["pop", "country pop"],
        listeners=5_000_000,
        playcount=500_000_000,
        album_count=11,
        source="musicbrainz:tag",
    )


# ────────────────────────────────────────────────────────────
# Component tests
# ────────────────────────────────────────────────────────────


class TestGenreMatch:
    def test_perfect_genre_overlap(self, profile):
        score = genre_match_score(["indie rock"], profile.genre_weights)
        # 0.30 * 2.5 squash = 0.75
        assert score == pytest.approx(0.75, abs=0.01)

    def test_no_genre_overlap(self, profile):
        score = genre_match_score(["k-pop"], profile.genre_weights)
        assert score == 0.0

    def test_multiple_genres(self, profile):
        score = genre_match_score(
            ["indie rock", "dream pop", "shoegaze"],
            profile.genre_weights,
        )
        # (0.30 + 0.20 + 0.15) * 2.5 = 1.625 → capped at 1.0
        assert score == 1.0

    def test_empty_candidate_genres(self, profile):
        assert genre_match_score([], profile.genre_weights) == 0.0

    def test_empty_profile_genres(self):
        assert genre_match_score(["indie"], {}) == 0.0


class TestEmergingSignal:
    def test_no_listeners_neutral(self):
        c = Candidate(name="X", listeners=0)
        assert emerging_signal_score(c) == 0.5

    def test_low_listeners_high_score(self):
        c = Candidate(name="X", listeners=1_000)
        # default cap 50k: 1 - log10(1000) / log10(50k) = 1 - 3 / 4.699 = 0.362
        assert emerging_signal_score(c) == pytest.approx(1 - 3 / math.log10(50_000))

    def test_very_low_listeners(self):
        c = Candidate(name="X", listeners=10)
        # 1 - log10(10) / log10(50k) = 1 - 1 / 4.699 = 0.787
        score = emerging_signal_score(c)
        assert score == pytest.approx(1 - 1 / math.log10(50_000))

    def test_high_listeners_low_score(self):
        c = Candidate(name="X", listeners=1_000_000)
        # log10(1M) = 6, 6/5 > 1, clamped to 0
        assert emerging_signal_score(c) == 0.0

    def test_listenbrainz_blended(self):
        c = Candidate(name="X", listeners=1_000, listenbrainz_similarity=0.9)
        # 0.7 * listener score + 0.3 * 0.9
        expected = 0.7 * (1 - 3 / math.log10(50_000)) + 0.3 * 0.9
        assert emerging_signal_score(c) == pytest.approx(expected)


class TestFeatureMatch:
    def test_no_features_neutral(self, profile):
        assert feature_match_score(None, profile.features_centroid) == 0.5
        assert feature_match_score(TrackFeatures(), None) == 0.5

    def test_identical_features(self, profile):
        score = feature_match_score(profile.features_centroid, profile.features_centroid)
        assert score == pytest.approx(1.0, abs=0.01)

    def test_opposite_features(self, profile):
        """All features at extremes should give a low (but not 0) match score."""
        # Profile centroid: tempo=110, energy=0.6 etc.
        # Opposite: max tempo, min everything else
        opposite = TrackFeatures(
            tempo=250.0,
            energy=0.0,
            valence=0.0,
            danceability=0.0,
            acousticness=0.0,
            instrumentalness=0.0,
            speechiness=0.0,
            liveness=0.0,
        )
        score = feature_match_score(opposite, profile.features_centroid)
        # Should be noticeably less than the centroid match (1.0)
        # but not necessarily 0 (features aren't all independent)
        assert score < 0.7, f"opposite features should give low score, got {score}"
        # And clearly worse than a close match
        close = TrackFeatures(
            tempo=120.0,
            energy=0.55,
            valence=0.45,
            danceability=0.35,
            acousticness=0.55,
            instrumentalness=0.25,
            speechiness=0.04,
            liveness=0.25,
        )
        close_score = feature_match_score(close, profile.features_centroid)
        assert score < close_score


class TestDiscoveryBonus:
    def test_one_album_full_bonus(self):
        c = Candidate(name="X", album_count=1)
        assert discovery_bonus_score(c, TuningConfig()) == 1.0

    def test_many_albums_no_bonus(self):
        c = Candidate(name="X", album_count=20)
        assert discovery_bonus_score(c, TuningConfig()) == 0.0

    def test_interpolation(self):
        c = Candidate(name="X", album_count=5)
        # 1-10 range: 5 is halfway
        score = discovery_bonus_score(c, TuningConfig())
        assert 0.4 < score < 0.6

    def test_unknown_count(self):
        c = Candidate(name="X", album_count=0)
        assert discovery_bonus_score(c, TuningConfig()) == 0.5


class TestMainstreamPenalty:
    def test_below_threshold_no_penalty(self):
        c = Candidate(name="X", listeners=1_250)
        assert mainstream_penalty(c, TuningConfig()) == 0.0

    def test_above_threshold(self):
        c = Candidate(name="X", listeners=25_000)
        # 25k / 1.25k = 20, log10(20) ≈ 1.3, /2 ≈ 0.65
        assert mainstream_penalty(c, TuningConfig()) == pytest.approx(0.65, abs=0.01)

    def test_very_mainstream(self):
        c = Candidate(name="X", listeners=5_000_000)
        # 5M / 10k = 500, log10(500) ≈ 2.7, /2 > 1, clamped to 1.0
        assert mainstream_penalty(c, TuningConfig()) == 1.0


class TestGeoBonus:
    def test_no_preferred_tags(self):
        c = Candidate(name="X", tags=["finnish"])
        assert geo_bonus_score(c, []) == 0.0

    def test_match(self):
        c = Candidate(name="X", tags=["Finnish", "Helsinki"])
        score = geo_bonus_score(c, ["finnish"])
        assert score == pytest.approx(1 / 3, abs=0.01)

    def test_multiple_matches_cap(self):
        c = Candidate(name="X", tags=["finnish", "helsinki", "nordic", "suomi"])
        score = geo_bonus_score(c, ["finnish", "helsinki", "nordic"])
        # 3 matches, capped at 1.0
        assert score == 1.0

    def test_no_match(self):
        c = Candidate(name="X", tags=["rock"])
        assert geo_bonus_score(c, ["finnish"]) == 0.0


# ────────────────────────────────────────────────────────────
# End-to-end scoring
# ────────────────────────────────────────────────────────────


class TestScoreArtist:
    def test_indie_artist_outscores_mainstream(
        self, profile, candidate_matching_genres, candidate_mainstream
    ):
        score_indie, _ = score_artist(candidate_matching_genres, profile)
        score_mainstream, _ = score_artist(candidate_mainstream, profile)
        assert score_indie > score_mainstream

    def test_genre_match_artist_outscores_wrong_genre(
        self, profile, candidate_matching_genres, candidate_wrong_genres
    ):
        score_match, _ = score_artist(candidate_matching_genres, profile)
        score_wrong, _ = score_artist(candidate_wrong_genres, profile)
        assert score_match > score_wrong

    def test_breakdown_has_all_components(self, profile, candidate_matching_genres):
        _, components = score_artist(candidate_matching_genres, profile)
        expected = {
            "genre_match",
            "emerging_signal",
            "feature_match",
            "discovery_bonus",
            "geo_bonus",
            "mainstream_penalty",
        }
        assert set(components.keys()) == expected

    def test_score_is_sum_of_components(self, profile, candidate_matching_genres):
        total, components = score_artist(candidate_matching_genres, profile)
        assert total == pytest.approx(sum(components.values()), abs=0.001)

    def test_geo_bonus_increases_score(self, profile, candidate_matching_genres):
        score_no_geo, _ = score_artist(candidate_matching_genres, profile)
        # Add finnish to candidate's tags
        candidate_matching_genres.tags.append("finnish")
        score_with_geo, _ = score_artist(
            candidate_matching_genres, profile, preferred_geo_tags=["finnish"]
        )
        assert score_with_geo > score_no_geo


class TestConfigValidation:
    def test_default_config_valid(self):
        TuningConfig().validate()  # should not raise

    def test_invalid_weight_raises(self):
        c = TuningConfig(genre_match=2.0)
        with pytest.raises(ValueError, match="genre_match"):
            c.validate()

    def test_invalid_penalty_raises(self):
        c = TuningConfig(mainstream_penalty=0.5)  # should be ≤ 0
        with pytest.raises(ValueError, match="mainstream_penalty"):
            c.validate()

    @pytest.mark.parametrize("count", [0, 3, 10])
    def test_style_count_in_range_valid(self, count):
        TuningConfig(style_count=count).validate()  # 0 disables styles, 10 is the cap

    @pytest.mark.parametrize("count", [-1, 11])
    def test_style_count_out_of_range_raises(self, count):
        with pytest.raises(ValueError, match="style_count"):
            TuningConfig(style_count=count).validate()

    def test_style_count_saved_and_loaded(self, tmp_path):
        from src.discovery.ranking import load_tuning, update_tuning

        path = tmp_path / "t.json"
        update_tuning({"style_count": 5}, path)
        assert load_tuning(path).style_count == 5

    def test_update_rejects_out_of_range_style_count(self, tmp_path):
        from src.discovery.ranking import update_tuning

        with pytest.raises(ValueError):
            update_tuning({"style_count": 20}, tmp_path / "t.json")
        assert not (tmp_path / "t.json").exists()


class TestRankArtists:
    def test_orders_by_score(
        self, profile, candidate_matching_genres, candidate_wrong_genres, candidate_mainstream
    ):
        ranked = rank_artists(
            [candidate_wrong_genres, candidate_mainstream, candidate_matching_genres],
            profile,
        )
        # Matching genres should be first
        assert ranked[0][0].name == "New Indie Artist"
        # Mainstream last
        assert ranked[-1][0].name == "Taylor Swift"

    def test_limit(self, profile, candidate_matching_genres, candidate_wrong_genres):
        ranked = rank_artists(
            [candidate_matching_genres, candidate_wrong_genres],
            profile,
            limit=1,
        )
        assert len(ranked) == 1


class TestDeduplicate:
    def test_dedup_by_name_case_insensitive(self):
        """Multiple entries for same artist: keep the one with most data."""
        c1 = Candidate(name="Phoebe Bridgers", listeners=1000)
        c2 = Candidate(name="phoebe bridgers", listeners=2000)
        # c3 has the MOST data: spotify_id (2.0) + mbid (1.0) + listeners (1.0) + genres (0.5*N)
        c3 = Candidate(
            name="Phoebe Bridgers",
            mbid="mbid-x",
            spotify_id="spotify-uuid",
            genres=["indie", "sad girl", "indie rock"],
            listeners=3000,
        )
        result = deduplicate_candidates([c1, c2, c3])
        assert len(result) == 1
        # The most data-rich candidate wins
        assert result[0].spotify_id == "spotify-uuid"

    def test_dedup_different_names_kept(self):
        c1 = Candidate(name="Artist A")
        c2 = Candidate(name="Artist B")
        result = deduplicate_candidates([c1, c2])
        assert len(result) == 2

    def test_dedup_empty(self):
        assert deduplicate_candidates([]) == []


class TestSavedTuning:
    def test_defaults_when_nothing_saved(self, tmp_path):
        from src.discovery.ranking import TuningConfig, load_tuning

        assert load_tuning(tmp_path / "none.json") == TuningConfig()

    def test_update_merges_and_persists(self, tmp_path):
        from src.discovery.ranking import load_tuning, update_tuning

        path = tmp_path / "t.json"
        update_tuning({"geo_bonus": 0.2, "mood_tags": {"focus": "post-rock"}}, path)
        cfg = load_tuning(path)
        assert cfg.geo_bonus == 0.2
        assert cfg.mood_tags["focus"] == "post-rock"
        assert cfg.mood_tags["calming"] == "ambient"

    @pytest.mark.parametrize(
        "changes",
        [
            {"nope": 1},
            {"genre_match": 2},
            {"mood_tags": {"party": "edm"}},
            {"mood_tags": {"focus": ""}},
        ],
    )
    def test_rejects_invalid_changes(self, tmp_path, changes):
        from src.discovery.ranking import update_tuning

        with pytest.raises(ValueError):
            update_tuning(changes, tmp_path / "t.json")
        assert not (tmp_path / "t.json").exists()

    def test_corrupt_file_raises_clear_error(self, tmp_path):
        from src.discovery.ranking import load_tuning

        bad = tmp_path / "t.json"
        bad.write_text("{not json")
        with pytest.raises(ValueError, match="not valid JSON"):
            load_tuning(bad)

    def test_rank_artists_uses_saved_geo_tags(self, tmp_path, monkeypatch):
        from src.discovery import ranking

        monkeypatch.setattr(ranking, "TUNING_PATH", tmp_path / "t.json")
        profile = UserProfile(user_id="u", updated_at=datetime.now())
        local = ranking.Candidate(name="Local", tags=["finnish"], listeners=1000)
        other = ranking.Candidate(name="Other", tags=["swedish"], listeners=1000)
        before = dict((c.name, s) for c, s, _ in ranking.rank_artists([local, other], profile))
        ranking.update_tuning({"preferred_geo_tags": ["finnish"]})
        after = dict((c.name, s) for c, s, _ in ranking.rank_artists([local, other], profile))
        assert before["Local"] == before["Other"]
        assert after["Local"] > after["Other"]


class TestTuningTypes:
    @pytest.mark.parametrize(
        "changes",
        [{"preferred_geo_tags": "finnish"}, {"mood_tags": "post-rock"}],
    )
    def test_wrong_container_type_is_rejected(self, tmp_path, changes):
        from src.discovery.ranking import update_tuning

        with pytest.raises(ValueError):
            update_tuning(changes, tmp_path / "t.json")
        assert not (tmp_path / "t.json").exists()

    def test_reset_with_invalid_change_keeps_saved_tuning(self, tmp_path):
        from src.discovery.ranking import load_tuning, update_tuning

        path = tmp_path / "t.json"
        update_tuning({"geo_bonus": 0.2}, path)
        with pytest.raises(ValueError):
            update_tuning({"mainstream_penalty": 5}, path, reset=True)
        assert load_tuning(path).geo_bonus == 0.2

    def test_reset_restores_defaults_then_applies_changes(self, tmp_path):
        from src.discovery.ranking import TuningConfig, load_tuning, update_tuning

        path = tmp_path / "t.json"
        update_tuning({"geo_bonus": 0.2, "mood_tags": {"focus": "post-rock"}}, path)
        cfg = update_tuning({"mainstream_penalty": -0.5}, path, reset=True)
        assert cfg == load_tuning(path)
        assert cfg.geo_bonus == TuningConfig().geo_bonus
        assert cfg.mood_tags["focus"] == TuningConfig().mood_tags["focus"]
        assert cfg.mainstream_penalty == -0.5
