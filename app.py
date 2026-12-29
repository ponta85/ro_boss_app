import sqlite3,datetime,json,uuid,os
from pathlib import Path
from flask import Flask,request,jsonify,render_template,send_from_directory
P=Path(__file__).parent; D=P/'data'; D.mkdir(exist_ok=True); (D/'images').mkdir(exist_ok=True)
DB=D/'boss.db'; app=Flask(__name__); app.config['MAX_CONTENT_LENGTH']=3*1024*1024
JST=datetime.timezone(datetime.timedelta(hours=9))
def now(): return datetime.datetime.now(JST)
def dt(s):
 x=datetime.datetime.fromisoformat(s); return x.replace(tzinfo=JST) if x.tzinfo is None else x.astimezone(JST)
def db():
 c=sqlite3.connect(DB,timeout=15);c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON');c.execute('PRAGMA busy_timeout=15000');return c
def query(c,q,p=()):return [dict(x) for x in c.execute(q,p)]
SCHEMA="""CREATE TABLE IF NOT EXISTS bosses(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL,image TEXT DEFAULT '',hp INTEGER DEFAULT 0,element TEXT DEFAULT '',skills TEXT DEFAULT '',memo TEXT DEFAULT '',active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS places(id INTEGER PRIMARY KEY,boss_id INTEGER REFERENCES bosses(id),map_name TEXT NOT NULL,map_code TEXT DEFAULT '',min_min INTEGER NOT NULL,max_min INTEGER NOT NULL,active INTEGER DEFAULT 1,UNIQUE(boss_id,map_name));
CREATE TABLE IF NOT EXISTS characters(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL,owner TEXT NOT NULL,job TEXT DEFAULT '',active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS boss_items(id INTEGER PRIMARY KEY,boss_id INTEGER REFERENCES bosses(id),item_id INTEGER REFERENCES items(id),kind TEXT NOT NULL,rate REAL,source TEXT DEFAULT '',UNIQUE(boss_id,item_id,kind));
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,place_id INTEGER REFERENCES places(id),kind TEXT NOT NULL,at TEXT NOT NULL,character_id INTEGER REFERENCES characters(id),memo TEXT DEFAULT '',created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS event_items(id INTEGER PRIMARY KEY,event_id INTEGER REFERENCES events(id) ON DELETE CASCADE,item_id INTEGER REFERENCES items(id),kind TEXT NOT NULL,qty INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS maintenance(id INTEGER PRIMARY KEY,start_at TEXT,end_at TEXT,kind TEXT DEFAULT 'override',memo TEXT DEFAULT '');"""
with db() as c:
 c.executescript(SCHEMA)
 c.execute('PRAGMA journal_mode=WAL')
 for table in ('bosses','places','characters','items','boss_items','maintenance','events'):
  cols=[r[1] for r in c.execute('PRAGMA table_info('+table+')')]
  if 'version' not in cols:c.execute('ALTER TABLE '+table+' ADD COLUMN version INTEGER NOT NULL DEFAULT 1')

FIELDS={'bosses':['name','image','hp','element','skills','memo','active'],'places':['boss_id','map_name','map_code','min_min','max_min','active'],'characters':['name','owner','job','active'],'items':['name'],'boss_items':['boss_id','item_id','kind','rate','source'],'maintenance':['start_at','end_at','kind','memo']}
@app.get('/')
def index():return render_template('index.html')
@app.get('/images/<path:name>')
def image(name):return send_from_directory(D/'images',name)
@app.post('/api/image')
def upload():
 f=request.files.get('file');ext=Path(f.filename).suffix.lower() if f else ''
 if ext not in ('.png','.jpg','.jpeg','.webp','.gif'):return jsonify(error='画像形式が不正です'),400
 name=uuid.uuid4().hex+ext;f.save(D/'images'/name);return jsonify(path='/images/'+name)
@app.get('/api/data')
def data():
 with db() as c:
  return jsonify(bosses=query(c,'SELECT * FROM bosses'),places=query(c,'SELECT p.*,b.name boss_name,b.image FROM places p JOIN bosses b ON b.id=p.boss_id'),characters=query(c,'SELECT * FROM characters'),items=query(c,'SELECT * FROM items'),boss_items=query(c,'SELECT bi.*,i.name item_name FROM boss_items bi JOIN items i ON i.id=bi.item_id'),events=query(c,'SELECT e.*,ch.name character_name FROM events e LEFT JOIN characters ch ON ch.id=e.character_id ORDER BY e.at DESC,e.id DESC'),event_items=query(c,'SELECT ei.*,i.name item_name FROM event_items ei JOIN items i ON i.id=ei.item_id'),maintenance=query(c,'SELECT * FROM maintenance'))
@app.post('/api/master/<table>')
def master(table):
 if table not in FIELDS:return jsonify(error='対象外'),404
 d=request.get_json();fs=FIELDS[table]
 try:
  if table=='places':assert 0<=int(d['min_min'])<=int(d['max_min'])<=100000
  if table=='boss_items' and d.get('rate') not in (None,''):assert 0<=float(d['rate'])<=100
  if table=='maintenance':assert dt(d['start_at'])<dt(d['end_at'])
  values=[d.get(f) for f in fs]
  with db() as c:
   if d.get('id'):
    if 'version' not in d:return jsonify(error='編集画面を再読み込みしてください',code='stale'),409
    cur=c.execute('UPDATE '+table+' SET '+','.join(f+'=?' for f in fs)+',version=version+1 WHERE id=? AND version=?',values+[d['id'],d['version']])
    if cur.rowcount!=1:return jsonify(error='別の端末で変更済みです。再読み込みしてください',code='conflict'),409
    ident=d['id']
   else:ident=c.execute('INSERT INTO '+table+' ('+','.join(fs)+') VALUES ('+','.join('?' for f in fs)+')',values).lastrowid
  return jsonify(id=ident)
 except (AssertionError,ValueError,KeyError,sqlite3.Error,TypeError):return jsonify(error='入力値・重複を確認してください'),400
@app.post('/api/event')
def event():
 d=request.get_json()
 try:
  assert d['kind'] in ('kill','seen','absent')
  at=dt(d['at']).isoformat(timespec='seconds');character=d.get('character_id') or None
  if d['kind']=='kill':assert character
  with db() as c:
   if d.get('id'):
    ident=d['id']
    if 'version' not in d:return jsonify(error='編集画面を再読み込みしてください',code='stale'),409
    cur=c.execute('UPDATE events SET place_id=?,kind=?,at=?,character_id=?,memo=?,version=version+1 WHERE id=? AND version=?',(d['place_id'],d['kind'],at,character,d.get('memo',''),ident,d['version']))
    if cur.rowcount!=1:return jsonify(error='別の端末で変更済みです。再読み込みしてください',code='conflict'),409
    c.execute('DELETE FROM event_items WHERE event_id=?',(ident,))
   else:ident=c.execute('INSERT INTO events(place_id,kind,at,character_id,memo,created_at) VALUES(?,?,?,?,?,?)',(d['place_id'],d['kind'],at,character,d.get('memo',''),now().isoformat())).lastrowid
   for it in d.get('items',[]) if d['kind']=='kill' else []:
    qty=int(it['qty']);assert 1<=qty<=9999
    c.execute('INSERT INTO event_items(event_id,item_id,kind,qty) VALUES(?,?,?,?)',(ident,it['item_id'],it['kind'],qty))
  return jsonify(id=ident)
 except (AssertionError,ValueError,KeyError,sqlite3.Error,TypeError):return jsonify(error='記録内容を確認してください'),400
@app.delete('/api/event/<int:id>')
def delete(id):
 v=request.args.get('version',type=int)
 if v is None:return jsonify(error='編集画面を再読み込みしてください',code='stale'),409
 with db() as c:
  cur=c.execute('DELETE FROM events WHERE id=? AND version=?',(id,v))
  if cur.rowcount!=1:return jsonify(error='別の端末で変更済みです。再読み込みしてください',code='conflict'),409
 return jsonify(ok=True)
@app.post('/api/backup')
def backup():
 dest=(request.get_json() or {}).get('destination','')
 try:
  path=Path(dest);assert dest;path.mkdir(parents=True,exist_ok=True);out=path/('ro_boss_'+now().strftime('%Y%m%d_%H%M%S')+'.db')
  with db() as source,sqlite3.connect(out) as target:source.backup(target)
  return jsonify(file=str(out))
 except (OSError,AssertionError,sqlite3.Error):return jsonify(error='バックアップ先を確認してください'),400
def F(t,a,b):return float(t>=a) if a==b else max(0.,min(1.,(t-a)/(b-a)))
def predict(place,events,t=None):
 t=t or now();a,b=place['min_min'],place['max_min'];anchor=None;last_absent=None;seen=None;inferred=False;status='不明'
 seq=sorted((e for e in events if e['place_id']==place['id'] and dt(e['at'])<=t),key=lambda e:(e['at'],e['id']))
 for e in seq:
  x=dt(e['at'])
  if e['kind']=='kill':anchor=x;last_absent=None;seen=None;inferred=False;status='討伐'
  elif e['kind']=='seen':seen=x;status='出現確認'
  elif e['kind']=='absent':
   if seen and (not anchor or seen>anchor):anchor=seen+(x-seen)/2;last_absent=None;seen=None;inferred=True;status='他者討伐推定'
   elif anchor:
    elapsed=(x-anchor).total_seconds()/60
    if elapsed>=b:
     if not inferred:anchor=anchor+datetime.timedelta(minutes=(a+b)/2);last_absent=None;inferred=True;status='他者討伐推定'
     else:status='推定後不在・要確認'
    elif elapsed>=a:last_absent=x;status='不在確認'
   else:status='不在確認'
 if anchor is None:return dict(prob=None,earliest=None,latest=None,status=status,inferred=False)
 elapsed=(t-anchor).total_seconds()/60;p=F(elapsed,a,b)
 if last_absent:
  old=F((last_absent-anchor).total_seconds()/60,a,b)
  if old<1:p=max(0,min(1,(p-old)/(1-old)))
 return dict(prob=round(100*p,1),earliest=(anchor+datetime.timedelta(minutes=a)).isoformat(timespec='seconds'),latest=(anchor+datetime.timedelta(minutes=b)).isoformat(timespec='seconds'),status=status,inferred=inferred)
@app.get('/api/forecast')
def forecast():
 with db() as c:
  ps=query(c,'SELECT p.*,b.name boss_name,b.image FROM places p JOIN bosses b ON b.id=p.boss_id WHERE p.active=1 AND b.active=1');es=query(c,'SELECT * FROM events')
 return jsonify([{**p,**predict(p,es)} for p in ps])
if __name__=='__main__':app.run(host='127.0.0.1',port=8080)
