"""Трёхсезонная модель для анонс-баннера (K=70, регрессия 1/3, beta=0.5, k=10).
История: model_hist_games.json(.gz). Текущий сезон дополняется из кэша расписания.
Обучение строго на матчах с start < начала дня анонса (Europe/Moscow).
"""
from __future__ import annotations

import collections
import gzip
import json
import math
import re
import statistics as st
import itertools
import datetime as dt
from pathlib import Path

HERE = Path(__file__).resolve().parent
LN10 = math.log(10)
PARAMS = dict(K=70, reg=1/3, beta=0.5, k=10, home=0, lg_prior_n=10)
OT_SUF = {'ОТ', 'ПБ', 'Б'}
AGE_TAIL = re.compile(r'\s+(09|1[0-8])(?=(?:\s\d)?$)')


def E(a, b):
    return 1 / (1 + 10 ** ((b - a) / 400))


def mov(gd):
    return min(1 + 0.5 * math.log(gd), 1.75) if gd >= 1 else 1.0


def pois_vec(l, n=40):
    p = [math.exp(-l)]
    for k in range(1, n):
        p.append(p[-1] * l / k)
    return p


def three_way(l1, l2):
    p1, p2 = pois_vec(l1), pois_vec(l2)
    c2 = list(itertools.accumulate(p2))
    H = sum(p1[a] * c2[a - 1] for a in range(1, len(p1)))
    D = sum(p1[a] * p2[a] for a in range(len(p1)))
    A = max(0.0, 1 - H - D)
    s = H + D + A
    return H / s, D / s, A / s


def s_gd(g):
    if g['a'] == g['b']:
        return .5, 0
    return (1. if g['a'] > g['b'] else 0.), (1 if g.get('suf') in OT_SUF else abs(g['a'] - g['b']))


class ThreeSeason:
    def __init__(s, K=70, reg=1/3, beta=0.5, k=10, home=0, lg_prior_n=10, **_):
        s.K, s.reg, s.beta, s.k, s.home, s.lpn = K, reg, beta, k, home, lg_prior_n
        s.R = {}
        s.season = None
        s.H = collections.defaultdict(list)
        s.gf = collections.defaultdict(collections.Counter)
        s.ga = collections.defaultdict(collections.Counter)
        s.gp = collections.defaultdict(collections.Counter)
        s.prior = {}
        s.prior_default = {}

    def _season(s, g):
        if s.season is None or g['season'] > s.season:
            if s.season is not None:
                for c in s.R:
                    s.R[c] = 1500 + (1 - s.reg) * (s.R[c] - 1500)
                s.H.clear()
            s.season = g['season']

    def lg(s, g):
        t = g['tid']
        tot = sum(s.gp[t].values())
        gl = sum(s.gf[t].values())
        prior = s.prior_for(g)
        return (gl + prior * s.lpn) / (tot + s.lpn)

    def prior_for(s, g):
        return s.prior.get((g['comp'], g['by'], g['grp']),
                           s.prior.get((g['comp'], g['by']),
                                       s.prior_default.get(g['comp'], 3.5)))

    def form(s, c):
        h = s.H[c][-5:]
        return max(-20, min(20, 80 * st.mean(h))) if h else 0

    def predict(s, g):
        s._season(g)
        t = g['tid']
        c1, c2 = g['c1'], g['c2']
        r1 = s.R.get(c1, 1500) + s.form(c1) + s.home
        r2 = s.R.get(c2, 1500) + s.form(c2)
        pe = E(r1, r2)
        lg = s.lg(g)
        dlt = (r1 - r2) / 400 * LN10 / 2
        le1 = lg * math.exp(s.beta * dlt)
        le2 = lg * math.exp(-s.beta * dlt)
        gp = s.gp[t]
        n = min(gp[c1], gp[c2])
        w = n / (n + s.k)
        rate = lambda d, c: d[c] / gp[c] if gp[c] else lg
        lr1 = .8 * (rate(s.gf[t], c1) + rate(s.ga[t], c2)) / 2 + .2 * lg
        lr2 = .8 * (rate(s.gf[t], c2) + rate(s.ga[t], c1)) / 2 + .2 * lg
        l1 = w * lr1 + (1 - w) * le1
        l2 = w * lr2 + (1 - w) * le2
        H, D, A = three_way(max(l1, .05), max(l2, .05))
        return (H, D, A), H + D * pe

    def update(s, g):
        s._season(g)
        t = g['tid']
        c1, c2 = g['c1'], g['c2']
        r1, r2 = s.R.get(c1, 1500), s.R.get(c2, 1500)
        e = E(r1 + s.home, r2)
        sc, gd = s_gd(g)
        d = s.K * (mov(gd) if gd else 1) * (sc - e)
        s.R[c1] = r1 + d
        s.R[c2] = r2 - d
        s.H[c1].append(sc - e)
        s.H[c2].append(e - sc)
        for c, f, a in ((c1, g['a'], g['b']), (c2, g['b'], g['a'])):
            s.gf[t][c] += f
            s.ga[t][c] += a
            s.gp[t][c] += 1


def load_ids():
    return json.loads((HERE / 'tournament_ids.json').read_text(encoding='utf-8'))


def tid_meta(ids, tid):
    tid = int(tid)
    for season, cfg in ids.items():
        if season.startswith('_'):
            continue
        for comp in ('perv', 'cup_spb', 'fed_cup'):
            for by, v in cfg[comp].items():
                items = v.items() if isinstance(v, dict) else [('-', v)]
                for grp, t in items:
                    if int(t) == tid:
                        return dict(season=season, comp=comp, by=str(by), grp=grp, tid=tid)
    return None


def cohort_name(n, by):
    n = re.sub(r'\s+' + re.escape(str(by)[-2:]) + r'(?=(\s+\d)?$)', '', (n or '').strip(), count=1)
    return n.strip()


def cohort(n, by):
    return f"{cohort_name(n, by)}|{by}"


def _read_json_maybe_gz(path: Path):
    data = path.read_bytes()
    if path.suffix == '.gz' or data[:2] == b'\x1f\x8b':
        data = gzip.decompress(data)
    return json.loads(data.decode('utf-8'))


def load_hist():
    for name in ('model_hist_games.json.gz', 'model_hist_games.json'):
        p = HERE / name
        if p.exists():
            rows = _read_json_maybe_gz(p)
            break
    else:
        return []
    out = []
    for g in rows:
        if g.get('start') and 'dt' not in g:
            try:
                g = dict(g)
                g['dt'] = dt.datetime.fromisoformat(g['start'])
            except ValueError:
                continue
        out.append(g)
    return out


def set_priors_for_season(model, games, season):
    """Prior средней результативности = прошлый сезон той же когорты."""
    agg = collections.defaultdict(lambda: [0, 0])
    aggc = collections.defaultdict(lambda: [0, 0])
    seasons = sorted({g['season'] for g in games if g.get('season')})
    for g in games:
        if g.get('a') is None:
            continue
        agg[(g['season'], g['comp'], g['by'], g['grp'])][0] += g['a'] + g['b']
        agg[(g['season'], g['comp'], g['by'], g['grp'])][1] += 2
        aggc[(g['season'], g['comp'])][0] += g['a'] + g['b']
        aggc[(g['season'], g['comp'])][1] += 2
    model.prior.clear()
    model.prior_default.clear()
    if season in seasons:
        i = seasons.index(season)
        if i > 0:
            prev = seasons[i - 1]
            for (sea, comp, by, grp), (gl, n) in agg.items():
                if sea == prev and n:
                    model.prior[(comp, by, grp)] = gl / n
                    model.prior.setdefault((comp, by), gl / n)
            for (sea, comp), (gl, n) in aggc.items():
                if sea == prev and n:
                    model.prior_default[comp] = gl / n


def train_until(games, day):
    """Модель, обученная строго на матчах раньше начала дня `day` (datetime)."""
    scored = [g for g in games
              if g.get('a') is not None and g.get('suf') != 'ТР'
              and (g['dt'] if 'dt' in g else dt.datetime.fromisoformat(g['start'])) < day]
    scored.sort(key=lambda g: (g['dt'] if 'dt' in g else dt.datetime.fromisoformat(g['start']), str(g.get('id'))))
    for g in scored:
        if 'dt' not in g:
            g['dt'] = dt.datetime.fromisoformat(g['start'])
    m = ThreeSeason(**PARAMS)
    for g in scored:
        m.update(g)
    return m, scored


def lr100(p):
    """Largest remainder, сумма 100, ни одна доля не 0%."""
    raw = [x * 100 for x in p]
    fl = [int(x) for x in raw]
    rest = 100 - sum(fl)
    for i in sorted(range(3), key=lambda i: raw[i] - fl[i], reverse=True)[:rest]:
        fl[i] += 1
    while min(fl) == 0:
        fl[fl.index(0)] = 1
        fl[fl.index(max(fl))] -= 1
    return tuple(fl)
