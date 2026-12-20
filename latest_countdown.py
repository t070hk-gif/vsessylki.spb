"""Keep the latest match post in each Telegram topic on Moscow time."""
from datetime import datetime
import fcntl
import json
from pathlib import Path
import re
import tempfile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
MSK = ZoneInfo("Europe/Moscow")


def today():
    return datetime.now(MSK).date()


def topics(ps):
    ids = {str(code): ps.TOPIC_IDS[age] for age, _, code in ps.CHAMPIONSHIP_CONFIG}
    ids.update({str(code): ps.TOPIC_IDS[age] for age, code in ps.CUP_CONFIG.items()})
    ids.update({c["key"]: ps.TOPIC_IDS[c["age"]] for c in ps.JUNIOR_TOURNAMENTS
                if c["age"] in ps.TOPIC_IDS})
    return ids


def latest(state, mapping):
    selected = {}
    for key, row in state.items():
        topic = mapping.get(key.split('_', 1)[0])
        mid = row.get("message_id")
        if topic and mid and mid > selected.get(topic, (0, None))[0]:
            selected[topic] = (mid, key)
    return {key: topic for topic, (_, key) in selected.items()}


def media_source(key, row):
    stem = re.sub(r"[^0-9A-Za-z_.-]", "_", key)
    fp = str(row.get("image_fp") or "")
    if fp.startswith(("mixed:", "announce:")):
        return ROOT / 'announce_images' / (stem + ('_mixed' if fp.startswith('mixed:') else '') + '.png')
    if fp.startswith('['):
        return ROOT / 'results_images' / (stem + '.png')
    return None


def jobs(state, mapping, now):
    current = latest(state, mapping)
    for key, row in state.items():
        topic = mapping.get(key.split('_', 1)[0])
        if not topic or not row.get('message_id'):continue
        try:game = datetime.strptime(key[-10:], "%d.%m.%Y").date()
        except ValueError:continue
        if game.month != 12:continue
        live = key in current and game.year == (now.year if now.month==12 else now.year-1)
        target = now if live else game
        previous = row.get('countdown_on',game.isoformat())
        if previous == target.isoformat():continue
        if live and now.month == 1 and previous.startswith(f'{now.year}-01-') and now.day>2:continue
        yield key, topic, target


def refresh():
    import post_schedule as ps
    import festive
    import requests
    from PIL import Image
    with (ROOT / 'latest_countdown.lock').open('a') as lock:
        try:fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:return
        mapping = topics(ps)
        state = ps.load_state()
        for key,topic,target in jobs(state,mapping,today()):
            row = state[key]
            mid = row['message_id']
            path = media_source(key,row)
            if not path or not path.is_file():
                print(key,'Нет исходного баннера')
                continue
            try:
                with tempfile.TemporaryDirectory() as folder:
                    dest=Path(folder)/'header.mp4'
                    with Image.open(path) as im:
                        festive.animate(im,str(dest),date_label=target.strftime('%d.%m.%Y'))
                    with ps._posting_lock():
                        saved=ps.load_state()
                        if saved.get(key)!=row or (key,topic,target) not in jobs(saved,mapping,today()):
                            continue
                        media=dict(type='animation',media='attach://anim',caption=row['caption'],parse_mode='HTML')
                        data=dict(chat_id=ps.TG_CHAT_ID,message_id=mid,media=json.dumps(media),
                                  reply_markup=ps._build_share_buttons(topic,mid))
                        with dest.open('rb') as video:
                            result=requests.post(f'https://api.telegram.org/bot{ps.TG_BOT_TOKEN}/editMessageMedia',
                                                 data=data,files={'anim':video},timeout=(6,45)).json()
                        if not result.get('ok') and 'message is not modified' not in result.get('description',''):
                            print(key,mid,'Telegram',result.get('error_code'))
                            continue
                        saved[key]['countdown_on']=target.isoformat()
                        ps._atomic_json(ps.STATE_FILE,saved)
                        print(key,mid,target,'OK')
            except Exception as exc:
                print(key,mid,type(exc).__name__)


if __name__=='__main__' and today().month in (12,1):
    refresh()
