"""Подписки на команды — запуск внутри vk_to_tg_hockey_bot.py (launchd).

Telegram отдаёт апдейты только ОДНОМУ потребителю getUpdates, и это уже
vk_to_tg_hockey_bot.py (админка в личке, закрепы, inline «Поделиться»).
Поэтому второго процесса нет: при SUBSCRIPTIONS = True этот модуль сам
читает getUpdates в фоновом потоке (long polling, ответ на кнопки за ~1 с):
  • апдейты подписок (/start, кнопки «s:…», личка не-админа) — обрабатывает сам;
  • inline-запросы «Поделиться» — отвечает через share_inline (если установлен);
  • всё остальное — в очередь для прежнего process_admin_messages.
Второй поток — рассылка (раз в 30 с читает live_snapshot/posted_days).
При SUBSCRIPTIONS = False — прежний get_telegram_updates без изменений.
Режим --once (облако) — всегда по-старому.
"""
from __future__ import annotations

import json
import queue
import threading
import time

import subs_core as core

ALLOWED = ["message", "edited_message", "channel_post", "edited_channel_post",
           "inline_query", "callback_query", "my_chat_member"]
NOTIFY_EVERY = 30

_STATE = {"mode": None, "offset": 0, "poller": None, "notifier": None}
_Q: "queue.Queue[dict]" = queue.Queue()


def mode() -> str:
    return _STATE["mode"] or "undecided"


def _answer_inline(token, iq):
    try:
        import share_inline
        share_inline.answer_inline_query(token, iq)
    except Exception as e:                       # share_inline не установлен — как раньше, без ответа
        if not isinstance(e, ImportError):
            core.log(f"inline: {core.safe_err(e, token)}")


def dispatch(bot, token, updates, out_q=None) -> int:
    """Разобрать пачку апдейтов. Возвращает сколько обработано подписками."""
    out_q = out_q if out_q is not None else _Q
    n = 0
    for u in updates or []:
        uid = u.get("update_id")
        try:
            if "inline_query" in u:
                _answer_inline(token, u["inline_query"])
                out_q.put({"update_id": uid})
            elif bot.wants(u):
                bot.handle(u)
                n += 1
                out_q.put({"update_id": uid})     # основному циклу — только номер для offset
            else:
                out_q.put(u)
        except Exception as e:
            core.log(f"апдейт не обработан: {type(e).__name__}: {core.safe_err(e, token)}")
            out_q.put({"update_id": uid})
    return n


def poll_once(token, bot, http_get) -> int:
    """Один long-poll запрос. Возвращает число апдейтов; ошибки — исключением."""
    resp = http_get(f"https://api.telegram.org/bot{token}/getUpdates", params={
        "offset": _STATE["offset"], "timeout": 25, "allowed_updates": json.dumps(ALLOWED)},
        timeout=40)
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(data.get("description") or "getUpdates: not ok")
    res = data.get("result") or []
    if res:
        _STATE["offset"] = res[-1]["update_id"] + 1
    dispatch(bot, token, res)
    return len(res)


def _poll_loop(token, bot, should_run, http_get=None):
    fails = 0
    while True:
        try:
            if should_run is not None and not should_run():
                time.sleep(30)
                continue
            if http_get is None:
                import requests
                http_get = requests.get
            poll_once(token, bot, http_get)
            fails = 0
        except Exception as e:
            fails += 1
            if fails in (1, 10) or fails % 100 == 0:
                core.log(f"getUpdates: {core.safe_err(e, token)}")
            time.sleep(min(60, 3 * fails))


def _notify_loop(notifier, should_run):
    while True:
        try:
            if (should_run is None or should_run()) and core.flag_on(notifier.base):
                notifier.tick()
        except Exception as e:
            core.log(f"рассылка: {type(e).__name__}: {core.safe_err(e, notifier.tg.token)}")
        time.sleep(NOTIFY_EVERY)


def _drain():
    out = []
    while True:
        try:
            out.append(_Q.get_nowait())
        except queue.Empty:
            return out


def _start_poller(token, bot, should_run):
    p = threading.Thread(target=_poll_loop, args=(token, bot, should_run), name="subs-updates", daemon=True)
    p.start()
    _STATE["poller"] = p


def start(token, admin_id, should_run, offset, base=None):
    import subs_bot
    import subs_notify
    tg = core.TG(token)
    bot = subs_bot.SubsBot(tg, core.Store(base), admin_id=admin_id)
    _STATE["offset"] = int(offset or 0)
    _STATE["bot"] = bot
    _start_poller(token, bot, should_run)
    n = threading.Thread(target=_notify_loop, args=(subs_notify.Notifier(tg, base), should_run),
                         name="subs-notify", daemon=True)
    n.start()
    _STATE["notifier"] = n
    core.log("включены: приём апдейтов в фоне + рассылка (SUBSCRIPTIONS = True)")


def get_updates(offset, previous, token, admin_id, should_run=None, once=False):
    """Замена get_telegram_updates. Режим выбирается один раз за запуск процесса."""
    if _STATE["mode"] is None:
        _STATE["mode"] = "subs" if (not once and core.flag_on()) else "off"
        if _STATE["mode"] == "subs":
            try:
                start(token, admin_id, should_run, offset)
            except Exception as e:
                _STATE["mode"] = "off"
                core.log(f"не запустились ({type(e).__name__}) — работаю как раньше")
    if _STATE["mode"] != "subs":
        return previous(offset)
    p = _STATE["poller"]
    if p is not None and not p.is_alive():          # поток упал — перезапуск без второго потребителя
        core.log("поток апдейтов перезапущен")
        _start_poller(token, _STATE["bot"], should_run)
    return _drain()


def poller_owned() -> bool:
    """True — getUpdates читает наш поток; прежний код звать нельзя (два потребителя)."""
    return _STATE["mode"] == "subs"
