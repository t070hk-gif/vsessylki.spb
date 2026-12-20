#!/usr/bin/env python3
"""
Бот турнирных таблиц: тянет турнирную таблицу с spb.fhr.ru и публикует/
обновляет один пост в соответствующей теме Telegram-группы.

Таблица оформлена как СГЕНЕРИРОВАННОЕ ИЗОБРЕЖЕНИЕ (Pillow), а не текст/
inline-кнопки — после экспериментов с inline-кнопками выяснилось, что
Telegram делит ширину кнопок в ряду ПОРОВНУ независимо от содержимого, и
это не настраивается программно, из-за чего длинные названия команд
обрезались до нескольких букв. Изображение даёт полный контроль над
раскладкой колонок.

Часть турниров (например, Кубок Федерации) делит команды на НЕСКОЛЬКО
групп — каждая группа подгружается ОТДЕЛЬНЫМ AJAX-запросом (см.
_build_ajax_url). Часть турниров показывает одну таблицу сразу на
странице.

РЕЖИМЫ ЗАПУСКА:
    python3 post_standings.py --dry-run
    python3 post_standings.py --live
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

from config import TG_BOT_TOKEN  # секреты — в config.json
from config import TG_CHAT_ID

STATE_FILE = Path(__file__).parent / "standings_state.json"
IMAGES_DIR = Path(__file__).parent / "standings_images"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

TOPIC_IDS = {
    "2009": 3, "2010": 5, "2011": 8, "2012": 9, "2013": 10,
    "2014": 11, "2015": 104, "2016": 105, "2017": 106, "2018": 868,
}

PERVENSTVO_YEAR_IDS = {
    "2009": "24813510",
    "2010": "24813512",
    "2011": "24813519",
    "2012": "24813565",
    "2013": "24813568",
    "2014": "24813569",
    "2015": "24813584",
}
PERVENSTVO_SLUG = "pervenstvo-spb-24813508"

KUBOK_FEDERATION_YEAR_IDS = {
    "2016": "24813589",
    "2017": "24813590",
    "2018": "24813594",
}
KUBOK_FEDERATION_SLUG = "kubok-federatsii-spb-24813588"

# Для 2017 года (Кубок Федерации) кнопки фильтра групп по какой-то причине
# не отображаются ни на странице, ни в AJAX-ответе, хотя группы реально
# существуют — ID найдены через анализ реальных запросов браузера (HAR).
MANUAL_GROUP_IDS = {
    "24813590": [("25856129", "А"), ("25856164", "Б")],
}


def fetch_with_retry(url, max_attempts=4, base_delay=4.0, extra_headers=None):
    last_error = None
    headers = dict(HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.get(url, headers=headers, timeout=20)
            resp.raise_for_status()
            return resp.text
        except requests.exceptions.RequestException as e:
            last_error = e
            if attempt < max_attempts:
                time.sleep(base_delay * attempt)
    raise last_error


TEAM_TITLE_RE = re.compile(r'<span class="team-title">\s*([^<]+?)\s*</span>')
TEAM_CITY_RE = re.compile(r'<span class="team-city">.*?</span>', re.DOTALL)
CELL_RE = re.compile(r'<div class="cell[^"]*">\s*([^<]+?)\s*</div>')
TABLE_RE = re.compile(r'<table class="table">.*?<tbody>(.*?)</tbody>', re.DOTALL)
ROW_RE = re.compile(r'<tr>(.*?)</tr>', re.DOTALL)
FILTER_RE = re.compile(r'data-ajax-link="([^"]+)">\s*(Группа\s*[А-Я])\s*</div>')

COLUMN_ORDER = [
    "rank", "games", "wins", "wins_ot", "wins_so",
    "losses_so", "losses_ot", "losses", "goals_for", "goals_against",
    "diff", "points",
]


LOGO_RE = re.compile(r'<img src="(https://img\.fhr\.ru/teams/[^"]+)"')


def parse_standings_table(html):
    table_match = TABLE_RE.search(html)
    if not table_match:
        return []

    tbody_html = table_match.group(1)
    standings = []

    for row_match in ROW_RE.finditer(tbody_html):
        row_html = row_match.group(1)
        team_match = TEAM_TITLE_RE.search(row_html)
        if not team_match:
            continue
        team_name = team_match.group(1).strip()

        logo_match = LOGO_RE.search(row_html)
        logo_url = logo_match.group(1) if logo_match else None

        row_without_team = TEAM_TITLE_RE.sub('', row_html)
        row_without_team = TEAM_CITY_RE.sub('', row_without_team)
        cells = [c.strip() for c in CELL_RE.findall(row_without_team)]

        if len(cells) < len(COLUMN_ORDER):
            continue

        entry = {"team": team_name, "logo_url": logo_url}
        for key, value in zip(COLUMN_ORDER, cells):
            if key == "diff":
                entry[key] = value
            else:
                try:
                    entry[key] = int(value)
                except ValueError:
                    entry[key] = 0

        standings.append(entry)

    standings.sort(key=lambda t: t["rank"])
    return standings


def _build_ajax_url(tournament_id, group_id, year_id):
    import base64
    php_class = base64.b64encode(b"Itprofit\\App\\Ajax\\AjaxComponent").decode()
    php_method = base64.b64encode(b"renderComponent").decode()

    if group_id is None:
        group_serialized = 'N'
    else:
        group_serialized = f's:{len(group_id)}:"{group_id}"'

    params_php = (
        f'a:4:{{s:13:"TOURNAMENT_ID";s:{len(tournament_id)}:"{tournament_id}";'
        f's:8:"GROUP_ID";{group_serialized};'
        f's:7:"YEAR_ID";s:{len(year_id)}:"{year_id}";'
        f's:7:"is_ajax";b:1;}}'
    )
    params_b64 = base64.b64encode(params_php.encode()).decode()

    return (
        f"https://spb.fhr.ru/fhr-ajax/{php_class}/{php_method}/"
        f"?component=itprofit%3Atournament-page&template=.default&params={params_b64}"
    )


def fetch_standings_by_group(tournament_slug, year_id):
    """
    Возвращает {группа: список команд} для турнира+года на spb.fhr.ru.
    Если турнир НЕ разбит на группы — {None: список}.
    Если данных ещё нет (турнир не начался/сайт недоступен) — {}.
    """
    main_url = f"https://spb.fhr.ru/tournaments/{tournament_slug}-year-{year_id}/"
    try:
        html = fetch_with_retry(main_url)
    except Exception as e:
        print(f"[INFO] {main_url} пока недоступен (турнир, вероятно, ещё не начался): {e}")
        return {}

    if year_id in MANUAL_GROUP_IDS:
        tournament_id_match = re.search(r'(\d+)$', tournament_slug)
        tournament_id = tournament_id_match.group(1) if tournament_id_match else ""
        result = {}
        for group_id, group_letter in MANUAL_GROUP_IDS[year_id]:
            full_url = _build_ajax_url(tournament_id, group_id, year_id)
            try:
                group_html = fetch_with_retry(
                    full_url, extra_headers={"X-Requested-With": "XMLHttpRequest", "Referer": main_url}
                )
            except Exception as e:
                print(f"[WARN] Не удалось получить группу {group_letter}: {e}")
                continue
            result[group_letter] = parse_standings_table(group_html)
        return result

    filters = FILTER_RE.findall(html)

    if not filters:
        standings = parse_standings_table(html)
        return {None: standings} if standings else {}

    result = {}
    for link, label in filters:
        group_letter = label.replace("Группа", "").strip()
        full_url = "https://spb.fhr.ru" + link.replace("&amp;", "&")
        try:
            group_html = fetch_with_retry(
                full_url, extra_headers={"X-Requested-With": "XMLHttpRequest", "Referer": main_url}
            )
        except Exception as e:
            print(f"[WARN] Не удалось получить группу {label}: {e}")
            continue
        result[group_letter] = parse_standings_table(group_html)

    return result


def format_standings_title(age, tournament_type):
    return f"🏆 Турнирная таблица — {tournament_type} СПБ {age} г.р."


# ------------------- ГЕНЕРАЦИЯ ИЗОБРАЖЕНИЯ -------------------

FONT_PATH = str(Path(__file__).parent / "fonts" / "PT_Sans-Web-Regular.ttf")
FONT_BOLD_PATH = str(Path(__file__).parent / "fonts" / "PT_Sans-Web-Bold.ttf")

# Рисуем в 2x разрешении — Telegram всё равно сжимает присланное фото под
# экран, и без запаса в исходном изображении текст/логотипы на экранах
# телефонов выглядят пикселизированными. Множитель применяется ко ВСЕМ
# размерам (кроме итоговой ширины, которую удобнее задать напрямую).
SCALE = 6

IMG_WIDTH = 480 * SCALE
HEADER_HEIGHT = 40 * SCALE
GROUP_HEADER_HEIGHT = 26 * SCALE
PADDING = 12 * SCALE

COL_RANK_W = 24 * SCALE
COL_STATS_W = 32 * SCALE



NAME_DISPLAY_OVERRIDES = {
    "ВАРЯГИ": "Варяги",
    "ГУДГОЛ": "ГудГол",
    "ДИНАМО": "Динамо СПб",
    "Динамо-юниор": "Динамо-Юниор",
    "ЖХК Динамо-юниор": "ЖХК Динамо-Юниор",
    "Заневский молот": "Заневский Молот",
    "КРАСНАЯ МАШИНА ЮНИОР": "Красная Машина Юниор",
    "КРАСНАЯ МАШИНА ЮНИОР - 2": "Красная Машина Юниор - 2",
    "СЕВЕРСТАЛЬ": "Северсталь",
    "СКА-СЕРЕБРЯНЫЕ ЛЬВЫ": "СКА-Серебряные Львы",
    "СКА-СТРЕЛЬНА": "СКА-Стрельна",
    "СПАРТАК": "Спартак",
    "СШ № 1 МОСКОВСКОГО РАЙОНА": "СШ №1 Московского района",
    'ХК "НЕВСКИЙ" 2016': 'ХК "Невский" 2016',
    'ХК "НЕВСКИЙ" 2017': 'ХК "Невский" 2017',
}


def display_team_name(team_name):
    """Причёсанное написание названия команды — только для отображения в
    сгенерированной таблице, на внутреннее сопоставление матчей не влияет
    (там по-прежнему используется исходное имя, как оно приходит с
    spb.fhr.ru)."""
    if team_name in NAME_DISPLAY_OVERRIDES:
        return NAME_DISPLAY_OVERRIDES[team_name]
    return _prettify_team_name(team_name)


_KEEP_UPPER = {"СКА", "ХКД", "ХК", "ЖХК", "СШ", "СШОР", "ГУАП", "МАХ", "ЦСКА", "ВВС", "УОР"}


def _prettify_team_name(name):
    """Названия не из списка исправлений: слова КАПСОМ -> С заглавной,
    аббревиатуры остаются. 'ХК "НЕВСКИЙ" 2011' -> 'ХК "Невский" 2011'."""
    def fix(word):
        core = word.strip('"«»()')
        if len(core) > 3 and core.isupper() and core.isalpha() and core not in _KEEP_UPPER:
            return word.replace(core, core.capitalize())
        return word
    return " ".join(fix(w) for w in name.split(" "))


LOGO_CACHE = {}
LOGO_SIZE = 24 * SCALE
LOCAL_LOGOS_DIR = Path(__file__).parent / "logos_local"

# Некоторых команд нет в базе spb.fhr.ru (нет логотипа вообще) —
# для них логотип берём из локальной папки logos_local/ вместо сайта.
LOCAL_LOGO_OVERRIDES = {
    "СШ №1": "ssh_nr1.png",
    "СШ №1 Московского района": "ssh_nr1.png",
    "СШ № 1 МОСКОВСКОГО РАЙОНА": "ssh_nr1.png",
    "СШОР №1": "ssh_nr1.png",
    "СШОР №1 Московского района": "ssh_nr1.png",
    "Красные Тигры": "krasnye_tigry.jpeg",
    'ХК "Звезда Юго-Запад"': "zvezda_yugo_zapad.jpeg",
    "Колпино": "kolpino.png",
}


def _logo_bytes(url):
    """Картинка логотипа по адресу — с диска (logo_cache/), иначе скачать и сохранить.
    Папка уходит на GitHub с кодом, поэтому и облако не качает логотипы заново."""
    import hashlib
    cache_dir = Path(__file__).parent / "logo_cache"
    path = cache_dir / (hashlib.md5(url.encode()).hexdigest() + ".img")
    if path.exists() and path.stat().st_size > 0:
        return path.read_bytes()
    resp = requests.get(url, headers=HEADERS, timeout=10)
    resp.raise_for_status()
    cache_dir.mkdir(exist_ok=True)
    path.write_bytes(resp.content)
    return resp.content


def _get_logo_image(team_name, logo_url):
    """Скачивает и кэширует логотип команды (в памяти процесса — таблица
    формируется одним прогоном, повторно скачивать одно и то же не нужно).
    Если для команды задан локальный файл (LOCAL_LOGO_OVERRIDES) — берём
    его, иначе пробуем скачать с spb.fhr.ru. При любой ошибке (сеть,
    неверный формат) просто возвращает None — тогда строка рисуется без
    логотипа, не ломая всю таблицу."""
    base_name = re.sub(r"\s*[-–]?\s*\d+$", "", team_name or "").strip()
    if team_name not in LOCAL_LOGO_OVERRIDES and base_name in LOCAL_LOGO_OVERRIDES:
        team_name = base_name                 # «Шайба 2» — логотип «Шайбы»
    cache_key = LOCAL_LOGO_OVERRIDES.get(team_name) or logo_url
    if cache_key is None:
        return None
    if cache_key in LOGO_CACHE:
        return LOGO_CACHE[cache_key]

    logo = None
    local_filename = LOCAL_LOGO_OVERRIDES.get(team_name)
    try:
        if local_filename:
            logo = Image.open(LOCAL_LOGOS_DIR / local_filename).convert("RGBA")
        elif logo_url:
            import io
            logo = Image.open(io.BytesIO(_logo_bytes(logo_url))).convert("RGBA")   # с диска, если уже скачан
        if logo is not None:
            logo = logo.resize((LOGO_SIZE, LOGO_SIZE), Image.LANCZOS)
    except Exception:
        logo = None

    LOGO_CACHE[cache_key] = logo
    return logo


def _countdown_day():
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Europe/Moscow")).date()
    return today.isoformat() if today.month == 12 else None


def _refresh_countdown(entry, state_key, title, state, dry_run):
    """Reuse the last verified rows if the source is down. Never repost stale media."""
    import festive
    day = _countdown_day()
    fp = json.loads(entry.get("fingerprint") or "{}")
    if not day or fp.get("countdown_day") == day or dry_run:
        return
    paths = _table_images(entry, state_key)
    if not paths or not all(_table_raw_path(p).exists() for p in paths):
        raise RuntimeError("Нет исходных изображений таблицы")
    ids = entry.get("message_ids") or [entry["message_id"]]
    for i, (mid, path) in enumerate(zip(ids, paths)):
        raw = _table_raw_path(path)
        with Image.open(raw) as image:
            photo = festive.overlay(image.convert("RGB"), date=datetime.fromisoformat(day).date())
            tmp = path.with_suffix(".countdown.png")
            photo.save(tmp)
            tmp.replace(path)
            header_h = round(image.width * 260 / 1200)
        if _festive_anim_on():
            _build_table_mp4(raw, _table_mp4_path(path), header_h)
        edit_photo(mid, path, caption=title if i == 0 else "")
    fp["countdown_day"] = day
    entry["fingerprint"] = json.dumps(fp, ensure_ascii=False, sort_keys=True)
    save_state(state)


def _festive_now():
    try:
        import festive
        return festive.in_season()
    except Exception:
        return False


# FESTIVE_TABLE_ANIM — в сезон таблица уходит роликом, как баннеры расписания.
def _festive_anim_on():
    """Сезон идёт и можно собирать ролики (imageio, imageio-ffmpeg, numpy)."""
    try:
        import festive
        return bool(festive.in_season() and festive.can_animate())
    except Exception:
        return False


def _table_mp4_path(image_path):
    p = Path(str(image_path))
    return p.with_name(p.stem + "_ny.mp4")


def _table_raw_path(image_path):
    p = Path(str(image_path))
    return p.with_name(p.stem + "_raw.png")


def _build_table_mp4(raw_png, out_mp4, header_h):
    """Ролик из таблицы с «голой» шапкой: гирлянду и снег рисует festive.animate,
    только в полосе шапки (snow_h = низ шапки) — строки и текст не трогаются.
    Любая ошибка — None, остаётся обычная картинка."""
    try:
        import festive
        from datetime import datetime as _dt
        tmp = Path(str(out_mp4)[:-4] + ".tmp.mp4")
        with Image.open(raw_png) as im:
            festive.animate(im.convert("RGB"), str(tmp), snow_h=int(header_h),
                            date_label=f"{_dt.now():%d.%m.%Y}")
        import os
        os.replace(tmp, out_mp4)
        return out_mp4
    except Exception as e:
        print(f"[WARN] Ролик таблицы не собрался ({e}) — будет картинка")
        try:
            Path(str(out_mp4)).unlink()
        except OSError:
            pass
        return None


def draw_standings_image(title, by_group, out_path):
    """Турнирная таблица в стиле «Табло». Размер всегда 1280×1440."""
    import os
    from datetime import datetime as _dt
    from PIL import ImageFilter
    import generate_banner_v3 as _tb

    S = 2
    W, H = 1280, 1440
    BG, PANEL, PANEL2, EDGE = (8, 11, 18), (17, 21, 31), (13, 17, 26), (48, 56, 74)
    TEXT, MUTED, AMBER = (240, 244, 250), (140, 152, 176), (255, 200, 50)
    fb = lambda s: ImageFont.truetype(FONT_BOLD_PATH, int(s * S))
    fr = lambda s: ImageFont.truetype(FONT_PATH, int(s * S))

    def led(d, text, x, y, cell, color):
        for ch in text:
            for r, row in enumerate(_tb.GLYPHS[ch]):
                for c, bit in enumerate(row):
                    if bit == "1":
                        d.ellipse([x + c * cell, y + r * cell, x + c * cell + cell * 0.84, y + r * cell + cell * 0.84],
                                  fill=color)
            x += cell * 6.2
    led_w = lambda text, cell: len(text) * cell * 6.2 - cell * 1.2

    # --- какой баннер в шапке
    year_m = re.search(r"(20\d\d)", title)
    year = year_m.group(1) if year_m else ""
    groups = [g for g in by_group if by_group[g]]
    first_group = groups[0] if groups else None
    letter_m = re.search(r"([АБAB])\s*$", str(first_group or ""))
    letter = {"А": "a", "A": "a", "Б": "b", "B": "b"}.get(letter_m.group(1) if letter_m else "", "")
    banners = Path(__file__).parent / "banners"
    candidates = ([f"{year}_cup.png"] if ("ФЕДЕРАЦ" in title.upper() or year in ("2016", "2017", "2018")) else
                  [f"{year}_group{letter}_champ.png", f"{year}_champ.png", f"{year}_groupa_champ.png"])
    banner = next((banners / n for n in candidates if (banners / n).exists() and n), None)
    fest_banner = banner
    try:
        import festive
        fest_banner = festive.season_banner(banner, datetime.now().strftime("%d.%m.%Y"))       # в праздники — с гирляндой
    except Exception:
        pass
    # В сезон с роликом шапку рисуем «голой» (иначе двойная гирлянда): гирлянду даёт
    # festive.animate; в PNG-статике (запасной вариант) шапка с гирляндой подставляется в конце.
    anim = bool(banner) and fest_banner != banner and _festive_anim_on()
    if not anim:
        banner = fest_banner

    img = Image.new("RGBA", (W * S, H * S), BG + (255,))
    if banner:
        b = Image.open(banner).convert("RGB")
        hdr = b.resize((W * S, int(b.height * W * S / b.width)), Image.LANCZOS)
        img.paste(hdr, (0, 0))
        y = hdr.height
        header_h = hdr.height // S
    else:
        y = 40 * S
        header_h = 40
    d = ImageDraw.Draw(img)
    group_label = ""
    if first_group and len(groups) == 1:
        g = str(first_group).strip()
        group_label = g if g.lower().startswith(("группа", "за ")) else f"группа {g}"
    d.text((36 * S, y + 40 * S), "ТУРНИРНАЯ ТАБЛИЦА", font=fb(32), fill=AMBER, anchor="lm")
    d.text((W * S - 36 * S, y + 40 * S), "  ·  ".join(x for x in (group_label, f"на {_dt.now():%d.%m}") if x),
           font=fr(22), fill=MUTED, anchor="rm")
    y += 84 * S
    cols = [("И", 880), ("В", 960), ("П", 1040), ("О", 1170)]
    for name, x in cols:
        d.text((x * S, y + 16 * S), name, font=fb(18), fill=MUTED, anchor="mm")
    y += 36 * S

    rows = []
    for g in groups:
        if len(groups) > 1:
            rows.append(("group", g))
        rows += [("team", t) for t in by_group[g]]
    area_top, area_bottom = y, (H - 50) * S
    n = max(1, len(rows))
    rh = min((area_bottom - area_top) // n, 118 * S)
    y = area_top + ((area_bottom - area_top) - rh * n) // 2
    scale = rh / (72 * S)
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    lit = []
    i = 0
    for kind, item in rows:
        if kind == "group":
            d.text((36 * S, y + rh // 2), str(item).upper(), font=fb(min(26, 22 * scale)), fill=AMBER, anchor="lm")
            y += rh
            i = 0
            continue
        t = item
        top, bot = y + 4 * S, y + rh - 4 * S
        mid = (top + bot) // 2
        leader = t.get("rank") == 1
        d.rounded_rectangle([20 * S, top, W * S - 20 * S, bot], radius=12 * S, fill=PANEL if i % 2 == 0 else PANEL2,
                            outline=AMBER if leader else EDGE, width=(3 if leader else 1) * S)
        cell = min(6, max(3, int(5 * scale))) * S
        rank = str(t.get("rank", ""))
        if rank.isdigit():
            led(d, rank, 72 * S - led_w(rank, cell) / 2, mid - 3.5 * cell, cell, AMBER)
        lg = int(min(56, 46 * scale)) * S
        logo = _get_logo_image(t["team"], t.get("logo_url"))
        if logo is not None:
            logo = logo.copy()
            logo.thumbnail((lg, lg), Image.LANCZOS)
            img.alpha_composite(logo.convert("RGBA"), (120 * S + (lg - logo.width) // 2, mid - logo.height // 2))
        name = display_team_name(t["team"]).upper()
        name_x = 120 * S + lg + 18 * S
        size = min(30, 24 * scale)
        while size > 14 and d.textlength(name, font=fb(size)) > (cols[0][1] - 50) * S - name_x:
            size -= 1
        d.text((name_x, mid), name, font=fb(size), fill=TEXT, anchor="lm")
        losses = t.get("losses", 0) + t.get("losses_ot", 0) + t.get("losses_so", 0)
        for (cname, x), v in zip(cols[:3], (t.get("games", 0), t.get("wins", 0), losses)):
            d.text((x * S, mid), str(v), font=fr(min(28, 22 * scale)), fill=TEXT, anchor="mm")
        pc = min(7, max(3, int(5.5 * scale))) * S
        ps = str(t.get("points", 0))
        if ps.isdigit():
            px = min(cols[3][1] * S - led_w(ps, pc) / 2, (W - 44) * S - led_w(ps, pc))
            led(gd, ps, px, mid - 3.5 * pc, pc, (255, 160, 0, 170))
            lit.append((ps, px, mid - 3.5 * pc, pc))
        y += rh
        i += 1
    d.text((W * S - 36 * S, H * S - 24 * S), "fhspb.ru  ·  spb.fhr.ru", font=fr(18), fill=MUTED, anchor="rm")
    img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(8 * S)))
    d = ImageDraw.Draw(img)
    for ps, px, py, pc in lit:          # очки поверх свечения — чёткие
        led(d, ps, px, py, pc, AMBER)
    IMAGES_DIR.mkdir(exist_ok=True)
    raw_path, mp4_path = _table_raw_path(out_path), _table_mp4_path(out_path)
    if anim:
        # таблица с «голой» шапкой — исходник ролика; в основной PNG кладём шапку с гирляндой
        img.convert("RGB").resize((W, H), Image.LANCZOS).save(raw_path, format="PNG")
        try:
            fh = Image.open(fest_banner).convert("RGB")
            img.paste(fh.resize(hdr.size, Image.LANCZOS), (0, 0))
        except Exception:
            pass
    else:
        for stale in (raw_path, mp4_path):               # не сезон — старый ролик не нужен
            try:
                stale.unlink()
            except OSError:
                pass
    img = img.convert("RGB").resize((W, H), Image.LANCZOS)
    tmp_path = f"{out_path}.tmp"
    img.save(tmp_path, format="PNG")
    os.replace(tmp_path, out_path)
    if anim:
        _build_table_mp4(raw_path, mp4_path, header_h)
    return out_path


# ------------------- TELEGRAM -------------------

def pin_message(message_id):
    """Закрепляет сообщение в теме — вызывается один раз, при создании
    НОВОГО поста турнирной таблицы (при последующих обновлениях того же
    сообщения закрепление сохраняется само, повторно закреплять не нужно).
    Ошибку не считаем критичной — если закрепить не удалось (например, у
    бота нет прав), сам пост уже отправлен и это не мешает работе."""
    try:
        resp = _tg_post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/pinChatMessage",
            data={"chat_id": TG_CHAT_ID, "message_id": message_id, "disable_notification": True},
            timeout=15,
        )
        result = resp.json()
        if not result.get("ok"):
            print(f"[WARN] Не удалось закрепить сообщение {message_id}: {result}")
    except Exception as e:
        print(f"[WARN] Ошибка при закреплении сообщения {message_id}: {e}")


def _tg_post(url, data=None, files=None, timeout=30):
    """requests.post к Telegram с повтором при SSL-обрыве во время
    соединения (запрос до Telegram не дошёл, повтор безопасен)."""
    last_error = None
    for attempt in range(3):
        if files:
            for f in files.values():
                f.seek(0)
        try:
            return requests.post(url, data=data, files=files, timeout=timeout)
        except requests.exceptions.SSLError as e:
            last_error = e
            time.sleep(2 * (attempt + 1))
    raise last_error


def send_photo(topic_id, image_path, caption=""):
    with open(image_path, "rb") as photo_file:
        resp = _tg_post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendPhoto",
            data={
                "chat_id": TG_CHAT_ID,
                "message_thread_id": topic_id,
                "caption": caption,
                "parse_mode": "HTML",
                "disable_notification": True,
            },
            files={"photo": photo_file},
            timeout=30,
        )
    result = resp.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram sendPhoto error: {result}")
    return result["result"]["message_id"]




def edit_photo(message_id, image_path, caption=""):
    media = {"type": "photo", "media": "attach://photo", "caption": caption, "parse_mode": "HTML"}
    with open(image_path, "rb") as photo_file:
        resp = _tg_post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/editMessageMedia",
            data={"chat_id": TG_CHAT_ID, "message_id": message_id, "media": json.dumps(media)},
            files={"photo": photo_file},
            timeout=30,
        )
    result = resp.json()
    if not result.get("ok") and "message is not modified" not in str(result.get("description", "")):
        raise RuntimeError(f"Telegram editMessageMedia error: {result}")


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


# ================= Первенство: таблица с fhspb.ru =================
# На fhspb.ru результаты попадают в таблицу сразу после матча, а на
# spb.fhr.ru — с задержкой в дни. Цифры берём с fhspb.ru, логотипы — с
# spb.fhr.ru (там перечислены все команды, даже без сыгранных матчей).
FHSPB_PERVENSTVO = {
    "2009": [(None, 6571)],
    "2010": [(None, 6572)],
    "2011": [("А", 6573), ("Б", 6574)],
    "2012": [("А", 6575), ("Б", 6576)],
    "2013": [("А", 6577), ("Б", 6578)],
    "2014": [("А", 6579), ("Б", 6580)],
    "2015": [("А", 6581), ("Б", 6582)],
}

_FHSPB_TABLE_RE = re.compile(r'<table[^>]*id="StandingsGridView"[^>]*>(.*?)</table>', re.S)
_FHSPB_CELL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S)
_AGE_TAIL_RE = re.compile(r"\s(?:09|1[0-8])(?=(?:\s\d)?$)")


def _cell_text(raw):
    import html as _html
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", raw)).split())


def _logo_key(name):
    """Ключ для сопоставления логотипов: без регистра, кавычек, ХК/ЖХК,
    дефисов, года/возраста; номер состава сохраняется."""
    t = name.lower().replace("ё", "е")
    t = re.sub(r"[\"«»]", " ", t)
    t = re.sub(r"\b(?:19|20)\d{2}\b", " ", t)
    t = re.sub(r"\b(?:09|1[0-8])\b", " ", t)
    words = [w for w in re.split(r"[\s\-]+", t) if w and w not in ("хк", "жхк")]
    return "".join(words)


def _fhspb_display_name(name):
    """'Динамо Питер 11' -> 'Динамо Питер'; 'Красная Машина Юниор 11 2' ->
    'Красная Машина Юниор - 2'."""
    base = _AGE_TAIL_RE.sub("", name).strip()
    m = re.match(r"^(.*\D)\s(\d)$", base)
    return f"{m.group(1)} - {m.group(2)}" if m else base


def _parse_fhspb_table(table_html):
    rows = []
    for tr in re.split(r"<tr[^>]*>", table_html)[1:]:
        cells = [_cell_text(c) for c in _FHSPB_CELL_RE.findall(tr)]
        if len(cells) < 9 or not cells[0].isdigit():
            continue  # заголовок или мусор
        games, wins, draws, losses, _diff, _pen, points = cells[-7:]
        try:
            rows.append({
                "rank": int(cells[0]), "team": cells[1],
                "games": int(games), "wins": int(wins), "losses": int(losses),
                "losses_ot": 0, "losses_so": 0, "points": int(points),
            })
        except ValueError:
            continue
    rows.sort(key=lambda r: r["rank"])
    return rows


LOGO_MAP_FILE = Path(__file__).parent / "team_logos.json"
_logo_map_cache = None


class _LogoMap(dict):
    """Справочник логотипов: у состава «… 2» без своего логотипа — логотип основной команды."""
    def get(self, key, default=None):
        v = dict.get(self, key)
        if v is None and key and re.sub(r"\d+$", "", key) != key:
            v = dict.get(self, re.sub(r"\d+$", "", key))
        return v if v is not None else default


def _load_logo_map():
    global _logo_map_cache
    if _logo_map_cache is None:
        try:
            _logo_map_cache = _LogoMap(json.loads(LOGO_MAP_FILE.read_text(encoding="utf-8")))
        except Exception:
            _logo_map_cache = _LogoMap()
    return _logo_map_cache


def _remember_logos(by_group):
    """Запоминает логотипы клубов из таблицы spb.fhr.ru в общий справочник."""
    logos = _load_logo_map()
    changed = False
    for rows in (by_group or {}).values():
        for r in rows:
            url = r.get("logo_url")
            if url:
                key = _logo_key(r["team"])
                if logos.get(key) != url:
                    logos[key] = url
                    changed = True
    if changed:
        LOGO_MAP_FILE.write_text(json.dumps(logos, ensure_ascii=False, indent=2), encoding="utf-8")


def _active_standings(page):
    """Placement pools and archived preliminary pools coexist on FHSPB."""
    tables = []
    end = 0
    for match in _FHSPB_TABLE_RE.finditer(page):
        section = page[end:match.start()]
        end = match.end()
        heads = re.findall(r"<h[46]\b[^>]*>(.*?)</h[46]>", section, re.S | re.I)
        heading = _cell_text(heads[-1]).strip() if heads else ""
        places = re.fullmatch(r"За\s+(\d+)\s*[-–—]\s*(\d+)\s+мест[ао]", heading, re.I)
        group = re.fullmatch(r"Группа\s*([А-ЯA-Z0-9]+)", heading, re.I)
        span = tuple(map(int, places.groups())) if places else None
        tables.append((span, group[1] if group else None, _parse_fhspb_table(match[1])))
    pools = sorted(((span, rows) for span, _, rows in tables if span), key=lambda x: x[0])
    if not pools:
        if not tables or any(not rows for _, _, rows in tables):
            raise ValueError("Неполная таблица")
        return [(None if len(tables)==1 else group or str(i), rows)
                for i, (_, group, rows) in enumerate(tables, 1)]
    teams = set()
    result = []
    last = 0
    for (lo, hi), rows in pools:
        names = {r["team"] for r in rows}
        if (lo <= last or hi < lo or len(rows) != hi-lo+1 or
                len(names) != len(rows) or teams.intersection(names)):
            raise ValueError("Неполные или пересекающиеся группы за места")
        last = hi
        teams.update(names)
        result.append((f"За {lo}–{hi}-е места", rows))
    previous = {r["team"] for span, _, rows in tables if not span for r in rows}
    if not previous.issubset(teams):
        raise ValueError("В новом этапе отсутствуют команды")
    return result


def fhspb_pervenstvo_standings(age, spb_by_group):
    """Таблица Первенства с fhspb.ru. При любой проблеме возвращает
    исходные данные spb.fhr.ru (spb_by_group)."""
    config = FHSPB_PERVENSTVO.get(age)
    if not config:
        return spb_by_group
    logos = _load_logo_map()
    result = {}
    try:
        for label, tid in config:
            page = fetch_with_retry(f"https://fhspb.ru/Standings?TournamentID={tid}")
            for sub, rows in _active_standings(page):
                for r in rows:
                    r["logo_url"] = logos.get(_logo_key(r["team"]))
                    r["team"] = _fhspb_display_name(r["team"])
                key = label if not sub else sub if not label else (
                    f"Группа {label} · {sub}" if sub.startswith("За ") else f"{label}{sub}")
                if key in result:
                    raise ValueError(f"Повтор группы {key}")
                result[key] = rows
    except Exception as e:
        print(f"[WARN] fhspb.ru: таблица {age} не получена ({e}) — берём spb.fhr.ru")
        return spb_by_group
    if not any(result.values()):
        return spb_by_group
    return result


def send_album(topic_id, image_paths, caption=""):
    """Альбом из нескольких картинок одним постом; подпись — у первой.
    Возвращает id сообщений альбома по порядку."""
    media = [dict({"type": "photo", "media": f"attach://p{i}"},
                  **({"caption": caption, "parse_mode": "HTML"} if i == 0 else {}))
             for i in range(len(image_paths))]
    files = {f"p{i}": open(p, "rb") for i, p in enumerate(image_paths)}
    try:
        resp = _tg_post(f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMediaGroup",
                        data={"chat_id": TG_CHAT_ID, "message_thread_id": topic_id,
                              "media": json.dumps(media), "disable_notification": True},
                        files=files, timeout=60)
    finally:
        for f in files.values():
            f.close()
    result = resp.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram sendMediaGroup error: {result}")
    return [m["message_id"] for m in result["result"]]


# ----- Праздничные таблицы: ролик вместо картинки (FESTIVE_TABLE_ANIM) -----
def _table_mp4(image_path):
    """Свежий ролик таблицы (собирается вместе с PNG) — только пока идёт сезон."""
    mp4 = _table_mp4_path(image_path)
    try:
        if _festive_anim_on() and mp4.exists() and mp4.stat().st_mtime >= Path(str(image_path)).stat().st_mtime:
            return mp4
    except OSError:
        pass
    return None


def _send_animation(topic_id, mp4, caption=""):
    with open(mp4, "rb") as fh:
        resp = _tg_post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendAnimation",
            data={"chat_id": TG_CHAT_ID, "message_thread_id": topic_id, "caption": caption,
                  "parse_mode": "HTML", "disable_notification": True},
            files={"animation": fh},
            timeout=90,
        )
    result = resp.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram sendAnimation error: {result}")
    return result["result"]["message_id"]


_send_photo_still = send_photo
_edit_photo_still = edit_photo
_send_album_still = send_album


def send_photo(topic_id, image_path, caption=""):
    mp4 = _table_mp4(image_path)
    if mp4:
        try:
            return _send_animation(topic_id, mp4, caption)
        except RuntimeError as e:
            print(f"[WARN] Таблица-ролик не отправилась ({e}) — отправляю картинку")
    return _send_photo_still(topic_id, image_path, caption)


def edit_photo(message_id, image_path, caption=""):
    """Тот же пост: фото -> ролик (editMessageMedia type=animation). Если Telegram
    не принял — обновляем картинкой; удалённое сообщение — ошибка наверх, как раньше."""
    mp4 = _table_mp4(image_path)
    if mp4:
        media = {"type": "animation", "media": "attach://anim", "caption": caption, "parse_mode": "HTML"}
        with open(mp4, "rb") as fh:
            resp = _tg_post(
                f"https://api.telegram.org/bot{TG_BOT_TOKEN}/editMessageMedia",
                data={"chat_id": TG_CHAT_ID, "message_id": message_id, "media": json.dumps(media)},
                files={"anim": fh},
                timeout=90,
            )
        result = resp.json()
        desc = str(result.get("description", ""))
        if result.get("ok") or "message is not modified" in desc:
            return
        if "message to edit not found" in desc:
            raise RuntimeError(f"Telegram editMessageMedia error: {result}")
        print(f"[WARN] Таблица-ролик не обновилась ({desc}) — обновляю картинкой")
    return _edit_photo_still(message_id, image_path, caption)


def send_album(topic_id, image_paths, caption=""):
    """Несколько групп. В альбом (sendMediaGroup) ролики не кладутся — в сезон каждая
    группа уходит отдельным роликом подряд (подпись у первой); без роликов — альбом."""
    mp4s = [_table_mp4(p) for p in image_paths]
    if not all(mp4s):
        return _send_album_still(topic_id, image_paths, caption)
    ids = []
    for i, (p, mp4) in enumerate(zip(image_paths, mp4s)):
        cap = caption if i == 0 else ""
        try:
            ids.append(_send_animation(topic_id, mp4, cap))
        except RuntimeError as e:
            print(f"[WARN] Таблица-ролик не отправилась ({e}) — отправляю картинку")
            ids.append(_send_photo_still(topic_id, p, cap))
        time.sleep(0.5)
    return ids


def _table_images(entry, state_key):
    """Картинки уже нарисованной таблицы (одна или по группам) — или []."""
    ids = entry.get("message_ids") or [entry["message_id"]]
    if len(ids) > 1:
        paths = [IMAGES_DIR / f"{state_key}_{i + 1}.png" for i in range(len(ids))]
    else:
        paths = [IMAGES_DIR / f"{state_key}.png"]
    return paths if all(p.exists() for p in paths) else []


def _visible_standings(by_group):
    """Только то, что видно на картинке: без ссылок на логотипы (они меняются при тех же логотипах)."""
    keys = ("rank", "team", "games", "wins", "losses", "losses_ot", "losses_so", "points")
    return {str(g): [[r.get(k) for k in keys] + [bool(r.get("logo_url"))] for r in rows]
            for g, rows in by_group.items()}


def _republish_table(entry, state_key, age, title):
    """Публикует таблицу заново (альбом или фото), закрепляет, убирает старые сообщения."""
    paths = _table_images(entry, state_key)
    if _countdown_day() and json.loads(entry.get("fingerprint") or "{}").get("countdown_day") != _countdown_day():
        return False
    if not paths:
        return False
    old_ids = entry.get("message_ids") or [entry["message_id"]]
    ids = send_album(TOPIC_IDS[age], paths, title) if len(paths) > 1 \
        else [send_photo(TOPIC_IDS[age], paths[0], caption=title)]
    pin_message(ids[0])
    entry["message_id"], entry["message_ids"] = ids[0], ids
    for old in old_ids:
        _retire_old_table(old)
    return True


def _table_today():
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Europe/Moscow"))


def _publication_day(age, slug, entry):
    """Allow automatic creation only after results for this age and tournament."""
    now = _table_today()
    day = now.strftime("%d.%m.%Y")
    if entry and entry.get("reposted_on") == day:
        return None
    scheduled, finished = _day_progress(age, slug, day)
    if not scheduled or not finished:
        return None
    late = (now.hour, now.minute) >= (REPOST_FALLBACK_HOUR, REPOST_FALLBACK_MINUTE)
    if finished < scheduled and not late:
        return None
    return day


def _update_table(age, tournament_type, tournament_slug, year_id, state, dry_run):
    topic_id = TOPIC_IDS[age]

    by_group = fetch_standings_by_group(tournament_slug, year_id)
    _remember_logos(by_group)
    fell_back = False
    if tournament_slug == PERVENSTVO_SLUG:
        spb_data = by_group
        by_group = fhspb_pervenstvo_standings(age, by_group)
        fell_back = by_group is spb_data and age in FHSPB_PERVENSTVO
        if fell_back and state.get(f"{tournament_slug}_{year_id}", {}).get("source") == "fhspb":
            print(f"[INFO] {age}: fhspb.ru не ответил — оставляю опубликованную таблицу")
            return
    # Группы без команд (матчей ещё не было) не показываем; если пусто
    # всё — таблицу не публикуем.
    by_group = {g: s for g, s in by_group.items() if s}
    if not by_group:
        return

    title = format_standings_title(age, tournament_type)
    state_key = f"{tournament_slug}_{year_id}"
    fingerprint = json.dumps({"visible": _visible_standings(by_group), "overrides": NAME_DISPLAY_OVERRIDES,
                              "local_logos": LOCAL_LOGO_OVERRIDES, "festive": _festive_now(),
                              **({"countdown_day": _countdown_day()} if _countdown_day() else {}),
                              **({"festive_anim": 1} if _festive_anim_on() else {})},
                             ensure_ascii=False, sort_keys=True)

    groups = list(by_group)
    album = len(groups) > 1           # несколько групп — альбом, картинка на группу
    existing = state.get(state_key)
    old_ids = (existing.get("message_ids") or [existing["message_id"]]) if existing else []
    same_shape = existing is not None and len(old_ids) == (len(groups) if album else 1)

    if same_shape and existing.get("fingerprint") == fingerprint:
        return
    if same_shape and not _countdown_day() and str(existing.get("fingerprint", "")).startswith('{"data"'):
        existing["fingerprint"] = fingerprint          # переход на новый отпечаток — без перерисовки
        existing["source"] = "spb" if (fell_back or tournament_slug == KUBOK_FEDERATION_SLUG) else "fhspb"
        save_state(state)
        return
    publish_day = None
    if not same_shape:
        publish_day = _publication_day(age, tournament_slug, existing)
        if not publish_day:
            print(f"[INFO] {age}: новую таблицу откладываю до итогов игрового дня")
            return False
    label = ("НОВАЯ ТАБЛИЦА" if existing is None else
             "ОБНОВЛЕНИЕ ТАБЛИЦЫ" if same_shape else "ТАБЛИЦА ПО ГРУППАМ")
    word = "группы" if 2 <= len(groups) <= 4 else "групп"
    print(f"\n[{label}] {age} г.р. {tournament_type}" + (f" ({len(groups)} {word})" if album else ""))
    if dry_run:
        print("  (dry-run — не отправлено)")
        return

    if album:
        paths = []
        for i, g in enumerate(groups):
            path = IMAGES_DIR / f"{state_key}_{i + 1}.png"
            draw_standings_image(title, {g: by_group[g]}, path)
            paths.append(path)
    else:
        paths = [IMAGES_DIR / f"{state_key}.png"]
        draw_standings_image(title, by_group, paths[0])

    if same_shape:
        try:
            for i, (mid, path) in enumerate(zip(old_ids, paths)):
                edit_photo(mid, path, caption=title if i == 0 else "")
            existing["fingerprint"] = fingerprint
            existing["source"] = "spb" if (fell_back or tournament_slug == KUBOK_FEDERATION_SLUG) else "fhspb"
            save_state(state)
            time.sleep(1)
            return
        except RuntimeError as e:
            if "message to edit not found" not in str(e):
                raise
            publish_day = _publication_day(age, tournament_slug, existing)
            if not publish_day:
                print(f"[INFO] {age}: удалённую таблицу восстановлю после игр")
                return False

    if publish_day != _table_today().strftime("%d.%m.%Y"):
        return
    # Новая таблица, смена вида (одна картинка <-> альбом) или удалённое сообщение
    ids = send_album(topic_id, paths, title) if album else [send_photo(topic_id, paths[0], caption=title)]
    pin_message(ids[0])
    entry = {"message_id": ids[0], "message_ids": ids, "fingerprint": fingerprint,
             "source": "spb" if (fell_back or tournament_slug == KUBOK_FEDERATION_SLUG) else "fhspb"}
    entry["reposted_on"] = publish_day
    state[state_key] = entry
    save_state(state)
    for old in old_ids:
        _retire_old_table(old)
    time.sleep(1)


def main():
    import fcntl
    lock_file = open(Path(__file__).parent / "post_standings.lock", "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("[INFO] Предыдущий прогон ещё выполняется — пропускаем этот запуск.")
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not args.live and not args.dry_run:
        print("Укажите --dry-run (тест) или --live (реальная отправка)")
        sys.exit(1)

    dry_run = not args.live
    state = load_state()

    for age, year_id in PERVENSTVO_YEAR_IDS.items():
        try:
            process_tournament(age, "ПЕРВЕНСТВО", PERVENSTVO_SLUG, year_id, state, dry_run)
        except Exception as e:
            print(f"[ERROR] {age}/ПЕРВЕНСТВО: {e}")
        time.sleep(3)

    for age, year_id in KUBOK_FEDERATION_YEAR_IDS.items():
        try:
            process_tournament(age, "КУБОК ФЕДЕРАЦИИ", KUBOK_FEDERATION_SLUG, year_id, state, dry_run)
        except Exception as e:
            print(f"[ERROR] {age}/КУБОК ФЕДЕРАЦИИ: {e}")
        time.sleep(3)

    print("\nГотово.")


# ===================== Перепубликация таблицы в конце игрового дня =====================
from datetime import datetime
REPOST_FALLBACK_HOUR, REPOST_FALLBACK_MINUTE = 23, 30
KUBOK_FEDERATION_FHSPB = {"2016": [6583], "2017": [6584], "2018": [6585]}
_CHESS_MATCH_RE = re.compile(r'MatchID=(\d+)"[^>]*title="[^"]*?(\d{2}\.\d{2}\.\d{4})"')


def _fhspb_tournament_ids(age, tournament_slug):
    if tournament_slug == PERVENSTVO_SLUG:
        return [tid for _, tid in FHSPB_PERVENSTVO.get(age, [])]
    return KUBOK_FEDERATION_FHSPB.get(age, [])


def _day_progress(age, tournament_slug, day):
    """(матчей на день по расписанию, из них с результатом на fhspb.ru)."""
    tids = {str(t) for t in _fhspb_tournament_ids(age, tournament_slug)}
    if not tids:
        return 0, 0
    fixtures_file = Path(__file__).parent / "official_fixtures.json"
    try:
        fixtures = json.loads(fixtures_file.read_text(encoding="utf-8"))
    except Exception:
        return 0, 0
    scheduled = {(f["key"], f.get("age")) for f in fixtures
                 if f.get("date") == day and str(f.get("tournament_id")) in tids}
    if not scheduled:
        return 0, 0
    finished = set()
    for tid in tids:
        page = fetch_with_retry(f"https://fhspb.ru/Standings?TournamentID={tid}")
        finished.update(mid for mid, d in _CHESS_MATCH_RE.findall(page) if d == day)
    return len(scheduled), len(finished)


def _retire_old_table(message_id):
    """Удаляет старый пост таблицы; если нельзя (старше 48 ч) — снимает
    закреп и помечает, что актуальная таблица ниже."""
    base = f"https://api.telegram.org/bot{TG_BOT_TOKEN}"
    r = _tg_post(f"{base}/deleteMessage", data={"chat_id": TG_CHAT_ID, "message_id": message_id}).json()
    if r.get("ok") or "not found" in str(r.get("description", "")):
        return
    _tg_post(f"{base}/unpinChatMessage", data={"chat_id": TG_CHAT_ID, "message_id": message_id})
    _tg_post(f"{base}/editMessageCaption", data={"chat_id": TG_CHAT_ID, "message_id": message_id,
                                                 "caption": "⬇️ Таблица обновлена — актуальная ниже"})
    print(f"[INFO] Старую таблицу {message_id} удалить нельзя (старше 48 ч) — снят закреп, подпись заменена")


def _maybe_daily_repost(age, tournament_type, tournament_slug, year_id, state, dry_run, was_new):
    state_key = f"{tournament_slug}_{year_id}"
    entry = state.get(state_key)
    if not entry or was_new or not _table_images(entry, state_key):
        return
    today = _publication_day(age, tournament_slug, entry)
    if not today or today != _table_today().strftime("%d.%m.%Y"):
        return
    print(f"\n[ПЕРЕПУБЛИКАЦИЯ ТАБЛИЦЫ] {age} г.р. {tournament_type}: итоги игрового дня")
    if dry_run:
        print("  (dry-run — не отправлено)")
        return
    if _republish_table(entry, state_key, age, format_standings_title(age, tournament_type)):
        entry["reposted_on"] = today
        save_state(state)


_process_tournament_single_post = _update_table


def process_tournament(age, tournament_type, tournament_slug, year_id, state, dry_run):
    """Обычное обновление таблицы + перепубликация в конце игрового дня."""
    key = f"{tournament_slug}_{year_id}"
    was_new = key not in state
    updated = _process_tournament_single_post(age, tournament_type, tournament_slug, year_id, state, dry_run)
    if key in state and _countdown_day():
        _refresh_countdown(state[key], key, format_standings_title(age, tournament_type), state, dry_run)
    if updated is False:
        return
    try:
        _maybe_daily_repost(age, tournament_type, tournament_slug, year_id, state, dry_run, was_new)
    except Exception as e:
        print(f"[WARN] Перепубликация {age} {tournament_type}: {e}")


if __name__ == "__main__":
    main()
