"""Every config field must be read by code. Fields for later phases are listed as pending.

The pending list must be empty by Phase 7. When a phase starts using a field, remove it here;
the test then checks that the code really reads it.
"""

from __future__ import annotations

import ast
import types
from pathlib import Path
from typing import Union, get_args, get_origin

from pydantic import BaseModel

from opportunity_crew.models.config import CandidateConfig, LlmConfig, SearchProfile

SRC = Path(__file__).resolve().parents[2] / "src" / "opportunity_crew"

PENDING: dict[str, int] = {
    # path: phase that will read it
    "SearchProfile.recruiters.per_run": 3,
    "SearchProfile.recruiters.allowed_public_sources": 3,
    "SearchProfile.recruiters.never": 3,
    "SearchProfile.approvals.shortlist": 5,
    "SearchProfile.approvals.documents": 5,
    "SearchProfile.approvals.send_messages": 5,
    "SearchProfile.approvals.apply": 5,
    "CandidateConfig.name": 4,
    "CandidateConfig.contact.location": 4,
    "CandidateConfig.contact.phone": 4,
    "CandidateConfig.contact.email": 4,
}


def _models_in(annotation: object) -> list[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    if get_origin(annotation) in (Union, types.UnionType) or get_args(annotation):
        return [m for arg in get_args(annotation) for m in _models_in(arg)]
    return []


def leaf_paths(model: type[BaseModel], prefix: str) -> list[str]:
    paths: list[str] = []
    for name, info in model.model_fields.items():
        nested = _models_in(info.annotation)
        if nested:
            for sub in nested:
                paths.extend(leaf_paths(sub, f"{prefix}.{name}"))
            if info.annotation is not None and type(None) in get_args(info.annotation):
                paths.append(f"{prefix}.{name}")  # optional block: reading it counts
        else:
            paths.append(f"{prefix}.{name}")
    return paths


ALL_PATHS = (
    leaf_paths(SearchProfile, "SearchProfile")
    + leaf_paths(CandidateConfig, "CandidateConfig")
    + leaf_paths(LlmConfig, "LlmConfig")
)


def attributes_read() -> set[str]:
    """Attribute names accessed in code, so comments and docstrings do not count."""
    names: set[str] = set()
    for path in SRC.rglob("*.py"):
        if path.parent.name == "models":  # declaring a field is not reading it
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names.update(node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute))
    return names


def test_pending_entries_exist() -> None:
    stale = set(PENDING) - set(ALL_PATHS)
    assert not stale, f"pending entries for fields that no longer exist: {sorted(stale)}"


def test_pending_phases_are_later() -> None:
    assert all(phase >= 3 for phase in PENDING.values())


def test_every_other_field_is_read_by_code() -> None:
    read = attributes_read()
    unread = [
        path for path in ALL_PATHS if path not in PENDING and path.rsplit(".", 1)[1] not in read
    ]
    assert not unread, f"config fields never read by code: {unread}"
