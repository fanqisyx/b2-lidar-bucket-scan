"""Exercise an unpacked build only against dynamic loopback ports."""
import sys,json,re,time,socket,subprocess,os,tempfile
from pathlib import Path
from http.client import HTTPConnection
from loopplc import LoopPLC
from loopsrc import LoopSRC

def until(fn,seconds=8):
    t=time.monotonic()+seconds
    while time.monotonic()<t:
        if fn():return
        time.sleep(.04)
    raise AssertionError('timeout '+str(fn))

def start(exe,folder):
    global child,port,key
    child=subprocess.Popen([str(exe),'--no-ui','--data',str(folder)],creationflags=subprocess.CREATE_NO_WINDOW)
    path=folder/'工作台地址.txt'
    until(lambda:path.is_file() and path.read_text('utf8').startswith('http://127.0.0.1:'))
    port=int(path.read_text('utf8').rsplit(':',1)[1])
    key=re.search(r'name="key" content="([^"]+)"',get('/').decode())[1]
def get(path,body=None):
    h=HTTPConnection('127.0.0.1',port,timeout=5)
    h.request('POST' if body else 'GET',path,json.dumps(body).encode() if body else None,
              {'X-B2':key} if body else {})
    resp=h.getresponse();data=resp.read();h.close()
    assert resp.status==200,(resp.status,data)
    return data
def post(a,d=None):return get('/command',dict(action=a,arg=d))
def state():return json.loads(get('/state'))
def command(exe,folder,cmd):
    subprocess.run([str(exe),cmd,'--data',str(folder)],timeout=6,check=True,creationflags=subprocess.CREATE_NO_WINDOW)
def close():
    if child.poll() is None:
        try:post('exit')
        except Exception:command(Path(child.args[0]),Path(child.args[3]),'--exit')
    assert child.wait(6)==0
def smoke(exe,folder,src,plc):
    start(exe,folder)
    try:
        assert state()['cfg']['source']=='offline'
        post('config',dict(ver=1,cfg=dict(source='live',srcPort=src.port,port=plc.port,plcMode='read',hz=10,poll=80)))
        until(lambda:state()['plc'] and state()['radar'])
        assert state()['items'][0]['a']==5.7106
        plc.regs[4503]=1;until(lambda:state()['last'])
        assert not plc.writes
        print('PASS   1009 dual-laser capture, circle fit, angle, read-only PLC')
        plc.regs[4503]=0
        post('config',dict(ver=2,cfg=dict(plcMode='write')))
        until(lambda:state()['plc'] and state()['radar'])
        plc.regs[4503]=1
        until(lambda:plc.regs.get(4003)==1)
        assert [plc.regs[n] for n in [4004,4005,4010,4011,4012]]==[7956,15820,16000,0,65535]
        assert plc.writes==[(4003,[0]),(4012,[65535]),(4014,[65535]),(4004,[7956,15820,1608,0,1600,0,16000,0]),(4003,[1])],plc.writes
        b=json.loads(get('/traffic?q=4011&dir='+('%E5%86%99')))[0]
        assert b['cfg']['port']==plc.port and b['cfg']['host']=='127.0.0.1'
        archive=json.loads(get('/sample?ref='+b['ref']))
        assert len(archive['raw']['lasers'])==2
        print('PASS   Modbus TCP status, directions, yaw, X, Z, center distance 4006 and write order, archived raw scans')
        n=len(plc.writes)
        command(exe,folder,'--no-ui')
        assert child.poll() is None
        command(exe,folder,'--stop')
        until(lambda:state()['control']=='stop')
        print('PASS   Single instance and independent stop command')
        post('draft',dict(d='右偏',z=1999,a=5))
        close();start(exe,folder)
        until(lambda:state()['plc'] and state()['radar'])
        assert state()['control']=='stop' and state()['draft']['z']==1999
        assert state()['high'] and len(plc.writes)==n
        post('highSkip');post('return')
        time.sleep(.3)
        assert len(plc.writes)==n
        print('PASS   Actual process restart, saved mode, draft, high at boot, no retransmission')
        plc.regs[4503]=0;time.sleep(.35)
        plc.delay_at=4012;plc.entered.clear();plc.release.clear()
        plc.regs[4503]=1
        assert plc.entered.wait(3)
        post('control');plc.release.set()
        until(lambda:state()['pending'] is None)
        assert len(plc.writes)==n+2
        print('PASS   Handover during delayed FC06, no subsequent measurement or valid status')
        plc.delay_at=None
        post('stop');post('send',dict(ver=3,value=dict(z=1450,d='左偏',a=2)))
        until(lambda:plc.regs[4010]==14500 and plc.regs[4003]==1)
        assert state()['control']=='stop' and plc.regs[4012]==1
        print('PASS   Manual one-shot while stopped, remained stopped')
    finally:
        plc.release.set();close()

if __name__=='__main__':
    with tempfile.TemporaryDirectory(dir=Path.cwd()/'验证') as work,LoopPLC() as plc,LoopSRC() as src:
        smoke(Path(sys.argv[1]).resolve(),Path(work),src,plc)
    print('PACKAGE PASS')
