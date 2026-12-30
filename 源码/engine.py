"""B2 control authority, observation acquisition and serialized PLC task queue."""
from collections import deque
import copy
import json
import socket
import threading
import time
import traceback
from pathlib import Path
from history import History,ref,dumps
import vision
import teach_archive
from src_lidar.core import Settings,TcpSource
from plc import Link,now,publish_plan,measurement

def describe(v):
    if not v:return '无可用结果'
    if v.get('none'):return '无桶'
    return f"{v['id']} · 前方 {v['z']:.1f} mm · {v['d']} {v['a']:.2f}°"

def batch(c,ver,source):
    return dict(ref=ref(),cfg=c,ver=ver,source=source,ts=now(),summary='',status='进行中',info='',rows=[])

class Engine:
    def __init__(self,folder,startup=None):
        self.lock=threading.RLock()
        self.frame_arrived=threading.Condition(self.lock)
        self.history=h=History(folder)
        self.startup=startup
        self.stop=threading.Event()
        self.wake=threading.Event()
        self.rescan=threading.Event()
        self.active_src=None
        self.channels={k:dict(wanted=False,rev=0,phase='idle',detail='',when='') for k in ('agv','mb')}
        self.link=Link(self.lock,lambda p:h.packet(p,True))
        self.jobs=deque()
        self.workers=[]
        self.epoch=0
        self.closed=False
        self.pending=None
        self.frame=0
        self.samples=deque(maxlen=40)
        self.obs=self.raw=None
        self.scene='abc'
        self.radar=False
        self.error='等待观测'
        self.plcError=self.ioError=''
        self.plc=False
        self.offPlc=self.offRadar=True
        self.lastTrig=self.lastTeach=None
        self.retry=0
        self.stamps={}
        self.sim=dict(trig=0,teach=0)
        self.remeasure=False
        self.data=dict(paused=[],cfg=vision.config({}),ver=1,prev=None,control='auto',draft=None,last=None,
                    teach=None,high=False,teachClosed=None,highRef='',highVersion=0,highCfg=None)
        try:
            saved=h.read()
            self.data.update(saved)
            self.data['cfg']=vision.config(self.cfg)
            if self.control not in ('auto','stop','hand'):raise ValueError('操作权异常')
        except Exception as exc:
            self.data.update(cfg=vision.config({}),control='stop',ver=1,teach=None,high=False,draft=None)
            self.event('上次操作权未知',str(exc)+'，已停发，可重新设置或接管。')
        if self.control=='auto' and not self.cfg['work']:self.data.update(control='stop')
        if self.data['draft']:self.data['draft']['old']=True
        t=self.data['teach']
        if t:
            if not t.get('archive') or not t.get('ready'):
                t.update(phase='failed',held=True,ready=False,error=t.get('error') or '上次任务未完整存档，等待外部复位')
            elif self.control!='auto':t['held']=True
        with self.lock:self.setup_channels()
        self.save()
        self.event('程序启动','保留操作权，旧任务不自动重放。')
    @property
    def cfg(self):return self.data['cfg']
    @property
    def ver(self):return self.data['ver']
    @property
    def control(self):return self.data['control']
    def event(self,title,detail='',ref='',meta=None):
        self.history.event(title,detail,ref,self.control,self.ver,meta)
    def save(self):self.history.save(self.data)
    def address(self,k):
        c=self.cfg
        return (f"AGV 激光 {c['src']}:{c['srcPort']}" if k=='agv' else
                f"Modbus Server {c['host']}:{c['port']} 站 {c['unit']}")

    def channel_result(self,k,phase,detail):
        chan=self.channels[k]
        if chan['phase']!=phase or (phase in ('failed','retry') and detail!=chan['detail']):
            title={'online':'通信正常','retry':'等待自动重连','failed':'单独测试失败','stale':'激光数据过期'}[phase]
            self.event(title,self.address(k)+'　'+detail)
        chan.update(phase=phase,detail=detail,when=now())
        if phase=='failed':
            chan['wanted']=False
            if k=='mb':self.link.close()

    def reset_channel(self,k,wanted,phase=None):
        """Under the engine lock. Invalidate old completions before closing their transport."""
        ch=self.channels[k]
        ch.update(wanted=wanted,rev=ch['rev']+1,detail='',when=now(),
                  phase=phase or ('connecting' if wanted else 'paused'))
        if k=='mb':
            self.link.close()
            self.plc=False;self.plcError=''
            self.lastTrig=self.lastTeach=None
            self.wake.set()
        else:
            self.radar=False;self.error='';self.remeasure=False
            self.obs=self.raw=None
            self.samples.clear()
            if self.data['draft'] and self.data['draft'].get('origin',{}).get('f'):
                self.data['draft']['old']=True
            if self.active_src:self.active_src.close()
            self.rescan.set()

    def setup_channels(self,old=None):
        c=self.cfg;mode=c['source']
        if old and old['source']!=mode:self.data['paused']=[]
        for k in ('agv','mb'):
            if mode=='offline':
                self.reset_channel(k,False,'demo')
            elif mode=='test':
                # Applying an edit on one side of the test page leaves the other TCP session alone.
                keys=('src','srcPort','lasers','hz','age','skew','zero','mirror','centerF','centerL','heading',
                      'dia','dmin','dmax','points','rms','x','z') if k=='agv' else (
                      'host','port','unit','poll','timeout','trig','teach','teachMode','base')
                if not old or old['source']!=mode or any(old[name]!=c[name] for name in keys):
                    self.reset_channel(k,False,'idle')
            elif k=='mb' and c['plcMode']=='off':
                self.reset_channel(k,False,'off')
            else:
                self.reset_channel(k,k not in self.data['paused'])

    def connection(self,arg):
        k=arg.get('device');connect=arg.get('connect')
        if k not in self.channels or type(connect) is not bool:raise ValueError('无效的设备操作')
        if connect and arg.get('ver')!=self.ver:raise ValueError('地址已变更，请核对生效的设备地址')
        mode=self.cfg['source']
        if mode=='offline':
            if k=='agv':self.offRadar=connect
            else:self.offPlc=connect
            self.demo()
            self.event('模拟连接' if connect else '模拟断开',self.address(k)+'　离线模拟，未访问设备')
            return
        if connect and k=='mb' and mode=='live' and self.cfg['plcMode']=='off':
            raise ValueError('Modbus 已关闭。可选择「单独测试」，或将工作方式改为只读后保存。')
        ch=self.channels[k]
        if connect and ch['wanted'] and ch['phase'] in ('online','connecting'):return
        if not connect:
            if k=='mb' or (mode=='live' and self.control=='auto'):self.cancel()
            if mode=='live' and k not in self.data['paused']:self.data['paused'].append(k)
        elif k in self.data['paused']:self.data['paused'].remove(k)
        self.reset_channel(k,connect)
        self.event('请求连接' if connect else '手动断开',self.address(k)+'　'+
                   ('单独测试 · 只读' if mode=='test' else '自动运行')+('' if connect else '，不自动重连'))

    def start(self):
        for fn in [self.capture,self.dispatch,self.io_listener,self.cleanup]:
            t=threading.Thread(target=self.supervise,args=(fn,),daemon=True)
            self.workers.append(t);t.start()
    def supervise(self,fn):
        while not self.stop.is_set():
            try:fn()
            except Exception:
                with self.lock:
                    self.cancel()
                    self.data['control']='stop'
                    self.error='后台异常，已停发，请检查运行记录'
                    try:
                        self.save();self.event(fn.__name__+' 运行异常',traceback.format_exc())
                    except Exception:pass
                self.stop.wait(2)
    def cleanup(self):
        while not self.stop.is_set():
            self.history.cleanup(self.cfg['archiveDays'])
            self.stop.wait(86400)
    def close(self):
        with self.lock:
            if self.closed:return
            self.closed=True;self.stop.set();self.cancel();self.rescan.set()
            self.link.close()
            if self.active_src:self.active_src.close()
        for t in self.workers:t.join(2.5)
        if not any(t.is_alive() for t in self.workers):
            self.link.close();self.history.db.close()
    def fresh(self):
        return bool(self.radar and self.obs and (self.cfg['source']=='offline' or time.monotonic()-self.obs['mono']<=self.cfg['age']/1000))
    def state(self):
        with self.lock:
            obs=self.obs or {}
            g=self.fresh()
            return copy.deepcopy(dict(**self.data,channels=self.channels,pending=self.pending,radar=self.radar,expired=self.radar and not g,
                plc=self.plc,frame=self.frame,scene=self.scene,error=self.error,plcError=self.plcError,ioError=self.ioError,
                ageMs=round(1000*(time.monotonic()-obs['mono'])) if obs else None,cloud=obs.get('cloud',[]) if g else [],
                items=obs.get('items',[]) if g else [],devices=obs.get('devices',[]),stamp=obs.get('stamp',[]),
                skew=obs.get('skew',0),sim=self.sim,offRadar=self.offRadar,offPlc=self.offPlc))
    def accept(self,obs,raw=None):
        self.frame+=1
        obs.update(frame=self.frame,version=self.ver,received=now())
        self.obs=obs;self.raw=raw
        self.samples.append(obs)
        self.frame_arrived.notify_all()
        self.error='';self.radar=True
        if self.remeasure:
            self.remeasure=False;self.event('重测完成',f'观测 #{self.frame} · '+describe(vision.select(obs['items'])))
    def demo(self):
        self.radar=self.offRadar;self.plc=self.offPlc
        self.error='' if self.radar else '模拟雷达断开'
        if self.radar:self.accept(dict(**vision.mock(self.scene,self.cfg),mono=time.monotonic()))
    def capture(self):
        last=None;src=None;version=-1
        try:
            while not self.stop.is_set():
                self.rescan.clear()
                with self.lock:
                    c=self.cfg;v=self.ver;ch=self.channels['agv'];rev=ch['rev']
                    if version!=rev:
                        if src:src.close()
                        version=rev;src=self.active_src=None
                        sourceKey=(c['src'],c['srcPort'],c['lasers']);last=self.stamps.get(sourceKey)
                        if c['source']=='offline':self.demo()
                    enabled=ch['wanted']
                if not enabled:
                    self.rescan.wait(1);continue
                started=time.monotonic()
                try:
                    if src is None:
                        opts=Settings(ip=c['src'],port=c['srcPort'],timeout=1.5,hz=c['hz'],raw_only=True)
                        opts.validate()
                        with self.lock:
                            if ch['rev']!=rev or self.stop.is_set():continue
                            src=self.active_src=TcpSource(opts,self.stop)
                        src.open()
                    with self.lock:
                        if ch['rev']!=rev or self.stop.is_set():continue
                    query_started=time.monotonic()
                    record=src.query(1009,{'step':1})
                    if record.get('protocol_error'):raise ValueError(record['protocol_error'])
                    raw=record['data']
                    received=time.time()*1000
                    obs=vision.decode(raw,c,received)
                    obs['started']=query_started
                    stamps=tuple(map(int,obs['stamp']))
                    obs['mono']=min(started,time.monotonic()-(received-obs['clock'])/1000)
                    with self.lock:
                        if rev!=ch['rev'] or v!=self.ver or self.stop.is_set():continue
                        if last and all(y-x>2_000_000_000 for x,y in zip(stamps,last)):
                            # A reboot may reset the SRC monotonic clock. Require a subsequent advancing sample.
                            last=stamps;self.stamps[sourceKey]=last;self.radar=False
                            self.error='设备时间回跳，等待下一帧'
                            self.channel_result('agv','stale',self.error)
                        elif last and any(x<=y for x,y in zip(stamps,last)):
                            if not self.fresh():
                                self.error='采样时间未前进，旧帧未续期'
                                self.channel_result('agv','stale',self.error)
                        else:
                            last=stamps;self.stamps[sourceKey]=last
                            self.accept(obs,raw)
                            if self.fresh():
                                points=sum(d['count'] for d in obs['devices'])
                                self.channel_result('agv','online',f"第 {self.frame} 帧 · {len(obs['devices'])} 路激光 · {points} 点")
                            else:
                                self.error='采样已过期，请核对帧龄设置'
                                self.channel_result('agv','stale',self.error)
                except Exception as e:
                    if src:src.close()
                    src=None
                    with self.lock:
                        if ch['rev']==rev and not self.stop.is_set():
                            self.active_src=None
                            self.radar=False;self.error=str(e)
                            self.channel_result('agv','failed' if c['source']=='test' else 'retry',str(e))
                    self.rescan.wait(1);continue
                self.rescan.wait(max(.01,1/c['hz']-time.monotonic()+started))
        finally:
            if src:src.close()
    def io_listener(self):
        while not self.stop.is_set():
            c=self.cfg
            if c['source']!='live' or not c['ioOn']:
                self.ioError='';self.stop.wait(.4);continue
            try:
                with socket.socket() as server:
                    server.bind((c['ioIP'],c['ioPort']));server.listen(4)
                    server.settimeout(.3);self.ioError=''
                    while not self.stop.is_set() and self.cfg is c:
                        try:conn,addr=server.accept()
                        except socket.timeout:continue
                        with conn:
                            conn.settimeout(.5)
                            try:data=conn.recv(64)
                            except OSError:continue
                            if not data:continue
                            with self.lock:
                                if self.cfg is not c:continue
                                ok=(self.control=='auto' and not self.pending and not self.jobs and
                                    self.channels['agv']['wanted'] and self.channels['mb']['wanted'])
                                self.event('I/O 请求'+('' if ok else ' · 忙或已接管，未发'),str(addr)+' · '+data.hex())
                                if ok:self.enqueue('io')
            except Exception as exc:
                self.ioError='I/O 监听异常 '+str(exc);self.stop.wait(2)
    def enqueue(self,action,arg=None):
        self.jobs.append((self.epoch,action,arg));self.wake.set()
    def cancel(self):
        self.epoch+=1
        self.frame_arrived.notify_all()
        self.jobs.clear()
        if self.pending:self.pending['cancelled']=True
        if self.data['teach']:
            t=self.data['teach'];t['held']=True
            if t.get('phase') in ('acquiring','publishing'):t.update(phase='interrupted',error='操作员已取消，未完成存档')
        self.wake.set()
    def draft(self,arg):
        if self.control=='auto':raise ValueError('请先接管或停发')
        if 'pick' in arg:
            o=next((o for o in self.samples if o['frame']==int(arg['frame'])),None)
            if not o:raise ValueError('所选观测已移出缓存，请重新选桶')
            p=next((p.copy() for p in o['items'] if p['id']==arg['pick']),None)
            if not p:raise ValueError('原帧没有该桶')
            f=o['frame']
        else:p=vision.manual(arg,self.cfg);f=None
        p['origin']=dict(f=f,v=self.ver,time=now(),target=p['id'])
        p['old']=bool(f and f!=self.frame)
        self.data['draft']=p
    def action(self,action,arg=None):
        with self.lock:
            d=self.data;c=self.cfg;arg=arg or {}
            if action=='connection':
                self.connection(arg)
            elif action in ('control','stop','return','abort'):
                if action=='return' and d['draft']:
                    self.event('交回前存档',describe(d['draft'])+' · 未发送',meta=d['draft']);d['draft']=None
                self.cancel()
                d['control']=dict(control='hand',stop='stop',**{'return':'auto'}).get(action,self.control)
                if action=='return':
                    if c['source']=='live':
                        for k in tuple(d['paused']):
                            if k=='mb' and c['plcMode']=='off':continue
                            self.connection({'device':k,'connect':True,'ver':self.ver})
                    self.radar=False;self.rescan.set()
                    if c['source']=='offline':self.demo()
                self.event(dict(control='人工接管',stop='停止发送',abort='取消本单',**{'return':'交回自动'})[action],'已发部分无法撤回，未发部分撤销。')
            elif action=='config':
                if arg['ver']!=self.ver:raise ValueError('设置已在另一窗口变更，请重新加载')
                new=vision.config({**c,**arg['cfg']})
                if new['launch']!=c['launch']:
                    if not self.startup:raise ValueError('此运行方式未开放 Windows 登录项')
                    self.startup(new['launch'])
                self.cancel()
                d.update(prev=c,cfg=new,ver=self.ver+1)
                self.setup_channels(c)
                self.sim=dict(trig=0,teach=0)
                if d['draft']:d['draft']['old']=True
                self.rescan.set()
                names={'src':'AGV IP','srcPort':'AGV 端口','host':'Modbus Server IP','port':'Modbus 端口','unit':'Modbus 站号'}
                self.event('应用参数 V'+str(self.ver),'，'.join(f'{names.get(k,k)} {c[k]} → {val}' for k,val in new.items() if val!=c[k]),meta=dict(before=c,after=new))
            elif action=='draft':
                self.draft(arg)
            elif action=='discard':
                self.event('放弃草稿',describe(d['draft']),meta=d['draft']);d['draft']=None
            elif action=='send':
                if self.control=='auto':raise ValueError('请先接管或停发')
                if arg.get('value'):self.draft(arg['value'])
                if not d['draft']:raise ValueError('请选择桶、手填或判无桶')
                if arg.get('ver')!=self.ver:raise ValueError('目标配置已变化，请看清新地址后重新单发')
                if any(j[1]=='send' for j in self.jobs) or (self.pending and not self.pending.get('cancelled')):raise ValueError('上次单发处理中')
                self.enqueue('send',copy.deepcopy(d['draft']))
            elif action=='measure':
                if c['source']!='offline' and not self.channels['agv']['wanted']:raise ValueError('请先连接 AGV 激光')
                self.remeasure=True
                if c['source']=='offline':self.demo()
                else:self.rescan.set()
            elif action=='readNow':
                if c['source']!='offline' and not self.channels['mb']['wanted']:raise ValueError('请先连接 Modbus Server')
                self.enqueue('read')
            elif action in ('highTake','highSkip'):
                if action=='highTake' and c['source']=='test':raise ValueError('单独测试仅查看触发值，不处理现场任务')
                if not d['high']:raise ValueError('已无待处理的高位')
                if action=='highTake':self.enqueue('high',(d['highCfg'],d['highVersion'],d['highRef']))
                else:self.event('忽略高位','等待回落，不重复响应',d['highRef'])
                d['high']=False
            elif action in ('teachAck','teachClose','teachTake'):
                if not d['teach']:raise ValueError('示教器已无待办')
                if action in ('teachAck','teachTake'):
                    t=d['teach']
                    if c['source']=='test' or (c['source']=='live' and c['plcMode']!='write'):
                        raise ValueError('当前仅可测试或读取，不允许写示教器寄存器')
                    if not self.same_pendant(t['cfg'],c):raise ValueError('示教器端点或地址已改，请先核对并恢复原站')
                    if action=='teachAck':
                        if not t.get('ready') or not t.get('archive'):raise ValueError('没有完整存档，不能清零')
                        t['held']=True;self.enqueue('ack',t['ref'])
                    else:
                        if t.get('phase')!='held' or t['ver']!=self.ver:raise ValueError('该请求已处理或配置已变')
                        t.update(phase='acquiring',held=True)
                        self.enqueue('takeTeach',t['ref'])
                else:
                    d['teachClosed']=d['teach']['ref'];self.event('本地结束示教','不清零外部请求',d['teachClosed']);d['teach']=None
            elif c['source']=='offline' and action in ('abc','bc','c','empty','trigger','teach','startupHigh','radar','plc','fall','teachFall'):
                if action in ('abc','bc','c','empty'):self.scene=action;self.demo()
                elif action=='radar':self.offRadar=not self.offRadar;self.demo()
                elif action=='plc':self.offPlc=not self.offPlc;self.demo()
                else:self.enqueue('sim',action)
            else:raise ValueError('操作不可用')
            self.save()

    def dispatch(self):
        due=0;version=None
        try:
            while not self.stop.is_set():
                with self.lock:
                    self.wake.clear()
                    c=self.cfg;v=self.ver;epoch=self.epoch
                    ch=self.channels['mb'];rev=ch['rev']
                    if version!=rev:version=rev;due=0;self.link.close()
                    enabled=ch['wanted']
                    job=self.jobs.popleft() if self.jobs else None
                if job:
                    e,act,arg=job
                    if e!=epoch:continue
                    if act=='send':self.publish(batch(c,v,'人工单发'),e,arg)
                    elif act=='io':self.publish(batch(c,v,'外部 I/O'),e)
                    elif act=='ack':self.ack(e,arg,True)
                    elif act=='takeTeach':
                        t=self.data['teach']
                        if t and t['ref']==arg:
                            b=self.history.request_packet(arg) or batch(c,v,'人工执行示教')
                            b.update(ref=arg,source='人工执行示教',status='进行中')
                            if b['rows']:b['info']='原始触发读取和人工复核见本单明细'
                            def current():return self.epoch==e and self.data['teach'] is t
                            if self.send(b,[('teach',None,'核对示教请求')],current,True) and b['rows'][-1]['words']==[1]:
                                self.run_teach(t,b,e,True)
                            else:
                                with self.lock:
                                    if current():t.update(phase='held',error='原站未确认请求，未执行');self.save()
                                b['status']='未执行';self.history.packet(b)
                    elif act=='high':
                        old,ov,original=arg
                        b=batch(old,ov,'启动高位处置')
                        b['info']='源单 '+original
                        self.publish(b,e,explicit=True)
                    elif act=='read':self.poll(c,v,e,'手动读值',rev)
                    elif act=='sim':
                        with self.lock:
                            if e!=self.epoch or c['source']!='offline':continue
                            if arg=='startupHigh':self.lastTrig=None
                            elif arg=='trigger':self.lastTrig=0
                            key='teach' if arg in ('teach','teachFall') else 'trig'
                            self.sim[key]=int(arg not in ('fall','teachFall'))
                        self.poll(c,v,e,'模拟请求')
                        if arg=='trigger':
                            with self.lock:self.sim['trig']=0;self.lastTrig=0
                    continue
                if not enabled:
                    self.wake.wait(.5);continue
                if time.monotonic()>=due:
                    self.poll(c,v,epoch,'轮询',rev)
                    due=time.monotonic()+(c['poll']/1000 if self.plc else max(1,c['poll']/1000))
                else:self.wake.wait(.1 if due==0 else min(.2,max(.01,due-time.monotonic())))
        finally:self.link.close()
    def send(self,b,group,guard,reading=False,skip=''):
        k=group[0][0]
        sim=b['cfg']['source']=='offline'
        if sim and not self.offPlc and not skip:skip='模拟 PLC 断开'
        channel=self.channels['mb'];rev=channel['rev']
        def allowed():
            return guard() and (sim or (rev==channel['rev'] and channel['wanted']))
        if not sim and not channel['wanted'] and not skip:skip='Modbus 已断开，未向设备发送'
        if self.cfg['source']=='test' and not reading:skip='单独测试只读，未写寄存器'
        ok=self.link.exchange(b,group,allowed,reading,self.sim.get(k,0),skip)
        if not skip and b['ver']==self.ver and (ok or b['rows'][-1]['result']!='未发出' or not reading):
            with self.lock:
                if rev==channel['rev'] and b['ver']==self.ver and (sim or channel['wanted']):
                    self.plc=ok
                    self.plcError='' if ok else b['info']
        return ok
    def new_observation(self,epoch):
        """Pin the first usable scan acquired after the trigger. Never reuse the preview."""
        with self.frame_arrived:
            if self.epoch!=epoch:return None,None
            if self.cfg['source']=='offline':
                self.demo()
                return (self.obs,None) if self.fresh() else (None,None)
            if not self.channels['agv']['wanted']:return None,None
            after=time.monotonic()
            deadline=after+max(1.65,self.cfg['age']/1000)
            self.rescan.set()
            while epoch==self.epoch and not self.stop.is_set():
                if self.fresh() and self.obs.get('started',0)>=after:
                    return self.obs,self.raw
                remaining=deadline-time.monotonic()
                if remaining<=0:break
                self.frame_arrived.wait(min(.12,remaining))
                if self.cfg['hz']<4:self.rescan.set()
            return None,None

    def poll(self,c,v,epoch,source='轮询',rev=None):
        b=batch(c,v,source);d=self.data
        ch=self.channels['mb']
        same=lambda:(v==self.ver and not self.stop.is_set() and
                     (rev is None or (ch['rev']==rev and ch['wanted'])))
        normal_ok=self.send(b,[('trig',None,'定位触发')],same,True)
        val=b['rows'][-1]['words'][0] if normal_ok else None
        teach=None;teach_ok=c['teachMode']=='off'
        # A missing 4503 read must not hide an independent pendant request.
        if not teach_ok and same():
            teach_ok=self.send(b,[('teach',None,'示教触发')],same,True)
            if teach_ok:teach=b['rows'][-1]['words'][0]
        ok=normal_ok and teach_ok
        dispatch=False;task=None;retry=None;teach_batch=None
        with self.lock:
            b['status']='已读取' if ok else '读取失败'
            if not same():
                b['info']='连接或配置已变，原查询结束';self.history.packet(b);return
            if c['source']!='offline':
                self.plc=ok
                self.plcError='' if ok else b['info']
                if ok:
                    detail=f"{c['trig']} = {val}"
                    if teach is not None:detail+=f"　{c['teach']} = {teach}"
                    self.channel_result('mb','online',detail)
                else:
                    self.channel_result('mb','failed' if c['source']=='test' else 'retry',b['info'])
            if c['source']=='test':
                if source=='轮询':b['source']='单独测试'
                self.history.packet(b)
                return
            automatic=(self.control=='auto' and epoch==self.epoch and
                       (c['source']=='offline' or self.channels['agv']['wanted']))
            if val==1:
                if self.lastTrig is None:
                    if not d['high']:
                        d.update(high=True,highCfg=c,highVersion=v,highRef=b['ref'])
                        b.update(source='启动高位',status='待核对')
                        self.event('触发已高','未观察到上升沿，等待操作员决定或触发回落。',b['ref']);self.save()
                elif self.lastTrig!=1:
                    b['source']='定位触发'
                    dispatch=automatic and not d['high']
                    if not dispatch:
                        b['status']='未发送'
                        self.event('收到请求 · 未自动写入','接管、停发、激光手动断开或高位待核对',b['ref'])
            elif val is not None and d['high'] and d['highVersion']==v:
                d['high']=False;self.event('定位触发已回落','',b['ref']);self.save()
            if val is not None:self.lastTrig=val
            if teach==1:
                writable=c['source']=='offline' or c['plcMode']=='write'
                if not d['teach'] and not d['teachClosed'] and writable:
                    # Distinct jobs even when both input words go high in one poll.
                    if b['source'] in ('定位触发','启动高位'):
                        teach_batch=batch(c,v,'示教器定位')
                        teach_batch['info']='触发读取见 '+b['ref']
                    else:
                        teach_batch=b
                        b['source']='示教器定位'
                    t=d['teach']=dict(ref=teach_batch['ref'],cfg=c,ver=v,ready=False,held=not automatic,
                                       phase='acquiring' if automatic else 'held',error='')
                    if automatic:task=t
                    else:teach_batch['status']='已暂停'
                    self.event('示教器请求','取得新帧后定位并存档' if automatic else '操作员控制中，未执行',t['ref'])
                    self.save()
                t=d['teach']
                if t and t['ready'] and not t['held'] and automatic and t['ver']==v and time.monotonic()>=self.retry:
                    retry=t['ref']
            elif teach==0:
                if d['teach'] and self.same_pendant(d['teach']['cfg'],c):
                    self.event('示教器已回落','外部读到 0，结束跟踪，不重放',d['teach']['ref']);d['teach']=None;self.save()
                if d['teachClosed']:d['teachClosed']=None;self.save()
            if teach is not None:self.lastTeach=teach
        if dispatch:self.publish(b,epoch,snapshot=self.new_observation(epoch))
        elif not task or teach_batch is not b:self.history.packet(b)
        if task:
            self.run_teach(task,teach_batch,epoch)
        elif teach_batch is not None and teach_batch is not b:
            self.history.packet(teach_batch)
        if retry:self.ack(epoch,retry,False)

    @staticmethod
    def same_pendant(a,b):
        return all(a[k]==b[k] for k in ('source','host','port','unit','base','teach'))

    def run_teach(self,t,b,epoch,explicit=False):
        def current():
            return (self.data['teach'] is t and self.epoch==epoch and not self.stop.is_set() and
                    (explicit or self.control=='auto') and self.ver==t['ver'])
        with self.lock:
            if not current():
                b.update(status='已撤销',info='操作权或配置已改变，未执行示教')
                self.history.packet(b);return
            t['phase']='acquiring'
        obs,raw=self.new_observation(epoch)
        with self.lock:
            if not current():
                b.update(status='已撤销',info='采集期间操作权已变，未发布')
                self.history.packet(b);return
            t['phase']='publishing'
        chosen=self.publish(b,epoch,explicit=explicit,snapshot=(obs,raw),pendant=t)
        with self.lock:
            if not current():return
            t['phase']='saving'
        try:
            receipt=teach_archive.save(self.history.folder,b,obs,raw,chosen)
        except Exception as exc:
            with self.lock:
                t.update(phase='failed',held=True,ready=False,error=str(exc))
                self.event('示教存档失败',f"{exc}。不清零，不重复采集。请排查后由外部复位再触发。",t['ref'])
                self.save()
            return
        with self.lock:
            t.update(phase='ack',ready=True,archive=receipt,error='',held=not current())
            self.event('示教存档完成',receipt['path']+'　原始点云、识别图、测量数据已回读。'+
                       '结果发布：'+b['status']+'。清零只确认存档。',t['ref'],dict(archive=receipt))
            self.save()
            if not current():return
        self.ack(epoch,t['ref'],explicit)

    def ack(self,epoch,original,explicit):
        with self.lock:
            t=self.data['teach']
            if not t or t['ref']!=original or not t['ready'] or 'archive' not in t:return
        c=t['cfg'];b=batch(c,t['ver'],'示教器清零')
        b['summary']='存档完成，源单 '+original+'，不表示检测通过'
        def guard():
            return (self.epoch==epoch and self.data['teach'] is t and (explicit or
                    (not t['held'] and self.control=='auto' and self.ver==t['ver'])) and
                    self.same_pendant(c,self.cfg) and not self.stop.is_set() and
                    (c['source']=='offline' or (c['source']=='live' and self.cfg['plcMode']=='write')))
        if not guard():return
        try:
            teach_archive.read_verified(self.history.folder,original,t['archive']['digests'])
        except Exception as exc:
            with self.lock:
                t.update(phase='failed',held=True,ready=False,error=str(exc))
                self.event('存档复核失败，未清零',str(exc),original);self.save()
            return
        ok=self.send(b,[('teach',None,'核对原单示教请求')],guard,True)
        value=b['rows'][-1]['words'] if ok else None
        if value==[1]:
            ok=self.send(b,[('teach',[0],b['summary'])],guard)
        else:
            if ok:b['info']='原请求已回落或改变，未再次写入'
            ok=False
        with self.lock:
            b['status']='写应答' if ok else '已读到 0' if value==[0] else '未确认清零'
            self.history.packet(b)
            if self.data['teach'] is t:
                if ok or value==[0]:
                    self.data['teach']=None;self.lastTeach=0
                    if c['source']=='offline':self.sim['teach']=0
                else:
                    t.update(error=b['info'] or '未收到有效写应答',phase='ack')
                    if explicit or epoch!=self.epoch:t['held']=True
            self.retry=time.monotonic()+2
            self.save()
            self.event(b['status'],b['summary']+' '+b['info'],b['ref'],dict(archive=t['archive']))

    def publish(self,b,epoch,manual=None,explicit=False,snapshot=None,pendant=None):
        c=b['cfg'];manual_send=manual is not None
        with self.lock:
            if snapshot is None:
                obs=self.obs if self.fresh() else None
                raw=self.raw if obs else None
            else:obs,raw=snapshot
            chosen=manual or ((vision.select(obs['items']) or dict(none=True,id='无桶')) if obs else None)
            metrics=measurement(c,chosen)
            b['summary']=describe(chosen)+' · 状态 '+str(metrics['status'])
            if metrics['status']!=2:b['summary']+=f" · 中心 {metrics['distance_word']} mm"
            b['measurement']=metrics
            b['frame']=obs['frame'] if obs else None
            self.pending=dict(ref=b['ref'],value=chosen,sent=False)
            if epoch!=self.epoch:self.pending['cancelled']=True
        def guard():
            return (epoch==self.epoch and not self.stop.is_set() and
              (pendant is None or self.data['teach'] is pendant) and
              (manual_send or explicit or self.control=='auto') and c['source']==self.cfg['source'] and
              (c['source']=='offline' or self.cfg['plcMode']=='write') and
              (manual_send or not chosen or bool(obs and self.radar and (c['source']=='offline' or time.monotonic()-obs['mono']<=c['age']/1000))))
        if chosen and pendant is None:
            source_obs=obs
            if manual_send:
                oldframe=manual.get('origin',{}).get('f')
                source_obs=next((o for o in self.samples if o['frame']==oldframe),None) if not manual.get('old') else None
                b['frame']=oldframe
            self.history.sample(b['ref'],dict(observation=source_obs,raw=raw if source_obs is obs else None,chosen=chosen,cfg=c,manual=manual_send))
        groups=publish_plan(c,chosen)
        failure=''
        if not chosen:b['info']='无有效新帧，按采集失败处理，仅清零及发布无效状态。'
        if c['source']=='live' and self.cfg['plcMode']!='write':failure='现场只读或关闭，未向 PLC 发送'
        if 'test' in (c['source'],self.cfg['source']):failure='单独测试只读，未发送写入'
        if c['source']!=self.cfg['source']:failure='数据来源已变，原单不跨模式发送'
        for group in groups:
            ok=self.send(b,group,guard,skip=failure)
            if not ok:failure=b['info'] or '中断，后续未发'
            with self.lock:
                if ok:self.pending['sent']=True
        wrote=[r for r in b['rows'] if r['dir']=='写']
        partial=any(r['result']=='写应答' for r in wrote)
        unknown=any(r['result']=='接收未知' for r in wrote)
        label='接收未知' if unknown else ('部分写入' if partial else '未发出') if failure else '写应答'
        b['status']=label
        self.history.packet(b)
        with self.lock:
            self.pending=None
            if manual_send and not failure and self.data['draft']==manual:self.data['draft']=None
            self.data['last']=dict(ref=b['ref'],time=now()[11:19],text=b['summary'],cfg=c,
                  label=('模拟 · ' if c['source']=='offline' else '')+label)
            self.event(b['source']+' · '+label,b['summary']+' '+b['info'],b['ref'],
                dict(frame=b['frame'],chosen=chosen,version=b['ver'],measurement=metrics,sample=bool(chosen and pendant is None)))
            self.save()
        return chosen
