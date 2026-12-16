"""Draw the fixed workload from two full stock runs (maintainer tool, not used by the Judge).

A page or a four-page bundle is usable when the stock server ends it by itself in
both runs, writes one <PAGE> section per page, stays under the token bound, and
gives nearly the same text twice. Degenerate repetition loops are left out because
their length depends on rounding, which would turn the throughput into noise.

Some requests pass this and still degenerate in one run out of ten. `replace` swaps them
for requests that stayed stable in repeated stock runs of the workload and of some spares
(spares come from the requests that `select` found usable and did not choose).

Usage: select_workload.py select PAGES_A PAGES_B DOCS_A DOCS_B OUTPUT
       select_workload.py replace WORKLOAD RUN [RUN ...]
Each input is {"outputs": [{"pages": [...], "text": ..., "finish": ..., "usage": {...}}]}.
"""
import json
import random
import sys
from pathlib import Path
from typing import Any

from rapidfuzz.distance import Indel

SEED = 20261216
MIN_AGREEMENT = 0.98
MAX_TOKENS = {'page': 3500, 'doc': 10000}
MIN_TOKENS = 64
MIN_REPEATS = 10
MAX_LENGTH_SPREAD = 0.1
SIZES = {'warmup_page': 64, 'warmup_doc': 16, 'page': 384, 'doc': 96}


def load(path: str) -> dict[tuple[str, ...], dict[str, Any]]:
    outputs = json.loads(Path(path).read_text())['outputs']
    return {tuple(o['pages']): o for o in outputs if 'error' not in o}


def usable(first: dict[str, Any], second: dict[str, Any] | None, kind: str) -> bool:
    if second is None:
        return False
    both = (first, second)
    tokens = [o['usage']['completion_tokens'] for o in both]
    return (all(o['finish'] == 'stop' for o in both)
            and all(o['text'].count('<PAGE>') == len(o['pages']) for o in both)
            and MIN_TOKENS <= min(tokens) and max(tokens) <= MAX_TOKENS[kind]
            and Indel.normalized_similarity(first['text'], second['text']) >= MIN_AGREEMENT)


def select(paths: list[str]) -> dict[str, list[list[str]]]:
    pages_a, pages_b, docs_a, docs_b = map(load, paths)
    rng = random.Random(SEED)
    docs = sorted(k for k, v in docs_a.items() if usable(v, docs_b.get(k), 'doc'))
    rng.shuffle(docs)
    need = SIZES['warmup_doc'] + SIZES['doc']
    chosen_docs = docs[:need]
    taken = {page for doc in chosen_docs for page in doc}
    pages = sorted(k for k, v in pages_a.items()
                   if usable(v, pages_b.get(k), 'page') and k[0] not in taken)
    rng.shuffle(pages)
    print(f'usable: {len(docs)} bundles, {len(pages)} pages outside the chosen bundles')
    if len(chosen_docs) < need or len(pages) < SIZES['warmup_page'] + SIZES['page']:
        raise SystemExit('not enough usable inputs')
    cut = SIZES['warmup_page']
    return {'warmup_page': [list(p) for p in pages[:cut]],
            'page': [list(p) for p in pages[cut:cut + SIZES['page']]],
            'warmup_doc': [list(d) for d in chosen_docs[:SIZES['warmup_doc']]],
            'doc': [list(d) for d in chosen_docs[SIZES['warmup_doc']:]]}


def stable(outputs: list[dict[str, Any]]) -> bool:
    lengths = [len(o['text']) for o in outputs]
    return (all(o['finish'] == 'stop' and o['text'].count('<PAGE>') == len(o['pages']) for o in outputs)
            and max(lengths) - min(lengths) <= MAX_LENGTH_SPREAD * max(lengths))


def replace_unstable(workload: dict[str, list[list[str]]], runs: list[list[dict[str, Any]]]
                     ) -> dict[str, list[list[str]]]:
    """Swap unstable scored requests in place for stable ones that use no page of the workload."""
    seen: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for output in (o for run in runs for o in run):
        seen.setdefault(tuple(output['pages']), []).append(output)
    used = {page for group in workload.values() for request in group for page in request}
    result = dict(workload)
    for kind in ('doc', 'page'):
        size = len(workload[kind][0])
        spares = [k for k, v in sorted(seen.items()) if len(k) == size and len(v) >= MIN_REPEATS and stable(v)]
        chosen = []
        for request in workload[kind]:
            if tuple(request) not in seen:
                raise SystemExit(f'no stock run contains {request}')
            if not stable(seen[tuple(request)]):
                spare = next((k for k in spares if not used & set(k)), None)
                if spare is None:
                    raise SystemExit(f'no stable spare is left for {request}')
                used |= set(spare)
                print(f'{kind}: {request} -> {list(spare)}')
                request = list(spare)
            chosen.append(request)
        result[kind] = chosen
    return result


def main(command: str, *paths: str) -> None:
    if command == 'select':
        target, workload = Path(paths[4]), select(list(paths[:4]))
    else:
        target = Path(paths[0])
        workload = replace_unstable(json.loads(target.read_text()),
                                    [json.loads(Path(p).read_text())['outputs'] for p in paths[1:]])
    target.write_text(json.dumps(workload, indent=1) + '\n')


if __name__ == '__main__':
    main(*sys.argv[1:])
