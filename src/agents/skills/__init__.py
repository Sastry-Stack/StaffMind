"""Governed Skill Packages (ADR-009 / 004 §3).

A *skill* is a named, versioned, governed AI capability with an explicit
autonomy ceiling, guardrails, prompt version, a resolvable implementation,
and an evaluation reference. The registry (``registry.py``) is the single
source of truth; each skill's ``SKILL.md`` package is a materialised view of
its ``SkillSpec`` (a drift lint keeps them in sync).

Honesty law (mirrors the agent registry): a skill listed here MUST resolve to
real, reachable code, and a customer-visible skill is L1+ forever — never L0.
"""

from src.agents.skills.registry import (
    SKILLS,
    SkillSpec,
    all_skill_ids,
    get_skill,
    render_skill_md,
    resolve_implementation,
)

__all__ = [
    "SKILLS",
    "SkillSpec",
    "all_skill_ids",
    "get_skill",
    "render_skill_md",
    "resolve_implementation",
]
