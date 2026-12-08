#!/bin/sh
# Hermes cron job (--no-agent): stdout is delivered verbatim, so print only the gift.
# digest run exits non-zero when a non-dry run makes fewer playlists than moods;
# exec passes that status through, so an empty gift fails the cron job instead of reporting success.
exec spotify-curator digest run --gift
