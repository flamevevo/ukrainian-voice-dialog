#!/bin/bash
# Підбирає поріг луни під мікрофон і динаміки цього Mac. Довідка: bash tune.sh --help
set -euo pipefail
APP="$HOME/Library/Application Support/HolosVoice"
[ -x "$APP/voice-env/bin/python" ] && [ -f "$APP/engine/tune.py" ] || { echo "Спершу встанови або онови програму: bash install.sh"; exit 1; }
exec "$APP/voice-env/bin/python" -W ignore "$APP/engine/tune.py" "$@"
