"""Package a clean tree. Never include runtime settings, caches or data from previous tests."""
from zipfile import ZipFile,ZIP_DEFLATED
from pathlib import Path
import hashlib
root=Path(__file__).resolve().parent.parent
out=root/'交付'
folder=out/'B2桶位定位-1.0.3'
name='B2桶位定位-1.0.3-Windows-x64'
artifact=out/(name+'.zip')
unpack=root/'验证'/'解压核验-1.0.3'
unpack.mkdir(exist_ok=True,parents=True)
files=[folder/n for n in ('B2桶位定位.exe','立即停发.cmd','停发并退出.cmd','先读我.txt')]
files+=sorted(n for n in (folder/'_internal').rglob('*') if n.is_file())
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
with ZipFile(artifact,'w',ZIP_DEFLATED,compresslevel=7) as z:
    for n in files:z.write(n,n.relative_to(out).as_posix())
with ZipFile(artifact) as z:
    assert z.testzip() is None
    assert len(z.namelist())==len(files)
    assert not any('运行数据' in s for s in z.namelist())
    z.extractall(unpack)
for file in files:assert sha(file)==sha(unpack/file.relative_to(out))
(out/(name+'.sha256')).write_text(sha(artifact)+'  '+artifact.name+'\n','utf8')
(root/'验证'/'交付文件清单-1.0.3.txt').write_text('\n'.join(sha(f)+'  '+f.relative_to(out).as_posix() for f in files)+'\n','utf8')
print(len(files),'files',artifact.stat().st_size,'bytes',sha(artifact))
