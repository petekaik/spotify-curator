"""Deezer client tests — mocked HTTP only, no real calls."""

from unittest.mock import MagicMock

import requests

from src.discovery.sources.deezer import DeezerClient


def _response(payload, error=None):
    resp = MagicMock()
    resp.json.return_value = payload
    if error is not None:
        resp.raise_for_status.side_effect = error
    return resp


class TestTopTracks:
    def test_resolves_artist_then_returns_titles(self):
        session = MagicMock()
        session.get.side_effect = [
            _response({"data": [{"id": 399, "name": "Radiohead"}]}),
            _response({"data": [{"title": "Creep"}, {"title": "Karma Police"}, {"title": ""}]}),
        ]
        titles = DeezerClient(session).top_tracks("Radiohead", limit=5)

        assert titles == ["Creep", "Karma Police"]
        assert "search/artist" in session.get.call_args_list[0].args[0]
        assert "/artist/399/top" in session.get.call_args_list[1].args[0]

    def test_unknown_artist_returns_empty(self):
        session = MagicMock()
        session.get.return_value = _response({"data": []})
        assert DeezerClient(session).top_tracks("Nobody") == []

    def test_http_error_returns_empty(self):
        session = MagicMock()
        session.get.return_value = _response({}, error=requests.HTTPError("503"))
        assert DeezerClient(session).top_tracks("Radiohead") == []

    def test_respects_limit(self):
        session = MagicMock()
        session.get.side_effect = [
            _response({"data": [{"id": 1}]}),
            _response({"data": [{"title": f"T{i}"} for i in range(10)]}),
        ]
        assert DeezerClient(session).top_tracks("X", limit=2) == ["T0", "T1"]
