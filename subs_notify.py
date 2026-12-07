"""Подписки на команды — рассылка в личку.

1) Расписание: по каждому возрасту, где играет выбранная команда, —
   отдельное сообщение: баннер дня (тот же, что в канале) и строки матчей
   в том же виде, что в посте канала: 📺 названия (ссылка на видео VK, если
   оно уже есть), время, «▶️ Смотреть на YouTube / RUTUBE». Кнопки только
   «📣 Пост в канале» и «⚙️ Мои подписки». Входят матчи первенства, Кубка,
   Кубка России и «Территории хоккея» выбранных команд.
   По умолчанию — вечером накануне, сразу после поста в канале (после 22:00
   МСК, когда в posted_days.json появляется message_id следующего дня).
   Если поста нет к 23:30 — отправляем без кнопки «Пост в канале».
   Вечернее сообщение: «Завтра играют ваши команды»; утреннее — «Сегодня…».
   У каждого своё время (evening / 07–10). Утренним: если первая игра раньше,
   чем выбранный час + 2 ч, шлём за 2 часа до неё, но не раньше 07:00.
   Подписался позже — придёт сразу, если игры ещё впереди.
2) Старт матча: «Начался матч: …» и кнопки «▶️ Страница игры», при наличии
   трансляции — «📺 YouTube» / «📺 RuTube» / «📺 VK», и «📣 Пост в канале».
   Окно 20 минут, без повторов. Можно выключить в «Мои подписки». Ссылки
   на трансляцию читаются заново (индексы могли обновиться после расписания).

Читает файлы, которые уже ведёт бот: live_snapshot.json (матчи дня),
posted_days.json (номер поста), video_index.json / youtube_index.json /
rutube_index.json (трансляции). Сайты этот модуль не опрашивает.
Запуск вручную: python3 subs_notify.py --dry-run   (ничего не отправляет)
"""
from __future__ import annotations

import datetime as dt
import html
import os
import re
import sys
from pathlib import Path

import subs_core as core

KICK_WINDOW_MIN = 20
EARLY_LEAD_H = 2
EARLIEST_HOUR = 7
EVENING_HOUR = 22
EVENING_FALLBACK_HOUR = 23
EVENING_FALLBACK_MIN = 30
BTN_TEXT_MAX = 64          # лимит Telegram на текст inline-кнопки

JUNIOR_BANNERS = {"kubokrossii": "2011_kubokrossii.png", "territoriya15": "2012_territoriya.png",
                  "territoriya14": "2013_territoriya.png"}


def _esc(s) -> str:
    return html.escape(str(s or ""), quote=False)


def _date_of(label: str):
    try:
        d, m, y = (label or "").split()[-1].split(".")
        return dt.date(int(y), int(m), int(d))
    except (ValueError, IndexError):
        return None


def _start_of(date_label: str, time_s: str):
    day = _date_of(date_label)
    if day is None or not re.match(r"^\d{1,2}:\d{2}$", str(time_s or "").strip()):
        return None
    h, mi = map(int, str(time_s).strip().split(":"))
    return dt.datetime(day.year, day.month, day.day, h, mi)


def _keys(team: str) -> set:
    return {core.normalize(team), core.normalize_rossii(team)} - {""}


def day_when(game_date: dt.date, now: dt.datetime, mode: str,
             first_start: dt.datetime = None, has_post: bool = False):
    """Когда отправлять расписание: 'tomorrow' / 'today' или None (ещё рано).

    evening: после 22:00 накануне, если уже есть пост дня, иначе в 23:30.
    Утром в день игры — догоняем опоздавших (формулировка «Сегодня»).
    Утренний слот 07–10: в день игры; due = min(слот, первая игра − 2 ч),
    но не раньше 07:00.
    """
    if not game_date or now.date() > game_date:
        return None
    if mode == "evening":
        eve = game_date - dt.timedelta(days=1)
        if now.date() < eve:
            return None
        if now.date() == eve:
            if now.hour < EVENING_HOUR:
                return None
            fallback = (now.hour > EVENING_FALLBACK_HOUR
                        or (now.hour == EVENING_FALLBACK_HOUR
                            and now.minute >= EVENING_FALLBACK_MIN))
            if has_post or fallback:
                return "tomorrow"
            return None
        return "today"
    if now.date() != game_date:
        return None
    try:
        hour = int(mode)
    except (TypeError, ValueError):
        hour = 9
    hour = min(10, max(EARLIEST_HOUR, hour))
    chosen = dt.datetime.combine(game_date, dt.time(hour, 0))
    due = chosen
    if first_start:
        due = min(due, first_start - dt.timedelta(hours=EARLY_LEAD_H))
    floor = dt.datetime.combine(game_date, dt.time(EARLIEST_HOUR, 0))
    due = max(due, floor)
    if now < due:
        return None
    return "today"


def _has_post(items, posted) -> bool:
    return any((posted.get(it[0]) or {}).get("message_id") for it in items)


def _post_url(topic_id, message_id) -> str:
    if topic_id:
        return f"https://t.me/{core.CHANNEL_USERNAME}/{topic_id}/{message_id}"
    return f"https://t.me/{core.CHANNEL_USERNAME}/{message_id}"


def _match_url(m: dict, spb_lookup: dict) -> str:
    """Онлайн/протокол spb.fhr.ru, если матч там найден, иначе страница fhspb.ru."""
    d = _date_of(m.get("date") or "")
    if d and spb_lookup:
        k1, k2 = sorted([core.normalize(m.get("team1")), core.normalize(m.get("team2"))])
        hit = spb_lookup.get(f"{d.strftime('%d.%m.%Y')}::{k1}|{k2}")
        if hit and hit.get("game_url"):
            return hit["game_url"]
    return m.get("protocol_url") or ""


def _clip(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else (text[: max(0, n - 1)].rstrip() + "…")


def match_button_text(time_s, team1, team2) -> str:
    """«▶️ 12:00 Динамо Питер — Северсталь», не длиннее BTN_TEXT_MAX."""
    t = time_s or "--:--"
    a, b = core.display(team1), core.display(team2)
    prefix, sep = f"▶️ {t} ", " — "
    raw = prefix + a + sep + b
    if len(raw) <= BTN_TEXT_MAX:
        return raw
    budget = BTN_TEXT_MAX - len(prefix) - len(sep)
    if budget < 4:
        return _clip(raw, BTN_TEXT_MAX)
    left = max(2, budget // 2)
    return prefix + _clip(a, left) + sep + _clip(b, budget - left)


def _fit(lines, limit=1020):
    """Подпись не длиннее лимита Telegram, обрезка только по целым строкам (теги не рвутся)."""
    tail = "\n…остальные матчи — в посте канала"
    out = []
    for l in lines:
        if len("\n".join(out + [l])) + len(tail) > limit:
            return "\n".join(out) + tail
        out.append(l)
    return "\n".join(out)


class Notifier:
    def __init__(self, tg: core.TG, base: Path = None, dry_run: bool = False):
        self.tg = tg
        self.base = Path(base or core.BASE)
        self.store = core.Store(self.base)
        self.sent_state = core.SentState(self.base)
        self.dry_run = dry_run
        self.outbox = []          # для --dry-run и самотеста
        self.streams = core.StreamIndex(self.base)

    # ---------- данные дня ----------
    def todays(self, today: dt.date) -> dict:
        """возраст -> [(state_key, entry, match, турнир)] на сегодня."""
        out = {}
        for sk, e in core.load_snapshot(self.base).items():
            if _date_of(e.get("date_label") or "") != today:
                continue
            age, group, label = core.tournament_of(sk, e)
            if not age:
                continue
            for m in e.get("matches") or []:
                out.setdefault(age, []).append((sk, e, m, label, group))
        for age in out:
            out[age].sort(key=lambda x: (x[2].get("time") or "99:99"))
        return out

    # ---------- картинка ----------
    def day_image(self, sk: str, e: dict, group: str, any_started: bool):
        """(путь, 'photo'|'animation'). Берём анонс-баннер дня (announce_images/<ключ>.png —
        тот, что уходит в канал до начала игр: расписание + аналитика, без имён).
        Никогда не берём results_images и *_mixed.png: там авторы голов (имена детей).
        Нет анонса — баннер турнира (в сезон — праздничный)."""
        safe = re.sub(r"[^0-9A-Za-z_.-]", "_", sk)
        img = None
        p = self.base / "announce_images" / f"{safe}.png"
        if p.exists():
            img = p
        if img is None:
            img = self._base_banner(sk, e, group)
            if img is not None:
                try:
                    sys.path.insert(0, str(self.base)) if str(self.base) not in sys.path else None
                    import festive
                    img = Path(str(festive.season_banner(img, e.get("date_label"))))
                except Exception:
                    pass
        if img is None or not img.exists():
            return None, None
        mp4 = self.base / "results_images" / f"{img.stem}_ny.mp4"
        if mp4.exists() and mp4.stat().st_mtime >= img.stat().st_mtime:
            return mp4, "animation"
        return img, "photo"

    def _base_banner(self, sk, e, group):
        head = str(sk).split("_", 1)[0]
        banners = self.base / "banners"
        for key, fn in JUNIOR_BANNERS.items():
            if str(sk).startswith(key + "_"):
                return banners / fn
        age, _g, _l = core.tournament_of(sk, e)
        if head in core.CUP_TIDS:
            return banners / f"{age}_cup.png"
        suffix = {"А": "_groupa", "Б": "_groupb"}.get(group, "")
        return banners / f"{age}{suffix}_champ.png"

    # ---------- тексты ----------
    @staticmethod
    def _team(name, mine: set) -> str:
        """Имя как в расписании (с годом), выбранная команда — жирным."""
        disp = _esc(name or "")
        return f"<b>{disp}</b>" if _keys(name) & mine else disp

    def _streams(self, date_label, m, e, sk) -> dict:
        age = (e or {}).get("age")
        return self.streams.lookup(date_label or m.get("date") or "",
                                   m.get("team1"), m.get("team2"),
                                   age, core.is_rossii_entry(sk, e))

    def _match_lines(self, m, mine, streams) -> list:
        """Строки одного матча — как format_caption в канале (без счёта и голов)."""
        names = f"{self._team(m.get('team1'), mine)} - {self._team(m.get('team2'), mine)}"
        vk, yt, rt = streams.get("vk"), streams.get("youtube"), streams.get("rutube")
        ico_vk = core.stream_icon(self.base, "vk", "📺")
        if vk:
            team_line = f"{ico_vk} <a href=\"{_esc(vk)}\">{names}</a>"
        else:
            team_line = f"📺 {names}"
        lines = [team_line, f"🕐 {_esc(m.get('time') or '--:--')}"]
        if yt:
            lines.append(f"{core.stream_icon(self.base, 'youtube', '▶️')} "
                         f"<a href=\"{_esc(yt)}\">Смотреть на YouTube</a>")
        if rt:
            lines.append(f"{core.stream_icon(self.base, 'rutube', '▶️')} "
                         f"<a href=\"{_esc(rt)}\">Смотреть на RUTUBE</a>")
        return lines

    def day_message(self, age, items, posted, mine, when="today", kickoff=True):
        first = items[0]
        day = _date_of(first[2].get("date") or first[1].get("date_label"))
        wd = (first[1].get("date_label") or "").split()[0] if len((first[1].get("date_label") or "").split()) > 1 else ""
        title = "Завтра играют ваши команды" if when == "tomorrow" else "Сегодня играют ваши команды"
        lines = [f"🏒 <b>{title} · {age} г.р.</b>",
                 f"{wd} {day.strftime('%d.%m') if day else ''}".strip()]
        last_label = None
        seen_posts, post_btns, buttons = set(), [], []
        for sk, e, m, label, group in items:
            if label != last_label:
                lines.append(f"\n<b>{_esc(label or 'Матчи дня')}</b>")
                last_label = label
            date_label = m.get("date") or e.get("date_label")
            lines.extend(self._match_lines(m, mine, self._streams(date_label, m, e, sk)))
            post = posted.get(sk) or {}
            if post.get("message_id") and sk not in seen_posts and len(post_btns) < 3:
                seen_posts.add(sk)
                post_btns.append((label, _post_url(e.get("topic_id"), post["message_id"])))
        if len(post_btns) == 1:
            buttons.append([{"text": "📣 Пост в канале", "url": post_btns[0][1]}])
        else:
            for label, url in post_btns:
                buttons.append([{"text": f"📣 {label}" if label else "📣 Пост в канале", "url": url}])
        if kickoff:
            lines.append("\nВ начале матча пришлю уведомление.")
        buttons.append([{"text": "⚙️ Мои подписки", "callback_data": "s:home"}])
        return _fit(lines), {"inline_keyboard": buttons}

    def kick_buttons(self, age, sk, e, m, posted) -> list:
        """По одной кнопке в ряд: страница игры, трансляции, пост канала."""
        rows = []
        page = _match_url(m, e.get("spb_lookup") or {})
        if page:
            rows.append([{"text": "▶️ Страница игры", "url": page}])
        date_label = m.get("date") or e.get("date_label")
        st = self._streams(date_label, m, e, sk)
        for key, title in (("youtube", "📺 YouTube"), ("rutube", "📺 RuTube"), ("vk", "📺 VK")):
            if st.get(key):
                rows.append([{"text": title, "url": st[key]}])
        post = posted.get(sk) or {}
        if post.get("message_id"):
            rows.append([{"text": "📣 Пост в канале",
                          "url": _post_url(e.get("topic_id"), post["message_id"])}])
        return rows

    def kick_message(self, age, sk, e, m, label, posted, mine):
        t1, t2 = self._team(m.get("team1"), mine), self._team(m.get("team2"), mine)
        text = (f"🔴 <b>Начался матч</b>\n{t1} — {t2}\n"
                f"{age} г.р. · {_esc(label)} · {_esc(m.get('time'))}")
        rows = self.kick_buttons(age, sk, e, m, posted)
        return text, {"inline_keyboard": rows} if rows else None

    # ---------- отправка ----------
    def _send(self, chat_id, kind, text, kb, media=None, sent=None):
        rec = {"chat_id": chat_id, "kind": kind, "text": text, "kb": kb,
               "media": str(media[0]) if media else None, "media_kind": media[1] if media else None}
        self.outbox.append(rec)
        if self.dry_run:
            return True
        try:
            if media:
                path, mkind = media
                st = path.stat()
                fkey = f"{path.name}|{int(st.st_mtime)}|{st.st_size}|{mkind}"
                field = "animation" if mkind == "animation" else "photo"
                method = "sendAnimation" if mkind == "animation" else "sendPhoto"
                data = {"chat_id": chat_id, "caption": text, "parse_mode": "HTML"}
                if kb:
                    data["reply_markup"] = kb
                fid = (sent or {}).get("fid", {}).get(fkey)
                if fid:
                    data[field] = fid
                    res = self.tg.call(method, data, per_chat=True)
                else:
                    with open(path, "rb") as fh:
                        res = self.tg.call(method, data, files={field: fh}, per_chat=True, timeout=60)
                    try:
                        obj = res.get(field) or {}
                        fid = obj[-1]["file_id"] if isinstance(obj, list) else obj.get("file_id")
                        if fid and sent is not None:
                            sent["fid"][fkey] = fid
                    except Exception:
                        pass
            else:
                data = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                        "disable_web_page_preview": True}
                if kb:
                    data["reply_markup"] = kb
                self.tg.call("sendMessage", data, per_chat=True)
            return True
        except core.TGError as e:
            if e.blocked:
                self.store.set_inactive(chat_id)
                core.log("чат недоступен (бот заблокирован) — подписки на паузе")
                return "blocked"
            core.log(f"не отправлено ({kind}): {e}")
            return False

    # ---------- прогон ----------
    def _pick_day_image(self, items, any_started: bool):
        """Баннер анонса любого матча пачки, иначе баннер первого турнира."""
        fallback = None
        for sk, e, _m, _label, group in items:
            img = self.day_image(sk, e, group, any_started)
            if not img[0]:
                continue
            if fallback is None:
                fallback = img
            if "announce_images" in str(img[0]):
                return img
        return fallback or (None, None)

    def tick(self, now: dt.datetime = None) -> dict:
        now = now or core.moscow_now()
        today = now.date()
        tomorrow = today + dt.timedelta(days=1)
        default_mode = core.default_notify_mode(self.base)
        stats = {"day": 0, "kick": 0, "blocked": 0}
        chats = self.store.active_chats()
        if not chats:
            return stats
        games_today = self.todays(today)
        games_tomorrow = self.todays(tomorrow)
        if not games_today and not games_tomorrow:
            return stats
        posted = core.load_posted(self.base)
        sent = self.sent_state.load()
        changed = False
        for chat_key, c in chats.items():
            chat_id = int(chat_key) if str(chat_key).lstrip("-").isdigit() else chat_key
            chat_blocked = False
            mode = core.chat_notify(c, default_mode)
            kick_on = core.chat_kickoff(c)
            for age, sel in sorted((c.get("subs") or {}).items()):
                if chat_blocked:
                    break
                mine = set(sel)

                def _mine(pool):
                    return [it for it in pool.get(age, [])
                            if (_keys(it[2].get("team1")) | _keys(it[2].get("team2"))) & mine]

                items_today = _mine(games_today)
                # --- старт матча (только сегодня, если не выключено) ---
                if kick_on:
                    for sk, e, m, label, group in items_today:
                        st = _start_of(m.get("date") or e.get("date_label"), m.get("time"))
                        if st is None or m.get("score") or not (st <= now < st + dt.timedelta(minutes=KICK_WINDOW_MIN)):
                            continue
                        mk = m.get("match_id") or "|".join(sorted(_keys(m.get("team1")) | _keys(m.get("team2"))))
                        key = f"{chat_id}|{age}|{today.isoformat()}|{mk}"
                        if key in sent["kick"]:
                            continue
                        text, kb = self.kick_message(age, sk, e, m, label, posted, mine)
                        r = self._send(chat_id, "kick", text, kb, sent=sent)
                        if r == "blocked":
                            stats["blocked"] += 1
                            chat_blocked = True
                            break
                        if r:
                            sent["kick"][key] = now.isoformat(timespec="minutes")
                            stats["kick"] += 1
                            changed = True
                if chat_blocked:
                    break
                # --- расписание: ключ дедупа — дата ИГРЫ, не дата отправки ---
                candidates = []
                items_tmr = _mine(games_tomorrow)
                if items_tmr:
                    candidates.append((tomorrow, items_tmr))
                if items_today:
                    candidates.append((today, items_today))
                candidates = [(gd, [it for it in its if it[0] == _sk])
                              for gd, its in candidates for _sk in dict.fromkeys(it[0] for it in its)]
                for game_date, items in candidates:
                    _old_key = f"{chat_id}|{age}|{game_date.isoformat()}"
                    key = f"{_old_key}|{items[0][0]}"
                    if key in sent["day"] or _old_key in sent["day"]:
                        continue
                    starts = [s for s in (_start_of(it[2].get("date") or it[1].get("date_label"),
                                                     it[2].get("time"))
                                          for it in items) if s]
                    first = min(starts) if starts else None
                    when = day_when(game_date, now, mode, first, _has_post(items, posted))
                    if not when:
                        continue
                    if when == "today":
                        pending = [s for s in starts if s > now]
                        if starts and not pending:
                            continue              # всё уже началось — хватит уведомлений о старте
                    any_started = any(s <= now for s in starts)
                    img = self._subs_image(items, any_started)
                    text, kb = self.day_message(age, items, posted, mine, when=when, kickoff=kick_on)
                    r = self._send(chat_id, "day", text, kb, media=img if img[0] else None, sent=sent)
                    if r == "blocked":
                        stats["blocked"] += 1
                        chat_blocked = True
                        break
                    if r:
                        sent["day"][key] = now.isoformat(timespec="minutes")
                        stats["day"] += 1
                        changed = True
        if changed and not self.dry_run:
            self.sent_state.save(sent, today)
        if stats["day"] or stats["kick"] or stats["blocked"]:
            core.log(f"день игры: {stats['day']}, старт матча: {stats['kick']}, недоступно: {stats['blocked']}")
        return stats





# --- персональный баннер: только матчи выбранных команд ---
def _subs_image(self, items, any_started):
    import hashlib
    sk, e, _m, label, group = items[0]
    mine = [it[2] for it in items]
    if len(mine) >= len(e.get("matches") or []):
        return self._pick_day_image(items, any_started)
    try:
        if str(self.base) not in sys.path:
            sys.path.insert(0, str(self.base))
        import announce_hooks as ah
        if not ah.all_matches_started(mine):
            dg = hashlib.md5("|".join(sorted(f"{m.get('time')}|{m.get('team1')}|{m.get('team2')}" for m in mine)).encode()).hexdigest()[:10]
            title = (core.load_posted(self.base).get(sk) or {}).get("title") or e.get("title") or label or ""
            res = ah._announce_image(f"{sk}__subs_{dg}", self._base_banner(sk, e, group), mine,
                                     title, None, tid=ah._tid_from_key(sk, mine), spb_lookup={})
            path = res[0] if isinstance(res, tuple) else res
            if path and "__subs_" in str(path) and Path(path).exists():
                return Path(path), "photo"
    except Exception as ex:
        core.log(f"персональный баннер не собрался ({ex}) — баннер турнира")
    b = self._base_banner(sk, e, group)
    return (b, "photo") if b is not None and b.exists() else (None, None)


Notifier._subs_image = _subs_image


# --- уведомления только участникам группы ---
MEMBER_TTL, REMIND_EVERY, _MEMBER_FILE = 3600, 86400, "subscriptions_members.json"
_send_unchecked = Notifier._send


def _member_check(self, chat_id):
    import time as _t
    path = self.base / _MEMBER_FILE
    cache = core.read_json(path, {})
    rec = cache.get(str(chat_id)) or {}
    if _t.time() - rec.get("t", 0) < MEMBER_TTL:
        return rec.get("ok", True), cache, path
    try:
        r = self.tg.call("getChatMember", {"chat_id": "@" + core.CHANNEL_USERNAME, "user_id": chat_id}) or {}
        st = r.get("status")
        ok = st in ("member", "administrator", "creator") or (st == "restricted" and r.get("is_member"))
    except core.TGError as e:
        core.log(f"проверка членства не удалась ({e}) — отправляю как обычно")
        return True, cache, path
    rec.update(t=_t.time(), ok=bool(ok)); cache[str(chat_id)] = rec
    core.write_json_atomic(path, cache)
    return bool(ok), cache, path


def _send_members_only(self, chat_id, kind, text, kb, media=None, sent=None):
    import time as _t
    if self.dry_run:
        return _send_unchecked(self, chat_id, kind, text, kb, media, sent)
    ok, cache, path = _member_check(self, chat_id)
    if ok:
        return _send_unchecked(self, chat_id, kind, text, kb, media, sent)
    rec = cache.setdefault(str(chat_id), {})
    if _t.time() - rec.get("remind", 0) > REMIND_EVERY:
        url = f"https://t.me/{core.CHANNEL_USERNAME}"
        _send_unchecked(self, chat_id, "member_reminder",
                        f'Уведомления о матчах приходят только участникам группы <a href="{url}">ВСЕССЫЛКИ.СПБ</a>. '
                        "Вступите — и они включатся сами в течение часа.", None)
        rec["remind"] = _t.time(); core.write_json_atomic(path, cache)
    return False


Notifier._send = _send_members_only




# --- «Матч окончен»: счёт по матчам выбранных команд, без фамилий ---
FINAL_WINDOW_H = 6
_tick_before_final = Notifier.tick


def _final_tick(self, now=None):
    now = now or core.moscow_now()
    today = now.date()
    chats = self.store.active_chats()
    games = self.todays(today)
    if not chats or not games:
        return 0
    posted = core.load_posted(self.base)
    sent = self.sent_state.load()
    done = 0
    for chat_key, c in chats.items():
        chat_id = int(chat_key) if str(chat_key).lstrip("-").isdigit() else chat_key
        if not core.chat_kickoff(c):
            continue
        blocked = False
        for age, sel in sorted((c.get("subs") or {}).items()):
            if blocked:
                break
            mine = set(sel)
            for sk, e, m, label, group in games.get(age, []):
                if not ((_keys(m.get("team1")) | _keys(m.get("team2"))) & mine) or not m.get("score"):
                    continue
                st = _start_of(m.get("date") or e.get("date_label"), m.get("time"))
                if st is None or not (st <= now < st + dt.timedelta(hours=FINAL_WINDOW_H)):
                    continue
                mk = m.get("match_id") or "|".join(sorted(_keys(m.get("team1")) | _keys(m.get("team2"))))
                key = f"final|{chat_id}|{age}|{today.isoformat()}|{mk}"
                if key in sent["kick"]:
                    continue
                t1, t2 = core.display(m.get("team1") or ""), core.display(m.get("team2") or "")
                text = (f"🏁 <b>Матч окончен · {age} г.р.</b>\n{_esc(label or '')}\n\n"
                        f"{_esc(t1)} <b>{_esc(m['score'])}</b> {_esc(t2)}")
                rows = []
                post = posted.get(sk) or {}
                if post.get("message_id"):
                    rows.append([{"text": "📣 Пост в канале", "url": _post_url(e.get("topic_id"), post["message_id"])}])
                rows.append([{"text": "⚙️ Мои подписки", "callback_data": "s:home"}])
                r = self._send(chat_id, "final", text, {"inline_keyboard": rows}, sent=sent)
                if r == "blocked":
                    blocked = True
                    break
                if r:
                    sent["kick"][key] = now.isoformat(timespec="minutes")
                    done += 1
    if done and not self.dry_run:
        self.sent_state.save(sent, today)
    if done:
        core.log(f"матч окончен: {done}")
    return done


def _tick_with_final(self, now=None):
    stats = _tick_before_final(self, now)
    try:
        stats["final"] = _final_tick(self, now)
    except Exception as ex:
        core.log(f"уведомление «матч окончен» не отправлено: {ex}")
    return stats


Notifier._final_tick = _final_tick
Notifier.tick = _tick_with_final


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Подписки: рассылка в личку (ручной прогон)")
    ap.add_argument("--dry-run", action="store_true", help="показать, что ушло бы, без Telegram")
    ap.add_argument("--now", help="время МСК для проверки, напр. 2026-12-06T09:00")
    a = ap.parse_args(argv)
    if not a.dry_run:
        print("Ручной прогон только с --dry-run; рассылку делает бот при SUBSCRIPTIONS = True.")
        return 2
    now = dt.datetime.fromisoformat(a.now) if a.now else None
    n = Notifier(core.TG("dry"), dry_run=True)
    st = n.tick(now)
    for r in n.outbox:
        print(f"--- {r['kind']} -> чат #{abs(hash(str(r['chat_id']))) % 10000} {r['media'] or ''}\n{r['text']}\n")
    print("итог:", st)
    return 0


if __name__ == "__main__":
    sys.exit(main())
