#!/bin/bash
# Патч поверх уже установленной анонс-аналитики: логотип Львов и вёрстка LIVE.
# Не трогает post_schedule.py / live_watcher.py / config.py / флаг.
# Перезапуск launchd — только если py_compile и dry-run прошли.
set -euo pipefail
ROOT="${BOT_ROOT:-/Users/ildarsakiranov/vk-bot}"
cd "$ROOT"

if [[ ! -f post_schedule.py ]]; then
  echo "Не вижу post_schedule.py в $(pwd). Сначала: cd /Users/ildarsakiranov/vk-bot"
  exit 1
fi
if [[ ! -f announce_banner.py || ! -f announce_hooks.py ]]; then
  echo "Анонс-аналитика ещё не установлена. Сначала вставьте обновлённые BLOCK1+BLOCK2."
  exit 1
fi

SRC="${ANNOUNCE_FIX_SRC:-}"
if [[ -z "$SRC" ]]; then
  if [[ -d announce_fix_payload/src ]]; then SRC="$PWD/announce_fix_payload/src"
  elif [[ -f announce_banner.py && -d logos ]]; then SRC="$PWD"
  else
    echo "Не найдены файлы патча (announce_fix_payload/src)."
    exit 1
  fi
fi
if [[ ! -f "$SRC/announce_banner.py" ]]; then
  echo "В $SRC нет announce_banner.py"
  exit 1
fi

TS=$(date +%Y%m%d_%H%M%S)
BAK="backups/announce_fix_$TS"
mkdir -p "$BAK"
cp -p announce_banner.py "$BAK/"
if [[ -d logos ]]; then
  mkdir -p "$BAK/logos"
  cp -p -R logos/. "$BAK/logos/" || true
fi
echo "backup -> $BAK"
echo "Откат:"
echo "  cd $ROOT && cp -p $BAK/announce_banner.py ."

cp -p "$SRC/announce_banner.py" ./announce_banner.py
echo "updated announce_banner.py"
if [[ -d "$SRC/logos" ]]; then
  mkdir -p logos
  cp -p -R "$SRC/logos/." logos/
  echo "updated logos/"
fi

echo "Проверка синтаксиса..."
python3 -m py_compile announce_banner.py announce_hooks.py
echo "syntax ok"

echo "Пробный рендер (без Telegram)..."
python3 announce_hooks.py --dry-run
python3 announce_hooks.py --dry-run --live
echo "dry-run ok"

if [[ "${SKIP_RESTART:-0}" == "1" ]]; then
  echo "перезапуск пропущен (SKIP_RESTART=1)"
elif launchctl kickstart -k "gui/$(id -u)/com.hockeyjunior.vkbot"; then
  echo "launchd com.hockeyjunior.vkbot перезапущен."
else
  echo "WARN: не удалось перезапустить launchd. Проверки прошли — перезапустите бота вручную."
fi

echo
echo "Готово. Патч вёрстки LIVE/логотипа применён. Флаг ANNOUNCE_ANALYTICS не менялся."
echo "Откат: cd $ROOT && cp -p $BAK/announce_banner.py ."
