import json,csv,zipfile,io,pathlib
root=pathlib.Path(__file__).resolve().parents[1];src=root/'source-data'
def read(n):
 return {r['GEO_ID']:r for r in csv.DictReader(open(src/(n+'.dat')),delimiter='|')}
birth=read('b05006');eth=read('b02018');pop=read('b01003')
v=json.load(open(src/'vars.json'))['variables']
ko='덴마크|아일랜드|노르웨이|스웨덴|영국 기타 지역|잉글랜드|스코틀랜드|오스트리아|벨기에|프랑스|독일|네덜란드|스위스|그리스|이탈리아|포르투갈|아조레스 제도|스페인|알바니아|벨라루스|보스니아 헤르체고비나|불가리아|크로아티아|체코·슬로바키아|헝가리|라트비아|리투아니아|몰도바|북마케도니아|폴란드|루마니아|러시아|세르비아|우크라이나|중국|홍콩|대만|일본|한국(남·북한 합산)|아프가니스탄|방글라데시|부탄|인도|이란|카자흐스탄|네팔|파키스탄|스리랑카|우즈베키스탄|미얀마|캄보디아|인도네시아|라오스|말레이시아|필리핀|싱가포르|태국|베트남|아르메니아|아제르바이잔|조지아|이라크|이스라엘|요르단|쿠웨이트|레바논|사우디아라비아|시리아|튀르키예|아랍에미리트|예멘|에리트레아|에티오피아|케냐|소말리아|탄자니아|우간다|짐바브웨|카메룬|콩고 공화국|콩고 민주공화국|알제리|이집트|모로코|수단|남아프리카공화국|카보베르데|가나|코트디부아르|라이베리아|나이지리아|세네갈|시에라리온|토고|호주|피지|마셜 제도|미크로네시아|바하마|바베이도스|쿠바|도미니카 연방|도미니카 공화국|그레나다|아이티|자메이카|세인트루시아|세인트빈센트 그레나딘|트리니다드 토바고|서인도 제도|벨리즈|코스타리카|엘살바도르|과테말라|온두라스|멕시코|니카라과|파나마|아르헨티나|볼리비아|브라질|칠레|콜롬비아|에콰도르|가이아나|페루|우루과이|베네수엘라|캐나다'.split('|')
leaves=[(k,x['label']) for k,x in sorted(v.items()) if k.startswith('B05006_') and k.endswith('E') and not x['label'].endswith(':') and 'Other ' not in x['label'] and 'n.e.c.' not in x['label']]
assert len(leaves)==len(ko),(len(leaves),len(ko))
countries=[]
for (k,label),name in zip(leaves,ko):
 num=k.split('_')[1][:3];parts=label.split('!!');countries.append(dict(id=num,name=name,en=parts[-1],region=parts[2].rstrip(':'),kind='birth',total=int(birth['0100000US']['B05006_E'+num])))
countries.insert(0,dict(id='mongolia',name='몽골',en='Mongolia',region='Asia',kind='ancestry',total=int(eth['0100000US']['B02018_E006'])))
status=json.loads((root/'dist/data-status.json').read_text())
supplement=json.loads((src/'kyrgyzstan-pums.json').read_text())
assert supplement['year']==status['us']['edition']
countries.append(dict(id='kyrgyzstan',name='키르기스스탄',en='Kyrgyzstan',region='Asia',kind='birth',source='pums',total=supplement['national'][0],totalMoe=supplement['national'][1]))
z=zipfile.ZipFile(src/'geo.zip');geos=list(csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode()),delimiter='\t'))
metros=[]
for g in geos:
 if g['CBSA_TYPE']!='1' or ', PR' in g['NAME']:continue
 gid='310M600US'+g['GEOID']
 # Inspect exact summary-file GEO_ID variant.
 if gid not in pop:gid=next((k for k in pop if k.startswith('310') and k.endswith('US'+g['GEOID'])),None)
 if not gid:continue
 values={}
 for c in countries:
  if c.get('source')=='pums':
   values[c['id']]=supplement['metros'].get(g['GEOID'],[None,None])
   continue
  table=eth if c['kind']=='ancestry' else birth;prefix='B02018_' if c['kind']=='ancestry' else 'B05006_';num='006' if c['kind']=='ancestry' else c['id'];r=table.get(gid,{})
  def numval(s):
   try:return int(s) if int(s)>=0 else None
   except:return None
  values[c['id']]=[numval(r.get(prefix+'E'+num)),numval(r.get(prefix+'M'+num))]
 metros.append(dict(id=g['GEOID'],name=g['NAME'].replace(' Metro Area',''),lat=float(g['INTPTLAT']),lon=float(g[next(k for k in g if k.startswith('INTPTLONG'))]),population=int(pop[gid]['B01003_E001']),values=values))
assert len(metros)>350,len(metros)
previous=json.loads((root/'dist/data.json').read_text())
previous.update(year=status['us']['period'],countries=countries,metros=metros)
json.dump(previous,open(root/'dist/data.json','w'),ensure_ascii=False,separators=(',',':'))
print('Countries',len(countries),'Metros',len(metros));print('Mongolia top',sorted([(m['name'],m['values']['mongolia']) for m in metros],key=lambda a:a[1][0] or 0,reverse=True)[:5])
