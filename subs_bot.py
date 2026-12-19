"""Подписки на команды — диалог в личке бота (/start, кнопки).

/start -> год -> группа (если в году их несколько) -> команды (галочки) ->
«Сохранить». Можно добавить несколько возрастов, поправить или удалить.
/stop — отписаться от всего, /my — мои подписки.
callback_data начинаются с «s:», чтобы не путать с другими кнопками.
"""
from __future__ import annotations

import html

import subs_core as core

COMMANDS = ("/start", "/stop", "/my", "/subs", "/help", "/menu", "/stats")
INTRO = ("👋 Привет! Я бот группы ВСЕССЫЛКИ.СПБ — детский хоккей Санкт-Петербурга 🏒\n\n"
         "Выберите год рождения и свои команды, и я буду присылать:\n"
         "📅 расписание игр — вечером накануне или утром в день матча\n"
         "▶️ уведомление о начале матча со ссылкой на трансляцию\n"
         "🏁 результат после игры\n\n"
         "Время рассылки можно изменить в «Мои подписки».")


def _esc(s) -> str:
    return html.escape(str(s or ""), quote=False)


def _kb(rows) -> dict:
    return {"inline_keyboard": [r for r in rows if r]}


def _btn(text, data) -> dict:
    return {"text": text, "callback_data": data}


def _join_names(names: dict, limit: int = 6) -> str:
    vals = list(names.values())
    s = ", ".join(vals[:limit])
    return s + (f" и ещё {len(vals) - limit}" if len(vals) > limit else "")


def _notify_line(c: dict) -> str:
    m = core.chat_notify(c)
    if m == "evening":
        return "⏰ Вечером накануне (после 22:00), сразу после поста в канале."
    return f"⏰ В день игры около {m}:00 (МСК)."


class SubsBot:
    def __init__(self, tg: core.TG, store: core.Store = None, catalog: core.Catalog = None,
                 admin_id=None):
        self.tg = tg
        self.store = store or core.Store()
        self.catalog = catalog or core.Catalog(self.store.base)
        self.admin_id = admin_id

    # ---------- маршрутизация ----------
    def wants(self, u: dict) -> bool:
        """Это апдейт подписок? Остальное (админка, группа, inline) — не наше."""
        cq = u.get("callback_query")
        if cq:
            return str(cq.get("data") or "").startswith("s:")
        mcm = u.get("my_chat_member")
        if mcm:
            return (mcm.get("chat") or {}).get("type") == "private"
        msg = u.get("message")
        if not msg or (msg.get("chat") or {}).get("type") != "private":
            return False
        text = (msg.get("text") or "").strip()
        cmd = text.split()[0].split("@")[0].lower() if text else ""
        if cmd in COMMANDS:
            return True
        uid = (msg.get("from") or {}).get("id")
        return self.admin_id is None or str(uid) != str(self.admin_id)  # личка админа — админке

    def handle(self, u: dict) -> None:
        if u.get("callback_query"):
            return self._on_callback(u["callback_query"])
        if u.get("my_chat_member"):
            st = ((u["my_chat_member"].get("new_chat_member") or {}).get("status"))
            chat_id = (u["my_chat_member"].get("chat") or {}).get("id")
            if st in ("kicked", "left") and chat_id is not None:
                self.store.set_inactive(chat_id)
                core.log("чат заблокировал бота — подписки на паузе")
            return
        msg = u["message"]
        chat_id = msg["chat"]["id"]
        text = (msg.get("text") or "").strip()
        cmd = text.split()[0].split("@")[0].lower() if text else ""
        if cmd == "/stats" and msg["chat"].get("type") == "private":
            import annual_cards
            return annual_cards.handle(self, chat_id)
        if cmd == "/stop":
            self.store.mutate_chat(chat_id, lambda c: (c.update(subs={}, on=False), c.pop("draft", None)))
            return self._send(chat_id, "🔕 Все подписки удалены. Вернуться — /start", None)
        self.store.mutate_chat(chat_id, lambda c: (c.update(on=True), c.pop("draft", None)))
        c = self.store.chat(chat_id)
        if cmd in ("/start", "/menu") and not c.get("subs"):
            text_, kb = self.screen_years(c, intro=True)
        else:
            text_, kb = self.screen_home(c)
        self._send(chat_id, text_, kb)

    # ---------- экраны ----------
    def screen_home(self, c: dict):
        subs = c.get("subs") or {}
        if not subs:
            return self.screen_years(c, intro=True)
        lines = ["🔔 <b>Ваши подписки</b>"]
        for age in sorted(subs):
            lines.append(f"• {age} г.р.: {_esc(_join_names(subs[age]))}")
        lines.append("")
        lines.append(_notify_line(c))
        lines.append("На старте матча пришлю уведомление." if core.chat_kickoff(c)
                     else "Уведомление о старте выключено.")
        rows = []
        ages = sorted(subs)
        for i in range(0, len(ages), 2):
            rows.append([_btn(f"✏️ {a} г.р.", f"s:y:{a}") for a in ages[i:i + 2]])
        rows.insert(0, [_btn("🏒 Личная статистика и итоги года", "s:stat")])
        rows.append([_btn("➕ Добавить возраст", "s:years")])
        rows.append([_btn("⏰ Время уведомлений", "s:when")])
        kick_l = "🔔 Старт матча: вкл" if core.chat_kickoff(c) else "🔕 Старт матча: выкл"
        rows.append([_btn(kick_l, "s:kick")])
        rows.append([_btn("🔕 Отписаться от всего", "s:stop")])
        return "\n".join(lines), _kb(rows)

    def screen_years(self, c: dict, intro: bool = False):
        subs = c.get("subs") or {}
        text = (INTRO + "\n\n" if intro else "") + "<b>Выберите год рождения:</b>"
        rows, row = [], []
        for age in core.AGES:
            row.append(_btn(("✅ " if age in subs else "") + age, f"s:y:{age}"))
            if len(row) == 3:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append([_btn("🏒 Личная статистика и итоги года", "s:stat")])
        if subs:
            rows.append([_btn("‹ Мои подписки", "s:home")])
        return text, _kb(rows)

    def screen_groups(self, c: dict):
        d = c["draft"]
        picked = d.get("pick") or {}
        rows = []
        for i, g in enumerate(d["groups"]):
            n = sum(1 for k in self.catalog.teams(d["age"], g) if k in picked)
            rows.append(_btn(f"Группа {g}" + (f" · ✅{n}" if n else ""), f"s:g:{i}"))
        rows = [rows[i:i + 2] for i in range(0, len(rows), 2)]
        rows.append([_btn("‹ Назад", "s:years")])
        return f"<b>{d['age']} г.р.</b> — выберите группу:", _kb(rows)

    def screen_teams(self, c: dict):
        d = c["draft"]
        picked = d.get("pick") or {}
        names = self.catalog.teams(d["age"], d.get("group") or "")
        keys = list(names)
        d["keys"] = keys
        title = f"<b>{d['age']} г.р.</b>" + (f", группа {d['group']}" if d.get("group") else "")
        if not keys:
            return (title + "\nПока не вижу команд этого года — список появится, когда на сайте "
                    "опубликуют расписание.", _kb([[_btn("‹ Назад", "s:back")]]))
        rows, row = [], []
        for i, k in enumerate(keys):
            row.append(_btn(("✅ " if k in picked else "") + names[k], f"s:t:{i}"))
            if len(row) == 2:
                rows.append(row)
                row = []
        rows.append(row)
        n = len(picked)
        rows.append([_btn("‹ Назад", "s:back"), _btn(f"💾 Сохранить" + (f" ({n})" if n else ""), "s:save")])
        if d["age"] in (c.get("subs") or {}):
            rows.append([_btn(f"🗑 Отписаться от {d['age']} г.р.", f"s:del:{d['age']}")])
        other = [v for k, v in picked.items() if k not in names]
        tail = f"\nУже выбраны в другой группе: {_esc(', '.join(other))}." if other else ""
        return title + "\nОтметьте команды и нажмите «Сохранить»:" + tail, _kb(rows)

    def screen_saved(self, c: dict, age: str):
        names = (c.get("subs") or {}).get(age) or {}
        if names:
            text = (f"✅ Сохранено: <b>{age} г.р.</b> — {_esc(_join_names(names, 10))}.\n"
                    "Вечером накануне игры пришлю баннер с расписанием, а на старте матча — "
                    "уведомление. Время можно изменить в «Мои подписки».")
        else:
            text = f"Подписка на {age} г.р. удалена."
        rows = [[_btn("➕ Добавить ещё возраст", "s:years")], [_btn("📋 Мои подписки", "s:home")]]
        return text, _kb(rows)

    def screen_when(self, c: dict):
        cur = core.chat_notify(c, core.default_notify_mode(self.store.base))
        text = ("<b>Когда присылать расписание?</b>\n"
                "По умолчанию — вечером накануне, сразу после поста в канале (после 22:00).\n\n"
                "Утренние слоты — в день игры, по Москве. Если первая игра раньше, чем через "
                "2 часа после выбранного времени, пришлю за 2 часа до неё (не раньше 07:00).")

        def mark(mode, label):
            return ("✅ " if cur == mode else "") + label

        rows = [[_btn(mark("evening", "Вечером накануне (после 22:00)"), "s:when:evening")],
                [_btn(mark("07", "07:00"), "s:when:07"), _btn(mark("08", "08:00"), "s:when:08")],
                [_btn(mark("09", "09:00"), "s:when:09"), _btn(mark("10", "10:00"), "s:when:10")],
                [_btn("‹ Мои подписки", "s:home")]]
        return text, _kb(rows)

    # ---------- кнопки ----------
    def _on_callback(self, cq: dict) -> None:
        data = str(cq.get("data") or "")
        msg = cq.get("message") or {}
        chat = msg.get("chat") or {}
        chat_id, mid = chat.get("id"), msg.get("message_id")
        toast = None
        if chat_id is None or chat.get("type") not in (None, "private"):
            return self._answer(cq, None)
        parts = data.split(":")
        op = parts[1] if len(parts) > 1 else ""
        if op == "stat":
            if chat.get("type") != "private" or (cq.get("from") or {}).get("id") != chat_id:
                return self._answer(cq, None)
            if not _is_member(self, chat_id):
                self._answer(cq, None)
                return self._edit(chat_id, mid, *_join_screen())
            import annual_cards
            return annual_cards.handle(self, chat_id, cq)
        arg = parts[2] if len(parts) > 2 else ""
        result = {}

        def act(c):
            c["on"] = True
            d = c.get("draft")
            if op == "home":
                c.pop("draft", None)
                result["screen"] = self.screen_home(c)
            elif op == "years":
                c.pop("draft", None)
                result["screen"] = self.screen_years(c)
            elif op == "y" and arg in core.AGES:
                groups = self.catalog.groups(arg) or [""]
                c["draft"] = {"age": arg, "groups": groups, "group": None,
                              "pick": dict((c.get("subs") or {}).get(arg) or {})}
                if len(groups) > 1:
                    result["screen"] = self.screen_groups(c)
                else:
                    c["draft"]["group"] = groups[0]
                    result["screen"] = self.screen_teams(c)
            elif op == "g" and d and arg.isdigit() and int(arg) < len(d.get("groups") or []):
                d["group"] = d["groups"][int(arg)]
                result["screen"] = self.screen_teams(c)
            elif op == "t" and d and d.get("keys") is not None and arg.isdigit() and int(arg) < len(d["keys"]):
                k = d["keys"][int(arg)]
                names = self.catalog.teams(d["age"], d.get("group") or "")
                pick = d.setdefault("pick", {})
                if k in pick:
                    pick.pop(k)
                else:
                    pick[k] = names.get(k, k)
                result["screen"] = self.screen_teams(c)
            elif op == "back" and d:
                if len(d.get("groups") or []) > 1 and d.get("group") is not None:
                    d["group"] = None
                    result["screen"] = self.screen_groups(c)
                else:
                    c.pop("draft", None)
                    result["screen"] = self.screen_years(c)
            elif op == "save" and d:
                age = d["age"]
                if d.get("pick"):
                    c.setdefault("subs", {})[age] = dict(d["pick"])
                    result["toast"] = "Сохранено ✅"
                else:
                    (c.get("subs") or {}).pop(age, None)
                    result["toast"] = "Команды не выбраны"
                c.pop("draft", None)
                result["screen"] = self.screen_saved(c, age)
            elif op == "del" and arg in core.AGES:
                (c.get("subs") or {}).pop(arg, None)
                c.pop("draft", None)
                result["toast"] = f"{arg} г.р. удалён"
                result["screen"] = self.screen_home(c) if c.get("subs") else self.screen_years(c, intro=True)
            elif op == "when":
                if arg in core.NOTIFY_MODES:
                    c["notify"] = arg
                    result["toast"] = "Время сохранено"
                result["screen"] = self.screen_when(c)
            elif op == "kick":
                c["kickoff"] = not core.chat_kickoff(c)
                result["toast"] = "Старт матча: вкл" if c["kickoff"] else "Старт матча: выкл"
                result["screen"] = self.screen_home(c)
            elif op == "stop":
                c.pop("draft", None)
                result["screen"] = ("Отписаться от всех команд и возрастов?",
                                    _kb([[_btn("Да, отписаться", "s:stop!"), _btn("Отмена", "s:home")]]))
            elif op == "stop!":
                c["subs"], c["on"] = {}, False          # запись чата удаляется целиком
                c.pop("draft", None)
                result["screen"] = ("🔕 Все подписки удалены. Вернуться — /start", None)
            else:
                result["toast"] = "Меню устарело — нажмите /start"

        # Сначала гасим «часики» на кнопке, потом пишем файл и меняем экран —
        # иначе mutate (fcntl) задерживает ответ, а 1 с/чат на рассылку сюда не относится.
        self._answer(cq, None)
        self.store.mutate_chat(chat_id, act)
        if "screen" in result:
            text, kb = result["screen"]
            self._edit(chat_id, mid, text, kb)

    # ---------- Telegram ----------
    def _answer(self, cq, text):
        try:
            data = {"callback_query_id": cq.get("id")}
            if text:
                data["text"] = text
            self.tg.call("answerCallbackQuery", data)
        except core.TGError:
            pass

    def _send(self, chat_id, text, kb):
        data = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        if kb:
            data["reply_markup"] = kb
        try:
            self.tg.call("sendMessage", data)
        except core.TGError as e:
            if e.blocked:
                self.store.set_inactive(chat_id)

    def _edit(self, chat_id, mid, text, kb):
        data = {"chat_id": chat_id, "message_id": mid, "text": text, "parse_mode": "HTML",
                "disable_web_page_preview": True}
        if kb:
            data["reply_markup"] = kb
        try:
            self.tg.call("editMessageText", data)
        except core.TGError as e:
            if "not modified" in str(e):
                return
            if e.blocked:
                self.store.set_inactive(chat_id)
                return
            self._send(chat_id, text, kb)     # старое сообщение не правится — шлём новое


# --- /start: проверка участия в группе ВСЕССЫЛКИ.СПБ ---
JOIN_TEXT = ("👋 Привет! Я бот группы ВСЕССЫЛКИ.СПБ — детский хоккей Санкт-Петербурга 🏒\n\n"
             "Уведомления о матчах ваших команд приходят участникам группы.\n"
             "Вступите в группу и нажмите «Я вступил, проверить».")
_TG = {}


def _join_screen():
    url = f"https://t.me/{core.CHANNEL_USERNAME}"
    return JOIN_TEXT, _kb([[{"text": "📣 Вступить в ВСЕССЫЛКИ.СПБ", "url": url}],
                           [_btn("✅ Я вступил, проверить", "s:join")]])


def _is_member(self, user_id):
    """True — в группе (или Telegram не ответил); результат кладём в кэш рассылки."""
    import time as _t
    try:
        if "tg" not in _TG:
            from config import TG_BOT_TOKEN
            _TG["tg"] = core.TG(TG_BOT_TOKEN)
        r = _TG["tg"].call("getChatMember", {"chat_id": "@" + core.CHANNEL_USERNAME, "user_id": user_id}) or {}
        st = r.get("status")
        ok = st in ("member", "administrator", "creator") or (st == "restricted" and r.get("is_member"))
    except Exception as e:
        core.log(f"проверка участия в /start не удалась ({e}) — пускаю дальше")
        return True
    try:
        path = self.store.base / "subscriptions_members.json"
        cache = core.read_json(path, {})
        cache.setdefault(str(user_id), {}).update(t=_t.time(), ok=bool(ok))
        core.write_json_atomic(path, cache)
    except Exception:
        pass
    return bool(ok)


_SubsCls = next(v for v in list(globals().values())
                if isinstance(v, type) and hasattr(v, "screen_years") and hasattr(v, "_on_callback"))
_handle_orig = _SubsCls.handle
_callback_orig = _SubsCls._on_callback


def _handle_join(self, u):
    msg = u.get("message") or {}
    chat = msg.get("chat") or {}
    text = (msg.get("text") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text else ""
    if (cmd in ("/start", "/menu", "/stats") and chat.get("id") is not None
            and chat.get("type") in (None, "private") and not _is_member(self, chat["id"])):
        self.store.mutate_chat(chat["id"], lambda c: c.update(on=True))
        t, kb = _join_screen()
        return self._send(chat["id"], t, kb)
    return _handle_orig(self, u)


def _callback_join(self, cq):
    if str(cq.get("data") or "") != "s:join":
        return _callback_orig(self, cq)
    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    uid = (cq.get("from") or {}).get("id") or chat.get("id")
    if chat.get("id") is None:
        return self._answer(cq, None)
    if _is_member(self, uid):
        self._answer(cq, "Готово ✅")
        c = self.store.chat(chat["id"])
        t, kb = self.screen_home(c) if c.get("subs") else self.screen_years(c, intro=True)
    else:
        self._answer(cq, "Пока не вижу вас в группе — вступите и нажмите ещё раз")
        t, kb = _join_screen()
    self._edit(chat["id"], msg.get("message_id"), t, kb)


_SubsCls.handle = _handle_join
_SubsCls._on_callback = _callback_join


# --- логотип отдельным сообщением перед приветствием (новым пользователям) ---
LOGO_FILE = "welcome_logo.jpg"
_LOGO_ID_FILE = "subscriptions_logo.json"



def _seasonal_logo(base):
    """Логотип по сезону: новогодний в праздники, иначе обычный (те же файлы, что у аватарки группы)."""
    try:
        import festive
        ny = festive.in_season()
    except Exception:
        ny = False
    for f in (("group_ny.png", "group.png") if ny else ("group.png",)):
        if (base / "avatars" / f).exists():
            return base / "avatars" / f
    return base / LOGO_FILE


def _send_logo(self, chat_id):
    try:
        base = self.store.base
        logo = _seasonal_logo(base)
        if not logo.exists():
            return
        if "tg" not in _TG:
            from config import TG_BOT_TOKEN
            _TG["tg"] = core.TG(TG_BOT_TOKEN)
        st = logo.stat(); fkey = f"{int(st.st_mtime)}|{st.st_size}"
        ids = core.read_json(base / _LOGO_ID_FILE, {})
        if ids.get("key") == fkey and ids.get("file_id"):
            _TG["tg"].call("sendPhoto", {"chat_id": chat_id, "photo": ids["file_id"]})
            return
        with open(logo, "rb") as fh:
            res = _TG["tg"].call("sendPhoto", {"chat_id": chat_id}, files={"photo": fh}, timeout=60) or {}
        ph = res.get("photo") or []
        if ph:
            core.write_json_atomic(base / _LOGO_ID_FILE, {"key": fkey, "file_id": ph[-1]["file_id"]})
    except Exception as e:
        core.log(f"логотип не отправлен ({e}) — продолжаю без него")


_handle_before_logo = _SubsCls.handle


def _handle_logo(self, u):
    msg = u.get("message") or {}
    chat = msg.get("chat") or {}
    text = (msg.get("text") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text else ""
    if cmd == "/start" and text.split()[1:] == ["stats"] and chat.get("type") == "private":
        return _handle_before_logo(self, dict(u, message=dict(msg, text="/stats")))
    if (cmd in ("/start", "/menu") and chat.get("id") is not None
            and chat.get("type") in (None, "private") and not self.store.chat(chat["id"]).get("subs")):
        _send_logo(self, chat["id"])
    return _handle_before_logo(self, u)


_SubsCls.handle = _handle_logo
