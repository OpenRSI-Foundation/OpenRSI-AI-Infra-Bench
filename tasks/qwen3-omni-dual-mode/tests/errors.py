"""Failure types. Neither one ever leads to a reward file."""
import json
from pathlib import Path
from typing import Any


class CandidateInvalid(Exception):
    """The submitted files break the action contract."""

    def __init__(self, errors: list[dict[str, str]]) -> None:
        super().__init__(f'{len(errors)} contract violations')
        self.errors = errors


class EvaluationFailure(Exception):
    """One classified failure: candidate_invalid, candidate_runtime, incomplete or infrastructure."""

    def __init__(self, category: str, code: str, hint: str, *, condition: str = '') -> None:
        super().__init__(f'{category}/{code}: {condition or hint}')
        self.category, self.code, self.hint, self.condition = category, code, hint, condition or hint


def emit(record: dict[str, Any]) -> None:
    print(json.dumps(record, allow_nan=False, sort_keys=True), flush=True)


def authority_json(path: Path, code: str) -> dict[str, Any]:
    """Read a JSON object that belongs to the image or the Judge, never to the candidate."""
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise EvaluationFailure('infrastructure', code, 'Restore this file from the clean task package.',
                                condition=f'{path}: {type(exc).__name__}') from None
    if not isinstance(value, dict):
        raise EvaluationFailure('infrastructure', code, 'Restore this file from the clean task package.',
                                condition=f'{path}: must be a JSON object')
    return value
