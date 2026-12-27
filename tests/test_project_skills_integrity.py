"""Integrity, provenance, license, link, override, and advisor checks for all project-level skills."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = ROOT / ".agents" / "skills"

EXPECTED_SKILL_DIRS = {
    "epistat-research",
    "ccfa-skills",
    "academic-paper-craft",
    "fullstack-dev-craft",
    "frontend-engineering-craft",
    "ui-design-studio",
    "impeccable",
    "taste-skill",
    "ppt-effects",
    "ppt-master",
    "open-kimi-ppt",
}

CURATED_PROVENANCE_SKILLS = [
    "ccfa-skills",
    "academic-paper-craft",
    "frontend-engineering-craft",
    "fullstack-dev-craft",
    "ui-design-studio",
]

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
MD_LINK = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)\s]*)?\)")


def _parse_frontmatter(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n") or text.startswith("---\r\n"), f"{path} missing YAML frontmatter"
    parts = re.split(r"^---\s*$", text, maxsplit=2, flags=re.MULTILINE)
    assert len(parts) == 3, f"{path} malformed YAML frontmatter delimiters"
    meta = yaml.safe_load(parts[1])
    assert isinstance(meta, dict), f"{path} frontmatter must parse to a dict"
    return meta, parts[2].strip()


def test_all_project_skills_have_valid_unique_frontmatter():
    all_subdirs = {
        p.name for p in SKILLS_DIR.iterdir()
        if p.is_dir() and not p.name.startswith(".") and p.name != "__pycache__"
    }
    assert all_subdirs == EXPECTED_SKILL_DIRS, (
        f"Project skill directory set drifted (including stray empty dirs): "
        f"missing={sorted(EXPECTED_SKILL_DIRS - all_subdirs)}, "
        f"unexpected={sorted(all_subdirs - EXPECTED_SKILL_DIRS)}"
    )

    seen_names: dict[str, str] = {}
    for skill_dir_name in sorted(all_subdirs):
        skill_md = SKILLS_DIR / skill_dir_name / "SKILL.md"
        assert skill_md.is_file(), f"Missing SKILL.md in {skill_dir_name}"
        meta, body = _parse_frontmatter(skill_md)
        name = meta.get("name")
        desc = meta.get("description")
        assert isinstance(name, str) and name.strip(), f"{skill_md} missing name"
        assert isinstance(desc, str) and len(desc.strip()) >= 20, f"{skill_md} missing meaningful description"
        assert len(body) >= 100, f"{skill_md} body unexpectedly short"
        assert name not in seen_names, f"Duplicate skill name '{name}' in {skill_dir_name} and {seen_names[name]}"
        seen_names[name] = skill_dir_name


@pytest.mark.parametrize("skill_dir_name", CURATED_PROVENANCE_SKILLS)
def test_curated_skill_provenance_hashes_and_licenses(skill_dir_name: str):
    skill_dir = SKILLS_DIR / skill_dir_name
    prov_path = skill_dir / "UPSTREAM_PROVENANCE.json"
    assert prov_path.is_file(), f"Missing UPSTREAM_PROVENANCE.json in {skill_dir_name}"
    prov = json.loads(prov_path.read_text(encoding="utf-8"))

    assert prov.get("skill_name") == skill_dir_name
    upstreams = prov.get("upstreams")
    assert isinstance(upstreams, list) and len(upstreams) >= 1
    for u in upstreams:
        assert isinstance(u.get("repo"), str) and u["repo"].startswith("https://github.com/")
        assert isinstance(u.get("commit_sha"), str) and HEX40.fullmatch(u["commit_sha"]), f"Bad commit_sha in {skill_dir_name}"
        assert isinstance(u.get("commit_date"), str) and len(u["commit_date"]) >= 10
        assert isinstance(u.get("license"), str) and ("MIT" in u["license"] or "Apache-2.0" in u["license"])

    recorded = prov.get("installed_files_sha256")
    assert isinstance(recorded, dict) and recorded

    on_disk: dict[str, str] = {}
    for p in sorted(skill_dir.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts:
            continue
        rel = p.relative_to(skill_dir).as_posix()
        if rel == "UPSTREAM_PROVENANCE.json":
            continue
        on_disk[rel] = hashlib.sha256(p.read_bytes()).hexdigest()

    assert set(recorded.keys()) == set(on_disk.keys()), (
        f"File mismatch in {skill_dir_name}: "
        f"extra_on_disk={sorted(set(on_disk) - set(recorded))}, "
        f"missing_on_disk={sorted(set(recorded) - set(on_disk))}"
    )
    for rel, expected_sha in recorded.items():
        assert HEX64.fullmatch(expected_sha), f"Invalid SHA256 format for {skill_dir_name}/{rel}"
        assert on_disk[rel] == expected_sha, f"SHA256 mismatch for {skill_dir_name}/{rel}"

    license_files = [p for p in skill_dir.glob("LICENSE-*.txt") if p.is_file()]
    assert len(license_files) >= len(upstreams), f"{skill_dir_name} must include a LICENSE-*.txt per upstream"
    for lf in license_files:
        content = lf.read_text(encoding="utf-8")
        assert len(content) > 100, f"License file too small: {lf}"
        assert ("MIT" in content) or ("Apache License" in content), f"Unrecognized license text in {lf}"


def test_vercel_subpath_mit_declarations_and_notice_consistency():
    fec_dir = SKILLS_DIR / "frontend-engineering-craft"
    prov = json.loads((fec_dir / "UPSTREAM_PROVENANCE.json").read_text(encoding="utf-8"))
    vercel_entry = next(u for u in prov["upstreams"] if "vercel-labs/agent-skills" in u["repo"])

    for ref_name in ("vercel-react-best-practices-skill.md", "vercel-composition-patterns-skill.md"):
        meta, _ = _parse_frontmatter(fec_dir / "references" / ref_name)
        assert meta.get("license") == "MIT", f"{ref_name} must explicitly declare license: MIT"

    notice = (fec_dir / "LICENSE-vercel-agent-skills-MIT.txt").read_text(encoding="utf-8")
    assert vercel_entry["commit_sha"] in notice
    assert "skills/react-best-practices/SKILL.md" in notice
    assert "skills/composition-patterns/SKILL.md" in notice


def _markdown_files_for_link_check() -> list[Path]:
    targets = [
        SKILLS_DIR / name / "SKILL.md"
        for name in ("epistat-research", "ccfa-skills", "academic-paper-craft", "frontend-engineering-craft", "fullstack-dev-craft", "ui-design-studio")
    ]
    targets.extend(sorted((SKILLS_DIR / "epistat-research" / "references").glob("*.md")))
    targets.extend(
        [
            ROOT / "docs" / "skill_modes_guide.md",
            ROOT / "docs" / "daily_workflow.md",
            ROOT / "docs" / "research_skills.md",
            ROOT / "docs" / "research_skill_advisor.md",
        ]
    )
    return targets


@pytest.mark.parametrize("md_path", _markdown_files_for_link_check(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_markdown_relative_links_resolve(md_path: Path):
    text = md_path.read_text(encoding="utf-8")
    for target in MD_LINK.findall(text):
        if target.startswith(("http://", "https://", "mailto:", "file://")):
            continue
        resolved = (md_path.parent / target).resolve()
        assert resolved.exists(), f"Broken relative link '{target}' in {md_path.relative_to(ROOT)}"


def test_skill_modes_guide_covers_all_project_skills_names_facts_and_tracks():
    guide = ROOT / "docs" / "skill_modes_guide.md"
    assert guide.is_file()
    text = guide.read_text(encoding="utf-8")
    assert "Track 1" in text and "Track 2" in text
    for skill_dir_name in sorted(EXPECTED_SKILL_DIRS):
        assert skill_dir_name in text, f"Directory '{skill_dir_name}' missing from docs/skill_modes_guide.md"
        meta, _ = _parse_frontmatter(SKILLS_DIR / skill_dir_name / "SKILL.md")
        assert meta["name"] in text, f"Frontmatter name '{meta['name']}' missing from docs/skill_modes_guide.md"
    for stage in ("idea", "literature", "protocol", "experiment", "figures", "writing", "review"):
        assert f"`{stage}`" in text, f"Stage {stage} missing from docs/skill_modes_guide.md"
    for fact in ("academic_presentation", "peer_review_rebuttal"):
        assert fact in text, f"Project advisor fact '{fact}' missing from docs/skill_modes_guide.md"


def test_new_and_upgraded_skills_retain_local_override_and_privacy_clauses():
    apc = (SKILLS_DIR / "academic-paper-craft" / "SKILL.md").read_text(encoding="utf-8")
    assert "Local Overrides" in apc
    assert "外部服务" in apc and "可执行指令" in apc
    assert "init_manuscript_state.py" in apc

    fec = (SKILLS_DIR / "frontend-engineering-craft" / "SKILL.md").read_text(encoding="utf-8")
    assert "Local Overrides" in fec
    assert "npx --yes" in fec and "vercel-react-best-practices-rules.md" in fec

    fdc = (SKILLS_DIR / "fullstack-dev-craft" / "SKILL.md").read_text(encoding="utf-8")
    assert "Local Overrides" in fdc
    assert "pip install playwright" in fdc and "gemini" in fdc and "browser" in fdc


def test_project_scoped_advisor_skills_are_available_and_bounded():
    spec = importlib.util.spec_from_file_location("advisor_check", ROOT / "scripts" / "research_skill_advisor.py")
    advisor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(advisor)

    catalog, _, _ = advisor.read_catalog(ROOT)
    project_skills = [row for row in catalog["skills"] if row.get("skill_scope") == "project"]
    project_ids = {row["id"] for row in project_skills}
    assert {"ppt-effects", "academic-paper-craft"} <= project_ids

    for row in project_skills:
        stage = row["stages"][0]
        rec = advisor.recommend(ROOT, stage, [row["fact"]])
        assert len(rec["suggestions"]) == 1
        item = rec["suggestions"][0]
        assert item["id"] == row["id"]
        assert item["status"] == "available", f"{row['id']} advisor hash mismatch or missing"
        assert item["recommendation"] == "optional_only"

    # academic-paper-craft applies to writing and review, never idea
    assert advisor.recommend(ROOT, "writing", ["peer_review_rebuttal"])["suggestions"][0]["status"] == "available"
    assert advisor.recommend(ROOT, "review", ["peer_review_rebuttal"])["suggestions"][0]["status"] == "available"
    assert advisor.recommend(ROOT, "idea", ["peer_review_rebuttal"])["suggestions"] == []


def test_ui_design_studio_offline_bm25_search_runs():
    skill_text = (SKILLS_DIR / "ui-design-studio" / "SKILL.md").read_text(encoding="utf-8")
    search_lines = [line for line in skill_text.splitlines() if "ui-design-studio\\scripts\\search.py" in line]
    assert len(search_lines) >= 5
    for line in search_lines:
        assert "-B" in line, f"Documented search.py command missing -B flag: {line}"

    script = SKILLS_DIR / "ui-design-studio" / "scripts" / "search.py"
    proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(script), "clinical table accessibility", "--domain", "ux", "-n", "2"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"ui-design-studio search.py failed: {proc.stderr}"
    assert len(proc.stdout.strip()) > 50
    assert not (script.parent / "__pycache__").exists(), "search.py should not leave __pycache__ under -B"
