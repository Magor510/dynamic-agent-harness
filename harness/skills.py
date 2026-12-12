"""Skill registry: a compact catalog lives in the system prompt, full bodies are loaded on demand."""
from __future__ import annotations

import difflib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from harness.tools import Tool, ToolError, ToolResult

log = logging.getLogger("harness.skills")

SKILL_HEADER = "### Skill: "
_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]*")


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str

    def render(self) -> str:
        return f"{SKILL_HEADER}{self.name}\nDescription: {self.description}\n{self.body}"


def parse_skill_file(text: str) -> Skill:
    """Parse `---\\nname: ...\\ndescription: ...\\n---\\nbody`. Raises ValueError on bad input."""
    match = re.match(r"\A---\n(.*?)\n---\n(.*)\Z", text.replace("\r\n", "\n"), re.S)
    if not match:
        raise ValueError("missing front matter")
    meta = {}
    for line in match.group(1).splitlines():
        key, separator, value = line.partition(":")
        if separator:
            meta[key.strip()] = value.strip()
    name, description = meta.get("name", ""), meta.get("description", "")
    if not _NAME_RE.fullmatch(name):
        raise ValueError(f"invalid or missing skill name {name!r}")
    if not description:
        raise ValueError("missing description")
    return Skill(name, description, match.group(2).strip())


class SkillRegistry:
    def __init__(self, skills: Iterable[Skill], errors: Iterable[str] = ()) -> None:
        self.errors = list(errors)
        self._skills: dict[str, Skill] = {}
        for skill in skills:
            if skill.name in self._skills:
                self.errors.append(f"duplicate skill name '{skill.name}' ignored")
                continue
            self._skills[skill.name] = skill
        self._skills = dict(sorted(self._skills.items()))

    @classmethod
    def from_dir(cls, directory: Path) -> "SkillRegistry":
        """Load `<directory>/<skill>/SKILL.md`. A broken file is skipped and recorded in `errors`."""
        skills, errors = [], []
        for path in sorted(Path(directory).glob("*/SKILL.md")):
            try:
                skills.append(parse_skill_file(path.read_text(encoding="utf-8")))
            except (ValueError, OSError) as exc:
                errors.append(f"{path.parent.name}: {exc}")
                log.warning("skipping skill %s: %s", path.parent.name, exc)
        return cls(skills, errors)

    def names(self) -> list[str]:
        return list(self._skills)

    def skills(self) -> list[Skill]:
        return list(self._skills.values())

    def __len__(self) -> int:
        return len(self._skills)

    def catalog_text(self) -> str:
        return "\n".join(f"- {s.name}: {s.description}" for s in self._skills.values())

    def full_text(self) -> str:
        return "\n\n".join(s.render() for s in self._skills.values())

    def search(self, query: str, limit: int = 5) -> list[Skill]:
        words = set(re.findall(r"[a-z0-9]+", query.lower()))
        scored = []
        for skill in self._skills.values():
            haystack = set(re.findall(r"[a-z0-9]+", f"{skill.name} {skill.description}".lower()))
            score = len(words & haystack)
            if score:
                scored.append((-score, skill.name, skill))
        return [skill for _, _, skill in sorted(scored)[:limit]]

    def load(self, name: str) -> str:
        skill = self._skills.get(name.strip())
        if skill is None:
            close = difflib.get_close_matches(name.strip(), self._skills, n=3, cutoff=0.5)
            hint = f" Did you mean: {', '.join(close)}?" if close else ""
            raise ToolError(f"unknown skill '{name}'.{hint} Use search_skills(query) or check the catalog.")
        return skill.render()


LAZY_SECTION_HEADER = (
    "## Skills\n"
    "Skills are specialised instructions. Only their names and one-line descriptions are listed here.\n"
    "Load the full instructions with `load_skill(name)` before using a skill; look skills up by keyword "
    "with `search_skills(query)`. Loaded skill text may be dropped when the history is compacted; "
    "call `load_skill` again if you need it.\n\nAvailable skills:\n"
)
EAGER_SECTION_HEADER = "## Skills\nFull instructions of all available skills follow.\n\n"


def render_lazy_section(registry: SkillRegistry) -> str:
    return LAZY_SECTION_HEADER + registry.catalog_text()


def render_eager_section(registry: SkillRegistry) -> str:
    return EAGER_SECTION_HEADER + registry.full_text()


def make_skill_tools(registry: SkillRegistry) -> list[Tool]:
    def search_skills(query: str) -> ToolResult:
        found = registry.search(query)
        if not found:
            return ToolResult(f"No skills match '{query}'. Try other keywords or check the catalog.")
        return ToolResult("\n".join(f"- {s.name}: {s.description}" for s in found))

    def load_skill(name: str) -> ToolResult:
        return ToolResult(registry.load(name))

    return [
        Tool("search_skills", "Search the skill catalog by keywords. Returns matching skill names and descriptions.",
             {"type": "object",
              "properties": {"query": {"type": "string", "description": "Keywords to look for."}},
              "required": ["query"]}, search_skills),
        Tool("load_skill", "Load the full instructions of a skill by its exact name.",
             {"type": "object",
              "properties": {"name": {"type": "string", "description": "Exact skill name from the catalog."}},
              "required": ["name"]}, load_skill),
    ]
