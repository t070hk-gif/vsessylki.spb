#!/usr/bin/env python3
"""Включить/выключить ANNOUNCE_ANALYTICS или задать час публикации в config.py
(без перезаписи файла целиком). Флаг по умолчанию выключен."""
import re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _read() -> str:
    p = ROOT / 'config.py'
    if not p.exists():
        sys.exit('нет config.py — запустите из папки бота')
    return p.read_text(encoding='utf-8')



def _invalidate_config_pyc():
    cache = ROOT / '__pycache__'
    if cache.is_dir():
        for f in cache.glob('config*.pyc'):
            try:
                f.unlink()
            except OSError:
                pass

def set_flag(on: bool) -> None:
    p = ROOT / 'config.py'
    t = _read()
    if not re.search(r'^ANNOUNCE_ANALYTICS\s*=', t, re.M):
        sys.exit('флаг ANNOUNCE_ANALYTICS не найден в config.py — сначала поставьте установку')
    t2, n = re.subn(r'^(ANNOUNCE_ANALYTICS\s*=\s*)(True|False)',
                    rf'\g<1>{on}', t, count=1, flags=re.M)
    if n != 1:
        sys.exit('не удалось заменить ANNOUNCE_ANALYTICS')
    p.write_text(t2, encoding='utf-8')
    _invalidate_config_pyc()
    print('ANNOUNCE_ANALYTICS =', on)


def set_hour(hour: int) -> None:
    if not 0 <= int(hour) <= 23:
        sys.exit('час публикации должен быть от 0 до 23')
    hour = int(hour)
    p = ROOT / 'config.py'
    t = _read()
    line = f'ANNOUNCE_PUBLISH_EVE_HOUR = {hour}  # пост на завтра после этого часа, Europe/Moscow'
    if re.search(r'^ANNOUNCE_PUBLISH_EVE_HOUR\s*=', t, re.M):
        t2, n = re.subn(r'^ANNOUNCE_PUBLISH_EVE_HOUR\s*=\s*\d+.*$',
                        line, t, count=1, flags=re.M)
        if n != 1:
            sys.exit('не удалось заменить ANNOUNCE_PUBLISH_EVE_HOUR')
    else:
        t2 = t.rstrip() + '\n' + line + '\n'
    p.write_text(t2, encoding='utf-8')
    _invalidate_config_pyc()
    print('ANNOUNCE_PUBLISH_EVE_HOUR =', hour, '(Europe/Moscow)')


def show_status() -> None:
    t = _read()

    def grab(name, default='?'):
        m = re.search(rf'^{name}\s*=\s*(.+)$', t, re.M)
        return m.group(1).strip() if m else default

    print('ANNOUNCE_ANALYTICS =', grab('ANNOUNCE_ANALYTICS', 'не задан'))
    print('ANNOUNCE_PUBLISH_EVE_HOUR =', grab('ANNOUNCE_PUBLISH_EVE_HOUR', '22 (по умолчанию)'),
          '# Europe/Moscow')


if __name__ == '__main__':
    arg = (sys.argv[1] if len(sys.argv) > 1 else '').lower()
    if arg in ('on', 'true', '1'):
        set_flag(True)
    elif arg in ('off', 'false', '0'):
        set_flag(False)
    elif arg in ('hour', 'час'):
        if len(sys.argv) < 3:
            sys.exit('usage: python3 announce_flag.py hour 22')
        set_hour(sys.argv[2])
    elif arg in ('status', 'show', ''):
        show_status()
    else:
        print('usage: python3 announce_flag.py on|off|status|hour 22')
        sys.exit(1)
