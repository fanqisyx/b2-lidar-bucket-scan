"""One immutable, verified teach record per request, independent of database retention."""
from pathlib import Path
from io import BytesIO
from functools import lru_cache
from datetime import datetime
import json
import math
import os
import re
import zipfile
import hashlib

from PIL import Image,ImageDraw,ImageFont
from history import dumps
from plc import now,measurement

FILES=('原始激光点云.json','桶位识别.png','测量结果.json')
STATUS={1:'定位成功',2:'无合格桶心',3:'近距离低置信',4:'远距离低置信'}

@lru_cache(maxsize=18)
def font(size,bold=False):
    root=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
    for name in (('msyhbd.ttc' if bold else 'msyh.ttc'),'simhei.ttf','simsun.ttc','Deng.ttf'):
        try:return ImageFont.truetype(str(root/name),size)
        except OSError:pass
    return ImageFont.load_default(size=size)

def render(data):
    """Technical top view. Cloud display may be subsampled, raw JSON is complete."""
    obs=data['observation'];cfg=data['configuration'];m=data['measurement']
    code=m['status'];p=data['selected'];valid=code!=2
    image=Image.new('RGB',(1440,900),'#edf3f5');g=ImageDraw.Draw(image)
    navy='#122f42';muted='#476376';green='#006f65';white='#ffffff'
    def label(x,y,t,size=21,col=navy,bold=False,anchor='lm'):
        g.text((x,y),str(t),font=font(size,bold),fill=col,anchor=anchor)
    label(45,55,'B2   /   示教器桶位识别记录',32,navy,True)
    label(1390,55,data['captured']+'    ·    '+data['request'],20,muted,False,'rm')
    g.rounded_rectangle((36,110,826,842),20,'#102b3e')
    g.rounded_rectangle((850,110,1404,842),20,white)
    label(66,150,'车体俯视图    /    mm',24,white,True)
    label(790,150,'车头向上    ·    右侧为正',19,'#bed2de',False,'rm')
    cx=455;cy=742
    scale=min(490/max(3000,cfg['z']),294/max(1300,cfg['x']))
    def toscreen(x,z):return cx+x*scale,cy-z*scale
    for j in range(-6,7):
        u=cx+j*500*scale
        if 116<u<785:g.line((u,198,u,765),fill='#244558')
    for j in range(8):
        z=j*500;v=cy-scale*z
        if v<196:continue
        g.line((116,v,786,v),fill='#315269')
        label(103,v,z,16,'#bad0dd',False,'rm')
    left,top=toscreen(-cfg['x'],cfg['z']);right,_=toscreen(cfg['x'],0)
    g.rectangle((left,top,right,cy),outline='#4ddcc8',width=3)
    g.line((cx,194,cx,cy),fill='#8eaebd',width=1)
    g.polygon([(cx,181),(cx-7,196),(cx+7,196)],fill='#b9d8db')
    if valid:g.line((cx,cy,*toscreen(p['x'],p['z'])),fill='#5dd8bd',width=3)
    for item in obs['items']:
        u,v=toscreen(item['x'],item['z'])
        if not (135<=u<=774 and 197<=v<=750):continue
        color='#67f1ca' if valid and item['id']==p['id'] else '#8aabba'
        r=min(160,item.get('diameter',cfg['dia'])*scale/2)
        g.ellipse((u-r,v-r,u+r,v+r),outline=color,width=3)
        g.ellipse((u-5,v-5,u+5,v+5),fill=color)
        label(u+12,v-14,item['id'],20,color,True)
    for x,z in obs['cloud']:
        u,v=toscreen(x,z)
        if 117<=u<=784 and 196<=v<=761:g.ellipse((u-2,v-2,u+2,v+2),fill='#ffd66d')
    g.ellipse((cx-6,cy-6,cx+6,cy+6),fill=white)
    label(cx+15,cy+14,'旋转中心 O',16,'#d3e6ef')
    label(64,802,'黄色为扫描点    ·    绿色框为桶心范围    ·    圆为拟合轮廓',18,'#d4e7ed')
    color=green if code==1 else '#a64f08'
    label(885,159,f"{cfg['state']}   /   状态 {code}    {STATUS[code]}",27,color,True)
    label(885,211,'选定目标   '+(p['id'] if valid else '—')+f"      识别到 {len(obs['items'])} 个候选桶心",20,muted)
    g.line((884,244,1374,244),fill='#d7e4e9',width=2)
    items=[('前向 Z',f"{m['z_mm']:,.1f} mm"),('横向 X',f"{m['x_mm']:+,.1f} mm"),
           ('水平角',f"{math.degrees(m['yaw_rad']):+.3f}°"),('补偿后中心距离',f"{m['center_mm']:,.2f} mm"),
           ('高度差 Y / 补偿',f"{cfg['height']:g} / {cfg['comp']:+g} mm"),
           ('拟合 RMS',f"{m['rms_mm']:.3f} mm" if m['rms_mm'] is not None else '—'),
           ('旧相机水平距离',f"{m['reference_mm']:.1f} mm" if valid else '—')]
    for i,(name,value) in enumerate(items):
        y=292+i*59
        label(884,y,name,20,muted)
        label(1370,y,value if valid or i==4 else '—',25,green if i in (0,3) else navy,True,'rm')
    g.line((884,689,1374,689),fill='#d7e4e9',width=2)
    label(884,727,f"AGV   {cfg['src']}:{cfg['srcPort']}    /    第 {obs['frame']} 帧",19,muted)
    label(884,768,f"Modbus   {cfg['host']}:{cfg['port']}    /    站 {cfg['unit']}",19,muted)
    label(884,807,f"触发 {cfg['teach']}    ·    回传 {data['publication']['status']}",18,muted)
    label(40,872,'离线模拟样例，未采集实物' if cfg['source']=='offline' else '激光点云投影与拟合结果，非相机原图',17,muted)
    label(1400,872,f"V{data['version']}   /   {cfg['order']}",17,muted,False,'rm')
    buf=BytesIO();image.save(buf,format='PNG',compress_level=3)
    return buf.getvalue()

def folder_for(root,request):
    if not re.fullmatch(r'[0-9]{10}-[0-9A-F]{7}',request):raise ValueError('示教单号不合法')
    return Path(root)/'示教存档'/request

def read_verified(root,request,expected=None):
    folder=folder_for(root,request)
    parts=[(folder/name).read_bytes() for name in FILES]
    if not expected or len(expected)!=3:raise ValueError('缺少示教存档完整性凭证')
    if [hashlib.sha256(p).hexdigest() for p in parts]!=expected:raise ValueError('示教存档有缺失或变更')
    return parts

def save(root,b,obs,raw,chosen):
    if not obs:raise ValueError('触发后未取得有效新帧，不能存档')
    c=b['cfg'];request=b['ref']
    if c['source']=='offline':
        raw=dict(simulated=True,scene=obs['items'],notice='离线模拟，未连接设备')
    elif not isinstance(raw,dict) or not raw.get('lasers') or not obs.get('stamp'):
        raise ValueError('原始激光数据不完整')
    data={'schema':'B2-1.0.3','request':request,'version':b['ver'],'captured':obs['received'],
          'configuration':c,'observation':obs,'selected':chosen,'measurement':measurement(c,chosen),
          'publication':{k:b[k] for k in ('ts','status','info','summary','rows')}}
    parts=[dumps(raw).encode('utf8'),render(data),json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2).encode('utf8')]
    folder=folder_for(root,request)
    folder.parent.mkdir(exist_ok=True)
    work=folder.with_name('.'+folder.name+'.partial')
    work.mkdir()
    digests=[]
    for name,body in zip(FILES,parts):
        target=work/name
        with target.open('xb') as f:
            f.write(body);f.flush();os.fsync(f.fileno())
        if target.read_bytes()!=body:raise OSError(name+' 回读不一致')
        digests.append(hashlib.sha256(body).hexdigest())
    with Image.open(work/FILES[1]) as img:img.verify()
    if json.loads(parts[2])['request']!=request:raise ValueError('归档单号不匹配')
    work.rename(folder)
    return {'request':request,'digests':digests,'path':str(folder),'saved':now()}

def zipped(root,request):
    result=BytesIO()
    with zipfile.ZipFile(result,'w',zipfile.ZIP_DEFLATED) as out:
        for name in FILES:out.write(folder_for(root,request)/name,name)
    return result.getvalue()
