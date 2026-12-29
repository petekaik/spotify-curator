# Changelog

All notable changes are listed here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/). Pushing a `vX.Y.Z` tag publishes the
matching section below as a GitHub release.

## [Unreleased]

### Added
- Style playlists: `style_count` in `tuning.json` (default 3; 0 disables, 0–10) builds one
  playlist per top style tag from your own profile, skipping mood tags and non-style tags
  (nationalities, decades, "seen live"). The weekly digest builds the moods and then the styles,
  and the gift message renders styles under their own heading (issue #27).
- Optional `deploy/compose.syslog.yml` sends both containers' logs to a syslog server, so they survive
  a rebuild. Without it nothing changes (petekaik/home-automation-renewal#53).

### Fixed
- The weekly gift no longer times out: MusicBrainz artist lookups asked for `genres`, which
  `musicbrainzngs` rejects, so every lookup failed, was never cached and was repeated for each
  mood. Lookups now ask for `tags` only and are cached again (#30).
- The weekly gift finishes within its 600 s limit again: tag discovery gets the artists of
  tag-radio recordings and the candidates' tags and genres from two batched ListenBrainz metadata
  requests per tag, instead of up to ~80 MusicBrainz lookups per tag at 1 req/s (often answered
  503) (#30).
- A mood no longer fails when MusicBrainz gives an artist an unknown year (`????`) (#30).
- A rate-limited API no longer hangs or hammers the run: a short `Retry-After` is waited out, a
  long one (Spotify once answered 22 h) or a MusicBrainz/ListenBrainz 503 stops calls to that
  source for the rest of the run with one warning, and `rate_limits.json` in the data folder keeps
  the next run from calling it before the time has passed (#30).
- `digest run` (and so `deploy/hermes/weekly_gift.sh`) exits non-zero with a `FAILED: generated
  N of M playlists` line when a non-dry run builds fewer playlists than moods, instead of
  reporting success on an empty gift (issue #23).
- Credential values (`api_key`, `token`, `secret`, …) are redacted from exception text before it
  reaches warnings, `playlists.json`, `report.md` or the logs, so a failing API URL no longer
  leaks the API key (issue #23).

### Changed
- Style playlists no longer use the broad `rock` tag; narrower tags such as `stoner rock` and
  `hard rock` are picked instead, so a style playlist is not a catch-all for all rock (issue #29).
- Discovery no longer uses Last.fm (its API now needs paid Pro). Candidates come from ListenBrainz
  tag radio plus MusicBrainz tag search, and profile genres from MusicBrainz tags. Top tracks come
  from ListenBrainz when `LISTENBRAINZ_TOKEN` is set, then Deezer, then Spotify album order.
  Ranking thresholds are now on the ListenBrainz listener scale (`mainstream_listener_threshold`
  1,250, `emerging_listener_cap` 50,000), set from a live comparison with the old Last.fm counts; the
  ranker eval keeps its Last.fm-scale snapshot and pins the old values. `LASTFM_API_KEY`
  is replaced by the optional `LISTENBRAINZ_TOKEN`, and `discover lastfm` is now `discover tag`
  (issue #23).
- `UserProfile.genre_weights` are now built from MusicBrainz artist tags weighted by each artist's
  weight (top 50 artists), lowercased and normalised, instead of the empty Spotify `genres`, so
  `top_genres()` and genre matching work again. A failed MusicBrainz lookup skips that artist and
  never fails the profile build (issue #27).
- The deploy stack now runs the code baked into the image instead of bind-mounting `src/`, `skills/`
  and `docs/` from the host checkout, so a host runs the image it built rather than whichever branch
  is checked out there; `docker compose build` picks up new code.
  `deploy/compose.dev.yml` restores the live code mounts for development (#30).

## [0.4.0] - 2026-12-04

### Added
- Weekly gift: `spotify-curator digest run --gift` prints only a warm, template-rendered message
  (moods, three artists each, Spotify links, a seeded "Start here" pick), or nothing when no
  playlist was produced. `deploy/hermes/weekly_gift.sh` is the `--no-agent` Hermes cron target, so
  the message is delivered verbatim with no LLM in the loop. Each `playlists.json` entry now also
  stores `artists`.
- Weekly digest (FP-9): `run_weekly_digest` refreshes the profile (skipped on `--dry-run`) and
  builds one playlist per mood through the existing Hermes tools. Each run writes
  `DATA_DIR/reports/<run_id>/playlists.json` and `report.md`; one failing mood is a warning, not a
  failed run. New CLI: `spotify-curator digest run [--dry-run]` and `spotify-curator digest schedule`.
  Scheduled runs use `dry_run=False`, so they create real Spotify playlists.
- `curator-devops` Hermes skill and [docs/AGENT_ROLES.md](docs/AGENT_ROLES.md): Ollama-backed
  agents do curator, DevOps and feature work; Claude reviews and steers; a reviewer agent merges
  and a human decides releases.
- Ranker evaluation harness (`python -m evals.harness`): runs the real ranker on a frozen snapshot
  of real Last.fm data, gates four quality metrics against a committed baseline, checks that the
  tuning knobs do what they claim, and writes [evals/REPORT.md](evals/REPORT.md). Runs in CI.
  First findings: 12 of the top 15 are artists the listener already knows, and a geo tag does not
  move the ranking.

### Changed
- Claude runs only on `@claude` mentions (no automatic review on every PR push) and uses Haiku,
  to keep Claude usage down.

### Fixed
- Daemon `send_command` gave up on a response file it saw before the daemon finished writing
  it, which failed CI on Python 3.13. It now keeps waiting until the timeout.
- Playlists use each artist's best-known songs (Last.fm play counts, matched on Spotify by artist
  ID) instead of the first tracks of their newest release. Spotify no longer reports popularity.
- Tuning: a string for `preferred_geo_tags` or `mood_tags` is rejected (it was saved and matched
  letter by letter), and `reset` with an invalid change no longer wipes the saved tuning.

## [0.3.0] - 2026-11-26

### Added
- MCP server (`spotify-curator-mcp`): the agent tools for Claude, Codex, OpenClaw, Hermes and any
  MCP client, over stdio or streamable HTTP with bearer-token auth; `mcp` service in
  `deploy/compose.yml`.
- Persistent ranking tuning (`$SPOTIFY_CURATOR_HOME/tuning.json`) with `get_tuning` /
  `update_tuning` tools; mood seed tags and preferred geo tags are tunable.
- `dry_run` for mood playlists.

### Fixed
- Hermes tools failed at runtime: a lint autofix had removed their lazy imports. A test now guards it.

## [0.2.0] - 2026-11-26

### Added
- Docker deployment (`deploy/`) running the Hermes Agent with a `spotify-curator` skill and 6 tools.
- Discovery sources: MusicBrainz (FP-3b) and Reddit community mining (FP-3d).
- Recorded-response integration tests with vcrpy (FP-7).
- Daemon scaffolding: scheduler, weekly-digest workflow and file-based IPC (FP-9; the digest is
  still a stub).
- `spotify-curator init` creates a starter `.env`.
- Profile genres from Last.fm top tags, since Spotify no longer returns artist genres for this app.
- Last.fm tag results enriched with tags and listener counts via `artist.getInfo`.
- QA and DevOps automation: ruff lint and format, coverage gate (80%), Python 3.12/3.13 matrix,
  Docker build check, CodeQL, Dependabot, pre-commit, issue forms, PR template, tag-driven releases,
  Claude Code PR review.

### Changed
- One runtime config (`src/config.py`): `.env` loading and `DATA_DIR`
  (`$SPOTIFY_CURATOR_HOME` or `~/.spotify-curator`) shared by every module.
- Artist resolution requires an exact name match on Spotify.
- Playlist items are appended in order (no more `position: 0`).
- Packaging from `pyproject.toml` only; `requirements.txt` removed.

### Fixed
- Spotify write calls sent their JSON body as query parameters (`body=` → `payload=`).
- The Docker container ignored `SPOTIPY_CACHE_PATH` and `SPOTIPY_OPEN_BROWSER`, so it never found
  its token.
- Last.fm API key was read from `src/.env`, a path that does not exist.
- Tests overwrote the real user profile in `~/.spotify-curator`.
- An integration test used an absolute path from the author's machine, which broke CI.
- `PlaylistTrack.artist_name` held the album name.
- A failing daemon command was retried forever.

## [0.1.0] - 2026-07-08

### Added
- OAuth authorization-code flow with token cache and a wrapper for the February 2026 Spotify Web API (FP-1, FP-1b).
- Taste profile from top artists and tracks over three time ranges, cached as Parquet (FP-2).
- Discovery from Last.fm and ListenBrainz (FP-3).
- Ranking that rewards genre fit and penalises popularity (FP-4).
- Playlist builder with no two consecutive tracks by the same artist (FP-5).
- Typer CLI: `auth`, `status`, `profile`, `discover`, `playlist` (FP-6).

[Unreleased]: https://github.com/petekaik/spotify-curator/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/petekaik/spotify-curator/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/petekaik/spotify-curator/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/petekaik/spotify-curator/releases/tag/v0.2.0
[0.1.0]: https://github.com/petekaik/spotify-curator/tree/fb0286b
