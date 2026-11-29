#!/usr/bin/env python3
"""
Чтение открытых сообществ ВК без пользовательского токена.

Официальный API без ключа не работает (wall.get — error 15, video.get — error 5).
Этот модуль забирает те же данные с публичных страниц:

  * стена: HTML https://vk.com/club{id} содержит готовый ответ wall.get
    (apiPrefetchCache, первые ~10 постов). Дальше — POST al_wall.php?act=get_wall.
  * каталог видео: POST al_video.php?act=load_videos_silent (нужен limit, иначе
    ВК может отдать тысячи записей).
  * проверка «видео ещё существует»: POST al_video.php?act=show
    (payload 0 — есть, 8 / «удалена» — нет).

Форма ответа совместима с VK API 5.x, как ждёт vk_to_tg_hockey_bot.py:
стена — список постов с attachments/copy_history, каталог — список видео
с id, owner_id, title, description, date, duration, live_status.

Ограничения:
  * вёрстка и внутренние al_*-методы могут измениться;
  * ВК банит/капчит не-российские IP и слишком частые запросы;
  * live_start_time в публичных данных обычно нет; live_status для каталога
    определяется эвристикой (ссылка /live- и длительность);
  * video.get / groups.getById официально этим путём не вызываются.

Сервисный ключ приложения (бессрочный) по документации подходит для wall.get
открытых сообществ, но не для video.get (нужен ключ пользователя с правом
video, которое выдаёт поддержка). См. README в комментарии к resolve в боте.
"""
from __future__ import annotations

import argparse
import html as htmlmod
import json
import re
import time
from datetime import datetime, timezone, timedelta
from json import JSONDecoder
from typing import Optional

import requests

MSK = timezone(timedelta(hours=3))
VK_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
REQUEST_PAUSE = 0.4
CLUB_URL = "https://vk.com/club{gid}"
AL_WALL = "https://vk.com/al_wall.php"
AL_VIDEO = "https://vk.com/al_video.php"

_DATA_EXEC_RE = re.compile(r'data-exec="([^"]+)"')
_POST_ID_RE = re.compile(r'<div id="post(-?\d+)_(\d+)"', re.I)

# Сессия на процесс: cookies remixstid/remixstlid после первого захода на клуб.
_session: Optional[requests.Session] = None
_last_request_at = 0.0


def _session_get() -> requests.Session:
    global _session
    if _session is None:
        s = requests.Session()
        s.headers.update({
            "User-Agent": VK_UA,
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        })
        _session = s
    return _session


def _pause():
    global _last_request_at
    wait = REQUEST_PAUSE - (time.time() - _last_request_at)
    if wait > 0:
        time.sleep(wait)
    _last_request_at = time.time()


def _decode_response(resp: requests.Response) -> str:
    enc = resp.encoding or resp.apparent_encoding or "utf-8"
    try:
        return resp.content.decode(enc, "replace")
    except LookupError:
        return resp.content.decode("utf-8", "replace")


def _request(method: str, url: str, **kwargs) -> requests.Response:
    _pause()
    kwargs.setdefault("timeout", 25)
    sess = _session_get()
    resp = sess.request(method, url, **kwargs)
    return resp


def reset_session():
    """Сбросить cookies (после капчи или смены сети)."""
    global _session
    if _session is not None:
        _session.close()
    _session = None


def _al_headers(referer: str) -> dict:
    return {
        "X-Requested-With": "XMLHttpRequest",
        "Referer": referer,
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json, text/javascript, */*; q=0.01",
    }


def _warm_group(group_id: int) -> str:
    """Открыть страницу клуба: cookies + HTML с prefetch wall.get."""
    gid = abs(int(group_id))
    resp = _request("GET", CLUB_URL.format(gid=gid))
    return _decode_response(resp)


# -------------------- wall.get shape --------------------

def _extract_prefetch(text: str) -> list:
    """Достаёт apiPrefetchCache из HTML (может быть несколько вставок)."""
    caches = []
    pos = 0
    dec = JSONDecoder()
    while True:
        i = text.find('{"apiPrefetchCache"', pos)
        if i < 0:
            break
        try:
            obj, end = dec.raw_decode(text[i:])
        except json.JSONDecodeError:
            pos = i + 20
            continue
        cache = obj.get("apiPrefetchCache")
        if isinstance(cache, list):
            caches.extend(cache)
        pos = i + end
    return caches


def wall_items_from_club_html(text: str) -> Optional[list]:
    """Посты wall.get из prefetch на странице клуба, либо None если блока нет."""
    for ent in _extract_prefetch(text):
        if not isinstance(ent, dict):
            continue
        if ent.get("method") != "wall.get":
            continue
        resp = ent.get("response")
        if isinstance(resp, dict) and isinstance(resp.get("items"), list):
            return resp["items"]
    return None


def _parse_data_exec(raw: str) -> Optional[dict]:
    try:
        return json.loads(htmlmod.unescape(raw))
    except (json.JSONDecodeError, TypeError, ValueError):
        return None


def wall_items_from_al_html(html: str) -> list:
    """
    Разбор HTML из al_wall.php?act=get_wall: у каждого поста в data-exec
    лежит PostContentContainer/init.item почти в форме объекта wall.get.
    Репост: основной пост сообщества + вложенная запись → copy_history.
    """
    posts = []
    matches = list(_POST_ID_RE.finditer(html))
    for idx, m in enumerate(matches):
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(html)
        chunk = html[start:end]
        owner_id, post_id = int(m.group(1)), int(m.group(2))
        containers = []
        date_fallback = None
        for raw in _DATA_EXEC_RE.findall(chunk):
            obj = _parse_data_exec(raw)
            if not obj:
                continue
            date_block = obj.get("PostDateBlock/init")
            if isinstance(date_block, dict) and isinstance(date_block.get("date"), int):
                date_fallback = date_block["date"]
            inner = obj.get("PostContentContainer/init")
            if isinstance(inner, dict) and isinstance(inner.get("item"), dict):
                containers.append(inner["item"])
        main = None
        others = []
        for item in containers:
            if int(item.get("owner_id") or 0) == owner_id and int(item.get("id") or 0) == post_id:
                main = item
            else:
                others.append(item)
        if main is None:
            # Нет «своего» item — собираем каркас, вложения берём из вложенных.
            main = {
                "id": post_id,
                "owner_id": owner_id,
                "from_id": owner_id,
                "date": date_fallback or (others[0].get("date") if others else 0),
                "post_type": "post",
                "text": "",
                "attachments": [],
            }
        if date_fallback and not main.get("date"):
            main["date"] = date_fallback
        if others and not main.get("copy_history"):
            main["copy_history"] = others
        elif others and isinstance(main.get("copy_history"), list):
            have = {(h.get("owner_id"), h.get("id")) for h in main["copy_history"] if isinstance(h, dict)}
            for h in others:
                if (h.get("owner_id"), h.get("id")) not in have:
                    main["copy_history"].append(h)
        posts.append(main)
    return posts


def _al_json(url: str, data: dict, referer: str) -> Optional[dict]:
    resp = _request("POST", url, data=data, headers=_al_headers(referer))
    ctype = (resp.headers.get("content-type") or "").lower()
    if "json" not in ctype and not resp.content[:1] in (b"{", b"["):
        return None
    try:
        return resp.json()
    except ValueError:
        # Иногда charset windows-1251 и json() спотыкается — пробуем вручную.
        try:
            return json.loads(_decode_response(resp))
        except ValueError:
            return None


def _payload_ok(data: Optional[dict]) -> bool:
    if not data or "payload" not in data:
        return False
    p0 = data["payload"][0] if data["payload"] else None
    return p0 == 0 or p0 == "0"


def _al_wall_page(group_id: int, offset: int) -> list:
    gid = abs(int(group_id))
    owner = -gid
    data = _al_json(
        AL_WALL,
        {"act": "get_wall", "owner_id": owner, "offset": int(offset), "type": "own", "al": 1},
        referer=CLUB_URL.format(gid=gid),
    )
    if not _payload_ok(data):
        return []
    inner = data["payload"][1]
    html = inner[0] if isinstance(inner, list) and inner else ""
    if not isinstance(html, str):
        return []
    return wall_items_from_al_html(html)


def _unescape_fields(obj):
    """Декодирует HTML-сущности в title/description/text (в т.ч. вложенные видео)."""
    if isinstance(obj, dict):
        for k in ("title", "description", "text"):
            if isinstance(obj.get(k), str):
                obj[k] = htmlmod.unescape(obj[k])
        for v in obj.values():
            _unescape_fields(v)
    elif isinstance(obj, list):
        for v in obj:
            _unescape_fields(v)
    return obj


def vk_get_wall_posts(group_id: int, count: int = 20) -> list:
    """Последние посты стены открытого сообщества (форма как у wall.get)."""
    gid = abs(int(group_id))
    items: list = []
    seen = set()

    def absorb(batch):
        added = 0
        for post in batch or []:
            if not isinstance(post, dict):
                continue
            key = (post.get("owner_id"), post.get("id"))
            if key in seen or post.get("id") is None:
                continue
            seen.add(key)
            items.append(post)
            added += 1
        return added

    html = ""
    try:
        html = _warm_group(gid)
        prefetch = wall_items_from_club_html(html)
        absorb(prefetch)
    except requests.RequestException as e:
        print(f"[VK public] club{gid}: не удалось открыть страницу ({type(e).__name__})")

    offset = len(items)
    # Если prefetch пуст (вёрстка изменилась / капча) — начинаем с offset=0 через al_wall.
    if offset == 0:
        offset_seq = list(range(0, max(count, 10), 10))
    else:
        offset_seq = list(range(offset, max(count, offset + 10), 10)) if offset < count else []

    for off in offset_seq:
        if len(items) >= count:
            break
        try:
            batch = _al_wall_page(gid, off)
        except requests.RequestException as e:
            print(f"[VK public] al_wall club{gid} offset={off}: {type(e).__name__}")
            break
        if not absorb(batch):
            break

    for post in items:
        _unescape_fields(post)
    return items[:count]


# -------------------- video catalog --------------------

def _parse_duration(val) -> int:
    if val is None:
        return 0
    if isinstance(val, (int, float)):
        # В silent-списке слот [4] — флаги (большие числа), длительность в [5] строкой.
        if val > 86400 * 2:
            return 0
        return int(val)
    s = str(val).strip().lower()
    if not s or s in ("live", "запись", "-", "—"):
        return 0
    parts = s.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return 0
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 1:
        return nums[0]
    return 0


def _live_status_from_href(href: str, duration: int) -> Optional[str]:
    h = (href or "").lower()
    if "live-" not in h and "/live" not in h:
        return None
    if duration <= 0:
        return "started"
    return "postlive"


def videos_from_silent_list(raw_list: list) -> list:
    """Превращает list из load_videos_silent в объекты как у video.get."""
    videos = []
    for it in raw_list or []:
        if not (isinstance(it, list) and len(it) >= 10):
            continue
        if not isinstance(it[0], int) or not isinstance(it[1], int):
            continue
        title = htmlmod.unescape(str(it[3] or ""))
        duration = _parse_duration(it[5] if len(it) > 5 else 0)
        date = it[9] if isinstance(it[9], int) else 0
        href = str(it[20]) if len(it) > 20 else ""
        thumb = it[2] if isinstance(it[2], str) else ""
        video = {
            "id": it[1],
            "owner_id": it[0],
            "title": title,
            "description": "",
            "date": date,
            "duration": duration,
            "type": "video",
        }
        status = _live_status_from_href(href, duration)
        if status:
            video["live_status"] = status
        if thumb:
            video["image"] = [{"url": thumb, "width": 0, "height": 0}]
        videos.append(video)
    return videos


def _silent_section(data: Optional[dict]) -> dict:
    if not _payload_ok(data):
        return {}
    inner = data["payload"][1]
    obj = inner[0] if isinstance(inner, list) and inner else inner
    if not isinstance(obj, dict):
        return {}
    section = obj.get("all") or obj.get("uploaded") or {}
    return section if isinstance(section, dict) else {}


def vk_get_group_videos(group_id: int, count: int = 40):
    """
    Каталог видео сообщества. При ошибке возвращает None (как API-обёртка бота),
    чтобы не принять сбой за «каталог пуст».
    """
    gid = abs(int(group_id))
    # В ответе besides видео идут служебные «карты индексов», поэтому берём с запасом.
    limit = max(int(count) * 4, 40)
    try:
        _warm_group(gid)
        data = _al_json(
            AL_VIDEO,
            {
                "act": "load_videos_silent",
                "oid": -gid,
                "offset": 0,
                "section": "all",
                "al": 1,
                "limit": limit,
            },
            referer=f"https://vk.com/videos-{gid}",
        )
    except requests.RequestException as e:
        print(f"[VK public] video catalog club{gid}: {type(e).__name__}")
        return None
    section = _silent_section(data)
    if not section:
        return None
    videos = videos_from_silent_list(section.get("list") or [])
    return videos[:count]


# -------------------- existence --------------------

def _show_payload(owner_id: int, video_id: int) -> Optional[dict]:
    data = _al_json(
        AL_VIDEO,
        {"act": "show", "video": f"{int(owner_id)}_{int(video_id)}", "al": 1},
        referer=f"https://vk.com/video{int(owner_id)}_{int(video_id)}",
    )
    return data


def video_exists_from_show(data: Optional[dict]) -> Optional[bool]:
    """
    True — видео точно есть, False — точно удалено/недоступно,
    None — не удалось понять (нужно считать существующим — безопаснее).
    """
    if not data or "payload" not in data:
        return None
    p0 = data["payload"][0]
    if p0 == 0 or p0 == "0":
        inner = data["payload"][1] if len(data["payload"]) > 1 else None
        # Успех обычно: [title, html, ..., mvData]
        if isinstance(inner, list) and inner and isinstance(inner[0], str):
            title = inner[0].strip().strip('"')
            if "недоступна" in title.lower() or "удален" in title.lower():
                return False
        return True
    # 8 — типичный код «Видеозапись недоступна, так как была удалена.»
    blob = json.dumps(data.get("payload"), ensure_ascii=False)
    if p0 in (8, "8") or "удален" in blob.lower() or "недоступна" in blob.lower():
        return False
    return None


def mvdata_to_video(mv: dict) -> dict:
    """Собирает объект video.get из mvData (act=show)."""
    oid = int(mv.get("oid") or 0)
    vid = int(mv.get("vid") or 0)
    title = htmlmod.unescape(str(mv.get("title") or ""))
    desc = htmlmod.unescape(re.sub(r"<br\s*/?>", "\n", str(mv.get("desc") or ""), flags=re.I))
    desc = re.sub(r"<[^>]+>", "", desc)
    is_live = int(mv.get("is_live") or 0)
    is_active = int(mv.get("is_active_live") or 0)
    if is_active:
        live_status = "started"
    elif is_live:
        live_status = "postlive"
    else:
        live_status = None
    video = {
        "id": vid,
        "owner_id": oid,
        "title": title,
        "description": desc,
        "duration": int(mv.get("duration") or 0),
        "type": "short_video" if mv.get("shortVideo") else "video",
    }
    # даты в mvData часто нет; иногда она в info[9] / info['9']
    info = mv.get("info")
    if isinstance(info, dict):
        date = info.get("9") or info.get(9)
        if isinstance(date, int):
            video["date"] = date
    elif isinstance(info, list) and len(info) > 9 and isinstance(info[9], int):
        video["date"] = info[9]
    if live_status:
        video["live_status"] = live_status
    return video


def vk_videos_still_exist(video_refs: list) -> set:
    """
    video_refs — список (owner_id, video_id).
    Возвращает множество video_id, которые подтверждённо существуют.
    При сомнении id оставляем (как в API-обёртке бота).
    """
    existing = set()
    if not video_refs:
        return existing
    for owner_id, vid in video_refs:
        try:
            data = _show_payload(int(owner_id), int(vid))
            verdict = video_exists_from_show(data)
        except requests.RequestException:
            verdict = None
        if verdict is False:
            continue
        existing.add(int(vid))
    return existing


# -------------------- CLI dry-run --------------------

def _fmt_ts(ts) -> str:
    if not ts:
        return "—"
    try:
        return datetime.fromtimestamp(int(ts), tz=MSK).strftime("%Y-%m-%d %H:%M MSK")
    except (OSError, ValueError, TypeError, OverflowError):
        return str(ts)


def dry_run(group_ids, wall_count=20, video_count=8) -> int:
    """Только чтение: печатает заголовки, id и даты. Возвращает 0 при успехе."""
    ok_any = False
    for gid in group_ids:
        print("=" * 72)
        print(f"club{gid}")
        posts = vk_get_wall_posts(gid, count=wall_count)
        nvid = 0
        print(f"  стена: {len(posts)} постов")
        for post in posts:
            atts = post.get("attachments") or []
            hist = post.get("copy_history") or []
            videos = [a["video"] for a in atts if a.get("type") == "video" and "video" in a]
            for h in hist:
                videos += [a["video"] for a in (h.get("attachments") or [])
                           if a.get("type") == "video" and "video" in a]
            for v in videos:
                nvid += 1
                print(
                    f"    wall video {v.get('owner_id')}_{v.get('id')}  "
                    f"{_fmt_ts(v.get('date'))}  live={v.get('live_status') or '—'}  "
                    f"{(v.get('title') or '')[:80]}"
                )
        if not posts:
            print("    (посты не получены)")
        catalog = vk_get_group_videos(gid, count=video_count)
        if catalog is None:
            print("  каталог: ошибка")
        else:
            ok_any = ok_any or bool(catalog) or bool(posts)
            print(f"  каталог: {len(catalog)} видео (показаны первые {min(len(catalog), video_count)})")
            for v in catalog[:video_count]:
                print(
                    f"    catalog {v.get('owner_id')}_{v.get('id')}  "
                    f"{_fmt_ts(v.get('date'))}  live={v.get('live_status') or '—'}  "
                    f"{(v.get('title') or '')[:80]}"
                )
        if posts:
            ok_any = True
        # Существование: проверяем 1-2 id из каталога и заведомо мёртвый.
        refs = []
        if catalog:
            refs.append((catalog[0]["owner_id"], catalog[0]["id"]))
        refs.append((-abs(int(gid)), 1))
        print("  existence:", end=" ")
        got = vk_videos_still_exist(refs)
        for oid, vid in refs:
            mark = "есть" if vid in got else "нет"
            print(f"{oid}_{vid}={mark}", end="  ")
        print()
    return 0 if ok_any else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Сухой прогон публичного чтения ВК (без токена, без Telegram).")
    p.add_argument("--dry-run", nargs="+", type=int, metavar="GROUP_ID",
                   help="id сообществ без минуса, например 214108632 26864924")
    p.add_argument("--wall-count", type=int, default=20)
    p.add_argument("--video-count", type=int, default=8)
    args = p.parse_args(argv)
    if not args.dry_run:
        p.print_help()
        return 2
    return dry_run(args.dry_run, wall_count=args.wall_count, video_count=args.video_count)


if __name__ == "__main__":
    raise SystemExit(main())
