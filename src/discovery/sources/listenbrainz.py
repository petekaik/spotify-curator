"""ListenBrainz Labs API client for similarity-based discovery.

ListenBrainz is a project of the MetaBrainz foundation (same people as
MusicBrainz). Their "Labs" API provides ML-derived similar artists based
on actual listening data submitted by users — no Spotify popularity
bias.

The key endpoint: `similar-artists` takes a list of MusicBrainz IDs
(MBIDs) and returns similar artists with similarity scores.

API docs: https://listenbrainz.readthedocs.io/en/latest/users/api/index.html  # secretscan:ignore
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import requests

from src import ratelimit
from src.config import DATA_DIR

log = logging.getLogger(__name__)

LABS_BASE = "https://labs.api.listenbrainz.org"
API_BASE = "https://api.listenbrainz.org/1"
DEFAULT_CACHE_DIR = DATA_DIR / "listenbrainz_cache"

# ListenBrainz blocks requests without a User-Agent naming the app and a contact URL.
USER_AGENT = "spotify-curator/0.4.0 ( https://github.com/petekaik/spotify-curator )"


@dataclass
class SimilarArtist:
    """An artist similar to one of the seed artists."""

    name: str
    mbid: str  # MusicBrainz ID
    similarity_score: float  # 0.0-1.0, higher = more similar


class ListenBrainzClient:
    """ListenBrainz Labs API wrapper with on-disk caching.

    Usage:
        >>> client = ListenBrainzClient()
        >>> similar = client.get_similar_artists(mbids=["mbid1", "mbid2"])
        >>> for s in similar:
        ...     print(s.name, s.similarity_score)

    No auth required. Be polite: 1 req/sec rate limit.
    """

    def __init__(
        self,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        cache_ttl_seconds: int = 7 * 24 * 3600,
        min_request_interval: float = 1.0,  # 1 req/s (be polite)
        token: str | None = None,
    ):
        self._cache_dir = cache_dir
        self._cache_ttl = cache_ttl_seconds
        self._min_interval = min_request_interval
        self._last_request = 0.0
        # Optional; only top-recordings-for-artist needs it (without it: Deezer, then Spotify).
        self._token = token if token is not None else os.getenv("LISTENBRAINZ_TOKEN", "")
        self._session = requests.Session()
        self._session.headers["User-Agent"] = USER_AGENT
        self._cache_dir.mkdir(parents=True, exist_ok=True)

    def _throttle(self) -> None:
        now = time.time()
        elapsed = now - self._last_request
        if elapsed < self._min_interval:
            time.sleep(self._min_interval - elapsed)
        self._last_request = time.time()

    def _cache_path(self, key_data: str) -> Path:
        import hashlib

        h = hashlib.sha256(key_data.encode()).hexdigest()[:16]
        return self._cache_dir / f"{h}.json"

    def _get_cached(self, key: str) -> dict | None:
        path = self._cache_path(key)
        if not path.exists():
            return None
        try:
            mtime = path.stat().st_mtime
            if (time.time() - mtime) > self._cache_ttl:
                return None
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return None

    def _save_cache(self, key: str, response: dict) -> None:
        path = self._cache_path(key)
        try:
            path.write_text(json.dumps(response))
        except OSError as e:
            log.debug(f"Cache write failed: {e}")

    def _request(self, method: str, url: str, **kwargs) -> dict:
        """Throttled request; waits out a short 429/503, blocks ListenBrainz on a long one."""
        ratelimit.check("listenbrainz")
        for attempt in range(2):
            self._throttle()
            resp = getattr(self._session, method)(url, timeout=15, **kwargs)
            if resp.status_code not in (429, 503) or attempt == 1:
                break
            ratelimit.wait_or_block("listenbrainz", ratelimit.retry_after(resp.headers))
        resp.raise_for_status()
        return resp.json()

    def _get(
        self,
        endpoint: str,
        params: dict | None = None,
        base: str = LABS_BASE,
        headers: dict | None = None,
    ) -> dict:
        """GET request with caching and throttling."""
        params = params or {}
        cache_key = f"GET {base}{endpoint} {json.dumps(params, sort_keys=True)}"

        cached = self._get_cached(cache_key)
        if cached is not None:
            log.debug(f"ListenBrainz cache hit: {endpoint}")
            return cached

        url = f"{base}{endpoint}"
        if params:
            url += f"?{urlencode(params)}"

        log.debug(f"ListenBrainz GET {url}")
        data = self._request("get", url, headers=headers)
        self._save_cache(cache_key, data)
        return data

    def _post(self, endpoint: str, body: dict, base: str = LABS_BASE) -> dict:
        """POST request with caching and throttling."""
        cache_key = f"POST {base}{endpoint} {json.dumps(body, sort_keys=True)}"

        cached = self._get_cached(cache_key)
        if cached is not None:
            log.debug(f"ListenBrainz cache hit: {endpoint}")
            return cached

        url = f"{base}{endpoint}"
        log.debug(f"ListenBrainz POST {url} {body}")
        data = self._request("post", url, json=body)
        self._save_cache(cache_key, data)
        return data

    # ────────────────────────────────────────────────────────────
    # Public API methods
    # ────────────────────────────────────────────────────────────

    def get_similar_artists(
        self,
        mbids: list[str],
        algorithm: str = "session_based_days_7500_session_300m",
    ) -> list[SimilarArtist]:
        """Get similar artists from a list of seed artist MBIDs.

        Args:
            mbids: list of MusicBrainz IDs (max ~25)
            algorithm: similarity algorithm. Options:
                - "session_based_days_7500_session_300m" (default, recent sessions)
                - "session_based_days_9000_session_300m" (older)
                - "recording_ref_link" (recording-level)
            Max seeds: 25

        Returns:
            list of SimilarArtist, ordered by similarity (highest first)
        """
        # Filter out empty MBIDs (None, "", whitespace-only)
        mbids = [m for m in mbids if m and m.strip()]
        if not mbids:
            return []
        if len(mbids) > 25:
            mbids = mbids[:25]

        # The API expects the algorithm name as a query param,
        # the mbids in the body as a list of strings
        try:
            data = self._post(
                f"/similar-artists/{algorithm}",
                {"mbids": mbids},
            )
        except requests.HTTPError as e:
            # Some algorithm names return 400 — fall back to default
            log.warning(f"ListenBrainz algorithm {algorithm} failed: {e}, using default")
            if algorithm != "session_based_days_7500_session_300m":
                data = self._post(
                    "/similar-artists/session_based_days_7500_session_300m",
                    {"mbids": mbids},
                )
            else:
                raise

        # Response shape (per docs):
        # [
        #   {"name": "Radiohead", "mbid": "...", "score": 0.87},
        #   ...
        # ]
        # The API may wrap it in a dict with a key like 'similar_artists' or
        # return a list directly. Handle both.
        if isinstance(data, dict):
            items = data.get("similar_artists", data.get("payload", []))
        else:
            items = data

        similar: list[SimilarArtist] = []
        for item in items:
            try:
                mbid = item.get("mbid") or ""
                name = item.get("name") or item.get("artist_name") or ""
                score = float(item.get("score", 0.0))
                if not mbid or not name:
                    continue
                similar.append(
                    SimilarArtist(
                        name=name,
                        mbid=mbid,
                        similarity_score=score,
                    )
                )
            except (ValueError, TypeError, AttributeError):
                continue

        # Sort by score desc (defensive)
        similar.sort(key=lambda s: s.similarity_score, reverse=True)
        return similar

    def get_fresh_releases(
        self,
        days: int = 30,
        limit: int = 100,
    ) -> list[dict]:
        """Get fresh releases (not artist-similarity related, but useful for FP-3+).

        Args:
            days: how many days back to look (max 90)
            limit: max releases to return

        Returns:
            list of release dicts with name, artist_mbid, release_date
        """
        if days > 90:
            days = 90
        data = self._get("/fresh-releases", {"days": days, "limit": min(limit, 100)})
        # Response: dict with 'payload' key containing 'releases' list
        releases = []
        payload = data.get("payload", {})
        for r in payload.get("releases", []):
            releases.append(
                {
                    "release_name": r.get("release_name", ""),
                    "artist_name": r.get("artist_name", ""),
                    "artist_mbid": r.get("artist_mbid", ""),
                    "release_date": r.get("release_date", ""),
                    "release_mbid": r.get("release_mbid", ""),
                }
            )
        return releases

    # ────────────────────────────────────────────────────────────
    # Tag radio, popularity and top tracks (api.listenbrainz.org)
    # ────────────────────────────────────────────────────────────

    def get_recording_ids_for_tag(
        self,
        tag: str,
        count: int = 50,
        pop_begin: float = 0,
        pop_end: float = 50,
    ) -> list[str]:
        """Recording MBIDs in a tag's popularity band (keyless).

        The band is a percentage (0-100): a low band keeps the tag's long
        tail, which is where emerging artists live.
        """
        data = self._get(
            "/lb-radio/tags",
            {"tag": tag, "count": count, "pop_begin": pop_begin, "pop_end": pop_end},
            base=API_BASE,
        )
        return [item["recording_mbid"] for item in data if item.get("recording_mbid")]

    def get_recording_artists(self, recording_mbids: list[str]) -> dict[str, tuple[str, str]]:
        """{recording MBID: (first artist name, artist MBID)} in one request (keyless).

        Replaces one MusicBrainz lookup per recording (1 req/s) when turning
        tag-radio recordings into artist candidates.
        """
        mbids = [m for m in recording_mbids if m]
        if not mbids:
            return {}
        data = self._post(
            "/metadata/recording/", {"recording_mbids": mbids, "inc": "artist"}, base=API_BASE
        )
        out: dict[str, tuple[str, str]] = {}
        for mbid, meta in data.items():
            artists = (meta.get("artist") or {}).get("artists") or []
            if artists and artists[0].get("artist_mbid") and artists[0].get("name"):
                out[mbid] = (artists[0]["name"], artists[0]["artist_mbid"])
        return out

    def get_artist_tags(self, artist_mbids: list[str]) -> dict[str, tuple[list[str], list[str]]]:
        """{artist MBID: (tags most-voted first, genre tags)} in one request (keyless).

        ListenBrainz mirrors MusicBrainz tags; a tag with a genre_mbid is a genre.
        Replaces one MusicBrainz artist lookup per candidate (1 req/s, often 503).
        """
        mbids = [m for m in artist_mbids if m]
        if not mbids:
            return {}
        data = self._get(
            "/metadata/artist/", {"artist_mbids": ",".join(mbids), "inc": "tag"}, base=API_BASE
        )
        out: dict[str, tuple[list[str], list[str]]] = {}
        for artist in data:
            raw = sorted(
                ((artist.get("tag") or {}).get("artist") or []),
                key=lambda t: t.get("count") or 0,
                reverse=True,
            )
            tags = [t["tag"] for t in raw if t.get("tag")]
            genres = [t["tag"] for t in raw if t.get("tag") and t.get("genre_mbid")]
            out[artist.get("artist_mbid") or artist.get("mbid")] = (tags, genres)
        return out

    def get_artist_popularity(self, mbids: list[str]) -> dict[str, dict[str, int]]:
        """ListenBrainz listen/user counts per artist MBID (keyless).

        Returns {mbid: {"listeners": unique users, "playcount": total listens}}.
        Unknown artists come back null and are reported as 0.
        """
        mbids = [m for m in mbids if m]
        if not mbids:
            return {}
        data = self._post("/popularity/artist", {"artist_mbids": mbids}, base=API_BASE)
        return {
            item["artist_mbid"]: {
                "listeners": int(item.get("total_user_count") or 0),
                "playcount": int(item.get("total_listen_count") or 0),
            }
            for item in data
            if item.get("artist_mbid")
        }

    def get_top_recordings(self, artist_mbid: str, limit: int = 5) -> list[str]:
        """The artist's most-listened recordings by name.

        Needs LISTENBRAINZ_TOKEN; without one (or on any failure) returns []
        so the caller falls back to Deezer, then Spotify albums.
        """
        if not artist_mbid or not self._token:
            return []
        try:
            data = self._get(
                f"/popularity/top-recordings-for-artist/{artist_mbid}",
                base=API_BASE,
                headers={"Authorization": f"Token {self._token}"},
            )
        except (requests.RequestException, ratelimit.Blocked) as e:
            log.warning(f"ListenBrainz top recordings failed for {artist_mbid}: {e}")
            return []
        names = [item.get("recording_name") for item in data if item.get("recording_name")]
        return names[:limit]


# Convenience function
def find_similar_to_artists(
    mbids: list[str],
    api_key_unused: str | None = None,  # no key needed  # secretscan:ignore
) -> list[SimilarArtist]:
    """One-shot helper: find artists similar to given MBIDs.

    Note: api_key_unused is kept for API uniformity with older callers.
    """
    client = ListenBrainzClient()
    return client.get_similar_artists(mbids)
