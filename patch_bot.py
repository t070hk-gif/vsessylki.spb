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
ANNOUNCE_PUBLISH_EVE_HOUR = 22  # пост на завтра после этого часа, Europe/Moscow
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



DEFER_HELPER = """
def _defer_new_day_post(date_label: str) -> bool:
    \"\"\"Новый пост дня: дальше чем завтра, или завтра до часа накануне (Europe/Moscow).\"\"\"
    try:
        import announce_hooks as _ah
        return bool(_ah.should_defer_new_post(date_label))
    except Exception:
        try:
            days_until = (parse_match_date(date_label) - datetime.now().date()).days
        except (ValueError, IndexError):
            return False
        if days_until > 1:
            return True
        if days_until == 1 and datetime.now().hour < PUBLISH_EVE_HOUR:
            return True
        return False

"""

DEFER_ANCHOR = "def load_state() -> dict:"

GATE_OLD_1 = """            try:
                match_date = parse_match_date(date_label)
                days_until = (match_date - datetime.now().date()).days
            except (ValueError, IndexError):
                days_until = 0  # если дату не удалось разобрать — не блокируем публикацию

            if days_until > 1:
                continue
            # Пост на ЗАВТРАШНИЕ игры — только вечером накануне, после
            # PUBLISH_EVE_HOUR (игры сегодня/прошедшие публикуются сразу).
            if days_until == 1 and datetime.now().hour < PUBLISH_EVE_HOUR:
                continue
"""
GATE_NEW_1 = """            # Пост на ЗАВТРАШНИЕ игры — только вечером накануне
            # (ANNOUNCE_PUBLISH_EVE_HOUR, Europe/Moscow). Сегодня/прошедшие — сразу.
            if _defer_new_day_post(date_label):
                continue
"""
GATE_OLD_2 = """            try:
                days_until = (parse_match_date(date_label) - datetime.now().date()).days
            except (ValueError, IndexError):
                days_until = 0
            if days_until > 1:
                continue
            if days_until == 1 and datetime.now().hour < PUBLISH_EVE_HOUR:
                continue
"""
GATE_NEW_2 = """            if _defer_new_day_post(date_label):
                continue
"""


def patch_publish_gate(path, t):
    """Вставляет хелпер и заменяет два окна публикации. Идемпотентно."""
    notes = []
    if "def _defer_new_day_post(" not in t:
        if t.count(DEFER_ANCHOR) != 1:
            return t, "якорь %r для окна публикации найден %s раз" % (DEFER_ANCHOR, t.count(DEFER_ANCHOR))
        t = t.replace(DEFER_ANCHOR, DEFER_HELPER + DEFER_ANCHOR, 1)
        notes.append("хелпер _defer_new_day_post")
    n1 = t.count(GATE_OLD_1)
    if n1:
        t = t.replace(GATE_OLD_1, GATE_NEW_1)
        notes.append("ворота process_tournament x%s" % n1)
    n2 = t.count(GATE_OLD_2)
    if n2:
        t = t.replace(GATE_OLD_2, GATE_NEW_2)
        notes.append("ворота junior/кубок x%s" % n2)
    ncall = t.count("if _defer_new_day_post(date_label):")
    if ncall < 2:
        return t, "после замены мало вызовов _defer_new_day_post (%s)" % ncall
    return t, "окно публикации: " + (", ".join(notes) if notes else "уже на месте")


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
    t, gate_msg = patch_publish_gate(path, t)
    if gate_msg.startswith('якорь') or 'мало вызовов' in gate_msg:
        return gate_msg
    path.write_text(t, encoding='utf-8')
    return (f'post_schedule.py: обёртка ok, вызовов _day_image={n_calls} '
            f'(было _results_image {n_old}, уже заменено {n_new}); {gate_msg}')


LW_FESTIVE_MARK = "sched._FESTIVE_DAY = bool("

LW_FESTIVE_OLD = '''        print(f"[LIVE-ОБНОВЛЕНИЕ{' + баннер' if image_changed else ''}] {state_key} — {date_label}")
        if not dry_run:
            try:
                if image_changed:
                    sched.edit_media(existing["message_id"], img, caption, entry.get("topic_id"))
                    existing["image_fp"] = img_fp
                else:
                    sched.edit_caption(existing["message_id"], caption, topic_id=entry.get("topic_id"))
                existing["caption"] = caption
                sched.save_state(state)
                updated_count += 1
            except Exception as e:
                print(f"[ERROR] Не удалось обновить {state_key}: {e}")
'''

LW_FESTIVE_NEW = '''        print(f"[LIVE-ОБНОВЛЕНИЕ{' + баннер' if image_changed else ''}] {state_key} — {date_label}")
        if not dry_run:
            try:
                # праздничный день: тот же признак, что в post_schedule (ролик вместо фото)
                try:
                    import festive as _festive
                    sched._FESTIVE_DAY = bool(
                        _festive.in_season(_festive.date_of(date_label)) and _festive.can_animate()
                    )
                except Exception:
                    sched._FESTIVE_DAY = False
                if image_changed:
                    sched.edit_media(existing["message_id"], img, caption, entry.get("topic_id"))
                    existing["image_fp"] = img_fp
                else:
                    sched.edit_caption(existing["message_id"], caption, topic_id=entry.get("topic_id"))
                existing["caption"] = caption
                sched.save_state(state)
                updated_count += 1
            except Exception as e:
                print(f"[ERROR] Не удалось обновить {state_key}: {e}")
            finally:
                sched._FESTIVE_DAY = False
'''


def patch_live_watcher(path: Path) -> str:
    if not path.exists():
        return 'live_watcher.py не найден — пропуск (основной цикл всё равно подхватит)'
    t = path.read_text(encoding='utf-8')
    notes = []
    if 'getattr(sched, "_day_image"' not in t:
        if t.count(LW_OLD) != 1:
            notes.append(f'якорь getattr найден {t.count(LW_OLD)} раз — не трогаю')
        else:
            t = t.replace(LW_OLD, LW_NEW, 1)
            notes.append('вызов через getattr(_day_image)')
    else:
        notes.append('getattr уже есть')
    if LW_FESTIVE_MARK not in t:
        if t.count(LW_FESTIVE_OLD) != 1:
            notes.append(f'якорь festive live найден {t.count(LW_FESTIVE_OLD)} раз — не трогаю')
        else:
            t = t.replace(LW_FESTIVE_OLD, LW_FESTIVE_NEW, 1)
            notes.append('признак _FESTIVE_DAY перед edit_media')
    else:
        notes.append('признак _FESTIVE_DAY уже есть')
    path.write_text(t, encoding='utf-8')
    return 'live_watcher.py: ' + '; '.join(notes)

HOUR_LINE = 'ANNOUNCE_PUBLISH_EVE_HOUR = 22  # пост на завтра после этого часа, Europe/Moscow'


def patch_config(path: Path) -> str:
    if not path.exists():
        return 'config.py не найден'
    t = path.read_text(encoding='utf-8')
    notes = []
    if 'ANNOUNCE_ANALYTICS =' not in t:
        t = t.rstrip() + CONFIG_BLOCK
        notes.append('добавлены флаги (ANNOUNCE_ANALYTICS = False)')
    elif 'ANNOUNCE_PUBLISH_EVE_HOUR' not in t:
        t = t.rstrip() + '\n' + HOUR_LINE + '\n'
        notes.append('добавлен ANNOUNCE_PUBLISH_EVE_HOUR = 22')
    else:
        notes.append('флаги уже есть')
    path.write_text(t, encoding='utf-8')
    return 'config.py: ' + '; '.join(notes)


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
