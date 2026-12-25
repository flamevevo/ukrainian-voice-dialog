#!/bin/bash
# Встановлює голосову розмову для Claude Code на Mac з процесором Apple.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
APP="$HOME/Library/Application Support/HolosVoice"
MOD="$HOME/.claude/skills/holos-voice"
stop() { echo; echo "Зупинено: $1"; exit 1; }

echo "1/5 Перевіряю комп'ютер"
[ "$(uname -m)" = arm64 ] || stop "потрібен Mac з процесором Apple (M1 або новіший)."
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 15 ] || stop "потрібна macOS 15 або новіша."
xcode-select -p >/dev/null 2>&1 || stop "немає інструментів Apple. Виконай: xcode-select --install , дочекайся кінця і запусти установник ще раз."
xcrun swift --version 2>/dev/null | grep -qE "Swift version (6\.([2-9]|[1-9][0-9])|[7-9])" || stop "застарілі інструменти Apple, потрібен Swift 6.2 або новіший. Онови Command Line Tools у Параметрах системи."
PY=""
for p in python3.13 /opt/homebrew/bin/python3.13 /usr/local/bin/python3.13 /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13; do
  if command -v "$p" >/dev/null 2>&1; then PY="$(command -v "$p")"; break; fi
done
[ -n "$PY" ] || stop "потрібен Python 3.13: установник є на python.org, або виконай: brew install python@3.13"
[ "$(df -g "$HOME" | awk 'NR==2{print $4}')" -ge 8 ] || stop "потрібно щонайменше 8 ГБ вільного місця."

echo "2/5 Копіюю файли"
mkdir -p "$APP/engine" "$APP/helper"
cp "$HERE"/engine/*.py "$HERE"/engine/*.json "$APP/engine/"
cp "$HERE/helper/Package.swift" "$HERE/helper/Package.resolved" "$APP/helper/"
rm -rf "$APP/helper/Sources"; cp -R "$HERE/helper/Sources" "$APP/helper/"

echo "3/5 Встановлюю бібліотеки (кілька хвилин)"
[ -x "$APP/voice-env/bin/python" ] || "$PY" -m venv "$APP/voice-env"
"$APP/voice-env/bin/python" -m pip install -q --disable-pip-version-check "pip==26.3.1"
"$APP/voice-env/bin/python" -m pip install -q --disable-pip-version-check -r "$HERE/requirements.txt" -c "$HERE/constraints.txt"
"$APP/voice-env/bin/python" -m pip install -q --disable-pip-version-check --no-deps -r "$HERE/requirements-stress.txt"
"$APP/voice-env/bin/python" -m pip check >/dev/null || stop "бібліотеки не узгоджені між собою."

echo "4/5 Збираю модуль звуку і завантажую моделі"
(cd "$APP/helper" && xcrun swift build -c release 2>&1 | tail -1)
"$APP/voice-env/bin/python" "$HERE/models.py"
echo "  розпізнавання мови (близько 470 МБ)"
"$APP/voice-env/bin/python" - "$APP/helper/.build/release/VoiceIO" <<'PYEOF'
import json, subprocess, sys
p = subprocess.Popen([sys.argv[1], '--file', '1'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
for line in p.stdout:
    e = json.loads(line)
    if e['ev'] == 'ready': p.kill(); print('  розпізнавання готове'); break
    if e['ev'] == 'fatal': p.kill(); sys.exit('  помилка: ' + e.get('message', ''))
else: sys.exit('  модуль звуку не запустився')
PYEOF

echo "5/5 Підключаю до Claude"
rm -rf "$MOD"; mkdir -p "$MOD"
cp -R "$HERE/mod/." "$MOD/"
"$APP/voice-env/bin/python" - "$MOD/hooks/register.tsx" "$APP" <<'PYEOF'
import json, sys
path, app = sys.argv[1:]
text = open(path, encoding='utf-8').read()
open(path, 'w', encoding='utf-8').write(text.replace("'__HOLOS_VOICE_ROOT__'", json.dumps(app, ensure_ascii=False)))
PYEOF
echo
echo "Готово. Перезапусти програму Claude, відкрий нову сесію у вкладці Code"
echo "і надішли /golos першим повідомленням. Далі над полем вводу буде кнопка."
