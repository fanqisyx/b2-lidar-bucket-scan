"""TM265 compatibility checks, no real devices."""
import math
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path

from engine import Engine
from loopplc import LoopPLC
from loopsrc import LoopSRC
from plc import measurement, publish_plan
from test_system import until
from vision import config, candidate


class Protocol(unittest.TestCase):
    def test_signed_compensation_and_angle(self):
        c=config(dict(height=-120,comp=-2000))
        p=candidate(-160,1600,c)
        m=measurement(c,p)
        self.assertEqual((m['move'],m['turn'],m['distance_word']),(1,1,388))
        self.assertAlmostEqual(m['center_mm'],2000-math.sqrt(160**2+120**2+1600**2))
        words={k:v for g in publish_plan(c,p) for k,v,msg in g}
        self.assertEqual(words['dist'],[388,0])
        self.assertEqual(words['offset'],[1600,0])
        self.assertEqual(words['forward'],[16000,0])
        self.assertEqual(words['yaw'],[7956,15820])

    def test_zero_and_rounding(self):
        for comp,want in ((-1600,0),(-1600.4,0),(-1600.6,1),(0,-1)):
            c=config(dict(comp=comp))
            m=measurement(c,candidate(0,1600,c))
            self.assertEqual((m['move'],m['turn']),(want,0))

    def test_low_confidence_reference_and_boundaries(self):
        c=config(dict(height=4000,comp=750,camX=120))
        for z,rms,want in [(2499.9,15.001,3),(2500,15.001,4),(2500,15,1)]:
            p=candidate(120,z,c,rms=rms)
            m=measurement(c,p)
            self.assertEqual(m['status'],want)
            self.assertAlmostEqual(m['reference_mm'],z-800)
            self.assertGreater(m['distance_word'],4500)
            self.assertEqual(m['turn'],-1 if want==1 else 0)
            self.assertEqual(m['move'],-1 if want==1 else 0)

    def test_reserved_words_and_overlaps(self):
        for kw in [dict(teach=4015),dict(dist=4012),dict(forward=4014),dict(move=4013),dict(teach=4007)]:
            with self.assertRaises(ValueError):config(dict(source='live',plcMode='write',**kw))

    def test_old_config_and_noncontiguous_addresses(self):
        c=config(dict(teachMode='manual',distMode='omit',emptyCode=0,clockwise=1,dist=5200))
        self.assertEqual(c['teachMode'],'archive')
        groups=publish_plan(c,None)
        self.assertEqual([c[g[0][0]] for g in groups],[4003,4012,4014,4004,5200,4008,4010,4003])
        self.assertEqual(groups[-1][0][1],[2])

class Pendant(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.p=stack.enter_context(LoopPLC())
        self.r=stack.enter_context(LoopSRC(host='127.0.0.2'))
        self.e=Engine(self.root)
        self.e.start()
        stack.callback(self.e.close)

    def connect(self,**options):
        c=dict(source='live',plcMode='write',src=self.r.host,srcPort=self.r.port,port=self.p.port,poll=60,hz=10)
        self.e.action('config',dict(ver=self.e.ver,cfg={**c,**options}))
        until(lambda:self.e.plc and self.e.fresh() and self.e.lastTrig is not None)

    def test_startup_teach_and_normal_high(self):
        self.p.regs.update({4503:1,4506:1})
        self.connect()
        until(lambda:self.p.regs[4506]==0)
        self.assertTrue(self.e.data['high'])
        self.assertEqual([k for k,_ in self.p.writes],[4003,4012,4014,4004,4003,4506])
        self.assertEqual(self.p.regs[4503],1)

    def test_independent_simultaneous_requests(self):
        self.connect()
        self.p.regs.update({4503:1,4506:1})
        until(lambda:self.p.regs[4506]==0)
        time.sleep(.19)
        self.assertEqual([k for k,_ in self.p.writes],[4003,4012,4014,4004,4003]*2+[4506])
        self.assertEqual(len(list(self.root.glob('示教存档/*/*.png'))),1)

    def test_pause_during_acquisition(self):
        self.connect()
        self.r.freeze=True
        time.sleep(.25)
        self.p.regs[4506]=1
        until(lambda:(self.e.data['teach'] or {}).get('phase')=='acquiring')
        self.e.action('stop')
        self.r.freeze=False
        time.sleep(.4)
        self.assertEqual(self.p.writes,[])
        self.assertEqual(self.p.regs[4506],1)
        self.assertEqual(self.e.data['teach']['phase'],'interrupted')

    def test_explicit_teach_does_not_restore_auto(self):
        self.connect()
        self.e.action('control')
        self.p.regs[4506]=1
        until(lambda:(self.e.data['teach'] or {}).get('phase')=='held')
        self.assertFalse(self.p.writes)
        request=self.e.data['teach']['ref']
        self.e.action('teachTake')
        until(lambda:self.p.regs[4506]==0)
        self.assertEqual(self.e.control,'hand')
        packet=self.e.history.request_packet(request)
        self.assertEqual([(r['id'],r['words']) for r in packet['rows'] if r['dir']=='读'],
                         [('trig',[0]),('teach',[1]),('teach',[1])])
        self.assertEqual(self.p.regs[4003],1)

    def test_read_only_teach(self):
        self.connect(plcMode='read')
        self.p.regs[4506]=1
        until(lambda:self.e.lastTeach==1)
        time.sleep(.23)
        self.assertFalse(self.p.writes)
        self.assertFalse(self.e.data['teach'])

    def test_frozen_sample_no_ack(self):
        self.connect()
        self.r.freeze=True
        time.sleep(.4)
        self.p.regs[4506]=1
        until(lambda:(self.e.data['teach'] or {}).get('phase')=='failed',4)
        self.assertEqual(self.p.regs[4003],2)
        self.assertEqual(self.p.regs[4506],1)
        self.assertFalse(list(self.root.glob('示教存档/*/*.png')))
        with self.assertRaises(ValueError):self.e.action('teachAck')
        self.r.freeze=False
        time.sleep(.3)
        self.assertEqual(len(self.p.writes),5)

    def test_aborted_ack_for_damaged_archive(self):
        self.connect()
        original=self.p._handle_request
        def deny(pdu):
            if pdu==b'\x06\x11\x9a\x00\x00':return self.p._exception(6,4)
            return original(pdu)
        self.p._handle_request=deny
        self.p.regs[4506]=1
        until(lambda:bool((self.e.data['teach'] or {}).get('error')))
        self.e.action('stop')
        t=self.e.data['teach']
        self.assertTrue(t['ready'])
        (Path(t['archive']['path'])/'桶位识别.png').write_bytes(b'incomplete')
        self.p._handle_request=original
        self.e.action('teachAck')
        until(lambda:t['phase']=='failed')
        self.assertFalse(t['ready'])
        self.assertEqual(self.p.regs[4506],1)
        self.assertEqual(len(self.p.writes),5)

    def test_one_missing_input_does_not_mask_other(self):
        self.connect()
        original=self.p._handle_request
        blocked=4503
        def reject_one(pdu):
            if pdu[0]==3 and int.from_bytes(pdu[1:3],'big')==blocked:return self.p._exception(3,2)
            return original(pdu)
        self.p._handle_request=reject_one
        self.p.regs[4506]=1
        until(lambda:self.p.regs[4506]==0)
        self.assertEqual(self.p.regs[4003],1)
        blocked=4506
        self.p.regs[4503]=1
        until(lambda:len(self.p.writes)==11)
        self.assertEqual(self.p.writes[-1],(4003,[1]))
