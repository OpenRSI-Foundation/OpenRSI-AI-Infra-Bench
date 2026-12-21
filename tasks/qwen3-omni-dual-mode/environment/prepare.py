"""Image-build steps only: no GPU use, serving or evaluation.

    prepare.py source   unpack the pinned SGLang-Omni source to the reference copy and /workspace
    prepare.py assets   fetch the pinned Hub files (model, ASR scorer, Seed-TTS, UTMOS and, where listed, the
                        speaker-similarity scorer) and write the English Seed-TTS split as a local meta.lst
    prepare.py close    record the inventory the Judge compares the submitted workspace with
"""
import hashlib
import json
import os
import shutil
import stat
import sys
import tarfile
from pathlib import Path

REFERENCE = Path('/opt/omni-reference')
ASSETS = Path('/opt/omni-assets')
HUB = ASSETS / 'huggingface/hub'
SIMILARITY = ASSETS / 'speaker_sim'
UTMOS = ASSETS / 'utmos'
SEEDTTS = ASSETS / 'seedtts-en'
SEEDTTS_REPO = 'datasets--zhaochenyang20--seed-tts-eval-arrow'
SEEDTTS_ROWS = 1088
WORK = Path('/workspace')
SOURCE_SHA256 = '18564a3b24504ea5dbb97a8619fa570ae146a1e4871ee70af106ce1cf0e00258'


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(8 << 20), b''):
            h.update(block)
    return h.hexdigest()


def source() -> None:
    archive = REFERENCE / 'source.tar.gz'
    assert sha256(archive) == SOURCE_SHA256, 'source archive digest'
    unpack = Path('/tmp/omni-unpack')
    with tarfile.open(archive) as t:
        t.extractall(unpack, filter='data')
    (top,) = unpack.iterdir()
    shutil.move(str(top), REFERENCE / 'source')
    shutil.rmtree(unpack)
    if WORK.is_symlink() or WORK.is_file():
        WORK.unlink()
    elif WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir()
    shutil.copytree(REFERENCE / 'source', WORK / 'sglang-omni', symlinks=True)
    (WORK / 'research').mkdir()


def assets() -> None:
    from huggingface_hub import hf_hub_download
    specs = json.loads((REFERENCE / 'assets.json').read_text())
    for spec in specs:
        tree = {}
        for item in spec['files']:
            path = Path(hf_hub_download(spec['repo'], item['path'], repo_type=spec['kind'],
                                        revision=spec['revision'], cache_dir=HUB))
            assert path.stat().st_size == item['size'], f"{spec['repo']}/{item['path']}: size"
            assert sha256(path) == item['sha256'], f"{spec['repo']}/{item['path']}: sha256"
            if 'blob_id' in item:
                tree[item['path']] = {'size': item['size'], 'blob_id': item['blob_id'],
                                      **({'lfs_sha256': item['sha256'], 'lfs_size': item['size']} if item.get('lfs') else {})}
        repo = HUB / ('{}s--{}'.format(spec['kind'], spec['repo'].replace('/', '--')))
        (repo / 'refs').mkdir(parents=True, exist_ok=True)
        (repo / 'refs/main').write_text(spec['revision'])
        # The Hub's tree listing of a whole-repo snapshot, as `hf download` leaves it: a pinned-commit
        # snapshot_download (the ASR scorer's DFlash draft) reads it offline.
        if len(tree) == len(spec['files']):
            (repo / 'trees').mkdir(exist_ok=True)
            (repo / 'trees' / f"{spec['revision']}.json").write_text(
                json.dumps({'format_version': 1, 'files': dict(sorted(tree.items()))}, indent=1))
    (revision,) = [a['revision'] for a in specs if a['repo'] == 'zhaochenyang20/seed-tts-eval-arrow']
    seedtts(HUB / SEEDTTS_REPO / 'snapshots' / revision)
    # The stock scorers copy their checkpoints out of the Hub cache, check the pinned digests and
    # mark the directory, so the Judge finds them offline.
    sys.path.insert(0, str(REFERENCE / 'source'))
    from benchmarks.metrics.utmos import ensure_utmos_assets
    ensure_utmos_assets(UTMOS)
    if any(a['repo'] == 'popsoda2002/seedtts-wavlm-sim' for a in specs):
        from benchmarks.metrics.speaker_similarity_assets import ensure_speaker_similarity_assets
        ensure_speaker_similarity_assets(SIMILARITY)


def seedtts(snapshot: Path) -> None:
    """The rows of the pinned English split in their order, as the stock loader reads a local meta.lst."""
    import pyarrow.parquet as pq
    table = pq.read_table(snapshot / 'data/en-00000-of-00001.parquet').to_pylist()
    assert len(table) == SEEDTTS_ROWS and len({r['sample_id'] for r in table}) == SEEDTTS_ROWS
    lines = []
    for row in table:
        fields = [row['sample_id'], row['ref_text'], row['ref_audio_path'], row['target_text']]
        assert all(f and f.strip() and '|' not in f and '\n' not in f for f in fields), row['sample_id']
        rel = Path(row['ref_audio_path'])
        assert not rel.is_absolute() and '..' not in rel.parts, row['sample_id']
        wav = SEEDTTS / rel
        data = row['ref_audio']['bytes']
        assert data, row['sample_id']
        if wav.exists():
            assert wav.read_bytes() == data, row['sample_id']
        else:
            wav.parent.mkdir(parents=True, exist_ok=True)
            wav.write_bytes(data)
        lines.append('|'.join(fields))
    (SEEDTTS / 'meta.lst').write_text('\n'.join(lines) + '\n')


def inventory(root: Path, base: Path) -> dict[str, dict[str, str]]:
    found = {}
    for p in sorted([root, *root.rglob('*')]):
        rel = p.relative_to(base).as_posix()
        mode = p.lstat().st_mode
        if stat.S_ISLNK(mode):
            found[rel] = {'type': 'symlink', 'target': os.readlink(p)}
        elif stat.S_ISDIR(mode):
            found[rel] = {'type': 'directory'}
        else:
            found[rel] = {'type': 'file', 'sha256': sha256(p)}
    return found


def close() -> None:
    record = {'workspace': inventory(WORK / 'sglang-omni', WORK)}
    (REFERENCE / 'build-inventory.json').write_text(json.dumps(record, sort_keys=True))
    for root in (REFERENCE, ASSETS):
        for p in [root, *root.rglob('*')]:
            if not p.is_symlink():
                p.chmod(p.stat().st_mode & ~0o222)


if __name__ == '__main__':
    if sys.argv[1] == 'seedtts':  # maintainers: write the split from a local Hub cache into another directory
        SEEDTTS = Path(sys.argv[3])
        seedtts(Path(sys.argv[2]))
    else:
        {'source': source, 'assets': assets, 'close': close}[sys.argv[1]]()
