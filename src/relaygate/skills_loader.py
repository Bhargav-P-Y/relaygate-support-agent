"""Progressive-disclosure loader for domain-specific Agent Skills."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
_SAFE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class SkillsLoader:
    """Indexes Skill YAML frontmatter and loads full SKILL.md bodies on demand."""

    def __init__(self, skills_dir: Path) -> None:
        self.skills_dir = skills_dir.resolve()
        self._catalog: dict[str, dict[str, str]] = {}
        self._index_skills()

    def _index_skills(self) -> None:
        if not self.skills_dir.exists():
            return
        for skill_md in sorted(self.skills_dir.glob("*/SKILL.md")):
            resolved = skill_md.resolve()
            if not resolved.is_relative_to(self.skills_dir) or not resolved.is_file():
                continue
            raw = resolved.read_text(encoding="utf-8")
            match = _FRONTMATTER_RE.match(raw)
            if not match:
                continue
            try:
                meta = yaml.safe_load(match.group(1)) or {}
            except yaml.YAMLError as exc:
                raise ValueError(f"Invalid YAML frontmatter in {skill_md}: {exc}") from exc
            if not isinstance(meta, dict):
                continue
            name = str(meta.get("name") or skill_md.parent.name).strip()
            description = str(meta.get("description") or "").strip()
            if not _SAFE_NAME_RE.match(name):
                continue
            if name in self._catalog:
                raise ValueError(f"Duplicate skill name '{name}' found in {skill_md}.")
            self._catalog[name] = {
                "name": name,
                "description": description,
                "path": str(resolved),
            }

    def list_skills(self) -> list[dict[str, str]]:
        return [
            {"name": entry["name"], "description": entry["description"]}
            for entry in self._catalog.values()
        ]

    def format_catalog_prompt(self) -> str:
        lines = []
        for entry in self.list_skills():
            lines.append(f"- `{entry['name']}`: {entry['description']}")
        return "\n".join(lines)

    def load_skill(self, skill_name: str) -> str | None:
        cleaned = skill_name.strip()
        if not _SAFE_NAME_RE.match(cleaned):
            return None
        entry = self._catalog.get(cleaned)
        if entry is None:
            return None
        target = Path(entry["path"]).resolve()
        if not target.is_relative_to(self.skills_dir) or not target.is_file():
            return None
        return target.read_text(encoding="utf-8")
