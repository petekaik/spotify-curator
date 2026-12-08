"""Deezer API client — keyless top-tracks fallback.

Used only when ListenBrainz top recordings are unavailable (no
LISTENBRAINZ_TOKEN or a failed call) and before falling back to
Spotify's album order. No auth, no key, public JSON.

API docs: https://developers.deezer.com/api
"""

from __future__ import annotations

import logging

import requests

log = logging.getLogger(__name__)

API_BASE = "https://api.deezer.com"


class DeezerClient:
    """Two calls: find the artist id by name, then that artist's top tracks."""

    def __init__(self, session: requests.Session | None = None, timeout: int = 10):
        self._session = session or requests.Session()
        self._timeout = timeout

    def top_tracks(self, artist_name: str, limit: int = 5) -> list[str]:
        """Most popular track titles for the artist, or [] when Deezer misses it.

        Deezer's catalogue is thin for obscure artists; an empty result is normal.
        """
        try:
            found = self._session.get(
                f"{API_BASE}/search/artist",
                params={"q": artist_name, "limit": 1},
                timeout=self._timeout,
            )
            found.raise_for_status()
            items = found.json().get("data") or []
            if not items:
                return []
            top = self._session.get(
                f"{API_BASE}/artist/{items[0]['id']}/top",
                params={"limit": limit},
                timeout=self._timeout,
            )
            top.raise_for_status()
            return [track["title"] for track in top.json().get("data", []) if track.get("title")][
                :limit
            ]
        except (requests.RequestException, KeyError, ValueError) as e:
            log.warning(f"Deezer top tracks failed for {artist_name}: {e}")
            return []
