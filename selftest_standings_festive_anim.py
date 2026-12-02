#!/usr/bin/env python3
"""Самотест FESTIVE_TABLE_ANIM без Telegram: рисует таблицу во временную папку,
Telegram подменён заглушкой. Запуск в папке бота: python3 selftest_standings_festive_anim.py"""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, ".")
import post_standings as ps
import festive

ok = True
def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("OK   " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))

tmp = Path(tempfile.mkdtemp(prefix="st_festive_"))
ps.IMAGES_DIR = tmp
rows = [{"rank": i, "team": f"Команда {i}", "games": 8, "wins": 8 - i, "losses": i - 1, "losses_ot": 0,
         "losses_so": 0, "points": (8 - i) * 2, "logo_url": None} for i in range(1, 9)]
title = ps.format_standings_title("2009", "Первенство")
calls = []
class R:
    def __init__(s, d): s.d = d
    def json(s): return s.d
reply = {"ok": True, "result": {"message_id": 101}}
def fake_tg(url, data=None, files=None, timeout=30):
    calls.append((url.rsplit("/", 1)[-1], dict(data or {}), sorted((files or {}).keys())))
    r = reply(url, data or {}) if callable(reply) else reply
    return R(r)
ps._tg_post = fake_tg

orig_season, orig_anim = festive.in_season, festive.animate
can = festive.can_animate()
print("can_animate:", can)

# 1) сезон
festive.in_season = lambda d=None: True
check("_festive_anim_on в сезоне", ps._festive_anim_on() == can)
p = tmp / "t1.png"
ps.draw_standings_image(title, {None: rows}, p)
if can:
    mp4, raw = ps._table_mp4_path(p), ps._table_raw_path(p)
    check("PNG, raw и mp4 созданы", p.exists() and mp4.exists() and raw.exists(), f"mp4={mp4.stat().st_size} байт")
    from PIL import Image
    import numpy as np
    a, b = Image.open(p).convert("RGB"), Image.open(raw).convert("RGB")
    check("размер 1280x1440", a.size == (1280, 1440) and b.size == (1280, 1440))
    ps._festive_anim_on = lambda: False
    q = tmp / "t1_old.png"
    ps.draw_standings_image(title, {None: rows}, q)
    ps._festive_anim_on = lambda: bool(festive.in_season() and festive.can_animate())
    diff = np.abs(np.asarray(a).astype(int) - np.asarray(Image.open(q).convert("RGB")).astype(int)).max()
    check("PNG-статика = прежняя (шапка с гирляндой)", diff <= 2, f"max diff {diff}")
    ps._festive_anim_on = lambda: bool(festive.in_season() and festive.can_animate())
    rw = np.asarray(b).astype(int)[300:]; st = np.asarray(a).astype(int)[300:]
    check("ниже шапки raw == статика", np.abs(rw - st).max() <= 2)
    import imageio.v2 as iio
    r = iio.get_reader(str(mp4)); n = r.count_frames(); w, h = r.get_data(0).shape[1::-1]
    check("ролик 60 кадров 1280x1440", n >= 60 and (w, h) == (1280, 1440), f"{n} кадров")

    # 2) Telegram: заглушка
    calls.clear(); mid = ps.send_photo(3, p, caption="T")
    check("send_photo -> sendAnimation", calls[0][0] == "sendAnimation" and calls[0][2] == ["animation"] and mid == 101)
    calls.clear(); ps.edit_photo(5, p, caption="T")
    m = json.loads(calls[0][1]["media"])
    check("edit_photo -> editMessageMedia animation", calls[0][0] == "editMessageMedia" and m["type"] == "animation")
    reply = lambda url, d: ({"ok": False, "description": "Bad Request: can't edit"}
                            if json.loads(d["media"])["type"] == "animation" else {"ok": True, "result": True})
    calls.clear(); ps.edit_photo(5, p, caption="T")
    check("отказ Telegram -> запасной edit фото", [c[0] for c in calls] == ["editMessageMedia", "editMessageMedia"]
          and json.loads(calls[1][1]["media"])["type"] == "photo")
    reply = {"ok": False, "description": "Bad Request: message to edit not found"}
    calls.clear()
    try:
        ps.edit_photo(5, p, caption="T"); raised = False
    except RuntimeError as e:
        raised = "message to edit not found" in str(e)
    check("удалённое сообщение -> ошибка наверх (перепубликация как раньше)", raised and len(calls) == 1)
    reply = lambda url, d: ({"ok": False, "description": "x"} if url.endswith("sendAnimation")
                            else {"ok": True, "result": {"message_id": 7}})
    calls.clear()
    mid = ps.send_photo(3, p, caption="T")
    check("send_photo: отказ sendAnimation -> sendPhoto", [c[0] for c in calls] == ["sendAnimation", "sendPhoto"] and mid == 7)
    # 3) альбом
    p2 = tmp / "t2.png"; ps.draw_standings_image(title, {None: rows[:4]}, p2)
    cnt = [0]
    def rep(url, d):
        cnt[0] += 1; return {"ok": True, "result": {"message_id": 200 + cnt[0]}}
    reply = rep; calls.clear()
    ids = ps.send_album(8, [p, p2], title)
    check("альбом: по ролику на группу, подпись у первой", [c[0] for c in calls] == ["sendAnimation"] * 2
          and calls[0][1]["caption"] == title and calls[1][1]["caption"] == "" and ids == [201, 202])
    # 4) animate упал -> картинка
    def boom(*a, **k): raise RuntimeError("animate boom")
    festive.animate = boom
    p3 = tmp / "t3.png"; ps.draw_standings_image(title, {None: rows}, p3)
    check("animate упал: PNG есть, mp4 нет, run не упал", p3.exists() and not ps._table_mp4_path(p3).exists())
    reply = {"ok": True, "result": {"message_id": 9}}; calls.clear(); ps.send_photo(3, p3, "T")
    check("... и уходит sendPhoto", [c[0] for c in calls] == ["sendPhoto"])
    festive.animate = orig_anim
else:
    print("SKIP: нет imageio/imageio-ffmpeg/numpy — проверка роликов пропущена (бот отправит картинки как раньше)")

# 5) вне сезона — всё как раньше
festive.in_season = lambda d=None: False
check("вне сезона _festive_anim_on = False", ps._festive_anim_on() is False)
p4 = tmp / "t4.png"; ps.draw_standings_image(title, {None: rows}, p4)
check("вне сезона: только PNG", p4.exists() and not ps._table_mp4_path(p4).exists() and not ps._table_raw_path(p4).exists())
reply = {"ok": True, "result": {"message_id": 9}}; calls.clear(); ps.send_photo(3, p4, "T")
check("вне сезона: sendPhoto", [c[0] for c in calls] == ["sendPhoto"])
festive.in_season = orig_season
print("\nИТОГ:", "ВСЁ OK" if ok else "ЕСТЬ ОШИБКИ", "| временные файлы:", tmp)
sys.exit(0 if ok else 1)
