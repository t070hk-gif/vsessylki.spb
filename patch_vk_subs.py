#!/usr/bin/env python3
"""Вносит подписки в vk_to_tg_hockey_bot.py и флаг в config.py. Повторный запуск безопасен.
Запуск в папке бота: python3 patch_vk_subs.py [папка]
Ничего не включает: SUBSCRIPTIONS = False, пока не скажете subs_flag.py on."""
import re
import sys
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
MARK = "# === subscriptions v1"
ANCHOR = '\nif __name__ == "__main__":'

BLOCK = MARK + ''': подписки на команды в личке (флаг SUBSCRIPTIONS) ===
# Флаг выключен — прежний get_telegram_updates без изменений. Включён — getUpdates
# читает фоновый поток subs_runtime (единственный потребитель): /start и кнопки
# подписок обрабатывает сам, inline «Поделиться» отвечает через share_inline,
# остальное отдаёт сюда, в process_admin_messages, как раньше. --once — по-старому.
_get_telegram_updates_before_subs = get_telegram_updates


def get_telegram_updates(offset: int) -> list:
    try:
        import subs_runtime as _subs_rt
    except Exception as e:
        print(f"[WARN] подписки не загрузились ({type(e).__name__}) — работаю как раньше")
        return _get_telegram_updates_before_subs(offset)
    try:
        return _subs_rt.get_updates(offset, _get_telegram_updates_before_subs, TG_BOT_TOKEN,
                                    globals().get("ADMIN_TELEGRAM_USER_ID"),
                                    globals().get("_role_allows_run"), once="--once" in sys.argv)
    except Exception as e:
        print(f"[WARN] подписки: {type(e).__name__}")
        if _subs_rt.poller_owned():
            return []            # getUpdates уже читает фоновый поток — второго потребителя не создаём
        return _get_telegram_updates_before_subs(offset)
# === /subscriptions v1 ===

'''


def die(msg):
    print("ПАТЧ НЕ ПРИМЕНЁН:", msg)
    sys.exit(1)


vb = root / "vk_to_tg_hockey_bot.py"
t = vb.read_text(encoding="utf-8")
if MARK in t:
    print("vk_to_tg_hockey_bot.py: подписки уже внесены")
else:
    for need in ("def get_telegram_updates(", "def process_admin_messages(", "TG_BOT_TOKEN", "import sys"):
        if need not in t:
            die(f"в vk_to_tg_hockey_bot.py нет «{need}»")
    n = t.count(ANCHOR)
    if n < 1:
        die('нет блока if __name__ == "__main__":')
    i = t.rfind(ANCHOR)
    t = t[:i] + "\n" + BLOCK + t[i:]
    vb.write_text(t, encoding="utf-8")
    print("vk_to_tg_hockey_bot.py: подписки внесены (за флагом SUBSCRIPTIONS)")

cp = root / "config.py"
c = cp.read_text(encoding="utf-8")
add = []
if not re.search(r"^SUBSCRIPTIONS\s*=", c, re.M):
    add.append("SUBSCRIPTIONS = False  # подписки на команды в личке бота: python3 subs_flag.py on|off")
if not re.search(r"^SUBSCRIPTIONS_DEFAULT_MODE\s*=", c, re.M):
    add.append("SUBSCRIPTIONS_DEFAULT_MODE = 'evening'  # вечер накануне после 22:00; своё время — в боте")
if add:
    cp.write_text(c.rstrip("\n") + "\n\n" + "\n".join(add) + "\n", encoding="utf-8")
    print("config.py: добавлено", ", ".join(a.split()[0] for a in add))
else:
    print("config.py: флаг уже есть")
