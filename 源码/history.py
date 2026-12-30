"""Local log. Packet rows and their effective configuration are immutable after completion."""
import json
import csv
import io
import sqlite3
import zlib
import time
import threading
import uuid
from pathlib import Path
from datetime import datetime,timedelta
from plc import now,NAMES

def dumps(d):return json.dumps(d,ensure_ascii=False,separators=(',',':'),allow_nan=False)
def freeze(d):return zlib.compress(dumps(d).encode(),2)
def thaw(b):return json.loads(zlib.decompress(b))
def ref():return datetime.now().strftime('%m%d%H%M%S')+'-'+uuid.uuid4().hex[:7].upper()

class History:
    def __init__(self,folder):
        self.folder=Path(folder)
        self.folder.mkdir(exist_ok=True,parents=True)
        self.path=self.folder/'定位记录.sqlite'
        self.lock=threading.RLock()
        self.db=db=sqlite3.connect(self.path,check_same_thread=False,isolation_level=None)
        db.executescript('''
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);
        CREATE TABLE IF NOT EXISTS events(t TEXT,title TEXT,detail TEXT,ref TEXT,mode TEXT,ver INTEGER,meta BLOB);
        CREATE INDEX IF NOT EXISTS by_ref ON events(ref);
        CREATE TABLE IF NOT EXISTS traffic(id INTEGER PRIMARY KEY,ref TEXT UNIQUE,t TEXT,host TEXT,kind TEXT,
          status TEXT,addr TEXT,writing INTEGER,bad INTEGER,active INTEGER,data BLOB);
        CREATE INDEX IF NOT EXISTS ip ON traffic(host);
        CREATE INDEX IF NOT EXISTS changes ON traffic(kind,id);
        CREATE INDEX IF NOT EXISTS writes ON traffic(writing,id);
        CREATE INDEX IF NOT EXISTS business ON traffic(id) WHERE kind!='轮询' OR bad=1 OR writing=1;
        CREATE INDEX IF NOT EXISTS dates ON traffic(t);

        CREATE TABLE IF NOT EXISTS samples(ref TEXT PRIMARY KEY,t TEXT,data BLOB);
        ''')
        for b, in db.execute('SELECT data FROM traffic WHERE active=1').fetchall():
            p=thaw(b)
            for r in p['rows']:
                if r['result']=='等待应答':r['result']='接收未知'
            p.update(status='上次退出 · 未知',info='未闭合的发送，重启不补发。')
            self.packet(p)
            self.event('中断记录',p['info'],p['ref'],'stop',p['ver'])
    def read(self):
        with self.lock:
            row=self.db.execute("SELECT v FROM settings WHERE k='app'").fetchone()
            return json.loads(row[0]) if row else {}
    def save(self,d):
        with self.lock:self.db.execute("INSERT OR REPLACE INTO settings VALUES('app',?)",(dumps(d),))
    def event(self,title,detail,ref,mode,ver,meta=None):
        with self.lock:
            self.db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?)',(now(),title,detail,ref,mode,ver,freeze(meta)))
    def events(self,ref='',page=0):
        with self.lock:
            return [dict(n=n,time=t,title=title,detail=d,ref=r,mode=m,ver=v,meta=thaw(b)) for n,t,title,d,r,m,v,b in
              self.db.execute('SELECT rowid,* FROM events WHERE (?="" OR ref=?) ORDER BY rowid DESC LIMIT 40 OFFSET ?',(ref,ref,page*40))]
    def packet(self,p,active=False):
        writing=any(r['dir']=='写' for r in p['rows'])
        bad=any(r['result'] not in ('已读到','写应答') for r in p['rows'])
        addr=','.join(str(a) for r in p['rows'] for a in range(r['n'],r['n']+r['w']))
        with self.lock:
            self.db.execute('''INSERT INTO traffic(ref,t,host,kind,status,addr,writing,bad,active,data)
            VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(ref) DO UPDATE SET kind=excluded.kind,status=excluded.status,
            addr=excluded.addr,writing=excluded.writing,bad=excluded.bad,active=excluded.active,data=excluded.data''',
            (p['ref'],p['ts'],p['cfg']['host'],p['source'],p['status'],addr,writing,bad,active,freeze(p)))
    def request_packet(self,ref):
        """Recover prior reads when a held request is explicitly resumed."""
        with self.lock:
            row=self.db.execute('SELECT data FROM traffic WHERE ref=?',(ref,)).fetchone()
            return thaw(row[0]) if row else None
    def sample(self,ref,body):
        b=freeze(body)
        with self.lock:self.db.execute('INSERT INTO samples VALUES(?,?,?)',(ref,now(),b))
    def get_sample(self,ref):
        with self.lock:
            row=self.db.execute('SELECT data FROM samples WHERE ref=?',(ref,)).fetchone()
            if row:return zlib.decompress(row[0])
    def cleanup(self,days):
        cut=(datetime.now()-timedelta(days=days)).isoformat(' ')
        for table in ('samples','traffic','events'):
            while True:
                with self.lock:
                    cur=self.db.execute(f'DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE t<? LIMIT 400)',(cut,))
                if cur.rowcount<400:break
                time.sleep(.02)
    def packets(self,q='',direction='all',page=0,limit=40):
        clauses=[];args=[];q=q.strip()
        if q.isdecimal():
            clauses.append("(','||addr||',') LIKE ?");args.append('%,'+q+',%')
        elif q:
            clauses.append("(ref LIKE ? OR host LIKE ? OR kind LIKE ? OR t LIKE ? OR status LIKE ?)");args+=['%'+q+'%']*5
        if direction=='business':clauses.append("(kind != '轮询' OR bad=1 OR writing=1)")
        if direction=='err':clauses.append('bad=1')
        if direction=='写':clauses.append('writing=1')
        if direction=='读':clauses.append("kind NOT IN ('人工单发','外部 I/O','启动高位处置')")
        sql='SELECT data FROM traffic '+('WHERE '+' AND '.join(clauses) if clauses else '')+' ORDER BY id DESC LIMIT ? OFFSET ?'
        # A long lookup of an old address must not hold the writer lock.
        db=sqlite3.connect(self.path,timeout=2)
        try:return [thaw(row[0]) for row in db.execute(sql,(*args,limit,page*limit))]
        finally:db.close()

def export(packets,q,direction):
    out=io.StringIO()
    w=csv.writer(out)
    w.writerow(['请求号','发起时间','请求时间','返回时间','Modbus Server IP','Modbus 端口','站号','配置的 AGV IP','AGV 端口','版本','模式','发起来源','数据摘要','方向','字段','配置起址','配置末址','协议起址','事务字数','字段协议地址','字序','事务号','功能码','原始字0','原始字1','业务含义','结果','说明'])
    for p in packets:
        c=p['cfg']
        for r in p['rows']:
            if q.isdecimal() and not r['n']<=int(q)<r['n']+r['w']:continue
            if direction in ['读','写'] and direction!=r['dir']:continue
            if direction=='err' and r['result'] in ('已读到','写应答'):continue
            group=[o for o in p['rows'] if o['num']==r['num']] if r['num'] else []
            words=(r['words'] or [])+['','']
            w.writerow([p['ref'],p['ts'],r['when'],r.get('done'),c['host'],c['port'],c['unit'],c['src'],c['srcPort'],p['ver'],
              '离线模拟' if c['source']=='offline' else c['plcMode'],p['source'],p['summary'],r['dir'],NAMES[r['id']],
              r['n'],r['n']+r['w']-1,min(o['n'] for o in group)-c['base'] if group else '',sum(o['w'] for o in group) or '',
              r['n']-c['base'],c['order'],r['num'],r['fc'],words[0],words[1],r['msg'],r['result'],p['info']])
    return out.getvalue().encode('utf-8-sig')
