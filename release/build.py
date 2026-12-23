"""Build from an explicit file list. Never walk local calibration or capture directories."""
from pathlib import Path
import argparse
from zipfile import ZipFile, ZIP_DEFLATED
import hashlib
import json

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = ROOT / 'dist'
FILES = ('README.md', 'app.py', 'fusion.py', 'test_fusion.py', 'requirements.txt',
         'index.html', 'app.js', 'cloud.html', 'cloud.js', 'board.svg')
WHEELS = ('numpy-2.3.5-cp313-cp313-win_amd64.whl',
          'scipy-1.16.3-cp313-cp313-win_amd64.whl',
          'opencv_python_headless-4.13.0.92-cp37-abi3-win_amd64.whl')


def build(runtime=None):
    name = 'RGBD-Windows-x64' if runtime else 'RGBD-Source'
    prefix = name + '/'
    path = OUT / (name + '.zip')
    model = json.loads((ROOT / 'data/model.json').read_text())
    assert model['size'] == [1280, 720]
    with ZipFile(path, 'w', ZIP_DEFLATED, compresslevel=5) as archive:
        for f in FILES:
            archive.write(ROOT/f, prefix+f)
        archive.write(ROOT/'data/model.json', prefix+'data/model.json')
        for f in ['QUICKSTART.txt'] + (['Start.cmd', 'Check.cmd', 'settings.cmd'] if runtime else []):
            data = (HERE/f).read_text().replace('\n','\r\n')
            archive.writestr(prefix+f, data.encode('utf-8-sig' if f.endswith('.txt') else 'ascii'))
        if runtime:
            archive.write(HERE/'board_known_hosts', prefix+'board_known_hosts')
            base = prefix + 'runtime/'
            archive.write(runtime/'AskPass.exe', base+'AskPass.exe')
            with ZipFile(runtime/'runtime.zip') as python:
                for item in python.namelist():
                    if item != 'python313._pth':
                        archive.writestr(base+item, python.read(item))
            archive.writestr(base+'python313._pth', 'python313.zip\r\n.\r\nLib/site-packages\r\n..\r\nimport site\r\n')
            for wheel in WHEELS:
                with ZipFile(runtime/'wheels'/wheel) as package:
                    for item in package.namelist():
                        archive.writestr(base+'Lib/site-packages/'+item, package.read(item))
        else:
            archive.write(ROOT/'start.sh',prefix+'start.sh')
    with ZipFile(path) as archive:
        assert archive.testzip() is None
        assert len(archive.namelist()) == len(set(archive.namelist()))
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() + '  ' + path.name


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--runtime', type=Path, help='Directory with CPython 3.13 amd64 runtime.zip, AskPass.exe compiled from release/AskPass.cs, and wheels/')
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    hashes = [build()]
    if args.runtime:
        hashes.append(build(args.runtime))
    (OUT/'SHA256SUMS.txt').write_text('\n'.join(hashes)+'\n')
