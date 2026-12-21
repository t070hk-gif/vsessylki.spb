"""Calendar-year recap for the 2026 SPb age topics. No season-end posting."""
import fcntl
import json
import re
import time
from datetime import datetime,date
from pathlib import Path
from zoneinfo import ZoneInfo
from collections import Counter

import requests
import annual_cards as cards
import season_summary as ss
import year_stats as ys

BASE=Path(__file__).resolve().parent
OUT=BASE/'december_2026'
MSK=ZoneInfo('Europe/Moscow')
START=date(2026,12,1)
END=date(2026,12,31)
DATE='%d.%m.%Y'


def day(row):
    return datetime.strptime(row['date'],DATE).date()


def local_schedule(age,snapshot):
    ids={str(i) for a,_,i in ys.ps.CHAMPIONSHIP_CONFIG if a==age}
    if age in ('2016','2017','2018'):ids.add(str(ys.ps.CUP_CONFIG[age]))
    counts=Counter()
    for k,v in snapshot.items():
        if k.split('_')[0] in ids and k.endswith('.12.2026'):
            counts[datetime.strptime(k[-10:],DATE).date()]+=len(v['matches'])
    return counts


def complete(rows,known,today,local):
    # A missing game is not a postponement. A new January date for its ID is.
    if not set(known).issubset(rows):return False
    current={k:g for k,g in rows.items() if day(g).year==2026}
    counts=Counter(day(g) for g in current.values())
    if not counts or max(counts)<START or max(counts)>today:return False
    if local and (max(local)>max(counts) or local[max(counts)]>counts[max(counts)]):return False
    for g in current.values():
        if not re.fullmatch(r'\s*\d+\s*:\s*\d+(?:\s*(?:ТП|ТВ|ОТ|ПБ|БУЛ|Б|OT))?\s*',g['score'] or '',re.I):
            return False
    return True


def protocol(session,k,g):
    r=session.get('https://spb.fhr.ru/games/'+k+'/',timeout=18)
    r.raise_for_status()
    if not re.search(r'class="match-result">\s*(Окончен|Заверш[её]н)\s*<',r.text,re.I):return None
    score=re.findall(r'class="text-score">\s*(\d+)\s*<',r.text)[:2]
    if list(map(int,score))!=list(map(int,re.findall(r'\d+',g['score'])[:2])):return None
    info=ys.parse_details(r.text)
    if not info.get('box'):return None
    if sum(map(int,score))>int(ys.result_suffix(g['score'])=='ПБ') and not any(
            row[1] for rows in info['box'].values() for row in rows):return None
    if not info.get('periods') or 'match-protocol' not in r.text:return None
    if not any(info.get('keepers',{}).values()) and not info['scorers']:return None
    info.update(cards.extra(r.text))
    return info


def make_data(age,seed,rows,cache,session,tour,folder):
    games=[]
    for k,rec in seed['spring'].items():
        assert rec['date'].startswith('2026-')
        games.append(dict(rec,gid=k,info=cache.get(k,{})))
    fetched=folder/'checked.json'
    verified=ss.read(fetched)
    for k,g in rows.items():
        dt=day(g)
        if dt.year!=2026:continue
        score=g['score']
        a,b=map(int,re.match(r'\s*(\d+)\s*:\s*(\d+)',score).groups())
        if re.search('Т[ПВ]',score):
            info=cache.get(k) or dict(periods=[],pim=0)
        elif dt>=date(2026,12,19) or k not in cache:
            signature=[ys.DETAILS_VERSION,g['date'],score,g['team1'],g['team2']]
            if verified.get(k,{}).get('signature')!=signature:
                info=protocol(session,k,g)
                if info is None:continue
                verified[k]=dict(signature=signature,info=info)
                cards.store(fetched,verified)
                time.sleep(.25)
            info=verified[k]['info']
        else:
            info=cache[k]
        suffix=ys.result_suffix(score)
        games.append(dict(gid=k,date=dt,time=g['time'],team1=g['team1'],team2=g['team2'],a=a,b=b,suffix=suffix,info=info))
    import fh_year
    primary=fh_year.refresh({age})
    games=fh_year.convert(age,games,datetime(2026,12,31),primary)
    if not games or max(x['date'].date() for x in games)<max(day(r) for r in rows.values() if day(r).year==2026):return None
    if not games or any(x['source']=='missing' for x in games):return None
    import annual_groups
    annual_groups.split(age,games,primary,tour,folder)
    data=cards.build({}, {age:tour},{age:games},datetime(2026,12,31),folder/'draft.json')
    if not data or data['ages'][age]['total']['games']!=len(games):raise ValueError('Неполный набор игр')
    data['final']=True
    data['ages'][age]['final']=True
    return data


def publish(age,data,marker,post=None):
    if marker.exists():return False
    topic=ys.ps.TOPIC_IDS[age]
    if not topic:raise ValueError('Отсутствует тема')
    media=[]
    files={}
    for i in range(1,cards.PAGES+1):
        tag=f'card{i}'
        files[tag]=(tag+'.png',cards.render(data,age,page=i),'image/png')
        media.append(dict(type='photo',media='attach://'+tag))
    import annual_groups
    media[0]['caption']=annual_groups.caption(data,age)
    payload=dict(chat_id=ys.TG_CHAT_ID,message_thread_id=topic,media=json.dumps(media,ensure_ascii=False))
    with marker.open('x') as out:
        json.dump(dict(status='pending',topic=topic,time=datetime.now(MSK).isoformat()),out)
    try:
        result=(post or requests.post)('https://api.telegram.org/bot'+ys.TG_BOT_TOKEN+'/sendMediaGroup',
                                      data=payload,files=files,timeout=100).json()
    except requests.exceptions.ConnectionError as exc:
        # Retry only failures before Telegram could have received the request.
        from urllib3.exceptions import NewConnectionError
        reason=getattr(exc.args[0],'reason',None) if exc.args else None
        if isinstance(exc,requests.exceptions.ConnectTimeout) or isinstance(reason,NewConnectionError):
            marker.unlink()
        raise
    if result.get('ok') is False:
        marker.unlink()
        raise RuntimeError('Telegram '+str(result.get('error_code')))
    ids=[m['message_id'] for m in result['result']]
    if len(ids)!=cards.PAGES:raise ValueError('Неполное подтверждение Telegram')
    cards.store(marker,dict(status='sent',ids=ids,topic=topic))
    return True


def run(today=None,preview=False):
    today=today or datetime.now(MSK).date()
    if not START<=today<date(2027,2,1):return
    OUT.mkdir(exist_ok=True)
    with (OUT/'lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        seeds=ss.read(BASE/'december_baseline.json')
        snapshot=ss.read(ys.ps.LIVE_SNAPSHOT_FILE)
        session=None
        cache=None
        for tid,slug,tour,ages in ys.CUR_SEASON:
            for age,uid in ages.items():
                folder=OUT/age
                marker=folder/'delivery.json'
                if marker.exists():
                    if ss.read(marker).get('status')=='pending':print('Проверить отправку',age)
                    continue
                try:
                    seed=seeds[age]
                    local=local_schedule(age,snapshot)
                    known=ss.read(folder/'calendar.json') or seed['autumn']
                    last=max([datetime.strptime(d,DATE).date() for d in known.values()]+list(local))
                    print(age,'дата проверки',last)
                    if last>today:
                        # Recheck once each evening for a move to an earlier date.
                        if datetime.now(MSK).hour!=21 or datetime.now(MSK).minute>=10:continue
                    folder.mkdir(exist_ok=True)
                    if session is None:session=ys.spb_fhr_client.create_session()
                    t=dict(ages=ages,slug=slug,tid=tid)
                    rows=ss.calendar(ys,session,t,age)
                    if not set(known).issubset(rows):
                        print('Календарь неполон',age)
                        continue
                    updated={k:g['date'] for k,g in rows.items() if day(g).year==2026}
                    if updated:cards.store(folder/'calendar.json',updated)
                    if not complete(rows,known,today,local):continue
                    if cache is None:cache=ss.read(ys.CACHE_FILE)
                    data=make_data(age,seed,rows,cache,session,tour,folder)
                    if not data or preview:continue
                    # Re-read after the protocol fetch in case a fixture changed.
                    if ss.calendar(ys,session,t,age)!=rows:continue
                    parts={}
                    for part in ('А','Б','all'):
                        path=folder/('group_'+part+'.json')
                        if not path.exists():continue
                        receipt=folder/('delivery_'+part+'.json')
                        if not receipt.exists():publish(age,ss.read(path),receipt)
                        parts[part]=ss.read(receipt)
                        if parts[part]['status']!='sent':break
                        time.sleep(4)
                    if parts and all(v['status']=='sent' for v in parts.values()):
                        cards.store(marker,dict(status='sent',topic=ys.ps.TOPIC_IDS[age],groups=parts,ids=[i for v in parts.values() for i in v['ids']]))
                        print('Итоги отправлены',age)
                except Exception as e:
                    print('Итоги отложены',age,type(e).__name__)


if __name__=='__main__':
    import sys
    run(preview='--live' not in sys.argv)
