"""Calendar-year source: FHSPB match schedules and signed match reports."""
import re,html,json,time,os
from pathlib import Path
from datetime import datetime
import requests
BASE=Path(__file__).resolve().parent
def clean(raw):
    return ' '.join(html.unescape(re.sub('<[^>]+>',' ',raw)).split())
def rows(table):
    for tr in re.findall(r'<tr\b.*?</tr>',table,re.S):
        cells=[clean(c) for c in re.findall('<td.*?</td>',tr,re.S)]
        if cells:yield cells
def num(s):
    return int(s) if s.isdigit() else 0
def parse(src,x):
    info=dict(box={},roster={},keepers={},seconds={},goalie_stats={},penalty_sides=[0,0],pim=0)
    teams=[x['team1'],x['team2']]
    for part in re.split(r'<h4 class="subheader">',src)[1:]:
        name=clean(part.split('</h4>')[0])
        if name not in teams:continue
        i=teams.index(name)
        s=str(i+1)
        for t in re.findall(r'<table\b.*?</table>',part,re.S):
            if '>Минут</th>' in t:
                for r in rows(t):
                    if len(r)==4 and 'мин' in r[2]:
                        info['penalty_sides'][i]+=sum(map(int,re.findall(r'\d+',r[2])))
            if '>Амп</th>' in t:
                box=[]
                for r in rows(t):
                    if len(r)!=8 or r[2]!='Да':continue
                    player=re.sub(r'^\d+\s+','',r[0])
                    player=re.sub(r' [АК]$','',player)
                    box.append([player,num(r[4]),num(r[5])])
                if box:
                    info['box'][s]=box
                    info['roster'][s]=[v[0] for v in box]
            if '>Бр</th>' in t and '>Вратарь</th>' in t:
                info['keepers'][s]=[]
                info['seconds'][s]={}
                info['goalie_stats'][s]={}
                for r in rows(t):
                    if len(r)!=7 or r[1]!='Да' or not re.fullmatch(r'\d+:\d\d',r[2]):continue
                    secs=sum(int(a)*b for a,b in zip(r[2].split(':'),(60,1)))
                    if not secs:continue
                    player=re.sub(r'^\d+\s+','',r[0])
                    info['keepers'][s].append([player,num(r[3])])
                    info['seconds'][s][player]=secs
                    if r[4].isdigit() and num(r[4])>=num(r[3]):
                        info['goalie_stats'][s][player]=[num(r[4]),num(r[3])]
    info['pim']=sum(info['penalty_sides'])
    return info if len(info['box'])==2 else None

SOURCES = {str(t):str(2000+age) for start,years in (
    (6362,[8,9,10,10,11,11,12,12,13,13,14,14,15,16,17]),
    (6571,[9,10,11,11,12,12,13,13,14,14,15,15,16,17,18]))
    for t,age in enumerate(years,start)}
FILE=BASE/'fh_annual_2026.json'

def team(name,age):
    return re.sub(r' '+age[-2:]+r'(?= $|$| \d$)','',name).replace('ГудГол 2025','ГудГол')

def canonical(n,age):
    import post_schedule as ps
    name=ps.normalize_team_name(n)
    name=name.replace('сш № 1 московского района','сш №1').replace('сестрорецк (сшор им. в. коренькова)','сестрорецк').replace('гудгол 2025','гудгол')
    if age=='2013' and name=='шайба 2':return 'шайба'
    return name

def result(x):
    m=re.fullmatch(r'\s*(\d+)\s*:\s*(\d+)\s*(ПБ|ОТ|ТР|ТП|ТВ)?\s*',x['score'])
    if not m:raise ValueError(x['match_id'])
    return int(m[1]),int(m[2]),'ТП' if m[3] in ('ТР','ТВ') else m[3] or ''

def convert(age,spb,end,cache):
    import year_stats as ys
    lookup={}
    for x in spb:
        k=(str(x['date'])[:10],canonical(x['team1'],age),canonical(x['team2'],age),x['a'],x['b'])
        lookup[k]=x
    out=[]
    for mid,g in cache.items():
        if g['age']!=age:continue
        date=datetime.strptime(g['date'][-10:],'%d.%m.%Y')
        if date.date()>end.date():continue
        a,b,suffix=result(g)
        first,second=[team(g['team'+i],age) for i in '12']
        info=g.get('info')
        gid='fh'+mid
        source='fhspb'
        if suffix=='ТП':
            info=dict(pim=0,keepers={})
            source='technical'
        elif not info:
            k=(str(date.date()),canonical(first,age),canonical(second,age),a,b)
            other=lookup.get(k)
            if not other or not other['info'].get('box'):other=g.get('backup')
            if other and other['info'].get('box'):
                info=other['info']
                gid=str(other.get('gid') or info.get('gid') or gid)
                source='spb'
            else:
                info=dict(pim=0,keepers={})
                source='missing'
        ys.bind_teams(info,first,second)
        out.append(dict(gid=gid,date=date,time=g['time'],team1=first,team2=second,a=a,b=b,suffix=suffix,info=info,source=source,fh_id=mid))
    return out

def refresh(ages):
    import annual_cards as cards,fcntl
    from fh_schedule import parse as calendar
    with (BASE/'.fh_year.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        cache=json.loads(FILE.read_text())
        with requests.Session() as session:
            for tid,age in SOURCES.items():
                if age not in ages or int(tid)<6500:continue
                r=session.get('https://fhspb.ru/Schedule',params=dict(TournamentID=tid,Month=12),timeout=15)
                r.raise_for_status()
                month={x['match_id']:x for x in calendar(r.content.decode()) if x['date'].endswith('.12.2026') and x['score']}
                previous={k for k,x in cache.items() if x['tournament_id']==tid and x['date'].endswith('.12.2026')}
                if not previous.issubset(month):raise ValueError('Неполный календарь ФХСПб '+age)
                for k,x in month.items():
                    old=cache.get(k,{})
                    if any(old.get(field)!=x[field] for field in ('team1','team2','score','date')):
                        cache[k]=dict(x,age=age)
            for x in cache.values():
                if x['age'] not in ages or x.get('info') or result(x)[2]=='ТП':continue
                if time.time()-x.get('checked',0)<21600:continue
                try:
                    r=session.get(x['protocol_url'],timeout=12)
                    if r.status_code==429:break
                    r.raise_for_status()
                    x['info']=parse(r.content.decode(),x)
                    x['checked']=time.time()
                except requests.RequestException:break
                time.sleep(.3)
        cards.store(FILE,cache)
        return cache
