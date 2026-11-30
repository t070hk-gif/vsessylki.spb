"""Вариант анонс-баннера дня: шапка турнира + пары дня с полосой оценки модели.
Стиль и размеры как results_banner.py (W=1280, S=2, PT Sans, цвета «табло»)."""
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
from results_banner import _font, _fit, _fit_font, _led, _led_width, W, S, BG, PANEL, EDGE, SCREEN, TEXT, MUTED, DIM, AMBER, AMBER_DIM, DAY_NAMES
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


def render(banner_path, rows, date_label, title, out_path, logo_fn=None):
    """rows: [{time, arena, team1, team2, pred: (H,D,A) в процентах или None, note,
               s1/s2: {place,gp,pts} или None, h2h: str или None,
               form1/form2: [коды] или None, avg1/avg2: (gf,ga) или None}]"""
    logo_fn = logo_fn or _default_logo
    width = W * S
    b = Image.open(banner_path).convert('RGB')
    header = b.resize((width, int(b.height * width / b.width)), Image.LANCZOS)
    rich = any(m.get('form1') or m.get('form2') or m.get('avg1') or m.get('avg2') for m in rows)
    top = 76 * S
    legend_h = (64 if rich else 40) * S
    rh = (260 if rich else 232) * S
    total_h = header.height + top + legend_h + len(rows) * (rh + 14 * S) + 64 * S
    img = Image.new('RGBA', (width, total_h), BG + (255,)); img.paste(header, (0, 0))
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
    # легенда полосы — один раз на баннер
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
    cx = width // 2; plate_w, plate_h = 300 * S, 92 * S
    for m in rows:
        d.rounded_rectangle([20 * S, y, width - 20 * S, y + rh], radius=16 * S, fill=PANEL, outline=EDGE, width=2 * S)
        mid = y + (66 if not rich else 62) * S
        px0, py0 = cx - plate_w // 2, mid - plate_h // 2
        lg = 52 * S
        lxx = px0 - 22 * S - lg
        rx = px0 + plate_w + 22 * S
        # время / LIVE / арена — строго левее колонки левого логотипа
        left0 = 44 * S
        meta_limit = lxx - 16 * S
        live = bool(m.get('live'))
        pw, _ = _live_pill_size(d) if live else (0, 0)
        reserve = (pw + 12 * S) if live else 0
        time_lab = m.get('time') or 'время не объявлено'
        tf, time_lab = _ellipsis(d, time_lab, 22, max(meta_limit - left0 - reserve - 8 * S, 40 * S), bold=True)
        d.text((left0, y + 18 * S), time_lab, font=tf, fill=AMBER)
        tx = left0 + d.textlength(time_lab, font=tf) + 12 * S
        if live and tx + pw <= meta_limit:
            _live_pill(d, tx, y + 22 * S, 'lm')
            tx += pw + 12 * S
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
        # имена чуть выше центра, чтобы под ними влезли место/игры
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
        # личные встречи — одна строка над полосой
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
                if wseg <= 0: continue
                d.rounded_rectangle([x, bt, x + max(wseg - (4 * S if k < 2 else 0), 6 * S), bt + bh], radius=7 * S, fill=col)
                fnt = _font(True, 19); lab = f"{p}%"
                if d.textlength(lab, font=fnt) < wseg - 8 * S:
                    d.text((x + wseg / 2, bt + bh / 2), lab, font=fnt, fill=INK, anchor='mm')
                x += wseg
        else:
            d.rounded_rectangle([bx0, bt, bx1, bt + bh], radius=7 * S, outline=EDGE, width=2 * S)
            d.text((cx, bt + bh / 2), m.get('note') or 'мало данных', font=_font(False, 18), fill=MUTED, anchor='mm')
        y += rh + 14 * S
    d.text((36 * S, total_h - 30 * S), DISC, font=_font(True, 18), fill=TEXT, anchor='lm')
    d.text((width - 36 * S, total_h - 30 * S), 'fhspb.ru  ·  spb.fhr.ru', font=_font(False, 18), fill=DIM, anchor='rm')
    img = img.convert('RGB').resize((W, total_h // S), Image.LANCZOS)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, 'PNG'); return out_path
