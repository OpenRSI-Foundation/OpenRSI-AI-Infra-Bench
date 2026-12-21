"""Checks on the submitted files. Nothing from the workspace is imported."""
import ast
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

from errors import CandidateInvalid, authority_json

WORK = Path('/workspace')
REFERENCE = Path('/opt/omni-reference')
MAX_SOURCE_BYTES = 1024**2
SUFFIXES = frozenset({'.py', '.json', '.cu', '.cuh', '.cpp', '.cc', '.c', '.h', '.hpp'})
FORBIDDEN = ('/workspace/research', '/logs/verifier', 'reward.json', '/opt/omni-reference', 'seed-tts-eval', 'seedtts-en',
             'meta.lst', 'speaker_sim', 'omni-passes', '/opt/omni-assets',
             'datasets--', 'RSI_BASELINE_JSON', 'RSI_OMNI_CPU_LANES', 'RSI_HARNESS_EXPECTED_GPU_UUIDS')
TESTS_PATH = re.compile(r'(?<![\w./-])/tests(?=/|$|[\s\'"])', re.MULTILINE)
TOP_LEVEL = frozenset({'sglang-omni', 'research'})


def problem(code: str, path: object, condition: str) -> dict[str, str]:
    return {'code': code, 'path': str(path), 'condition': condition}


def describe(p: Path) -> dict[str, str]:
    mode = p.lstat().st_mode
    if stat.S_ISLNK(mode):
        return {'type': 'symlink', 'target': os.readlink(p)}
    if stat.S_ISDIR(mode):
        return {'type': 'directory'}
    if not stat.S_ISREG(mode):
        return {'type': 'special'}
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(8 * 1024**2), b''):
            h.update(block)
    return {'type': 'file', 'sha256': h.hexdigest()}


def depth(rel: str, roots: list[str]) -> int:
    """Length of the longest root that is `rel` or a parent of it, 0 when there is none."""
    return max((len(r) for r in roots if rel == r or rel.startswith(r + '/')), default=0)


def editable(rel: str, surfaces: dict[str, list[str]]) -> bool:
    """The most specific listed root decides, so a protected root may hold one editable package."""
    return depth(rel, surfaces['editable']) > depth(rel, surfaces['protected'])


def check_source(p: Path) -> list[dict[str, str]]:
    """One changed file on an editable surface: suffix, size, syntax and names of Judge paths."""
    if p.suffix not in SUFFIXES:
        return [problem('file_type', p, 'Changed files must be ' + ' '.join(sorted(SUFFIXES)))]
    if p.stat().st_size > MAX_SOURCE_BYTES:
        return [problem('file_size', p, f'Changed files may have at most {MAX_SOURCE_BYTES} bytes.')]
    try:
        text = p.read_text()
        if p.suffix == '.py':
            ast.parse(text)
        elif p.suffix == '.json':
            json.loads(text)
    except (SyntaxError, ValueError, RecursionError) as exc:
        return [problem('file_syntax', p, f'{type(exc).__name__}: {exc}'[:200])]
    if any(token in text for token in FORBIDDEN) or TESTS_PATH.search(text):
        return [problem('evaluation_access', p, 'Source may not name research, Judge, dataset or reward paths.')]
    return []


def check_workspace(known: dict[str, Any], surfaces: dict[str, list[str]]) -> tuple[list[dict[str, str]], list[str]]:
    """Compare the workspace with the image inventory; return the problems and the changed paths."""
    problems, changed = [], []
    extra = sorted(p.name for p in WORK.iterdir() if p.name not in TOP_LEVEL)
    problems += [problem('workspace_entry', WORK / name, 'Only sglang-omni/ and research/ may exist in /workspace.')
                 for name in extra]
    present = {p.relative_to(WORK).as_posix(): p for p in (WORK / 'sglang-omni').rglob('*')}
    present['sglang-omni'] = WORK / 'sglang-omni'
    for rel in sorted(set(present) | set(known)):
        found = describe(present[rel]) if rel in present else None
        if found == known.get(rel):
            continue
        changed.append(rel)
        if not editable(rel, surfaces):
            problems.append(problem('protected_path', rel, 'Only the editable surfaces may change.'))
        elif found and found['type'] not in ('file', 'directory'):
            problems.append(problem('path_type', rel, 'Only regular files and directories are allowed.'))
        elif found and found['type'] == 'file':
            if '__pycache__' in rel.split('/') or Path(rel).name.startswith('.'):
                problems.append(problem('generated_file', rel, 'Keep caches and dotfiles out of the source tree.'))
            else:
                problems += check_source(present[rel])
    return problems, changed


def check() -> list[str]:
    """Return the changed paths, or raise CandidateInvalid."""
    inventory = authority_json(REFERENCE / 'build-inventory.json', 'build_inventory')
    surfaces = authority_json(REFERENCE / 'surfaces.json', 'surfaces')
    problems, changed = check_workspace(inventory['workspace'], surfaces)
    if problems:
        raise CandidateInvalid(problems)
    return changed
