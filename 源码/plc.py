"""Modbus TCP. Only this module issues requests. One serialized writer per engine."""
import socket
import math
import struct
import time
from datetime import datetime
from vision import FIELDS

NAMES=dict(trig='定位触发',teach='示教器触发 / 完成',state='检测状态',yaw='水平偏角',
           dist='补偿后中心距离',offset='横向 X',forward='前向 Z',turn='旋转方向',move='移动方向')
def now():
    return datetime.now().isoformat(' ',timespec='milliseconds')

def pair(value,order,kind='i'):
    raw=struct.pack('>'+kind,value)
    return list(struct.unpack('>HH',bytes(raw[ord(i)-65] for i in order)))

def measurement(c,p):
    """Canonical values shared by the PLC, diagnostics and the teach archive."""
    if not p or p.get('none'):
        return dict(status=2,x_mm=0.,y_mm=0.,z_mm=0.,yaw_rad=0.,center_mm=0.,
                    signed_mm=0.,distance_word=0,turn=0,move=0,reference_mm=None,rms_mm=None)
    x,z,y,rad=p['x'],p['z'],c['height'],p['rad']
    signed=math.hypot(x,y,z)+c['comp']
    center=round(abs(signed))
    # The camera's former origin is (+camX, +camF) in vehicle coordinates.
    reference=math.hypot(x-c['camX'],z-c['camF'])
    rms=p.get('rms')
    code=1
    if c['lowMode'] and rms is not None and rms>c['lowRms']:
        code=3 if reference<c['near'] else 4
    turn=(-1 if rad>0 else 1) if code==1 and any(pair(abs(rad),c['order'],'f')) else 0
    move=(-1 if signed>0 else 1) if code==1 and center else 0
    return dict(status=code,x_mm=x,y_mm=y,z_mm=z,yaw_rad=rad,center_mm=abs(signed),
                signed_mm=signed,distance_word=center,turn=turn,move=move,
                reference_mm=reference,rms_mm=rms)

def publish_plan(c,p):
    m=measurement(c,p)
    code,turn,move=m['status'],m['turn'],m['move']
    x,y,z=m['x_mm'],m['y_mm'],m['z_mm']
    rad=abs(m['yaw_rad'])
    groups=[[('state',[0],'开始发布，结果暂不可用')],
            [('turn',[turn&65535],f'{turn:+d} · '+{-1:'顺时针',1:'逆时针',0:'无旋转任务'}[turn])],
            [('move',[move&65535],f'{move:+d} · '+{-1:'朝桶',1:'反向',0:'无移动任务'}[move])]]
    if code==2:
        data=[(k,[0,0],'无有效结果，本次清零') for k in ('yaw','dist','offset','forward')]
    else:
        distance=(f"中心 {m['center_mm']:.3f} mm → DINT {m['distance_word']} · "
                  f"|√(X²+Y²+Z²) {c['comp']:+g}|，Y={y:g} mm")
        data=[('yaw',pair(rad,c['order'],'f'),f'{rad:.7f} rad · {p["d"]} {p["a"]:.2f}°'),
              ('dist',pair(m['distance_word'],c['order']),distance)]
        for key,val in (('offset',x),('forward',z)):
            data.append((key,pair(round(abs(val)*10),c['order']),f'{val:+.2f} mm · 绝对值 × 10'))
    starts=[c[k] for k,_,_ in data]
    if starts==[c['state']+i for i in (1,3,5,7)]:
        groups.append(data)
    else:
        groups.extend([item] for item in data)
    label={1:'定位有效',2:'采集或识别失败',3:'近距离低置信',4:'远距离低置信'}[code]
    if code in (3,4):label+=f" · RMS {m['rms_mm']:.3f} mm · 相机基准水平距离 {m['reference_mm']:.2f} mm"
    groups.append([('state',[code],label)])
    return groups

def recvall(sock,n):
    buf=bytearray()
    while len(buf)<n:
        chunk=sock.recv(n-len(buf))
        if not chunk:raise ConnectionError('连接提前关闭')
        buf.extend(chunk)
    return bytes(buf)

class Link:
    def __init__(self,lock,checkpoint):
        self.lock=lock
        self.checkpoint=checkpoint
        self.sock=None
        self.key=None
        self.tx=0

    def close(self):
        with self.lock:
            sock,self.sock=self.sock,None
            if sock is None:return
            try:sock.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            try:sock.close()
            except OSError:pass

    def exchange(self,batch,group,guard,reading=False,sim=0,skip=''):
        c=batch['cfg']; offline=c['source']=='offline'
        n=c[group[0][0]]-c['base']
        count=sum(FIELDS[k] for k,_,_ in group)
        fc=3 if reading else 6 if count==1 else 16
        rows=[dict(id=k,n=c[k],w=FIELDS[k],words=words,msg=msg,dir='读' if reading else '写',
                   when=now(),result='未发出',fc=f'{fc:02}',num=None) for k,words,msg in group]
        batch['rows'].extend(rows)
        def result(text):
            for r in rows:r['result']=text
        if skip:
            batch['info']=skip
            return False
        if c['source']=='test' and not reading:
            batch['info']='单独测试仅读寄存器，未发送写请求'
            return False
        if c['source']=='live' and (c['plcMode']=='off' or (not reading and c['plcMode']!='write')):
            batch['info']='PLC 通道已关闭' if c['plcMode']=='off' else 'PLC 当前只读，拟写值未发送'
            return False
        sent=False
        try:
            if not guard():
                batch['info']='已撤销、观测过期或请求已失效'
                return False
            self.tx=self.tx%65535+1
            if not reading:
                vals=[v for _,words,_ in group for v in words]
                assert len(vals)==count
            pdu=struct.pack('>BHH',fc,n,count if fc!=6 else vals[0])
            if fc==16:pdu+=struct.pack('>B'+'H'*count,count*2,*vals)
            packet=struct.pack('>HHHB',self.tx,0,len(pdu)+1,c['unit'])+pdu
            key=c['host'],c['port'],c['timeout'],c['unit'],c['source']
            with self.lock:
                if not guard():
                    result('未发出');batch['info']='通信已撤销'
                    return False
                if key!=self.key or offline:
                    self.close();self.key=key
                sock=self.sock
                connect=not offline and sock is None
                if connect:
                    sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
                    sock.settimeout(c['timeout']/1000)
                    sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                    self.sock=sock
            # Disconnect can interrupt an in-flight connect/recv. Keep the socket local to this transaction.
            if connect:sock.connect(key[:2])
            for row in rows:row.update(num=self.tx,when=now())
            result('等待读取' if reading else '等待应答')
            if not reading:self.checkpoint(batch)
            # The authority check and submission share one critical section. Never hold it for a reply.
            with self.lock:
                if not guard():
                    result('未发出');batch['info']='本段发送前已撤销或过期'
                    return False
                sent=True
                if not offline:sock.sendall(packet)
            if not offline:
                tid,proto,length,unit=struct.unpack('>HHHB',recvall(sock,7))
                if (tid,proto,unit)!=(self.tx,0,c['unit']) or not 2<=length<=254:
                    raise ValueError('事务号、协议、站号或长度不匹配')
                reply=recvall(sock,length-1)
                if reply[0]==fc|128 and len(reply)==2:
                    result('PLC 异常应答');batch['info']=f'异常码 0x{reply[1]:02X}'
                    return False
                if reading:
                    if reply[:2]!=bytes((3,count*2)) or len(reply)!=2+count*2:raise ValueError('读应答错误')
                    sim=struct.unpack('>H',reply[2:])[0]
                elif reply!=pdu[:5]:raise ValueError('写应答未匹配原报文')
            if reading:
                rows[0].update(words=[sim],msg=('请求有效' if sim==1 else '等候触发' if sim==0 else '非触发码')+f' · {sim}')
            result('已读到' if reading else '写应答')
            return True
        except (OSError,ValueError,struct.error) as exc:
            result('未读到' if reading else '接收未知' if sent else '未发出')
            batch['info']=str(exc)
            self.close()
            return False
        finally:
            for r in rows:r['done']=now()
