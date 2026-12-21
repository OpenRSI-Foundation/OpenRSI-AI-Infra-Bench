"""Image-build preparation only; no serving, inference or evaluation."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path('/opt/ocr-reference')
JUDGE_SITE = ROOT / 'judge-site'
MODEL = Path('/opt/models/unlimited-ocr-2')
PAGES = Path('/opt/ocr-assets/pages')
IMAGE_SOURCE = Path('/sgl-workspace/sglang')
SGLANG_COMMIT = '168f85b3a1d85935da845cef2dd7fdd777329db1'
WORK = Path('/workspace')


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(8 * 1024**2), b''):
            h.update(block)
    return h.hexdigest()


def inventory(root: Path) -> dict[str, dict[str, str]]:
    result = {}
    for p in sorted(root.rglob('*')):
        key = p.relative_to(root).as_posix()
        if p.is_symlink():
            result[key] = {'type': 'symlink', 'target': os.readlink(p)}
        elif p.is_file():
            result[key] = {'type': 'file', 'sha256': digest(p)}
        elif p.is_dir():
            result[key] = {'type': 'directory'}
        else:
            raise RuntimeError(f'unexpected build product: {p}')
    return result


def snapshot(spec: dict, target: Path, repo_type: str, patterns: list[str]) -> None:
    from huggingface_hub import snapshot_download
    snapshot_download(spec['repo'], revision=spec['revision'], repo_type=repo_type,
                      local_dir=target, allow_patterns=patterns)
    shutil.rmtree(target / '.cache', ignore_errors=True)


def prepare_model() -> None:
    spec = json.loads((ROOT / 'model-manifest.json').read_text())
    snapshot(spec, MODEL, 'model', sorted(spec['files']))
    actual = {k: v['sha256'] for k, v in inventory(MODEL).items() if v['type'] == 'file'}
    if actual != spec['files']:
        raise SystemExit('model snapshot differs from model-manifest.json')


def render(job: tuple[str, str, str, int]) -> tuple[str, str]:
    """Render page 1 with its longest side at the fixed pixel count; return its RGB digest."""
    sys.path.insert(0, str(JUDGE_SITE))
    import pypdfium2
    name, source, target, side = job
    page = pypdfium2.PdfDocument(source)[0]
    image = page.render(scale=side / max(page.get_size())).to_pil().convert('RGB')
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format='PNG', compress_level=6)
    header = f'{image.width}x{image.height}:'.encode()
    return name, hashlib.sha256(header + image.tobytes()).hexdigest()


def prepare_pages() -> None:
    spec = json.loads((ROOT / 'data-manifest.json').read_text())
    with tempfile.TemporaryDirectory() as tmp:
        snapshot(spec, Path(tmp), 'dataset', ['bench_data/pdfs/**'])
        base = Path(tmp) / 'bench_data/pdfs'
        for name, entry in spec['pages'].items():
            if digest(base / name) != entry['pdf_sha256']:
                raise SystemExit(f'PDF digest mismatch: {name}')
        jobs = [(name, str(base / name), str((PAGES / name).with_suffix('.png')), spec['longest_side_px'])
                for name in spec['pages']]
        with ProcessPoolExecutor() as pool:
            for name, pixels in pool.map(render, jobs, chunksize=8):
                if pixels != spec['pages'][name]['rgb_sha256']:
                    raise SystemExit(f'rendered pixels differ from data-manifest.json: {name}')


def close() -> None:
    head = subprocess.run(['git', '-c', f'safe.directory={IMAGE_SOURCE}', '-C', str(IMAGE_SOURCE),
                           'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()
    if head != SGLANG_COMMIT:
        raise SystemExit(f'image source is {head}, expected {SGLANG_COMMIT}')
    skip = shutil.ignore_patterns('__pycache__', '*.pyc', '*.egg-info')
    shutil.copytree(IMAGE_SOURCE / 'python', ROOT / 'source/python', symlinks=True, ignore=skip)
    WORK.mkdir(exist_ok=True)
    shutil.copytree(ROOT / 'source', WORK / 'sglang', symlinks=True)
    shutil.copyfile(ROOT / 'candidate.yaml', WORK / 'candidate.yaml')
    (WORK / 'research').mkdir()
    for p in list(JUDGE_SITE.rglob('__pycache__')):
        shutil.rmtree(p)
    record = {'workspace': inventory(WORK),
              'assets': {str(p): inventory(p) for p in (ROOT, MODEL, PAGES)}}
    (ROOT / 'build-inventory.json').write_text(json.dumps(record, sort_keys=True))


if __name__ == '__main__':
    {'model': prepare_model, 'pages': prepare_pages, 'close': close}[sys.argv[1]]()
