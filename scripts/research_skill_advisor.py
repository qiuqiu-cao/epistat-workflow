"""Recommend bounded, pinned local skill references for study stage and explicit task facts.

This reads only the advisor registry and the selected SKILL.md bytes for hashing.
It does not execute a skill, inspect study data, invoke a network, or approve science.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re

ROOT = Path(__file__).resolve().parents[1]
STAGES = frozenset({"idea", "literature", "protocol", "experiment", "figures", "writing", "review"})
REGISTRY = Path("config/research_skill_advisor.json")
HEX = re.compile(r"[a-f0-9]{64}\Z")
ID = re.compile(r"[a-z][a-z0-9_-]{0,79}\Z")


def skills_root() -> Path:
    """Resolve Codex's skills folder, without changing environment or config."""
    codex = os.environ.get("CODEX_HOME")
    return ((Path(codex) if codex else Path.home() / ".codex") / "skills").resolve()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_catalog(project: Path) -> tuple[dict, Path, str]:
    project = Path(project).resolve()
    path = (project / REGISTRY).resolve()
    if path != project / REGISTRY or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("Skill advisor registry missing or outside project")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("registry_kind") != "bounded_local_skill_advisor":
        raise ValueError("Invalid skill advisor registry schema")
    if data.get("scientific_review_status") != "UNVERIFIED" or not isinstance(data.get("skills"), list):
        raise ValueError("Advisor registry cannot approve science and requires a skills list")
    ids = set()
    for item in data["skills"]:
        if not isinstance(item, dict):
            raise ValueError("Each advisor skill must be an object")
        skill, fact = item.get("id"), item.get("fact")
        if not isinstance(skill, str) or not ID.fullmatch(skill) or skill in ids:
            raise ValueError("Invalid or duplicated advisor skill ID")
        ids.add(skill)
        if not isinstance(fact, str) or not ID.fullmatch(fact):
            raise ValueError("Invalid advisor fact")
        stages = item.get("stages")
        if (not isinstance(stages, list) or not stages or any(not isinstance(stage, str) for stage in stages)
                or len(set(stages)) != len(stages) or not set(stages) <= STAGES):
            raise ValueError("Advisor skill requires valid, unique stages")
        rel = item.get("relative_skill_path")
        if not isinstance(rel, str) or "\\" in rel or PurePosixPath(rel).is_absolute() or rel != skill + "/SKILL.md":
            raise ValueError("Advisor skill path must be its named SKILL.md under Codex or project skills")
        scope = item.get("skill_scope", "codex")
        if scope not in {"codex", "project"}:
            raise ValueError("Advisor skill_scope must be 'codex' or 'project'")
        if not isinstance(item.get("expected_sha256"), str) or not HEX.fullmatch(item["expected_sha256"]):
            raise ValueError("Advisor skill requires a pinned SHA-256")
        if item.get("role") != "complementary":
            raise ValueError("Advisor cannot replace the stage primary method")
        for field in ("purpose", "planned_output", "boundary", "deduplication"):
            if not isinstance(item.get(field), str) or not item[field].strip():
                raise ValueError("Advisor skill is missing " + field)
    return data, path, digest(path)


def available_facts(project: Path) -> list[dict]:
    catalog, _, _ = read_catalog(project)
    result = []
    for fact in sorted({row["fact"] for row in catalog["skills"]}):
        rows = [row for row in catalog["skills"] if row["fact"] == fact]
        result.append({"fact": fact, "stages": sorted({stage for row in rows for stage in row["stages"]}),
                       "skills": [row["id"] for row in rows], "purposes": [row["purpose"] for row in rows]})
    return result


def recommend(project: Path, stage: str, facts: list[str] | None = None, *, root: Path | None = None,
              international_only: bool = False) -> dict:
    """Use a bilingual default for open searches. Explicit queries ask for matching facts only."""
    if stage not in STAGES:
        raise ValueError("Unknown stage: " + str(stage))
    if facts is None:
        facts = []
    if not isinstance(facts, list) or any(not isinstance(item, str) for item in facts):
        raise ValueError("Facts must be an array of registered fact names")
    facts = list(dict.fromkeys(facts))
    catalog, registry, registry_sha = read_catalog(project)
    if international_only and "chinese_literature" in facts:
        raise ValueError("Conflicting search scope")
    default_cnki = not facts and not international_only and stage in {"idea", "literature"}
    if default_cnki:
        facts.append("chinese_literature")
    unknown = set(facts) - {row["fact"] for row in catalog["skills"]}
    if unknown:
        raise ValueError("Unknown task fact(s): " + ", ".join(sorted(unknown)))
    skill_root = Path(root).resolve() if root is not None else skills_root()
    project_skill_root = Path(project).resolve() / ".agents/skills"
    suggestions = []
    for row in catalog["skills"]:
        if row["fact"] not in facts or stage not in row["stages"]:
            continue
        scope = row.get("skill_scope", "codex")
        if scope == "project" and (root is None or (project_skill_root / row["relative_skill_path"]).exists()):
            active_root = project_skill_root
        else:
            active_root = skill_root
        candidate = (active_root / row["relative_skill_path"]).resolve()
        observed = None
        if (not candidate.is_relative_to(active_root) or candidate != active_root / row["relative_skill_path"]
                or (candidate.is_file() and candidate.stat().st_nlink != 1)
                or candidate.is_relative_to(Path(project).resolve() / "studies")):
            status = "unsafe_path"
        elif not candidate.is_file():
            status = "missing"
        else:
            observed = digest(candidate)
            status = "available" if observed == row["expected_sha256"] else "changed"
        suggestions.append({**row, "path": str(candidate), "observed_sha256": observed, "status": status,
                            "reason": "Early bilingual prior-art check" if default_cnki else "Explicit fact '" + row["fact"] + "' applies to stage '" + stage + "'",
                            "recommendation": "optional_only" if status == "available" else "unavailable_do_not_auto_use",
                            "content_review": "not_asserted", "execution_status": "planned"})
    return {"schema_version": 1, "stage": stage, "facts": facts, "skills_root": str(skill_root),
            "registry_path": str(registry), "registry_sha256": registry_sha, "suggestions": suggestions,
            "execution_status": "planned", "scientific_review_status": "UNVERIFIED",
            "automatic_execution": False, "completion_effect": "none",
            "note": "A matching hash identifies local bytes only; it does not establish reading, use, scientific quality, or permission to transmit private data."}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="List supported task facts and applicable stages")
    choose = sub.add_parser("recommend", help="Suggest optional references from explicit facts")
    choose.add_argument("--stage", required=True)
    choose.add_argument("--international-only", action="store_true")
    choose.add_argument("--fact", action="append", default=[])
    args = parser.parse_args()
    try:
        value = {"facts": available_facts(ROOT), "execution_status": "planned"} if args.action == "list" else recommend(ROOT, args.stage, args.fact, international_only=args.international_only)
        print(json.dumps(value, ensure_ascii=True, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.exit(2, "advisor error: " + str(exc) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
