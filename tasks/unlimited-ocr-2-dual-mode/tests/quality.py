"""Scores OCR output: olmOCR-bench rules and similarity to the stock server's output."""
import re
import statistics
from typing import Any
from collections.abc import Iterable

from olmocr_bench.rules import RULES
from rapidfuzz.distance import Indel

PAGE = '<PAGE>'
# A block is `<BLOCK>type<LEVELn>[x0, y0, x1, y1]<FORK>content`; <LEVELn> appears on titles only.
BLOCK = re.compile(r'<BLOCK>(\w+)(?:<LEVEL(\d)>)?\[[^\]\n]*\]<FORK>(.*?)(?=<BLOCK>|\Z)', re.DOTALL)
# Page furniture: olmOCR-bench requires it to be absent from the page text.
FURNITURE = frozenset({'header', 'footer', 'page_number'})
SPECIAL = re.compile(r'<(?:PAGE|BLOCK|FORK|MERGE|LEVEL\d)>|<\|[^|>]*\|>|<｜[^｜]*｜>')


def split_pages(text: str) -> list[str]:
    """Sections that each start with a <PAGE> marker."""
    return text.split(PAGE)[1:]


def to_markdown(section: str) -> str:
    """Plain page text of one section: furniture dropped, layout tags and boxes removed."""
    blocks = BLOCK.findall(section)
    if not blocks:
        return SPECIAL.sub('', section).strip()
    parts = [('#' * int(level) + ' ' if level else '') + SPECIAL.sub('', body).strip()
             for kind, level, body in blocks if kind not in FURNITURE]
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
    """Share of rules that hold. A page the output does not reach fails all its rules."""
    passed = total = 0
    for pages, text in zip(requests, texts, strict=True):
        sections = split_pages(text)
        for i, page in enumerate(pages):
            checks = rules.get(page, [])
            total += len(checks)
            if checks and i < len(sections):
                markdown = to_markdown(sections[i])
                passed += sum(check.run(markdown)[0] for check in checks)
    if not total:
        raise ValueError('the workload has no rules')
    return passed / total


def reference_similarity(texts: list[str], references: list[str]) -> float:
    """Mean normalized Indel similarity to the stock output, layout tags and boxes included."""
    return statistics.mean(Indel.normalized_similarity(a, b)
                           for a, b in zip(texts, references, strict=True))


def complete_fraction(requests: list[list[str]], texts: list[str], finishes: list[str]) -> float:
    """Share of requests that stopped by themselves with one section per page."""
    return statistics.mean(float(finish == 'stop' and len(split_pages(text)) == len(pages))
                           for pages, text, finish in zip(requests, texts, finishes, strict=True))
