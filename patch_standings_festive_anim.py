#!/usr/bin/env python3
"""Патч post_standings.py: в сезон турнирные таблицы уходят зацикленным роликом
(мигающая гирлянда и снег в шапке), как баннеры расписания.

    python3 patch_standings_festive_anim.py [путь/к/post_standings.py]

Идемпотентно (маркер FESTIVE_TABLE_ANIM). Telegram не трогает.
"""
import sys
from pathlib import Path

TARGET = Path(sys.argv[1] if len(sys.argv) > 1 else "post_standings.py")
src = TARGET.read_text(encoding="utf-8")
if "FESTIVE_TABLE_ANIM" in src:
    print("уже применён")
    sys.exit(0)


def sub(old, new, count=1):
    global src
    if src.count(old) != count:
        raise SystemExit(f"ПАТЧ НЕ ПРИМЕНЁН: якорь найден {src.count(old)} раз (нужно {count}):\n{old[:120]}")
    src = src.replace(old, new)


# 1) хелперы сезона
sub('''def _festive_now():
    try:
        import festive
        return festive.in_season()
    except Exception:
        return False
''', '''def _festive_now():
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
''')

# 2) шапка: в ролике — без гирлянды, в PNG-статике — с гирляндой
sub('''    try:
        import festive
        banner = festive.season_banner(banner)            # в праздники — с гирляндой
    except Exception:
        pass
''', '''    fest_banner = banner
    try:
        import festive
        fest_banner = festive.season_banner(banner)       # в праздники — с гирляндой
    except Exception:
        pass
    # В сезон с роликом шапку рисуем «голой» (иначе двойная гирлянда): гирлянду даёт
    # festive.animate; в PNG-статике (запасной вариант) шапка с гирляндой подставляется в конце.
    anim = bool(banner) and fest_banner != banner and _festive_anim_on()
    if not anim:
        banner = fest_banner
''')

sub('''        img.paste(hdr, (0, 0))
        y = hdr.height
''', '''        img.paste(hdr, (0, 0))
        y = hdr.height
        header_h = hdr.height // S
''')
sub('''    else:
        y = 40 * S
    d = ImageDraw.Draw(img)
    group_label = ""''', '''    else:
        y = 40 * S
        header_h = 40
    d = ImageDraw.Draw(img)
    group_label = ""''')

sub('''    img = img.convert("RGB").resize((W, H), Image.LANCZOS)
    IMAGES_DIR.mkdir(exist_ok=True)
    tmp_path = f"{out_path}.tmp"
    img.save(tmp_path, format="PNG")
    os.replace(tmp_path, out_path)
    return out_path
''', '''    IMAGES_DIR.mkdir(exist_ok=True)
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
''')

# 3) Telegram: ролик вместо фото (откат на фото, если ролика нет или Telegram отказал)
sub('''def _table_images(entry, state_key):''', '''# ----- Праздничные таблицы: ролик вместо картинки (FESTIVE_TABLE_ANIM) -----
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


def _table_images(entry, state_key):''')

# 4) отпечаток: только в сезон с роликом (вне сезона не меняется).
#    Две версии post_standings.py: с fp_obj (колонка «Н» у Кубка Федерации) и без неё.
_FP_A = '''    if tournament_slug == KUBOK_FEDERATION_SLUG:
        fp_obj["layout"] = "и-в-н-п-о"'''
_FP_B = '''"local_logos": LOCAL_LOGO_OVERRIDES, "festive": _festive_now()},'''
if src.count(_FP_A) == 1:
    sub(_FP_A, '''    if _festive_anim_on():
        fp_obj["festive_anim"] = 1            # сезон + ролик: один раз обновит посты на месте
    if tournament_slug == KUBOK_FEDERATION_SLUG:
        fp_obj["layout"] = "и-в-н-п-о"''')
else:
    sub(_FP_B, '''"local_logos": LOCAL_LOGO_OVERRIDES, "festive": _festive_now(),
                              **({"festive_anim": 1} if _festive_anim_on() else {})},''')

TARGET.write_text(src, encoding="utf-8")
print("патч применён:", TARGET)
