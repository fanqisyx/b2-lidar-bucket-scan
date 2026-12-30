"""B2 Windows entry point. The local operator interface does not expose a LAN listener."""
import argparse
import ctypes
import json
import msvcrt
import os
import secrets
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
import winreg
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import teach_archive
from engine import Engine
from history import dumps, export

FROZEN=getattr(sys,'frozen',False)
BASE=Path(sys.executable if FROZEN else __file__).resolve().parent
WEB=Path(__file__).parent/'web'
RUN='B2LidarPosition'
stop=threading.Event()
token=secrets.token_urlsafe()
def startup(enable):
    if not FROZEN:raise ValueError('请使用运行包设置本人登录启动')
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
        if enable:
            winreg.SetValueEx(key,RUN,0,winreg.REG_SZ,subprocess.list2cmdline([sys.executable,'--data',str(folder)]))
        else:
            try:winreg.DeleteValue(key,RUN)
            except FileNotFoundError:pass

def atomic_text(path,value):
    temp=path.with_name(path.name+'.'+str(os.getpid())+'.tmp')
    temp.write_text(value,'utf-8')
    temp.replace(path)

def open_window(address):
    # An existing kiosk window can be raised without starting a second interface.
    try:
        import win32gui as gui,win32con as con
        found=[]
        def find(hwnd,_):
            if gui.IsWindowVisible(hwnd) and gui.GetWindowText(hwnd).startswith('B2 桶位定位 · 1.0.3 试运行版 · '+address.rsplit(':',1)[1]):
                found.append(hwnd)
            return True
        gui.EnumWindows(find,None)
        if found:
            gui.ShowWindow(found[0],con.SW_RESTORE)
            gui.SetForegroundWindow(found[0]);return
    except Exception:pass
    for var in ('ProgramFiles(x86)','ProgramFiles','LOCALAPPDATA'):
        edge=Path(os.environ.get(var,'C:/'))/'Microsoft/Edge/Application/msedge.exe'
        if edge.is_file():
            subprocess.Popen([str(edge),'--app='+address,'--no-first-run','--no-default-browser-check',
                '--user-data-dir='+str(folder/'界面缓存'),'--disable-background-networking','--disable-sync',
                '--disable-extensions','--window-size=1440,940'])
            return
    webbrowser.open(address)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def respond(self,body,mime='application/json; charset=utf-8',status=200,file=None):
        if not isinstance(body,bytes):body=dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        if file:self.send_header('Content-Disposition','attachment; filename="'+file+'"')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def valid(self):
        return self.headers.get('Host')==url[7:] and self.headers.get('Origin',url)==url
    def do_GET(self):
        if not self.valid():return self.respond({},status=403)
        req=urllib.parse.urlsplit(self.path)
        path=req.path
        get=dict(urllib.parse.parse_qsl(req.query)).get
        try:
            if path=='/':return self.respond((WEB/'index.html').read_bytes().replace(b'__KEY__',token.encode()),'text/html; charset=utf-8')
            if path=='/app.js':return self.respond((WEB/'app.js').read_bytes(),'text/javascript; charset=utf-8')
            if path=='/state':return self.respond(app.state())
            if path=='/favicon.ico':return self.respond(b'','image/x-icon',204)
            q=get('q','').strip()[:100];direction=get('dir','all');page=max(0,int(get('page',0)))
            if path=='/events':return self.respond(app.history.events(get('ref',''),page))
            if path in ('/traffic','/csv'):
                rows=app.history.packets(q,direction,page)
                if path=='/csv':return self.respond(export(rows,q,direction),'text/csv; charset=utf-8',file=f'B2-PLC-{page+1}.csv')
                return self.respond(rows)
            if path=='/archive':
                ref=get('ref','')
                try:bundle=teach_archive.zipped(app.history.folder,ref)
                except (ValueError,OSError):return self.respond(dict(error='示教存档不完整或不存在'),status=404)
                return self.respond(bundle,'application/zip',file=f'B2-teach-{ref}.zip')
            if path=='/sample':
                sample=app.history.get_sample(get('ref',''))
                if sample:return self.respond(sample,file='B2-observation.json')
            if path=='/backup':
                with app.lock:return self.respond(dict(ver=app.ver,cfg=app.cfg),file='B2-config.json')
            return self.respond({'error':'记录不存在'},status=404)
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:self.respond(dict(error=str(e)),status=400)
    def do_POST(self):
        if not self.valid() or self.headers.get('X-B2')!=token or self.path!='/command':return self.respond({},status=403)
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=64000:raise ValueError('请求长度错误')
            body=json.loads(self.rfile.read(length))
            if body['action']=='exit':
                app.action('stop')
                self.respond({'ok':True});stop.set();return
            app.action(body['action'],body.get('arg'))
            self.respond({'ok':True})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as exc:self.respond(dict(error=str(exc)),status=400)

def tray():
    import win32api as api, win32con as con,win32gui as gui
    msg=con.WM_USER+20
    def proc(hwnd,message,w,l):
        if message==msg:
            if l==con.WM_LBUTTONDBLCLK:open_window(url)
            if l==con.WM_RBUTTONUP:
                menu=gui.CreatePopupMenu()
                for key,t in enumerate(['打开工作台','人工接管  F2','立即停发','停止定位并退出'],1):
                    gui.AppendMenu(menu,con.MF_STRING,key,t)
                gui.SetForegroundWindow(hwnd)
                gui.TrackPopupMenu(menu,con.TPM_LEFTALIGN|con.TPM_RIGHTBUTTON,*gui.GetCursorPos(),0,hwnd,None)
                gui.DestroyMenu(menu)
            return 0
        if message==con.WM_COMMAND:
            key=w&65535
            if key==1:open_window(url)
            if key==2:app.action('control')
            if key in (3,4):app.action('stop')
            if key==4:stop.set()
            return 0
        if message==con.WM_ENDSESSION and w:stop.set()
        return gui.DefWindowProc(hwnd,message,w,l)
    wc=gui.WNDCLASS();wc.hInstance=api.GetModuleHandle(None)
    wc.lpszClassName='B2LocationTray';wc.lpfnWndProc=proc
    atom=gui.RegisterClass(wc)
    hwnd=gui.CreateWindow(atom,'B2 桶位定位',0,0,0,0,0,0,0,wc.hInstance,None)
    icon=gui.LoadIcon(0,con.IDI_APPLICATION)
    if (WEB/'b2.ico').exists():icon=gui.LoadImage(0,str(WEB/'b2.ico'),con.IMAGE_ICON,0,0,con.LR_LOADFROMFILE|con.LR_DEFAULTSIZE)
    data=(hwnd,0,gui.NIF_ICON|gui.NIF_MESSAGE|gui.NIF_TIP,msg,icon,'B2 桶位定位 · 双击打开，右键停发')
    gui.Shell_NotifyIcon(gui.NIM_ADD,data)
    try:
        while not stop.wait(.08):
            gui.PumpWaitingMessages()
            check_command()
    finally:
        gui.Shell_NotifyIcon(gui.NIM_DELETE,(hwnd,0))
        gui.DestroyWindow(hwnd)

def check_command():
    actionfile=folder/'本机操作.txt'
    for name in ('停止退出','立即停发'):
        direct=folder/(name+'.cmdflag')
        if direct.exists():
            app.action('stop')
            direct.unlink(missing_ok=True)
            if name=='停止退出':stop.set()
            return
    if actionfile.exists():
        command=actionfile.read_text('utf-8').strip()
        actionfile.unlink(missing_ok=True)
        if command=='stop':app.action('stop')
        if command=='exit':app.action('stop');stop.set()

def main():
    global folder,url,app
    parser=argparse.ArgumentParser()
    parser.add_argument('--data',type=Path,default=BASE/'运行数据')
    parser.add_argument('--no-ui',action='store_true')
    parser.add_argument('--tray-only',action='store_true')
    parser.add_argument('--stop',action='store_true')
    parser.add_argument('--exit',action='store_true')
    arg=parser.parse_args()
    folder=arg.data.resolve()
    folder.mkdir(parents=True,exist_ok=True)
    single=(folder/'后台.lock').open('a+b')
    single.seek(0)
    try:msvcrt.locking(single.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        if arg.exit or arg.stop:
            atomic_text(folder/('停止退出.cmdflag' if arg.exit else '立即停发.cmdflag'),'1')
        elif not arg.no_ui:
            # Desktop entry also works if the background process was launched before logon.
            import re
            for _ in range(40):
                try:address=(folder/'工作台地址.txt').read_text('utf-8')
                except OSError:address=''
                if re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}',address):
                    open_window(address);return
                time.sleep(.1)
            raise RuntimeError('后台占用中，工作台地址暂不可用。可用立即停发。')
        return
    if arg.stop or arg.exit:return
    (folder/'本机操作.txt').unlink(missing_ok=True)
    app=Engine(folder,None if arg.no_ui else startup)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    url=f'http://127.0.0.1:{server.server_port}'
    check_command()
    app.start()
    threading.Thread(target=server.serve_forever,daemon=True).start()
    endpoint=folder/'工作台地址.txt'
    atomic_text(endpoint,url)
    try:
        if arg.no_ui:
            while not stop.wait(.15):check_command()
        else:
            if not arg.tray_only:open_window(url)
            tray()
    finally:
        stop.set()
        endpoint.unlink(missing_ok=True)
        app.close()
        server.shutdown();server.server_close()
        single.close()

if __name__=='__main__':
    try:main()
    except Exception:
        error=traceback.format_exc()
        (globals().get('folder',BASE)/'启动异常.txt').write_text(error,'utf-8')
        if '--no-ui' not in sys.argv:ctypes.windll.user32.MessageBoxW(0,error,'B2 桶位定位启动失败',16)
        raise
