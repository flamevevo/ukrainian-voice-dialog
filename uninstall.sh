#!/bin/bash
# Прибирає голосову розмову. Завантажені моделі лишаються в кешах (шляхи в README.md).
set -euo pipefail
rm -rf "$HOME/.claude/skills/holos-voice" "$HOME/Library/Application Support/HolosVoice"
echo "Прибрано. Перезапусти Claude."
