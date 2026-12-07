#!/usr/bin/env bash
# Запускает все проверки проекта: unittest, smoke_test.py, JS-тест.
# Полные логи — в /tmp/sbb_tests/, на экран — только итог по этапам.
set -euo pipefail
cd "$(dirname "$0")"

if [ -x .venv39/bin/python ]; then PY=.venv39/bin/python; else PY=python3; fi
if ! "$PY" -c "import telegram" 2>/dev/null; then
  echo "Нет пакета python-telegram-bot для $PY. Выполни: $PY -m pip install -r requirements.txt" >&2
  exit 2
fi

export BOT_TOKEN="${BOT_TOKEN:-123:test}"
LOGDIR=/tmp/sbb_tests
mkdir -p "$LOGDIR"
failed=0

run_stage() {
  local name="$1"; shift
  if "$@" >"$LOGDIR/$name.log" 2>&1; then
    echo "OK    $name"
  else
    echo "FAIL  $name  (лог: $LOGDIR/$name.log)"
    failed=1
  fi
}

run_stage unittest "$PY" -m unittest discover -p 'test_*.py'
run_stage smoke "$PY" smoke_test.py
if command -v node >/dev/null 2>&1; then
  run_stage js_session node test_session_client.js
  run_stage js_load node test_static_load.js
  run_stage js_updateui node test_updateui.js
else
  echo "SKIP  js_session (node не найден)"
fi

exit "$failed"
