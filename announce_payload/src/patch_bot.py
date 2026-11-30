#!/usr/bin/env python3
"""Идемпотентные правки post_schedule.py, live_watcher.py и config.py."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent

WRAPPER = '''
def _day_image(state_key, banner_path, day_matches, spb_lookup, title, known_fp):
    """Анонс-аналитика до начала матча; при ошибке — штатный results."""
    try:
        import announce_hooks as _ah
        return _ah.day_image(state_key, banner_path, day_matches, spb_lookup, title, known_fp,
                             results_image=_results_image)
    except Exception as _e:
        print(f"[WARN] анонс-аналитика недоступна ({_e}) — прежний баннер")
        return _results_image(state_key, banner_path, day_matches, spb_lookup, title, known_fp)

'''

CONFIG_BLOCK = '''

# --- анонс-аналитика пар (по умолчанию выключено; публикация ссылок не меняется) ---
ANNOUNCE_ANALYTICS = False
ANNOUNCE_ANALYTICS_TIDS = None  # None = все турниры fhspb; или {6573, ...}
ANNOUNCE_ANALYTICS_FORM = False  # точки формы; выкл. = вариант 1 (место/игры + личные встречи)
'''

ANCHOR_INSERT = 'def _group_of(state_key):'
CALL_OLD = 'img, img_fp = _results_image('
CALL_NEW = 'img, img_fp = _day_image('

LW_OLD = '''        if existing.get("banner") and Path(existing["banner"]).exists():
            img, img_fp = sched._results_image(state_key, Path(existing["banner"]), day_matches, spb_lookup,
                                               existing.get("title", ""), existing.get("image_fp"))
'''
LW_NEW = '''        if existing.get("banner") and Path(existing["banner"]).exists():
            _img_fn = getattr(sched, "_day_image", sched._results_image)
            img, img_fp = _img_fn(state_key, Path(existing["banner"]), day_matches, spb_lookup,
                                               existing.get("title", ""), existing.get("image_fp"))
'''


def patch_post_schedule(path: Path) -> str:
    t = path.read_text(encoding='utf-8')
    if 'def _day_image(' not in t:
        if t.count(ANCHOR_INSERT) != 1:
            return f'якорь {ANCHOR_INSERT!r} в post_schedule.py найден {t.count(ANCHOR_INSERT)} раз'
        t = t.replace(ANCHOR_INSERT, WRAPPER + ANCHOR_INSERT, 1)
    n_old = t.count(CALL_OLD)
    n_new = t.count(CALL_NEW)
    # определение _results_image оставляем; меняем только вызовы
    if n_old:
        t = t.replace(CALL_OLD, CALL_NEW)
    # после замены должно быть 3 вызова _day_image (update + 2 новых поста)
    n_calls = t.count(CALL_NEW)
    if n_calls < 2:
        return f'после замены мало вызовов _day_image ({n_calls})'
    path.write_text(t, encoding='utf-8')
    return f'post_schedule.py: обёртка ok, вызовов _day_image={n_calls} (было _results_image {n_old}, уже заменено {n_new})'


def patch_live_watcher(path: Path) -> str:
    if not path.exists():
        return 'live_watcher.py не найден — пропуск (основной цикл всё равно подхватит)'
    t = path.read_text(encoding='utf-8')
    if 'getattr(sched, "_day_image"' in t:
        return 'live_watcher.py: уже пропатчен'
    if t.count(LW_OLD) != 1:
        return f'live_watcher.py: якорь найден {t.count(LW_OLD)} раз — не трогаю (основной цикл всё равно подхватит)'
    path.write_text(t.replace(LW_OLD, LW_NEW, 1), encoding='utf-8')
    return 'live_watcher.py: вызов через getattr(_day_image, fallback=_results_image)'


def patch_config(path: Path) -> str:
    if not path.exists():
        return 'config.py не найден'
    t = path.read_text(encoding='utf-8')
    if 'ANNOUNCE_ANALYTICS =' in t:
        return 'config.py: флаги уже есть'
    path.write_text(t.rstrip() + CONFIG_BLOCK, encoding='utf-8')
    return 'config.py: добавлены флаги (ANNOUNCE_ANALYTICS = False)'


def main():
    ps = ROOT / 'post_schedule.py'
    if not ps.exists():
        sys.exit('нет post_schedule.py — запустите из папки бота')
    msgs = [
        patch_post_schedule(ps),
        patch_live_watcher(ROOT / 'live_watcher.py'),
        patch_config(ROOT / 'config.py'),
    ]
    for m in msgs:
        print(m)
        if m.startswith('якорь') or 'мало вызовов' in m:
            sys.exit(m)


if __name__ == '__main__':
    main()
