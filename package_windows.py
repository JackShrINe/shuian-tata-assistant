from pathlib import Path
import os,sys,zipfile,subprocess,shutil,tempfile
from PIL import Image,ImageDraw
from importlib.metadata import distribution
from package_check import TREASURE_SOURCES, VERSION, treasure_resources
os.chdir(Path(__file__).resolve().parent)
out=Path('build/package')
out.mkdir(exist_ok=True,parents=True)
icon=Image.new('RGBA',(256,256))
d=ImageDraw.Draw(icon)
d.rounded_rectangle((4,4,252,252),radius=58,fill='#007971')
d.polygon([(44,67),(96,97),(128,41),(160,97),(212,67),(192,145),(64,145)],fill='#ffe5a3')
d.ellipse((115,99,141,125),fill='#007971')
for x in (57,124):
    d.arc((x,132,x+75,192),0,180,fill='white',width=15)
icon.save(out/'water.ico',sizes=[(x,x) for x in (16,24,32,48,64,128,256)])
resources=[]
for folder in ('assets','third_party/tt_mainline','third_party/tt_fish/assets','third_party/gold_local/templates'):
    resources.extend(p for p in Path(folder).rglob('*') if p.suffix in ('.png','.json','.onnx','.txt','.wav'))
# Ship only the reference boards from the curated snapshot.
boards=Path('assets/mainline/reference_boards.txt').read_text(encoding='utf-8').splitlines()
resources.extend(Path('data/formation_test')/name for name in boards)
treasure_files = treasure_resources(Path('.'))
resources.extend(treasure_files)
(out/'resources.txt').write_text('\n'.join(p.as_posix() for p in resources),encoding='utf-8')
with zipfile.ZipFile(out/'sources.zip','w',zipfile.ZIP_DEFLATED) as z:
    for file in ('app.py local_ocr.py desktop_ui.py wechat_backend.py wechat_hunt.py wechat_lineups.py wechat_tasks.py engine.py hunt.py audio_alert.py activity_transport.py fishing_adb.py visual.py adb_backend.py package_check.py package_windows.py LICENSE NOTICE.md requirements.txt assets/hunt/wx/NOTICE.md').split():
        z.write(file)
    for file in TREASURE_SOURCES:
        z.write(file)
    for p in Path('third_party').rglob('*'):
        if p.is_file() and (p.name in ('LICENSE','NOTICE.md','INTEGRATION.md') or (p.suffix=='.py' and ('tt_fish' not in p.parts or 'fisher' in p.parts))):
            z.write(p)
    for name in ['numpy','opencv-python-headless','pillow','mss','pyinstaller']:
        dist=distribution(name)
        for f in dist.files:
            if 'license' in f.name.lower() or 'notice' in f.name.lower():
                z.write(dist.locate_file(f),'licenses/'+name+'/'+str(f))
    z.write(Path(sys.base_prefix)/'LICENSE.txt','licenses/Python.txt')
    for p in (Path(sys.base_prefix)/'tcl').glob('*/license.terms'):
        z.write(p,'licenses/'+p.parent.name+'.txt')
    z.writestr('BUILD.txt','Windows x64 / Python '+sys.version+'\npython -m pip install -r build-requirements.txt\npython package_windows.py\nWeChat UI, roster caching and local storage modifications. Gold recognition adapted for Unicode paths and local templates only. Gold module is for non-commercial study only. See third_party notices and licenses.\n')
    z.writestr('build-requirements.txt',subprocess.check_output([sys.executable,'-m','pip','freeze']))
args=[sys.executable,'-m','PyInstaller','--onefile','--noconsole','--noconfirm','--name',f'水岸塔塔游戏助手-{VERSION}','--icon',str((out/'water.ico').resolve()),'--paths','third_party/tt_fish','--specpath','build/package','--workpath','build/frozen','--distpath','dist']
for name in ['water.ico','resources.txt','sources.zip']:
    args+=['--add-data',str((out/name).resolve())+os.pathsep+'.']
for directory in sorted({p.parent for p in resources if p.parts[0] != 'treasure'}):
    for ext in sorted({p.suffix for p in resources if p.parent==directory}):
        if ext=='.npz':
            for name in boards:
                args+=['--add-data',str(directory.resolve()/name)+os.pathsep+directory.as_posix()]
            continue
        mask='*'+ext
        args+=['--add-data',str(directory.resolve()/mask)+os.pathsep+directory.as_posix()]
# Stage only approved files. Passing all template paths on the command line
# can exceed the Windows length limit in a deep checkout.
with tempfile.TemporaryDirectory(dir=out) as stage:
    for path in treasure_files:
        dest = Path(stage) / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
    args += ['--add-data', str((Path(stage) / 'treasure').resolve()) + os.pathsep + 'treasure']
    subprocess.run(args+['app.py'],check=True)

