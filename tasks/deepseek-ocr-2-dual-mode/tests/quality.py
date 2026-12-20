"""Scores OCR output: olmOCR-bench rules and similarity to the stock server's output."""
import re
import statistics
from typing import Any
from collections.abc import Iterable

from olmocr_bench.rules import RULES
from rapidfuzz.distance import Indel

# A grounded block is `<|ref|>type<|/ref|><|det|>[[x0, y0, x1, y1]]<|/det|>` followed by its markdown.
BLOCK = re.compile(r'<\|ref\|>([^<\n]*)<\|/ref\|><\|det\|>\[[^\n]*?\]<\|/det\|>(.*?)(?=<\|ref\|>|\Z)', re.DOTALL)
# Page furniture, which olmOCR-bench requires to be absent. The stock server labelled no block
# this way on the 1,403 pages, so headers and footers it writes stay in the page text.
FURNITURE = frozenset({'header', 'footer', 'page_header', 'page_footer', 'page_number'})
SPECIAL = re.compile(r'<\|/?(?:ref|det|grounding)\|>|<｜[^｜]*｜>')


def to_markdown(text: str) -> str:
    """Plain page text: furniture dropped, grounding tags and boxes removed."""
    blocks = BLOCK.findall(text)
    if not blocks:
        return SPECIAL.sub('', text).strip()
    parts = [SPECIAL.sub('', body).strip() for kind, body in blocks if kind.strip() not in FURNITURE]
    return '\n\n'.join(p for p in parts if p.strip('# '))


def build_rules(rows: Iterable[dict[str, Any]]) -> dict[str, list[Any]]:
    """Rule objects by page from olmOCR-bench rows; math rows are not supported."""
    rules: dict[str, list[Any]] = {}
    for row in rows:
        cls = RULES[row['type']]
        fields = {k: v for k, v in row.items() if k in cls.__dataclass_fields__ and v is not None}
        rules.setdefault(row['pdf'], []).append(cls(**fields))
    return rules


def rule_pass_rate(requests: list[list[str]], texts: list[str], rules: dict[str, list[Any]]) -> float:
    """Share of rules that hold on the one page of each request."""
    passed = total = 0
    for pages, text in zip(requests, texts, strict=True):
        if len(pages) != 1:
            raise ValueError('every request carries exactly one page')
        checks = rules.get(pages[0], [])
        total += len(checks)
        if checks:
            markdown = to_markdown(text)
            passed += sum(check.run(markdown)[0] for check in checks)
    if not total:
        raise ValueError('the workload has no rules')
    return passed / total


def reference_similarity(texts: list[str], references: list[str]) -> float:
    """Mean normalized Indel similarity to the stock output, grounding tags and boxes included."""
    return statistics.mean(Indel.normalized_similarity(a, b)
                           for a, b in zip(texts, references, strict=True))


def complete_fraction(requests: list[list[str]], texts: list[str], finishes: list[str]) -> float:
    """Share of requests that stopped by themselves with a non-empty answer."""
    return statistics.mean(float(finish == 'stop' and bool(text.strip()))
                           for _, text, finish in zip(requests, texts, finishes, strict=True))
