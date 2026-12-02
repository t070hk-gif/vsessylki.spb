"""«Поделиться» = сам пост: баннер + подпись (inline-режим Telegram).

Кнопка «Поделиться» под постом — switch_inline_query «share_<id>». Telegram
просит выбрать чат и вставляет в поле «@бот share_<id>»; бот отвечает на
inline_query одной карточкой — та же картинка (file_id из sendPhoto) и та же
подпись. В отправленном сообщении Telegram пишет «via @бот» — так устроен
inline-режим, обойти нельзя (боты не умеют нажимать «Переслать»).

Хранилище share_posts.json рядом с ботом:
  posts:  {id: {chat, message_id, topic_id, kind, file_id, caption, caption_entities, ts}}
  by_msg: {"<chat>:<message_id>": id}
Пишут: post_schedule.py / live_watcher.py (при отправке и правке поста).
Читает: vk_to_tg_hockey_bot.py (единственный, кто получает getUpdates).

Нужно один раз включить Inline Mode в @BotFather. Пока он выключен, кнопки
остаются прежними (ссылка), см. inline_enabled().
"""
from __future__ import annotations

import json
import os
import queue
import re
import secrets
import threading
import time
from pathlib import Path

try:
    import fcntl  # macOS / Linux
except ImportError:  # pragma: no cover
    fcntl = None

BASE = Path(__file__).resolve().parent
STORE_FILE = BASE / "share_posts.json"
LOCK_FILE = BASE / ".share_posts.lock"
CHANNEL_USERNAME = "vsesylki_spb"
SUBSCRIBE_URL = f"https://t.me/{CHANNEL_USERNAME}"
QUERY_PREFIX = "share_"
QUERY_RE = re.compile(r"^share_([A-Za-z0-9_-]{6,32})$")
KEEP_DAYS = 180
KEEP_MAX = 5000
API = "https://api.telegram.org/bot{token}/{method}"


def _safe(e, token: str = "") -> str:
    """Текст ошибки без токена (requests кладёт полный URL в сообщение)."""
    s = str(e)
    if token:
        s = s.replace(token, "***")
    return re.sub(r"bot\d+:[\w-]+", "bot***", s)[:300]


# ------------------------- хранилище -------------------------

class _Locked:
    def __enter__(self):
        self.fh = open(LOCK_FILE, "a+")
        if fcntl:
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        try:
            if fcntl:
                fcntl.flock(self.fh, fcntl.LOCK_UN)
        finally:
            self.fh.close()


def _load() -> dict:
    try:
        d = json.loads(STORE_FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("posts", {})
            d.setdefault("by_msg", {})
            return d
    except (OSError, ValueError):
        pass
    return {"posts": {}, "by_msg": {}}


def _save(d: dict) -> None:
    now = time.time()
    posts = d["posts"]
    old = [k for k, v in posts.items() if now - float(v.get("ts") or 0) > KEEP_DAYS * 86400]
    if len(posts) - len(old) > KEEP_MAX:
        rest = sorted((k for k in posts if k not in old), key=lambda k: posts[k].get("ts") or 0)
        old += rest[: len(rest) - KEEP_MAX]
    for k in old:
        posts.pop(k, None)
    d["by_msg"] = {m: s for m, s in d["by_msg"].items() if s in posts}
    tmp = STORE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STORE_FILE)


def _get_or_create(d: dict, chat_id, message_id) -> str:
    key = f"{chat_id}:{message_id}"
    sid = d["by_msg"].get(key)
    if not sid or sid not in d["posts"]:
        sid = secrets.token_urlsafe(6)          # 8 символов, не угадывается
        while sid in d["posts"]:
            sid = secrets.token_urlsafe(6)
        d["by_msg"][key] = sid
        d["posts"][sid] = {"chat": chat_id, "message_id": message_id, "ts": time.time()}
    return sid


def sid_for(chat_id, message_id, topic_id=None) -> str:
    """Короткий id поста для кнопки «Поделиться» (создаётся один раз)."""
    with _Locked():
        d = _load()
        sid = _get_or_create(d, chat_id, message_id)
        if topic_id is not None and not d["posts"][sid].get("topic_id"):
            d["posts"][sid]["topic_id"] = topic_id
        _save(d)
    return sid


def _media_of(msg: dict):
    if msg.get("photo"):
        best = max(msg["photo"], key=lambda p: (p.get("width", 0) * p.get("height", 0), p.get("file_size", 0)))
        return "photo", best.get("file_id")
    if msg.get("animation"):
        return "gif", msg["animation"].get("file_id")
    return None, None


def remember_message(msg: dict) -> str | None:
    """Запомнить актуальные file_id и подпись поста из ответа Telegram (Message)."""
    if not isinstance(msg, dict) or "message_id" not in msg:
        return None
    kind, file_id = _media_of(msg)
    if not file_id:
        return None
    chat_id = (msg.get("chat") or {}).get("id")
    with _Locked():
        d = _load()
        sid = _get_or_create(d, chat_id, msg["message_id"])
        p = d["posts"][sid]
        p.update({
            "kind": kind,
            "file_id": file_id,                       # последняя картинка (после editMessageMedia — новая)
            "caption": msg.get("caption") or "",
            "caption_entities": msg.get("caption_entities") or [],
            "ts": time.time(),
        })
        if msg.get("message_thread_id"):
            p["topic_id"] = msg["message_thread_id"]
        _save(d)
    return sid


def remember_response(method: str, data: dict, only_chat=None) -> None:
    """Для обёртки requests.post: sendPhoto/sendAnimation/editMessageCaption/editMessageMedia."""
    try:
        if not (isinstance(data, dict) and data.get("ok")):
            return
        msg = data.get("result")
        if not isinstance(msg, dict):
            return
        if only_chat is not None and str((msg.get("chat") or {}).get("id")) != str(only_chat):
            return
        remember_message(msg)
    except Exception as e:  # хранение не должно ломать публикацию
        print(f"[WARN] share: не запомнил пост ({_safe(e)})")


def lookup(sid: str) -> dict | None:
    return _load()["posts"].get(sid)


# ------------------------- кнопки -------------------------

# === share_link v1 ===
# SHARE_MODE: "post_link" (по умолчанию) — кнопка «Поделиться» даёт ссылку
# на сам пост: https://t.me/share/url?url=<urlencoded t.me/vsesylki_spb/<id>>.
# "inline" — прежний switch_inline_query (баннер через inline-режим бота).
# SHOW_SUBSCRIBE_BUTTON: false по умолчанию (кнопка «Подписаться» скрыта).
# SHARE_TEXT: необязательная подпись к шарингу (&text=).
# Задаются в config.json (share_mode, show_subscribe_button, share_text)
# или переменными окружения SHARE_MODE, SHOW_SUBSCRIBE_BUTTON, SHARE_TEXT.
# Обработчик inline-запросов не удаляется — старые кнопки продолжат работать.


def _as_bool(v, default=False):
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _read_share_flags():
    env_mode = os.environ.get("SHARE_MODE")
    env_sub = os.environ.get("SHOW_SUBSCRIBE_BUTTON")
    env_text = os.environ.get("SHARE_TEXT")
    cfg = {}
    try:
        raw = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cfg = raw
    except Exception:
        cfg = {}
    mode = env_mode if env_mode not in (None, "") else cfg.get("share_mode", cfg.get("SHARE_MODE", "post_link"))
    mode = str(mode or "post_link").strip().lower()
    if mode not in ("post_link", "inline"):
        mode = "post_link"
    if env_sub not in (None, ""):
        show_sub = _as_bool(env_sub, False)
    else:
        show_sub = _as_bool(cfg.get("show_subscribe_button", cfg.get("SHOW_SUBSCRIBE_BUTTON")), False)
    if env_text is not None:
        text = env_text
    else:
        text = cfg.get("share_text", cfg.get("SHARE_TEXT", "")) or ""
    return mode, show_sub, str(text)


def share_mode():
    return _read_share_flags()[0]


def show_subscribe_button():
    return _read_share_flags()[1]


def share_text():
    return _read_share_flags()[2]


def post_share_url(message_id) -> str:
    """https://t.me/share/url?url=<urlencoded https://t.me/vsesylki_spb/<id>>"""
    from urllib.parse import quote
    post = f"https://t.me/{CHANNEL_USERNAME}/{int(message_id)}"
    url = f"https://t.me/share/url?url={quote(post, safe='')}"
    text = share_text().strip()
    if text:
        url += f"&text={quote(text, safe='')}"
    return url


def channel_post_markup(message_id, sid=None) -> dict:
    """Клавиатура под постом канала с учётом SHARE_MODE / SHOW_SUBSCRIBE_BUTTON."""
    row = []
    if show_subscribe_button():
        row.append({"text": "Подписаться", "url": SUBSCRIBE_URL})
    mode = share_mode()
    if mode == "inline" and sid:
        row.append({"text": "Поделиться", "switch_inline_query": QUERY_PREFIX + sid})
    else:
        row.append({"text": "Поделиться", "url": post_share_url(message_id)})
    return {"inline_keyboard": [row]}


def post_markup(sid: str, message_id=None) -> dict:
    post = lookup(sid) or {}
    mid = message_id if message_id is not None else post.get("message_id")
    if mid is not None:
        return channel_post_markup(mid, sid=sid)
    row = []
    if show_subscribe_button():
        row.append({"text": "Подписаться", "url": SUBSCRIBE_URL})
    row.append({"text": "Поделиться", "switch_inline_query": QUERY_PREFIX + sid})
    return {"inline_keyboard": [row]}
# === /share_link v1 ===


_INLINE_CACHE = {"t": 0.0, "v": False}


def inline_enabled(token: str) -> bool:
    """Включён ли Inline Mode у бота (getMe.supports_inline_queries). Кэш 10 минут."""
    if time.time() - _INLINE_CACHE["t"] < 600:
        return _INLINE_CACHE["v"]
    v = False
    try:
        import requests
        r = requests.get(API.format(token=token, method="getMe"), timeout=10).json()
        v = bool(r.get("ok") and r["result"].get("supports_inline_queries"))
    except Exception:
        v = False
    _INLINE_CACHE.update(t=time.time(), v=v)
    return v


# ------------------------- ответ на inline_query -------------------------

def build_result(sid: str, post: dict) -> dict | None:
    if not post or not post.get("file_id"):
        return None
    res = {"id": sid, "caption": post.get("caption") or "", "reply_markup": post_markup(sid)}
    if post.get("caption_entities"):
        res["caption_entities"] = post["caption_entities"]
    if post.get("kind") == "gif":
        res.update(type="mpeg4_gif", mpeg4_file_id=post["file_id"])
    else:
        res.update(type="photo", photo_file_id=post["file_id"])
    return res


def results_for_query(query: str) -> list:
    """Только точный id поста. Пустой/чужой запрос — пустой список (ничего не показываем)."""
    m = QUERY_RE.match((query or "").strip())
    if not m:
        return []
    r = build_result(m.group(1), lookup(m.group(1)))
    return [r] if r else []


def answer_inline_query(token: str, iq: dict) -> None:
    import requests
    results = results_for_query(iq.get("query", ""))
    try:
        r = requests.post(API.format(token=token, method="answerInlineQuery"), data={
            "inline_query_id": iq["id"],
            "results": json.dumps(results, ensure_ascii=False),
            "cache_time": 10,
            "is_personal": "false",
        }, timeout=15).json()
        if not r.get("ok") and "query is too old" not in str(r.get("description", "")):
            print(f"[WARN] share: answerInlineQuery: {_safe(r.get('description'), token)}")
    except Exception as e:
        print(f"[WARN] share: answerInlineQuery не отправлен ({_safe(e, token)})")


def filter_inline(token: str, updates: list) -> list:
    """Ответить на inline_query из пачки апдейтов, остальное вернуть как есть."""
    rest = []
    for u in updates or []:
        if "inline_query" in u:
            answer_inline_query(token, u["inline_query"])
        rest.append(u)          # update_id нужен основному циклу для offset
    return rest


# ------------------------- приём апдейтов в фоне -------------------------
# Бот уже читает getUpdates раз в 10 с, но между чтениями может долго проверять
# VK — inline-запрос за это время «протухает». Поэтому getUpdates теперь
# читает ОДИН фоновый поток того же процесса (long polling): inline-запросы
# отвечает сразу, остальные апдейты складывает в очередь для прежней логики
# (process_admin_messages). Второго потребителя getUpdates нет.

_Q: "queue.Queue[dict]" = queue.Queue()
_POLLER = {"thread": None, "offset": 0}
ALLOWED = ["message", "edited_message", "channel_post", "edited_channel_post",
           "inline_query", "callback_query", "my_chat_member"]


def _poll_loop(token: str, should_run) -> None:
    import requests
    fails = 0
    while True:
        try:
            if should_run is not None and not should_run():
                time.sleep(30)
                continue
            resp = requests.get(API.format(token=token, method="getUpdates"), params={
                "offset": _POLLER["offset"], "timeout": 25,
                "allowed_updates": json.dumps(ALLOWED),
            }, timeout=40)
            data = resp.json()
            if not data.get("ok"):
                fails += 1
                if fails in (1, 10) or fails % 100 == 0:
                    print(f"[WARN] share: getUpdates: {_safe(data.get('description'), token)}")
                time.sleep(min(60, 3 * fails))
                continue
            fails = 0
            for u in data.get("result", []):
                _POLLER["offset"] = u["update_id"] + 1
                if "inline_query" in u:
                    answer_inline_query(token, u["inline_query"])
                _Q.put(u)
        except Exception as e:
            fails += 1
            if fails in (1, 10) or fails % 100 == 0:
                print(f"[WARN] share: getUpdates ({_safe(e, token)})")
            time.sleep(min(60, 3 * fails))


def ensure_poller(token: str, offset: int, should_run=None) -> bool:
    t = _POLLER["thread"]
    if t is not None and t.is_alive():
        return True
    if t is None:
        _POLLER["offset"] = int(offset or 0)
    t = threading.Thread(target=_poll_loop, args=(token, should_run), name="tg-updates", daemon=True)
    t.start()
    _POLLER["thread"] = t
    print("[INFO] share: приём апдейтов Telegram в фоне (inline «Поделиться»)")
    return True


def drain() -> list:
    out = []
    while True:
        try:
            out.append(_Q.get_nowait())
        except queue.Empty:
            return out
