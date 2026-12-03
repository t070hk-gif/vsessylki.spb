#!/usr/bin/env python3
"""python3 subs_flag.py on|off|status|mode evening — флаг подписок в config.py.
После on/off перезапустите бота: launchctl kickstart -k "gui/$(id -u)/com.hockeyjunior.vkbot".
mode — значение по умолчанию для новых/старых чатов без своей настройки;
у каждого своё время задаётся в боте («Мои подписки» → «Время уведомлений»)."""
import re
import sys
from pathlib import Path

P = Path(__file__).resolve().parent / "config.py"
MODES = ("evening", "07", "08", "09", "10")


def main():
    arg = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    t = P.read_text(encoding="utf-8")
    if arg in ("on", "off"):
        t2, n = re.subn(r"^(SUBSCRIPTIONS\s*=\s*)(True|False)", rf"\g<1>{arg == 'on'}", t, count=1, flags=re.M)
        if n != 1:
            sys.exit("SUBSCRIPTIONS не найден в config.py — сначала установка")
        P.write_text(t2, encoding="utf-8")
        for f in (P.parent / "__pycache__").glob("config*.pyc"):
            f.unlink(missing_ok=True)
        print("SUBSCRIPTIONS =", arg == "on", "— перезапустите бота")
    elif arg == "mode" and len(sys.argv) > 2 and sys.argv[2] in MODES:
        mode = sys.argv[2]
        if re.search(r"^SUBSCRIPTIONS_DEFAULT_MODE\s*=", t, re.M):
            t2, n = re.subn(r"^SUBSCRIPTIONS_DEFAULT_MODE\s*=\s*['\"]?[\w]+['\"]?",
                            f"SUBSCRIPTIONS_DEFAULT_MODE = '{mode}'", t, count=1, flags=re.M)
            if n != 1:
                sys.exit("не удалось обновить SUBSCRIPTIONS_DEFAULT_MODE")
        else:
            t2 = t.rstrip("\n") + f"\n\nSUBSCRIPTIONS_DEFAULT_MODE = '{mode}'\n"
        P.write_text(t2, encoding="utf-8")
        print("SUBSCRIPTIONS_DEFAULT_MODE =", mode)
    elif arg == "status":
        for name in ("SUBSCRIPTIONS", "SUBSCRIPTIONS_DEFAULT_MODE"):
            m = re.search(rf"^{name}\s*=\s*(\S+)", t, re.M)
            print(name, "=", m.group(1) if m else "не задан")
        import json
        try:
            d = json.loads((P.parent / "subscriptions.json").read_text(encoding="utf-8"))
            chats = d.get("chats", {})
            on = [c for c in chats.values() if c.get("on", True) and c.get("subs")]
            print(f"подписчиков: {len(on)} активных из {len(chats)}")
        except (OSError, ValueError):
            print("подписчиков: 0")
    else:
        sys.exit("usage: python3 subs_flag.py on|off|status|mode evening|07|08|09|10")


if __name__ == "__main__":
    main()
