# FP Plan — Feature Plan Backlog

**Last updated:** 2026-11-26
**Project:** Spotify Curator
**Version target:** v0.1.0 (FP-0 → FP-7) by end of July 2026

## Scoring system

```
WSJF = Business Value / Time-to-Complete
```

Where BV (Business Value) and TC (Time-to-Complete) are Fibonacci 1–13.
Just like Clairvoyant-Optics project convention.

---

## Status (2026-11-26)

| ID | Title | Status |
|---|---|---|
| FP-1 | OAuth auth | ✅ |
| FP-2 | User profile builder | ✅ |
| FP-3 | Discovery: ListenBrainz + MusicBrainz (+ Deezer fallback) | ✅ |
| FP-3b | MusicBrainz | ✅ |
| FP-3c | Bandcamp | ⚠️ DEFERRED (no API) |
| FP-3d | Reddit | ✅ |
| FP-4 | Ranking algorithm | ✅ |
| FP-5 | Playlist builder | ✅ |
| FP-6 | Typer CLI (+ `init`, 2026-11-25) | ✅ |
| FP-7 | vcrpy integration tests | ✅ |
| FP-8 | Web UI | Open |
| FP-9 | Daemon mode | ✅ `run_weekly_digest` refreshes the profile and builds one playlist per mood via the Hermes tools; `spotify-curator digest run` / `digest schedule` |
| FP-10 | GH Actions CI | ✅ (`.github/workflows/ci.yml`, ubuntu, `pip install -e ".[dev]"`) |
| FP-11 | First-run tutorial | Open (`spotify-curator init` is a start) |
| FP-12 | Ranker evaluation harness (`evals/`) | ✅ Gate in CI; found two issues below |

**Total: 300/300 tests PASS**

### Known issues (code review 2026-11-26)

- **Track choice (fixed 2026-12-08):** Spotify returns no popularity on albums or tracks, and `GET /tracks?ids=` is 403 for this app (checked live). Tracks are now the artist's top songs from ListenBrainz (`popularity/top-recordings-for-artist`, with `LISTENBRAINZ_TOKEN`) or Deezer, found with a Spotify track search filtered by artist ID; album tracks fill any gap.
- **Genres (fixed 2026-12-08):** Spotify no longer returns artist genres for this app; profile genres and candidate tags now come from MusicBrainz artist tags (lowercased, cached).
- **`GET /me/library` returns 405:** the fallback to `/me/albums` works; the "NEW" endpoint call in `fetch.py` can go.
- **ListenBrainz listeners (fixed 2026-12-08):** `lb-radio/tags` results are mapped to artists via MusicBrainz and enriched with `popularity/artist` counts. The thresholds are on the ListenBrainz scale and still need tuning against real candidates.
- **Known artists not excluded (eval 2026-11-26):** ranking never removes artists already in the profile, so 12 of the top 15 in the eval pool are ones the listener knows (`known_share` 0.80).
- **Geo bonus (fixed 2026-12-08):** `geo_bonus` now matches candidate MusicBrainz tags, and the eval check passes (`KNOWN_FAILING` is empty).
- **Reports format (fixed 2026-11-27):** every digest run writes `DATA_DIR/reports/<run_id>/playlists.json` and `report.md`; `spotify_curator_get_reports` reads the same `playlists.json`.

### Runtime config

- All runtime data lives in `DATA_DIR` = `$SPOTIFY_CURATOR_HOME` or `~/.spotify-curator` (`src/config.py`).
- Token cache: `$SPOTIPY_CACHE_PATH` or `DATA_DIR/.cache`. `SPOTIPY_OPEN_BROWSER=false` for headless use.
- `.env` is loaded from cwd, then the project root.

## Backlog (priority order)

| ID | Title | Area | BV | TC | WSJF |
|---|---|---|---|---|---|
| **FP-3b** | MusicBrainz | Discovery | 5 | 3 | 1.67 | ✅ Done, 22/22 PASS |
| **FP-3c** | Bandcamp scraping | Discovery | 8 | 5 | 1.60 | ⚠️ DEFERRED (no API) |
| **FP-3d** | Reddit community mining | Discovery | 8 | 8 | 1.00 | ✅ Done, 33/33 PASS |
| **FP-4** | Ranking algorithm | Discovery | 13 | 5 | 2.60 | ✅ Done, 38/38 PASS |
| **FP-5** | Playlist builder (write to Spotify) | Playlist | 13 | 3 | 4.33 | ✅ Done, 19/19 PASS |
| **FP-6** | Typer CLI | CLI | 8 | 2 | 4.00 | ✅ Done, 17/17 PASS |
| **FP-7** | Integration tests with vcrpy cassettes | Test | 8 | 3 | 2.67 | ✅ Done, 7/7 PASS |
| **FP-8** | Web UI (FastAPI, lightweight) | UI | 5 | 5 | 1.00 |
| **FP-9** | Daemon mode (daily refresh) | Infra | 5 | 8 | 0.63 | ✅ Done, 26/26 PASS |
| **FP-10** | GH Actions CI | Infra | 5 | 2 | 2.50 |

**FP-3c Bandcamp — DEFERRED indefinitely.** Verified 2026-07-08 that:
- Bandcamp.com is a Single-Page App (all content rendered client-side via JS)
- No public API (the only `/api/tags/<n>/<tag>` endpoint returns `{"error": "bad function"}`)
- HTML scraping gets only the loading shell, no artist data
- Headless browser (Playwright) would be required — heavy, slow, ToS-grey
- User agents and rate limits are aggressively enforced

Alternative: use Bandcamp's editorial RSS feed (https://daily.bandcamp.com/feed)
or rely on the r/Bandcamp Reddit community (covered by FP-3d). Re-evaluate
FP-3c if Bandcamp ever publishes an API.
| **FP-11** | First-run tutorial / config wizard | UX | 3 | 2 | 1.50 |

---

## FP-2: User Profile Builder (in progress)

**Goal:** Build a weighted user taste profile from Spotify listening history.

### Inputs

- `GET /me/top/artists?time_range=short_term` (last 4 weeks, limit 50)
- `GET /me/top/artists?time_range=medium_term` (last 6 months, limit 50)
- `GET /me/top/artists?time_range=long_term` (all time, limit 50)
- `GET /me/top/tracks?time_range=short_term` (last 4 weeks, limit 50)
- `GET /me/top/tracks?time_range=medium_term`
- `GET /me/top/tracks?time_range=long_term`
- `GET /me/library` (saved albums, NEW endpoint)

### Outputs

Parquet file at `~/.spotify-curator/profile.parquet`:

```python
@dataclass
class UserProfile:
    user_id: str
    updated_at: datetime
    genre_weights: dict[str, float]  # normalized 0-1
    artist_weights: dict[str, float]  # artist_id → weight
    top_artists_short: list[ArtistRef]  # 50 entries
    top_artists_medium: list[ArtistRef]
    top_artists_long: list[ArtistRef]
    top_tracks_short: list[TrackRef]
    top_tracks_medium: list[TrackRef]
    top_tracks_long: list[TrackRef]
    saved_album_ids: list[str]
    track_features_centroid: dict  # avg tempo, energy, valence, etc.
```

### Weighting scheme

```
short_term:  0.5   # recent habits (most important)
medium_term: 0.3   # stable preferences
long_term:   0.2   # foundational taste
```

### Sub-tasks

1. **Sub-task 2.1:** `src/analyzer/types.py` — dataclasses for Profile, ArtistRef, TrackRef
2. **Sub-task 2.2:** `src/analyzer/fetch.py` — fetch all top-* and library data via api_v2
3. **Sub-task 2.3:** `src/analyzer/weights.py` — compute genre + artist weights with time-range blending
4. **Sub-task 2.4:** `src/analyzer/cache.py` — Parquet read/write
5. **Sub-task 2.5:** `src/analyzer/profile.py` — main ProfileBuilder class
6. **Sub-task 2.6:** `tests/test_profile.py` — unit tests with mocked spotipy
7. **Sub-task 2.7:** Integration test with vcrpy cassette (real Spotify response)

### Acceptance criteria

- [ ] `from src.analyzer.profile import ProfileBuilder; builder = ProfileBuilder(sp); profile = builder.build(); profile.genre_weights` returns dict
- [ ] `profile.artist_weights` sums to ~1.0
- [ ] All 6 Spotify API calls wrapped with proper error handling
- [ ] Library data uses NEW `me/library` endpoint (regression test included)
- [ ] Profile persists to Parquet and re-loads correctly
- [ ] `tests/test_profile.py`: 10+ tests, all PASS
- [ ] CLI: `spotify-curator profile build` runs end-to-end (requires auth)

### Test data

- **Unit tests:** mock spotipy with synthetic top-artist responses
- **Integration test:** vcrpy cassette with captured real responses (anonymized)

---

## FP-3: Discovery — ListenBrainz + MusicBrainz (+ Deezer)

**Goal:** Find emerging artists matching user profile.

### ListenBrainz (primary)

- `GET /1/lb-radio/tags` — recordings in a tag's popularity band (keyless)
- `POST /1/popularity/artist` — unique listeners and total listens per artist MBID
- `GET /1/popularity/top-recordings-for-artist/<mbid>` — top tracks (needs `LISTENBRAINZ_TOKEN`)
- `labs.api.listenbrainz.org/similar-artists` — optional ML similarity

### MusicBrainz (primary for tags and mappings)

- `tag:"..."` artist search fills candidates and supplies tags
- `get_recording_by_id` maps tag-radio recordings to artists

### Deezer (top-tracks fallback, keyless)

- `search/artist` then `artist/{id}/top` when ListenBrainz top tracks are unavailable

### Sub-tasks

1. `src/discovery/sources/listenbrainz.py` — ListenBrainz client (token optional)
2. `src/discovery/sources/musicbrainz.py` — MusicBrainz client (tags, recording→artist)
3. `src/discovery/sources/deezer.py` — keyless top-tracks client
4. `tests/test_listenbrainz.py`, `tests/test_musicbrainz.py`, `tests/test_deezer.py` — mocked-HTTP unit tests

### Acceptance criteria

- [ ] `candidates_for_tag(tag)` returns ranked candidates from ListenBrainz + MusicBrainz
- [ ] ListenBrainz top tracks work with a token and fall back to Deezer/Spotify without one
- [ ] Both respect rate limits (MusicBrainz 1 req/s, retry on 503)
- [ ] Tests use mocked HTTP only, no real calls

---

## FP-3b: MusicBrainz (fallback/secondary)

- `musicbrainzngs.search_artists(query='tag:indie AND type:group')`
- Good genre data, slow (1 req/sec limit)
- Use for: enriching artist metadata, genre taxonomy

## FP-3c: Bandcamp scraping

- Scrape `bandcamp.com/tag/<tag>` pages
- Use `httpx` + `selectolax`
- Specifically for post-rock, ambient, experimental
- Rate-limited to 1 req / 2s

## FP-3d: Reddit community mining

- Append `.json` to thread URLs (no auth)
- Weekly "FRESH" threads are goldmines
- Regex artist names → resolve via MusicBrainz

---

## FP-4: Ranking algorithm

**Inputs:** candidate artists from any discovery source
**Output:** ranked list of artists with scores

```
artist_score = (
    0.40 * genre_match_score      # cosine sim with profile.genre_weights
  + 0.25 * emerging_score         # cross-source emerging signals
  + 0.20 * feature_match_score    # audio features centroid distance
  + 0.10 * discovery_potential    # fewest albums = newest
  + 0.05 * geo_bonus              # local scene (configurable)
  - 0.30 * mainstream_penalty     # > 100k monthly listeners = too big
)
```

Tunable via `~/.spotify-curator/config.yaml`.

---

## FP-5: Playlist builder

**Algorithm:**

1. Take top N=30 from ranking
2. For each artist, get 2-3 tracks via `api_v2.artist_top_tracks_via_albums`
3. Shuffle with constraint: no 2 tracks from same artist in a row
4. Create playlist via `POST /me/playlists`
5. Add tracks via `POST /playlists/{id}/items` (NEW path)

---

## FP-6: Typer CLI

```
spotify-curator auth                 # OAuth browser flow
spotify-curator profile              # show cached profile (table)
spotify-curator profile build        # rebuild from Spotify
spotify-curator discover --genre=... # find candidates, ranked
spotify-curator playlist create "Title"  # build + write to Spotify
```

---

## Out of scope (v0.1.0)

- ❌ Real-time listening tracking
- ❌ Multi-user support
- ❌ Web UI (FP-8)
- ❌ Daemon mode (FP-9)
- ❌ Auto-schedule (cron-driven, FP-9+)

---

## Cross-references

- [README.md](../README.md) — user-facing
- [ARCHITECTURE.md](ARCHITECTURE.md) — 4C architecture
- [DECISIONS.md](DECISIONS.md) — Architecture Decision Records
