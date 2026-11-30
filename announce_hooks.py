"""Точка входа анонс-аналитики для post_schedule / live_watcher.

Пока нет счетов и ни один матч дня ещё не начался (Europe/Moscow) —
рисуем баннер варианта 1 (место/игры/очки + личные встречи).
С момента начала матча на баннере появляется плашка LIVE; как только
существующий _results_image возвращает картинку (есть счёт), она идёт
в эфир без изменений. Любая ошибка или лимит 10 с — (None, None):
бот шлёт прежний баннер турнира.
Флаг ANNOUNCE_ANALYTICS по умолчанию выключен.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
import traceback
import datetime as dt
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

ANNOUNCE_DIR = HERE / 'announce_images'
CACHE_DIR = HERE / 'announce_cache'
TIMEOUT_SEC = 10
MOSCOW = 'Europe/Moscow'


def _flag():
    try:
        import config
        return bool(getattr(config, 'ANNOUNCE_ANALYTICS', False))
    except Exception:
        return False


def _tids_allow(tid):
    try:
        import config
        allowed = getattr(config, 'ANNOUNCE_ANALYTICS_TIDS', None)
        if not allowed:
            return True
        return int(tid) in {int(x) for x in allowed}
    except Exception:
        return True


def _form_flag():
    try:
        import config
        return bool(getattr(config, 'ANNOUNCE_ANALYTICS_FORM', False))
    except Exception:
        return False


def moscow_now():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo(MOSCOW)).replace(tzinfo=None)
    except Exception:
        return dt.datetime.now()


def _parse_start(date_label, time_str):
    """Начало матча как naive datetime в московском времени. None, если время --:-- / пусто."""
    if not time_str or not re.match(r'^\d{1,2}:\d{2}$', str(time_str).strip()):
        return None
    try:
        parts = (date_label or '').split()
        date_s = parts[-1] if parts else ''
        day, month, year = date_s.split('.')
        hour, minute = map(int, time_str.split(':'))
        return dt.datetime(int(year), int(month), int(day), hour, minute)
    except (ValueError, IndexError, AttributeError):
        return None


def any_match_started(day_matches, now=None):
    """True, если у хотя бы одной игры с нормальным временем уже наступило начало (МСК)."""
    now = now or moscow_now()
    for m in day_matches or []:
        start = _parse_start(m.get('date') or '', m.get('time') or '')
        if start is not None and now >= start:
            return True
    return False


def _tid_from_key(state_key, day_matches):
    if day_matches and day_matches[0].get('tournament_id'):
        try:
            return int(day_matches[0]['tournament_id'])
        except (TypeError, ValueError):
            pass
    head = str(state_key or '').split('_', 1)[0]
    return int(head) if head.isdigit() else None


def _day_start(day_matches):
    """Начало календарного дня анонса (00:00 МСК)."""
    lab = (day_matches or [{}])[0].get('date') or ''
    parts = lab.split()
    date_s = parts[-1] if parts else ''
    try:
        d, mo, y = date_s.split('.')
        return dt.datetime(int(y), int(mo), int(d), 0, 0, 0)
    except (ValueError, IndexError):
        return moscow_now().replace(hour=0, minute=0, second=0, microsecond=0)


def day_image(state_key, banner_path, day_matches, spb_lookup, title, known_fp,
              results_image=None):
    """Обёртка: сначала штатный results, иначе анонс / анонс+LIVE. Для вызова из post_schedule."""
    if results_image is not None:
        img, fp = results_image(state_key, banner_path, day_matches, spb_lookup, title, known_fp)
    else:
        img, fp = None, None
    if img is not None or not _flag():
        return img, fp
    tid = _tid_from_key(state_key, day_matches)
    if tid is None or not _tids_allow(tid):
        return img, fp
    started = any_match_started(day_matches)
    out = {'res': (None, None), 'err': None}

    def work():
        try:
            out['res'] = _announce_image(
                state_key, banner_path, day_matches, title, known_fp,
                live=started, tid=tid,
            )
        except Exception as e:
            out['err'] = e
            out['res'] = (None, None)

    th = threading.Thread(target=work, name='announce-analytics', daemon=True)
    th.start()
    th.join(TIMEOUT_SEC)
    if th.is_alive():
        print(f'[WARN] анонс-аналитика: лимит {TIMEOUT_SEC} с для {state_key} — прежний баннер')
        return None, None
    if out['err']:
        print(f'[WARN] анонс-аналитика: {out["err"]} — прежний баннер')
        return None, None
    return out['res']


def _announce_image(state_key, banner_path, day_matches, title, known_fp, live=False, tid=None):
    """Рисует вариант 1. Не вызывает Telegram."""
    import announce_model as AM
    import announce_banner as AB
    import standings as ST

    if not day_matches:
        return None, None
    banner_path = Path(banner_path)
    if not banner_path.exists():
        return None, None

    ids = AM.load_ids()
    meta = AM.tid_meta(ids, tid) if tid else None
    if not meta:
        return None, None

    games = AM.load_hist()
    day0 = _day_start(day_matches)
    # текущий сезон уже в hist-seed; подмешивать свежий кэш, если есть
    games = _merge_cache_games(games, tid, meta)

    model, scored = AM.train_until(games, day0)
    AM.set_priors_for_season(model, games, meta['season'])

    # сколько игр у команды в этом турнире до дня (для «мало данных»)
    n_t = collections_counter(scored, tid)
    prior_coh = {c for g in scored if g.get('season') and g['season'] < meta['season']
                 for c in (g['c1'], g['c2'])}

    official = None
    try:
        html = ST.official_html_for(tid)
        official = ST.parse_official_html(html) if html else None
    except Exception:
        official = None

    rows = []
    now = moscow_now()
    use_form = _form_flag()
    for m in day_matches:
        t1, t2 = m.get('team1') or '', m.get('team2') or ''
        c1, c2 = AM.cohort(t1, meta['by']), AM.cohort(t2, meta['by'])
        fx = dict(meta, c1=c1, c2=c2, dt=day0, start=day0.isoformat())
        p3, _pw = model.predict(fx)
        few = [c for c in (c1, c2) if n_t[c] < 3 and c not in prior_coh]
        start = _parse_start(m.get('date') or '', m.get('time') or '')
        is_live = bool(live and start is not None and now >= start)
        row = dict(
            time=m.get('time') or None,
            arena=m.get('arena') or '',
            team1=t1, team2=t2,
            pred=None if few else AM.lr100(p3),
            note='мало данных' if few else None,
            live=is_live,
            s1=ST.standing_for(t1, c1, tid, day0, games, official),
            s2=ST.standing_for(t2, c2, tid, day0, games, official),
            h2h=ST.format_h2h(ST.h2h_by_season(c1, c2, day0, games)),
        )
        if use_form:
            row['form1'], row['avg1'] = ST.last5_and_avg(c1, tid, day0, games)
            row['form2'], row['avg2'] = ST.last5_and_avg(c2, tid, day0, games)
        rows.append(row)

    fp_obj = dict(
        kind='announce-live' if any(r.get('live') for r in rows) else 'announce',
        tid=tid, date=(day_matches[0].get('date') or ''),
        rows=[(r['time'], r['team1'], r['team2'], r.get('pred'), r.get('note'),
               ST.format_stat(r.get('s1')), ST.format_stat(r.get('s2')),
               r.get('h2h'), bool(r.get('live'))) for r in rows],
    )
    fp = fp_obj['kind'] + ':' + hashlib.md5(
        json.dumps(fp_obj, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    ANNOUNCE_DIR.mkdir(exist_ok=True)
    safe = re.sub(r'[^0-9A-Za-z_.-]', '_', str(state_key))
    out = ANNOUNCE_DIR / (safe + ('_live' if fp_obj['kind'] == 'announce-live' else '') + '.png')
    if known_fp == fp and out.exists():
        return out, fp
    date_label = day_matches[0].get('date') or ''
    AB.render(str(banner_path), rows, date_label, title, str(out))
    return out, fp


def collections_counter(scored, tid):
    import collections
    tid = int(tid)
    return collections.Counter(
        c for g in scored if int(g['tid']) == tid for c in (g['c1'], g['c2'])
    )


def _merge_cache_games(games, tid, meta):
    """Подмешивает распарсенные матчи из announce_cache/fhspb, если файл есть."""
    cache = CACHE_DIR / 'fhspb'
    if not cache.exists():
        return games
    try:
        import post_schedule as ps
    except Exception:
        return games
    have = {(str(g.get('id')), int(g['tid'])) for g in games if g.get('id') is not None}
    extra = []
    for p in list(cache.glob(f'{tid}.html')) + list(cache.glob(f'{tid}_m*.html')):
        try:
            html = p.read_text(encoding='utf-8', errors='ignore')
            for m in ps.parse_matches(html):
                if int(m['tournament_id']) != int(tid):
                    continue
                mid = m.get('match_id')
                key = (str(mid), int(tid))
                if key in have:
                    continue
                start = _iso_start(m.get('date'), m.get('time'))
                if not start:
                    continue
                a = b = suf = None
                if m.get('score'):
                    mm = re.match(r'^\s*(\d+)\s*:\s*(\d+)\s*(.*)$', m['score'])
                    if mm:
                        a, b, suf = int(mm.group(1)), int(mm.group(2)), mm.group(3).strip() or None
                g = dict(meta, id=mid, start=start, dt=dt.datetime.fromisoformat(start),
                         time=m.get('time'), arena=m.get('arena') or '',
                         t1=m['team1'], t2=m['team2'],
                         c1=AM_cohort(m['team1'], meta['by']),
                         c2=AM_cohort(m['team2'], meta['by']),
                         a=a, b=b, suf=suf)
                extra.append(g)
                have.add(key)
        except Exception:
            continue
    return games + extra if extra else games


def AM_cohort(n, by):
    import announce_model as AM
    return AM.cohort(n, by)


def _iso_start(date_label, time_str):
    start = _parse_start(date_label, time_str or '00:00')
    return start.isoformat() if start else None


def _day_image_public(*args, **kwargs):
    """Имя, которое вставляется в post_schedule как _day_image."""
    return day_image(*args, **kwargs)


def dry_run(out_path=None, live=False):
    """Локальный пробный рендер 06.12 Львы–Армия, без Telegram."""
    import announce_model as AM
    import announce_banner as AB
    import standings as ST

    banner = HERE / 'banners' / '2011_groupa_champ.png'
    if not banner.exists():
        # типичные места на Mac и в репозитории
        for c in (HERE / 'banners' / '2011_groupa_champ.png',
                  Path('/workspace/hockeyspb-rebase/banners/2011_groupa_champ.png')):
            if c.exists():
                banner = c
                break
    if not banner.exists():
        raise SystemExit('не найден banners/2011_groupa_champ.png')
    games = AM.load_hist()
    day = dt.datetime(2026, 12, 6)
    model, scored = AM.train_until(games, day)
    AM.set_priors_for_season(model, games, '2026/27')
    c1, c2 = 'СКА Серебряные Львы|2011', 'Армия СКА|2011'
    t1, t2 = 'СКА Серебряные Львы 11', 'Армия СКА 11'
    fx = dict(season='2026/27', comp='perv', by='2011', grp='A', tid=6573, c1=c1, c2=c2, dt=day)
    p3, _ = model.predict(fx)
    official = None
    try:
        html = ST.official_html_for(6573)
        official = ST.parse_official_html(html) if html else None
    except Exception:
        official = None
    s1 = ST.standing_for(t1, c1, 6573, day, games, official)
    s2 = ST.standing_for(t2, c2, 6573, day, games, official)
    h2h = ST.format_h2h(ST.h2h_by_season(c1, c2, day, games))
    row = dict(time='время не объявлено', arena='Шуваловский лед',
               team1=t1, team2=t2, pred=AM.lr100(p3),
               s1=s1, s2=s2, h2h=h2h, live=bool(live))
    ANNOUNCE_DIR.mkdir(exist_ok=True)
    out_path = Path(out_path or ANNOUNCE_DIR / ('dry_run_2011A_2026-12-06_live.png' if live
                                                else 'dry_run_2011A_2026-12-06.png'))
    AB.render(str(banner), [row], 'Вс 06.12.2026',
              'Первенство СПб 2011 г.р. · группа А', str(out_path))
    print('dry-run:', out_path, 'pred', row['pred'],
          ST.format_stat(s1), 'vs', ST.format_stat(s2), 'live' if live else 'announce')
    return out_path


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--live', action='store_true', help='превью со знаком LIVE')
    p.add_argument('--out', default=None)
    args = p.parse_args()
    if args.dry_run:
        dry_run(args.out, live=args.live)
    else:
        print('Укажите --dry-run (локальный рендер, без Telegram)')
        sys.exit(1)
