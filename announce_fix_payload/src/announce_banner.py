"""Анонс-баннер дня (вариант 1) и смешанный день: у неначавшихся — аналитика,
у начавшихся — табло со счётом в стиле results_banner. Когда все игры начались,
hooks отдаёт штатный results/live, этот модуль не вызывается."""
import re, sys, types
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
try:
    import config  # noqa: F401  — настоящий config бота, если есть
except Exception:
    sys.modules.setdefault('config', types.SimpleNamespace(TG_BOT_TOKEN='DUMMY', TG_CHAT_ID=0))
import results_banner as rb
from results_banner import (_font, _fit, _fit_font, _led, _led_width, _wrap,
    split_score, SUFFIX_TEXT, RED, W, S, BG, PANEL, EDGE, SCREEN, TEXT, MUTED, DIM,
    AMBER, AMBER_DIM, DAY_NAMES)
import standings as ST
CYAN, GRAY, INK = (90, 190, 230), (110, 120, 140), (10, 12, 18)
GREEN = (80, 210, 120)  # как «победа» в точках формы прошлых баннеров
REDC = (235, 80, 80)
LIVE_RED, LIVE_FG = (220, 40, 50), (255, 255, 255)
FORM_DOT = {
    'В': GREEN, 'ВО': GREEN, 'ВБ': GREEN,
    'П': REDC, 'ПО': AMBER, 'ПБ': AMBER,
    'Н': GRAY,
}
DISC = 'Оценка модели, не прогноз и не ставка'


def _form_line_width(d, codes, avg_text, font):
    dot, gap = 16 * S, 7 * S
    lab = 'форма'
    tw = d.textlength(lab, font=font) + 10 * S
    if codes:
        tw += len(codes) * (dot + gap) - gap
    if avg_text:
        tw += 14 * S + d.textlength(avg_text, font=font)
    return tw


def _draw_form(d, codes, avg_text, x, y, align='l'):
    """Точки формы (слева направо: от старой к новой) и средние шайбы. align l/r — край строки."""
    font = _font(True, 15)
    dot, gap = 16 * S, 7 * S
    lab = 'форма'
    tw = _form_line_width(d, codes, avg_text, font)
    x0 = x - tw if align == 'r' else x
    d.text((x0, y + dot / 2), lab, font=font, fill=AMBER, anchor='lm')
    xx = x0 + d.textlength(lab, font=font) + 10 * S
    for code in (codes or []):
        col = FORM_DOT.get(code, GRAY)
        d.ellipse([xx, y, xx + dot, y + dot], fill=col)
        xx += dot + gap
    if avg_text:
        if codes:
            xx += 7 * S
        d.text((xx, y + dot / 2), avg_text, font=_font(False, 16), fill=MUTED, anchor='lm')


def _live_pill(d, x, y, anchor='lm'):
    """Красная плашка LIVE. Возвращает ширину, якорь lm/rm по вертикали середина."""
    lab = 'LIVE'
    f = _font(True, 16)
    tw = d.textlength(lab, font=f)
    pad_x, ph = 9 * S, 22 * S
    bw = tw + 2 * pad_x
    x0 = x - bw if anchor == 'rm' else x
    y0 = y - ph // 2
    d.rounded_rectangle([x0, y0, x0 + bw, y0 + ph], radius=6 * S, fill=LIVE_RED)
    d.text((x0 + bw / 2, y0 + ph / 2), lab, font=f, fill=LIVE_FG, anchor='mm')
    return bw

def _live_pill_size(d):
    lab = 'LIVE'
    f = _font(True, 16)
    tw = d.textlength(lab, font=f)
    pad_x, ph = 9 * S, 22 * S
    return tw + 2 * pad_x, ph


def _ellipsis(d, text, size, max_w, bold=False):
    """Шрифт + текст не шире max_w; при необходимости обрезает с «…»."""
    text = text or ''
    if max_w <= 0:
        return _font(bold, max(11, size)), ''
    f = _fit_font(d, text, size, max_w, bold)
    if d.textlength(text, font=f) <= max_w:
        return f, text
    ell = '…'
    if d.textlength(ell, font=f) > max_w:
        return f, ''
    t = text
    while t and d.textlength(t + ell, font=f) > max_w:
        t = t[:-1]
    return f, (t + ell if t else ell)


_LOGO_STEMS = {
    'СКА Серебряные Львы': ['ska_lvy_11', 'ska_lvy'],
    'СКА Петергоф': ['ska_petergof_14', 'ska_petergof'],
    'Динамо Питер': ['dinamo_piter_11', 'dinamo_piter'],
    'Невский': ['nevsky_11', 'nevsky'],
}


def _logo_dirs():
    dirs = [
        _HERE / 'logos',
        _HERE / 'logos_local',
        Path('/workspace/hockeyspb-preview/analytics-banners/logos'),
        Path('/workspace/hockeyspb-rebase/logos_local'),
    ]
    seen, out = set(), []
    for d in dirs:
        try:
            r = d.resolve()
        except Exception:
            continue
        if r in seen or not d.is_dir():
            continue
        seen.add(r)
        out.append(d)
    return out


def _default_logo(name, size):
    """Сначала карта бота, затем локальные файлы (Львы и др. без URL в карте)."""
    im = rb._logo(name, size)
    if im is not None:
        return im
    base = re.sub(r'\s*\d{2}(\s*-?\s*\d)?$', '', name or '').strip()
    stems = list(_LOGO_STEMS.get(base, []))
    slug = re.sub(r'[^0-9A-Za-zА-Яа-яЁё]+', '_', base).strip('_').lower()
    if slug:
        stems.append(slug)
    for d in _logo_dirs():
        for stem in stems:
            for ext in ('.png', '.webp', '.jpeg', '.jpg'):
                fp = d / (stem + ext)
                if not fp.is_file():
                    continue
                try:
                    im = Image.open(fp).convert('RGBA')
                    im.thumbnail((size, size), Image.LANCZOS)
                    return im
                except Exception:
                    continue
    return None



def _is_score_row(m):
    """Начавшийся матч: счёт в табло, без полосы аналитики."""
    return bool(m.get('started') or m.get('mode') == 'score')


def _score_extras(d, m, width):
    """Высота строки счёта и переносы авторов голов — как в results_banner."""
    plate_w = 300 * S
    cx = width // 2
    col_w = cx - plate_w // 2 - 60 * S
    gfont = _font(False, 19)
    g1 = _wrap(d, m.get('goals1') or [], gfont, col_w)
    g2 = _wrap(d, m.get('goals2') or [], gfont, col_w)
    if m.get('goalie1') or m.get('goalie2'):
        n = max(len(g1), len(g2))
        g1 += [''] * (n - len(g1))
        g2 += [''] * (n - len(g2))
        label_w = d.textlength('ВРАТАРЬ  ', font=_font(True, 15))
        k1 = _wrap(d, [x.strip() for x in (m.get('goalie1') or '').split(', ') if x.strip()], gfont, col_w - label_w)
        k2 = _wrap(d, [x.strip() for x in (m.get('goalie2') or '').split(', ') if x.strip()], gfont, col_w - label_w)
        k = max(len(k1), len(k2), 1)
        k1 += [''] * (k - len(k1))
        k2 += [''] * (k - len(k2))
        g1 += [('goalie', line, i == 0 and bool(m.get('goalie1'))) for i, line in enumerate(k1)]
        g2 += [('goalie', line, i == 0 and bool(m.get('goalie2'))) for i, line in enumerate(k2)]
    extra = max(len(g1), len(g2))
    room = extra * 28 + 24 if extra else (40 if m.get('penalty') else 0)
    return (144 + room) * S, g1, g2, col_w


def render(banner_path, rows, date_label, title, out_path, logo_fn=None):
    """rows: анонс (pred/s1/s2/h2h) или started=True (score/live/goals)."""
    logo_fn = logo_fn or _default_logo
    width = W * S
    b = Image.open(banner_path).convert('RGB')
    header = b.resize((width, int(b.height * width / b.width)), Image.LANCZOS)
    pending = [m for m in rows if not _is_score_row(m)]
    rich = any(m.get('form1') or m.get('form2') or m.get('avg1') or m.get('avg2') for m in pending)
    top = 76 * S
    legend_h = 0 if not pending else (64 if rich else 40) * S
    announce_rh = (260 if rich else 232) * S
    measure = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    row_plan = []
    for m in rows:
        if _is_score_row(m):
            rh, g1, g2, col_w = _score_extras(measure, m, width)
            row_plan.append((m, rh, g1, g2, col_w))
        else:
            row_plan.append((m, announce_rh, None, None, None))
    total_h = header.height + top + legend_h + sum(rh + 14 * S for _, rh, *_ in row_plan) + 64 * S
    img = Image.new('RGBA', (width, total_h), BG + (255,)); img.paste(header, (0, 0))
    glow = Image.new('RGBA', img.size, (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    lit = []
    d = ImageDraw.Draw(img)
    parts = (date_label or '').split()
    day = f"{DAY_NAMES.get(parts[0], parts[0])} {parts[-1][:5]}" if len(parts) >= 2 else date_label
    y = header.height
    left = f"МАТЧИ ДНЯ  ·  {day}"
    d.text((36 * S, y + top // 2), left, font=_font(True, 32), fill=AMBER, anchor='lm')
    hx = 36 * S + d.textlength(left, font=_font(True, 32)) + 20 * S
    if any(m.get('live') for m in rows):
        hx += _live_pill(d, hx, y + top // 2, 'lm') + 20 * S
    room = width - 36 * S - hx - 20 * S
    d.text((width - 36 * S, y + top // 2), title, font=_fit_font(d, title, 22, max(room, 40 * S)), fill=MUTED, anchor='rm')
    y += top
    if pending:
        lx = 36 * S; ly = y + 14 * S; f = _font(False, 17)
        d.text((lx, ly), 'Полоса — оценка модели на основное время:', font=f, fill=MUTED, anchor='lm'); lx += d.textlength('Полоса — оценка модели на основное время:', font=f) + 16 * S
        for col, lab in ((GREEN, 'победа команды слева'), (GRAY, 'ничья'), (CYAN, 'победа команды справа')):
            d.rounded_rectangle([lx, ly - 7 * S, lx + 22 * S, ly + 7 * S], radius=4 * S, fill=col); lx += 30 * S
            d.text((lx, ly), lab, font=f, fill=MUTED, anchor='lm'); lx += d.textlength(lab, font=f) + 22 * S
        if rich:
            ly2 = y + 38 * S
            d.text((36 * S, ly2), 'Точки — последние 5 игр турнира:', font=f, fill=MUTED, anchor='lm')
            lx = 36 * S + d.textlength('Точки — последние 5 игр турнира:', font=f) + 16 * S
            for col, lab in ((GREEN, 'победа'), (REDC, 'поражение'), (AMBER, 'поражение в ОТ/буллитах'), (GRAY, 'ничья')):
                d.ellipse([lx, ly2 - 7 * S, lx + 14 * S, ly2 + 7 * S], fill=col); lx += 22 * S
                d.text((lx, ly2), lab, font=f, fill=MUTED, anchor='lm'); lx += d.textlength(lab, font=f) + 18 * S
        y += legend_h
    cx = width // 2
    plate_w = 300 * S
    for m, rh, g1, g2, col_w in row_plan:
        if _is_score_row(m):
            y = _draw_score_row(img, d, gdraw, lit, m, y, rh, g1, g2, col_w, width, cx, plate_w, logo_fn)
        else:
            y = _draw_announce_row(img, d, m, y, rh, width, cx, plate_w, logo_fn, rich)
    if pending:
        d.text((36 * S, total_h - 30 * S), DISC, font=_font(True, 18), fill=TEXT, anchor='lm')
    d.text((width - 36 * S, total_h - 30 * S), 'fhspb.ru  ·  spb.fhr.ru', font=_font(False, 18), fill=DIM, anchor='rm')
    if lit:
        img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(10 * S)))
        d = ImageDraw.Draw(img)
        for text, sx, sy, cell, color in lit:
            _led(d, text, sx, sy, cell, color)
    img = img.convert('RGB').resize((W, total_h // S), Image.LANCZOS)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, 'PNG'); return out_path


def _draw_announce_row(img, d, m, y, rh, width, cx, plate_w, logo_fn, rich):
    d.rounded_rectangle([20 * S, y, width - 20 * S, y + rh], radius=16 * S, fill=PANEL, outline=EDGE, width=2 * S)
    mid = y + (66 if not rich else 62) * S
    plate_h = 92 * S
    px0, py0 = cx - plate_w // 2, mid - plate_h // 2
    lg = 52 * S
    lxx = px0 - 22 * S - lg
    rx = px0 + plate_w + 22 * S
    left0 = 44 * S
    meta_limit = lxx - 16 * S
    time_lab = m.get('time') or 'время не объявлено'
    tf, time_lab = _ellipsis(d, time_lab, 22, max(meta_limit - left0 - 8 * S, 40 * S), bold=True)
    d.text((left0, y + 18 * S), time_lab, font=tf, fill=AMBER)
    tx = left0 + d.textlength(time_lab, font=tf) + 12 * S
    if m.get('arena') and meta_limit - tx > 20 * S:
        af, atxt = _ellipsis(d, m['arena'], 18, meta_limit - tx, bold=False)
        if atxt:
            d.text((tx, y + 21 * S), atxt, font=af, fill=MUTED)
    d.rounded_rectangle([px0, py0, px0 + plate_w, py0 + plate_h], radius=10 * S, fill=SCREEN, outline=EDGE, width=2 * S)
    cell = 9 * S; text = '-:-'
    _led(d, text, cx - _led_width(text, cell) / 2, mid - 3.5 * cell, cell, AMBER_DIM)
    t1, t2 = rb._display(m['team1']).upper(), rb._display(m['team2']).upper()
    name_max = px0 - 22 * S - lg - 18 * S - 44 * S
    for lo, xx in ((logo_fn(m['team1'], lg), lxx), (logo_fn(m['team2'], lg), rx)):
        if lo:
            lo = lo.copy(); lo.thumbnail((lg, lg), Image.LANCZOS)
            img.alpha_composite(lo, (xx + (lg - lo.width) // 2, mid - lo.height // 2))
    name_y = mid - (10 * S if (m.get('s1') or m.get('s2') or rich) else 0)
    d.text((lxx - 18 * S, name_y), t1, font=_fit(d, t1, 30, name_max), fill=TEXT, anchor='rm')
    d.text((rx + lg + 18 * S, name_y), t2, font=_fit(d, t2, 30, name_max), fill=TEXT, anchor='lm')
    stat_y = name_y + 28 * S
    s1 = ST.format_stat(m.get('s1'))
    s2 = ST.format_stat(m.get('s2'))
    sf = _font(False, 17)
    if s1:
        d.text((lxx - 18 * S, stat_y), s1, font=_fit(d, s1, 17, name_max) if d.textlength(s1, font=sf) > name_max else sf, fill=MUTED, anchor='rm')
    if s2:
        d.text((rx + lg + 18 * S, stat_y), s2, font=_fit(d, s2, 17, name_max) if d.textlength(s2, font=sf) > name_max else sf, fill=MUTED, anchor='lm')
    if rich:
        form_y = stat_y + 26 * S
        _draw_form(d, m.get('form1'), ST.format_avg(m.get('avg1')), lxx - 18 * S, form_y, 'r')
        _draw_form(d, m.get('form2'), ST.format_avg(m.get('avg2')), rx + lg + 18 * S, form_y, 'l')
    h2h = m.get('h2h')
    bar_top = y + ((196 if rich else 168) * S)
    if h2h:
        hf = _font(False, 18)
        h2h_y = bar_top - 30 * S
        max_w = width - 88 * S
        if d.textlength(h2h, font=hf) > max_w:
            hf = _fit(d, h2h, 18, max_w)
        d.text((cx, h2h_y), h2h, font=hf, fill=(200, 208, 222), anchor='mm')
    bt = bar_top; bh = 34 * S; bx0, bx1 = 44 * S, width - 44 * S; tot = bx1 - bx0
    if m.get('pred'):
        x = bx0
        for k, (p, col) in enumerate(zip(m['pred'], (GREEN, GRAY, CYAN))):
            wseg = tot * p / 100
            if wseg <= 0:
                continue
            d.rounded_rectangle([x, bt, x + max(wseg - (4 * S if k < 2 else 0), 6 * S), bt + bh], radius=7 * S, fill=col)
            fnt = _font(True, 19); lab = f"{p}%"
            if d.textlength(lab, font=fnt) < wseg - 8 * S:
                d.text((x + wseg / 2, bt + bh / 2), lab, font=fnt, fill=INK, anchor='mm')
            x += wseg
    else:
        d.rounded_rectangle([bx0, bt, bx1, bt + bh], radius=7 * S, outline=EDGE, width=2 * S)
        d.text((cx, bt + bh / 2), m.get('note') or 'мало данных', font=_font(False, 18), fill=MUTED, anchor='mm')
    return y + rh + 14 * S



def _draw_score_row(img, d, gdraw, lit, m, y, rh, g1, g2, col_w, width, cx, plate_w, logo_fn):
    """Строка начавшегося матча — табло как в results_banner (счёт, LIVE, авторы)."""
    plate_h = 108 * S
    d.rounded_rectangle([20 * S, y, width - 20 * S, y + rh], radius=16 * S, fill=PANEL, outline=EDGE, width=2 * S)
    mid = y + 68 * S
    lg = 52 * S
    px0, py0 = cx - plate_w // 2, mid - plate_h // 2
    lxx = px0 - 22 * S - lg
    rx = px0 + plate_w + 22 * S
    left0 = 44 * S
    meta_limit = lxx - 16 * S
    time_lab = m.get('time') or ''
    if time_lab:
        tf, time_lab = _ellipsis(d, time_lab, 22, max(meta_limit - left0 - 8 * S, 40 * S), bold=True)
        d.text((left0, y + 22 * S), time_lab, font=tf, fill=AMBER)
        tx = left0 + d.textlength(time_lab, font=tf) + 12 * S
        if m.get('arena') and meta_limit - tx > 20 * S:
            af, atxt = _ellipsis(d, m['arena'], 18, meta_limit - tx, bold=False)
            if atxt:
                d.text((tx, y + 21 * S), atxt, font=af, fill=MUTED)
    d.rounded_rectangle([px0, py0, px0 + plate_w, py0 + plate_h], radius=10 * S, fill=SCREEN, outline=EDGE, width=2 * S)
    sc = split_score(m.get('score'))
    live = m.get('live')
    text = f"{sc[0]}:{sc[1]}" if sc else '-:-'
    under = (live and sc) or (sc and sc[2])
    cell = (9 if under else 11) * S
    sx = cx - _led_width(text, cell) / 2
    sy = py0 + 12 * S if under else mid - 3.5 * cell
    if live and sc:
        _led(gdraw, text, sx, sy, cell, (255, 40, 40, 170))
        lit.append((text, sx, sy, cell, RED))
        d.text((cx, py0 + plate_h - 14 * S), 'LIVE' if live is True else f'LIVE · {live}',
               font=_font(True, 15), fill=(255, 90, 90), anchor='mm')
    elif sc:
        _led(gdraw, text, sx, sy, cell, (255, 160, 0, 170))
        lit.append((text, sx, sy, cell, AMBER))
        if sc[2]:
            d.text((cx, py0 + plate_h - 14 * S), SUFFIX_TEXT.get(sc[2], sc[2]),
                   font=_font(True, 15), fill=AMBER, anchor='mm')
    else:
        lit.append((text, sx, sy, cell, AMBER_DIM))
    final = bool(sc) and not live
    win1 = bool(final and sc[0] > sc[1])
    win2 = bool(final and sc[1] > sc[0])
    t1, t2 = rb._display(m['team1']).upper(), rb._display(m['team2']).upper()
    name_max = px0 - 22 * S - lg - 18 * S - 44 * S
    for lo, xx in ((logo_fn(m['team1'], lg), lxx), (logo_fn(m['team2'], lg), rx)):
        if lo:
            lo = lo.copy(); lo.thumbnail((lg, lg), Image.LANCZOS)
            img.alpha_composite(lo, (xx + (lg - lo.width) // 2, mid - lo.height // 2))
    d.text((lxx - 18 * S, mid), t1, font=_fit(d, t1, 30, name_max),
           fill=TEXT if (win1 or not final) else MUTED, anchor='rm')
    d.text((rx + lg + 18 * S, mid), t2, font=_fit(d, t2, 30, name_max),
           fill=TEXT if (win2 or not final) else MUTED, anchor='lm')
    if m.get('penalty'):
        p1, p2 = m['penalty']
        d.text((cx, py0 + plate_h + 14 * S), f"ШТРАФ  {p1} : {p2}", font=_font(False, 17), fill=DIM, anchor='mt')
    gy = py0 + plate_h + 22 * S
    label_font = _font(True, 15)
    label_w = d.textlength('ВРАТАРЬ  ', font=label_font)
    for k, line in enumerate(g1 or []):
        yy = gy + k * 28 * S
        if isinstance(line, tuple):
            _, txt, first = line
            if txt:
                f = _fit_font(d, txt, 19, col_w - label_w, bold=False)
                tw = d.textlength(txt, font=f)
                if first:
                    d.text((px0 - 22 * S - tw - label_w, yy + 3 * S), 'ВРАТАРЬ  ', font=label_font, fill=AMBER)
                d.text((px0 - 22 * S - tw, yy), txt, font=f, fill=TEXT)
        elif line:
            d.text((px0 - 22 * S, yy), line, font=_fit_font(d, line, 19, col_w, bold=False), fill=MUTED, anchor='ra')
    for k, line in enumerate(g2 or []):
        yy = gy + k * 28 * S
        if isinstance(line, tuple):
            _, txt, first = line
            if txt:
                f = _fit_font(d, txt, 19, col_w - label_w, bold=False)
                if first:
                    d.text((rx, yy + 3 * S), 'ВРАТАРЬ  ', font=label_font, fill=AMBER)
                d.text((rx + label_w, yy), txt, font=f, fill=TEXT)
        elif line:
            d.text((rx, yy), line, font=_fit_font(d, line, 19, col_w, bold=False), fill=MUTED)
    return y + rh + 14 * S
