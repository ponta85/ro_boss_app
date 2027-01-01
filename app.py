import sqlite3,datetime,json,uuid,os,time,logging,threading
from collections import defaultdict
from logging.handlers import RotatingFileHandler
from pathlib import Path
from flask import Flask,request,jsonify,render_template,send_from_directory
from forecast_engine import predict as predict_forecast, in_maintenance
P=Path(__file__).parent; D=P/'data'; D.mkdir(exist_ok=True); (D/'images').mkdir(exist_ok=True)
DB=D/'boss.db'; app=Flask(__name__); app.config['MAX_CONTENT_LENGTH']=3*1024*1024
JST=datetime.timezone(datetime.timedelta(hours=9))

# File logging: 5 MB per file, retain 5 backups.
LOG_DIR=P/'logs'
LOG_DIR.mkdir(exist_ok=True)
log_handler=RotatingFileHandler(LOG_DIR/'performance.log',maxBytes=5*1024*1024,backupCount=5,encoding='utf-8')
log_handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
log_handler.setLevel(logging.INFO)
app.logger.addHandler(log_handler)
app.logger.setLevel(logging.INFO)
@app.before_request
def start_request_timer():
 request.environ['ro_start']=time.perf_counter()
@app.after_request
def finish_request_timer(response):
 elapsed=(time.perf_counter()-request.environ.get('ro_start',time.perf_counter()))*1000
 response.headers['Server-Timing']=f'app;dur={elapsed:.1f}'
 app.logger.info('PERF %s %s status=%s server_ms=%.1f',request.method,request.path,response.status_code,elapsed)
 return response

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
  if table=='bosses':
   if 'card_price' not in cols:c.execute('ALTER TABLE bosses ADD COLUMN card_price INTEGER')
   if 'card_price_date' not in cols:c.execute('ALTER TABLE bosses ADD COLUMN card_price_date TEXT')
  if table=='places' and 'popularity' not in cols:c.execute("ALTER TABLE places ADD COLUMN popularity TEXT NOT NULL DEFAULT 'normal'")

# Forecast results are shared across requests. Mutations invalidate the cache.
_forecast_lock=threading.RLock()
_forecast_cache={'expires':0.0,'generation':-1,'result':None}
_forecast_generation=0

def invalidate_forecast():
 global _forecast_generation
 # Do not wait for an expensive forecast while acknowledging a write.
 _forecast_generation+=1
 _forecast_cache['expires']=0.0

@app.get('/api/master-data')
def master_data():
 with db() as c:
  return jsonify(bosses=query(c,'SELECT * FROM bosses'),
                 places=query(c,'SELECT p.*,b.name boss_name,b.image FROM places p JOIN bosses b ON b.id=p.boss_id'),
                 characters=query(c,'SELECT * FROM characters'),items=query(c,'SELECT * FROM items'),
                 boss_items=query(c,'SELECT bi.*,i.name item_name FROM boss_items bi JOIN items i ON i.id=bi.item_id'),
                 maintenance=query(c,'SELECT * FROM maintenance'))

FIELDS={'bosses':['name','image','hp','element','skills','memo','card_price','card_price_date','active'],'places':['boss_id','map_name','map_code','min_min','max_min','popularity','active'],'characters':['name','owner','job','active'],'items':['name'],'boss_items':['boss_id','item_id','kind','rate','source'],'maintenance':['start_at','end_at','kind','memo']}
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
  if table=='places':assert d.get('popularity','normal') in ('very_high','high','normal','low','very_low')
  if table=='bosses':
   price=d.get('card_price')
   if price in ('',None):d['card_price']=None
   else:
    assert isinstance(price,int) and not isinstance(price,bool) and 0<=price<=999999999999999
   day=d.get('card_price_date') or None
   if day:datetime.date.fromisoformat(day)
   d['card_price_date']=day
  values=[d.get(f) for f in fs]
  with db() as c:
   if d.get('id'):
    if 'version' not in d:return jsonify(error='編集画面を再読み込みしてください',code='stale'),409
    cur=c.execute('UPDATE '+table+' SET '+','.join(f+'=?' for f in fs)+',version=version+1 WHERE id=? AND version=?',values+[d['id'],d['version']])
    if cur.rowcount!=1:return jsonify(error='別の端末で変更済みです。再読み込みしてください',code='conflict'),409
    ident=d['id']
   else:ident=c.execute('INSERT INTO '+table+' ('+','.join(fs)+') VALUES ('+','.join('?' for f in fs)+')',values).lastrowid
  invalidate_forecast()
  return jsonify(id=ident)
 except (AssertionError,ValueError,KeyError,sqlite3.Error,TypeError,OverflowError):return jsonify(error='入力値・重複を確認してください'),400
@app.post('/api/event')
def event():
 d=request.get_json()
 try:
  assert d['kind'] in ('kill','seen','absent')
  at=dt(d['at']).isoformat(timespec='seconds');character=d.get('character_id') or None
  with db() as check_db:
   windows=query(check_db,'SELECT * FROM maintenance')
  if in_maintenance(at,windows):return jsonify(error='メンテナンス中の討伐・出現・不在記録は登録できません'),400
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
  invalidate_forecast()
  return jsonify(id=ident)
 except (AssertionError,ValueError,KeyError,sqlite3.Error,TypeError):return jsonify(error='記録内容を確認してください'),400
@app.delete('/api/event/<int:id>')
def delete(id):
 v=request.args.get('version',type=int)
 if v is None:return jsonify(error='編集画面を再読み込みしてください',code='stale'),409
 with db() as c:
  cur=c.execute('DELETE FROM events WHERE id=? AND version=?',(id,v))
  if cur.rowcount!=1:return jsonify(error='別の端末で変更済みです。再読み込みしてください',code='conflict'),409
 invalidate_forecast()
 return jsonify(ok=True)
@app.delete('/api/master/<table>/<int:ident>')
def delete_master(table,ident):
 if table not in FIELDS:return jsonify(error='対象外のマスターです'),404
 version=request.args.get('version',type=int)
 if version is None:return jsonify(error='画面を再読み込みしてください',code='stale'),409
 try:
  with db() as c:
   references={
    'bosses':[('places','boss_id'),('boss_items','boss_id')],
    'places':[('events','place_id')],
    'characters':[('events','character_id')],
    'items':[('boss_items','item_id'),('event_items','item_id')],
   }
   for ref_table,field in references.get(table,[]):
    if c.execute('SELECT 1 FROM '+ref_table+' WHERE '+field+'=? LIMIT 1',(ident,)).fetchone():
     return jsonify(error='関連するデータがあるため削除できません。有効・無効を利用してください'),409
   if table=='boss_items':
    row=c.execute('SELECT boss_id,item_id,kind FROM boss_items WHERE id=?',(ident,)).fetchone()
    if row and c.execute('SELECT 1 FROM event_items ei JOIN events e ON ei.event_id=e.id JOIN places p ON e.place_id=p.id WHERE p.boss_id=? AND ei.item_id=? AND ei.kind=? LIMIT 1',(row['boss_id'],row['item_id'],row['kind'])).fetchone():
     return jsonify(error='獲得履歴で使用されているため削除できません'),409
   cur=c.execute('DELETE FROM '+table+' WHERE id=? AND version=?',(ident,version))
   if cur.rowcount!=1:return jsonify(error='別の端末で変更済みか、削除されています',code='conflict'),409
  invalidate_forecast()
  return jsonify(ok=True)
 except sqlite3.IntegrityError:
  return jsonify(error='関連データがあるため削除できません'),409

@app.post('/api/backup')
def backup():
 dest=(request.get_json() or {}).get('destination','')
 try:
  path=Path(dest);assert dest;path.mkdir(parents=True,exist_ok=True);out=path/('ro_boss_'+now().strftime('%Y%m%d_%H%M%S')+'.db')
  with db() as source,sqlite3.connect(out) as target:source.backup(target)
  return jsonify(file=str(out))
 except (OSError,AssertionError,sqlite3.Error):return jsonify(error='バックアップ先を確認してください'),400
@app.get('/api/forecast')
def forecast():
 # Cache for 60 seconds, but invalidate immediately on any relevant mutation.
 # RLock prevents duplicate heavy calculations from simultaneous browser requests.
 with _forecast_lock:
  current=time.monotonic()
  if (_forecast_cache['result'] is not None and current<_forecast_cache['expires']
      and _forecast_cache['generation']==_forecast_generation):
   app.logger.info('FORECAST cache=hit places=%s',len(_forecast_cache['result']))
   return jsonify(_forecast_cache['result'])
  requested_generation=_forecast_generation
  with db() as c:
   ps=query(c,'SELECT p.*,b.name boss_name,b.image FROM places p JOIN bosses b ON b.id=p.boss_id WHERE p.active=1 AND b.active=1')
   es=query(c,'SELECT * FROM events')
   ms=query(c,'SELECT * FROM maintenance')
  by_place=defaultdict(list)
  for e in es:by_place[e['place_id']].append(e)
  forecast_start=time.perf_counter()
  # Use one reference timestamp for all maps in the same response.
  reference_time=now()
  result=[{**place,**predict_forecast(place,by_place[place['id']],t=reference_time,maintenance=ms)} for place in ps]
  elapsed=(time.perf_counter()-forecast_start)*1000
  if requested_generation==_forecast_generation:
   _forecast_cache.update(result=result,generation=requested_generation,expires=time.monotonic()+60)
  app.logger.info('FORECAST cache=miss places=%s events=%s compute_ms=%.1f',len(ps),len(es),elapsed)
  return jsonify(result)
if __name__=='__main__':app.run(host='127.0.0.1',port=8080)
