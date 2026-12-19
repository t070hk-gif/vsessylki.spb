"""One season per competition, keyed by the federation's season identifier."""
from pathlib import Path
from datetime import datetime, date
from zoneinfo import ZoneInfo
import fcntl
import json
import re
import time

import requests
import annual_cards as cards

ROOT=Path(__file__).resolve().parent
MOSCOW=ZoneInfo('Europe/Moscow')
LIST_AJAX = ("https://spb.fhr.ru/fhr-ajax/SXRwcm9maXRcQXBwXEFqYXhcQWpheFRvdXJuYW1lbnRz/"
             "Z2V0VG91cm5hbWVudHNMaXN0/?season={season}")
WANT = re.compile(r"/tournaments/((?:pervenstvo-spb|kubok-federatsii-spb)-(\d{6,}))/")


def tournaments(text, start):
    found={}
    for part in re.split(r'<div class="comp-card[^"]*">',text)[1:]:
        item=WANT.search(part)
        if not item:continue
        slug,tid=item.groups()
        period=re.search(r'class="comp-period"[^>]*>(.*?)</span>',part,re.S)
        dates=re.findall(r'\d{2}\.\d{2}\.\d{4}',period.group(1) if period else '')
        if not dates:continue
        first=datetime.strptime(dates[0],'%d.%m.%Y').date()
        if first.year!=start:continue
        end=datetime.strptime(dates[1],'%d.%m.%Y').date() if len(dates)==2 else None
        ages={age:uid for uid,age in re.findall(re.escape(slug)+r'-year-(\d+)/"[^>]*>\s*(20\d\d)',part)}
        if not ages:continue
        tour='ПЕРВЕНСТВО' if slug.startswith('pervenstvo') else 'КУБОК ФЕДЕРАЦИИ'
        found[tid]=dict(slug=slug,tid=tid,tour=tour,first=first,end=end,ages=ages)
    return found


def discover(session,start):
    r=session.get(LIST_AJAX.format(season=f'{start}-{start+1}'),timeout=25,
                  headers={'X-Requested-With':'XMLHttpRequest','Referer':'https://spb.fhr.ru/tournaments/'})
    r.raise_for_status()
    try:
        text=json.dumps(r.json(),ensure_ascii=False).replace('\\"','"')
    except ValueError:
        text=r.text
    return tournaments(text,start)


def calendar(ys,session,t,age):
    uid=t['ages'][age]
    groups=ys.prev_groups(session,t['slug'],uid) or [('Все',None)]
    rows={}
    for _,gid in groups:
        batch=ys.ps._spb_calendar_rows(session,t['tid'],t['slug'],uid,gid)
        if not batch:raise ValueError(f'Пустая группа {gid}')
        for game in batch:
            k=game['game_id']
            if k in rows and game!=rows[k]:raise ValueError('Несовпадение между этапами')
            rows[k]=game
    return rows


def eligible(t,today,rows,known):
    if not rows or not set(known).issubset(rows):return False
    if not t['end'] or today<t['end']:return False
    for g in rows.values():
        day=datetime.strptime(g['date'],'%d.%m.%Y').date()
        if day<t['first'] or day>today:return False
        sc=re.fullmatch(r'\s*(\d+)\s*:\s*(\d+)(?:\s*(?:ОТ|ПБ|Б|OT|БУЛ|ТП|ТВ))?\s*',g['score'] or '',re.I)
        if not sc:return False
    return True


def collect_age(ys,session,t,rows,today,cache):
    result=[]
    for gid,g in rows.items():
        d=datetime.strptime(g['date'],'%d.%m.%Y')
        sc=re.match(r'\s*(\d+)\s*:\s*(\d+)',g['score'] or '')
        if not sc or not t['first']<=d.date()<=today:continue
        if re.search(r'Т[ПВ]',g['score']):
            info=dict(periods=[],pim=0)
        else:
            info=ys.game_details(session,gid,cache)
        result.append(dict(gid=gid,date=d,time=g['time'],team1=g['team1'],team2=g['team2'],
                           a=int(sc[1]),b=int(sc[2]),suffix=ys.result_suffix(g['score']),info=info))
    return result


def last_games_finished(session,rows):
    last=max(datetime.strptime(g['date'],'%d.%m.%Y') for g in rows.values())
    for gid,g in rows.items():
        if g['date']!=last.strftime('%d.%m.%Y'):continue
        if re.search(r'Т[ПВ]',g['score'] or ''):continue
        r=session.get(f'https://spb.fhr.ru/games/{gid}/',timeout=20)
        r.raise_for_status()
        if not re.search(r'class="match-result">\s*(Окончен|Заверш[её]н)\s*<',r.text,re.I):return False
    return True


def send(data,age,chat,topic,marker,token,post=None):
    if marker.exists():return False
    media=[]
    files={}
    for i in range(1,cards.PAGES+1):
        tag='card'+str(i)
        files[tag]=(tag+'.png',cards.render(dict(data,final=True),age,page=i),'image/png')
        media.append(dict(type='photo',media='attach://'+tag))
    db=data['ages'][age]
    media[0]['caption']=(f"🏒 Итоги сезона {data['season']} • {age} г.р.\n"
                         f"{db['span']} • Матчей: {db['total']['games']}\n"
                         "Личная статистика сезона — https://t.me/HockeySPBSchedule_Bot?start=stats")
    payload={'chat_id':chat,'media':json.dumps(media,ensure_ascii=False)}
    if topic is not None:payload['message_thread_id']=topic
    with marker.open('x') as out:
        json.dump({'status':'pending','when':datetime.now(MOSCOW).isoformat()},out)
    try:
        result=(post or requests.post)('https://api.telegram.org/bot'+token+'/sendMediaGroup',
                                      data=payload,files=files,timeout=120).json()
    except requests.exceptions.ConnectionError as exc:
        # Retry only failures before Telegram could have received the request.
        from urllib3.exceptions import NewConnectionError
        reason=getattr(exc.args[0],'reason',None) if exc.args else None
        if isinstance(exc,requests.exceptions.ConnectTimeout) or isinstance(reason,NewConnectionError):
            marker.unlink()
        raise
    if result.get('ok') is False:
        marker.unlink()
        raise RuntimeError('Отказ Telegram '+str(result.get('error_code')))
    ids=[m['message_id'] for m in result['result']]
    if len(ids)!=cards.PAGES:raise ValueError('Не все карточки подтверждены')
    cards.store(marker,dict(status='sent',ids=ids))
    return True


def read(path):
    return json.loads(path.read_text(encoding='utf8')) if path.exists() else {}


def run(ys, today=None, preview=False):
    today=today or datetime.now(MOSCOW).date()
    start=today.year-int(today.month<8)
    if start<2026:return
    with (ROOT/'.season.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        session=ys.spb_fhr_client.create_session()
        tours=discover(session,start)
        if not tours:raise ValueError('Не найдены турниры сезона')
        previous=read(cards.SEASON_INDEX)
        label=f'{start}/{(start+1)%100:02}'
        if previous.get('season')!=label:previous={}
        folder=ROOT/'season_reports'/str(start)
        folder.mkdir(exist_ok=True,parents=True)
        cache=read(ys.CACHE_FILE)
        data=dict(period=today.strftime('%d.%m.%Y'),season=label,ages={})
        for tid,t in tours.items():
            for age in t['ages']:
                old=previous.get('ages',{}).get(age)
                marker=folder/f'{tid}-{age}-admin.json'
                try:
                    if marker.exists() and old:
                        data['ages'][age]=old
                        if read(marker).get('status')=='pending':print('[WARN] Проверьте доставку',marker.name)
                        continue
                    rows=calendar(ys,session,t,age)
                    known_path=folder/f'{tid}-{age}-games.json'
                    known=read(known_path)
                    if not set(known).issubset(rows):
                        raise ValueError('Календарь стал короче')
                    cards.store(known_path,sorted(set(known) | {k for k,g in rows.items() if g["score"]}))
                    ready=eligible(t,today,rows,known) and last_games_finished(session,rows)
                    games=collect_age(ys,session,t,rows,today,cache)
                    if not games:continue
                    cards.store(ys.CACHE_FILE,cache)
                    path=folder/f'{tid}-{age}-data.json'
                    one=cards.build({}, {age:t['tour']},{age:games},datetime.combine(today,datetime.min.time()),path,season=label)
                    entry=one['ages'][age]
                    entry['period']=one['period']
                    data['ages'][age]=entry
                    print('[Сезон]',label,age,len(games),'/',len(rows),'готов' if ready else 'сбор')
                    if ready and len(rows)==entry['total']['games'] and not preview:
                        if send(one,age,ys.ADMIN_ID,None,marker,ys.TG_BOT_TOKEN):time.sleep(3)
                except Exception as exc:
                    print('[WARN] Сезон',label,age,type(exc).__name__)
                    if old and age not in data['ages']:data['ages'][age]=old
        for age,entry in previous.get('ages',{}).items():data['ages'].setdefault(age,entry)
        if data['ages']:cards.store(cards.SEASON_INDEX,data)
