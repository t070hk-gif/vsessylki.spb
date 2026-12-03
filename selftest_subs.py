#!/usr/bin/env python3
"""Самотест подписок с поддельным Telegram (сеть не нужна, токен не нужен).

Сценарий: /start -> 2011 -> группа А -> 2 команды -> Сохранить -> добавить 2012 ->
вечер накануне (2 сообщения, по возрасту, «Завтра…») -> старт матча -> без повторов; плюс
кубок / Кубок России / Территория, своё время, 23:30 без поста, смена времени без дубля,
заблокировавший бота чат (403), 429 retry_after, ранняя игра, поздняя подписка,
маршрутизация апдейтов (админка, группа, inline «Поделиться»), /stop, приватность.
Запуск: python3 selftest_subs.py [--transcript out.json] [--images папка]
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import queue
import shutil
import threading
import time
import sys
import tempfile
import types
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ["SUBS_FORCE_FLAG"] = "1"

import subs_core as core      # noqa: E402
import subs_bot               # noqa: E402
import subs_notify            # noqa: E402
import subs_runtime           # noqa: E402

D = dt.datetime
DAY = "Вс 06.12.2026"
STANDINGS = {   # spb.fhr.ru, таблицы 02.12.2026 (только названия команд)
    "2011": {"А": ["Армия СКА", "СКА", "Динамо-юниор", "КРАСНАЯ МАШИНА ЮНИОР", "СКА-СТРЕЛЬНА", "ДИНАМО",
                   "СКА-СЕРЕБРЯНЫЕ ЛЬВЫ", "ХК \"Легион\"", "Динамо-Питер", "ХК \"НЕВСКИЙ\" 2011", "СЕВЕРСТАЛЬ"],
             "Б": ["СКА-Петергоф", "ВАРЯГИ", "ГУДГОЛ", "СКА-ХКД", "Колпино", "Альфа", "СПАРТАК", "СКА-Звезда",
                   "Динамо-Форвард"]},
    "2012": {"А": ["ДИНАМО", "СКА", "СКА-СТРЕЛЬНА", "Армия СКА", "Динамо-юниор", "СКА-СЕРЕБРЯНЫЕ ЛЬВЫ",
                   "СЕВЕРСТАЛЬ", "ВАРЯГИ", "СШ № 1 МОСКОВСКОГО РАЙОНА", "СКА-Звезда", "Динамо-Питер", "ГУДГОЛ"],
             "Б": ["Колпино", "Динамо-Форвард", "СКА-Петергоф", "ХК \"Легион\"", "ХК \"НЕВСКИЙ\" 2012", "СКА-ХКД",
                   "Альфа", "ХК \"Сестрорецк\"", "СКА-Звезда 2", "Заневский молот", "СПАРТАК"]},
    "2018": {"None": ["СКА-СТРЕЛЬНА", "ДИНАМО", "ХК Невский район", "Армия СКА", "Динамо-Питер", "Альфа"]},
}
YEAR_IDS = {"2011": "24813519", "2012": "24813565", "2018": "24813594"}


def M(t, a, b, arena, mid, tid):
    return {"date": DAY, "time": t, "arena": arena, "tournament_id": str(tid), "match_id": str(mid),
            "team1": a, "team2": b, "score": None,
            "protocol_url": f"https://fhspb.ru/Match?TournamentID={tid}&MatchID={mid}"}


SNAP = {   # fhspb.ru, расписание на 06.12.2026
    f"6573_{DAY}": {"date_label": DAY, "age": "11", "topic_id": 8, "domain": "spb.fhr.ru", "spb_lookup": {},
                    "matches": [M("12:00", "Динамо Питер 11", "Северсталь 11", "НОВ", 121371, 6573),
                                M("14:30", "СКА Стрельна 11", "Динамо 11", "АСК", 121370, 6573),
                                M("15:45", "СКА Серебряные Львы 11", "Армия СКА 11", "ШУА", 121369, 6573)]},
    f"6575_{DAY}": {"date_label": DAY, "age": "12", "topic_id": 9, "domain": "spb.fhr.ru", "spb_lookup": {},
                    "matches": [M("10:15", "СКА Звезда 12", "СКА Серебряные Львы 12", "АСК", 119408, 6575),
                                M("13:00", "Динамо 12", "Варяги 12", "КАХ", 119405, 6575),
                                M("17:30", "СКА 12", "Динамо Питер 12", "ЖДН", 119407, 6575)]},
    f"6576_{DAY}": {"date_label": DAY, "age": "12", "topic_id": 9, "domain": "spb.fhr.ru", "spb_lookup": {},
                    "matches": [M("09:00", "Альфа 12", "Спартак 12", "АБГ", 119606, 6576),
                                M("13:00", "СКА Петергоф 12", "Колпино 12", "СТР", 119609, 6576)]},
    f"6566_{DAY}": {"date_label": DAY, "age": "11", "topic_id": 8, "domain": "fhspb.ru", "spb_lookup": {},
                    "matches": [M("11:00", "Динамо Питер 11", "Локомотив 11", "НОВ", 130001, 6566)]},
    f"kubokrossii_{DAY}": {"date_label": DAY, "age": "11", "topic_id": 8, "domain": "fhspb.ru", "spb_lookup": {},
                    "matches": [M("11:30", "Динамо Питер 11", "Академия Михайлова 11", "ЯР", 140001, 0)]},
    f"territoriya15_{DAY}": {"date_label": DAY, "age": "12", "topic_id": 9, "domain": "fhspb.ru", "spb_lookup": {},
                    "matches": [M("15:30", "Варяги 12", "Атлант 12", "КАХ", 150001, 0)]},
}
POSTED = {f"6573_{DAY}": {"message_id": 4321}, f"6575_{DAY}": {"message_id": 4330},
          f"6576_{DAY}": {"message_id": 4331},
          f"6566_{DAY}": {"message_id": 4340},
          f"kubokrossii_{DAY}": {"message_id": 4341},
          f"territoriya15_{DAY}": {"message_id": 4342}}


class Resp:
    def __init__(self, body, code=200):
        self._b, self.status_code = body, code

    def json(self):
        return self._b


class FakeTelegram:
    """Подменяет requests.post. Помнит вызовы (без токена), умеет 403 и 429."""

    def __init__(self):
        self.calls = []
        self.mid = 100
        self.blocked = set()
        self.fail_429_once = set()
        self.sleeps = []

    def post(self, url, data=None, files=None, timeout=None):
        method = url.rsplit("/", 1)[-1]
        assert "/bot" in url
        rec = {"method": method, "data": {k: (json.loads(v) if k == "reply_markup" else v)
                                          for k, v in (data or {}).items()},
               "file": None}
        if files:
            fh = list(files.values())[0]
            rec["file"] = getattr(fh, "name", "upload")
        if method in self.fail_429_once:
            self.fail_429_once.discard(method)
            rec["result"] = "429"
            self.calls.append(rec)
            return Resp({"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 1",
                         "parameters": {"retry_after": 1}}, 429)
        if str((data or {}).get("chat_id")) in self.blocked and method.startswith("send"):
            rec["result"] = "403"
            self.calls.append(rec)
            return Resp({"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"}, 403)
        self.calls.append(rec)
        self.mid += 1
        res = {"message_id": self.mid}
        if method == "sendPhoto":
            res["photo"] = [{"file_id": f"PHOTO_{self.mid}_s"}, {"file_id": f"PHOTO_{self.mid}"}]
        if method == "sendAnimation":
            res["animation"] = {"file_id": f"ANIM_{self.mid}"}
        if method in ("answerCallbackQuery", "editMessageText"):
            res = True
        return Resp({"ok": True, "result": res})

    def since(self, n):
        return self.calls[n:]


def make_root(images: Path = None) -> Path:
    root = Path(tempfile.mkdtemp(prefix="subs_selftest_"))
    st = {}
    for age, groups in STANDINGS.items():
        slug = core.FED_SLUG if age >= "2016" else core.PERV_SLUG
        vis = {g: [[i + 1, n, 0, 0, 0, 0, 0, 0, False] for i, n in enumerate(rows)] for g, rows in groups.items()}
        st[f"{slug}_{YEAR_IDS[age]}"] = {"message_id": 1, "fingerprint": json.dumps({"visible": vis}, ensure_ascii=False)}
    core.write_json_atomic(root / "standings_state.json", st)
    core.write_json_atomic(root / "live_snapshot.json", SNAP)
    core.write_json_atomic(root / "posted_days.json", POSTED)
    (root / "config.py").write_text("SUBSCRIPTIONS = True\n", encoding="utf-8")
    (root / "announce_images").mkdir()
    (root / "banners").mkdir()
    src = {"6573____06.12.2026.png": (images / "announce_2011.png") if images else None,
           "6575____06.12.2026.png": (images / "announce_2012.png") if images else None}
    for name, p in src.items():
        if p and p.exists():
            shutil.copyfile(p, root / "announce_images" / name)
        else:
            _png(root / "announce_images" / name)
    for name in ("2012_groupb_champ.png", "2011_groupa_champ.png", "2012_groupa_champ.png",
                 "2011_cup.png", "2011_kubokrossii.png", "2012_territoriya.png"):
        _png(root / "banners" / name)
    # трансляции: как video_index / youtube_index / rutube_index у бота
    # 12:00 2011 Динамо Питер — Северсталь: уже есть VK и YouTube (утром в подписи)
    # 13:00 2012 Динамо — Варяги: RuTube
    # 14:30 2011 СКА Стрельна — Динамо: сначала пусто, поток появится к старту
    core.write_json_atomic(root / "video_index.json", {
        "06.12.2026::динамо питер|северсталь::11": {
            "video_url": "https://vk.com/video-99334801_456241001",
            "title": "Динамо Питер 11 - Северсталь 11, 12:00, 06.12.2026",
        }
    })
    core.write_json_atomic(root / "youtube_index.json", {
        "06.12.2026::динамо питер|северсталь::11": {
            "url": "https://www.youtube.com/watch?v=dQwTest1111",
            "title": "ХК Динамо Питер 11 - ХК Северсталь 11 | 06.12.2026",
        }
    })
    core.write_json_atomic(root / "rutube_index.json", {
        "06.12.2026::варяги|динамо::12": {
            "url": "https://rutube.ru/video/abc123rutubetest/",
            "title": "ХК Динамо 12 - ХК Варяги 12 I 06.12.26",
        }
    })
    return root


def _png(path: Path):
    try:
        from PIL import Image
        Image.new("RGB", (64, 36), (20, 40, 90)).save(path)
    except Exception:
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)


class Run:
    def __init__(self, root: Path):
        self.root = root
        self.fake = FakeTelegram()
        self.tg = core.TG("123456:TEST-TOKEN", post=self.fake.post, sleep=self.fake.sleeps.append,
                          clock=lambda: 0.0)
        self.tg.GLOBAL_GAP = self.tg.CHAT_GAP = 0      # без пауз в тесте (паузы проверяются отдельно)
        self.store = core.Store(root)
        self.bot = subs_bot.SubsBot(self.tg, self.store, core.Catalog(root), admin_id=1000)
        self.notifier = subs_notify.Notifier(self.tg, root)
        self.q = queue.Queue()
        self.uid = 1
        self.last_menu = {}
        self.transcript = []

    def _upd(self, **kw):
        self.uid += 1
        return dict(update_id=self.uid, **kw)

    def dispatch(self, u):
        n0 = len(self.fake.calls)
        subs_runtime.dispatch(self.bot, self.tg.token, [u], self.q)
        out = self.fake.since(n0)
        for c in out:
            if c["method"] in ("sendMessage", "editMessageText"):
                self.last_menu[c["data"]["chat_id"]] = self.fake.mid if c["method"] == "sendMessage" \
                    else c["data"]["message_id"]
        return out

    def text(self, chat, text, uid=None, label=None):
        u = self._upd(message={"message_id": self.uid, "chat": {"id": chat, "type": "private"},
                               "from": {"id": uid or chat, "first_name": "Иван", "username": "ivan_parent"},
                               "text": text})
        out = self.dispatch(u)
        self._log(chat, label or f"пишет {text}", user=text, out=out)
        return out

    def press(self, chat, label_part, label=None):
        kb = self.current_kb(chat)
        btn = next((b for row in kb for b in row if label_part in b["text"] and "callback_data" in b), None)
        assert btn, f"нет кнопки «{label_part}» в {[b['text'] for r in kb for b in r]}"
        u = self._upd(callback_query={"id": f"cq{self.uid}", "from": {"id": chat, "first_name": "Иван"},
                                      "data": btn["callback_data"],
                                      "message": {"message_id": self.last_menu[chat],
                                                  "chat": {"id": chat, "type": "private"}}})
        out = self.dispatch(u)
        self._log(chat, label or f"жмёт «{btn['text']}»", user_btn=btn["text"], out=out)
        return out

    def current_kb(self, chat):
        for c in reversed(self.fake.calls):
            if c["data"].get("chat_id") == chat and c["method"] in ("sendMessage", "editMessageText"):
                return (c["data"].get("reply_markup") or {}).get("inline_keyboard") or []
        return []

    def tick(self, now, label):
        n0 = len(self.fake.calls)
        st = self.notifier.tick(now)
        out = self.fake.since(n0)
        self._log(None, label, out=out, now=now.isoformat(timespec="minutes"))
        return st, out

    def _log(self, chat, label, out, **kw):
        self.transcript.append({"chat": chat, "label": label, **kw,
                                "bot": [{"method": c["method"], "chat": c["data"].get("chat_id"),
                                         "text": c["data"].get("text") or c["data"].get("caption"),
                                         "kb": (c["data"].get("reply_markup") or {}).get("inline_keyboard"),
                                         "file": c["file"], "result": c.get("result")}
                                        for c in out if c["method"] != "answerCallbackQuery"]})


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("OK  ", msg)


def btn_texts(kb):
    return [b["text"] for row in (kb or []) for b in row]


def scenario(images=None):
    root = make_root(images)
    r = Run(root)
    U, V, W, X = 555, 777, 888, 999

    # --- каталог ---
    cat = core.Catalog(root)
    ok(cat.groups("2011") == ["А", "Б"], "каталог: у 2011 группы А и Б")
    ok(cat.groups("2018") == [""], "каталог: у 2018 одна группа — шаг группы пропускается")
    ok("ска стрельна" in cat.teams("2011", "А") and cat.teams("2011", "А")["ска стрельна"] == "СКА Стрельна",
       "каталог: «СКА-СТРЕЛЬНА» -> «СКА Стрельна» (как на fhspb.ru)")
    ok(cat.teams("2012", "Б").get("ска звезда 2") == "СКА Звезда 2", "каталог: второй состав различается")

    # --- /start -> 2011 -> А -> 2 команды -> Сохранить ---
    out = r.text(U, "/start")
    ok(out and out[0]["method"] == "sendMessage" and "2011" in btn_texts(out[0]["data"]["reply_markup"]["inline_keyboard"]),
       "/start: приветствие и кнопки годов")
    out = r.press(U, "2011")
    ok("Группа А" in btn_texts(out[-1]["data"]["reply_markup"]["inline_keyboard"]), "2011: выбор группы А/Б")
    out = r.press(U, "Группа А")
    names = btn_texts(out[-1]["data"]["reply_markup"]["inline_keyboard"])
    ok("СКА Стрельна" in names and "Динамо Питер" in names and len(names) >= 11, "группа А: список команд")
    r.press(U, "Динамо Питер")
    out = r.press(U, "СКА Стрельна")
    names = btn_texts(out[-1]["data"]["reply_markup"]["inline_keyboard"])
    ok("✅ СКА Стрельна" in names and "✅ Динамо Питер" in names and "💾 Сохранить (2)" in names,
       "галочки на двух командах, «Сохранить (2)»")
    out = r.press(U, "Сохранить")
    ok("Сохранено" in out[-1]["data"]["text"], "сохранено, предложено добавить ещё возраст")
    subs = r.store.chat(U)["subs"]
    ok(set(subs["2011"]) == {"ска стрельна", "динамо питер"}, "в хранилище 2011: 2 команды")

    # --- добавить 2012 ---
    r.press(U, "Добавить ещё возраст")
    r.press(U, "2012")
    r.press(U, "Группа А")
    r.press(U, "Варяги")
    r.press(U, "Сохранить")
    out = r.text(U, "/my", label="пишет /my")
    ok("2011 г.р." in out[-1]["data"]["text"] and "2012 г.р." in out[-1]["data"]["text"],
       "/my: подписки на 2011 и 2012")
    home_btns = btn_texts(out[-1]["data"]["reply_markup"]["inline_keyboard"])
    ok("⏰ Время уведомлений" in home_btns and "🔔 Старт матча: вкл" in home_btns,
       "/my: кнопки времени уведомлений и старта матча")
    ok("Вечером накануне" in out[-1]["data"]["text"], "/my: по умолчанию вечер накануне")
    ok(r.store.chat(U)["notify"] == "evening" and r.store.chat(U)["kickoff"] is True,
       "новый чат: notify=evening, kickoff=True")
    out = r.press(U, "Время уведомлений", label="экран времени уведомлений")
    when_t, when_kb = out[-1]["data"]["text"], btn_texts(out[-1]["data"]["reply_markup"]["inline_keyboard"])
    ok("Когда присылать расписание" in when_t and "✅ Вечером накануне (после 22:00)" in when_kb
       and "07:00" in when_kb and "08:00" in when_kb and "09:00" in when_kb and "10:00" in when_kb,
       "экран времени: вечер (выбран) и утренние слоты 07–10")
    r.press(U, "Мои подписки")

    # --- редактирование: снять и вернуть галочку, назад ---
    r.press(U, "2011 г.р.")
    out = r.press(U, "Группа А")
    ok("🗑 Отписаться от 2011 г.р." in btn_texts(out[-1]["data"]["reply_markup"]["inline_keyboard"]),
       "правка возраста: есть «Отписаться от 2011»")
    r.press(U, "‹ Назад")
    r.press(U, "‹ Назад")
    r.press(U, "Мои подписки")

    # --- 2018: без шага группы ---
    r.text(X, "/start")
    out = r.press(X, "2018")
    ok("Отметьте команды" in out[-1]["data"]["text"], "2018: сразу список команд (одна группа)")
    r.press(X, "Динамо Питер")
    r.press(X, "Сохранить")

    # второй чат: 2011 Динамо Питер, потом блокирует бота
    r.text(V, "/start")
    r.press(V, "2011"); r.press(V, "Группа А"); r.press(V, "Динамо Питер"); r.press(V, "Сохранить")
    # третий чат: 2012 Б Альфа — игра в 09:00, утренний слот 09:00 -> сообщение в 07:00
    r.text(W, "/start")
    r.press(W, "2012"); r.press(W, "Группа Б"); r.press(W, "Альфа"); r.press(W, "Сохранить")
    r.text(W, "/my")
    r.press(W, "Время уведомлений")
    r.press(W, "09:00", label="W выбирает утро 09:00")
    ok(r.store.chat(W)["notify"] == "09", "W: время уведомлений 09:00")

    # четвёртый чат: 2011 Динамо, выключен старт матча
    K = 4444
    r.text(K, "/start")
    r.press(K, "2011"); r.press(K, "Группа А"); r.press(K, "Динамо Питер"); r.press(K, "Сохранить")
    r.press(K, "Мои подписки")
    r.press(K, "Старт матча", label="K выключает уведомление о старте")
    ok(r.store.chat(K)["kickoff"] is False, "K: уведомление о старте выключено")

    # правила времени
    dw, g = subs_notify.day_when, dt.date(2026, 12, 6)
    ok(dw(g, D(2026, 12, 5, 21, 59), "evening", has_post=True) is None, "правило: до 22:00 не шлём")
    ok(dw(g, D(2026, 12, 5, 22, 0), "evening", has_post=True) == "tomorrow", "правило: 22:00, есть пост")
    ok(dw(g, D(2026, 12, 5, 22, 0), "evening", has_post=False) is None, "правило: 22:00 без поста — ждём")
    ok(dw(g, D(2026, 12, 5, 23, 29), "evening", has_post=False) is None, "правило: 23:29 без поста — ещё ждём")
    ok(dw(g, D(2026, 12, 5, 23, 30), "evening", has_post=False) == "tomorrow", "правило: 23:30 без поста — всё равно")
    ok(dw(g, D(2026, 12, 6, 8, 0), "evening") == "today", "правило: утром догоняем опоздавших")
    ok(dw(g, D(2026, 12, 5, 22, 0), "09", has_post=True) is None, "правило: утренний режим вечером молчит")
    ok(dw(g, D(2026, 12, 6, 6, 59), "09", first_start=D(2026, 12, 6, 9, 0)) is None, "правило: раньше 07:00 не шлём")
    ok(dw(g, D(2026, 12, 6, 7, 0), "09", first_start=D(2026, 12, 6, 9, 0)) == "today",
       "правило: игра 09:00 при слоте 09 — в 07:00")
    ok(dw(g, D(2026, 12, 6, 8, 59), "09", first_start=D(2026, 12, 6, 13, 0)) is None,
       "правило: игра 13:00, слот 09 — ещё рано")
    ok(dw(g, D(2026, 12, 6, 9, 0), "09", first_start=D(2026, 12, 6, 13, 0)) == "today",
       "правило: игра 13:00 при слоте 09 — в 09:00")

    # --- вечер накануне ---
    st, out = r.tick(D(2026, 12, 5, 21, 59), "21:59 МСК — ещё рано")
    ok(not out, "21:59: вечером до 22:00 ничего нет")
    # 22:00 без поста — ждём (временно убираем posted_days)
    core.write_json_atomic(root / "posted_days.json", {})
    st, out = r.tick(D(2026, 12, 5, 22, 0), "22:00 МСК — поста ещё нет")
    ok(not out, "22:00 без поста: ждём до появления или 23:30")
    core.write_json_atomic(root / "posted_days.json", POSTED)
    r.fake.blocked.add(str(V))
    r.fake.fail_429_once.add("sendPhoto")
    st, out = r.tick(D(2026, 12, 5, 22, 5), "22:05 МСК — вечер накануне, пост вышел")
    to_u = [c for c in out if c["data"].get("chat_id") == U and c["method"] == "sendPhoto" and c.get("result") is None]
    ok(len(to_u) == 2, "22:05: два отдельных сообщения — 2011 и 2012")
    ok("Завтра играют ваши команды" in to_u[0]["data"]["caption"]
       and "Завтра играют ваши команды" in to_u[1]["data"]["caption"],
       "вечер: формулировка «Завтра играют ваши команды»")
    ok("2011 г.р." in to_u[0]["data"]["caption"] and "2012 г.р." in to_u[1]["data"]["caption"], "по возрасту на сообщение")
    ok("<b>Динамо Питер 11</b>" in to_u[0]["data"]["caption"] and "<b>СКА Стрельна 11</b>" in to_u[0]["data"]["caption"],
       "выбранные команды выделены")
    ok("Армия СКА" not in to_u[0]["data"]["caption"], "в сообщении только матчи выбранных команд")
    ok(any((c.get("file") or "").endswith("6573____06.12.2026.png") for c in out)
       and (not to_u[0]["file"] or to_u[0]["file"].endswith("6573____06.12.2026.png")),
       "картинка 2011 = баннер дня из announce_images (даже если кубок раньше по времени)")
    cap11 = to_u[0]["data"]["caption"]
    ok("Кубок СПб" in cap11 and "Локомотив 11" in cap11 and "🕐 11:00" in cap11,
       "2011: игра Кубка СПб выбранной команды входит в рассылку")
    ok("Кубок России" in cap11 and "Академия Михайлова" in cap11 and "🕐 11:30" in cap11,
       "2011: игра Кубка России выбранной команды входит в рассылку")
    ok("vk.com/video-99334801_456241001" in cap11 and "<b>Динамо Питер 11</b> - Северсталь 11" in cap11,
       "2011: ссылка на трансляцию VK — в названиях команд, как в канале")
    ok("Смотреть на YouTube" in cap11 and "youtube.com/watch?v=dQwTest1111" in cap11
       and "🕐 12:00" in cap11 and "🕐 14:30" in cap11,
       "2011: строка «Смотреть на YouTube» под матчем, как в канале")
    ok("СКА Стрельна 11" in cap11 and "youtube.com" in cap11.split("14:30")[0],
       "YouTube только у того матча, где он есть")
    kb11 = (to_u[0]["data"].get("reply_markup") or {}).get("inline_keyboard") or []
    kb11t = [b["text"] for row in kb11 for b in row]
    ok(kb11t[-1] == "⚙️ Мои подписки" and any("Кубок СПб" in t for t in kb11t)
       and any("Кубок России" in t for t in kb11t)
       and all(t.startswith("📣") or t.startswith("⚙️") for t in kb11t),
       "день игры 2011: кнопки постов по турнирам и «Мои подписки», без кнопок на каждую игру")
    cap12 = to_u[1]["data"]["caption"]
    ok("Территория хоккея" in cap12 and "Атлант 12" in cap12 and "🕐 15:30" in cap12,
       "2012: игра «Территория хоккея» выбранной команды входит в рассылку")
    ok("Смотреть на RUTUBE" in cap12 and "rutube.ru/video/abc123rutubetest" in cap12
       and "<b>Варяги 12</b>" in cap12,
       "2012: строка «Смотреть на RUTUBE» под матчем, как в канале")
    kb12 = (to_u[1]["data"].get("reply_markup") or {}).get("inline_keyboard") or []
    kb12t = [b["text"] for row in kb12 for b in row]
    ok(kb12t[-1] == "⚙️ Мои подписки" and any("Территория" in t or "Пост" in t or "Первенство" in t for t in kb12t)
       and all(t.startswith("📣") or t.startswith("⚙️") for t in kb12t),
       "день игры 2012: тоже только посты и подписки")
    ok(any(c.get("result") == "429" for c in out) and 1.5 in r.fake.sleeps, "429: подождали retry_after и повторили")
    ok(st["blocked"] == 1 and r.store.chat(V).get("on") is False, "403: заблокировавший бота чат помечен неактивным")
    ok(not any(c["data"].get("chat_id") == X for c in out), "2018: у выбранной команды завтра нет игр — ничего")
    ok(not any(c["data"].get("chat_id") == W for c in out), "утренний режим: вечером накануне молчит")
    ok(any(c["data"].get("chat_id") == K and c["method"] == "sendPhoto" and c.get("result") is None for c in out),
       "K (старт выключен): вечернее расписание всё равно приходит")
    st, out = r.tick(D(2026, 12, 5, 22, 6), "22:06 — повторный вечерний прогон")
    ok(not out, "повторный вечерний прогон: без дублей")

    # 23:30 без поста — отдельный чат, posted временно пустой
    F = 3333
    r.text(F, "/start")
    r.press(F, "2011"); r.press(F, "Группа А"); r.press(F, "Динамо Питер"); r.press(F, "Сохранить")
    core.write_json_atomic(root / "posted_days.json", {})
    st, out = r.tick(D(2026, 12, 5, 23, 29), "23:29 МСК — без поста")
    ok(not any(c["data"].get("chat_id") == F for c in out), "23:29 без поста: ещё ждём")
    st, out = r.tick(D(2026, 12, 5, 23, 30), "23:30 МСК — запасной срок")
    fday = [c for c in out if c["data"].get("chat_id") == F and c.get("result") is None]
    ok(len(fday) == 1 and "Завтра играют ваши команды" in (fday[0]["data"].get("caption") or fday[0]["data"].get("text") or ""),
       "23:30 без поста: отправили «Завтра…»")
    fkb = (fday[0]["data"].get("reply_markup") or {}).get("inline_keyboard") or []
    ok(all("Пост в канале" not in (b.get("text") or "") and "url" not in b for row in fkb for b in row),
       "23:30 без поста: нет кнопки «Пост в канале»")
    r.text(F, "/stop")   # дальше этот чат только для проверки 23:30
    core.write_json_atomic(root / "posted_days.json", POSTED)

    # --- день игры (утренний слот и дедуп) ---
    st, out = r.tick(D(2026, 12, 6, 6, 50), "06:50 МСК — рано")
    ok(not out, "06:50: ничего не отправлено")
    st, out = r.tick(D(2026, 12, 6, 7, 0), "07:00 МСК — ранняя игра 09:00 у 2012 Б")
    ok(len(out) == 1 and out[0]["data"]["chat_id"] == W and out[0]["method"] == "sendPhoto",
       "07:00: чату с игрой в 09:00 — баннер за 2 часа")
    cap, kb = out[0]["data"]["caption"], (out[0]["data"].get("reply_markup") or {}).get("inline_keyboard") or []
    urls = [b for row in kb for b in row if "url" in b]
    ok("Сегодня играют ваши команды" in cap and "📺" in cap and "🕐 09:00" in cap
       and "<b>Альфа 12</b>" in cap and "Спартак 12" in cap
       and "href=" not in cap and ">матч<" not in cap,
       "07:00: «Сегодня…», строка как в канале, без ссылки — трансляции ещё нет")
    ok(len(urls) == 1 and urls[0]["text"] == "📣 Пост в канале" and "t.me/vsesylki_spb/9/4331" in urls[0]["url"],
       "утро: из кнопок только «Пост в канале», без кнопок на каждую игру")
    ok(kb[-1][0].get("callback_data") == "s:home", "внизу — «Мои подписки»")

    # смена времени среди дня не даёт второй баннер
    r.text(U, "/my", label="U открывает подписки днём")
    r.press(U, "Время уведомлений")
    r.press(U, "09:00", label="U меняет время на 09:00")
    ok(r.store.chat(U)["notify"] == "09", "U сменил время на 09:00 после вечерней рассылки")

    st, out = r.tick(D(2026, 12, 6, 9, 0), "09:00 МСК — старт Альфа, без повторного дня")
    ok(not any(c["method"] == "sendPhoto" and c["data"].get("chat_id") == U and c.get("result") is None for c in out),
       "09:00: смена времени не даёт второй баннер за тот же игровой день")
    ok(any(c["data"].get("chat_id") == W and "Начался матч" in (c["data"].get("text") or "") for c in out),
       "09:00: у 2012 Б матч стартовал — «Начался матч»")
    ups = [c["file"] for c in r.fake.calls if c["method"] == "sendPhoto" and c.get("file") and c.get("result") is None]
    ok(len(ups) == len(set(ups)), "каждая картинка загружается один раз, дальше — file_id")
    st, out = r.tick(D(2026, 12, 6, 9, 1), "09:01 — повторный прогон")
    ok(not out, "повторный прогон: без дублей")

    # file_id переиспользуется (одна загрузка на картинку)
    # --- старт матча ---
    st, out = r.tick(D(2026, 12, 6, 11, 59), "11:59")
    ok(not [c for c in out if "Начался" in (c["data"].get("text") or "")], "11:59: старта ещё нет")
    st, out = r.tick(D(2026, 12, 6, 12, 0), "12:00 — начало Динамо Питер — Северсталь")
    k = [c for c in out if c["method"] == "sendMessage"]
    ok(len(k) == 1 and k[0]["data"]["chat_id"] == U and "Начался матч" in k[0]["data"]["text"]
       and "Динамо Питер" in k[0]["data"]["text"],
       "12:00: «Начался матч» подписчику (заблокированному и с выключенным стартом — нет)")
    kkb = (k[0]["data"].get("reply_markup") or {}).get("inline_keyboard") or []
    kbt = [b["text"] for row in kkb for b in row]
    ok(kbt[0] == "▶️ Страница игры" and "MatchID=121371" in kkb[0][0]["url"],
       "старт матча: кнопка «▶️ Страница игры»")
    ok("📺 YouTube" in kbt and "📺 VK" in kbt and "📺 RuTube" not in kbt
       and all(len(row) == 1 for row in kkb),
       "старт: кнопки YouTube и VK (уже были утром), каждая в своём ряду")
    ok(kbt[-1] == "📣 Пост в канале" and "t.me/vsesylki_spb/8/4321" in kkb[-1][0]["url"],
       "кнопка на пост канала — внизу")
    st, out = r.tick(D(2026, 12, 6, 12, 5), "12:05 — повтор")
    ok(not out, "старт матча: без дублей")
    st, out = r.tick(D(2026, 12, 6, 13, 0), "13:00 — Динамо — Варяги (2012)")
    ok(len(out) == 1 and "Варяги" in out[0]["data"]["text"] and "2012 г.р." in out[0]["data"]["text"], "13:00: старт 2012")
    # трансляция появилась ближе к началу — стартовое уведомление берёт свежий индекс
    core.write_json_atomic(root / "rutube_index.json", {
        **core.read_json(root / "rutube_index.json", {}),
        "06.12.2026::динамо|ска стрельна::11": {
            "url": "https://rutube.ru/video/latearrived0001/",
            "title": "ХК СКА Стрельна 11 - ХК Динамо 11 I 06.12.26",
        },
    })
    st, out = r.tick(D(2026, 12, 6, 14, 30), "14:30 — СКА Стрельна — Динамо")
    ok(len(out) == 1 and "СКА Стрельна" in out[0]["data"]["text"], "14:30: старт второй выбранной команды 2011")
    late_kb = (out[0]["data"].get("reply_markup") or {}).get("inline_keyboard") or []
    ok(any(b["text"] == "📺 RuTube" and "latearrived0001" in b["url"] for row in late_kb for b in row),
       "старт 14:30: подхватил RuTube, которого утром ещё не было")
    st, out = r.tick(D(2026, 12, 6, 15, 0), "15:00")
    ok(not out, "после окна старта (20 мин) — тишина")

    # поздняя подписка: в 12:30 на СКА Стрельна (14:30) — баннер сразу; на Динамо Питер (12:00 уже идёт) — нет
    LATE, LATE2 = 1111, 2222
    for chat, team in ((LATE, "СКА Стрельна"), (LATE2, "Динамо Питер")):
        r.text(chat, "/start"); r.press(chat, "2011"); r.press(chat, "Группа А"); r.press(chat, team); r.press(chat, "Сохранить")
    st, out = r.tick(D(2026, 12, 6, 12, 30), "12:30 — поздние подписки")
    ok([c["data"]["chat_id"] for c in out] == [LATE], "поздняя подписка: баннер, только если игра ещё впереди")
    ok(out[0]["data"].get("photo", "").startswith("PHOTO_"), "поздняя подписка: тот же анонс-баннер, повторно по file_id")
    nt = subs_notify.Notifier(r.tg, root)
    img, kind = nt.day_image(f"6576_{DAY}", SNAP[f"6576_{DAY}"], "Б", True)
    ok(img.name == "2012_groupb_champ.png" and kind == "photo", "нет анонса — баннер турнира; results/mixed (с именами) не берём")

    # длинные реальные названия (teams.json / таблицы) + все три трансляции
    LONG1, LONG2 = "Сестрорецк (сшор Им. В. Коренькова) 15", "СШ №1 Московского Района 15"
    ok(len(LONG1) == max(len(LONG1), len(LONG2)) and len(LONG1) >= 35,
       "контрольная пара — самые длинные имена из справочника")
    lm = M("16:15", LONG1, LONG2, "СЕС", 3001, 6582)
    le = {"date_label": DAY, "age": "15", "topic_id": 104, "domain": "spb.fhr.ru",
          "spb_lookup": {}, "matches": [lm]}
    core.write_json_atomic(root / "video_index.json", {
        **core.read_json(root / "video_index.json", {}),
        "06.12.2026::сестрорецк (сшор им. в. коренькова)|сш №1 московского района::15": {
            "video_url": "https://vk.com/video-1_456239999",
            "title": LONG1 + " - " + LONG2 + " 06.12.2026",
        },
    })
    core.write_json_atomic(root / "youtube_index.json", {
        **core.read_json(root / "youtube_index.json", {}),
        "06.12.2026::сестрорецк (сшор им. в. коренькова)|сш №1 московского района::15": {
            "url": "https://www.youtube.com/watch?v=longNameTest",
            "title": LONG1 + " - " + LONG2,
        },
    })
    core.write_json_atomic(root / "rutube_index.json", {
        **core.read_json(root / "rutube_index.json", {}),
        "06.12.2026::сестрорецк (сшор им. в. коренькова)|сш №1 московского района::15": {
            "url": "https://rutube.ru/video/longnametest00/",
            "title": LONG1 + " - " + LONG2,
        },
    })
    long_item = [(f"6582_{DAY}", le, lm, "Первенство СПб, группа Б", "Б")]
    ltext, lkb = nt.day_message("2015", long_item, {f"6582_{DAY}": {"message_id": 5001}},
                                {core.normalize(LONG1)})
    ok(LONG1 in ltext and LONG2 in ltext and f"<b>{LONG1}</b>" in ltext
       and "vk.com/video-1_456239999" in ltext
       and "Смотреть на YouTube" in ltext and "Смотреть на RUTUBE" in ltext
       and len(ltext) <= 1024,
       "длинные имена целиком в тексте дня, ссылка VK на названиях, обе строки трансляций, ≤1024")
    ok([b["text"] for row in lkb["inline_keyboard"] for b in row] == ["📣 Пост в канале", "⚙️ Мои подписки"],
       "даже при длинных именах кнопки дня — только пост и подписки")
    ktext, kkb = nt.kick_message("2015", f"6582_{DAY}", le, lm, "Первенство СПб, группа Б",
                                 {f"6582_{DAY}": {"message_id": 5001}}, {core.normalize(LONG1)})
    kbt = [b["text"] for row in kkb["inline_keyboard"] for b in row]
    ok(LONG1 in ktext and LONG2 in ktext and len(ktext) < 500,
       "старт: длинные имена целиком в тексте (Telegram переносит строку)")
    ok(kbt == ["▶️ Страница игры", "📺 YouTube", "📺 RuTube", "📺 VK", "📣 Пост в канале"]
       and all(len(row) == 1 for row in kkb["inline_keyboard"])
       and all(len(b["text"]) <= 64 for row in kkb["inline_keyboard"] for b in row),
       "старт: пять коротких кнопок по одной в ряд, каждая ≤ 64 знаков")
    r.transcript.append({"chat": None, "label": "длинные названия — день игры",
                         "bot": [{"method": "sendPhoto", "chat": 0, "text": ltext,
                                  "kb": lkb["inline_keyboard"], "file": "LONG"}]})
    r.transcript.append({"chat": None, "label": "длинные названия — старт матча",
                         "bot": [{"method": "sendMessage", "chat": 0, "text": ktext,
                                  "kb": kkb["inline_keyboard"], "file": None}]})

    # --- маршрутизация ---
    q0 = r.q.qsize()
    r.dispatch(r._upd(message={"message_id": 1, "chat": {"id": 1000, "type": "private"}, "from": {"id": 1000},
                               "text": "https://vk.com/video-1_2"}))
    r.dispatch(r._upd(message={"message_id": 2, "chat": {"id": -100123, "type": "supergroup"},
                               "from": {"id": 5}, "pinned_message": {}}))
    got = [r.q.get_nowait() for _ in range(r.q.qsize())][q0 - q0:]
    ok(any((u.get("message") or {}).get("text") == "https://vk.com/video-1_2" for u in got),
       "сообщение админа без команды — в прежнюю админку")
    ok(any("pinned_message" in (u.get("message") or {}) for u in got), "служебные сообщения группы — как раньше")
    answered = []
    sys.modules["share_inline"] = types.SimpleNamespace(answer_inline_query=lambda t, iq: answered.append(iq["id"]))
    r.dispatch(r._upd(inline_query={"id": "iq1", "query": "share_abc123"}))
    ok(answered == ["iq1"], "inline «Поделиться» отвечает share_inline, как раньше")
    del sys.modules["share_inline"]
    ok(list(r.q.queue)[-1] == {"update_id": r.uid}, "обработанные апдейты уходят в основной цикл только номером (offset)")
    out = r.text(1000, "/start", uid=1000, label="админ пишет /start")
    ok(out and out[0]["method"] == "sendMessage", "/start от админа — тоже подписки")

    # offset у long-poll
    subs_runtime._STATE["offset"] = 50
    batch = [{"update_id": 50, "message": {"message_id": 9, "chat": {"id": 42, "type": "private"},
                                           "from": {"id": 42}, "text": "/start"}},
             {"update_id": 51, "channel_post": {"message_id": 3}}]
    seen = {}

    def fake_get(url, params=None, timeout=None):
        seen.update(params)
        return Resp({"ok": True, "result": batch})
    subs_runtime.poll_once("123456:TEST-TOKEN", r.bot, fake_get)
    ok(seen["offset"] == 50 and seen["timeout"] == 25 and "callback_query" in seen["allowed_updates"],
       "long-poll: offset, timeout 25, callback_query разрешены")
    ok(subs_runtime._STATE["offset"] == 52, "long-poll: offset сдвинут после пачки")

    # --- /stop ---
    out = r.text(U, "/stop")
    ok("удалены" in out[-1]["data"]["text"] and str(U) not in r.store.read()["chats"], "/stop: подписки и запись чата удалены")
    st, out = r.tick(D(2026, 12, 6, 14, 31), "после /stop")
    ok(not [c for c in out if c["data"].get("chat_id") == U], "после /stop ничего не приходит")

    # --- миграция старого формата ---
    d = core.read_json(root / core.SUBS_FILE_NAME, {})
    d["chats"]["6666"] = {"on": True, "subs": {"2011": {"динамо питер": "Динамо Питер"}}}
    core.write_json_atomic(root / core.SUBS_FILE_NAME, d)
    ok("notify" not in json.loads((root / core.SUBS_FILE_NAME).read_text(encoding="utf-8"))["chats"]["6666"],
       "в файле старая запись без notify")
    c6 = r.store.chat(6666)
    ok(c6.get("notify") == "evening" and c6.get("kickoff") is True,
       "чтение старой записи: evening и kickoff по умолчанию")
    r.store.mutate_chat(6666, lambda c: None)
    ok(r.store.read()["chats"]["6666"]["notify"] == "evening"
       and r.store.read()["chats"]["6666"]["kickoff"] is True,
       "миграция записана в subscriptions.json")

    # --- приватность ---
    raw = (root / core.SUBS_FILE_NAME).read_text(encoding="utf-8")
    ok("Иван" not in raw and "ivan_parent" not in raw, "в subscriptions.json нет имён и ников — только chat_id и команды")
    buf = io.StringIO()
    with redirect_stdout(buf):
        r.fake.blocked.add(str(W))
        core.SentState(root).save({"day": {}, "kick": {}, "fid": {}})
        r.notifier.tick(D(2026, 12, 6, 9, 30))
    ok(str(W) not in buf.getvalue() and "TEST-TOKEN" not in buf.getvalue(), "в логе нет chat_id и токена")
    alltext = json.dumps([c["data"] for c in r.fake.calls], ensure_ascii=False).lower()
    ok("ставк" not in alltext and "коэфф" not in alltext, "никаких текстов про ставки")

    # --- лимиты ---
    tg = core.TG("1:X", post=FakeTelegram().post, sleep=lambda s: clock.__setitem__(0, clock[0] + s),
                 clock=lambda: clock[0])
    clock = [0.0]
    for i in range(50):
        tg.call("sendMessage", {"chat_id": i, "text": "x"}, per_chat=True)
    ok(clock[0] >= 49 / 25 - 1e-6, f"лимит: 50 сообщений не быстрее ~25/с ({clock[0]:.2f} с)")
    clock[0] = 0.0
    for i in range(3):
        tg.call("sendMessage", {"chat_id": 1, "text": "x"}, per_chat=True)
    ok(clock[0] >= 2.0 - 1e-6, "лимит: в один чат не чаще 1 в секунду")

    print("\nИТОГ: ВСЁ OK")
    return r


def patch_test(bot_file: Path, here: Path = HERE):
    """Патч vk_to_tg_hockey_bot.py на копии: применяется, повторно ничего не меняет,
    при выключенном флаге — прежний get_telegram_updates."""
    import subprocess
    tmp = Path(tempfile.mkdtemp(prefix="subs_patch_"))
    shutil.copyfile(bot_file, tmp / "vk_to_tg_hockey_bot.py")
    (tmp / "config.py").write_text("# копия для проверки патча, без секретов\n", encoding="utf-8")
    for f in ("subs_core.py", "subs_bot.py", "subs_notify.py", "subs_runtime.py", "patch_vk_subs.py"):
        shutil.copyfile(here / f, tmp / f)
    py = sys.executable
    r1 = subprocess.run([py, "patch_vk_subs.py", str(tmp)], cwd=tmp, capture_output=True, text=True)
    ok(r1.returncode == 0, "патч: применился на копии" + ("" if r1.returncode == 0 else " — " + (r1.stdout + r1.stderr)[-300:]))
    a = (tmp / "vk_to_tg_hockey_bot.py").read_text(encoding="utf-8")
    r2 = subprocess.run([py, "patch_vk_subs.py", str(tmp)], cwd=tmp, capture_output=True, text=True)
    ok(r2.returncode == 0 and (tmp / "vk_to_tg_hockey_bot.py").read_text(encoding="utf-8") == a,
       "патч: повторный запуск ничего не меняет")
    cfg = (tmp / "config.py").read_text(encoding="utf-8")
    ok("SUBSCRIPTIONS = False" in cfg, "config.py: флаг добавлен выключенным")
    ok("SUBSCRIPTIONS_DEFAULT_MODE = 'evening'" in cfg, "config.py: режим по умолчанию — evening")
    subprocess.run([py, "-m", "py_compile", "vk_to_tg_hockey_bot.py"], cwd=tmp, check=True)
    ok(True, "патч: синтаксис ок")
    probe = r'''
import sys, types, os
sys.argv = ["vk_to_tg_hockey_bot.py"]
sys.path.insert(0, os.getcwd())
sys.path.append(os.environ["PROBE_SRC_DIR"])
cfg = types.ModuleType("config")          # поддельный config: настоящий токен не читается
def _cfg_attr(name):
    if name.startswith("__"):
        raise AttributeError(name)
    return "1:X" if "TOKEN" in name else 0
cfg.__getattr__ = _cfg_attr
sys.modules["config"] = cfg
try:
    import requests
except ImportError:
    sys.modules["requests"] = types.SimpleNamespace(get=None, post=None)
try:
    import vk_to_tg_hockey_bot as vb
except BaseException as e:
    print("IMPORT_FAIL", type(e).__name__, str(e)[:200].replace("1:X", "***"))
    raise SystemExit(0)
calls = []
vb._get_telegram_updates_before_subs = lambda off: calls.append(off) or ["prev"]
import subs_runtime as rt
mode = os.environ["PROBE_MODE"]
if mode == "on":
    rt.start = lambda *a, **k: rt._STATE.update(poller=types.SimpleNamespace(is_alive=lambda: True))
    rt._Q.put({"update_id": 9})
print(vb.get_telegram_updates(7), calls, rt.mode())
'''
    base_env = dict(os.environ, PROBE_SRC_DIR=str(Path(bot_file).resolve().parent))
    env = dict(base_env, PROBE_MODE="off", SUBS_FORCE_FLAG="0")
    p = subprocess.run([py, "-c", probe], cwd=tmp, capture_output=True, text=True, env=env)
    last = (p.stdout.strip().splitlines() or [""])[-1]
    if last.startswith("IMPORT_FAIL"):
        print("WARN пробный импорт бота не удался на копии (" + last[12:] + ") — проверяю патч по тексту")
        txt = (tmp / "vk_to_tg_hockey_bot.py").read_text(encoding="utf-8")
        i_block = txt.index("# === subscriptions v1")
        ok(txt.count("# === subscriptions v1") == 1 and i_block > txt.rfind("def get_telegram_updates(", 0, i_block - 1) > 0
           and txt.rfind("_get_telegram_updates_before_subs(offset)") > i_block,
           "патч: блок один, стоит после прежнего get_telegram_updates и вызывает его при выключенном флаге")
    else:
        ok(p.returncode == 0 and last == "['prev'] [7] off",
           f"флаг выключен: прежний get_telegram_updates ({last or p.stderr[-300:]})")
        env = dict(base_env, PROBE_MODE="on", SUBS_FORCE_FLAG="1")
        p = subprocess.run([py, "-c", probe], cwd=tmp, capture_output=True, text=True, env=env)
        last = (p.stdout.strip().splitlines() or [""])[-1]
        ok(p.returncode == 0 and last == "[{'update_id': 9}] [] subs",
           f"флаг включён: апдейты из фонового потока, прежний getUpdates не вызывается ({last or p.stderr[-300:]})")
    shutil.rmtree(tmp, ignore_errors=True)


def menu_speed_test():
    """Ответ на кнопку без паузы 1 с/чат; answerCallbackQuery до записи файла."""
    root = make_root()
    r = Run(root)
    clock = [0.0]
    r.tg.CHAT_GAP = 1.0
    r.tg.GLOBAL_GAP = 0.0
    r.tg.clock = lambda: clock[0]
    r.tg.sleep = lambda s: clock.__setitem__(0, clock[0] + s)
    order = []
    orig = r.store.mutate_chat

    def tracked(chat_id, fn):
        order.append(("mutate", [c["method"] for c in r.fake.calls]))
        return orig(chat_id, fn)

    r.store.mutate_chat = tracked
    r.text(555, "/start")
    ok(clock[0] < 0.05, "меню /start: sendMessage без паузы 1 с на чат")
    n0 = len(r.fake.calls)
    r.press(555, "2011")
    methods = [c["method"] for c in r.fake.since(n0)]
    ok(methods and methods[0] == "answerCallbackQuery",
       "кнопка: сначала answerCallbackQuery, потом экран")
    ok(order and "answerCallbackQuery" in order[-1][1],
       "кнопка: answerCallbackQuery до записи subscriptions.json")
    ok(clock[0] < 0.05, "кнопка меню: без паузы 1 с на чат (лимит только для рассылки)")
    shutil.rmtree(root, ignore_errors=True)


def _share_src() -> Path:
    for p in (Path("/workspace/hockeyspb-preview/share_logo_health/share_inline.py"),
              HERE.parent.parent / "share_logo_health" / "share_inline.py",
              HERE.parent / "share_logo_health" / "share_inline.py",
              Path.cwd() / "share_inline.py"):
        if p.exists():
            return p
    raise FileNotFoundError("нет share_inline.py — нужен для проверки одного потребителя getUpdates")


def _reset_runtime():
    st = subs_runtime._STATE
    st.clear()
    st.update(mode=None, offset=0, poller=None, notifier=None)
    while True:
        try:
            subs_runtime._Q.get_nowait()
        except queue.Empty:
            break
    try:
        subs_runtime.rearm_share_poller()
    except Exception:
        pass


def share_poller_test():
    """Настоящий share_inline: при флаге on — один потребитель getUpdates;
    при флаге off — поток share работает как раньше."""
    src = _share_src()
    tmp = Path(tempfile.mkdtemp(prefix="subs_sharepoll_"))
    shutil.copyfile(src, tmp / "share_inline.py")
    (tmp / "config.py").write_text("SUBSCRIPTIONS = True\n", encoding="utf-8")
    core.write_json_atomic(tmp / "live_snapshot.json", {})
    # подменяем requests до импорта share_inline
    prev_req = sys.modules.get("requests")
    prev_share = sys.modules.get("share_inline")
    sys.modules.pop("share_inline", None)
    lock = threading.Lock()
    names, concurrent, max_conc = [], [0], [0]

    class FakeResp:
        status_code = 200

        def json(self):
            return {"ok": True, "result": []}

        text = "{}"

    def fake_get(*a, **k):
        url = a[0] if a else k.get("url", "")
        if "getUpdates" in str(url):
            with lock:
                names.append(threading.current_thread().name)
                concurrent[0] += 1
                max_conc[0] = max(max_conc[0], concurrent[0])
            time.sleep(0.12)
            with lock:
                concurrent[0] -= 1
        return FakeResp()

    def fake_post(*a, **k):
        return FakeResp()

    fake_requests = types.SimpleNamespace(get=fake_get, post=fake_post)
    sys.modules["requests"] = fake_requests
    sys.path.insert(0, str(tmp))
    try:
        import share_inline as sh  # noqa: реальный модуль, свой ensure_poller / _poll_loop
        ok(callable(sh.ensure_poller) and callable(sh.answer_inline_query),
           "для проверки взят настоящий share_inline (ensure_poller + answer_inline_query)")

        # --- 409 пишем один раз ---
        _reset_runtime()
        buf = io.StringIO()
        with redirect_stdout(buf):
            subs_runtime._log_poll_error(
                "Conflict: terminated by other getUpdates request (409)", "1:X", 1)
            subs_runtime._log_poll_error(
                "Conflict: terminated by other getUpdates request (409)", "1:X", 2)
        ok(buf.getvalue().count("второй потребитель getUpdates") == 1
           and "1:X" not in buf.getvalue(),
           "409 Conflict: одна понятная строка про второго потребителя, без токена")

        # --- флаг on: share уже запущен, затем start() подписок — остаётся один потребитель ---
        _reset_runtime()
        del names[:]
        concurrent[0] = max_conc[0] = 0
        os.environ["SUBS_FORCE_FLAG"] = "1"
        stop = threading.Event()
        should = lambda: not stop.is_set()
        sh.ensure_poller("123456:TEST-TOKEN", 0, should)
        time.sleep(0.2)
        ok("tg-updates" in names, "до takeover: поток share уже читает getUpdates")
        subs_runtime.start("123456:TEST-TOKEN", 1, should, 0, base=tmp)
        time.sleep(0.2)
        del names[:]
        concurrent[0] = max_conc[0] = 0
        time.sleep(0.45)
        after = list(names)
        ok(after and all(n == "subs-updates" for n in after),
           "флаг on: getUpdates читает только поток подписок (share остановлен)")
        ok(max_conc[0] <= 1, "флаг on: одновременных потребителей getUpdates не больше одного")
        stop.set()
        time.sleep(0.2)
        # снимаем заглушку getUpdates с потока share, даём запустить новый
        fake_requests.get = fake_get
        sys.modules["requests"] = fake_requests
        if getattr(sh, "_POLLER", None) is not None:
            sh._POLLER["thread"] = None

        # --- флаг off: previous запускает share, поток подписок не стартует ---
        _reset_runtime()
        sh.ensure_poller = getattr(sh, "_ensure_poller_orig", sh.ensure_poller)
        sh._subs_owns_updates = False
        del names[:]
        concurrent[0] = max_conc[0] = 0
        os.environ["SUBS_FORCE_FLAG"] = "0"
        stop2 = threading.Event()
        should2 = lambda: not stop2.is_set()

        def previous(offset):
            sh.ensure_poller("123456:TEST-TOKEN", offset, should2)
            return sh.drain()

        out = subs_runtime.get_updates(0, previous, "123456:TEST-TOKEN", 1, should2,
                                       once=False, base=tmp)
        ok(subs_runtime.mode() == "off", "флаг off: режим off, прежний путь")
        time.sleep(0.35)
        ok("tg-updates" in names and "subs-updates" not in names,
           "флаг off: поток share читает getUpdates, поток подписок не запущен")
        stop2.set()

        # --- порядок блоков: share после подписок → патч переставляет обёртку подписок в конец ---
        import patch_vk_subs
        share_wrap = (
            '# === share_inline v1: ответы на inline «Поделиться» ===\n'
            '_get_telegram_updates_direct = get_telegram_updates\n\n\n'
            'def get_telegram_updates(offset: int) -> list:\n'
            '    import share_inline\n'
            '    if "--once" not in sys.argv:\n'
            '        share_inline.ensure_poller(TG_BOT_TOKEN, offset, _role_allows_run)\n'
            '        return share_inline.drain()\n'
            '    return share_inline.filter_inline(TG_BOT_TOKEN, _get_telegram_updates_direct(offset))\n'
            '# === /share_inline v1 ===\n'
        )
        stub = (
            'import sys\nTG_BOT_TOKEN = "1:X"\n'
            'def get_telegram_updates(offset):\n    return ["prev"]\n'
            'def process_admin_messages(u):\n    return None\n'
            'def _role_allows_run():\n    return True\n'
        )
        wrong = stub + "\n" + patch_vk_subs.BLOCK + "\n" + share_wrap + '\nif __name__ == "__main__":\n    pass\n'
        ok(not patch_vk_subs.subs_block_is_last(wrong),
           "если share вставлен позже, обёртка подписок не последняя")
        fixed, moved = patch_vk_subs.ensure_subs_block_last(wrong)
        ok(moved and patch_vk_subs.subs_block_is_last(fixed)
           and fixed.rfind("# === subscriptions v1") > fixed.rfind("# === share_inline v1"),
           "патч ставит обёртку подписок последней, поверх share")
        fixed2, moved2 = patch_vk_subs.ensure_subs_block_last(fixed)
        ok(not moved2, "повторная перестановка блока ничего не меняет")
    finally:
        os.environ["SUBS_FORCE_FLAG"] = "1"
        _reset_runtime()
        sys.modules.pop("share_inline", None)
        if prev_share is not None:
            sys.modules["share_inline"] = prev_share
        if prev_req is not None:
            sys.modules["requests"] = prev_req
        else:
            sys.modules.pop("requests", None)
        try:
            sys.path.remove(str(tmp))
        except ValueError:
            pass
        shutil.rmtree(tmp, ignore_errors=True)




if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--transcript")
    ap.add_argument("--images")
    ap.add_argument("--patch-test", help="путь к vk_to_tg_hockey_bot.py для проверки патча на копии")
    a = ap.parse_args()
    run = scenario(Path(a.images) if a.images else None)
    if a.transcript:
        Path(a.transcript).write_text(json.dumps(run.transcript, ensure_ascii=False, indent=1), encoding="utf-8")
        print("transcript ->", a.transcript)
    menu_speed_test()
    share_poller_test()
    if a.patch_test:
        patch_test(Path(a.patch_test))
        print("ПАТЧ: ВСЁ OK")
    shutil.rmtree(run.root, ignore_errors=True)
