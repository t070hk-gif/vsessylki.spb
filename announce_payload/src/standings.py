"""Место и игры в текущем турнире + личные встречи по сезонам.

Официальная таблица: https://fhspb.ru/Standings?TournamentID=...
Если на странице несколько таблиц (этапы), берём текущий этап
(«За 1–8 место» и т.п.), а не завершённый «Первый этап».

Если официальная страница уже содержит матчи дня анонса или более поздние
(типично для исторических превью), место считается по собранным результатам
на начало дня: победа (осн./ОТ/буллиты/ТР) = 2 очка, поражение в ОТ/буллитах
или ничья = 1, поражение в основное = 0. Ничья мест: очки, победы, разница, шайбы.
"""
from __future__ import annotations

import collections
import datetime as dt
import html as html_lib
import re
from pathlib import Path

OT_SUF = {'ОТ', 'ПБ', 'Б'}
SEASON_LAB = [('2024/25', '24/25'), ('2025/26', '25/26'), ('2026/27', '26/27')]

_TABLE_RE = re.compile(r'<table[^>]*id="StandingsGridView"[^>]*>(.*?)</table>', re.S)
_CELL_RE = re.compile(r'<t[dh][^>]*>(.*?)</t[dh]>', re.S)
_AGE_TAIL = re.compile(r'\s(?:09|1[0-8])(?=(?:\s\d)?$)')


def ru_games(n: int) -> str:
    if 11 <= n % 100 <= 14:
        return 'игр'
    if n % 10 == 1:
        return 'игра'
    if n % 10 in (2, 3, 4):
        return 'игры'
    return 'игр'


def ru_nich(n: int) -> str:
    if n == 1:
        return 'ничья'
    if n in (2, 3, 4):
        return 'ничьи'
    return 'ничьих'


def norm_name(name: str) -> str:
    t = (name or '').lower().replace('ё', 'е')
    t = re.sub(r'[\"«»]', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def _cell_text(raw: str) -> str:
    return ' '.join(html_lib.unescape(re.sub(r'<[^>]+>', ' ', raw)).split())


def _pts(a, b, suf) -> int:
    if a > b:
        return 2
    if a < b:
        return 1 if (suf or '') in OT_SUF else 0
    return 1


def result_code(a, b, suf) -> str:
    """Код исхода для точек формы: В/ВО/ВБ/П/ПО/ПБ/Н."""
    r = 'В' if a > b else ('П' if a < b else 'Н')
    if (suf or '') in OT_SUF and r != 'Н':
        r += 'О' if suf == 'ОТ' else 'Б'
    return r


def compute_table(games):
    """Таблица по списку сыгранных матчей одного турнира (уже отфильтрованных по дате)."""
    st = collections.defaultdict(lambda: dict(
        gp=0, w=0, d=0, l=0, gf=0, ga=0, pts=0, otl=0, name='', names=[]))
    for g in games:
        if g.get('a') is None or g.get('b') is None:
            continue
        for c, t, a, b in ((g['c1'], g['t1'], g['a'], g['b']), (g['c2'], g['t2'], g['b'], g['a'])):
            s = st[c]
            s['name'] = t
            
            if t not in s['names']: s['names'].append(t)
            s['gp'] += 1
            s['gf'] += a
            s['ga'] += b
            s['pts'] += _pts(a, b, g.get('suf'))
            if a > b:
                s['w'] += 1
            elif a < b:
                s['l'] += 1
                if (g.get('suf') or '') in OT_SUF:
                    s['otl'] += 1
            else:
                s['d'] += 1
    rows = []
    for c, s in st.items():
        s = dict(s)
        s['cohort'] = c
        s['gd'] = s['gf'] - s['ga']
        rows.append(s)
    rows.sort(key=lambda r: (-r['pts'], -r['w'], -r['gd'], -r['gf'], r['name']))
    for i, r in enumerate(rows, 1):
        r['place'] = i
        r['source'] = 'computed'
        r['stage'] = None
    return rows


def parse_official_html(html: str):
    """Список таблиц [{title, titles, rows}] в порядке страницы."""
    tables = []
    for m in _TABLE_RE.finditer(html):
        before = html[max(0, m.start() - 2000):m.start()]
        text = html_lib.unescape(re.sub(r'<script[\s\S]*?</script>', ' ', before, flags=re.I))
        text = re.sub(r'<[^>]+>', '\n', text)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip() and len(ln.strip()) < 80]
        titles = [ln for ln in lines if re.search(r'этап|место|групп|положен|финал|плей', ln, re.I)]
        title = titles[-1] if titles else (lines[-1] if lines else '')
        rows = []
        for tr in re.split(r'<tr[^>]*>', m.group(1))[1:]:
            cells = [_cell_text(c) for c in _CELL_RE.findall(tr)]
            if len(cells) < 9 or not cells[0].isdigit():
                continue
            games, wins, draws, losses, diff, _pen, points = cells[-7:]
            try:
                gf, ga = 0, 0
                if re.match(r'^-?\d+\s*-\s*-?\d+$', diff.replace(' ', '')):
                    a, b = re.split(r'\s*-\s*', diff)
                    gf, ga = int(a), int(b)
                rows.append(dict(
                    place=int(cells[0]), team=cells[1], name=cells[1],
                    gp=int(games), w=int(wins), d=int(draws), l=int(losses),
                    gf=gf, ga=ga, gd=gf - ga, pts=int(points),
                    source='official', stage=title,
                ))
            except ValueError:
                continue
        tables.append(dict(title=title, titles=titles, rows=rows))
    return tables


def current_stage_tables(tables):
    """Текущие таблицы турнирного положения, без уже сыгранного первого этапа."""
    current, historical = [], []
    mode = 'current'
    for tb in tables:
        blob = ' '.join(tb.get('titles') or [tb.get('title') or ''])
        if re.search(r'перв(ый|ого)\s+этап', blob, re.I):
            mode = 'historical'
        (current if mode == 'current' else historical).append(tb)
    return current or tables


def _find_in_rows(team: str, rows, cohort: str | None = None):
    keys = {norm_name(team)}
    if cohort and '|' in cohort:
        club, by = cohort.split('|', 1)
        keys.add(norm_name(f'{club} {by[-2:]}'))
        keys.add(norm_name(club))
    keys.add(norm_name(_AGE_TAIL.sub('', team)))
    for r in rows:
        names = [r.get('name') or r.get('team') or '']
        names += list(r.get('names') or [])
        if r.get('cohort') and '|' in r['cohort']:
            club, by = r['cohort'].split('|', 1)
            names.append(f'{club} {by[-2:]}')
            names.append(club)
        rkeys = {norm_name(n) for n in names if n}
        if keys & rkeys:
            return r
        # состав «… 2»: сравниваем без возрастного хвоста
        if any(norm_name(_AGE_TAIL.sub('', n)) in keys for n in names if n):
            return r
    return None


def official_html_for(tid: int, base: Path | None = None) -> str | None:
    base = base or Path(__file__).parent
    candidates = [
        base / 'announce_cache' / 'standings' / f'standings_{tid}.html',
        base / 'raw' / 'standings' / f'standings_{tid}.html',
        Path('/workspace/hockeyspb-preview/analytics-banners/raw/fhspb') / f'standings_{tid}.html',
        Path('/workspace/hockeyspb-preview/2011-december/raw') / f'standings_{tid}.html',
    ]
    for p in candidates:
        try:
            if p.exists() and p.stat().st_size > 150_000:
                return p.read_text(encoding='utf-8', errors='ignore')
        except OSError:
            continue
    return None


def standing_for(team, cohort, tid, before, games, official_tables=None):
    """Место команды на начало дня `before`. official, если страница без матчей >= before."""
    tid = int(tid)
    before = before if isinstance(before, dt.datetime) else dt.datetime.fromisoformat(str(before))
    tid_games = [g for g in games if int(g['tid']) == tid]
    later_scored = any(
        g.get('a') is not None and (
            g['dt'] if 'dt' in g else dt.datetime.fromisoformat(g['start'])
        ) >= before
        for g in tid_games
    )
    past = [g for g in tid_games if (
        g['dt'] if 'dt' in g else dt.datetime.fromisoformat(g['start'])
    ) < before and g.get('a') is not None]
    computed = compute_table(past)
    comp = _find_in_rows(team, computed, cohort)

    if official_tables and not later_scored:
        current = current_stage_tables(official_tables)
        for tb in current:
            off = _find_in_rows(team, tb['rows'], cohort)
            if off:
                row = dict(off)
                row['source'] = 'official'
                row['stage'] = tb.get('title') or off.get('stage')
                return row

    if comp:
        return dict(comp)
    return None


def last5_and_avg(team_cohort, tid, before, games):
    """Последние 5 исходов и средние шайбы за/против в текущем турнире до даты."""
    tid = int(tid)
    before = before if isinstance(before, dt.datetime) else dt.datetime.fromisoformat(str(before))
    past = []
    for g in games:
        if int(g['tid']) != tid or g.get('a') is None:
            continue
        start = g['dt'] if 'dt' in g else dt.datetime.fromisoformat(g['start'])
        if start >= before:
            continue
        if team_cohort not in (g['c1'], g['c2']):
            continue
        me = g['c1'] == team_cohort
        a, b = (g['a'], g['b']) if me else (g['b'], g['a'])
        past.append((start, a, b, g.get('suf') or ''))
    past.sort(key=lambda x: x[0])
    if not past:
        return None, None
    gp = len(past)
    gf = sum(x[1] for x in past)
    ga = sum(x[2] for x in past)
    form = [result_code(a, b, suf) for _, a, b, suf in past[-5:]]
    return form, (gf / gp, ga / gp)


def h2h_by_season(c1, c2, before, games):
    """По сезонам: (победы слева, победы справа, ничьи) на начало дня. Победа = осн./ОТ/буллиты."""
    before = before if isinstance(before, dt.datetime) else dt.datetime.fromisoformat(str(before))
    out = {}
    for sea, _lab in SEASON_LAB:
        w1 = w2 = d = 0
        for g in games:
            if g.get('season') != sea or g.get('a') is None:
                continue
            if {g['c1'], g['c2']} != {c1, c2}:
                continue
            start = g['dt'] if 'dt' in g else dt.datetime.fromisoformat(g['start'])
            if start >= before:
                continue
            a, b = (g['a'], g['b']) if g['c1'] == c1 else (g['b'], g['a'])
            if a > b:
                w1 += 1
            elif b > a:
                w2 += 1
            else:
                d += 1
        out[sea] = (w1, w2, d)
    return out


def format_h2h(h2h: dict, prefix: str = 'Личные встречи: ') -> str:
    parts = []
    for sea, lab in SEASON_LAB:
        w1, w2, d = h2h.get(sea, (0, 0, 0))
        if w1 == 0 and w2 == 0 and d == 0:
            parts.append(f'{lab} —')
        elif d:
            parts.append(f'{lab} {w1}–{w2} ({d} {ru_nich(d)})')
        else:
            parts.append(f'{lab} {w1}–{w2}')
    return prefix + ' · '.join(parts)


def format_stat(s: dict | None) -> str | None:
    if not s:
        return None
    parts = []
    if s.get('place'):
        parts.append(f"{s['place']} место")
    if s.get('gp') is not None:
        parts.append(f"{s['gp']} {ru_games(s['gp'])}")
    if s.get('pts') is not None and s.get('place') and s.get('gp'):
        parts.append(f"{s['pts']} очк.")
    return ' · '.join(parts) if parts else None


def format_avg(avg) -> str | None:
    if not avg:
        return None
    gf, ga = avg
    def fmt(x):
        return f'{x:.1f}'.replace('.', ',')
    return f'{fmt(gf)} / {fmt(ga)} ш.'
