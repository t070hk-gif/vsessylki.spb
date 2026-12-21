import re,html
def parse(src):
 for tr in re.findall(r'<tr\b.*?</tr>',src,re.S):
  m=re.search(r'href="/?Match\?TournamentID=(\d+)&(?:amp;)?MatchID=(\d+)">([^<]+)</a>\s*</td><td[^>]*>(.*?)</td>',tr,re.S)
  d=re.search(r'(\w\w \d\d\.\d\d\.\d{4})',tr)
  if not (m and d):continue
  t=re.search(r'\b\d{1,2}:\d\d\b',tr)
  a,b=html.unescape(m[3]).split(' - ',1)
  yield dict(match_id=m[2],tournament_id=m[1],team1=a,team2=b,date=d[1],time=t[0] if t else '',score=html.unescape(re.sub('<[^>]+>','',m[4])).strip(),protocol_url=f'https://fhspb.ru/Match?TournamentID={m[1]}&MatchID={m[2]}')
