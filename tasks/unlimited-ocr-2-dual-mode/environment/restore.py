"""Idempotently put the stock source back on every editable surface."""
import json
import shutil
from pathlib import Path

REFERENCE = Path('/opt/ocr-reference')
WORK = Path('/workspace')

for rel in json.loads((REFERENCE / 'surfaces.json').read_text())['editable']:
    source, target = REFERENCE / 'source' / rel, WORK / 'sglang' / rel
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.exists():
        shutil.rmtree(target)
    if source.is_dir():
        shutil.copytree(source, target, symlinks=True)
    else:
        shutil.copyfile(source, target)
        shutil.copymode(source, target)
shutil.copyfile(REFERENCE / 'candidate.yaml', WORK / 'candidate.yaml')
