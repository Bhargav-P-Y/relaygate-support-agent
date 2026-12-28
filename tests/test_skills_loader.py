from pathlib import Path

from relaygate.skills_loader import SkillsLoader

SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"


def test_lists_all_three_skills_metadata_only() -> None:
    loader = SkillsLoader(SKILLS_DIR)
    catalog = loader.list_skills()
    names = {s["name"] for s in catalog}
    assert names == {"sla-credit-triage", "incident-escalation", "deprecation-migration"}
    assert all("description" in s and s["description"] for s in catalog)


def test_loads_full_skill_on_demand() -> None:
    loader = SkillsLoader(SKILLS_DIR)
    content = loader.load_skill("sla-credit-triage")
    assert content is not None
    assert "calculate_sla_credit" in content
    assert "$500.00" in content


def test_rejects_unknown_or_path_traversal_skill_names() -> None:
    loader = SkillsLoader(SKILLS_DIR)
    assert loader.load_skill("nonexistent-skill") is None
    assert loader.load_skill("../docs/01_overview_and_tiers") is None
    assert loader.load_skill("sla-credit-triage/../../pyproject") is None
