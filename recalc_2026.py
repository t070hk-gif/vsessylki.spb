"""Recalculate the annual index. No Telegram operations."""
from datetime import datetime,date
from pathlib import Path
import fcntl,json,requests,time
import december_report as dr, annual_cards as cards, annual_groups, fh_year as fh, fh_schedule
from season_summary import calendar,read
BASE=Path(__file__).resolve().parent
OUT=BASE/'december_2026'
def fixtures(session,age):
    games={}
    for tid,year in fh.SOURCES.items():
        if year!=age or int(tid)<6500:continue
        r=session.get('https://fhspb.ru/Schedule',params={'TournamentID':tid,'Month':12},timeout=18)
        r.raise_for_status()
        batch={x['match_id']:x for x in fh_schedule.parse(r.content.decode()) if x['date'].endswith('.12.2026') and x['tournament_id']==tid}
        if not batch:raise ValueError('calendar')
        games.update(batch)
    return games

def ready(games,today,known):
    if not games or not set(known).issubset(games):return False
    for g in games.values():
        if datetime.strptime(g['date'][-10:],dr.DATE).date()>today or not g['score']:return False
        fh.result(g)
    return True

def process(age,tour,t,session,sp,today,local):
    folder=OUT/age
    folder.mkdir(exist_ok=True,parents=True)
    state=folder/'recalc.json'
    old=read(state)
    if old.get('done'):return
    if old.get('last','')>today.isoformat():return
    games=fixtures(session,age)
    last=max(datetime.strptime(x['date'][-10:],dr.DATE).date() for x in games.values())
    if not set(old.get('ids',[])).issubset(games):raise ValueError('missing fixtures')
    record=dict(ids=sorted(games),last=last.isoformat(),done=False)
    cards.store(state,record)
    if max(local,default=last)>today or not ready(games,today,old.get('ids',[])):
        print(age,'ожидание',last);return
    rows=calendar(dr.ys,sp,t,age)
    if not rows or any(today<dr.day(x)<=dr.END for x in rows.values()):return
    primary=fh.refresh({age})
    matches=fh.convert(age,[],datetime(2026,12,31),primary)
    if {x['fh_id'] for x in matches if x['date'].month==12}!=set(games):raise ValueError('incomplete')
    missing=[x for x in matches if x['source']=='missing']
    if missing:
        fallback=[]
        for k,r in rows.items():
            if not r['score']:continue
            for x in missing:
                if dr.day(r)!=x['date'].date():continue
                if any(fh.canonical(r[f],age)!=fh.canonical(x[f],age) for f in ('team1','team2')):continue
                expected=dict(r,score=primary[x['fh_id']]['score'])
                info=dr.protocol(sp,k,expected)
                if info:fallback.append(dict(x,gid=k,info=info))
        matches=fh.convert(age,fallback,datetime(2026,12,31),primary)
    if any(x['source']=='missing' for x in matches):
        print(age,'ожидание протоколов');return
    if fixtures(session,age)!=games:return
    target=folder/'recalculated'
    target.mkdir(exist_ok=True)
    parts=annual_groups.split(age,matches,primary,tour,target)
    data=cards.build({}, {age:tour},{age:matches},datetime(2026,12,31),target/'annual.json')
    db=data['ages'][age]
    for metric,n in db['total'].items():
        if sum(d['ages'][age]['total'][metric] for d in parts.values())!=n:raise ValueError(metric)
    index=read(cards.INDEX)
    if index['ages'][age]['total']['games']>len(matches):raise ValueError('shrink')
    db.update(final=True,period=last.strftime(dr.DATE))
    index['ages'][age]=db
    index['period']=max(datetime.strptime(index['period'],dr.DATE).date(),last).strftime(dr.DATE)
    cards.store(cards.INDEX,index)
    cards.store(state,dict(record,done=True,total=db['total']))
    print(age,'пересчитано',len(matches))

def run():
    today=datetime.now(dr.MSK).date()
    if not date(2026,12,26)<=today<date(2027,2,1):return
    with (OUT/'lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        snap=read(dr.ys.ps.LIVE_SNAPSHOT_FILE)
        with requests.Session() as session,dr.ys.spb_fhr_client.create_session() as sp:
            for tid,slug,tour,ages in dr.ys.CUR_SEASON:
                for age in ages:
                    try:process(age,tour,dict(tid=tid,slug=slug,ages=ages),session,sp,today,dr.local_schedule(age,snap))
                    except Exception as e:print(age,'повторить',type(e).__name__)
if __name__=='__main__':run()
