#!/bin/bash
# Патч поверх уже установленной анонс-аналитики (BLOCK1+BLOCK2).
# Включает правки BLOCK4 (окно 22:00 МСК), если их ещё не ставили.
# Смешанный баннер: аналитика только у неначавшихся матчей;
# у начавшегося — штатное табло со счётом; если начались все — results/live.
# Не публикует в Telegram. Флаг ANNOUNCE_ANALYTICS не включается.
# Перезапуск launchd — только если py_compile, self-test и dry-run прошли.
set -euo pipefail
ROOT="${BOT_ROOT:-/Users/ildarsakiranov/vk-bot}"
cd "$ROOT"

if [[ ! -f post_schedule.py ]]; then
  echo "Не вижу post_schedule.py в $(pwd). Сначала: cd /Users/ildarsakiranov/vk-bot"
  exit 1
fi
if [[ ! -f announce_hooks.py || ! -f announce_banner.py ]]; then
  echo "Анонс-аналитика ещё не установлена. Сначала вставьте обновлённые BLOCK1+BLOCK2."
  exit 1
fi

SRC="${ANNOUNCE_FIX_SRC:-}"
if [[ -z "$SRC" ]]; then
  if [[ -d announce_fix_payload/src ]]; then SRC="$PWD/announce_fix_payload/src"
  else
    echo "Не найдены файлы патча (announce_fix_payload/src)."
    exit 1
  fi
fi
for f in announce_hooks.py announce_banner.py announce_flag.py patch_bot.py; do
  if [[ ! -f "$SRC/$f" ]]; then
    echo "В $SRC нет $f"
    exit 1
  fi
done

TS=$(date +%Y%m%d_%H%M%S)
BAK="backups/announce_mixed_$TS"
mkdir -p "$BAK"
for f in announce_hooks.py announce_banner.py announce_flag.py patch_bot.py post_schedule.py live_watcher.py config.py; do
  if [[ -f $f ]]; then cp -p "$f" "$BAK/"; echo "backup $f -> $BAK/$f"; fi
done
echo "backup -> $BAK"
echo "Откат:"
echo "  cd $ROOT && cp -p $BAK/announce_hooks.py $BAK/announce_banner.py $BAK/announce_flag.py $BAK/patch_bot.py $BAK/post_schedule.py $BAK/config.py . && { [[ -f $BAK/live_watcher.py ]] && cp -p $BAK/live_watcher.py .; true; }"

cp -p "$SRC/announce_hooks.py" ./announce_hooks.py
cp -p "$SRC/announce_banner.py" ./announce_banner.py
cp -p "$SRC/announce_flag.py" ./announce_flag.py
cp -p "$SRC/patch_bot.py" ./patch_bot.py
echo "updated announce_hooks.py announce_banner.py announce_flag.py patch_bot.py"

python3 patch_bot.py

echo "Проверка синтаксиса..."
python3 -m py_compile announce_hooks.py announce_flag.py patch_bot.py announce_banner.py post_schedule.py
if [[ -f live_watcher.py ]]; then python3 -m py_compile live_watcher.py; fi
echo "syntax ok"

echo "Самопроверка окна публикации и смешанного дня (без Telegram)..."
python3 announce_hooks.py --self-test

echo "Пробный рендер (без Telegram)..."
python3 announce_hooks.py --dry-run
python3 announce_hooks.py --mixed
echo "dry-run ok"

if [[ "${SKIP_RESTART:-0}" == "1" ]]; then
  echo "перезапуск пропущен (SKIP_RESTART=1)"
elif launchctl kickstart -k "gui/$(id -u)/com.hockeyjunior.vkbot"; then
  echo "launchd com.hockeyjunior.vkbot перезапущен."
else
  echo "WARN: не удалось перезапустить launchd. Проверки прошли — перезапустите бота вручную."
fi

echo
echo "Готово. Флаг ANNOUNCE_ANALYTICS не менялся (по умолчанию выключен)."
echo "Час публикации: ANNOUNCE_PUBLISH_EVE_HOUR (по умолчанию 22, Europe/Moscow)."
echo "Смотреть:     python3 announce_flag.py status"
echo "Включить:     python3 announce_flag.py on  && launchctl kickstart -k \"gui/\$(id -u)/com.hockeyjunior.vkbot\""
echo "Час (МСК):    python3 announce_flag.py hour 22"
echo "Откат:        cd $ROOT && cp -p $BAK/announce_hooks.py $BAK/announce_banner.py $BAK/announce_flag.py $BAK/patch_bot.py $BAK/post_schedule.py $BAK/config.py ."
