"""Check packaged stop/exit entries without executing a command shell."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import package_smoke as app
exe=Path(sys.argv[1]).resolve()
for file,flag in [('立即停发.cmd','--stop'),('停发并退出.cmd','--exit')]:
    lines=(exe.parent/file).read_text('utf8').splitlines()
    assert lines==['@echo off','chcp 65001 >nul','"%~dp0B2桶位定位.exe" '+flag]
    print(file,'entry text OK')
with TemporaryDirectory(dir=Path.cwd()/'验证') as folder:
    folder=Path(folder)
    app.start(exe,folder)
    try:
        assert app.state()['control']=='auto' and app.state()['cfg']['source']=='offline'
        app.command(exe,folder,'--stop')
        app.until(lambda:app.state()['control']=='stop')
        print('EXE --stop PASS')
        app.command(exe,folder,'--exit')
        assert app.child.wait(5)==0
        print('EXE --exit PASS')
    finally:app.close()
