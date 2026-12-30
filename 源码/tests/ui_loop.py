import os,sys,tempfile,subprocess,time,csv
import package_smoke as app
from loopplc import LoopPLC
from loopsrc import LoopSRC
from pathlib import Path

with tempfile.TemporaryDirectory(dir=Path.cwd()/'验证') as work,LoopPLC() as plc,LoopSRC(host="127.0.0.2") as src:
    folder=Path(work)
    exe=Path(sys.argv[1]).resolve()
    app.start(exe,folder)
    try:
        node=subprocess.Popen([sys.argv[2],'源码/tests/live_window.cjs',work,str(src.port),str(plc.port)],creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        due=time.monotonic()+80
        while node.poll() is None and time.monotonic()<due:
            for key,expected in [('mb_only',(0,1)),('agv_only',(1,0)),('both',(1,1)),('idle',(0,0))]:
                ack=folder/(key+'.ok')
                if not ack.exists() and (folder/(key+'.ask')).exists():
                    if (src.open_sessions,len(plc._connections))!=expected:continue
                    assert not plc.writes
                    if key=='mb_only':assert not src.queries
                    print(key,'AGV sockets, Modbus sockets',expected,'no writes')
                    ack.write_text('1')
            if (folder/'input.txt').exists():plc.regs[4503]=1
            time.sleep(.04)
        code=node.wait(10)
        print(node.stdout.read().decode('utf8','replace'))
        assert code==0
        assert src.queries and set(src.queries)=={1009}
        assert (3,4503,1) in plc.requests and (3,4506,1) in plc.requests
        assert app.state()['cfg']['src']==src.host and app.state()['cfg']['host']==plc.host
        with open('验证/1.0.3/双地址通信明细.csv',encoding='utf-8-sig',newline='') as f:
            rows=list(csv.DictReader(f))
        live=[r for r in rows if r['运行模式']=='live']
        probes=[r for r in rows if r['运行模式']=='test']
        assert len(live)==10 and len({r['请求号'] for r in live})==1
        assert [r['方向'] for r in live]==['读']*2+['写']*8
        assert [int(r['配置起址']) for r in live]==[4503,4506,4003,4012,4014,4004,4006,4008,4010,4003]
        group=live[5:9]
        assert all((r['协议起址'],r['事务字数'],r['功能码'])==('4004','8','16') for r in group)
        assert len({r['事务号'] for r in group})==1
        assert [int(r[k]) for r in group for k in ('原始字0','原始字1')]==[7956,15820,1608,0,1600,0,16000,0]
        assert '1607.980' in live[6]['业务含义'] and '1608' in live[6]['业务含义']
        assert len(probes)>0 and all(r['方向']=='读' and r['配置起址'] in ('4503','4506') for r in probes)
        assert len(live)+len(probes)==len(rows)
        for r in rows:
            assert (r['Modbus Server IP'],int(r['Modbus 端口']))==(plc.host,plc.port)
            assert (r['配置的 AGV IP'],int(r['AGV 端口']))==(src.host,src.port)
        print(f'CSV PASS   10 live register rows including center distance plus {len(probes)} test reads, zero test writes. Both endpoints verified.')
        print(f'AGV {src.host}:{src.port} only 1009, {len(src.queries)} requests')
        print(f'Modbus Server {plc.host}:{plc.port} FC03 trigger registers 4503/4506, FC06/16 writes {plc.writes}')
        assert app.state()['control']=='stop'
        assert (4010,[16000,0]) in plc.writes or any(16000 in words for a,words in plc.writes)
        assert plc.regs[4010]==17500 and plc.regs[4012]==1
        print('PASS   independent verification of both UI results at the loopback PLC')
    finally:app.close()
