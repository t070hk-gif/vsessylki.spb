#!/usr/bin/env python3
"""Юнит-тесты разбора публичных ответов ВК (без сети)."""
import json
import sys
from pathlib import Path

# запуск из tests/_tmp (run_all) или из корня репозитория
HERE = Path(__file__).resolve().parent
for candidate in (HERE, HERE.parent):
    if (candidate / "vk_public.py").exists():
        sys.path.insert(0, str(candidate))
        break

import vk_public


def test_wall_items_from_club_html():
    html = '''
    <html><script>window.cur = Object.assign(window.cur || {}, {"apiPrefetchCache":[
      {"method":"utils.resolveScreenName","request":{"screen_name":"club1"},"response":{"object_id":1,"type":"group"}},
      {"method":"wall.get","request":{"count":10},"response":{"count":2,"items":[
        {"id":10,"owner_id":-1,"date":1700000000,"text":"pinned","attachments":[]},
        {"id":11,"owner_id":-1,"date":1700000100,"text":"hello","attachments":[
          {"type":"video","video":{"id":99,"owner_id":-1,"title":"ХК А — ХК Б | 01.01.2026","date":1700000110,"live_status":"postlive"}}
        ]}
      ],"next_from":"10"}}
    ]});</script></html>
    '''
    items = vk_public.wall_items_from_club_html(html)
    assert items is not None and len(items) == 2, items
    assert items[1]["attachments"][0]["video"]["title"].startswith("ХК А")
    assert items[1]["attachments"][0]["video"]["live_status"] == "postlive"
    assert vk_public.wall_items_from_club_html("<html>no data</html>") is None


def test_wall_items_from_al_html_repost():
    # Репост: два PostContentContainer (наш пост + оригинал с видео).
    our = {
        "PostContentContainer/init": {
            "item": {
                "id": 2569, "owner_id": -214108632, "from_id": -214108632,
                "date": 1793213232, "post_type": "post", "text": "",
                "attachments": [],
            }
        }
    }
    orig = {
        "PostContentContainer/init": {
            "item": {
                "id": 13335, "owner_id": -130581940, "from_id": -130581940,
                "date": 1793206837, "post_type": "post", "text": "матч",
                "attachments": [{
                    "type": "video",
                    "video": {
                        "id": 456241622, "owner_id": -130581940,
                        "title": "ХК Rebels — Феникс", "date": 1793217649,
                        "live_status": "postlive",
                    },
                }],
            }
        }
    }
    date_block = {"PostDateBlock/init": {"date": 1793213232, "postRaw": "-214108632_2569"}}
    def exec_attr(obj):
        return "data-exec=\"" + json.dumps(obj, ensure_ascii=False).replace('"', "&quot;") + "\""
    html = (
        f'<div id="post-214108632_2569" class="post post_copy" data-post-id="-214108632_2569">'
        f'<div {exec_attr(our)}></div><div {exec_attr(orig)}></div><div {exec_attr(date_block)}></div>'
        f'</div>'
        f'<div id="post-214108632_2500" class="post">'
        f'<div {exec_attr({"PostContentContainer/init":{"item":{"id":2500,"owner_id":-214108632,"date":1,"text":"t","attachments":[]}}})}></div>'
        f'</div>'
    )
    posts = vk_public.wall_items_from_al_html(html)
    assert len(posts) == 2, posts
    main = posts[0]
    assert main["id"] == 2569 and main["owner_id"] == -214108632
    hist = main.get("copy_history") or []
    assert len(hist) == 1 and hist[0]["id"] == 13335
    assert hist[0]["attachments"][0]["video"]["id"] == 456241622
    assert posts[1]["id"] == 2500


def test_videos_from_silent_list():
    silent = [
        [-214108632, 456248714, "https://example/thumb.jpg",
         "Обзор матча I ХК &quot;Армия СКА&quot; 17 | 28.11.2026",
         16384, "4:50", "", "", "", 1795853561, 24] + [""] * 9 + ["/video-214108632_456248714"],
        ["0", "1", "2", "3"],  # служебная «карта индексов», не видео
        [-214108632, 111, "https://t.jpg", "Прямая трансляция", 1, "LIVE",
         "", "", "", 1795850000, 0] + [""] * 9 + ["/live-214108632_111"],
    ]
    # pad first row to have index 20
    while len(silent[0]) <= 20:
        silent[0].append("")
    silent[0][20] = "/video-214108632_456248714"
    while len(silent[2]) <= 20:
        silent[2].append("")
    silent[2][20] = "/live-214108632_111"

    videos = vk_public.videos_from_silent_list(silent)
    assert len(videos) == 2, videos
    assert videos[0]["id"] == 456248714
    assert videos[0]["title"].startswith("Обзор матча")
    assert "Армия СКА" in videos[0]["title"]  # unescape
    assert videos[0]["duration"] == 4 * 60 + 50
    assert videos[0]["date"] == 1795853561
    assert "live_status" not in videos[0]
    assert videos[1]["live_status"] == "started"
    assert videos[1]["duration"] == 0


def test_parse_duration_and_exist_payloads():
    assert vk_public._parse_duration("1:23:56") == 1 * 3600 + 23 * 60 + 56
    assert vk_public._parse_duration("4:50") == 290
    assert vk_public._parse_duration("LIVE") == 0
    assert vk_public._parse_duration(15) == 15

    ok = {"payload": [0, ["ХК Лесгафта — Динамо | 21.11.2026", "<div>", "", "", {"mvData": {}}]]}
    assert vk_public.video_exists_from_show(ok) is True
    gone = {"payload": [8, ['"Видеозапись недоступна, так как была удалена."', "false", '""']]}
    assert vk_public.video_exists_from_show(gone) is False
    weird = {"payload": [3, ["hash", "path"]]}
    assert vk_public.video_exists_from_show(weird) is None
    assert vk_public.video_exists_from_show(None) is None


def test_mvdata_to_video():
    mv = {
        "oid": -214108632, "vid": 456248632,
        "title": "ХК &quot;Университет Лесгафта&quot; - ХК &quot;Динамо&quot;",
        "desc": "Первенство<br>СПб",
        "duration": 7373, "is_live": 1, "is_active_live": 0,
        "shortVideo": False,
        "info": {"9": 1795026019},
    }
    v = vk_public.mvdata_to_video(mv)
    assert v["id"] == 456248632 and v["owner_id"] == -214108632
    assert "Университет Лесгафта" in v["title"]
    assert "Первенство" in v["description"] and "<br>" not in v["description"]
    assert v["live_status"] == "postlive"
    assert v["date"] == 1795026019
    mv["is_active_live"] = 1
    assert vk_public.mvdata_to_video(mv)["live_status"] == "started"


def main():
    tests = [
        test_wall_items_from_club_html,
        test_wall_items_from_al_html_repost,
        test_videos_from_silent_list,
        test_parse_duration_and_exist_payloads,
        test_mvdata_to_video,
    ]
    failed = 0
    for fn in tests:
        try:
            fn()
            print(f"✅ {fn.__name__}")
        except Exception as e:
            failed += 1
            print(f"❌ {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\nИтого: {len(tests) - failed} из {len(tests)} прошло")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
