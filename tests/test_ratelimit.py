"""Rate limits: respect Retry-After, never sleep for hours, stop calling a blocked source, remember it."""

import time
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import musicbrainzngs
import pytest
from spotipy.exceptions import SpotifyException

from src import ratelimit
from src.discovery.sources.listenbrainz import ListenBrainzClient
from src.discovery.sources.musicbrainz import MusicBrainzClient
from src.spotify.auth import _RateLimitedSpotify


def _resp(status, headers=None, data=None):
    r = MagicMock(status_code=status, headers=headers or {})
    r.json.return_value = data or {}
    return r


def test_short_retry_after_is_waited_out(tmp_path):
    client = ListenBrainzClient(cache_dir=tmp_path, min_request_interval=0)
    client._session = MagicMock()
    client._session.get.side_effect = [_resp(429, {"Retry-After": "2"}), _resp(200, data={"ok": 1})]
    with patch("src.ratelimit.time.sleep") as sleep:
        assert client._get("/x") == {"ok": 1}
    sleep.assert_called_once_with(2.0)


def test_spotify_long_retry_after_blocks_instead_of_sleeping():
    sp = _RateLimitedSpotify(auth="token")
    assert (
        sp._session.get_adapter("https://api.spotify.com").max_retries.respect_retry_after_header
        is False
    )
    err = SpotifyException(429, -1, "limited", headers={"Retry-After": "81626"})
    with (
        patch("spotipy.Spotify._internal_call", side_effect=err) as call,
        patch("src.ratelimit.time.sleep") as sleep,
        pytest.raises(ratelimit.Blocked),
    ):
        sp._internal_call("GET", "me", None, {})
    sleep.assert_not_called()
    with pytest.raises(ratelimit.Blocked):  # the rest of the run skips Spotify
        sp._internal_call("GET", "me", None, {})
    assert call.call_count == 1


def test_musicbrainz_503_blocks_the_source_for_the_rest_of_the_run(tmp_path):
    client = MusicBrainzClient(cache_dir=tmp_path)
    busy = musicbrainzngs.NetworkError("retried", HTTPError("u", 503, "Busy", {}, None))
    with patch(
        "src.discovery.sources.musicbrainz.musicbrainzngs.search_artists", side_effect=busy
    ) as call:
        with pytest.raises(ratelimit.Blocked):
            client._call("search_artists", query="a")
        with pytest.raises(ratelimit.Blocked):
            client._call("search_artists", query="b")
    assert call.call_count == 1


def test_block_persists_to_the_next_run(tmp_path):
    ratelimit.block("listenbrainz", 3600)
    assert ratelimit.STATE_PATH.exists()
    client = ListenBrainzClient(cache_dir=tmp_path)  # a new run: new client, same state file
    client._session = MagicMock()
    with pytest.raises(ratelimit.Blocked):
        client._get("/x")
    client._session.get.assert_not_called()
    assert ratelimit.retry_after({}) == ratelimit.DEFAULT_BLOCK_SECONDS
    assert ratelimit._load()["listenbrainz"] > time.time()
