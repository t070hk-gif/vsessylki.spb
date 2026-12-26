"""Private 2026 cards. Local index, separate from subscription settings."""
import hashlib
import html
import io
import json
import os
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
INDEX = BASE / 'annual_2026.json'
YEAR = 2026
SEASON_INDEX = BASE / "season_current.json"
PAGE = 10
PAGES = 8
_guard = threading.Lock()
_busy = set()
_cached = None
_stamp = None


def form(n, one, few, many):
    """Форма существительного после целого числа, включая 11–14."""
    n=abs(n)
    if 11 <= n % 100 <= 14:
        return many
    if n % 10 == 1:
        return one
    return few if 2 <= n % 10 <= 4 else many


def matches(n):
    return form(n, "матч", "матча", "матчей")


def points(n):
    return form(n, "очко", "очка", "очков")


def goals_label(n):
    return form(n, "гол", "гола", "голов")


def assists_label(n):
    return form(n, "передача", "передачи", "передач")


def overview_tiles(q, team_count):
    return [
        (q["games"], matches(q["games"])),
        (team_count, form(team_count,"команда","команды","команд")),
        (q["dry"], form(q["dry"],"сухой матч","сухих матча","сухих матчей")),
        (f"{q['pim']:,}".replace(","," "),form(q["pim"],"штрафная минута","штрафные минуты","штрафных минут")),
        (q["ot"], form(q["ot"],"победа","победы","побед")+" в овертайме"),
        (q["so"], form(q["so"],"серия","серии","серий")+" буллитов"),
    ]


def key(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def store(path, obj):
    tmp = path.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(',', ':')), encoding='utf8')
    tmp.replace(path)


def extra(source):
    """Use only consecutive goalie intervals, including empty net and substitutions."""
    import spb_protocol
    events = spb_protocol.parse_events(source)
    result = {}
    for side, field in [('1','left'),('2','right')]:
        timeline = [(round(e['minute']*60), e[field]['name']) for e in events
                    if e['minute'] is not None and e[field] and
                    (e['kind']=='keepers' or e['label'].lower().startswith('вратар'))]
        timeline.reverse()
        if not timeline or timeline[0][0] != 0 or timeline[-1][0] < 1800:
            continue
        if not any(timeline[-1][0] == n*60 for n in (30,36,40,45,48,50,54,60,65)):
            continue
        if any(b<a for (a,_),(b,_) in zip(timeline,timeline[1:])):
            continue
        minutes = Counter()
        for (start,name),(end,_) in zip(timeline,timeline[1:]):
            minutes[name] += end-start
        result[side] = dict(minutes)
    tables = [t for t in re.findall(r'<table\b.*?</table>',source,re.S) if 'cell player' in t]
    rosters = {}
    if len(tables)==2:
        for i,table in enumerate(tables,1):
            # Skaters only. A backup goalie on the roster may not have played.
            section = re.split('защитники|нападающие',table,1,flags=re.I)
            if len(section)>1:
                rosters[str(i)]=re.findall(r'class="text">([^<>]+)</span>',section[1])
    return dict(seconds=result, roster=rosters)


def build(stats, tours, games, end, target=INDEX, season=None):
    import year_stats as ys
    data = dict(period=end.strftime('%d.%m.%Y'), ages={})
    if season:data["season"]=season
    elif games and all(x.get('source') for xs in games.values() for x in xs):data['source']='fhspb' 
    for age, rows in games.items():
        teams={}
        seen=set()
        totals=Counter()
        months=defaultdict(Counter)
        highlights=[]
        for x in sorted(rows,key=lambda a:(str(a['date']),a['time'])):
            info=x['info']
            gid=str(x.get('gid') or info['gid'])
            if gid in seen:
                continue
            seen.add(gid)
            dt=str(x['date'])[:10]
            names=[' '.join(ys._team(x['team'+s]).split()) for s in ('1','2')]
            if not all(names) or names[0]==names[1]:
                continue
            a,b=x['a'],x['b']
            ys.bind_teams(info,x['team1'],x['team2'])
            technical=x['suffix'] in ('ТП','ТВ')
            pb=x['suffix']=='ПБ'
            goals=a+b-int(pb)
            totals.update(dict(games=1,goals=goals,pim=info.get('pim',0),ot=int(x['suffix']=='ОТ'),
                               so=int(pb),dry=int(min(a,b)==0 and not pb),close=int(abs(a-b)==1)))
            months[dt[:7] if season else dt[5:7]].update(dict(games=1,goals=goals))
            highlights.append([abs(a-b),goals,dt,' — '.join(names),f"{a}:{b} {x['suffix']}".strip()])
            for idx,(u,v) in enumerate(((a,b),(b,a))):
                s=str(idx+1)
                name=names[idx]
                team=teams.setdefault(key(name),dict(name=name,players={},games=0,w=0,run=0,best=0,dry=0,played=0,gf=0,ga=0,pim=0,protocols=0))
                team['games']+=1
                team['w']+=int(u>v)
                team['run']=team['run']+1 if u>v else 0
                team['best']=max(team['best'],team['run'])
                team['dry']+=int(v==0 and not pb)
                if not technical:
                    team['played']+=1
                    team['gf']+=u-int(pb and u>v)
                    team['ga']+=v-int(pb and v>u)
                    if info.get('penalty_sides') and (any(info.get('keepers',{}).values()) or info.get('scorers') or info.get('box')):
                        team['pim']+=info['penalty_sides'][idx]
                        team['protocols']+=1
                def person(raw,role):
                    n=' '.join(raw.split())
                    if not n or n.lower().startswith(('пустые ворота','пустые ворот','пустые','ворота пуст')):
                        return None
                    return team['players'].setdefault(key(role+n.casefold()),dict(name=n,role=role,rows=[]))
                keep=[n for n,_ in info.get('keepers',{}).get(s,[]) if n and 'пуст' not in n.lower()]
                times=info.get('seconds',{}).get(s)
                if times is not None:
                    keep=[n for n,sec in times.items() if sec>0 and 'пуст' not in n.lower()]
                if technical:continue
                keep=set(keep)
                for n in sorted(keep):
                    player=person(n,'g')
                    if player is None:continue
                    secs=info.get('seconds',{}).get(s,{}).get(n)
                    if secs==0:continue
                    clean=v==0 and not pb
                    player['rows'].append([dt,names[1-idx],f'{u}:{v}',gid,s,secs,
                                           int(clean and len(keep)==1),int(clean and len(keep)>1)]+info.get('goalie_stats',{}).get(s,{}).get(n,[None,None]))
                counts=defaultdict(lambda:[0,0])
                for kind,stat in enumerate(['scorers','assists']):
                    for n,t in info.get(stat,[]):
                        if not t:continue
                        if ' '.join(ys._team(t).split())==name:
                            counts[n][kind]+=1
                for n in info.get('roster',{}).get(s,[]):
                    if len(n.split())>=2 and not any(ch.isdigit() for ch in n):person(n,'p')
                for n,(goals_n,passes) in counts.items():
                    player=person(n,'p')
                    if player:player['rows'].append([dt,names[1-idx],goals_n,passes])
        if not teams:continue
        best=max(highlights)
        close=max((v for v in highlights if v[0]==1),default=None)
        dates=[h[2] for h in highlights]
        span=' — '.join(datetime.fromisoformat(x).strftime('%d.%m.%Y') for x in (min(dates),max(dates)))
        data['ages'][age]=dict(span=span,teams=teams,total=totals,months=months,best=best,richest=max(highlights,key=lambda h:(h[1],-h[0])),close=close,tour=tours[age])
    if not data['ages']:raise ValueError('нет данных')
    if data.get('source')=='fhspb':
        for age,db in data['ages'].items():
            db['sources']=Counter(x['source'] for x in games[age])
            if db['total']['games']!=len(games[age]) or not db['sources']['fhspb']:
                raise ValueError('Ошибка проверки матчей '+age)
    if target.exists():
        prev=json.loads(target.read_text())
        if datetime.strptime(prev['period'],'%d.%m.%Y').date()>end.date():return
        for age,old in prev['ages'].items():
            if data.get('source')=='fhspb' and prev.get('source')!='fhspb' and age in data['ages']:continue
            if age not in data['ages'] or data['ages'][age]['total']['games'] < old['total']['games']:
                raise ValueError('неполный календарь '+age)
    store(target,data)
    return data


def load():
    global _cached,_stamp
    folders=sorted((BASE/'december_2026').glob('*/delivery.json'))
    states=sorted((BASE/'december_2026').glob('*/recalc.json'))
    stamp=(tuple((f.parent.name,f.stat().st_mtime_ns) for f in states),INDEX.stat().st_mtime_ns,tuple((f.parent.name,f.stat().st_mtime_ns) for f in folders))
    if stamp!=_stamp:
        _cached=json.loads(INDEX.read_text(encoding='utf8'))
        for f in folders:
            try:
                if json.loads(f.read_text()).get('status')!='sent':continue
                age=f.parent.name
                if _cached.get('source')=='fhspb':
                    draft=json.loads((f.parent/'draft.json').read_text(encoding='utf8'))
                    if draft.get('source')=='fhspb' and draft['ages'][age]['total']['games']>_cached['ages'][age]['total']['games']:
                        _cached['ages'][age]=draft['ages'][age]
                        _cached['ages'][age].update(final=True,period=draft['ages'][age]['span'][-10:])
                        continue
                    _cached['ages'][age].update(final=True,period=_cached['period'])
                    continue
                final=json.loads((f.parent/'draft.json').read_text(encoding='utf8'))
                _cached['ages'][age]=dict(final['ages'][age],period=final['period'],final=True)
            except (OSError,ValueError,KeyError):
                continue
        for f in states:
            age=f.parent.name
            if age not in _cached['ages']:continue
            state=json.loads(f.read_text())
            current=_cached['ages'][age]
            if not state.get('done'):
                current.update(final=False,period=_cached['period'])
                continue
            latest=json.loads((f.parent/'recalculated'/'annual.json').read_text())['ages'][age]
            if latest['total']['games']>=current['total']['games'] and latest['sources'].get('fhspb',0)>=current.get('sources',{}).get('fhspb',0):
                current=_cached['ages'][age]=latest
            current.update(final=True,period=current['span'][-10:])
        _stamp=stamp
    return _cached


def goalie_totals(rows):
    if not rows or any(len(r)<10 or None in r[8:10] for r in rows):return '—','—'
    shots=sum(r[8] for r in rows)
    goals=sum(r[9] for r in rows)
    return shots, (f'{100*(shots-goals)/shots:.2f}'.replace('.',',') if shots else '—')


def goalie_seconds(rows,name):
    # Historic cache has no intervals. Fetch missing public protocols once, on demand.
    import requests
    cache=BASE/'annual_times'
    cache.mkdir(exist_ok=True)
    total=known=0
    deadline=time.monotonic()+22
    with requests.Session() as session:
        for dt,opp,score,gid,side,secs,*_ in rows:
            if secs is None and gid.isdigit():
                f=cache/(gid+'.json')
                try:
                    if not f.exists() and time.monotonic()<deadline:
                        r=session.get('https://spb.fhr.ru/games/'+gid+'/',timeout=(3,5))
                        r.raise_for_status()
                        times=extra(r.text)['seconds']
                        if times:store(f,times)
                        time.sleep(.28)
                    if f.exists():secs=json.loads(f.read_text()).get(side,{}).get(name)
                except (requests.RequestException,ValueError,OSError):pass
            if secs is not None:
                total+=secs
                known+=1
    return (f'{total//60:,}:{total%60:02}'.replace(',',' ') if known==len(rows) else '—')


def display(n):
    parts=n.split()
    return ' '.join(parts[1:]+parts[:1])


def short(d):
    return d[8:10]+'.'+d[5:7]


def source_label(db):
    if 'sources' not in db:return 'spb.fhr.ru'
    return 'fhspb.ru + spb.fhr.ru' if db['sources'].get('spb') else 'fhspb.ru'


def render(data,age,team=None,player=None,page=1):
    import year_stats as ys
    from PIL import Image,ImageDraw,ImageFont
    import results_banner as rb
    db=data['ages'][age]
    teams=list(db['teams'].values())
    q=db['total']
    season=data.get('season')
    if season:
        head=ys.tb.make_banner(age,tournament=db['tour']).resize((2400,520),Image.Resampling.LANCZOS)
    else:
        head=ys.festive_header(age,db['tour']).resize((2400,562),Image.Resampling.LANCZOS)
    im=d=None
    D=2;W=1200;H=1500
    bg='#080e1b';pnl='#121e32';line='#2b3c55';mut='#abbed7';gold='#ffca42';blue='#57d6ff';white='#f6f9ff';green='#55e5b3';red='#ff5481'
    def box(x,y,w,h,fill=pnl,border=None,r=22):
     d.rounded_rectangle(tuple(int(i*D) for i in [x,y,x+w,y+h]),r*D,fill=fill,outline=border,width=2*D)
    def txt(x,y,s,size=34,color=white,anc='lm',bold=True,mx=1120):
     s=str(s)
     while True:
      f=ImageFont.truetype(str(BASE/'fonts'/('PT_Sans-Web-'+('Bold' if bold else 'Regular')+'.ttf')),int(size*D))
      if f.getlength(s)<=mx*D:break
      size-=1
     d.text((x*D,y*D),s,font=f,anchor=anc,fill=color)
    def led(x,y,n,cell=15,col=gold):
     s=str(n);rb._led(d,s,(x-rb._led_width(s,cell)/2)*D,(y-cell*3.5)*D,cell*D,col)
    def start(i,title,eyebrow='ИТОГИ 2026'):
     nonlocal im,d
     im=Image.new('RGB',(W*D,H*D),bg);d=ImageDraw.Draw(im);im.paste(head)
     if season:eyebrow=('ИТОГИ' if i else eyebrow)+'  •  СЕЗОН '+season
     if data.get('division'):eyebrow+='   •   '+data['division'].upper()
     txt(54,338,eyebrow,30,gold,mx=710)
     txt(1146,338,db['span'] if season or data.get('division') else '01.01.2026  —  '+data['period'],28,mut,'rm')
     txt(52,418,title,72,mx=1090 if i else 900)
     box(52,1410,1096,2,line,r=0)
     txt(54,1455,'ВСЕССЫЛКИ.СПБ',29);txt(600,1455,('ПО ПРОТОКОЛАМ' if data.get('final') else 'ПРЕДВАРИТЕЛЬНО')+'    /    '+source_label(db),23,mut,'mm')
     txt(1146,1455,f'{i:02}   /   {PAGES:02}' if i else ('ВРАТАРЬ' if player['role']=='g' else 'ИГРОК'),30,gold,'rm')
    def draw_logo(n,x,y,size):
        import post_standings as st
        import hashlib
        local=st.LOCAL_LOGO_OVERRIDES.get(n)
        url=st._load_logo_map().get(st._logo_key(n+' '+age[-2:]))
        path=st.LOCAL_LOGOS_DIR/local if local else BASE/'logo_cache'/(hashlib.md5((url or '').encode()).hexdigest()+'.img')
        if not path.is_file():return
        z=Image.open(path).convert('RGBA')
        z.thumbnail((size*D,size*D),Image.Resampling.LANCZOS)
        rad=size*.55
        d.ellipse([(x-rad)*D,(y-rad)*D,(x+rad)*D,(y+rad)*D],fill='#ecf4ff')
        im.paste(z,(int(x*D-z.width/2),int(y*D-z.height/2)),z)
    def tiles(items,top,step):
        for j,(num,label) in enumerate(items):
            x=52+(j%3)*370
            y=top+j//3*step
            box(x,y,356,step-14)
            txt(x+178,y+step*.34,num,64,gold if j<3 else blue,'mm',mx=320)
            txt(x+178,y+step*.72,label,31,white,'mm',mx=328)
    def strip(i,name,num,sub='',rank=None):
        y=512+i*169
        box(52,y,1096,150,pnl,line)
        if rank is not None:txt(116,y+75,rank,42,gold,'mm')
        x=185 if rank is not None else 90
        txt(x,y+53,name,43,mx=665)
        txt(x,y+107,sub,30,mut,mx=740)
        txt(1101,y+75,num,51,gold,'rm',mx=245)
    if player:
        goalie=player['role']=='g'
        start(0,display(player['name']),'КАРТОЧКА ВРАТАРЯ' if goalie else 'КАРТОЧКА ИГРОКА')
        txt(55,498,team['name']+'   /   '+age+' г.р.',34,mut,mx=900)
        try:draw_logo(team['name'],1040,458,119)
        except (OSError,ValueError,ImportError,AttributeError):pass
        rows=player['rows']
        if goalie:
            solo=[r for r in rows if r[6]]
            shared=sum(r[7] for r in rows)
            known=[r for r in rows if len(r)>=10 and None not in r[8:10]]
            shots,percentage=goalie_totals(known)
            coverage=f'Броски и процент отражённых — по {len(known)} из {len(rows)} матчей.' if known else 'Прочерк означает, что подтверждённых данных нет.'
            tiles([(len(solo),matches(len(solo))+' на ноль'),(len(rows),matches(len(rows))+' в протоколах'),(shared,form(shared,'общий сухой матч','общих сухих матча','общих сухих матчей')),
                   (goalie_seconds(rows,player['name']),'Время, мин:сек'),(shots,'Броски в створ'),(percentage,'Отражено, %')],548,156)
            txt(54,894,'Матчи на ноль' if solo else 'Последние матчи',41)
            txt(1140,894,'СОПЕРНИК   /   СЧЁТ КОМАНДЫ',26,mut,'rm')
            for j,r in enumerate((solo or rows)[-5:]):
                y=934+j*69
                box(52,y,61+1035,60)
                txt(85,y+30,short(r[0]),32,blue)
                txt(243,y+30,r[1],34,mx=705)
                txt(1105,y+30,r[2],38,gold,'rm')
            txt(54,1305,'Совместные сухие матчи учитываются отдельно.',30,green)
            txt(54,1361,coverage,30,mut)
        else:
            goals=sum(r[2] for r in rows)
            passes=sum(r[3] for r in rows)
            box(52,555,1096,253,'#112540',line)
            led(249,653,goals+passes,15)
            txt(249,755,points(goals+passes),36,white,'mm')
            for x,v,l in [(615,goals,goals_label(goals)),(960,passes,assists_label(passes))]:
                txt(x,650,v,87,white,'mm')
                txt(x,755,l,36,blue,'mm')
            multi=sum(r[2]+r[3]>=2 for r in rows)
            for x,n,l in [(52,len(rows),matches(len(rows))+' с очками'),(609,multi,matches(multi)+' с 2+ очками')]:
                box(x,835,539,145)
                txt(x+29,907,n,67,gold)
                txt(x+505,907,l,33,white,'rm',mx=360)
            txt(54,1040,'Лучшие матчи по очкам' if rows else 'Нет записей о голах или передачах',43)
            for i,(dt,opp,a,b) in enumerate(sorted(rows,key=lambda r:-(r[2]+r[3]))[:2]):
                y=1098+i*107
                box(52,y,1096,94)
                txt(82,y+47,short(dt),34,blue)
                txt(234,y+47,opp,34,mx=550)
                txt(1110,y+47,f'{a} + {b}   /   {a+b} {points(a+b)}',36,white,'rm')
            txt(54,1356,'По доступным протоколам этой команды. Голы + передачи = очки.',29,mut)
    elif page==1:
        start(1,'Сезон в цифрах' if season else 'Год в цифрах')
        box(52,493,1096,320,'#10233b','#355172')
        led(351,630,q['goals'],19)
        txt(351,752,form(q['goals'],'шайба','шайбы','шайб'),37,white,'mm')
        box(667,550,2,208,line,r=0)
        txt(904,609,("%.2f"%(q['goals']/q['games'])).replace('.',','),102,blue,'mm')
        txt(904,708,'шайбы за матч',36,white,'mm')
        tiles(overview_tiles(q,len(teams)),835,183)
        box(52,1224,1096,140,'#112a32')
        txt(95,1296,'Матчи с разницей в одну шайбу',42,green)
        txt(1103,1296,q['close'],68,green,'rm')
    elif page==2:
        start(2,'Команды и достижения')
        eligible=[t for t in teams if t.get('played',t['games'])>=15]
        metrics=[
            ('Доля побед',eligible,lambda t:t['w']/t['games'],max),
            ('Серия побед',teams,lambda t:t['best'],max),
            ('Сухие матчи',teams,lambda t:t['dry'],max),
            ('Всего побед',teams,lambda t:t['w'],max),
            ('Сыграно матчей',teams,lambda t:t['games'],max),
            ('Забито за игру',eligible,lambda t:t['gf']/t['played'],max),
            ('Пропущено за игру',eligible,lambda t:t['ga']/t['played'],min),
            ('Минут штрафа за игру',[t for t in eligible if t.get('protocols',0)>=15],lambda t:t['pim']/t['protocols'],min)]
        for j,(title,pool,fn,pick) in enumerate(metrics):
            y=496+j*104
            box(52,y,1096,94,pnl,line)
            txt(76,y+47,title,30,mut,mx=321)
            if not pool or (j>=5 and 'gf' not in pool[0]):
                txt(1112,y+47,'—',36,gold,'rm')
                continue
            val=pick(map(fn,pool))
            top=sorted(t['name'] for t in pool if fn(t)==val)
            txt(420,y+47,', '.join(top[:2])+(' и др.' if len(top)>2 else ''),37,mx=505)
            shown=f'{100*val:.1f}%' if j==0 else f'{val:.2f}' if j>=5 else str(val)
            txt(1112,y+47,shown.replace('.',','),42,gold,'rm',mx=159)
        txt(54,1363,'Доля побед и средние показатели — от 15 игр. Штрафы — по доступным протоколам.',26,mut,mx=1090)
    elif page in (3,4,5):
        start(page,{3:'Лучшие бомбардиры',4:'Лучшие снайперы',5:'Лучшие ассистенты'}[page])
        leaders=[]
        for t in teams:
            for p in t['players'].values():
                if p['role']!='p' or not p['rows']:continue
                goals=sum(r[2] for r in p['rows'])
                passes=sum(r[3] for r in p['rows'])
                leaders.append((goals+passes,goals,passes,display(p['name']),t['name']))
        col=page-3
        leaders=[row for row in leaders if row[col]]
        leaders.sort(key=lambda r:(-r[col],-r[0],-r[1],r[3],r[4]))
        for i,row in enumerate(leaders[:5]):
            v,g,p,n,t=row
            value=row[col]
            unit=(points,goals_label,assists_label)[col](value)
            sub=(f'{g} {goals_label(g)}   •   {p} {assists_label(p)}' if page==3 else f'{v} {points(v)}')
            strip(i,n,f'{value} {unit}',f'{t}   /   {sub}',1+sum(r[col]>value for r in leaders))
        if not leaders:txt(60,600,'Нет данных о личных результатах',38,mut)
        txt(54,1373,'По таблицам игроков в доступных протоколах. Результаты указаны по командам.',26,mut,mx=1090)
    elif page==6:
        start(6,'Вратари • матчи на ноль')
        leaders=[]
        for t in teams:
            for p in t['players'].values():
                if p['role']!='g':continue
                solo=sum(r[6] for r in p['rows'])
                if solo:leaders.append((solo,display(p['name']),t['name']))
        for i,(v,n,t) in enumerate(sorted(leaders,key=lambda r:(-r[0],r[1],r[2]))[:5]):
            strip(i,n,f'{v} {matches(v)}',t,1+sum(r[0]>v for r in leaders))
        if not leaders:txt(60,600,'Нет подтверждённых индивидуальных сухих матчей',36,mut)
        txt(54,1373,'Учитываются только матчи, в которых ворота защищал один вратарь.',27,mut)
    elif page==7:
        start(7,'Матчи, которые запомнились')
        for i,(l,r) in enumerate([('Самая крупная победа',db['best']),('Самый результативный матч',db.get('richest')),('Самый результативный матч с разницей в одну шайбу',db['close'])]):
            if not r:continue
            y=496+i*297
            box(52,y,1096,275,pnl,line)
            txt(92,y+44,l,33,blue,mx=832)
            txt(1100,y+44,short(r[2]),32,mut,'rm')
            txt(600,y+122,r[3],48,white,'mm',mx=1010)
            txt(600,y+215,r[4],74,gold,'mm')
    else:
        start(8,'Хоккейный календарь')
        months=db['months']
        names='Янв. Февр. Март Апр. Май Июнь Июль Авг. Сент. Окт. Нояб. Дек.'.split()
        txt(68,516,'Матчи по месяцам',35)
        txt(934,516,'Игры',30,mut,'mm')
        txt(1067,516,'Шайбы',30,mut,'mm')
        step=min(110,800//len(months))
        for i,(k,r) in enumerate(sorted(months.items())):
            y=553+i*step+step//2
            txt(70,y,names[int(k[-2:])-1],32)
            mx=max(m['games'] for m in months.values())
            box(184,y-13,642,26,pnl)
            box(184,y-13,max(8,642*r['games']/mx),26,gold if r['games']==mx else blue)
            txt(934,y,r['games'],36,white,'mm')
            txt(1067,y,r['goals'],36,mut,'mm')
    buf=io.BytesIO()
    im.resize((W,H),Image.Resampling.LANCZOS).save(buf,'PNG')
    buf.seek(0)
    return buf


def button(label, *parts):
    return {'text':label,'callback_data':':'.join(('s','stat',*map(str,parts)))}


def screen(data, parts):
    season=data.get('season')
    def item(label,*args):
        return button(label,*((['season'] if season else [])+list(args)))

    ages=data['ages']
    top=f"<b>Статистика 2026</b>  ·  01.01–{data['period']}\n"
    if season:top=f"<b>Сезон {season}</b>  ·  по {data['period']}\n"
    if not parts:
        buttons=[item(age,age) for age in sorted(ages)]
        rows=[buttons[i:i+3] for i in range(0,len(buttons),3)]
        if season:
            rows.append([button('Архив за 2026 год')])
        elif SEASON_INDEX.exists():
            rows.insert(0,[button('🏒 Статистика сезона','season')])
        rows.append([{'text':'‹ В меню','callback_data':'s:home'}])
        return top+'Выберите год рождения для личной карточки или итогов турнира.',dict(inline_keyboard=rows)
    age=parts[0]
    db=ages[age]
    if db.get('final'):top='<b>Итоги 2026</b>  ·  01.01–31.12.2026\n'
    if season and db.get('period'):
        top=f"<b>Сезон {season}</b>  ·  по {db['period']}\n"
    top+=f"{age} г.р.  ·  {html.escape(db['tour'])}\n"
    teams=db['teams']
    tid=parts[1] if len(parts)>1 else ''
    rows=[]
    if not tid:
        text=top+'Выберите команду или откройте альбом итогов.'
        rows.append([item('📊 Итоги сезона' if season else '📊 Итоги года',age,'album')])
        options=[item(t['name'],age,k) for k,t in sorted(teams.items(),key=lambda z:z[1]['name']) if t['players']]
        rows.extend([options[i:i+2] for i in range(0,len(options),2)])
        rows.append([item('‹ Годы рождения')])
    else:
        team=teams[tid]
        text=top+'<b>'+html.escape(team['name'])+'</b>\nВыберите игрока. Список составлен по доступным протоколам. 🧤 — вратари.'
        options=[item(('🧤 ' if p['role']=='g' else '')+p['name'],age,tid,'get',k)
                 for k,p in sorted(team['players'].items(),key=lambda z:(z[1]['role'],z[1]['name']))]
        page=int(parts[2]) if len(parts)>2 else 0
        if not 0<=page*PAGE<len(options):raise ValueError()
        rows.extend([[b] for b in options[page*PAGE:(page+1)*PAGE]])
        nav=[]
        if page:nav.append(item('‹ Назад',age,tid,page-1))
        if (page+1)*PAGE<len(options):nav.append(item('Ещё ›',age,tid,page+1))
        if nav:rows.append(nav)
        rows.append([item('‹ Команды',age)])
    return text,dict(inline_keyboard=rows)


def deliver(bot,chat,data,age,tid,pid):
    try:
        db=data['ages'][age]
        if db.get('period'):data=dict(data,period=db['period'],final=db.get('final',False))
        if tid=='album':
            media=[]
            files={}
            for i in range(1,PAGES+1):
                tag='page'+str(i)
                files[tag]=(tag+'.png',render(data,age,page=i),'image/png')
                media.append({'type':'photo','media':'attach://'+tag})
            tag="сезона "+data["season"] if data.get("season") else "2026"
            media[0]['caption']=f"Итоги {tag} • {age} г.р. • по {data['period']}\nЛичная карточка — /stats"
            bot.tg.call('sendMediaGroup',dict(chat_id=chat,media=media),files=files,timeout=90)
        else:
            team=db['teams'][tid]
            p=team['players'][pid]
            photo=render(data,age,team,p)
            caption=f"{display(p['name'])} • {team['name']} • {age} г.р.\nПо доступным протоколам {source_label(db)} до {data['period']} включительно."
            if db.get('sources',{}).get('missing'):caption+="\nЧасть протоколов пока недоступна."
            if data.get("season"):caption="Сезон "+data["season"]+"\n"+caption
            bot.tg.call('sendPhoto',dict(chat_id=chat,caption=caption),
                        files={'photo':('stats.png',photo,'image/png')},timeout=60)
    except Exception as exc:
        print('[статистика] ошибка выдачи:',type(exc).__name__)
        bot._send(chat,'Не удалось подготовить карточку. Повторите позже через /stats.',None)
    finally:
        with _guard:_busy.discard(chat)


def handle(bot,chat,cq=None):
    parts=cq['data'].split(':')[2:] if cq else []
    try:
        if parts and parts[0]=='season':
            parts=parts[1:]
            data=json.loads(SEASON_INDEX.read_text(encoding="utf-8"))
        else:
            data=load()
        if len(parts)==2 and parts[1]=='album' or len(parts)==4 and parts[2]=='get':
            age,tid=parts[:2]
            pid=parts[-1]
            teams=data['ages'][age]['teams']
            if tid!='album' and pid not in teams[tid]['players']:raise KeyError()
            with _guard:
                if chat in _busy or len(_busy)>=3:
                    return bot._answer(cq,'Карточки уже готовятся. Подождите немного.')
                _busy.add(chat)
            try:
                bot._answer(cq,'Готовлю статистику…')
                threading.Thread(target=deliver,args=(bot,chat,data,age,tid,pid),daemon=True).start()
            except Exception:
                with _guard:_busy.discard(chat)
                raise
            return
        text,kb=screen(data,parts)
    except (OSError,ValueError,KeyError,IndexError):
        text,kb='Статистика обновляется или меню устарело. Откройте /stats ещё раз.',None
    if cq:
        bot._answer(cq,None)
        return bot._edit(chat,cq['message']['message_id'],text,kb)
    return bot._send(chat,text,kb)
