"""Точка входа анонс-аналитики для post_schedule / live_watcher.

Пока матч не начался (Europe/Moscow) — в его строке вариант 1
(место/игры/очки + личные встречи + полоса). У начавшегося матча аналитика
снимается, в строке штатное табло со счётом. Когда начались ВСЕ игры дня —
отдаём ровно существующий results/live-баннер. Новый пост дня D публикуется
накануне (D-1) после ANNOUNCE_PUBLISH_EVE_HOUR (по умолчанию 22:00, Europe/Moscow);
ключ posted_days тот же, дублей нет. Любая ошибка или лимит 10 с — (None, None):
бот шлёт прежний баннер турнира. Флаг ANNOUNCE_ANALYTICS по умолчанию выключен.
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


def publish_now():
    """Текущие дата/время для окна публикации — всегда Europe/Moscow."""
    return moscow_now()


def publish_eve_hour():
    """Час накануне, после которого публикуем пост на завтра (0..23, МСК)."""
    try:
        import config
        h = getattr(config, 'ANNOUNCE_PUBLISH_EVE_HOUR', None)
        if h is None:
            h = 22
        h = int(h)
        if 0 <= h <= 23:
            return h
    except Exception:
        pass
    return 22


def _date_only(date_label):
    parts = (date_label or '').split()
    date_s = parts[-1] if parts else ''
    d, mo, y = date_s.split('.')
    return dt.date(int(y), int(mo), int(d))


def should_defer_new_post(date_label, now=None):
    """True — новый пост этого дня ещё рано публиковать.

    Дальше чем завтра (по дате МСК) — ждём. Завтрашние игры — только после
    publish_eve_hour() (по умолчанию 22:00 МСК). Сегодня и прошедшие — сразу.
    Если дату не разобрали — не блокируем (как в штатном коде).
    """
    now = now or publish_now()
    if getattr(now, 'tzinfo', None) is not None:
        now = now.replace(tzinfo=None)
    try:
        match_date = _date_only(date_label)
    except (ValueError, IndexError, AttributeError):
        return False
    days = (match_date - now.date()).days
    if days > 1:
        return True
    if days == 1 and now.hour < publish_eve_hour():
        return True
    return False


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


def match_started(m, now=None):
    """True, если у этой игры есть нормальное HH:MM и начало уже наступило (МСК). --:-- — нет."""
    now = now or moscow_now()
    start = _parse_start((m or {}).get('date') or '', (m or {}).get('time') or '')
    return start is not None and now >= start


def any_match_started(day_matches, now=None):
    """True, если у хотя бы одной игры с нормальным временем уже наступило начало (МСК)."""
    now = now or moscow_now()
    return any(match_started(m, now) for m in (day_matches or []))


def all_matches_started(day_matches, now=None):
    """True, если все игры дня уже начались. Пустой список и --:-- — не начались."""
    now = now or moscow_now()
    ms = list(day_matches or [])
    if not ms:
        return False
    return all(match_started(m, now) for m in ms)



def festive_mode(date_label):
    """(in_season, can_animate) по дате поста. Нет festive.py — (False, False)."""
    try:
        import festive
        d = festive.date_of(date_label)
        if d is None:
            return False, False
        season = bool(festive.in_season(d))
        return season, bool(season and festive.can_animate())
    except Exception:
        return False, False


def festive_header(banner_path, date_label):
    """Выбор шапки как в process_tournament: в сезоне с роликом — обычный баннер
    (гирлянду наложит animate); иначе season_banner; вне сезона — без изменений."""
    banner_path = Path(banner_path)
    season, anim = festive_mode(date_label)
    if not season:
        return banner_path, False
    if anim:
        return banner_path, True
    try:
        import festive
        return Path(festive.season_banner(banner_path, date_label)), False
    except Exception:
        return banner_path, False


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
    """Обёртка: штатный results, если флаг выкл или все игры дня начались;
    иначе анонс / смешанный баннер (аналитика только у неначавшихся)."""
    def _results():
        if results_image is not None:
            return results_image(state_key, banner_path, day_matches, spb_lookup, title, known_fp)
        return None, None

    if not _flag():
        return _results()
    tid = _tid_from_key(state_key, day_matches)
    if tid is None or not _tids_allow(tid):
        return _results()
    # все игры дня начались — ровно существующий results/live (или прежний баннер, если счёта нет)
    if all_matches_started(day_matches):
        return _results()
    out = {'res': (None, None), 'err': None}

    def work():
        try:
            out['res'] = _announce_image(
                state_key, banner_path, day_matches, title, known_fp,
                tid=tid, spb_lookup=spb_lookup,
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


def _score_payload(m, spb_lookup):
    """Счёт / LIVE / авторы — теми же источниками, что _results_image. Без Telegram."""
    score = (m or {}).get('score')
    payload = dict(score=score, live=None, goals1=[], goals2=[])
    try:
        import post_schedule as ps
        date = m.get('date') or ''
        t1, t2 = m.get('team1') or '', m.get('team2') or ''
        if not score and spb_lookup:
            sm = spb_lookup.get(ps.build_match_key(ps.plain_date(date), t1, t2))
            score = (sm or {}).get('score')
        if not score:
            score = ps._LIVE_SCORES.get(ps.build_match_key(ps.plain_date(date), t1, t2))
        g1, g2 = ps._goals_for_banner(m, spb_lookup)
        extra = ps._protocol_extras(m, spb_lookup, score)
        p1, p2 = extra.get('goals1', []), extra.get('goals2', [])
        if (p1 or p2) and len(p1) + len(p2) >= len(g1) + len(g2):
            g1, g2 = p1, p2
        extra.pop('goals1', None)
        extra.pop('goals2', None)
        live = bool(score) and not m.get('score') and ps.is_match_live(date, m.get('time') or '')
        payload = dict(score=score, live=live or None, goals1=g1 or [], goals2=g2 or [], **(extra or {}))
    except Exception:
        payload['score'] = score
    return payload


def _announce_image(state_key, banner_path, day_matches, title, known_fp, live=False, tid=None,
                    spb_lookup=None, now=None):
    """Рисует вариант 1 и смешанный день. Не вызывает Telegram."""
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
    now = now or moscow_now()
    use_form = _form_flag()
    for m in day_matches:
        t1, t2 = m.get('team1') or '', m.get('team2') or ''
        started = match_started(m, now)
        if started:
            pay = _score_payload(m, spb_lookup)
            row = dict(
                time=m.get('time') or None,
                arena=m.get('arena') or '',
                team1=t1, team2=t2,
                started=True,
                pred=None, note=None, s1=None, s2=None, h2h=None,
                **pay,
            )
            rows.append(row)
            continue
        c1, c2 = AM.cohort(t1, meta['by']), AM.cohort(t2, meta['by'])
        fx = dict(meta, c1=c1, c2=c2, dt=day0, start=day0.isoformat())
        p3, _pw = model.predict(fx)
        few = [c for c in (c1, c2) if n_t[c] < 3 and c not in prior_coh]
        row = dict(
            time=m.get('time') or None,
            arena=m.get('arena') or '',
            team1=t1, team2=t2,
            started=False,
            pred=None if few else AM.lr100(p3),
            note='мало данных' if few else None,
            live=False,
            s1=ST.standing_for(t1, c1, tid, day0, games, official),
            s2=ST.standing_for(t2, c2, tid, day0, games, official),
            h2h=ST.format_h2h(ST.h2h_by_season(c1, c2, day0, games)),
        )
        if use_form:
            row['form1'], row['avg1'] = ST.last5_and_avg(c1, tid, day0, games)
            row['form2'], row['avg2'] = ST.last5_and_avg(c2, tid, day0, games)
        rows.append(row)

    mixed = any(r.get('started') for r in rows) and any(not r.get('started') for r in rows)
    kind = 'mixed' if mixed else 'announce'
    fp_obj = dict(
        kind=kind, tid=tid, date=(day_matches[0].get('date') or ''),
        rows=[(r['time'], r['team1'], r['team2'], r.get('pred'), r.get('note'),
               ST.format_stat(r.get('s1')), ST.format_stat(r.get('s2')),
               r.get('h2h'), bool(r.get('live')), bool(r.get('started')),
               r.get('score') or '', str(r.get('goals1') or ''), str(r.get('goals2') or '')) + (('stack', r['shots']) if r.get('shots') else ())
              for r in rows],
    )
    fp = fp_obj['kind'] + ':' + hashlib.md5(
        json.dumps(fp_obj, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    ANNOUNCE_DIR.mkdir(exist_ok=True)
    safe = re.sub(r'[^0-9A-Za-z_.-]', '_', str(state_key))
    out = ANNOUNCE_DIR / (safe + ('_mixed' if kind == 'mixed' else '') + '.png')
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



def dry_run_mixed(out_path=None):
    """Превью смешанного дня: первая игра LIVE со счётом, вторая — аналитика. Без Telegram."""
    import announce_model as AM
    import announce_banner as AB
    import standings as ST

    banner = HERE / 'banners' / '2011_groupa_champ.png'
    if not banner.exists():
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
    official = None
    try:
        html = ST.official_html_for(6573)
        official = ST.parse_official_html(html) if html else None
    except Exception:
        official = None

    def analytics_row(t1, t2, c1, c2, time, arena):
        fx = dict(season='2026/27', comp='perv', by='2011', grp='A', tid=6573, c1=c1, c2=c2, dt=day)
        p3, _ = model.predict(fx)
        return dict(
            time=time, arena=arena, team1=t1, team2=t2, started=False, live=False,
            pred=AM.lr100(p3),
            s1=ST.standing_for(t1, c1, 6573, day, games, official),
            s2=ST.standing_for(t2, c2, 6573, day, games, official),
            h2h=ST.format_h2h(ST.h2h_by_season(c1, c2, day, games)),
        )

    live_row = dict(
        time='11:00', arena='Стрельна', started=True, live=True, score='2:1',
        team1='СКА Стрельна 11', team2='Динамо Питер 11',
        pred=None, s1=None, s2=None, h2h=None, goals1=[], goals2=[],
    )
    pending = analytics_row('СКА Серебряные Львы 11', 'Армия СКА 11',
                            'СКА Серебряные Львы|2011', 'Армия СКА|2011',
                            'время не объявлено', 'Шуваловский лед')
    ANNOUNCE_DIR.mkdir(exist_ok=True)
    out_path = Path(out_path or ANNOUNCE_DIR / 'dry_run_2011A_2026-12-06_mixed.png')
    AB.render(str(banner), [live_row, pending], 'Вс 06.12.2026',
              'Первенство СПб 2011 г.р. · группа А', str(out_path))
    print('dry-run mixed:', out_path,
          'live', live_row['score'], 'pending', pending['pred'],
          ST.format_stat(pending['s1']), 'vs', ST.format_stat(pending['s2']))
    return out_path



def _weekday_label(date_s):
    """'15.12.2026' -> 'Вт 15.12.2026'."""
    try:
        d, mo, y = date_s.split('.')
        wd = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'][dt.date(int(y), int(mo), int(d)).weekday()]
        return f'{wd} {date_s}'
    except Exception:
        return date_s


def festive_preview(date_s='15.12.2026', out_path=None):
    """Локальный рендер праздничного анонса на дату (без Telegram).

    Шапка выбирается как в боте: если можно собрать ролик — обычный баннер, затем
    festive.animate в MP4; если пакетов нет — season_banner (статичная гирлянда).
    Состав пар: Львы–Армия 2011 как образец вёрстки (в hist может не быть игр на эту дату).
    """
    import announce_model as AM
    import announce_banner as AB
    import standings as ST

    date_s = (date_s or '15.12.2026').strip()
    # допускаем '15.12.2026' и 'Вт 15.12.2026'
    parts = date_s.split()
    date_s = parts[-1]
    date_label = _weekday_label(date_s)
    banner = HERE / 'banners' / '2011_groupa_champ.png'
    if not banner.exists():
        for c in (HERE / 'banners' / '2011_groupa_champ.png',
                  Path('/workspace/hockeyspb-rebase/banners/2011_groupa_champ.png')):
            if c.exists():
                banner = c
                break
    if not banner.exists():
        raise SystemExit('не найден banners/2011_groupa_champ.png')
    header, do_anim = festive_header(banner, date_label)
    season, can_anim = festive_mode(date_label)

    games = AM.load_hist()
    day, mo, y = date_s.split('.')
    day0 = dt.datetime(int(y), int(mo), int(day))
    model, scored = AM.train_until(games, day0)
    AM.set_priors_for_season(model, games, '2026/27')
    c1, c2 = 'СКА Серебряные Львы|2011', 'Армия СКА|2011'
    t1, t2 = 'СКА Серебряные Львы 11', 'Армия СКА 11'
    fx = dict(season='2026/27', comp='perv', by='2011', grp='A', tid=6573, c1=c1, c2=c2, dt=day0)
    p3, _ = model.predict(fx)
    official = None
    try:
        html = ST.official_html_for(6573)
        official = ST.parse_official_html(html) if html else None
    except Exception:
        official = None
    row = dict(time='время не объявлено', arena='Шуваловский лед',
               team1=t1, team2=t2, pred=AM.lr100(p3), started=False, live=False,
               s1=ST.standing_for(t1, c1, 6573, day0, games, official),
               s2=ST.standing_for(t2, c2, 6573, day0, games, official),
               h2h=ST.format_h2h(ST.h2h_by_season(c1, c2, day0, games)))
    ANNOUNCE_DIR.mkdir(exist_ok=True)
    out_path = Path(out_path or ANNOUNCE_DIR / f'festive_2011A_{y}-{mo}-{day}.png')
    AB.render(str(header), [row], date_label,
              'Первенство СПб 2011 г.р. · группа А', str(out_path))
    mp4 = None
    if do_anim:
        try:
            import festive
            from PIL import Image as _Img
            mp4 = out_path.with_name(out_path.stem + '_ny.mp4')
            festive.animate(_Img.open(out_path), str(mp4))
        except Exception as e:
            print(f'[WARN] ролик не собрался ({e}) — остаётся картинка')
            mp4 = None
    mode = ('ролик' if mp4 else ('season_banner' if season and not can_anim else
                                 ('вне сезона' if not season else 'шапка обычная')))
    print('festive-preview:', out_path, 'mode', mode,
          'season', season, 'can_animate', can_anim,
          'header', Path(header).name, 'mp4', mp4 or '—',
          'pred', row['pred'])
    return out_path, mp4


def _self_test():
    """Локальные проверки окна публикации и смены баннера, без Telegram."""
    from datetime import datetime
    eve = datetime(2026, 12, 5, 21, 59, 0)
    assert should_defer_new_post('Вс 06.12.2026', eve) is True
    assert should_defer_new_post('Вс 06.12.2026', datetime(2026, 12, 5, 22, 0, 0)) is False
    assert should_defer_new_post('Вс 06.12.2026', datetime(2026, 12, 6, 9, 0, 0)) is False
    assert should_defer_new_post('Сб 05.12.2026', datetime(2026, 12, 5, 10, 0, 0)) is False
    assert should_defer_new_post('Пн 07.12.2026', datetime(2026, 12, 5, 23, 0, 0)) is True
    assert should_defer_new_post('плохо', datetime(2026, 12, 5, 10, 0, 0)) is False
    rows = [
        {'date': 'Вс 06.12.2026', 'time': '--:--'},
        {'date': 'Вс 06.12.2026', 'time': '11:00'},
    ]
    assert any_match_started([rows[0]], datetime(2026, 12, 6, 12, 0, 0)) is False
    assert any_match_started(rows, datetime(2026, 12, 6, 10, 59, 0)) is False
    assert any_match_started(rows, datetime(2026, 12, 6, 11, 0, 0)) is True
    assert match_started(rows[0], datetime(2026, 12, 6, 12, 0, 0)) is False
    assert match_started(rows[1], datetime(2026, 12, 6, 11, 0, 0)) is True
    assert all_matches_started(rows, datetime(2026, 12, 6, 11, 0, 0)) is False
    assert all_matches_started([rows[1]], datetime(2026, 12, 6, 11, 0, 0)) is True
    assert all_matches_started([rows[1], dict(rows[1], time='16:00')], datetime(2026, 12, 6, 11, 0, 0)) is False
    assert all_matches_started([rows[1], dict(rows[1], time='16:00')], datetime(2026, 12, 6, 16, 0, 0)) is True

    # day_image: все начались → штатный results; смешанный → не отдаём results
    started = [dict(date='Вс 06.12.2026', time='11:00', team1='А', team2='Б', tournament_id=6573)]
    mixed = started + [dict(date='Вс 06.12.2026', time='16:00', team1='В', team2='Г', tournament_id=6573)]
    fake = Path('/tmp/announce_selftest_results.png')
    fake.write_bytes(b'x')
    g = globals()
    orig_now = g['moscow_now']
    orig_flag = g['_flag']
    g['_flag'] = lambda: True
    g['moscow_now'] = lambda: datetime(2026, 12, 6, 12, 0, 0)
    try:
        img, fp = day_image('6573_x', fake, started, {}, 't', None,
                            results_image=lambda *a, **k: (fake, 'results-fp'))
        assert fp == 'results-fp' and img == fake, (fp, img)
        img, fp = day_image('6573_x', fake, started, {}, 't', None,
                            results_image=lambda *a, **k: (None, None))
        assert img is None and fp is None
        # смешанный: results есть, но не используем его — рендер анонса (может упасть без баннера/модели)
        # здесь только проверяем, что не возвращается results-fp
        # (полный рендер — в --dry-run --mixed)
        called = {'n': 0}

        def _res(*a, **k):
            called['n'] += 1
            return fake, 'results-fp'
        # mixed day_image will try _announce_image; without hist/banner it may return None, None
        # that's ok as long as it's not results-fp. To avoid network/hist, short-circuit _announce_image.
        orig_ann = g['_announce_image']
        g['_announce_image'] = lambda *a, **k: (Path('/tmp/mixed.png'), 'mixed-fp')
        Path('/tmp/mixed.png').write_bytes(b'y')
        try:
            img, fp = day_image('6573_x', fake, mixed, {}, 't', None, results_image=_res)
            assert fp == 'mixed-fp', fp
            assert called['n'] == 0  # results не считаем, пока не все начались
        finally:
            g['_announce_image'] = orig_ann
    finally:
        g['_flag'] = orig_flag
        g['moscow_now'] = orig_now
    # праздничный период и выбор шапки (без Telegram, ролик не обязателен)
    try:
        import festive  # noqa: F401
        have_festive = True
    except Exception:
        have_festive = False
    if not have_festive:
        print('festive.py не найден — проверку праздничных дат пропускаю')
        print('self-test ok: publish window (МСК 22:00), per-match kickoff, mixed vs all-started')
        return
    s15, a15 = festive_mode('Вт 15.12.2026')
    s14, a14 = festive_mode('Пн 14.12.2026')
    s06, a06 = festive_mode('Вс 06.12.2026')
    s10, a10 = festive_mode('Вс 10.01.2027')
    s11, a11 = festive_mode('Пн 11.01.2027')
    assert s15 is True and a14 is False and s14 is False
    assert s06 is False and s10 is True and s11 is False
    assert a15 in (True, False)  # зависит от imageio на машине
    dummy = Path('/tmp/festive_selftest_banner.png')
    # если festive есть — вне сезона путь не меняется
    dummy.write_bytes(b'x')
    hp, anim = festive_header(dummy, 'Вс 06.12.2026')
    assert anim is False and Path(hp) == dummy
    print('self-test ok: publish window (МСК 22:00), per-match kickoff, mixed vs all-started, festive dates')



if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--live', action='store_true', help='устарело: плашка LIVE на всём анонсе больше не используется')
    p.add_argument('--mixed', action='store_true', help='превью смешанного дня: один LIVE со счётом, один с аналитикой')
    p.add_argument('--self-test', action='store_true')
    p.add_argument('--festive-preview', action='store_true',
                   help='локальный рендер праздничного анонса (без Telegram)')
    p.add_argument('--date', default='15.12.2026', help='дата для --festive-preview, ДД.ММ.ГГГГ')
    p.add_argument('--out', default=None)
    args = p.parse_args()
    if args.self_test:
        _self_test()
    if args.festive_preview:
        festive_preview(args.date, args.out)
    elif args.mixed:
        dry_run_mixed(args.out)
    elif args.dry_run:
        dry_run(args.out, live=args.live)
    if not args.self_test and not args.dry_run and not args.mixed and not args.festive_preview:
        print('Укажите --dry-run, --mixed, --festive-preview и/или --self-test (без Telegram)')
        sys.exit(1)
