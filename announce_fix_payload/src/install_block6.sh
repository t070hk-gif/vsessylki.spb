#!/bin/bash
# Патч поверх BLOCK5: праздничные ролики 15.12–10.01 и анонс-аналитика.
# festive.py / festive_anim_patch.py не трогает.
# В live_watcher выставляется тот же _FESTIVE_DAY, что в post_schedule,
# чтобы онлайн-счёт не подменял ролик обычным фото.
# Не публикует в Telegram. Флаг ANNOUNCE_ANALYTICS не меняется.
# Перезапуск launchd — только если py_compile, self-test и dry-run прошли.
set -euo pipefail
ROOT="${BOT_ROOT:-/Users/ildarsakiranov/vk-bot}"
cd "$ROOT"

if [[ ! -f post_schedule.py ]]; then
  echo "Не вижу post_schedule.py в $(pwd). Сначала: cd /Users/ildarsakiranov/vk-bot"
  exit 1
fi
if [[ ! -f announce_hooks.py || ! -f announce_banner.py ]]; then
  echo "Анонс-аналитика ещё не установлена. Сначала BLOCK1+BLOCK2, затем BLOCK5 (или обновлённые полные блоки)."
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
for f in announce_hooks.py patch_bot.py; do
  if [[ ! -f "$SRC/$f" ]]; then
    echo "В $SRC нет $f"
    exit 1
  fi
done

TS=$(date +%Y%m%d_%H%M%S)
BAK="backups/announce_festive_$TS"
mkdir -p "$BAK"
for f in announce_hooks.py patch_bot.py live_watcher.py post_schedule.py; do
  if [[ -f $f ]]; then cp -p "$f" "$BAK/"; echo "backup $f -> $BAK/$f"; fi
done
echo "backup -> $BAK"
echo "Откат:"
echo "  cd $ROOT && cp -p $BAK/announce_hooks.py $BAK/patch_bot.py $BAK/live_watcher.py . && { [[ -f $BAK/post_schedule.py ]] && cp -p $BAK/post_schedule.py .; true; }"

cp -p "$SRC/announce_hooks.py" ./announce_hooks.py
cp -p "$SRC/patch_bot.py" ./patch_bot.py
echo "updated announce_hooks.py patch_bot.py"

python3 patch_bot.py

echo "Проверка синтаксиса..."
python3 -m py_compile announce_hooks.py patch_bot.py post_schedule.py
if [[ -f live_watcher.py ]]; then python3 -m py_compile live_watcher.py; fi
echo "syntax ok"

echo "Самопроверка (без Telegram)..."
python3 announce_hooks.py --self-test

echo "Пробный рендер (без Telegram)..."
python3 announce_hooks.py --dry-run
python3 announce_hooks.py --festive-preview --date 15.12.2026
echo "dry-run ok"

if [[ "${SKIP_RESTART:-0}" == "1" ]]; then
  echo "перезапуск пропущен (SKIP_RESTART=1)"
elif launchctl kickstart -k "gui/$(id -u)/com.hockeyjunior.vkbot"; then
  echo "launchd com.hockeyjunior.vkbot перезапущен."
else
  echo "WARN: не удалось перезапустить launchd. Проверки прошли — перезапустите бота вручную."
fi

echo
echo "Готово. festive.py не менялся. Флаг ANNOUNCE_ANALYTICS не менялся."
echo "Превью 15.12: python3 announce_hooks.py --festive-preview --date 15.12.2026"
echo "Откат:        cd $ROOT && cp -p $BAK/announce_hooks.py $BAK/patch_bot.py $BAK/live_watcher.py ."
