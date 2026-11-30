#!/usr/bin/env python3
"""Включить или выключить ANNOUNCE_ANALYTICS в config.py (без перезаписи файла целиком)."""
import re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def set_flag(on: bool) -> None:
    p = ROOT / 'config.py'
    t = p.read_text(encoding='utf-8')
    if not re.search(r'^ANNOUNCE_ANALYTICS\s*=', t, re.M):
        sys.exit('флаг ANNOUNCE_ANALYTICS не найден в config.py — сначала поставьте установку')
    t2, n = re.subn(r'^(ANNOUNCE_ANALYTICS\s*=\s*)(True|False)',
                    rf'\g<1>{on}', t, count=1, flags=re.M)
    if n != 1:
        sys.exit('не удалось заменить ANNOUNCE_ANALYTICS')
    p.write_text(t2, encoding='utf-8')
    print('ANNOUNCE_ANALYTICS =', on)


if __name__ == '__main__':
    arg = (sys.argv[1] if len(sys.argv) > 1 else '').lower()
    if arg in ('on', 'true', '1'):
        set_flag(True)
    elif arg in ('off', 'false', '0'):
        set_flag(False)
    else:
        print('usage: python3 announce_flag.py on|off')
        sys.exit(1)
