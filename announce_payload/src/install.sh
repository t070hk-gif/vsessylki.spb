#!/bin/bash
# Установка анонс-аналитики (вариант 1) в ~/vk-bot.
# Флаг выключен: после установки бот работает как раньше, пока не включите.
set -euo pipefail
cd /Users/ildarsakiranov/vk-bot

if [[ ! -f post_schedule.py ]]; then
  echo "Не вижу post_schedule.py в $(pwd). Откройте Терминал, выполните:"
  echo "  cd /Users/ildarsakiranov/vk-bot"
  echo "и вставьте установку снова."
  exit 1
fi

SRC="${ANNOUNCE_SRC:-}"
if [[ -z "$SRC" ]]; then
  if [[ -d announce_payload/src ]]; then SRC="$PWD/announce_payload/src"
  elif [[ -f announce_model.py && -f patch_bot.py ]]; then SRC="$PWD"
  else
    echo "Не найдены файлы установки (announce_payload/src)."
    exit 1
  fi
fi

TS=$(date +%Y%m%d_%H%M%S)
BAK="backups/announce_$TS"
mkdir -p "$BAK"
for f in post_schedule.py live_watcher.py config.py; do
  if [[ -f $f ]]; then cp -p "$f" "$BAK/"; echo "backup $f -> $BAK/$f"; fi
done
echo "$PWD" > "$BAK/ROOT"
echo "Откат:"
echo "  cd /Users/ildarsakiranov/vk-bot && cp -p $BAK/post_schedule.py $BAK/live_watcher.py $BAK/config.py . && launchctl kickstart -k \"gui/\$(id -u)/com.hockeyjunior.vkbot\""

# Новые модули (не затираем config.py / post_schedule.py целиком)
for f in announce_model.py announce_banner.py standings.py announce_hooks.py announce_flag.py \
         tournament_ids.json model_hist_games.json.gz patch_bot.py; do
  if [[ -f "$SRC/$f" ]]; then
    cp -p "$SRC/$f" "./$f"
    echo "copied $f"
  elif [[ "$f" == "model_hist_games.json.gz" ]]; then
    echo "НЕТ $f — установка без истории модели не имеет смысла"
    exit 1
  fi
done

if [[ -d "$SRC/logos" ]]; then
  mkdir -p logos
  cp -p -R "$SRC/logos/." logos/
  echo "copied logos/"
fi

python3 patch_bot.py

echo "Проверка синтаксиса..."
python3 -m py_compile announce_model.py announce_banner.py standings.py announce_hooks.py announce_flag.py patch_bot.py post_schedule.py
if [[ -f live_watcher.py ]]; then python3 -m py_compile live_watcher.py; fi
echo "syntax ok"

echo "Пробный рендер (без Telegram)..."
python3 announce_hooks.py --dry-run
echo "dry-run ok"

# Флаг выключен — перезапуск безопасен: поведение публикации не меняется.
if launchctl kickstart -k "gui/$(id -u)/com.hockeyjunior.vkbot"; then
  echo "launchd com.hockeyjunior.vkbot перезапущен."
else
  echo "WARN: не удалось перезапустить launchd. Проверки прошли — перезапустите бота вручную."
fi

echo
echo "Готово. Анонс-аналитика ПОКА ВЫКЛЮЧЕНА (ANNOUNCE_ANALYTICS = False)."
echo "Включить:   cd /Users/ildarsakiranov/vk-bot && python3 announce_flag.py on  && launchctl kickstart -k \"gui/\$(id -u)/com.hockeyjunior.vkbot\""
echo "Выключить:  cd /Users/ildarsakiranov/vk-bot && python3 announce_flag.py off && launchctl kickstart -k \"gui/\$(id -u)/com.hockeyjunior.vkbot\""
echo "Откат:      cd /Users/ildarsakiranov/vk-bot && cp -p $BAK/post_schedule.py $BAK/live_watcher.py $BAK/config.py . && launchctl kickstart -k \"gui/\$(id -u)/com.hockeyjunior.vkbot\""
