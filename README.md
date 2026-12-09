# spotify-curator

<p align="center">
  <img src="docs/assets/banner.svg" width="100%" alt="spotify-curator ranking stoner rock artists for a real profile: Slomosa, with 67,078 Last.fm listeners in the frozen eval snapshot, ranks first; Queens of the Stone Age, with 3.9 million, ranks 13th.">
</p>

<p align="center">
  <a href="https://github.com/petekaik/spotify-curator/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/petekaik/spotify-curator/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/petekaik/spotify-curator/actions/workflows/codeql.yml"><img alt="CodeQL" src="https://github.com/petekaik/spotify-curator/actions/workflows/codeql.yml/badge.svg"></a>
  <img alt="Coverage gate 80%" src="https://img.shields.io/badge/coverage%20gate-80%25-2e3948">
  <img alt="Python 3.12 | 3.13" src="https://img.shields.io/badge/python-3.12%20%7C%203.13-2e3948">
  <a href="https://github.com/astral-sh/ruff"><img alt="Ruff" src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json"></a>
  <a href="CLAUDE.md"><img alt="Built with Claude Code" src="https://img.shields.io/badge/built%20with-Claude%20Code-f7b828"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-2e3948"></a>
</p>

Spotify recommends what already works, so the same popular artists keep coming back.
**spotify-curator** reads your Spotify listening history, looks for artists with a fraction of
that audience who still fit your taste, and writes them into a playlist.

It runs as a command-line tool, and as an agent skill inside Docker so another AI agent can ask
it for "this week's calming picks".

## How it works

```mermaid
flowchart LR
    S["Your Spotify<br/>top artists + tracks"] --> P["Taste profile<br/>artists + genres"]
    D["ListenBrainz<br/>tag radio"] --> C["Candidates"]
    M["MusicBrainz<br/>tags + artist data"] --> C
    X["Deezer top tracks · Reddit<br/>optional / not wired"] -.-> C
    P --> K{"Rank"}
    C --> K
    K --> T["Match on Spotify<br/>2 tracks each"]
    T --> PL[("Playlist")]
```

1. **Profile.** Your top artists and tracks for the last 4 weeks, 6 months and all time are
   blended (50/30/20) into artist and genre weights. Spotify no longer returns artist genres, so
   genres come from each artist's top MusicBrainz tags.
2. **Discover.** Candidates come from ListenBrainz tag radio and MusicBrainz tag search, enriched
   with ListenBrainz listener counts and MusicBrainz tags. Deezer supplies top tracks when no
   ListenBrainz token is set; a Reddit client also exists but is not wired into discovery.
3. **Rank.** The score rewards genre overlap with your profile and a small audience
   (log-scaled ListenBrainz listeners), and penalises artists above 1,250 listeners. The
   thresholds are on the ListenBrainz scale and need tuning against real candidates.
4. **Build.** Each candidate is matched to a Spotify artist by exact name, its top songs from
   ListenBrainz (with a token) or Deezer are found on Spotify, and the playlist is shuffled so the
   same artist never plays twice in a row. The artist's album tracks fill any gap.

## Quick start

```bash
git clone https://github.com/petekaik/spotify-curator.git && cd spotify-curator
python3 -m pip install -e ".[dev]"
spotify-curator init          # writes .env: add your Spotify app (ListenBrainz token optional)
spotify-curator auth          # one-time OAuth in the browser
spotify-curator profile build
spotify-curator discover tag --tag "stoner rock"
spotify-curator playlist create "Fresh finds" --tag "stoner rock" --dry-run
```

Drop `--dry-run` to write a private playlist to your account. To run it as an agent skill, see
[deploy/README.md](deploy/README.md): OAuth runs once on the host, and the container reads the
token from a read-only mount.

## Drive it from any AI agent (MCP)

`spotify-curator-mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server, so
Claude, Codex, OpenClaw, Hermes or any MCP client can check status, preview and build playlists,
and **tune the ranking of a running deployment** ("fewer big names", "use post-rock for focus").
Tuning is saved in `$SPOTIFY_CURATOR_HOME/tuning.json` and applies to every later run.

| Tool | Does | Writes |
|---|---|---|
| `get_status` | Auth, profile age, ListenBrainz token status | |
| `refresh_profile` | Rebuild the taste profile from Spotify | local profile |
| `discover` | Rank emerging artists for a tag | |
| `create_mood_playlist` | One mood playlist; `dry_run` previews | Spotify |
| `create_weekly_playlists` | All six moods | Spotify |
| `get_reports` | Past runs and playlist URLs | |
| `get_tuning` / `update_tuning` | Read and change ranking settings and mood tags | local tuning |

Tools carry read-only and destructive hints, so clients can ask before anything writes to Spotify.

```bash
# Local, over stdio
claude mcp add spotify-curator -- spotify-curator-mcp
codex mcp add spotify-curator -- spotify-curator-mcp

# Deployed (docker compose service `mcp`, port 8788), over HTTP with a bearer token
claude mcp add --transport http spotify-curator http://<host>:8788/mcp \
  --header "Authorization: Bearer $SPOTIFY_CURATOR_MCP_TOKEN"
```

Any other client: command `spotify-curator-mcp` (stdio), or URL `http://<host>:8788/mcp` with
header `Authorization: Bearer <token>`. HTTP refuses to listen beyond localhost without
`SPOTIFY_CURATOR_MCP_TOKEN`; `GET /health` stays open for health checks.

<details>
<summary><b>Configuration</b></summary>

| Variable | Needed for | Default |
|---|---|---|
| `SPOTIPY_CLIENT_ID`, `SPOTIPY_CLIENT_SECRET` | Spotify ([create an app](https://developer.spotify.com/dashboard)) | none |
| `SPOTIPY_REDIRECT_URI` | Must match a redirect URI registered on the app | `http://127.0.0.1:43827/spotify/callback` |
| `LISTENBRAINZ_TOKEN` | Optional: ListenBrainz top tracks ([get a token](https://listenbrainz.org/settings/)); without it Deezer, then Spotify albums, supply tracks | none |
| `SPOTIFY_CURATOR_HOME` | Profile, caches, token, reports | `~/.spotify-curator` |
| `SPOTIPY_CACHE_PATH` | Token file location (Docker mounts it read-only) | `$SPOTIFY_CURATOR_HOME/.cache` |
| `SPOTIPY_OPEN_BROWSER` | Set `false` on headless hosts | `true` |
| `SPOTIFY_CURATOR_MCP_TOKEN` | MCP over HTTP: bearer token clients must send | none (HTTP is then localhost-only) |
| `SPOTIFY_CURATOR_MCP_HOST`, `_PORT` | MCP over HTTP: bind address | `127.0.0.1`, `8788` |

</details>

## Status

Checked end to end against a real Spotify account on 2026-11-26.

| Area | State |
|---|---|
| CLI: profile → discover → rank → playlist | ✅ Works live: 30-track private playlist, 15 of 15 artists found on Spotify |
| Profile genres from MusicBrainz tags | ✅ Unit-tested; live API checked |
| Docker image with Hermes Agent skill (8 tools) | ✅ Builds and imports in CI · ✅ Image deployed on my own machine since 2026-11-30, runs the weekly gift script · ⏳ skill tools not yet called by a live agent |
| Weekly gift (Hermes cron) | ✅ Test run on 2026-11-30 built 6 playlists and the message reached Discord · ⏳ scheduled Sundays 09:00 Europe/Helsinki, first scheduled run 2026-12-06 |
| ListenBrainz + MusicBrainz discovery, Reddit | ✅ ListenBrainz and MusicBrainz are used by `discover`/`playlist create` · ✅ Reddit client unit-tested, not wired in |
| Track choice | ✅ Unit-tested: top songs from ListenBrainz (with token) or Deezer, matched on Spotify by artist ID, album tracks fill any gap · ✅ ListenBrainz and Deezer calls checked live · ⏳ end-to-end playlist run pending |
| MCP server: 8 tools, stdio and HTTP, persistent tuning | ✅ Checked with a real MCP client over stdio and HTTP |
| Weekly digest (FP-9) | ✅ `spotify-curator digest run` builds a playlist per mood, then `style_count` playlists (default 3) from your top profile styles. The live schedule is the Hermes cron above; `digest schedule` (Sundays 20:00) also exists but is not deployed, and running both would create two sets of playlists |
| Web UI (FP-8) | 📋 Planned |

## How it's built

Built with [Claude Code](https://claude.com/claude-code) as co-developer. The agent writes most of
the code, tests and docs. I set the architecture and backlog priorities, run the live checks and
decide when to release. Since 2026-11-30, every change goes through a pull request that a separate AI reviewer agent
checks against CI, the evaluation gate and a written claims and style guide. The reviewer merges it
if it passes and sends it back with reasons if not. This is a hobby project with little business
risk, so an agent merging is an acceptable gate here; a regulated system would get different gates,
such as a human approval on every merge. The first build, from an empty repo to OAuth, profile,
four discovery sources, ranking, playlist builder, CLI and a Docker agent skill with 242 passing
tests, took one day (2026-07-08).

```mermaid
flowchart LR
    I["Issue<br/>(Feature form:<br/>story, criteria, WSJF)"] --> B[Ranked backlog<br/>docs/FP_PLAN.md]
    B --> D["Agent builds it<br/>test first, per CLAUDE.md"]
    D --> PR[Pull request<br/>template]
    PR --> G{CI gates}
    G -->|pass| R{"Reviewer agent<br/>claims + style guide"}
    R -->|merges| M[main]
    R -->|sends back| D
    M --> RL[Tag vX.Y.Z →<br/>GitHub release<br/>from CHANGELOG]
    G -->|fail| D
```

| Practice | How it runs here |
|---|---|
| **Requirements** | [Feature issue form](.github/ISSUE_TEMPLATE/feature.yml) with user story, testable acceptance criteria and WSJF score (business value ÷ time) → [FP backlog](docs/FP_PLAN.md) |
| **Design** | [Architecture](docs/ARCHITECTURE.md), design notes per FP; agent rules in [CLAUDE.md](CLAUDE.md) |
| **Development** | Test first; tests never call real APIs (mocks and [vcrpy](https://vcrpy.readthedocs.io) cassettes); `pre-commit` runs ruff and a secret scan |
| **QA** | [CI](.github/workflows/ci.yml): ruff lint and format, the full test suite on Python 3.12 and 3.13, coverage gate 80% (86% today), live end-to-end check before release |
| **Evaluation** | [Ranker harness](evals/REPORT.md): the real ranker on frozen real data, four quality metrics gated against a baseline, and checks that each tuning knob does what it claims |
| **Review** | Every PR is reviewed and merged by a separate AI reviewer agent, or sent back with reasons; the [PR template](.github/PULL_REQUEST_TEMPLATE.md) records what the agent did and what a human decided; [Claude Code](.github/workflows/claude.yml) on demand: `@claude review` on a PR, or `@claude` in an issue to delegate work (Haiku, to keep usage low) |
| **Security** | [CodeQL](.github/workflows/codeql.yml) weekly and on PRs, [Dependabot](.github/dependabot.yml) for pip, Actions and the Docker base image, no secrets in git |
| **Ops** | Docker image built and smoke-tested in CI; headless OAuth via a host-side script; config through one module ([src/config.py](src/config.py)) |
| **Release** | [Keep a Changelog](CHANGELOG.md); pushing a `vX.Y.Z` tag publishes the notes as a [GitHub release](.github/workflows/release.yml) |

One example of the loop working: on 2026-11-26 an agent-run code review found that a test was
overwriting the real user profile with fixture data, and that the Docker container could never
find its Spotify token. Both were fixed the same day. The full list is in
the [changelog](CHANGELOG.md).

## Working with the February 2026 Spotify API

Spotify cut the Web API on 2026-02-06
([migration guide](https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide)),
and spotipy 2.26 has not caught up. [`src/spotify/api_v2.py`](src/spotify/api_v2.py) calls the
new endpoints directly.

| Change | What this project does |
|---|---|
| `artist.popularity` and `artist.genres` gone | Listener counts from ListenBrainz; genres from MusicBrainz tags |
| `GET /artists/{id}/top-tracks` removed | Top songs from ListenBrainz (with token) or Deezer; Spotify search finds them by artist ID, and the artist's album tracks fill any gap |
| Search `limit` capped at 10 | Searches 5 results and keeps the exact name match |
| New `POST /playlists/{id}/items`, `PUT /me/library` | Used directly, with the JSON body sent as `payload=` |

## Repository layout

```
src/
  spotify/        OAuth and the Feb 2026 API wrapper
  analyzer/       taste profile, weights, Parquet cache
  discovery/      ListenBrainz, MusicBrainz, Deezer, Reddit + ranking
  playlist/       resolve, pick tracks, shuffle, write
  cli/            Typer CLI
  hermes_skill/   the same pipeline as 8 agent tools
  mcp_server.py   the same tools over MCP (stdio and HTTP)
  daemon/         scheduler, IPC and the weekly digest
  config.py       .env loading and DATA_DIR
skills/           Hermes skill definition and references
deploy/           Dockerfile, compose, host-side OAuth script
docs/             backlog, architecture, v0.2 plan
tests/            tests, fixtures and cassettes
```

## License

[MIT](LICENSE) © Petteri Kaikkonen · More projects at [gitpages.morgeweb.com](https://gitpages.morgeweb.com/)
