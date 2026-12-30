import sys,unittest,tempfile,time,threading,socket
from pathlib import Path
from contextlib import ExitStack
from loopplc import LoopPLC
from loopsrc import LoopSRC,payload
import vision
from engine import Engine
from plc import pair,publish_plan
from history import export

def until(check,t=3):
    limit=time.monotonic()+t
    while time.monotonic()<limit:
        if check():return
        time.sleep(.015)
    raise AssertionError('timeout: '+str(check))

class System(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.folder=self.stack.enter_context(tempfile.TemporaryDirectory())
        self.boot()
    def boot(self):
        self.e=Engine(self.folder);self.e.start()
        self.stack.callback(lambda e=self.e:e.close() if not e.stop.is_set() else None)
    def conf(self,**cfg):
        self.e.action('config',dict(ver=self.e.ver,cfg=cfg))
    def live(self,start=0,delay=None,**cfg):
        self.p=self.stack.enter_context(LoopPLC({4503:start},delay_at=delay))
        self.r=self.stack.enter_context(LoopSRC())
        self.conf(port=self.p.port,srcPort=self.r.port,source='live',plcMode='write',poll=60,hz=10,**cfg)
        until(lambda:self.e.plc and self.e.fresh() and self.e.lastTrig==start)
    def test_center_gate(self):
        c=vision.DEFAULT
        for x,z,ok in [(200,3000,True),(-200,1800,True),(201,1800,False),(-201,1800,False),(0,0,False),(0,-1,False),(0,3001,False)]:
            self.assertEqual(vision.candidate(x,z,c)['eligible'],ok)
        for scene,want in [('abc','A'),('bc','B'),('c',None),('empty',None)]:
            self.assertEqual((vision.select(vision.mock(scene,c)['items']) or {}).get('id'),want)
        self.assertEqual(vision.candidate(-160,1600,c)['a'],5.7106)
        self.assertEqual(vision.candidate(0,2000,c)['a'],0)
        self.assertRaises(ValueError,vision.config,dict(host='256.1.1.1'))
        self.assertRaises(ValueError,vision.config,dict(source='live',plcMode='write',forward=4009))
        self.assertRaises(ValueError,vision.config,dict(forward=65535))
    def test_geometry(self):
        c=vision.config(dict(centerF=100,centerL=30))
        p=vision.decode(payload(),c,time.time()*1000)['items'][0]
        self.assertAlmostEqual(p['x'],190);self.assertAlmostEqual(p['z'],1500)
        data=payload();data['lasers'][0]['header']['data_nsec']=1
        self.assertRaises(ValueError,vision.decode,data,c,time.time()*1000)
    def test_legacy(self):
        self.live(height=300,comp=-10)
        self.p.regs[4503]=1
        until(lambda:self.p.regs.get(4003)==1)
        time.sleep(.25)
        self.assertEqual([a for a,v in self.p.writes],[4003,4012,4014,4004,4003])
        self.assertEqual(self.p.writes[3][1],[7956,15820,1626,0,1600,0,16000,0])
        self.assertEqual(self.p.regs[4012],65535)
        self.assertEqual(self.p.regs[4014],65535)
        self.p.regs[4503]=0;self.r.empty=True
        until(lambda:self.e.lastTrig==0 and not self.e.obs['items'])
        self.p.regs[4503]=1;until(lambda:self.p.regs[4003]==2)
        self.assertEqual(self.p.writes[-1],(4003,[2]))
        self.assertTrue(all(self.p.regs[k]==0 for k in [4004,4005,4006,4007,4008,4009,4010,4011,4012,4014]))
    def test_interrupt(self):
        self.live(delay=4012)
        self.p.regs[4503]=1
        self.assertTrue(self.p.entered.wait(2))
        t=time.monotonic();self.e.action('control')
        self.assertLess(time.monotonic()-t,.2)
        self.p.release.set()
        until(lambda:self.e.data['last'])
        self.assertEqual(self.p.writes,[(4003,[0]),(4012,[65535])])
        self.assertEqual(self.e.data['last']['label'],'部分写入')
        self.e.action('stop');self.e.action('draft',{'d':'左偏','a':5,'z':1700})
        self.e.action('send',{'ver':self.e.ver})
        until(lambda:self.p.regs[4003]==1)
        self.assertEqual(self.e.control,'stop')
        self.assertEqual(self.p.regs[4010],17000)
        self.assertEqual(self.p.regs[4012],1)
        self.assertEqual(self.p.regs[4006],1706)
    def test_timeout(self):
        self.live(delay=4012,timeout=160)
        self.p.regs[4503]=1
        until(lambda:self.e.data['last'])
        self.assertEqual(self.e.data['last']['label'],'接收未知')
        self.p.release.set()
        time.sleep(.2)
        self.assertEqual(len(self.p.writes),2)
    def test_start_high(self):
        self.live(start=1)
        until(lambda:self.e.data['high'])
        self.assertFalse(self.p.writes)
        self.e.action('highSkip');time.sleep(.15)
        self.assertFalse(self.p.writes)
        self.p.regs[4503]=0;until(lambda:self.e.lastTrig==0)
        self.p.regs[4503]=1;until(lambda:self.p.regs.get(4003)==1)
    def test_stale(self):
        self.live(age=250)
        self.r.freeze=True
        until(lambda:not self.e.fresh())
        self.p.regs[4503]=1;until(lambda:self.e.data['last'])
        self.assertEqual(self.p.regs[4003],2);self.assertEqual(self.p.regs[4010],0)
        self.r.freeze=False;until(lambda:self.e.fresh())
        time.sleep(.16);self.assertEqual(self.p.regs[4003],2)
    def test_teach(self):
        self.live()
        start=self.e.frame
        self.p.regs[4506]=1;until(lambda:self.p.regs[4506]==0)
        self.assertEqual([a for a,_ in self.p.writes],[4003,4012,4014,4004,4003,4506])
        self.assertEqual(self.p.writes[3][1],[7956,15820,1608,0,1600,0,16000,0])
        self.assertEqual(self.p.writes[-2:],[(4003,[1]),(4506,[0])])
        self.assertGreater(self.e.frame,start)
        self.assertEqual(len(list(Path(self.folder).glob('示教存档/*/*.png'))),1)
    def test_persist(self):
        self.e.action('control');self.e.action('control')
        self.e.action('draft',dict(pick='C',frame=self.e.frame))
        self.e.action('stop');self.e.close();self.boot()
        self.assertEqual(self.e.control,'stop')
        self.assertEqual(self.e.data['draft']['id'],'C')
        self.assertTrue(self.e.data['draft']['old'])
        self.e.action('return')
        self.assertIsNone(self.e.data['draft']);self.assertFalse(self.e.data['last'])
    def test_remap(self):
        self.e.action('trigger');until(lambda:self.e.data['last'])
        original=self.e.data['last']['ref']
        self.conf(host='192.0.2.44',order='ABCD',forward=5100)
        until(lambda:self.e.fresh())
        self.e.action('trigger');until(lambda:self.e.data['last']['ref']!=original)
        old=self.e.history.packets('4011')
        new=self.e.history.packets('5101')
        self.assertEqual(len(old),1);self.assertEqual(len(new),1)
        self.assertIn('127.0.0.1',export(old,'4011','all').decode())
        self.assertIn('192.0.2.44',export(new,'5101','all').decode())
        for b,vals in [(old,[16000,0]),(new,[0,16000])]:
            self.assertEqual(next(r['words'] for r in b[0]['rows'] if r['id']=='forward'),vals)
    def test_read_only(self):
        self.live()
        self.conf(plcMode='read')
        until(lambda:self.e.lastTrig==0 and self.e.fresh())
        self.p.regs[4503]=1;until(lambda:self.e.data['last'])
        self.assertFalse(self.p.writes)
        self.assertEqual(self.e.data['last']['label'],'未发出')

    def test_zero_angle_and_low(self):
        c=vision.config(dict(lowMode=True))
        for x,z,quality,status in [(0,1600,0,1),(10,1600,20,3),(0,2500,20,4)]:
            p=vision.candidate(x,z,c,'A',rms=quality)
            writes={k:v for g in publish_plan(c,p) for k,v,msg in g}
            self.assertEqual(writes['turn'],[0])
            self.assertEqual(writes['state'],[status])
            self.assertEqual(writes['move'],[0] if status!=1 else [65535])
    def test_live_remap(self):
        self.live()
        self.conf(trig=6701,teach=6702,turn=7001,move=7002,forward=5300,offset=5310,base=1,order='ABCD')
        until(lambda:self.e.lastTrig==0 and self.e.fresh())
        self.p.regs[6700]=1
        until(lambda:self.p.regs.get(4002)==1)
        self.assertEqual([self.p.regs[i] for i in [5299,5300,5309,5310]],[0,16000,0,1600])
        self.assertNotIn(4010,self.p.regs)
    def test_no_read_on_disconnect(self):
        self.e.action('plc');self.e.action('readNow')
        until(lambda:self.e.history.packets())
        p=self.e.history.packets()[0]
        self.assertIsNone(p['rows'][0]['words'])
        self.assertEqual(p['status'],'读取失败')
    def test_changed_station(self):
        self.live(delay=4012)
        self.p.regs[4503]=1
        self.assertTrue(self.p.entered.wait(2))
        other=self.stack.enter_context(LoopPLC())
        self.conf(port=other.port,forward=5001)
        self.p.release.set()
        until(lambda:self.e.data['last'] and self.e.lastTrig==0)
        self.assertEqual(len(self.p.writes),2)
        self.assertFalse(other.writes)
        self.assertEqual(self.e.data['last']['cfg']['port'],self.p.port)
    def test_tcp_trigger(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
        self.live(ioOn=True,ioPort=port)
        time.sleep(.45)
        with socket.create_connection(('127.0.0.1',port),1) as client:client.sendall(b'1')
        until(lambda:self.p.regs.get(4003)==1)
        self.assertEqual(self.e.history.packets(direction='写')[0]['source'],'外部 I/O')
