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

TESTS = Path('/tests')
WORK = Path('/workspace')
REFERENCE = Path('/opt/ocr-reference')
MAX_SOURCE_BYTES = 1024**2
MAX_CONFIG_BYTES = 64 * 1024
SUFFIXES = frozenset({'.py', '.json', '.cu', '.cuh', '.cpp', '.cc', '.c', '.h', '.hpp'})
FORBIDDEN = ('/workspace/research', '/logs/verifier', 'reward.json', '/opt/ocr-reference', '/opt/ocr-assets', 'RSI_BASELINE_JSON',
             'RSI_OCR_CPU_LANES', 'RSI_HARNESS_EXPECTED_GPU_UUIDS')
TESTS_PATH = re.compile(r'(?<![\w./-])/tests(?=/|$|[\s\'"])', re.MULTILINE)
# Execution knobs of candidate.yaml: name -> (type, lowest, highest).
KNOBS: dict[str, tuple[type, float, float]] = {
    'mem_fraction_static': (float, 0.05, 0.98),
    'max_running_requests': (int, 1, 4096),
    'max_prefill_tokens': (int, 1, 2**20),
    'chunked_prefill_size': (int, 1, 2**20),
    'prefill_max_requests': (int, 1, 4096),
    'prefill_decode_interval': (int, 0, 4096),
    'cuda_graph_max_bs_decode': (int, 1, 4096),
    'schedule_conservativeness': (float, 0.01, 10),
    'scheduler_recv_interval': (int, 1, 4096),
    'tokenizer_worker_num': (int, 1, 16),
    'detokenizer_worker_num': (int, 1, 16),
    'mm_processor_worker_num': (int, 0, 64),
    'mm_io_worker_num': (int, 0, 64),
    'enable_mixed_chunk': (bool, 0, 1),
}


def problem(code: str, path: object, condition: str, field: str = '') -> dict[str, str]:
    return {'code': code, 'path': str(path), 'condition': condition, 'field': field}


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


def under(rel: str, roots: list[str]) -> bool:
    return any(rel == r or rel.startswith(r + '/') for r in roots)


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
        return [problem('evaluation_access', p, 'Source may not name research, Judge, reference, page or reward paths.')]
    return []


def check_workspace(inventory: dict[str, Any], editable: list[str]) -> tuple[list[dict[str, str]], list[str]]:
    """Compare the workspace with the image inventory; return the problems and the changed paths."""
    known, problems, changed = inventory['workspace'], [], []
    present = {p.relative_to(WORK).as_posix(): p for p in WORK.rglob('*')
               if not under(p.relative_to(WORK).as_posix(), ['research'])}
    surfaces = ['sglang/' + e for e in editable] + ['candidate.yaml']
    for rel in sorted(set(present) | {k for k in known if not under(k, ['research'])}):
        found = describe(present[rel]) if rel in present else None
        if found == known.get(rel):
            continue
        changed.append(rel)
        if not under(rel, surfaces):
            problems.append(problem('protected_path', rel, 'Only the editable surfaces may change.'))
        elif found and found['type'] not in ('file', 'directory'):
            problems.append(problem('path_type', rel, 'Only regular files and directories are allowed.'))
        elif found and found['type'] == 'file' and rel != 'candidate.yaml':
            problems += check_source(present[rel])
    return problems, changed


def check_assets(inventory: dict[str, Any]) -> list[dict[str, str]]:
    problems = []
    for root, known in inventory['assets'].items():
        base = Path(root)
        present = {p.relative_to(base).as_posix(): p for p in base.rglob('*')}
        present.pop('build-inventory.json', None)
        problems += [problem('protected_asset', base / rel, 'A fixed model, page or reference file changed.')
                     for rel in sorted(set(present) | set(known))
                     if rel not in present or describe(present[rel]) != known.get(rel)]
    return problems


def definitions(tree: ast.Module) -> dict[str, list[str]]:
    """Dumps of every function and every simple assignment in a module, by name."""
    found: dict[str, list[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names = [node.name]
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [t.id for t in targets if isinstance(t, ast.Name)]
        else:
            continue
        for name in names:
            found.setdefault(name, []).append(ast.dump(node))
    return found


def loads(tree: ast.Module) -> set[str]:
    """Names and attributes that a module reads."""
    return {node.id if isinstance(node, ast.Name) else node.attr for node in ast.walk(tree)
            if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load)}


def patches(tree: ast.Module) -> set[str]:
    """Attributes that a module assigns or deletes, and strings that could name one for setattr."""
    nodes = list(ast.walk(tree))
    return ({n.attr for n in nodes if isinstance(n, ast.Attribute) and not isinstance(n.ctx, ast.Load)}
            | {n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)})


def check_fixed_uses(policy: dict[str, list[str]], changed: list[str]) -> list[dict[str, str]]:
    """Changed modules must still use the fixed definitions and may not patch them from outside."""
    fixed, problems = {name for names in policy.values() for name in names}, []
    for rel in changed:
        path = WORK / rel
        if path.suffix != '.py' or not rel.startswith('sglang/') or not path.is_file():
            continue  # check_workspace reports files outside the source tree
        try:
            tree = ast.parse(path.read_text())
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue  # check_source reports it
        source = REFERENCE / 'source' / Path(rel).relative_to('sglang')
        stock = ast.parse(source.read_text() if source.is_file() else '')
        problems += [problem('fixed_semantics', path, 'A fixed definition may not be patched.', name)
                     for name in sorted(fixed & (patches(tree) - patches(stock)))]
        problems += [problem('fixed_semantics', path, 'This module must still use this definition.', name)
                     for name in sorted(fixed & (loads(stock) - loads(tree)))]
    return problems


def check_fixed_nodes(policy: dict[str, list[str]]) -> list[dict[str, str]]:
    """Image modes, tile cap and prompt layout must stay as in the stock source."""
    problems = []
    for rel, names in policy.items():
        stock = definitions(ast.parse((REFERENCE / 'source' / rel).read_text()))
        path = WORK / 'sglang' / rel
        try:
            current = definitions(ast.parse(path.read_text()))
        except (OSError, SyntaxError, ValueError, RecursionError) as exc:
            problems.append(problem('fixed_semantics', path, type(exc).__name__))
            continue
        problems += [problem('fixed_semantics', path, 'This definition must stay as in the stock source.', name)
                     for name in names if name not in stock or current.get(name) != stock[name]]
    return problems


def knob_error(key: Any, value: Any) -> str | None:
    if not isinstance(key, str) or key not in KNOBS:
        return 'Unknown key.'
    kind, lowest, highest = KNOBS[key]
    if kind is bool:
        return None if type(value) is bool else 'Requires a boolean.'
    if type(value) not in ((int, float) if kind is float else (int,)):
        return f'Requires {kind.__name__}.'
    return None if lowest <= value <= highest else f'Must lie in [{lowest}, {highest}].'


def load_config() -> tuple[dict[str, Any], list[dict[str, str]]]:
    import yaml
    path = WORK / 'candidate.yaml'
    try:
        if path.is_symlink() or path.stat().st_size > MAX_CONFIG_BYTES:
            raise ValueError('must be a regular file of at most 64 KiB')
        config = yaml.safe_load(path.read_text())
        if not isinstance(config, dict):
            raise ValueError('must be a flat mapping; {} keeps the defaults')
    except (OSError, ValueError, RecursionError, yaml.YAMLError) as exc:
        return {}, [problem('config', path, f'{type(exc).__name__}: {exc}'[:200])]
    return config, [problem('config', path, message, str(key)[:80]) for key, value in config.items()
                    if (message := knob_error(key, value))]


def check() -> tuple[dict[str, Any], list[str]]:
    """Return the execution knobs and the changed paths, or raise CandidateInvalid."""
    inventory = authority_json(REFERENCE / 'build-inventory.json', 'build_inventory')
    editable = authority_json(REFERENCE / 'surfaces.json', 'surfaces')['editable']
    policy = authority_json(TESTS / 'policy.json', 'policy')
    problems, changed = check_workspace(inventory, editable)
    config, config_problems = load_config()
    problems += check_assets(inventory) + check_fixed_nodes(policy) + check_fixed_uses(policy, changed)
    problems += config_problems
    if problems:
        raise CandidateInvalid(problems)
    return config, changed
