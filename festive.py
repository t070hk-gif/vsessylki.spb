#!/usr/bin/env python3
"""
Новогодняя тема: с 1 декабря по 10 января баннеры «наряжаются» —
гирлянда сверху и снег. Посты праздничных дней получают наряженный баннер
(и он же — шапка баннера с результатами); турнирные таблицы — по
сегодняшней дате. После 10 января всё снова обычное, а у праздничных
постов остаётся праздничный вид.

    python3 festive.py              — нарядить все баннеры в banners_ny/
    python3 festive.py --animate IN.png OUT.mp4

API совместим с прежним festive.py (animate, in_season, can_animate,
season_banner, falling_snow, garland_layer, overlay). START/END как на Mac.
"""
from __future__ import annotations

import math
import random
import re
from datetime import date, datetime
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

BASE = Path(__file__).parent
NY_DIR = BASE / "banners_ny"
# Как на Mac (пользователь поменял сам): сезон с 1 декабря, не с 15-го.
START, END = (12, 1), (1, 10)
# Поздравление — только в канун и в Новый год.
NY_ACCENT_DAYS = {(12, 31), (1, 1)}

BULBS = [
    (255, 62, 62),
    (64, 220, 110),
    (255, 205, 55),
    (70, 165, 255),
    (255, 115, 215),
    (255, 150, 50),
]
SNOWFLAKE = ["1001001", "0101010", "0011100", "1111111", "0011100", "0101010", "1001001"]

_FN_ISO = re.compile(r"(20\d{2})-(\d{2})-(\d{2})")
_FN_RU = re.compile(r"(\d{2})-(\d{2})-(20\d{2})")
_DATE_LABEL = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")

_FONT_CANDIDATES = [
    BASE / "fonts" / "PT_Sans-Web-Bold.ttf",
    BASE / "fonts" / "PT_Sans-Web-Regular.ttf",
    Path("/Users/ildarsakiranov/vk-bot/fonts/PT_Sans-Web-Bold.ttf"),
    Path("/Users/ildarsakiranov/vk-bot/fonts/PT_Sans-Web-Regular.ttf"),
    Path("/Library/Fonts/Arial Bold.ttf"),
    Path("/Library/Fonts/Arial.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
]

# Дата, которую только что разобрал date_of / season_banner / in_season(d).
# Нужна, потому что festive_anim_patch вызывает animate() без date_label.
_LAST_DATE = None


def _remember_date(d):
    global _LAST_DATE
    if d is not None:
        _LAST_DATE = d
    return d


def _safe_layer(fn, *args, **kwargs):
    """Слой украшения: любая ошибка — слой пропускаем, публикация не падает."""
    try:
        return fn(*args, **kwargs)
    except Exception:
        return None


def in_season(d=None):
    if d is not None:
        _remember_date(d)
    d = d or date.today()
    return (d.month, d.day) >= START or (d.month, d.day) <= END


def date_of(label):
    m = _DATE_LABEL.search(label or "")
    if not m:
        return None
    return _remember_date(date(int(m.group(3)), int(m.group(2)), int(m.group(1))))


def is_new_year_accent(d=None):
    """Ёлочная ветка и «С Новым годом» — только 31.12 и 01.01."""
    if d is None:
        return False
    return (d.month, d.day) in NY_ACCENT_DAYS

def _days_word(n):
    n100, n10 = n % 100, n % 10
    if 11 <= n100 <= 19:
        return "дней"
    if n10 == 1:
        return "день"
    if 2 <= n10 <= 4:
        return "дня"
    return "дней"


def countdown_label(d=None):
    """Текст отсчёта: 1–30.12 «ещё N дней», 31.12 — «сегодня Новый год!». Иначе None."""
    if d is None or d.month != 12:
        return None
    if d.day == 31:
        return "сегодня Новый год!"
    n = (date(d.year + 1, 1, 1) - d).days
    if n < 1:
        return "сегодня Новый год!"
    return f"ещё {n} {_days_word(n)}"


def countdown_parts(d=None):
    """Структура отсчёта: ('count', n, 'дней') | ('ny',) | None. Январь — без отсчёта."""
    if d is None or d.month != 12:
        return None
    if d.day == 31:
        return ("ny",)
    n = (date(d.year + 1, 1, 1) - d).days
    if n < 1:
        return ("ny",)
    return ("count", n, _days_word(n))


def _font(size, bold=True):
    ordered = list(_FONT_CANDIDATES)
    if not bold:
        ordered = [p for p in ordered if "Bold" not in p.name and "bold" not in p.name] + ordered
    for p in ordered:
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def _date_from_still(still, date_label=None):
    """Дата поста: явный label, иначе YYYY-MM-DD / DD-MM-YYYY в имени файла."""
    if date_label:
        d = date_of(date_label)
        if d:
            return d
    name = ""
    if isinstance(date_label, str) and date_label:
        name = date_label
    fn = getattr(still, "filename", None) or name
    if not fn:
        return _LAST_DATE
    s = str(fn)
    m = _FN_ISO.search(s)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _FN_RU.search(s)
    if m:
        return _remember_date(date(int(m.group(3)), int(m.group(2)), int(m.group(1))))
    d = date_of(s)
    if d:
        return d
    return _LAST_DATE


def _dots(d, pattern, x, y, cell, color, dot=0.8):
    for r, row in enumerate(pattern):
        for c, bit in enumerate(row):
            if bit == "1":
                d.ellipse(
                    [x + c * cell, y + r * cell, x + c * cell + cell * dot, y + r * cell + cell * dot],
                    fill=color,
                )


# ---------------------------------------------------------------------------
# Layout helpers: снег не должен садиться на карточки, проценты и счёт
# ---------------------------------------------------------------------------

def _row_panel_frac(px, y, w):
    """Доля пикселей ряда, похожих на заливку широкой карточки (не фон, не шапка)."""
    panel = dark = n = 0
    for x in range(16, w - 16, 8):
        r, g, b = px.getpixel((x, y))
        luma = 0.3 * r + 0.59 * g + 0.11 * b
        mx = r if r >= g else g
        mx = mx if mx >= b else b
        mn = r if r <= g else g
        mn = mn if mn <= b else b
        n += 1
        if luma < 14:
            dark += 1
        elif 14 <= luma <= 38 and (mx - mn) < 28:
            panel += 1
    return (panel / n if n else 0.0), (dark / n if n else 0.0)


def _card_top(img):
    """Верх первой широкой карточки матча: почти на всю ширину, ровная тёмно-синяя заливка,
    после тёмного зазора под шапкой (сама шапка уже, справа логотип — её не берём)."""
    w, h = img.size
    px = img.convert("RGB")
    y0 = max(40, int(h * 0.20))
    y1 = min(h - 8, int(h * 0.72))
    seen_gap = False
    for y in range(y0, y1, 2):
        panel, dark = _row_panel_frac(px, y, w)
        if dark >= 0.85 and panel < 0.12:
            seen_gap = True
            continue
        if seen_gap and panel >= 0.88:
            return y
    return int(260 * w / 1200)


def _protect_and_fade(img, snow_h):
    """Маски L: protect (255 = нельзя снежить) и fade (255 = снег виден).

    Защищаем текст, логотипы, LED-цифры, цветные полосы: высокий локальный
    контраст, яркость или насыщенность. Закрываем дырки внутри цифр «2011»,
    чтобы снежинка не садилась в «0» и между точками. Fade гасит снег к карточке.
    """
    w, h = img.size
    snow_h = max(8, min(h, int(snow_h)))
    rgb = img.convert("RGB")
    g = rgb.convert("L")
    residual = ImageChops.difference(g, g.filter(ImageFilter.GaussianBlur(3)))
    edges = residual.point(lambda p: 255 if p > 14 else 0)

    color = _bright_color_mask(rgb, snow_h)
    led = _led_block_mask(rgb, snow_h)
    protect = ImageChops.lighter(ImageChops.lighter(edges, color), led)
    # Поле вокруг глифов (дыры внутри «0»/«2011» уже закрыты _led_block_mask).
    protect = protect.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(3))
    protect = protect.filter(ImageFilter.GaussianBlur(1.0))

    fade = Image.new("L", (1, h), 0)
    fp = fade.load()
    fade_start = int(snow_h * 0.72)
    fade_end = snow_h
    for y in range(h):
        if y >= fade_end:
            fp[0, y] = 0
        elif y <= fade_start:
            fp[0, y] = 255
        else:
            tt = (y - fade_start) / max(1, fade_end - fade_start)
            tt = tt * tt * (3 - 2 * tt)
            fp[0, y] = int(255 * (1 - tt))
    fade = fade.resize((w, h), Image.BILINEAR)
    allow = ImageChops.multiply(ImageOps.invert(protect), fade)
    return protect, fade, allow


def _bright_color_mask(rgb, snow_h):
    """Яркие и цветные пиксели (цифры, бейджи, полосы, логотипы) — маска L."""
    w, h = rgb.size
    try:
        import numpy as np
        arr = np.asarray(rgb)
        mx = arr.max(axis=2)
        mn = arr.min(axis=2)
        mask = ((mx > 88) | ((mx - mn) > 48)).astype("uint8") * 255
        if snow_h + 8 < h:
            mask[snow_h + 8 :, :] = 0
        return Image.fromarray(mask, "L")
    except Exception:
        rpx = Image.new("L", (w, h), 0)
        px, rp = rgb.load(), rpx.load()
        for y in range(0, min(h, snow_h + 8)):
            for x in range(0, w):
                r, gv, b = px[x, y]
                mx = r if r >= gv else gv
                if b > mx:
                    mx = b
                mn = r if r <= gv else gv
                if b < mn:
                    mn = b
                if mx > 88 or (mx - mn) > 48:
                    rp[x, y] = 255
        return rpx.filter(ImageFilter.MaxFilter(3))



def _led_block_mask(rgb, snow_h):
    """Прямоугольники LED-цифр (год, группа) целиком, включая просветы между точками."""
    w, h = rgb.size
    empty = Image.new("L", (w, h), 0)
    try:
        import numpy as np
    except Exception:
        return empty
    arr = np.asarray(rgb)
    r, g, bch = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    mx = np.maximum(np.maximum(r, g), bch)
    mn = np.minimum(np.minimum(r, g), bch)
    led = (mx > 140) & ((mx - mn) > 60)
    led[min(h, int(snow_h) + 8):, :] = False
    # Горизонтальные просветы до 110 px — между цифрами «2 0 1 1».
    rows = np.where(led.any(axis=1))[0]
    for y in rows:
        xs = np.where(led[y])[0]
        if xs.size < 2:
            continue
        for i, gap in enumerate(np.diff(xs)):
            if 1 < gap <= 110:
                led[y, xs[i]:xs[i + 1]] = True
    # Вертикальные просветы до 28 px — между рядами точек одной цифры.
    cols = np.where(led.any(axis=0))[0]
    for x in cols:
        ys = np.where(led[:, x])[0]
        if ys.size < 2:
            continue
        for i, gap in enumerate(np.diff(ys)):
            if 1 < gap <= 28:
                led[ys[i]:ys[i + 1], x] = True
    # Поле 6 px вокруг (сдвиги, без scipy).
    acc = led
    ker = 6
    for dy in (-ker, 0, ker):
        for dx in (-ker, 0, ker):
            if dy == 0 and dx == 0:
                continue
            sh = np.zeros_like(led)
            y0, y1 = max(0, dy), min(h, h + dy)
            x0, x1 = max(0, dx), min(w, w + dx)
            sh[y0:y1, x0:x1] = led[y0 - dy:y1 - dy, x0 - dx:x1 - dx]
            acc = acc | sh
    return Image.fromarray(acc.astype("uint8") * 255, "L")


def _apply_allow(snow, allow):
    if snow.size != allow.size:
        allow = allow.crop((0, 0, snow.size[0], snow.size[1]))
    r, g, b, a = snow.split()
    return Image.merge("RGBA", (r, g, b, ImageChops.multiply(a, allow)))


# ---------------------------------------------------------------------------
# Гирлянда
# ---------------------------------------------------------------------------

def bulb_level(i, frame=None, frames=24):
    """Яркость лампочки i в кадре frame (0..1); frame=None — почти все горят."""
    if frame is None:
        return 0.88
    frames = max(1, int(frames))
    breath = 0.38 + 0.62 * (0.5 + 0.5 * math.sin(2 * math.pi * frame / frames + i * 1.7))
    # Короткое вспыхивание: период кратен длине ролика — петля без шва.
    if frames % 3 == 0:
        period = frames // 3
    elif frames % 2 == 0:
        period = frames // 2
    else:
        period = frames
    sp = math.sin(2 * math.pi * frame / period + i * 2.41)
    sparkle = max(0.0, sp) ** 12
    return min(1.0, breath * 0.82 + sparkle * 0.65)


def _wire_points(w, k, S, amp=None):
    base_y, amp = 8 * k, (5.8 * k if amp is None else amp)
    return [(x * S, (base_y + amp * math.sin(x / (58.0 * k)) + 1.2 * k * math.sin(x / (23.0 * k))) * S)
            for x in range(0, w + 1, 4)]


def _bulb_sprite(col, lv, k, S, sparkle=False):
    """Одна лампочка с бликом и цветным ореолом (уже в масштабе S)."""
    # Размер холста с запасом под glow.
    pad = int(22 * k * S)
    spr = Image.new("RGBA", (pad * 2, pad * 2), (0, 0, 0, 0))
    gd = ImageDraw.Draw(spr)
    cx, cy = pad, int(pad * 0.72)
    glow_r = (11.5 + 3.5 * lv) * k * S
    if sparkle:
        glow_r *= 1.15
    ga = int(90 + 150 * lv)
    glow_col = tuple(min(255, int(c + (255 - c) * 0.15 * lv)) for c in col) + (ga,)
    gd.ellipse([cx - glow_r, cy - glow_r * 0.85, cx + glow_r, cy + glow_r * 1.05], fill=glow_col)
    spr = spr.filter(ImageFilter.GaussianBlur(max(1.2, 3.2 * k * S * (0.7 + 0.3 * lv))))
    gd = ImageDraw.Draw(spr)
    # Цоколь
    cap_w, cap_h = 2.2 * k * S, 2.4 * k * S
    gd.rectangle([cx - cap_w, cy - 6.2 * k * S, cx + cap_w, cy - 3.4 * k * S], fill=(70, 78, 88, 255))
    # Тело лампочки
    lit = tuple(int(28 + (v - 28) * (0.22 + 0.78 * lv)) for v in col)
    rx, ry = 5.1 * k * S, 6.6 * k * S
    gd.ellipse([cx - rx, cy - ry + 1 * k * S, cx + rx, cy + ry], fill=lit + (255,))
    # Нижний блик цвета
    shine = tuple(min(255, int(c * 0.55 + 90)) for c in lit) + (int(80 + 80 * lv),)
    gd.ellipse([cx - rx * 0.55, cy + ry * 0.05, cx + rx * 0.55, cy + ry * 0.75], fill=shine)
    # Белый блик
    hx, hy = cx - 1.6 * k * S, cy - 1.8 * k * S
    hr = 1.7 * k * S * (0.8 + 0.5 * lv)
    gd.ellipse([hx - hr, hy - hr * 0.7, hx + hr * 0.7, hy + hr * 0.55], fill=(255, 255, 245, int(160 + 80 * lv)))
    if sparkle and lv > 0.85:
        # Короткий крестик вспышки
        a = int(180 * (lv - 0.85) / 0.15)
        L = 5.5 * k * S
        gd.line([(cx - L, cy), (cx + L, cy)], fill=(255, 255, 240, a), width=max(1, int(0.9 * k * S)))
        gd.line([(cx, cy - L), (cx, cy + L)], fill=(255, 255, 240, a), width=max(1, int(0.9 * k * S)))
    return spr, pad


_SPRITE_CACHE = {}


def _get_bulb_sprite(col, qlv, k, S, sparkle):
    key = (col, qlv, round(k, 3), S, sparkle)
    spr = _SPRITE_CACHE.get(key)
    if spr is None:
        lv = qlv / 20.0
        spr = _bulb_sprite(col, lv, k, S, sparkle)
        if len(_SPRITE_CACHE) > 400:
            _SPRITE_CACHE.clear()
        _SPRITE_CACHE[key] = spr
    return spr


def garland_layer(w, h, k=1.0, frame=None, frames=24, S=2):
    """Гирлянда во всю ширину w (k — масштаб относительно баннера 1200 px)."""
    k = max(0.4, k)
    glow = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    wire = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    wd = ImageDraw.Draw(wire)
    pts = _wire_points(w, k, S)
    # Мягкая тень провода, сам провод чуть теплее прежнего.
    wd.line(pts, fill=(20, 22, 28, 180), width=max(2, int(3.2 * k)) * S)
    # чуть смещённая копия для толщины тени
    pts_hi = [(x, y - max(1, int(0.6 * S))) for x, y in pts]
    wd.line(pts_hi, fill=(90, 78, 70, 255), width=max(2, int(2.1 * k)) * S)
    wd.line(pts, fill=(52, 46, 44, 255), width=max(2, int(2.0 * k)) * S)
    step = int(38 * k)
    bulbs = []
    for i, x in enumerate(range(int(16 * k), w, step)):
        y = pts[min(len(pts) - 1, int(x / 4))][1]  # already * S
        col = BULBS[i % len(BULBS)]
        lv = bulb_level(i, frame, frames)
        sparkle = lv >= 0.92
        qlv = int(round(lv * 20))
        spr, pad = _get_bulb_sprite(col, qlv, k, S, sparkle)
        bulbs.append((int(x * S) - pad, int(y - 3.2 * k * S) - int(pad * 0.15), spr))
    # Сначала все ореолы (уже внутри спрайта), потом провод поверх цоколей? Провод
    # уже нарисован; лампочки висят чуть ниже. Композитим лампы на glow, блюр
    # не нужен повторно — он в спрайте.
    for x, y, spr in bulbs:
        glow.alpha_composite(spr, (x, y))
    out = Image.alpha_composite(glow, wire)
    if h * S != out.size[1] or w * S != out.size[0]:
        out = out.crop((0, 0, w * S, h * S))
    # Гирлянда должна целиком поместиться в top_h: обрезаем осторожно.
    return out.resize((w, h), Image.LANCZOS)


# ---------------------------------------------------------------------------
# Снег: три слоя глубины, целые обороты — бесшовная петля
# ---------------------------------------------------------------------------

def _flake_params(w, h, seed, count, scale, layers=True):
    rnd = random.Random(seed)
    flakes = []
    if not layers:
        n = count or int(w * h / 1400)
        for _ in range(n):
            flakes.append(_one_flake(rnd, w, h, scale, layer=1))
        return flakes
    n_far = count or max(18, int(w * h / 2100))
    n_mid = max(12, int(w * h / 2800))
    n_near = max(6, int(w * h / 9000))
    for _ in range(n_far):
        flakes.append(_one_flake(rnd, w, h, scale, layer=0))
    for _ in range(n_mid):
        flakes.append(_one_flake(rnd, w, h, scale, layer=1))
    for _ in range(n_near):
        flakes.append(_one_flake(rnd, w, h, scale, layer=2))
    return flakes


def _one_flake(rnd, w, h, scale, layer):
    # layer 0 far (медленно, мелко), 1 mid, 2 near (крупнее, быстрее)
    if layer == 0:
        laps, size, alpha = 1, rnd.uniform(1.1, 2.2) * scale, rnd.randrange(50, 110)
        shape = "dot"
    elif layer == 1:
        laps, size, alpha = 2, rnd.uniform(2.2, 3.8) * scale, rnd.randrange(90, 180)
        shape = "dot"
    else:
        laps, size, alpha = 3, rnd.uniform(3.8, 6.4) * scale, rnd.randrange(150, 230)
        shape = rnd.choice(("dot", "dot", "crystal", "star"))
    return {
        "x0": rnd.uniform(-4, w + 4),
        "y0": rnd.uniform(0, h),
        "laps": laps,
        "size": size,
        "alpha": alpha,
        "sway": rnd.uniform(2.0, 8.0) * scale * (0.6 + 0.3 * layer),
        "phase": rnd.uniform(0, 2 * math.pi),
        "phase2": rnd.uniform(0, 2 * math.pi),
        "layer": layer,
        "shape": shape,
    }


def _draw_flakes(layer_img, flakes, w, h, frame, frames, only_layer=None):
    d = ImageDraw.Draw(layer_img)
    S = 2 if layer_img.size[0] >= w * 2 - 2 else 1
    t = frame / max(1, frames)
    for fl in flakes:
        if only_layer is not None and fl["layer"] != only_layer:
            continue
        laps = fl["laps"]
        y = (fl["y0"] + laps * h * t) % h
        x = (
            fl["x0"]
            + fl["sway"] * math.sin(2 * math.pi * t * laps + fl["phase"])
            + 0.28 * fl["sway"] * math.sin(4 * math.pi * t * laps + fl["phase2"])
        )
        # лёгкий горизонтальный wrap
        if x < -8:
            x += w + 16
        elif x > w + 8:
            x -= w + 16
        size, a = fl["size"], fl["alpha"]
        col = (236, 244, 255, a)
        sx, sy = x * S, y * S
        ss = size * S
        if fl["shape"] == "crystal":
            cell = max(1.0, size * 0.45 * S)
            _dots(d, SNOWFLAKE, sx - 3 * cell, sy - 3 * cell, cell, col, dot=0.75)
        elif fl["shape"] == "star":
            L = ss * 1.1
            d.line([(sx - L, sy), (sx + L, sy)], fill=col, width=max(1, int(S)))
            d.line([(sx, sy - L), (sx, sy + L)], fill=col, width=max(1, int(S)))
            d.ellipse([sx - ss * 0.35, sy - ss * 0.35, sx + ss * 0.35, sy + ss * 0.35], fill=col)
        else:
            d.ellipse([sx, sy, sx + ss, sy + ss], fill=col)


def falling_snow(w, h, frame, frames=48, seed=11, count=None, scale=1.0):
    """Падающий снег: каждая снежинка за круг пролетает целое число высот — ролик зациклен без рывка."""
    S = 2
    flakes = _flake_params(w, h, seed, count, scale, layers=True)
    layer = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    # Дальний слой чуть размыт — параллакс/глубина.
    far = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    _draw_flakes(far, flakes, w, h, frame, frames, only_layer=0)
    far = far.filter(ImageFilter.GaussianBlur(max(0.6, 0.7 * S * scale)))
    layer = Image.alpha_composite(layer, far)
    _draw_flakes(layer, flakes, w, h, frame, frames, only_layer=1)
    _draw_flakes(layer, flakes, w, h, frame, frames, only_layer=2)
    return layer.resize((w, h), Image.LANCZOS)


def snow_layer(w, h, seed=7, allow=None):
    """Статичный снег для season_banner (без анимации)."""
    S = 2
    rnd = random.Random(seed)
    snow = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(snow)
    for _ in range(int(w * h / 1100)):
        x, y = rnd.randrange(w * S), rnd.randrange(h * S)
        r = rnd.choice((2, 3, 3, 4, 5)) * S // 2
        sd.ellipse([x, y, x + r, y + r], fill=(225, 238, 255, rnd.randrange(40, 130)))
    # Декоративные снежинки — только в верхней трети, не на карточках.
    for fx, fy, cell in ((0.22, 0.10, 2), (0.63, 0.16, 3), (0.91, 0.11, 2)):
        _dots(sd, SNOWFLAKE, int(fx * w * S), int(fy * h * S), cell * S, (215, 232, 255, 150))
    out = snow.resize((w, h), Image.LANCZOS)
    if allow is not None:
        out = _apply_allow(out, allow)
    return out


# ---------------------------------------------------------------------------
# Иней, искры, новогодний акцент
# ---------------------------------------------------------------------------

def _frost_layer(w, h, k=1.0):
    """Лёгкий иней вдоль верхнего края, под гирляндой."""
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    band = max(18, int(36 * k))
    grad = Image.new("L", (1, h), 0)
    gp = grad.load()
    for y in range(min(h, band)):
        t = 1 - y / band
        t = t * t
        gp[0, y] = int(42 * t)
    alpha = grad.resize((w, h), Image.BILINEAR)
    frost = Image.new("RGBA", (w, h), (210, 226, 245, 255))
    frost.putalpha(alpha)
    return frost


def _sparkle_params(w, snow_h, seed=19, n=9):
    rnd = random.Random(seed)
    items = []
    for i in range(n):
        items.append({
            "x": rnd.uniform(20, w - 20),
            "y": rnd.uniform(16, max(24, snow_h * 0.55)),
            "phase": rnd.uniform(0, 2 * math.pi),
            "size": rnd.uniform(2.4, 4.6),
            "period_div": 2 if i % 2 == 0 else 1,  # 1 или 2 вспышки за круг
        })
    return items


def _sparkle_layer(w, h, frame, frames, items, allow=None):
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if frame is None or frames <= 0:
        return layer
    d = ImageDraw.Draw(layer)
    t = frame / frames
    for it in items:
        # Целое число вспышек за петлю.
        waves = it["period_div"]
        v = max(0.0, math.sin(2 * math.pi * waves * t + it["phase"])) ** 10
        if v < 0.08:
            continue
        a = int(220 * v)
        x, y, s = it["x"], it["y"], it["size"] * (0.7 + 0.5 * v)
        col = (255, 252, 240, a)
        d.line([(x - s * 1.5, y), (x + s * 1.5, y)], fill=col, width=1)
        d.line([(x, y - s * 1.5), (x, y + s * 1.5)], fill=col, width=1)
        if v > 0.4:
            d.line([(x - s, y - s), (x + s, y + s)], fill=(255, 252, 240, int(a * 0.6)), width=1)
            d.line([(x - s, y + s), (x + s, y - s)], fill=(255, 252, 240, int(a * 0.6)), width=1)
        d.ellipse([x - 1.1, y - 1.1, x + 1.1, y + 1.1], fill=(255, 255, 250, a))
    if allow is not None:
        layer = _apply_allow(layer, allow)
    return layer


def _fir_sprig(k=1.0):
    """Еловая ветка с игрушками — висит с гирлянды."""
    W, H = int(92 * k), int(118 * k)
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # слегка наклонённый ствол
    x0, y0 = W * 0.42, 2 * k
    x1, y1 = W * 0.58, H - 6 * k
    d.line([(x0, y0), (x1, y1)], fill=(92, 64, 40, 240), width=max(2, int(2.6 * k)))
    # ярусы игл — «ветка», не ёлка-конус
    greens = [(34, 96, 48, 235), (40, 112, 54, 235), (30, 88, 44, 235), (44, 118, 58, 235)]
    n_tiers = 7
    for i in range(n_tiers):
        t = i / (n_tiers - 1)
        cx = x0 + (x1 - x0) * (0.12 + 0.8 * t)
        cy = y0 + (y1 - y0) * (0.12 + 0.8 * t)
        half = (22 - 10 * t) * k
        col = greens[i % len(greens)]
        # пары лап влево/вправо, чуть вниз
        for sign in (-1, 1):
            dx = sign * half * (1.05 if i % 2 else 0.9)
            dy = (10 + 3 * t) * k
            d.polygon(
                [
                    (cx, cy),
                    (cx + dx, cy + dy),
                    (cx + dx * 0.2, cy + 3 * k),
                ],
                fill=col,
            )
            # чуть светлее вторая игла
            col2 = (min(255, col[0] + 16), min(255, col[1] + 18), min(255, col[2] + 12), 220)
            d.polygon(
                [
                    (cx, cy + 2 * k),
                    (cx + dx * 0.72, cy + dy * 0.7),
                    (cx + dx * 0.1, cy + 5 * k),
                ],
                fill=col2,
            )
    baubles = [
        (0.30, 0.38, (200, 45, 50)),
        (0.72, 0.48, (220, 185, 55)),
        (0.28, 0.62, (55, 115, 205)),
        (0.70, 0.70, (210, 60, 70)),
        (0.40, 0.82, (230, 200, 70)),
    ]
    for fx, fy, col in baubles:
        bx, by, r = W * fx, H * fy, 3.6 * k
        d.ellipse([bx - r, by - r, bx + r, by + r], fill=col + (245,))
        d.ellipse([bx - r * 0.45, by - r * 0.6, bx, by - r * 0.05], fill=(255, 255, 230, 170))
    # золотая звезда у основания (верх ветки, у гирлянды)
    sx, sy, L = x0, y0 + 3 * k, 6.0 * k
    gold = (255, 214, 85, 250)
    for ang in range(0, 180, 45):
        rad = math.radians(ang)
        d.line(
            [(sx - L * math.cos(rad), sy - L * math.sin(rad)),
             (sx + L * math.cos(rad), sy + L * math.sin(rad))],
            fill=gold, width=max(1, int(1.5 * k)),
        )
    return im


def _accent_layer(w, h, k=1.0, d=None, skip_greeting=False):
    if not is_new_year_accent(d):
        return None
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sprig = _fir_sprig(k)
    # Пустой правый край шапки (справа от «ГРУППА A»), не на логотип.
    x = int(w * 0.635)
    y = int(6 * k)
    if x + sprig.size[0] > int(w * 0.80):
        x = int(w * 0.80) - sprig.size[0]
    layer.alpha_composite(sprig, (x, y))
    if skip_greeting:
        return layer
    font = _font(max(12, int(15 * k)))
    # Две короткие строки — умещаются в зазор, не лезут на логотип.
    lines = ["С Новым", "годом"]
    td = ImageDraw.Draw(layer)
    tx = x + int(4 * k)
    ty = y + sprig.size[1] - int(8 * k)
    # если текст вылезает из шапки — поднимаем вправо от ветки
    try:
        lh = font.getbbox("году")[3] - font.getbbox("году")[1] + 2
    except Exception:
        lh = int(18 * k)
    if ty + 2 * lh > int(h * 0.34):
        ty = y + int(36 * k)
        tx = x + sprig.size[0] - int(4 * k)
    for i, line in enumerate(lines):
        px, py = tx, ty + i * lh
        td.text((px + 1, py + 1), line, font=font, fill=(16, 12, 6, 200))
        td.text((px, py), line, font=font, fill=(255, 216, 120, 245))
    return layer


# ---------------------------------------------------------------------------
# Макеты: отсчёт в окне табло, зимняя шапка
# ---------------------------------------------------------------------------

def _header_frame_bbox(img):
    """Рамка LED-табло в шапке (скруглённый прямоугольник вокруг года)."""
    w, h = img.size
    rgb = img.convert("RGB")
    try:
        import numpy as np
        arr = np.asarray(rgb)
        diff = np.abs(arr.astype("int16") - np.array([56, 64, 83], dtype="int16")).sum(axis=2)
        stroke = diff < 30
        # Размер шапки зависит от ширины, высота списка матчей произвольна.
        y_lim = min(h, int(w * .29))
        # верхняя длинная горизонталь
        top = None
        x0 = x1 = None
        xmax = int(w * 0.85)
        for y in range(8, min(80, h)):
            xs = np.where(stroke[y, :xmax])[0]
            if xs.size > w * 0.4:
                top = y
                x0, x1 = int(xs[0]), int(xs[-1])
                break
        if top is None:
            return None
        # Первое замыкание контура под годом. Не захватывать строки матчей.
        bottom = None
        for y in range(top + max(20, int(.08*w)), y_lim):
            if stroke[y, x0:x1].mean() > .85:
                bottom = y
                break
        if bottom is None:
            return None
        # Углы скруглены: боковые границы измеряем на прямых участках.
        sides = stroke[top + (bottom-top)//4:bottom - (bottom-top)//4, :xmax]
        cols = np.flatnonzero(sides.mean(axis=0) > .85)
        pad = max(6, int(w*.035))
        left = cols[(cols <= x0) & (cols >= x0-pad)]
        right = cols[(cols >= x1) & (cols <= x1+pad)]
        if not left.size or not right.size:
            return None
        return (int(left[0]), top, int(right[-1]), bottom)
    except Exception:
        pass
    # PIL-запасной путь
    def is_stroke(p):
        return abs(p[0] - 56) + abs(p[1] - 64) + abs(p[2] - 83) < 30
    top = x0 = x1 = None
    xmax = int(w * 0.85)
    for y in range(8, min(80, h)):
        xs = [x for x in range(0, xmax, 2) if is_stroke(rgb.getpixel((x, y)))]
        if len(xs) * 2 > w * 0.4:
            top, x0, x1 = y, xs[0], xs[-1]
            break
    if top is None:
        return None
    bot = None
    y_lim_p = (h - 1) if h < 400 else min(h - 1, max(top + 80, int(h * 0.42)))
    for y in range(y_lim_p, top + 80, -2):
        xs = [x for x in range(max(0, x0 - 12), min(w, x1 + 12), 2) if is_stroke(rgb.getpixel((x, y)))]
        if len(xs) * 2 > (x1 - x0) * 0.5:
            bot = y
            break
    if bot is None:
        return None
    return (max(0, x0 - 2), top, min(w - 1, x1 + 2), bot)


def _tree_icon(h=20):
    """Маленькая ёлочка вместо эмодзи, если в шрифте нет 🎄."""
    w = max(12, int(h * 0.85))
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cx = w / 2
    tiers = [
        (h * 0.08, h * 0.42, w * 0.38),
        (h * 0.28, h * 0.64, w * 0.46),
        (h * 0.46, h * 0.82, w * 0.54),
    ]
    greens = [(40, 120, 58, 245), (34, 108, 50, 245), (46, 130, 62, 245)]
    for (y0, y1, half), col in zip(tiers, greens):
        d.polygon([(cx, y0), (cx + half, y1), (cx - half, y1)], fill=col)
    trunk_w, trunk_h = w * 0.16, h * 0.16
    d.rectangle([cx - trunk_w, h * 0.78, cx + trunk_w, h * 0.78 + trunk_h], fill=(120, 78, 42, 245))
    # золотая точка-звезда
    r = max(1.4, h * 0.08)
    d.ellipse([cx - r, 0, cx + r, 2 * r], fill=(255, 214, 90, 250))
    return im


# отсчёт: красный с белой полужирной окантовкой (не янтарь)
RED_CD = (210, 28, 36, 255)
STROKE_CD = (255, 255, 255, 255)


def _panel_free(img, frame, k=1.0):
    """Внутренний прямоугольник табло и правая граница уже нарисованного (год, группа)."""
    x0, y0, x1, y1 = frame
    pad = max(16, int(22 * k))
    # сверху чуть больше: иней и сосулька на правом верхнем углу рамки
    ix0 = x0 + pad
    iy0 = y0 + pad + max(8, int(10 * k))
    ix1 = x1 - pad
    iy1 = y1 - max(12, int(16 * k))
    if ix1 - ix0 < 40 or iy1 - iy0 < 40:
        return None
    rgb = img.convert("RGB")
    content_right = ix0
    try:
        import numpy as np
        arr = np.asarray(rgb)
        sub = arr[iy0:iy1, ix0:ix1]
        r, g, b = sub[:, :, 0].astype("int16"), sub[:, :, 1].astype("int16"), sub[:, :, 2].astype("int16")
        mx = np.maximum(np.maximum(r, g), b)
        chroma = np.abs(r - g) + np.abs(g - b) + np.abs(r - b)
        # фон панели ~ (8–24, 11–28, 18–40); контент — жёлтые цифры, розовая буква, «ГРУППА», бейдж
        content = (mx > 58) | ((chroma > 28) & (mx > 36))
        counts = content.sum(axis=0)
        dense = np.where(counts >= 6)[0]
        if dense.size:
            content_right = int(dense[-1] + ix0)
    except Exception:
        def is_lit(px):
            return max(px) > 58 or (abs(px[0] - px[1]) + abs(px[1] - px[2]) + abs(px[0] - px[2]) > 28 and max(px) > 36)
        last = ix0
        for x in range(ix0, ix1, 2):
            n = 0
            for y in range(iy0, iy1, 3):
                if is_lit(rgb.getpixel((x, y))):
                    n += 1
                    if n >= 3:
                        last = x
                        break
        content_right = last
    gap = max(14, int(18 * k))
    left_limit = content_right + gap
    if ix1 - left_limit < 36:
        return None
    return (ix0, iy0, ix1, iy1, left_limit)


def _countdown_block(parts, max_w, max_h, k=1.0):
    """Ёлка + «ещё» над крупным числом, «дней» на базовой линии числа; 31.12 — «сегодня / Новый год!»."""
    if not parts or max_w < 36 or max_h < 36:
        return None
    scratch = ImageDraw.Draw(Image.new("RGBA", (8, 8)))

    def _stroke_w(size):
        # полужирная обводка: на крупном числе заметная, на мелком тексте не тоньше 3 px (читается в телефоне)
        return max(3, int(round(size * 0.065)))

    def _bb(font, text, anchor="ls", sw=0):
        return scratch.textbbox((0, 0), text, font=font, anchor=anchor, stroke_width=sw)

    def _fit(build, lo=0.45):
        for scale in (1.0, 0.92, 0.84, 0.76, 0.68, 0.60, 0.52, 0.45):
            if scale < lo:
                break
            im = build(scale)
            if im is not None and im.size[0] <= max_w and im.size[1] <= max_h:
                return im
        return None

    def _draw(d, xy, text, font, sw, anchor="ls"):
        x, y = xy
        # лёгкая тень под обводкой, затем красная заливка с белым контуром
        d.text((x + 1, y + 1), text, font=font, fill=(8, 10, 16, 140),
               stroke_width=sw, stroke_fill=(8, 10, 16, 100), anchor=anchor)
        d.text((x, y), text, font=font, fill=RED_CD,
               stroke_width=sw, stroke_fill=STROKE_CD, anchor=anchor)

    if parts[0] == "count":
        _, n, word = parts
        num = str(n)

        def build(scale):
            num_sz = max(36, int(min(max_h * 0.62, 108 * k, max_w * 0.58) * scale))
            word_sz = max(16, int(num_sz * 0.34))
            lab_sz = max(16, int(num_sz * 0.32))
            tree_h = max(26, int(num_sz * 0.52))
            f_num = _font(num_sz, bold=True)
            f_word = _font(word_sz, bold=False)
            f_lab = _font(lab_sz, bold=False)
            sw_n, sw_w, sw_l = _stroke_w(num_sz), _stroke_w(word_sz), _stroke_w(lab_sz)
            nb = _bb(f_num, num, sw=sw_n)
            wb = _bb(f_word, word, sw=sw_w)
            lb = _bb(f_lab, "ещё", sw=sw_l)
            nw, na, nd = nb[2] - nb[0], -nb[1], nb[3]
            ww, wa, wd = wb[2] - wb[0], -wb[1], wb[3]
            lw, la, ld = lb[2] - lb[0], -lb[1], lb[3]
            sw_pad = max(sw_n, sw_w, sw_l) + 2
            tree = _tree_icon(tree_h)
            gap_x = max(6, int(8 * k * scale))
            gap_row = max(4, int(num_sz * 0.08))
            gap_num_word = max(6, int(10 * k * scale))
            # колонка текста: «ещё» над числом, «дней» справа от числа на одной линии
            text_w = max(lw, nw + gap_num_word + ww)
            width = tree.size[0] + gap_x + text_w
            # высоты: верх (ещё) + зазор + число (ascent+descent)
            top_h = max(la + ld, int(tree.size[1] * 0.35))
            bot_h = na + max(nd, wd)
            height = top_h + gap_row + bot_h
            # ёлка по центру относительно числа, не меньше блока
            im = Image.new("RGBA", (width + 2 * sw_pad, height + 2 * sw_pad), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            pad = sw_pad
            lab_base = pad + la
            num_base = pad + top_h + gap_row + na
            tree_y = int(num_base - na + (na + nd - tree.size[1]) / 2)
            tree_y = max(0, min(tree_y, im.size[1] - tree.size[1]))
            im.alpha_composite(tree, (pad, tree_y))
            tx = pad + tree.size[0] + gap_x
            lab_x = tx + max(0, (nw - lw) // 2)
            _draw(d, (lab_x, lab_base), "ещё", f_lab, sw_l, anchor="ls")
            _draw(d, (tx, num_base), num, f_num, sw_n, anchor="ls")
            _draw(d, (tx + nw + gap_num_word, num_base), word, f_word, sw_w, anchor="ls")
            return im

        return _fit(build)

    def build(scale):
        l2_sz = max(24, int(min(max_h * 0.34, 50 * k, max_w * 0.20) * scale))
        l1_sz = max(17, int(l2_sz * 0.74))
        tree_h = max(28, int(l2_sz * 1.20))
        f1 = _font(l1_sz, bold=False)
        f2 = _font(l2_sz, bold=True)
        t1, t2 = "сегодня", "Новый год!"
        sw1, sw2 = _stroke_w(l1_sz), _stroke_w(l2_sz)
        b1 = _bb(f1, t1, sw=sw1)
        b2 = _bb(f2, t2, sw=sw2)
        w1, a1, d1 = b1[2] - b1[0], -b1[1], b1[3]
        w2, a2, d2 = b2[2] - b2[0], -b2[1], b2[3]
        tree = _tree_icon(tree_h)
        gap_x = max(8, int(10 * k * scale))
        gap_row = max(4, int(l2_sz * 0.14))
        text_w = max(w1, w2)
        width = tree.size[0] + gap_x + text_w
        height = a1 + d1 + gap_row + a2 + d2
        sw_pad = max(sw1, sw2) + 2
        im = Image.new("RGBA", (width + 2 * sw_pad, height + 2 * sw_pad), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        pad = sw_pad
        ty = max(0, (height - tree.size[1]) // 2)
        im.alpha_composite(tree, (pad, ty))
        tx = pad + tree.size[0] + gap_x
        base1 = pad + a1
        base2 = pad + a1 + d1 + gap_row + a2
        _draw(d, (tx + (text_w - w1), base1), t1, f1, sw1, anchor="ls")
        _draw(d, (tx + (text_w - w2), base2), t2, f2, sw2, anchor="ls")
        return im

    return _fit(build, lo=0.40)


def _header_countdown_layer(img, dte, k=1.0):
    """Отсчёт внутри окна табло, прижат к правому внутреннему краю. Без пересечения с годом и группой."""
    parts = countdown_parts(dte)
    if not parts:
        return None
    frame = _header_frame_bbox(img)
    if not frame:
        return None
    free = _panel_free(img, frame, k)
    if not free:
        return None
    _ix0, iy0, ix1, iy1, left_limit = free
    max_w = ix1 - left_limit
    max_h = iy1 - iy0
    block = _countdown_block(parts, max_w, max_h, k)
    if block is None:
        return None
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    x = ix1 - block.size[0]
    y = iy0 + max(0, (max_h - block.size[1]) // 2)
    if x < left_limit:
        x = left_limit
    layer.alpha_composite(block, (int(x), int(y)))
    return layer



def _header_badge_bbox(img, frame):
    """Яркий бейдж турнира («Первенство», «Кубок»…) в верхнем левом углу табло."""
    if not frame:
        return None
    x0, y0, x1, y1 = frame
    fh, fw = y1 - y0, x1 - x0
    try:
        import numpy as np
        arr = np.asarray(img.convert("RGB"))
        # только полоса бейджа (ниже — зазор, затем год); 0.30h ≈ y=91 на 1280
        yb0, yb1 = y0 + 4, y0 + max(20, int(fh * 0.30))
        xb0, xb1 = x0 + 4, x0 + int(fw * 0.75)
        sub = arr[yb0:yb1, xb0:xb1]
        if sub.size == 0:
            return None
        r, g, b = sub[:, :, 0].astype("int16"), sub[:, :, 1].astype("int16"), sub[:, :, 2].astype("int16")
        mx = np.maximum(np.maximum(r, g), b)
        chroma = np.abs(r - g) + np.abs(g - b) + np.abs(r - b)
        mask = (mx > 140) & (chroma > 80)
        ys, xs = np.where(mask)
        if xs.size < 40:
            return None
        return (int(xs.min() + xb0), int(ys.min() + yb0), int(xs.max() + xb0), int(ys.max() + yb0))
    except Exception:
        return None


def _year_led_bbox(img, frame):
    """Рамка блока жёлтых LED-цифр года, без бейджа и без буквы группы."""
    if not frame:
        return None
    x0, y0, x1, y1 = frame
    badge = _header_badge_bbox(img, frame)
    y_min = (badge[3] + 4) if badge else (y0 + int((y1 - y0) * 0.28))
    x_right = int(x0 + (x1 - x0) * 0.52)
    try:
        import numpy as np
        arr = np.asarray(img.convert("RGB"))
        sub = arr[y_min:y1, x0:x_right]
        if sub.size == 0:
            return None
        r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
        yellow = (r > 180) & (g > 140) & (b < 90)
        ys, xs = np.where(yellow)
        if xs.size < 30:
            return None
        return (int(xs.min() + x0), int(ys.min() + y_min), int(xs.max() + x0), int(ys.max() + y_min))
    except Exception:
        return None


def _santa_hat_sprite(brim_w, max_up=None):
    """Один классический колпак: красный конус, белый околыш, помпон, чуть наклонён вправо."""
    import math
    brim_w = max(36, int(brim_w))
    cone_h = int(brim_w * 0.88)
    brim_h = max(8, int(brim_w * 0.26))
    pom_r = max(5, int(brim_w * 0.13))
    if max_up:
        # оставляем широкий околыш на блоке года, конус ужимаем под гирлянду
        raw_up = cone_h + pom_r + brim_h // 3 + 4
        if raw_up > max_up:
            sc = max(0.45, (max_up - brim_h // 3) / max(1, cone_h + pom_r + 4))
            cone_h = max(18, int(cone_h * sc))
            pom_r = max(5, int(pom_r * max(0.7, sc)))
    pad = pom_r + max(8, brim_w // 8)
    W = brim_w + pad * 2 + pom_r
    H = cone_h + brim_h + pad * 2 + pom_r
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cx = W // 2
    base_y = pad + cone_h
    # кончик чуть вправо — заготовка под наклон
    tip = (cx + int(brim_w * 0.16), pad + pom_r)
    left = (cx - brim_w // 2 + 3, base_y + 1)
    right = (cx + brim_w // 2 - 3, base_y + 1)
    # мягкий силуэт конуса: несколько точек по бокам
    def _quad(p0, p1, p2, n=7):
        pts = []
        for i in range(n + 1):
            t = i / n
            u = 1 - t
            pts.append((
                u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1],
            ))
        return pts
    mid_l = (cx - brim_w * 0.28, pad + cone_h * 0.48)
    mid_r = (cx + brim_w * 0.38, pad + cone_h * 0.42)
    poly = [left] + _quad(left, mid_l, tip) + _quad(tip, mid_r, right)
    red = (200, 24, 32, 255)
    red_dk = (150, 16, 22, 255)
    # лёгкая тень конуса
    shadow = [(x + 2, y + 3) for x, y in poly]
    d.polygon(shadow, fill=(20, 8, 10, 70))
    d.polygon(poly, fill=red)
    # блик слева
    hi = [
        (left[0] + brim_w * 0.10, left[1] - 2),
        (cx - brim_w * 0.08, pad + cone_h * 0.40),
        (tip[0] - brim_w * 0.06, tip[1] + pom_r * 0.8),
        (cx - brim_w * 0.18, pad + cone_h * 0.55),
    ]
    d.polygon(hi, fill=(230, 70, 72, 90))
    # околыш — пушистый белый валик
    bx0, bx1 = cx - brim_w // 2, cx + brim_w // 2
    by0, by1 = base_y - brim_h // 3, base_y + brim_h * 2 // 3
    d.ellipse([bx0 - 1, by0, bx1 + 1, by1], fill=(20, 12, 16, 80))  # тень под околышем
    d.rounded_rectangle([bx0, by0, bx1, by1], radius=brim_h // 2, fill=(244, 244, 248, 255))
    # «мех»: несколько кружков по низу и верху околыша
    n_bump = max(4, brim_w // 14)
    for i in range(n_bump + 1):
        t = i / n_bump
        bx = bx0 + t * (bx1 - bx0)
        rr = brim_h * (0.38 + 0.08 * (i % 2))
        d.ellipse([bx - rr, by1 - rr * 1.15, bx + rr, by1 + rr * 0.35], fill=(255, 255, 255, 255))
        if 0 < i < n_bump:
            d.ellipse([bx - rr * 0.7, by0 - rr * 0.25, bx + rr * 0.7, by0 + rr * 0.9], fill=(252, 252, 255, 255))
    # блик на меху
    d.ellipse([cx - brim_w * 0.16, by0 + 1, cx - brim_w * 0.02, by0 + brim_h * 0.45], fill=(255, 255, 255, 180))
    # помпон
    px, py = tip
    d.ellipse([px - pom_r + 2, py - pom_r + 3, px + pom_r + 2, py + pom_r + 3], fill=(20, 12, 16, 70))
    d.ellipse([px - pom_r, py - pom_r, px + pom_r, py + pom_r], fill=(248, 248, 252, 255))
    d.ellipse([px - pom_r * 0.45, py - pom_r * 0.55, px + pom_r * 0.15, py + pom_r * 0.05], fill=(255, 255, 255, 230))
    # точка-посадка: низ центра околыша
    seat = (cx, by1 - 1)
    # наклон по часовой, помпон уходит вправо — прочь от бейджа
    angle = -18
    rad = math.radians(angle)
    w, h = im.size
    ox, oy = w / 2, h / 2
    corners = [(0, 0), (w, 0), (w, h), (0, h)]

    def _rot(x, y):
        dx, dy = x - ox, y - oy
        return (dx * math.cos(rad) - dy * math.sin(rad) + ox,
                dx * math.sin(rad) + dy * math.cos(rad) + oy)

    rc = [_rot(x, y) for x, y in corners]
    minx, miny = min(c[0] for c in rc), min(c[1] for c in rc)
    rot = im.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    sx, sy = _rot(*seat)
    return rot, sx - minx, sy - miny



def _year_hat_layer(img, k=1.0):
    """Один общий колпак на блоке года, на верхнем краю цифр, не на бейдж турнира."""
    frame = _header_frame_bbox(img)
    if not frame:
        return None
    year = _year_led_bbox(img, frame)
    if not year:
        return None
    badge = _header_badge_bbox(img, frame)
    yx0, yy0, yx1, yy1 = year
    year_w = yx1 - yx0
    if year_w < 40:
        return None
    left = yx0
    if badge:
        left = max(left, badge[2] + max(6, int(8 * k)))
    avail = yx1 - left
    if avail < 28:
        left = max(yx0 + int(year_w * 0.55), (badge[2] if badge else yx0) - int(10 * k))
        avail = yx1 - left
        if avail < 24:
            return None
    brim = min(int(year_w * 0.42), int(avail * 0.90), int(148 * k))
    brim = max(int(64 * k), brim)
    if brim > avail + int(10 * k):
        brim = max(int(56 * k), avail)
    sit_x = left + avail * 0.55
    overlap = max(6, int(9 * k))
    min_top = max(8, int(22 * k))  # под гирляндой
    max_up = max(int(48 * k), (yy0 + overlap) - min_top)
    hat, sx, sy = _santa_hat_sprite(brim, max_up=max_up)
    try:
        import numpy as np
        a = np.asarray(hat.split()[-1])
        rows = np.where(a.max(axis=1) > 40)[0]
        top, bottom = int(rows.min()), int(rows.max())
    except Exception:
        top, bottom = 0, hat.size[1] - 1
    # если конус всё ещё выше гирлянды — ужимаем весь спрайт, околыш остаётся на цифрах
    room = (yy0 + overlap) - min_top
    opaque_h = bottom - top + 1
    if room > 20 and opaque_h > room:
        sc = room / opaque_h
        nw, nh = max(32, int(round(hat.size[0] * sc))), max(32, int(round(hat.size[1] * sc)))
        hat = hat.resize((nw, nh), Image.Resampling.LANCZOS)
        sx, sy, top, bottom = sx * sc, sy * sc, top * sc, bottom * sc
    paste = (int(round(sit_x - sx)), int(round(yy0 + overlap - bottom)))
    if badge and paste[0] + hat.size[0] * 0.15 < badge[2] - 4:
        paste = (paste[0] + int(badge[2] + 4 - (paste[0] + hat.size[0] * 0.15)), paste[1])
    hx, hy = paste
    if hx < 0 or hy < 0:
        cx0, cy0 = max(0, -hx), max(0, -hy)
        hat = hat.crop((cx0, cy0, hat.size[0], hat.size[1]))
        paste = (max(0, hx), max(0, hy))
    if hat.size[0] == 0 or hat.size[1] == 0:
        return None
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    layer.alpha_composite(hat, (int(paste[0]), int(paste[1])))
    return layer



def _year_top_dots(img, frame):
    """Центры верхних LED-точек года (не «А» группы) — на них шапки снега."""
    if not frame:
        return []
    x0, y0, x1, y1 = frame
    year = _year_led_bbox(img, frame)
    if year:
        x0, y0, x1, y1 = year[0], year[1] - 2, year[2] + 2, year[3]
        x0, y0 = max(0, x0), max(0, y0)
    rgb = img.convert("RGB")
    try:
        import numpy as np
        arr = np.asarray(rgb)
        # год занимает левую часть рамки; без бейджа (он отсечён в _year_led_bbox)
        x_right = min(img.size[0], x1)
        sub = arr[y0:y1, x0:x_right]
        r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
        yellow = (r > 180) & (g > 140) & (b < 90)
        ys, xs = np.where(yellow)
        if xs.size < 20:
            return []
        # кластеризация по сетке ~ половине шага точек
        cell = 8
        buckets = {}
        for x, y in zip(xs.tolist(), ys.tolist()):
            key = (x // cell, y // cell)
            buckets.setdefault(key, []).append((x, y))
        dots = []
        for pts in buckets.values():
            if len(pts) < 6:
                continue
            cx = sum(p[0] for p in pts) / len(pts) + x0
            cy = sum(p[1] for p in pts) / len(pts) + y0
            # грубый радиус
            rx = max(3.0, (max(p[0] for p in pts) - min(p[0] for p in pts) + 1) / 2)
            dots.append((cx, cy, rx))
        if not dots:
            return []
        # верхние: нет другой точки выше в том же столбце (ближе 14 px по x и хотя бы на 8 px выше)
        tops = []
        for cx, cy, rx in dots:
            above = [d for d in dots if abs(d[0] - cx) < 12 and d[1] < cy - 8]
            if not above:
                tops.append((cx, cy, rx))
        return tops
    except Exception:
        return []


def _winter_header_layer(img, k=1.0):
    """Иней на рамке LED-табло и лёгкие снежные шапки на цифрах года."""
    w, h = img.size
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    frame = _header_frame_bbox(img)
    if not frame:
        return layer
    x0, y0, x1, y1 = frame
    radius = max(12, int(16 * k))
    # Обводка рамки, видна сильнее сверху.
    stroke = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stroke)
    ice = (210, 230, 255, 220)
    sd.rounded_rectangle([x0, y0, x1, y1], radius=radius, outline=ice, width=max(2, int(3 * k)))
    sd.rounded_rectangle([x0 + 1, y0 + 1, x1 - 1, y1 - 1], radius=max(8, radius - 1), outline=(180, 210, 240, 90), width=1)
    # мягкое свечение
    glow = stroke.filter(ImageFilter.GaussianBlur(max(1.2, 1.8 * k)))
    layer = Image.alpha_composite(layer, glow)
    # градиент: иней гуще по верхнему краю
    fade = Image.new("L", (1, h), 0)
    fp = fade.load()
    mid = y0 + int((y1 - y0) * 0.48)
    for y in range(h):
        if y < y0:
            fp[0, y] = 0
        elif y <= y0 + 8:
            fp[0, y] = 255
        elif y >= mid:
            fp[0, y] = 40
        else:
            t = (y - y0) / max(1, mid - y0)
            fp[0, y] = int(255 * (1 - t * 0.75))
    fade = fade.resize((w, h), Image.BILINEAR)
    r, g, b, a = stroke.split()
    stroke = Image.merge("RGBA", (r, g, b, ImageChops.multiply(a, fade)))
    layer = Image.alpha_composite(layer, stroke)

    d = ImageDraw.Draw(layer)
    # Намёрзший иней на верхних углах рамки (коротко, не на бейдж «Первенство»).
    for cx, cy, sign in ((x0 + radius, y0 + 2, 1), (x1 - radius, y0 + 2, -1)):
        d.ellipse([cx - 10 * k, cy - 3 * k, cx + 10 * k, cy + 5 * k], fill=(230, 240, 255, 200))
        # маленькая сосулька
        d.polygon(
            [(cx - 2 * k, cy + 3 * k), (cx + 2 * k, cy + 3 * k), (cx, cy + 11 * k)],
            fill=(200, 225, 245, 200),
        )
        # крошка льда
        d.ellipse([cx + sign * 8 * k - 2, cy + 1, cx + sign * 8 * k + 2, cy + 5], fill=(230, 240, 255, 180))

    # Снежные шапки на верхних точках цифр года — не закрывают жёлтое тело.
    for cx, cy, rx in _year_top_dots(img, frame):
        cap_w = max(2.8, rx * 0.88)
        cap_h = max(1.8, rx * 0.42)
        # шапка чуть выше центра точки
        d.ellipse(
            [cx - cap_w, cy - rx * 0.85 - cap_h * 0.2, cx + cap_w, cy - rx * 0.15],
            fill=(236, 244, 255, 200),
        )
        # лёгкий блик
        d.ellipse(
            [cx - cap_w * 0.4, cy - rx * 0.85, cx + cap_w * 0.15, cy - rx * 0.45],
            fill=(255, 255, 255, 180),
        )
    return layer


# ---------------------------------------------------------------------------
# Сборка кадра / ролика
# ---------------------------------------------------------------------------

def overlay(img, seed=7, frame=None, frames=24, date_label=None, date=None):
    """Снег и гирлянда поверх баннера (размер сохраняется). frame — кадр мигания."""
    w, h = img.size
    k = w / 1200
    base = img.convert("RGBA")
    snow_h = _card_top(base)
    _, _, allow = _protect_and_fade(base, snow_h)
    out = Image.alpha_composite(base, _frost_layer(w, h, k))
    out = Image.alpha_composite(out, snow_layer(w, h, seed, allow=allow))
    top_h = min(h, max(28, int(56 * k)))
    out.alpha_composite(garland_layer(w, top_h, k, frame, frames), (0, 0))
    # искры только если есть кадр анимации; для статики — слабые
    sparks = _sparkle_params(w, snow_h)
    if frame is None:
        # пара спокойных блесток в шапке
        sl = _sparkle_layer(w, h, 0, 48, sparks[0:3], allow=allow)
    else:
        sl = _sparkle_layer(w, h, frame, frames, sparks, allow=allow)
    out = Image.alpha_composite(out, sl)
    d = date or _date_from_still(img, date_label)
    # 31.12: отсчёт занимает правое поле табло — ветку не ставим. 01.01 — ветка.
    if not countdown_label(d):
        acc = _safe_layer(_accent_layer, w, h, k, d, skip_greeting=False)
        if acc is not None:
            out = Image.alpha_composite(out, acc)
    winter = _safe_layer(_winter_header_layer, img, k)
    if winter is not None:
        out = Image.alpha_composite(out, winter)
    hat = _safe_layer(_year_hat_layer, img, k)
    if hat is not None:
        out = Image.alpha_composite(out, hat)
    cd = _safe_layer(_header_countdown_layer, img, d, k)
    if cd is not None:
        out = Image.alpha_composite(out, cd)
    return out.convert("RGB")


def animate(still, out_mp4, top_h=None, snow_h=None, frames=60, fps=15, date_label=None):
    """Мигающая гирлянда и падающий снег поверх готовой картинки.

    still — картинка БЕЗ гирлянды; гирлянда — в полосе top_h, снег падает
    до верха карточек (snow_h, авто, если не задан) и гаснет, не закрывая
    счёт, проценты и цифры. frames/fps по умолчанию 60@15 (плавнее, ~4 с).
    """
    import imageio.v2 as imageio
    import numpy

    base = still.convert("RGBA")
    w, h = base.size
    k = w / 1200
    top_h = top_h or int(56 * w / 1200)
    if snow_h is None:
        snow_h = _card_top(base)
    snow_h = max(top_h + 8, min(h, int(snow_h)))
    _, _, allow = _protect_and_fade(base, snow_h)
    frost = _frost_layer(w, h, k)
    sparks = _sparkle_params(w, snow_h)
    dte = _date_from_still(still, date_label)
    acc = None if countdown_label(dte) else _safe_layer(_accent_layer, w, h, k, dte, skip_greeting=False)
    flakes = _flake_params(w, snow_h, seed=11, count=None, scale=w / 1200, layers=True)
    winter = _safe_layer(_winter_header_layer, still, k)
    hat_l = _safe_layer(_year_hat_layer, still, k)
    count_l = _safe_layer(_header_countdown_layer, still, dte, k)

    w2, h2 = w - w % 2, h - h % 2
    # Подложка: исходник + иней + акцент (01.01). Зима и отсчёт — поверх снега в цикле.
    still_rgba = Image.alpha_composite(base, frost)
    if acc is not None:
        still_rgba = Image.alpha_composite(still_rgba, acc)

    # снег рисуем на полосе snow_h (с небольшим запасом), затем маска
    band_h = snow_h

    def _snow_frame(fr):
        # 1×: на 60 кадрах 2×-холст слишком дорогой; блики/глубина за счёт слоёв и blur.
        far = Image.new("RGBA", (w, band_h), (0, 0, 0, 0))
        _draw_flakes(far, flakes, w, band_h, fr, frames, only_layer=0)
        far = far.filter(ImageFilter.GaussianBlur(0.8))
        snow = Image.new("RGBA", (w, band_h), (0, 0, 0, 0))
        snow = Image.alpha_composite(snow, far)
        mid = Image.new("RGBA", (w, band_h), (0, 0, 0, 0))
        _draw_flakes(mid, flakes, w, band_h, fr, frames, only_layer=1)
        snow = Image.alpha_composite(snow, mid)
        near = Image.new("RGBA", (w, band_h), (0, 0, 0, 0))
        _draw_flakes(near, flakes, w, band_h, fr, frames, only_layer=2)
        snow = Image.alpha_composite(snow, near)
        snow_full = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        snow_full.paste(snow, (0, 0))
        return _apply_allow(snow_full, allow)

    with imageio.get_writer(
        out_mp4,
        fps=fps,
        codec="libx264",
        quality=7,
        macro_block_size=1,
        pixelformat="yuv420p",
        ffmpeg_params=["-movflags", "+faststart", "-preset", "veryfast"],
    ) as wr:
        for fr in range(frames):
            frame = still_rgba.copy()
            frame.alpha_composite(_snow_frame(fr), (0, 0))
            frame.alpha_composite(garland_layer(w, top_h, k, fr, frames), (0, 0))
            frame.alpha_composite(_sparkle_layer(w, h, fr, frames, sparks, allow=allow), (0, 0))
            # зима, колпак на годе и отсчёт — поверх снега, цифры и текст читаются
            if winter is not None:
                frame.alpha_composite(winter, (0, 0))
            if hat_l is not None:
                frame.alpha_composite(hat_l, (0, 0))
            if count_l is not None:
                frame.alpha_composite(count_l, (0, 0))
            wr.append_data(numpy.asarray(frame.convert("RGB").crop((0, 0, w2, h2))))
    return out_mp4


def season_banner(path, date_label=None):
    """Наряженный баннер, если дата (поста или сегодня) — праздничная; иначе тот же path.

    Любая ошибка украшения — возвращаем исходный path, публикация ссылок не ломается.
    """
    if path is None:
        return path
    try:
        path = Path(path)
        d = date_of(date_label) if date_label else None
        if not d:
            d = _date_from_still(type("S", (), {"filename": str(path)})(), date_label) or date.today()
        if not in_season(d or date.today()) or not path.exists():
            return path
        # Include the target date: a cached header contains a rendered countdown.
        out = NY_DIR / (d.isoformat() + "_" + path.name)
        if not out.exists() or out.stat().st_mtime < path.stat().st_mtime:
            NY_DIR.mkdir(exist_ok=True)
            src = Image.open(path)
            overlay(src, date_label=date_label, date=d if in_season(d) else None).save(out)
        return out
    except Exception:
        return path


def can_animate():
    """Можно ли собирать ролики (установлены imageio, imageio-ffmpeg, numpy)."""
    try:
        import imageio.v2  # noqa: F401
        import imageio_ffmpeg  # noqa: F401
        import numpy  # noqa: F401
        return True
    except Exception:
        return False


def _self_test():
    """Короткий самотест без Telegram: сезон, маска, ролик, петля."""
    assert in_season(date(2026, 12, 1))
    assert in_season(date(2026, 12, 14))
    assert in_season(date(2027, 1, 10))
    assert not in_season(date(2026, 11, 30))
    assert not in_season(date(2027, 1, 11))
    assert is_new_year_accent(date(2026, 12, 31))
    assert is_new_year_accent(date(2027, 1, 1))
    assert not is_new_year_accent(date(2026, 12, 6))
    assert countdown_label(date(2026, 12, 20)) == "ещё 12 дней"
    assert countdown_label(date(2026, 12, 27)) == "ещё 5 дней"
    assert countdown_label(date(2026, 12, 1)) == "ещё 31 день"
    assert countdown_label(date(2026, 12, 22)) == "ещё 10 дней"
    assert countdown_label(date(2026, 12, 2)) == "ещё 30 дней"
    assert countdown_label(date(2026, 12, 31)) == "сегодня Новый год!"
    assert countdown_label(date(2027, 1, 1)) is None
    assert countdown_parts(date(2026, 12, 20)) == ("count", 12, "дней")
    assert countdown_parts(date(2026, 12, 1)) == ("count", 31, "день")
    assert countdown_parts(date(2026, 12, 31)) == ("ny",)
    assert countdown_parts(date(2027, 1, 1)) is None
    assert START == (12, 1) and END == (1, 10)
    # date_of запоминает дату — animate() без date_label (как в festive_anim_patch) её подхватит
    date_of("Вс 20.12.2026")
    assert _date_from_still(type("S", (), {"filename": ""})()) == date(2026, 12, 20)
    # пакеты ролика не обязательны: без них останется season_banner
    assert abs(bulb_level(3, 0, 60) - bulb_level(3, 60, 60)) < 1e-9
    print("festive self-test: ok")




# --- картинка результатов: украшаем только шапку (баннер 1200x260), карточки матчей не трогаем ---
_overlay_full = overlay


def overlay(img, seed=7, frame=None, frames=24, date_label=None, date=None):
    w, h = img.size
    hh = int(round(260 * w / 1200))
    if h <= hh * 1.3:
        return _overlay_full(img, seed, frame, frames, date_label, date)
    d = date or _date_from_still(img, date_label)
    head = _overlay_full(img.crop((0, 0, w, hh)), seed, frame, frames, date_label, d)
    out = img.convert("RGB").copy()
    out.paste(head.convert("RGB"), (0, 0))
    return out


if __name__ == "__main__":
    import sys

    if "--self-test" in sys.argv:
        _self_test()
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "--animate":
        src, dst = Path(sys.argv[2]), Path(sys.argv[3])
        animate(Image.open(src), str(dst), date_label=sys.argv[4] if len(sys.argv) > 4 else None)
        print(f"ролик: {dst} ({dst.stat().st_size} байт)")
        sys.exit(0)
    NY_DIR.mkdir(exist_ok=True)
    n = 0
    for p in sorted((BASE / "banners").glob("*.png")):
        overlay(Image.open(p)).save(NY_DIR / p.name)
        n += 1
    print(f"Наряжено баннеров: {n} в {NY_DIR}")
