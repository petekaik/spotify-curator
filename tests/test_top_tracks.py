"""Top-tracks fallback chain: ListenBrainz (token) -> Deezer (keyless) -> Spotify albums."""

from unittest.mock import MagicMock, patch

from src.discovery.ranking import Candidate
from src.playlist.builder import PlaylistBuilder, top_track_names


def _patch_sources(lb_names, deezer_names):
    lb = MagicMock()
    lb.get_top_recordings.return_value = lb_names
    dz = MagicMock()
    dz.top_tracks.return_value = deezer_names
    return (
        patch("src.discovery.sources.listenbrainz.ListenBrainzClient", return_value=lb),
        patch("src.discovery.sources.deezer.DeezerClient", return_value=dz),
        lb,
        dz,
    )


class TestTopTrackNames:
    def test_token_set_uses_listenbrainz(self):
        lb_patch, dz_patch, lb, dz = _patch_sources(["A", "B"], ["C"])
        with lb_patch, dz_patch:
            names = top_track_names(Candidate(name="Artist", mbid="mbid-1"))
        assert names == ["A", "B"]
        lb.get_top_recordings.assert_called_once_with("mbid-1", limit=5)
        dz.top_tracks.assert_not_called()

    def test_no_token_falls_back_to_deezer(self):
        # Without a token ListenBrainz returns [] (it never calls the API).
        lb_patch, dz_patch, lb, dz = _patch_sources([], ["C", "D"])
        with lb_patch, dz_patch:
            names = top_track_names(Candidate(name="Artist", mbid="mbid-1"))
        assert names == ["C", "D"]
        dz.top_tracks.assert_called_once_with("Artist", limit=5)

    def test_empty_deezer_leaves_spotify_to_fill(self):
        lb_patch, dz_patch, lb, dz = _patch_sources([], [])
        api = MagicMock()
        api._sp._get.return_value = {"tracks": {"items": []}}
        api.artist_top_tracks_via_albums.return_value = [
            {
                "id": "album-track",
                "name": "From the album",
                "uri": "spotify:track:album-track",
                "duration_ms": 1000,
                "album_name": "Album",
            }
        ]
        with lb_patch, dz_patch:
            assert top_track_names(Candidate(name="Artist", mbid="mbid-1")) == []
            builder = PlaylistBuilder(api, min_request_interval=0, top_tracks=top_track_names)
            [(_, tracks)] = builder.fetch_tracks_for_artists([(Candidate(name="Artist"), "sid")], 1)

        assert tracks[0]["id"] == "album-track"
        api.artist_top_tracks_via_albums.assert_called_once()
