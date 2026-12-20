"""Idempotently put the stock SGLang-Omni tree back; /workspace/research is kept."""
import shutil
from pathlib import Path

REFERENCE = Path('/opt/omni-reference/source')
TARGET = Path('/workspace/sglang-omni')

if TARGET.is_symlink() or TARGET.is_file():
    TARGET.unlink()
elif TARGET.exists():
    shutil.rmtree(TARGET)
shutil.copytree(REFERENCE, TARGET, symlinks=True)
for p in [TARGET, *TARGET.rglob('*')]:
    if not p.is_symlink():
        p.chmod(p.stat().st_mode | 0o200)
Path('/workspace/research').mkdir(exist_ok=True)
