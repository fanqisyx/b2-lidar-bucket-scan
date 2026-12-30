"""Verify the unpacked EXE, real TCP frames and archives from outside the application."""
import io
import json
import math
import shutil
import struct
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from PIL import Image

import package_smoke as app
from loopplc import LoopPLC
from loopsrc import LoopSRC

FILES={'原始激光点云.json','桶位识别.png','测量结果.json'}
NORMAL=[(4003,[0]),(4012,[65535]),(4014,[65535]),(4004,[7956,15820,1608,0,1600,0,16000,0]),(4003,[1])]
NG=[(4003,[0]),(4012,[0]),(4014,[0]),(4004,[0]*8),(4003,[2])]
ACK=(4506,[0])
EVIDENCE=Path(__file__).resolve().parents[2]/'验证'/'1.0.3'

class Witness(LoopPLC):
    def __init__(self,root):
        super().__init__({4503:0,4506:0,4013:1313,4015:1515})
        self.root=root
        self.reject=0
        self.drop=False
        self.attempts=[]
        self.addr=4506

    def _handle_request(self,pdu):
        if pdu==struct.pack('>BHH',6,self.addr,0):
            files=sorted(self.root.glob('示教存档/*/测量结果.json'),key=lambda x:x.stat().st_mtime_ns)
            complete=[p for p in files if not p.parent.name.startswith('.')]
            folder=complete[-1].parent if complete else None
            names=sorted(f.name for f in folder.iterdir()) if folder else []
            entry=dict(reg=self.addr,after_write=len(self.writes),complete=len(complete),
                       files=names,request=folder.name if folder else None)
            self.attempts.append(entry)
            if self.reject:
                self.reject-=1
                self._record_request(6,self.addr,1)
                entry['response']='exception 04'
                return self._exception(6,4)
            if self.drop:
                self.drop=False
                super()._handle_request(pdu)
                entry['response']='applied, response lost'
                return None
            entry['response']='ack'
        return super()._handle_request(pdu)


def validate_archive(folder,status,preframe,name):
    assert {p.name for p in folder.iterdir()}==FILES
    raw=json.loads((folder/'原始激光点云.json').read_bytes())
    data=json.loads((folder/'测量结果.json').read_bytes())
    with Image.open(folder/'桶位识别.png') as im:
        assert im.format=='PNG' and im.size==(1440,900)
        im.verify()
    m=data['measurement']
    assert data['request']==folder.name and m['status']==status
    assert data['observation']['frame']>preframe
    assert len(raw['lasers'])==2 and all(l['beams'] for l in raw['lasers'])
    assert data['observation']['stamp']==[l['header']['data_nsec'] for l in raw['lasers']]
    assert data['publication']['status']=='写应答'
    assert data['publication']['rows'][-1]['words']==[status]
    if status==1:
        assert abs(m['center_mm']-math.hypot(160,1600))<1e-6 and m['distance_word']==1608
    if status==2:
        assert all(m[k]==0 for k in ('turn','move','center_mm','x_mm','z_mm','yaw_rad'))
    bundle=app.get('/archive?ref='+folder.name)
    with zipfile.ZipFile(io.BytesIO(bundle)) as z:
        assert set(z.namelist())==FILES and z.testzip() is None
        for f in FILES:assert z.read(f)==(folder/f).read_bytes()
    shutil.copytree(folder,EVIDENCE/name,dirs_exist_ok=True)
    print('PASS',name,folder.name,'frame',preframe,'->',data['observation']['frame'],'status',status,'3 verified files and export')

def run(exe,folder,src,p):
    app.start(exe,folder)
    def change(**cfg):
        app.post('config',dict(ver=app.state()['ver'],cfg=cfg))
        app.until(lambda:app.state()['plc'] and app.state()['radar'])
        time.sleep(.18)
    def normal(expected):
        n=len(p.writes)
        p.regs[4503]=1
        app.until(lambda:len(p.writes)>=n+len(expected))
        time.sleep(.27)
        assert p.writes[n:]==expected,p.writes[n:]
        assert p.regs[4503]==1
        p.regs[4503]=7
        time.sleep(.25)
    def teach():
        n=len(p.writes)
        before=app.state()['frame']
        p.regs[p.addr]=1
        app.until(lambda:p.regs[p.addr]==0 and app.state()['teach'] is None)
        return p.writes[n:],before,folder/'示教存档'/p.attempts[-1]['request']
    try:
        change(source='live',src=src.host,srcPort=src.port,host=p.host,port=p.port,plcMode='write',hz=10,poll=60)
        normal(NORMAL)
        req=[r for r in p.requests if r[0]!=3]
        assert req==[(6,4003,1),(6,4012,1),(6,4014,1),(16,4004,8),(6,4003,1)],req
        logs=json.loads(app.get('/traffic?q=4007'))[0]
        d=next(r for r in logs['rows'] if r['id']=='dist')
        assert d['words']==[1608,0] and '1607.980' in d['msg'],d
        assert len({r['num'] for r in logs['rows'] if r['id'] in ('yaw','dist','offset','forward')})==1
        assert logs['cfg']['src']==src.host and logs['cfg']['host']==p.host
        (EVIDENCE/'4503通信记录.json').write_text(json.dumps(logs,ensure_ascii=False,indent=2),'utf8')
        print('PASS 4503 held at 1, FC06 x 3, FC16 x 8 words, FC06 x 1, raw',NORMAL)
        normal(NORMAL)
        print('PASS 4503 non-1 (7) -> 1, one further result, no software reset')

        # Force a real filesystem error in this disposable test profile only.
        block=folder/'示教存档'
        block.write_text('test blocker')
        n=len(p.writes)
        p.regs[4506]=1
        app.until(lambda:(app.state()['teach'] or {}).get('phase')=='failed')
        time.sleep(.4)
        assert p.regs[4506]==1 and not p.attempts and p.writes[n:]==NORMAL
        p.regs[4506]=0
        app.until(lambda:app.state()['teach'] is None)
        block.unlink()
        print('PASS archive path unavailable, result published once, zero ACK attempts, external reset')

        p.reject=1
        writes,before,path=teach()
        assert writes==NORMAL+[ACK] and len(p.attempts)==2
        assert [a['complete'] for a in p.attempts]==[1,1]
        assert [a['request'] for a in p.attempts]==[path.name,path.name]
        assert p.attempts[0]['after_write']==p.attempts[1]['after_write']
        validate_archive(path,1,before,'示教成功样例')
        print('PASS first ACK refused, only ACK retried, one publication and one archive')

        src.empty=True
        writes,before,path=teach()
        assert writes==NG+[ACK],writes
        validate_archive(path,2,before,'示教无桶样例')
        src.empty=False
        p.drop=True
        writes,before,path=teach()
        assert writes==NORMAL+[ACK] and len(p.attempts)==4
        print('PASS write applied but response dropped, next read 0, no replay')

        src.noise=.005
        change(lowRms=1)
        for status in (3,4):
            if status==4:change(near=700)
            writes,before,path=teach()
            assert [k for k,v in writes]==[4003,4012,4014,4004,4003,4506]
            assert writes[1:3]==[(4012,[0]),(4014,[0])] and writes[4]==(4003,[status])
            assert all(writes[3][1][i]>0 for i in (0,2,4,6))
            validate_archive(path,status,before,'示教低置信'+str(status))
        src.noise=0
        change(height=300,comp=-10,dist=5200,trig=5603,teach=5606)
        p.addr=5606
        expected=[(4003,[0]),(4012,[65535]),(4014,[65535]),(4004,[7956,15820]),(5200,[1626,0]),
                  (4008,[1600,0]),(4010,[16000,0]),(4003,[1])]
        writes,_,_=teach()
        assert writes==expected+[(5606,[0])],writes
        assert (16,5200,2) in p.requests and p.regs[4506]==0
        print('PASS remapped 5606, 4 separate FC16 pairs, Y=300, comp=-10, center=1626, Z=16000')

        p.reject=1
        n=len(p.writes)
        p.regs[5606]=1
        app.until(lambda:bool((app.state()['teach'] or {}).get('error')))
        app.post('stop')
        time.sleep(2.3)
        assert p.writes[n:]==expected and p.regs[5606]==1
        task=app.state()['teach']
        assert task['ready'] and task['held']
        app.post('teachAck')
        app.until(lambda:p.regs[5606]==0 and app.state()['teach'] is None)
        assert p.writes[n:]==expected+[(5606,[0])] and app.state()['control']=='stop'
        print('PASS stop suspends automatic retry, explicit ACK only, remains stopped')
        assert p.regs[4013]==1313 and p.regs[4015]==1515
        assert not any(a<=b<a+len(v) for a,v in p.writes for b in (4013,4015,4503,5603))
        assert all(set(a['files'])==FILES for a in p.attempts)
        assert set(src.queries)=={1009}
        print('PASS reserved registers and 4503 untouched, all ACKs preceded by 3 files')
    finally:
        app.close()
        evidence={'src':[src.host,src.port],'plc':[p.host,p.port],'writes':p.writes,'requests':p.requests,'ack':p.attempts}
        (EVIDENCE/'模拟服务器收报明细.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),'utf8')

if __name__=='__main__':
    with tempfile.TemporaryDirectory(dir=EVIDENCE) as profile,LoopSRC(host='127.0.0.2') as src,Witness(Path(profile)) as p:
        run(Path(sys.argv[1]).resolve(),Path(profile),src,p)
    print('EXE PROTOCOL PASS')
