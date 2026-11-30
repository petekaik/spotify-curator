#!/bin/sh
# Hermes cron job (--no-agent): stdout is delivered verbatim, so print only the gift.
exec spotify-curator digest run --gift
