"""Skill Registry honesty lint (ADR-009 / Hard Rule 9 extended to skills).

A skill listed in the registry MUST resolve to real, reachable code; its
SKILL.md package MUST be the exact materialised view of its spec (no doc
drift); a customer-visible skill MUST be L1+ forever; and any prompt_version
it advertises MUST actually exist in the source (no invented versions).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.agents.skills.registry import (
    AUTONOMY_LEVELS,
    SKILLS,
    render_skill_md,
    resolve_implementation,
)

REPO = Path(__file__).resolve().parent.parent
_KEBAB = re.compile(r"^[a-z][a-z0-9-]*$")


def test_registry_is_non_empty():
    assert SKILLS, "the skill registry must list the real AI capabilities"


@pytest.mark.parametrize("skill_id", sorted(SKILLS))
def test_skill_id_is_kebab_and_matches_key(skill_id):
    spec = SKILLS[skill_id]
    assert spec.id == skill_id, "dict key must match SkillSpec.id"
    assert _KEBAB.match(spec.id), f"skill id {spec.id!r} must be kebab-case"


@pytest.mark.parametrize("skill_id", sorted(SKILLS))
def test_implementation_resolves(skill_id):
    """The honesty law: a listed skill must resolve to real code."""
    obj = resolve_implementation(SKILLS[skill_id])
    assert obj is not None


@pytest.mark.parametrize("skill_id", sorted(SKILLS))
def test_autonomy_is_valid_and_customer_visible_is_governed(skill_id):
    spec = SKILLS[skill_id]
    assert spec.autonomy in AUTONOMY_LEVELS, f"bad autonomy {spec.autonomy!r}"
    if spec.customer_visible:
        assert spec.autonomy != "L0", (
            f"skill {spec.id!r} is customer-visible and must be L1+ forever "
            "(constitution) — never L0."
        )


@pytest.mark.parametrize("skill_id", sorted(SKILLS))
def test_prompt_version_exists_in_source(skill_id):
    """If a skill advertises a prompt_version, that exact string must appear
    somewhere in src/ — proof it's a real, current version, not invented."""
    spec = SKILLS[skill_id]
    if not spec.prompt_version:
        return
    needle = spec.prompt_version
    hit = False
    for path in (REPO / "src").rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        if needle in path.read_text(encoding="utf-8"):
            hit = True
            break
    assert hit, (
        f"skill {spec.id!r} advertises prompt_version {needle!r} but it does "
        "not appear anywhere in src/ (invented / stale version)."
    )


@pytest.mark.parametrize("skill_id", sorted(SKILLS))
def test_skill_md_package_matches_spec(skill_id):
    """SKILL.md is a materialised view of the spec — no drift permitted."""
    spec = SKILLS[skill_id]
    path = REPO / spec.package_doc
    assert path.exists(), f"missing SKILL.md package: {spec.package_doc}"
    on_disk = path.read_text(encoding="utf-8")
    assert on_disk == render_skill_md(spec), (
        f"{spec.package_doc} is out of sync with its SkillSpec — regenerate it "
        "(the SKILL.md is generated from the spec, never hand-edited)."
    )


def test_no_orphan_skill_packages():
    """Every SKILL.md under src/agents/skills/ belongs to a registered skill."""
    skills_dir = REPO / "src" / "agents" / "skills"
    for md in skills_dir.rglob("SKILL.md"):
        sid = md.parent.name
        assert sid in SKILLS, (
            f"orphan skill package {md} — no SkillSpec with id {sid!r}. "
            "Every package must map to a registered skill (honesty law)."
        )
