"""Write generated skills to disk as `<dir>/<name>/SKILL.md` (deterministic)."""
from __future__ import annotations

import sys
from pathlib import Path

from bench.independent.spec import ALL_SKILLS as INDEPENDENT_SKILLS
from bench.spec import ALL_SKILLS, SkillSpec

ROOT = Path(__file__).resolve().parent.parent


def write_skills(directory: Path, skills: list[SkillSpec] | None = None) -> int:
    skills = ALL_SKILLS if skills is None else skills
    for skill in skills:
        target = directory / skill.name
        target.mkdir(parents=True, exist_ok=True)
        text = f"---\nname: {skill.name}\ndescription: {skill.description}\n---\n{skill.body}\n"
        (target / "SKILL.md").write_text(text, encoding="utf-8")
    return len(skills)


if __name__ == "__main__":
    if len(sys.argv) > 1:  # python -m bench.skill_gen <dir>: the release-audit skills only
        print(f"wrote {write_skills(Path(sys.argv[1]))} skills to {sys.argv[1]}")
    else:
        print(f"wrote {write_skills(ROOT / 'skills')} skills to skills/")
        print(f"wrote {write_skills(ROOT / 'skills_independent', INDEPENDENT_SKILLS)} skills to skills_independent/")
