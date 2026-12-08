"""Playlist construction — turn ranked candidates into a Spotify playlist.

Flow:
1. Take top N candidates from the ranking algorithm (FP-4)
2. For each candidate, resolve to a Spotify artist (search by name)
3. Fetch 2-3 top tracks per artist (via api_v2.artist_top_tracks_via_albums)
4. Shuffle with constraint: no 2 consecutive tracks from same artist
5. Create Spotify playlist via POST /me/playlists
6. Add tracks via POST /playlists/{id}/items (NEW endpoint, Feb 2026)
7. Return the playlist ID + URL
"""

from __future__ import annotations

import logging
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from src.discovery.ranking import Candidate
from src.spotify.api_v2 import SpotifyAPIv2

log = logging.getLogger(__name__)


@dataclass
class PlaylistTrack:
    """A track to be added to a playlist."""

    uri: str  # spotify:track:xyz
    name: str
    artist_name: str
    album_name: str = ""
    duration_ms: int = 0
    popularity: int = 0


@dataclass
class BuiltPlaylist:
    """Result of building a playlist (before writing to Spotify)."""

    name: str
    description: str
    tracks: list[PlaylistTrack] = field(default_factory=list)
    candidate_count: int = 0  # how many candidates we started with
    skipped_no_spotify: int = 0  # candidates not found on Spotify
    skipped_no_tracks: int = 0  # candidates with no top tracks
    total_artist_count: int = 0
    spotify_playlist_id: str | None = None  # populated after write


def _base_title(name: str) -> str:
    """'Song - Remastered 2011' / 'Song (Live)' -> 'song'."""
    return re.split(r" - | \(| \[", name.lower(), maxsplit=1)[0].strip()


def top_track_names(candidate: Candidate) -> list[str]:
    """Most-listened track names: ListenBrainz (token) -> Deezer (keyless) -> [].

    An empty list lets PlaylistBuilder fall back to Spotify's album order.
    """
    from src.discovery.sources.deezer import DeezerClient
    from src.discovery.sources.listenbrainz import ListenBrainzClient

    names = ListenBrainzClient().get_top_recordings(candidate.mbid or "", limit=5)
    if not names:
        names = DeezerClient().top_tracks(candidate.name, limit=5)
    return names


class PlaylistBuilder:
    """Build a Spotify playlist from ranked candidates.

    Usage:
        >>> api = SpotifyAPIv2(get_spotify_client())
        >>> builder = PlaylistBuilder(api)
        >>> ranked = rank_artists(candidates, profile, limit=30)
        >>> pl = builder.build(ranked, name="Indie Rising", tracks_per_artist=2)
        >>> pl = builder.write_to_spotify(pl, public=False)
        >>> print(f"https://open.spotify.com/playlist/{pl.spotify_playlist_id}")
    """

    def __init__(
        self,
        api: SpotifyAPIv2,
        min_request_interval: float = 0.1,
        top_tracks: Callable[[Candidate], list[str]] | None = None,
    ):
        """top_tracks: candidate -> track names, most listened first (see top_track_names).
        Spotify no longer reports popularity, so without it tracks come in album order."""
        self._api = api
        self._top_tracks = top_tracks
        self._min_interval = min_request_interval
        self._last_request = 0.0

    def _throttle(self) -> None:
        now = time.time()
        if (now - self._last_request) < self._min_interval:
            time.sleep(self._min_interval - (now - self._last_request))
        self._last_request = time.time()

    # ────────────────────────────────────────────────────────────
    # 1. Resolve candidates to Spotify artists
    # ────────────────────────────────────────────────────────────

    def _search_spotify_artist(self, candidate: Candidate) -> str | None:
        """Find the Spotify artist ID for a candidate.

        Strategy:
        1. If candidate already has spotify_id, use it
        2. Otherwise, search by name (limit 1)

        Returns:
            Spotify artist ID, or None if not found
        """
        if candidate.spotify_id:
            return candidate.spotify_id
        try:
            self._throttle()
            result = self._api.search_artists(candidate.name, limit=5)
            wanted = candidate.name.casefold()
            for item in result.get("artists", {}).get("items", []):
                if item.get("name", "").casefold() == wanted:
                    return item["id"]
        except Exception as e:
            log.warning(f"Spotify search failed for {candidate.name}: {e}")
        return None

    def resolve_candidates(self, candidates: list[Candidate]) -> list[tuple[Candidate, str]]:
        """Resolve each candidate to a Spotify artist ID.

        Returns:
            list of (candidate, spotify_artist_id) tuples
            Candidates that can't be resolved are silently dropped.
        """
        resolved: list[tuple[Candidate, str]] = []
        for c in candidates:
            sid = self._search_spotify_artist(c)
            if sid:
                resolved.append((c, sid))
            else:
                log.debug(f"No Spotify match for {c.name}")
        return resolved

    # ────────────────────────────────────────────────────────────
    # 2. Fetch top tracks per artist
    # ────────────────────────────────────────────────────────────

    def _known_tracks(self, candidate: Candidate, artist_id: str, n: int) -> list[dict]:
        """The artist's most-played songs (per top_tracks), found on Spotify by exact artist ID."""
        if not self._top_tracks:
            return []
        artist = candidate.name
        found: list[dict] = []
        for title in self._top_tracks(candidate)[: n * 3]:
            if len(found) == n:
                break
            self._throttle()
            q = f'track:"{title}" artist:"{artist}"'
            items = self._api._sp._get("search", q=q, type="track", limit=5)["tracks"]["items"]
            mine = [t for t in items if artist_id in {a["id"] for a in t["artists"]}]
            exact = [t for t in mine if t["name"].lower() == title.lower()]
            same_song = [t for t in mine if _base_title(t["name"]) == _base_title(title)]
            hit = (exact or same_song or [None])[0]
            if hit and hit["id"] not in {f["id"] for f in found}:
                found.append(
                    {
                        "id": hit["id"],
                        "name": hit["name"],
                        "uri": hit["uri"],
                        "duration_ms": hit.get("duration_ms", 0),
                        "album_name": hit.get("album", {}).get("name", ""),
                    }
                )
        return found

    def fetch_tracks_for_artists(
        self,
        resolved: list[tuple[Candidate, str]],
        tracks_per_artist: int = 2,
        max_albums_per_artist: int = 5,
    ) -> list[tuple[Candidate, list[dict]]]:
        """Fetch top tracks for each resolved artist.

        Args:
            resolved: list of (candidate, spotify_id) tuples
            tracks_per_artist: how many tracks per artist to include
            max_albums_per_artist: how many albums to scan for tracks

        Returns:
            list of (candidate, tracks) tuples
            Artists with no available tracks are silently dropped.
        """
        result: list[tuple[Candidate, list[dict]]] = []
        for c, sid in resolved:
            try:
                self._throttle()
                tracks = self._known_tracks(c, sid, tracks_per_artist)
                if len(tracks) < tracks_per_artist:
                    self._throttle()
                    have = {t["id"] for t in tracks}
                    tracks += [
                        t
                        for t in self._api.artist_top_tracks_via_albums(
                            sid,
                            max_albums=max_albums_per_artist,
                            tracks_per_album=tracks_per_artist,
                        )
                        if t["id"] not in have
                    ]
                if tracks:
                    result.append((c, tracks[:tracks_per_artist]))
                else:
                    log.debug(f"No tracks for {c.name}")
            except Exception as e:
                log.warning(f"Track fetch failed for {c.name}: {e}")
        return result

    # ────────────────────────────────────────────────────────────
    # 3. Shuffle with no-two-consecutive-same-artist constraint
    # ────────────────────────────────────────────────────────────

    def shuffle_no_adjacent(
        self,
        artist_tracks: list[tuple[Candidate, list[dict]]],
    ) -> list[dict]:
        """Shuffle tracks so no two consecutive tracks are from same artist.

        Greedy algorithm:
        1. Flatten all tracks, remember which artist each came from
        2. Shuffle track order
        3. Walk through and swap if consecutive artists match
        4. Repeat until no adjacent matches (or stuck — should be rare)

        Args:
            artist_tracks: list of (candidate, list_of_tracks)

        Returns:
            list of track dicts (shuffled)
        """
        # Flatten with artist tracking
        track_pool: list[tuple[Candidate, dict]] = []
        for cand, tracks in artist_tracks:
            for t in tracks:
                track_pool.append((cand, t))

        if not track_pool:
            return []

        # Try a few shuffle attempts
        for _attempt in range(10):
            random.shuffle(track_pool)
            if not self._has_adjacent_same_artist(track_pool):
                return [t for _, t in track_pool]

        # If we couldn't avoid adjacencies in 10 attempts, do swaps
        track_pool = self._fix_adjacent_swaps(track_pool)
        return [t for _, t in track_pool]

    def _has_adjacent_same_artist(self, track_pool: list[tuple[Candidate, dict]]) -> bool:
        for i in range(len(track_pool) - 1):
            if track_pool[i][0].name == track_pool[i + 1][0].name:
                return True
        return False

    def _fix_adjacent_swaps(
        self, track_pool: list[tuple[Candidate, dict]]
    ) -> list[tuple[Candidate, dict]]:
        """Swap tracks to break up adjacent same-artist runs."""
        result = list(track_pool)
        i = 0
        while i < len(result) - 1:
            if result[i][0].name == result[i + 1][0].name:
                # Find next track with different artist
                for j in range(i + 2, len(result)):
                    if result[j][0].name != result[i][0].name:
                        result[i + 1], result[j] = result[j], result[i + 1]
                        break
            i += 1
        return result

    # ────────────────────────────────────────────────────────────
    # 4. Build (without writing to Spotify)
    # ────────────────────────────────────────────────────────────

    def build(
        self,
        ranked: list[tuple[Candidate, float, dict]],
        name: str,
        description: str = "",
        tracks_per_artist: int = 2,
        max_albums_per_artist: int = 5,
    ) -> BuiltPlaylist:
        """Build a playlist from ranked candidates (in-memory only).

        Args:
            ranked: list of (candidate, score, components) from rank_artists()
            name: playlist name
            description: playlist description
            tracks_per_artist: 2-3 typical
            max_albums_per_artist: how deep to scan for tracks

        Returns:
            BuiltPlaylist with tracks populated, ready to write
        """
        # Step 1: Resolve to Spotify IDs
        candidates_only = [c for c, _, _ in ranked]
        resolved = self.resolve_candidates(candidates_only)
        skipped_no_spotify = len(candidates_only) - len(resolved)

        # Step 2: Fetch tracks
        artist_tracks = self.fetch_tracks_for_artists(
            resolved,
            tracks_per_artist=tracks_per_artist,
            max_albums_per_artist=max_albums_per_artist,
        )
        # How many resolved artists had no tracks
        skipped_no_tracks = len(resolved) - len(artist_tracks)

        # Step 3: Shuffle
        shuffled = self.shuffle_no_adjacent(artist_tracks)
        artist_by_uri = {t["uri"]: c.name for c, tracks in artist_tracks for t in tracks}

        # Step 4: Convert to PlaylistTrack objects
        pl_tracks = [
            PlaylistTrack(
                uri=t["uri"],
                name=t["name"],
                artist_name=artist_by_uri.get(t["uri"], ""),
                album_name=t.get("album_name", ""),
                duration_ms=t.get("duration_ms", 0),
                popularity=t.get("popularity", 0),
            )
            for t in shuffled
        ]

        # Step 5: Count distinct artists in final playlist
        artist_names = set()
        for cand, _ in artist_tracks:
            artist_names.add(cand.name)

        # Generate a default description if none provided
        if not description:
            description = (
                f"Auto-generated by Spotify Curator. "
                f"{len(artist_names)} emerging artists, {len(pl_tracks)} tracks."
            )

        return BuiltPlaylist(
            name=name,
            description=description,
            tracks=pl_tracks,
            candidate_count=len(candidates_only),
            skipped_no_spotify=skipped_no_spotify,
            skipped_no_tracks=skipped_no_tracks,
            total_artist_count=len(artist_names),
        )

    # ────────────────────────────────────────────────────────────
    # 5. Write to Spotify
    # ────────────────────────────────────────────────────────────

    def write_to_spotify(
        self,
        playlist: BuiltPlaylist,
        public: bool = False,
    ) -> BuiltPlaylist:
        """Create the playlist in Spotify and add all tracks.

        Uses NEW Feb 2026 endpoints:
        - POST /me/playlists (the non-deprecated create endpoint)
        - POST /playlists/{id}/items (the new add-items path)

        Args:
            playlist: BuiltPlaylist from build()
            public: whether the playlist should be public

        Returns:
            The same BuiltPlaylist with spotify_playlist_id populated
        """
        if not playlist.tracks:
            log.warning("No tracks to write, skipping Spotify call")
            return playlist

        # Step 1: Create the playlist
        # Endpoint: POST /me/playlists
        self._throttle()
        create_result = self._api._sp._post(
            "me/playlists",
            payload={
                "name": playlist.name,
                "description": playlist.description,
                "public": public,
            },
        )
        playlist.spotify_playlist_id = create_result.get("id")
        if not playlist.spotify_playlist_id:
            raise RuntimeError(f"Spotify create playlist returned no ID. Response: {create_result}")
        log.info(f"Created Spotify playlist: {playlist.spotify_playlist_id}")

        # Step 2: Add tracks in batches of 100 (Spotify limit)
        track_uris = [t.uri for t in playlist.tracks]
        for i in range(0, len(track_uris), 100):
            batch = track_uris[i : i + 100]
            self._throttle()
            self._api.playlist_add_items(playlist.spotify_playlist_id, batch)
            log.info(f"Added {len(batch)} tracks to playlist")

        return playlist
