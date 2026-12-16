"""Keep tests away from the real ~/.spotify-curator (profile, token cache, API caches)."""

import os
import tempfile

# Must run before any src module is imported: DATA_DIR is read at import time.
os.environ["SPOTIFY_CURATOR_HOME"] = tempfile.mkdtemp(prefix="spotify-curator-test-")
os.environ.pop("SPOTIPY_CACHE_PATH", None)
# Empty (not unset) so .env can't fill it: no real ListenBrainz calls from tests.
os.environ["LISTENBRAINZ_TOKEN"] = ""


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_rate_limits(tmp_path, monkeypatch):
    """Each test starts with no source rate-limited."""
    from src import ratelimit

    monkeypatch.setattr(ratelimit, "STATE_PATH", tmp_path / "rate_limits.json")
