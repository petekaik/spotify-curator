"""Hermes tools for spotify-curator.

These are the 6 tools exposed to other Hermes agents when this package
is loaded as a skill. They wrap the CLI commands and return structured
JSON for downstream consumption (TTS, other tools, etc.).

Usage from a Hermes session:
    from src.hermes_skill.tools import (
        spotify_curator_status,
        spotify_curator_refresh_profile,
        spotify_curator_discover,
        spotify_curator_generate_mood,
        spotify_curator_generate_weekly,
        spotify_curator_get_reports,
    )

All tools return a JSON-serializable dict. Failures return
`{"error": "...", "details": "..."}` instead of raising.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

# Credential values show up in requests' HTTPError text (the failing URL carries
# the query string), which then reaches warnings, playlists.json, report.md and logs.
_SECRET_NAMES = ("api_key", "access_token", "refresh_token", "token", "secret")
_SECRET_PARAM = re.compile(r"(?i)(" + "|".join(_SECRET_NAMES) + r"=)[^&\s'\"]+")  # secretscan:ignore  # fmt: skip


def _redact(text: object) -> str:
    """Strip credential values from text before it is stored, logged or reported."""
    return _SECRET_PARAM.sub(r"\1[REDACTED]", str(text))


# Lazy imports to avoid loading the whole package on Hermes startup
def _import_spotify_curator() -> dict[str, Any]:
    """Import the spotify-curator modules lazily (keeps tool registration cheap).

    Returns an explicit dict: a `return locals()` version lost its imports to a lint autofix.
    """
    from src.analyzer.cache import PROFILE_PATH, load_profile, profile_age_hours, profile_exists
    from src.analyzer.profile import ProfileBuilder
    from src.discovery.ranking import (
        Candidate,
        candidates_for_tag,
        deduplicate_candidates,
        load_tuning,
        rank_artists,
    )
    from src.playlist.builder import PlaylistBuilder, top_track_names
    from src.spotify.api_v2 import SpotifyAPIv2
    from src.spotify.auth import get_current_user_id, get_spotify_client, is_authenticated

    return {
        "PROFILE_PATH": PROFILE_PATH,
        "load_profile": load_profile,
        "profile_age_hours": profile_age_hours,
        "profile_exists": profile_exists,
        "ProfileBuilder": ProfileBuilder,
        "Candidate": Candidate,
        "candidates_for_tag": candidates_for_tag,
        "deduplicate_candidates": deduplicate_candidates,
        "load_tuning": load_tuning,
        "rank_artists": rank_artists,
        "top_track_names": top_track_names,
        "PlaylistBuilder": PlaylistBuilder,
        "SpotifyAPIv2": SpotifyAPIv2,
        "get_current_user_id": get_current_user_id,
        "get_spotify_client": get_spotify_client,
        "is_authenticated": is_authenticated,
    }


# ────────────────────────────────────────────────────────────
# Tool 1: status
# ────────────────────────────────────────────────────────────


def spotify_curator_status() -> dict[str, Any]:
    """Check authentication, profile, and configuration status.

    Returns:
        dict with:
          - authenticated: bool
          - user_id: str or None
          - profile_built: bool
          - profile_age_hours: float or None
          - listenbrainz_token: bool (optional; without it top tracks use Deezer/Spotify)
          - notes: str, present when the token is missing
    """
    try:
        mods = _import_spotify_curator()

        authenticated = mods["is_authenticated"]()
        user_id = mods["get_current_user_id"]() if authenticated else None

        profile_built = mods["profile_exists"](mods["PROFILE_PATH"])
        profile_age = mods["profile_age_hours"](mods["PROFILE_PATH"]) if profile_built else None

        # ListenBrainz discovery needs no key; only its top-recordings call needs
        # a token, and without one tracks come from Deezer, then Spotify albums.
        import os

        listenbrainz_token = os.getenv("LISTENBRAINZ_TOKEN", "")  # secretscan:ignore
        result = {
            "authenticated": authenticated,
            "user_id": user_id,
            "profile_built": profile_built,
            "profile_age_hours": profile_age,
            "listenbrainz_token": bool(listenbrainz_token),
            "tools_healthy": authenticated,
        }
        if not listenbrainz_token:
            result["notes"] = (
                "LISTENBRAINZ_TOKEN not set (optional): top tracks use Deezer, then Spotify albums."
            )
        return result
    except Exception as e:
        log.error("status check failed: %s", _redact(e))
        return {"error": "status_check_failed", "details": _redact(e)}


# ────────────────────────────────────────────────────────────
# Tool 2: refresh_profile
# ────────────────────────────────────────────────────────────


def spotify_curator_refresh_profile(
    include_audio_features: bool = True,
) -> dict[str, Any]:
    """Rebuild the user's taste profile from Spotify.

    Args:
        include_audio_features: fetch Spotify audio features (tempo/energy/valence).
            Slower but improves ranking quality. Set to False if the deprecated
            endpoint is failing.

    Returns:
        dict with stats about the freshly built profile.
    """
    start = time.time()
    try:
        mods = _import_spotify_curator()

        if not mods["is_authenticated"]():
            return {
                "error": "not_authenticated",
                "details": "Run deploy/scripts/auth_on_host.sh on host Mac first.",
            }

        sp = mods["get_spotify_client"]()
        api = mods["SpotifyAPIv2"](sp)
        builder = mods["ProfileBuilder"](api)

        profile = builder.build_and_save(include_features=include_audio_features)
        duration = time.time() - start

        return {
            "success": True,
            "user_id": profile.user_id,
            "artists_count": profile.total_artists,
            "genres_count": profile.total_genres,
            "tracks_count": profile.total_tracks,
            "top_genres": [g for g, _ in profile.top_genres(5)],
            "top_artists": [a for a, _ in profile.top_artists(3)],
            "duration_seconds": round(duration, 1),
        }
    except Exception as e:
        log.error("refresh_profile failed: %s", _redact(e))
        return {"error": "profile_build_failed", "details": _redact(e)}


# ────────────────────────────────────────────────────────────
# Tool 3: discover
# ────────────────────────────────────────────────────────────


def spotify_curator_discover(
    tag: str = "indie rock",
    limit: int = 30,
) -> dict[str, Any]:
    """Find and rank emerging artists. Does NOT write to Spotify.

    Args:
        tag: MusicBrainz/ListenBrainz tag to search
        limit: max candidates to return (1-100)

    Returns:
        dict with ranked candidates, scores, and component breakdown
    """
    try:
        mods = _import_spotify_curator()

        if not mods["profile_exists"](mods["PROFILE_PATH"]):
            return {
                "error": "profile_not_built",
                "details": "Call spotify_curator_refresh_profile first.",
            }

        profile = mods["load_profile"](mods["PROFILE_PATH"])
        if profile is None:
            return {"error": "profile_load_failed", "details": "Cache file unreadable."}

        candidates = mods["candidates_for_tag"](tag, limit=limit)
        if not candidates:
            return {
                "tag": tag,
                "candidates_count": 0,
                "ranked": [],
                "error": "no_results",
            }

        candidates = mods["deduplicate_candidates"](candidates)
        ranked = mods["rank_artists"](candidates, profile, limit=limit)

        return {
            "tag": tag,
            "candidates_count": len(candidates),
            "ranked": [
                {
                    "rank": i + 1,
                    "name": cand.name,
                    "score": round(score, 4),
                    "listeners": cand.listeners,
                    "tags": cand.tags[:5],
                    "score_breakdown": {k: round(v, 4) for k, v in components.items()},
                }
                for i, (cand, score, components) in enumerate(ranked)
            ],
        }
    except Exception as e:
        log.error("discover failed: %s", _redact(e))
        return {"error": "discover_failed", "details": _redact(e)}


# ────────────────────────────────────────────────────────────
# Tool 4: generate_mood
# ────────────────────────────────────────────────────────────

from src.discovery.ranking import DEFAULT_MOOD_TAGS  # noqa: E402

VALID_MOODS = tuple(DEFAULT_MOOD_TAGS)


# Tags that are not music styles: nationalities/languages, decades (digits), and
# LibraryThing-style noise. Mood tags are excluded separately (they seed the moods).
STYLE_STOPLIST = frozenset(
    {
        "rock",  # too broad: narrower styles (stoner rock, hard rock) already cover it (#29)
        "seen live",
        "favorites",
        "favorite",
        "favourite",
        "favourites",
        "british",
        "american",
        "english",
        "irish",
        "scottish",
        "welsh",
        "canadian",
        "australian",
        "finnish",
        "swedish",
        "norwegian",
        "danish",
        "german",
        "french",
        "italian",
        "spanish",
        "dutch",
        "belgian",
        "japanese",
        "korean",
        "brazilian",
        "mexican",
        "russian",
        "polish",
        "icelandic",
    }
)


def _pick_style_tags(profile, mood_tags: dict[str, str], n: int) -> list[str]:
    """Top `n` profile tags that look like styles, skipping mood tags and non-style noise."""
    excluded = {tag.lower() for tag in mood_tags.values()}
    picked: list[str] = []
    for tag, _weight in profile.top_genres(50):
        t = tag.strip().lower()
        if not t or t in excluded or t in STYLE_STOPLIST or any(ch.isdigit() for ch in t):
            continue
        picked.append(tag)
        if len(picked) >= n:
            break
    return picked


def _generate_playlist_for_tag(
    *,
    tag: str | None,
    label: str,
    kind: str,
    n_artists: int,
    tracks_per_artist: int,
    name: str | None,
    public: bool,
    dry_run: bool,
) -> dict[str, Any]:
    """Shared mood/style path: discover by tag → dedup → rank → build → write.

    `kind` is "mood" or "style"; `label` is the mood name or the style tag. A mood's
    tag comes from tuning (`tag=None`), a style's tag is the label itself.
    """
    try:
        mods = _import_spotify_curator()

        if not mods["is_authenticated"]():
            return {
                "error": "not_authenticated",
                "details": "Run deploy/scripts/auth_on_host.sh on host Mac first.",
            }
        if not mods["profile_exists"](mods["PROFILE_PATH"]):
            return {
                "error": "profile_not_built",
                "details": "Call spotify_curator_refresh_profile first.",
            }

        profile = mods["load_profile"](mods["PROFILE_PATH"])
        if tag is None:  # mood: tag hint from tuning biases discovery toward that aesthetic
            tag = mods["load_tuning"]().mood_tags[label]

        candidates = mods["candidates_for_tag"](tag, limit=n_artists * 2)
        if not candidates:
            return {"error": "no_artists_found", "details": f"No artists for tag {tag}"}

        candidates = mods["deduplicate_candidates"](candidates)
        ranked = mods["rank_artists"](candidates, profile, limit=n_artists)

        sp = mods["get_spotify_client"]()
        api = mods["SpotifyAPIv2"](sp)
        builder = mods["PlaylistBuilder"](api, top_tracks=mods["top_track_names"])

        if name is None:
            week = datetime.now().strftime("%Y-W%V")
            name = f"Weekly {label.title()} — {week}"

        playlist = builder.build(
            ranked,
            name=name,
            description=f"Auto-generated by spotify-curator ({kind}: {label})",
            tracks_per_artist=tracks_per_artist,
        )
        if not dry_run:
            playlist = builder.write_to_spotify(playlist, public=public)

        return {
            "success": True,
            kind: label,
            "tag": tag,
            "dry_run": dry_run,
            "playlist_url": None
            if dry_run
            else f"https://open.spotify.com/playlist/{playlist.spotify_playlist_id}",
            "playlist_name": playlist.name,
            "artists_count": playlist.total_artist_count,
            "tracks_count": len(playlist.tracks),
            "artists": list(dict.fromkeys(t.artist_name for t in playlist.tracks)),
            "tracks": [f"{t.artist_name} — {t.name}" for t in playlist.tracks] if dry_run else None,
            "summary": (
                f"{playlist.total_artist_count} emerging artists across "
                f"{tag} and related tags. "
                f"Skipped {playlist.skipped_no_spotify} (no Spotify match) and "
                f"{playlist.skipped_no_tracks} (no top tracks)."
            ),
        }
    except Exception as e:
        log.error("generate_%s failed: %s", kind, _redact(e))
        return {"error": f"generate_{kind}_failed", "details": _redact(e)}


def spotify_curator_generate_mood(
    mood: str,
    n_artists: int = 15,
    tracks_per_artist: int = 2,
    name: str | None = None,
    public: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Build a single-mood playlist and write to Spotify (or only preview it with dry_run).

    Args:
        mood: one of: cheerful, calming, stimulating, focus, melancholic, energetic
        n_artists: how many artists to consider (1-50)
        tracks_per_artist: 1-5, 2-3 recommended
        name: override the auto-generated playlist name
        public: make playlist public
        dry_run: build and return the track list without writing to Spotify

    Returns:
        dict with playlist URL, name, and stats
    """
    if mood not in VALID_MOODS:
        return {"error": "invalid_mood", "details": f"mood must be one of {VALID_MOODS}"}
    return _generate_playlist_for_tag(
        tag=None,
        label=mood,
        kind="mood",
        n_artists=n_artists,
        tracks_per_artist=tracks_per_artist,
        name=name,
        public=public,
        dry_run=dry_run,
    )


def spotify_curator_pick_style_tags(count: int | None = None) -> list[str]:
    """Top style tags from the cached profile, or [] if there is none (never raises).

    `count` defaults to `style_count` from tuning; 0 or less returns [].
    """
    try:
        mods = _import_spotify_curator()
        if not mods["profile_exists"](mods["PROFILE_PATH"]):
            return []
        profile = mods["load_profile"](mods["PROFILE_PATH"])
        tuning = mods["load_tuning"]()
        n = tuning.style_count if count is None else count
        if n <= 0:
            return []
        return _pick_style_tags(profile, tuning.mood_tags, n)
    except Exception as e:
        log.debug("pick_style_tags failed: %s", _redact(e))
        return []


def spotify_curator_generate_style(
    style: str,
    n_artists: int = 15,
    tracks_per_artist: int = 2,
    name: str | None = None,
    public: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Build one style playlist from a profile tag (e.g. "post-rock"); same path as a mood."""
    return _generate_playlist_for_tag(
        tag=style,
        label=style,
        kind="style",
        n_artists=n_artists,
        tracks_per_artist=tracks_per_artist,
        name=name,
        public=public,
        dry_run=dry_run,
    )


# ────────────────────────────────────────────────────────────
# Tool 5: generate_weekly
# ────────────────────────────────────────────────────────────


def spotify_curator_generate_weekly(
    n_artists_per_mood: int = 15,
    tracks_per_artist: int = 2,
    public: bool = False,
    refresh_profile_first: bool = False,
) -> dict[str, Any]:
    """Full weekly digest: one playlist per mood, written to Spotify.

    Args:
        n_artists_per_mood: artists to consider per mood
        tracks_per_artist: 1-5, 2-3 recommended
        public: make all playlists public
        refresh_profile_first: if True, rebuild profile before generating (slower)

    Returns:
        dict with all 6 mood-playlists' URLs and stats
    """
    try:
        if refresh_profile_first:
            result = spotify_curator_refresh_profile()
            if "error" in result:
                return result

        playlists = []
        total_artists = 0
        total_tracks = 0
        for mood in VALID_MOODS:
            r = spotify_curator_generate_mood(
                mood=mood,
                n_artists=n_artists_per_mood,
                tracks_per_artist=tracks_per_artist,
                public=public,
            )
            if "error" in r:
                log.warning(f"Mood {mood} failed: {r['error']}")
                continue
            playlists.append(
                {
                    "mood": mood,
                    "url": r["playlist_url"],
                    "name": r["playlist_name"],
                    "tracks": r["tracks_count"],
                }
            )
            total_artists += r["artists_count"]
            total_tracks += r["tracks_count"]

        return {
            "success": True,
            "playlists": playlists,
            "total_artists": total_artists,
            "total_tracks": total_tracks,
            "duration_seconds": None,  # could track this
        }
    except Exception as e:
        log.error("generate_weekly failed: %s", _redact(e))
        return {"error": "generate_weekly_failed", "details": _redact(e)}


# ────────────────────────────────────────────────────────────
# Tool 6: get_reports
# ────────────────────────────────────────────────────────────


def spotify_curator_get_reports(
    limit: int = 10,
    mood_filter: str | None = None,
) -> dict[str, Any]:
    """List past weekly runs and their Spotify playlist URLs.

    Args:
        limit: most recent N runs
        mood_filter: only return runs containing this mood

    Returns:
        dict with list of past runs

    NOTE: Reads the `reports/` directory under SPOTIFY_CURATOR_HOME, written
          by the weekly digest (FP-9). Each run has a playlists.json.
    """
    try:
        from src.config import DATA_DIR

        reports_dir = DATA_DIR / "reports"
        if not reports_dir.exists():
            return {
                "runs": [],
                "details": "No reports directory yet. Reports are saved by the daemon (FP-9).",
            }

        runs = []
        for run_dir in sorted(reports_dir.iterdir(), reverse=True)[:limit]:
            if not run_dir.is_dir():
                continue
            meta_file = run_dir / "playlists.json"
            if not meta_file.exists():
                continue
            try:
                meta = json.loads(meta_file.read_text())
                playlists = meta.get("playlists", [])
                if mood_filter:
                    playlists = [p for p in playlists if p.get("mood") == mood_filter]
                    if not playlists:
                        continue
                runs.append(
                    {
                        "id": run_dir.name,
                        "generated_at": meta.get("generated_at"),
                        "playlists": playlists,
                    }
                )
            except (json.JSONDecodeError, OSError):
                continue
        return {"runs": runs}
    except Exception as e:
        log.error("get_reports failed: %s", _redact(e))
        return {"error": "get_reports_failed", "details": _redact(e)}


# ────────────────────────────────────────────────────────────
# Tool registry (for hermes-agent auto-discovery)
# ────────────────────────────────────────────────────────────

# ────────────────────────────────────────────────────────────
# Tools 7-8: tuning (read and change how ranking behaves)
# ────────────────────────────────────────────────────────────

TUNING_HELP = {
    "genre_match": "Weight of genre overlap with your profile (0-1).",
    "emerging_signal": "Weight of a small ListenBrainz audience (0-1).",
    "feature_match": "Weight of audio-feature similarity (0-1; mostly inactive, Spotify deprecated it).",
    "discovery_bonus": "Weight of having few albums (0-1).",
    "geo_bonus": "Weight of matching preferred_geo_tags (0-1).",
    "mainstream_penalty": "Penalty above the listener threshold (-1-0; more negative = more obscure).",
    "mainstream_listener_threshold": "ListenBrainz listeners above which the penalty applies.",
    "emerging_listener_cap": "ListenBrainz listeners at which the emerging bonus reaches zero.",
    "penalty_steepness": "0 = flat penalty above threshold, 1 = grows with audience size.",
    "discovery_album_full_bonus": "Album count that still gets the full discovery bonus.",
    "discovery_album_zero_bonus": "Album count at which the discovery bonus reaches zero.",
    "preferred_geo_tags": "Local-scene tags that earn geo_bonus, e.g. ['finnish'].",
    "mood_tags": "MusicBrainz/ListenBrainz tag that seeds each mood playlist.",
    "style_count": "How many style playlists to build from your profile's own tags (0-10; 0 disables).",
}


def spotify_curator_get_tuning() -> dict[str, Any]:
    """Current ranking tuning, the defaults, and what each setting does."""
    from dataclasses import asdict

    from src.discovery.ranking import TUNING_PATH, TuningConfig, load_tuning

    try:
        return {
            "tuning": asdict(load_tuning()),
            "defaults": asdict(TuningConfig()),
            "help": TUNING_HELP,
            "saved_in": str(TUNING_PATH) if TUNING_PATH.exists() else None,
        }
    except Exception as e:
        return {"error": "tuning_invalid", "details": str(e)}


def spotify_curator_update_tuning(
    changes: dict[str, Any] | None = None, reset: bool = False
) -> dict[str, Any]:
    """Change ranking tuning; applies to every later discovery and playlist run.

    Args:
        changes: partial settings, e.g. {"mainstream_penalty": -0.5, "mood_tags": {"focus": "post-rock"}}
        reset: restore all defaults first (then apply changes, if any)
    """
    from dataclasses import asdict

    from src.discovery.ranking import update_tuning

    try:
        cfg = update_tuning(changes or {}, reset=reset)
        return {"success": True, "tuning": asdict(cfg)}
    except (ValueError, TypeError) as e:
        return {"error": "invalid_tuning", "details": str(e)}


TOOL_REGISTRY = {
    "spotify_curator_status": {
        "function": spotify_curator_status,
        "schema": {
            "name": "spotify_curator_status",
            "description": "Check authentication, profile, and config status.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    "spotify_curator_refresh_profile": {
        "function": spotify_curator_refresh_profile,
        "schema": {
            "name": "spotify_curator_refresh_profile",
            "description": "Rebuild user taste profile from Spotify.",
            "parameters": {
                "type": "object",
                "properties": {
                    "include_audio_features": {
                        "type": "boolean",
                        "default": True,
                        "description": "Fetch Spotify audio features (tempo/energy/valence).",
                    },
                },
                "required": [],
            },
        },
    },
    "spotify_curator_discover": {
        "function": spotify_curator_discover,
        "schema": {
            "name": "spotify_curator_discover",
            "description": "Find and rank emerging artists by tag. Does NOT write to Spotify.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tag": {"type": "string", "default": "indie rock"},
                    "limit": {"type": "integer", "default": 30, "minimum": 1, "maximum": 100},
                },
                "required": [],
            },
        },
    },
    "spotify_curator_generate_mood": {
        "function": spotify_curator_generate_mood,
        "schema": {
            "name": "spotify_curator_generate_mood",
            "description": "Build a single-mood playlist and write to Spotify.",
            "parameters": {
                "type": "object",
                "properties": {
                    "mood": {
                        "type": "string",
                        "enum": list(VALID_MOODS),
                        "description": "Target mood for the playlist.",
                    },
                    "n_artists": {"type": "integer", "default": 15, "minimum": 1, "maximum": 50},
                    "tracks_per_artist": {
                        "type": "integer",
                        "default": 2,
                        "minimum": 1,
                        "maximum": 5,
                    },
                    "name": {
                        "type": "string",
                        "description": "Override auto-generated playlist name.",
                    },
                    "public": {"type": "boolean", "default": False},
                    "dry_run": {
                        "type": "boolean",
                        "default": False,
                        "description": "Preview without writing to Spotify.",
                    },
                },
                "required": ["mood"],
            },
        },
    },
    "spotify_curator_generate_weekly": {
        "function": spotify_curator_generate_weekly,
        "schema": {
            "name": "spotify_curator_generate_weekly",
            "description": "Full weekly digest: 6 playlists (one per mood) written to Spotify.",
            "parameters": {
                "type": "object",
                "properties": {
                    "n_artists_per_mood": {
                        "type": "integer",
                        "default": 15,
                        "minimum": 1,
                        "maximum": 50,
                    },
                    "tracks_per_artist": {
                        "type": "integer",
                        "default": 2,
                        "minimum": 1,
                        "maximum": 5,
                    },
                    "public": {"type": "boolean", "default": False},
                    "refresh_profile_first": {"type": "boolean", "default": False},
                },
                "required": [],
            },
        },
    },
    "spotify_curator_get_reports": {
        "function": spotify_curator_get_reports,
        "schema": {
            "name": "spotify_curator_get_reports",
            "description": "List past weekly runs and their Spotify URLs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 100},
                    "mood_filter": {
                        "type": "string",
                        "description": "Only return runs containing this mood.",
                    },
                },
                "required": [],
            },
        },
    },
    "spotify_curator_get_tuning": {
        "function": spotify_curator_get_tuning,
        "schema": {
            "name": "spotify_curator_get_tuning",
            "description": "Show ranking tuning, defaults and what each setting does.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    "spotify_curator_update_tuning": {
        "function": spotify_curator_update_tuning,
        "schema": {
            "name": "spotify_curator_update_tuning",
            "description": "Change ranking tuning (partial). Applies to all later runs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "changes": {
                        "type": "object",
                        "description": 'Settings to change, e.g. {"mainstream_penalty": -0.5}.',
                    },
                    "reset": {"type": "boolean", "default": False},
                },
                "required": [],
            },
        },
    },
}
