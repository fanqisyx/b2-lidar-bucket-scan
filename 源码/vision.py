"""B2 geometry, independent of the PLC, window and deployment profile."""
import ipaddress
import math

from detector import Scan, BucketFilters, detect
from src_lidar.core import normalize_scans
from src_lidar.geometry import build_fusion

DEFAULT = dict(host='127.0.0.1',port=502,unit=1,base=0,order='CDAB',trig=4503,teach=4506,
    state=4003,yaw=4004,dist=4006,offset=4008,forward=4010,turn=4012,move=4014,
    x=200,z=3000,work=True,launch=False,source='offline',src='127.0.0.1',srcPort=19204,
    lasers='laser1,laser2',hz=5,age=500,skew=70,zero='',mirror=False,centerF=0,centerL=0,heading=0,
    dia=1200,dmin=1150,dmax=1250,points=7,rms=25,archiveDays=30,plcMode='read',poll=150,timeout=800,
    height=0,comp=0,teachMode='archive',ioPort=15020,ioOn=False,ioIP='127.0.0.1',
    lowMode=True,lowRms=15,camF=800,camX=0,near=1700)
FIELDS = {'trig':1,'teach':1,'state':1,'yaw':2,'dist':2,'offset':2,'forward':2,'turn':1,'move':1}
def config(changes):
    c=DEFAULT.copy()
    # Older profiles used 'manual' until the replacement archive was defined.
    if changes.get('teachMode')=='manual':changes={**changes,'teachMode':'archive'}
    for k,v in c.items():
        if k not in changes: continue
        a=changes[k]
        if type(v) is bool:
            if type(a) is not bool: raise ValueError(f'{k} 需要勾选状态')
        elif k in ('x','z','hz','centerF','centerL','heading','dia','dmin','dmax','rms','height','comp','lowRms','camF','camX','near'):
            a=float(a)
            if not math.isfinite(a) or abs(a)>1e7: raise ValueError(f'{k} 数值无效')
        elif type(v) is int:
            if isinstance(a,bool) or not str(a).lstrip('-').isdecimal(): raise ValueError(f'{k} 必须为整数')
            a=int(a)
        else: a=str(a).strip()
        c[k]=a
    for k,label in [('host','Modbus Server'),('src','AGV'),('ioIP','I/O 监听')]:
        try:ipaddress.IPv4Address(c[k])
        except ValueError:raise ValueError(label+' 的 IPv4 地址无效')
    for k,allowed in dict(base=[0,1],order=['ABCD','DCBA','CDAB','BADC'],source=['offline','live','test'],
            plcMode=['off','read','write'],teachMode=['off','archive']).items():
        if c[k] not in allowed: raise ValueError(f'{k} 枚举无效')
    for k,l,h in [('port',1,65535),('srcPort',1,65535),('unit',0,255),('ioPort',1,65535),('hz',.2,10),
            ('age',50,30000),('skew',0,5000),('poll',50,60000),('timeout',100,10000),('points',3,10000),
            ('x',.1,100000),('z',.1,100000),('rms',.01,1000),('near',1,100000),('lowRms',0,1000),('archiveDays',1,3650)]:
        if not l<=c[k]<=h: raise ValueError(f'{k} 范围 {l}～{h}')
    if not 0<c['dmin']<=c['dia']<=c['dmax']: raise ValueError('应满足 0 < 最小直径 ≤ 桶径 ≤ 最大直径')
    if c['zero'] and not (c['zero'].isdecimal() and 0<int(c['zero'])<10**14): raise ValueError('SRC 时基为 Unix 毫秒，可留空')
    names=c['lasers'].split(',')
    if not names or len(set(names))!=len(names) or not set(names)<={'laser1','laser2','laser3'}: raise ValueError('请选择有效雷达')
    used={}
    for k,w in FIELDS.items():
        for n in range(c[k],c[k]+w):
            if not 0<=n-c['base']<=65535: raise ValueError(f'{k} 寄存器地址越界')
            if k!='trig' and n in (4013,4015):raise ValueError(f'{n} 为保留地址，不允许写入，请调整 {k} 起址')
            if n in used and c['source']=='live' and c['plcMode']=='write':
                raise ValueError(f'{k} 和 {used[n]} 同占 {n}，现场字段含义冲突。可在离线模式验证该映射。')
            used[n]=k
    return c

def candidate(x,z,c,label='',**props):
    angle=math.atan2(x,z)
    return dict(id=label,x=x,z=z,a=round(abs(math.degrees(angle)),4),rad=angle,
                d='右偏' if x>0 else '左偏' if x<0 else '正前',
                eligible=abs(x)<=c['x'] and 0<z<=c['z'],**props)

def select(items):
    return min((p for p in items if p['eligible']),key=lambda p:(p['z'],abs(p['x']),p['id']),default=None)

def mock(scene,c):
    pts=[candidate(x,z,c,i,diameter=c['dia'],count=0,rms=0) for i,x,z in
         [('A',160,1600),('B',-100,2900),('C',-1000,1000)] if i in scene.upper()]
    return dict(items=pts,cloud=[],stamp=[],skew=0,devices=[],source='offline')

def decode(data,c,received):
    rows=[]
    for name in c['lasers'].split(','):
        matches=[a for a in data['lasers'] if a.get('device_info',{}).get('device_name')==name]
        if len(matches)!=1: raise ValueError(f'{name} 未收到或重复')
        rows.extend(matches)
    stamps=[]
    for row in rows:
        stamp=str(row['header']['data_nsec'])
        if not stamp.isdecimal(): raise ValueError('缺少采样时间')
        stamps.append(int(stamp))
    skew=(max(stamps)-min(stamps))/1e6
    if skew>c['skew']: raise ValueError('雷达时差过大 %.1f ms'%skew)
    clock=received
    if c['zero']:
        clock=int(c['zero'])+min(stamps)//1000000
        if int(c['zero'])+max(stamps)//1000000>received or received-clock>c['age']:
            raise ValueError('SRC 采样时间过期或时基不符')
    _,raw,_=normalize_scans({'data':{'lasers':rows}})
    cloud=build_fusion(raw,{},c['mirror'])
    if cloud['omissions']: raise ValueError('缺少有效的传感器安装外参')
    a=math.radians(c['heading'])
    def transform(pt):
        f,l=pt[0]*1000-c['centerF'],pt[1]*1000-c['centerL']
        return f*math.sin(a)-l*math.cos(a),f*math.cos(a)+l*math.sin(a)
    scans=[]; xy=[]; devices=[]
    for o in cloud['scans']:
        src=raw[o['source_index']]
        samples=tuple((q['index'],pt) for q,pt in zip(src['samples'],o['points'],strict=True))
        if not samples or not all(math.isfinite(v) for _,pt in samples for v in pt):
            raise ValueError(o['name']+' 无有效点')
        scans.append(Scan(o['name'],o['origin'],samples))
        devices.append(dict(name=o['name'],count=len(samples),install=src['install_info']))
        xy.extend([[round(u) for u in transform(pt)] for _,pt in samples[::max(1,len(samples)//750)]])
    filters=BucketFilters(min_points=c['points'],max_rms_m=c['rms']/1000,
          min_diameter_m=c['dmin']/1000,max_diameter_m=c['dmax']/1000)
    pts=[]
    for b in detect(scans,c['dia']/1000,filters):
        x,z=(round(t,9) for t in transform(b.center))
        if abs(x)<1e-8:x=0.
        pts.append(candidate(x,z,c,diameter=b.radius_m*2000,rms=b.rms_m*1000,count=b.count))
    pts.sort(key=lambda p:(not p['eligible'],p['z'],abs(p['x']),p['x']))
    for i,p in enumerate(pts):p['id']=chr(65+i) if i<26 else f'B{i+1}'
    return dict(items=pts,cloud=xy,stamp=[str(v) for v in stamps],skew=round(skew,3),clock=clock,devices=devices,source='live')

def manual(value, c):
    if value.get('none'):return {'none':True,'id':'无桶'}
    z=float(value['z']);a=float(value['a']);d=value['d']
    if not all(math.isfinite(v) for v in (z,a)) or abs(z)>1e6 or not 0<=a<=180 or d not in ['左偏','右偏','正前'] or (d=='正前' and a):
        raise ValueError('请核对前向距离和角度，正前对应 0°')
    rad=math.radians(-a if d=='左偏' else a)
    if abs(math.cos(rad))<1e-8:raise ValueError('90° 时无法由前向距离恢复横向坐标，请直接选择桶心')
    x=z*math.tan(rad)
    if abs(x)>1e8:raise ValueError('横向值超出双字可表示范围')
    p=candidate(x,z,c,'手填');p.update(rad=rad,a=a,d=d);return p
