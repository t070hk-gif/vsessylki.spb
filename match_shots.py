"""FHSPB shots on goal. Network refresh runs separately from LIVE edits."""
import datetime as dt
import fcntl
import html
import json
import os
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo
import requests

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / 'match_shots.json'
TABLE = re.compile(r'<table\b[^>]*\bid=["\x27]ShotGridView["\x27][^>]*>(.*?)</table>', re.S | re.I)


def clean(s):
    return ' '.join(html.unescape(re.sub('<[^>]*>', ' ', s)).split())


def parse(page):
    table = TABLE.search(page)
    if not table or 'Всего' not in table[1]:
        return None
    rows = []
    for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>', table[1], re.S | re.I):
        cells = [clean(c) for c in re.findall(r'<td\b[^>]*>(.*?)</td>', row, re.S | re.I)]
        if not cells:
            continue
        if len(cells)<3 or not cells[-1].isdigit():
            return None
        total = int(cells[-1])
        periods = cells[1:-1]
        if any(c and not c.isdigit() for c in periods) or sum(int(c or 0) for c in periods)!=total:
            return None
        rows.append([cells[0],total])
    if len(rows)==2 and any(r[1] for r in rows):
        return rows


def key(m):
    return str(m.get('tournament_id')) + ':' + str(m.get('match_id'))


def read():
    try:
        return json.loads(CACHE.read_text())
    except (OSError,ValueError):
        return {}


_saved = None
def lookup(m):
    global _saved
    if _saved is None:
        _saved = read()
    rows = _saved.get(key(m),{}).get('rows')
    if not rows:
        return None
    def norm(s):
        return re.sub(r'[^а-яa-z0-9]', '', s.lower().replace('ё','е'))
    teams = [norm(m['team1']),norm(m['team2'])]
    names = [norm(r[0]) for r in rows]
    if names[0]==names[1]:return None
    if names==teams:return rows[0][1],rows[1][1]
    if names[::-1]==teams:return rows[1][1],rows[0][1]


def refresh(snapshot,limit=45,days=7):
    with (CACHE.with_suffix('.lock')).open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        cache=read()
        now=time.time()
        today=dt.datetime.now(ZoneInfo('Europe/Moscow')).date()
        todo={}
        for entry in snapshot.values():
            for m in entry['matches']:
                k=key(m)
                if not re.fullmatch(r'\d+:\d+',k) or not m.get('score'):continue
                try:age=(today-dt.datetime.strptime(m['date'][-10:],'%d.%m.%Y').date()).days
                except (KeyError,ValueError):continue
                if not 0<=age<=days:continue
                last=cache.get(k,{})
                ttl=86400 if last.get('rows') else (1800 if age<=1 else 14400)
                if now-last.get('checked',0)>=ttl:todo[k]=age
        errors=0
        with requests.Session() as session:
            for k in sorted(todo,key=lambda k:(todo[k],cache.get(k,{}).get('checked',0)))[:limit]:
                tid,mid=k.split(':')
                try:
                    r=session.get('https://fhspb.ru/Match',params={'TournamentID':tid,'MatchID':mid},timeout=(4,8))
                    if r.status_code==429:break
                    r.raise_for_status()
                    rows=parse(r.content.decode('utf-8','replace'))
                    cache[k]={'checked':now,'rows':rows or cache.get(k,{}).get('rows')}
                    errors=0
                except requests.RequestException:
                    errors+=1
                    if errors>=3:break
                if time.time()-now>180:break
                time.sleep(.25)
        tmp=CACHE.with_suffix('.tmp')
        tmp.write_text(json.dumps(cache,ensure_ascii=False))
        os.replace(tmp,CACHE)
        print('Checked',len(cache),'with shots',sum(bool(v['rows']) for v in cache.values()))


if __name__=='__main__':
    refresh(json.loads((ROOT/'live_snapshot.json').read_text()))
