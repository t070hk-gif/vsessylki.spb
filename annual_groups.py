from pathlib import Path
import annual_cards as cards
import fh_year
from datetime import datetime
def split(age,games,primary,tour,folder):
    buckets={}
    for x in games:
        tid=int(primary[x['fh_id']]['tournament_id'])
        group=('А' if tid%2==0 else 'Б') if 6364<=tid<=6373 else ('А' if tid%2 else 'Б') if 6573<=tid<=6582 else 'all'
        buckets.setdefault(group,[]).append(x)
    out={}
    for key in ('А','Б','all'):
        if key not in buckets:continue
        label='Группа '+key if key!='all' else {'2010':'Осень • общий зачёт','2015':'Весна • Кубок Федерации'}.get(age,'')
        path=folder/('group_'+key+'.json')
        title='КУБОК ФЕДЕРАЦИИ' if age=='2015' and key=='all' else tour
        data=cards.build({}, {age:title},{age:buckets[key]},datetime(2026,12,31),path)
        data.update(final=True,division=label)
        cards.store(path,data)
        out[key]=data
    assert sum(d['ages'][age]['total']['games'] for d in out.values())==len(games)
    return out

def caption(data,age):
    db=data['ages'][age]
    label=data.get('division')
    q=db['total']
    return (f"🏒 Итоги 2026 года • {age} г.р."+(' • '+label if label else '')+
        f"\n{db['span']}\nМатчей — {q['games']}, шайб — {q['goals']}.\n"
        +("Матчи учтены по группе на дату игры.\n" if label.startswith("Группа") else "")+
        f"Источники — {cards.source_label(db)}.\n\n"
        "📊 Личная статистика за весь год\nhttps://t.me/HockeySPBSchedule_Bot?start=stats")
