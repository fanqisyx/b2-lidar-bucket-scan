"""Independent transport lifecycle tests: only local loopback servers are used."""
import socket
import tempfile
import time
import unittest
from contextlib import ExitStack
from engine import Engine
from loopplc import LoopPLC
from loopsrc import LoopSRC
from test_system import until


class ChannelTests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.folder=self.stack.enter_context(tempfile.TemporaryDirectory())
        self.p=self.stack.enter_context(LoopPLC())
        self.r=self.stack.enter_context(LoopSRC(host='127.0.0.2'))
        self.boot()
        self.config(source='test',plcMode='write',port=self.p.port,src=self.r.host,
                    srcPort=self.r.port,hz=10,poll=60,timeout=500,teachMode='archive')

    def boot(self):
        self.e=Engine(self.folder)
        self.stack.callback(self.e.close)
        self.e.start()

    def config(self,**kw):
        self.e.action('config',dict(ver=self.e.ver,cfg=kw))

    def link(self,key,on):
        self.e.action('connection',dict(device=key,connect=on,ver=self.e.ver))

    def phase(self,key):
        return self.e.state()['channels'][key]['phase']

    def test_independent_sockets_and_manual_disconnect(self):
        time.sleep(.2)
        self.assertFalse(self.p.requests or self.r.queries)
        self.link('agv',True);until(lambda:self.e.frame>=3 and self.e.fresh())
        self.assertEqual(set(self.r.queries),{1009});self.assertFalse(self.p.requests)
        self.link('mb',True);until(lambda:self.e.plc)
        self.assertEqual(self.r.sessions,1)
        sockets=set(self.p._connections);self.assertTrue(sockets)
        self.link('agv',False);until(lambda:self.r.open_sessions==0)
        n=len(self.r.queries);p=len(self.p.requests)
        self.assertFalse(self.e.state()['items'])
        self.assertFalse(self.e.state()['cloud'])
        until(lambda:len(self.p.requests)>p+4)
        self.assertEqual(set(self.p._connections),sockets)
        self.assertEqual(len(self.r.queries),n)
        self.link('agv',True);until(lambda:self.e.fresh())
        self.link('mb',False);until(lambda:not self.p._connections)
        n=len(self.p.requests);f=self.e.frame
        until(lambda:self.e.frame>f+3)
        self.assertEqual(len(self.p.requests),n)
        self.assertEqual(self.r.sessions,2)
        self.assertRaises(ValueError,self.e.action,'readNow')
        self.assertEqual(self.phase('mb'),'paused')

    def test_mb_only_never_writes_even_with_high_and_send(self):
        self.link('mb',True);until(lambda:self.e.plc)
        self.p.regs.update({4503:1,4506:1})
        until(lambda:'4503 = 1' in self.e.state()['channels']['mb']['detail'])
        self.e.action('stop')
        self.e.action('send',dict(ver=self.e.ver,value=dict(z=1300,a=1,d='右偏')))
        until(lambda:self.e.data['last'])
        self.assertFalse(self.p.writes or self.r.queries)
        self.assertEqual({r[0] for r in self.p.requests},{3})
        self.assertFalse(self.e.data['high'] or self.e.data['teach'])
        self.assertEqual(self.e.control,'stop')
        self.assertEqual(self.e.data['last']['label'],'未发出')
        self.assertTrue(self.e.data['draft'])

    def test_test_mode_restarts_idle_and_other_config_isolated(self):
        self.link('agv',True);self.link('mb',True);until(lambda:self.e.plc and self.e.fresh())
        sockets=set(self.p._connections)
        self.config(hz=5)
        until(lambda:self.r.open_sessions==0)
        self.assertEqual(self.phase('agv'),'idle')
        self.assertEqual(set(self.p._connections),sockets)
        self.e.close();self.boot();time.sleep(.25)
        self.assertEqual(self.phase('mb'),'idle');self.assertFalse(self.p._connections)

    def test_auto_start_reconnect_and_pause(self):
        self.config(source='live');until(lambda:self.e.plc and self.e.fresh())
        self.e.close();self.boot();until(lambda:self.e.plc and self.e.fresh())
        self.e.active_src.close();self.e.link.close()
        until(lambda:self.e.fresh() and self.e.plc and self.r.sessions>=3)
        self.link('agv',False);until(lambda:self.r.open_sessions==0)
        self.p.regs[4503]=1;until(lambda:self.e.lastTrig==1)
        self.assertFalse(self.p.writes)
        self.link('mb',False);until(lambda:not self.p._connections)
        self.e.close();self.boot();time.sleep(.3)
        self.assertEqual(self.phase('agv'),'paused');self.assertEqual(self.phase('mb'),'paused')
        self.e.action('control');self.e.action('return')
        # Connection is online after the first read. Wait for both trigger reads to finish.
        until(lambda:self.e.plc and self.e.fresh() and self.e.lastTrig is not None)
        self.assertTrue(self.e.data['high'])
        self.assertFalse(self.p.writes)

    def test_network_loss_reconnects_but_no_reconnection_on_test_failure(self):
        with socket.socket() as blocker:
            blocker.bind(('127.0.0.1',0));bad=blocker.getsockname()[1]
            self.config(port=bad)
            self.link('mb',True);until(lambda:self.phase('mb')=='failed',4)
            self.assertFalse(self.e.channels['mb']['wanted'])
            self.assertTrue(self.e.plcError)
            self.assertFalse(self.r.queries)
            self.config(source='live')
            until(lambda:self.phase('mb')=='retry' and self.e.fresh(),4)
            self.assertTrue(self.e.channels['mb']['wanted'])
            self.link('mb',False)
            time.sleep(1.15)
            self.assertEqual(self.phase('mb'),'paused')
            self.assertTrue(self.e.fresh())

    def test_disconnect_during_write(self):
        self.p.delay_at=4012
        self.config(source='live',timeout=2600)
        until(lambda:self.e.plc and self.e.fresh())
        self.p.regs[4503]=1
        self.assertTrue(self.p.entered.wait(2))
        start=time.monotonic();self.link('mb',False)
        self.assertLess(time.monotonic()-start,.35)
        until(lambda:self.e.data['last'],1)
        self.assertEqual(self.e.data['last']['label'],'接收未知')
        self.p.release.set();until(lambda:not self.p._connections)
        self.assertEqual([n for n,_ in self.p.writes],[4003,4012])
        self.link('mb',True);until(lambda:self.e.plc and self.e.data['high'])
        self.assertEqual(len(self.p.writes),2)
        self.assertTrue(self.e.fresh())
