"""Exercise the installed CCFA methods in an isolated, offline study."""
import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ".agents/skills/ccfa-skills/SKILL.md"
CASES = {
    "idea": ("ccf-idea-optimizer", "ccf-idea-reviewer"),
    "protocol": ("ccf-experiment-designer",),
    "experiment": ("ccf-experiment-designer",),
    "writing": ("ccf-paper-to-exemplar", "ccf-integrity-auditor"),
    "review": ("ccf-integrity-auditor", "ccf-paper-reviewer"),
}


def test_ccfa_list_includes_shared_skill_files(monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import research_skills as skills

    monkeypatch.setattr(sys, "argv", ["research_skills.py", "list"])
    assert skills.main() == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    row = next(item for item in rows if item["id"] == "ccfa")
    assert row["downloaded"] and row["skill_files"] == 8
    assert row["skill_files"] == len(list((ROOT / skills.STORE / "ccfa").rglob("SKILL.md")))


@pytest.fixture
def installed(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import research_skills as skills

    config = "config/research_skills.json"
    manifest = json.loads((ROOT / config).read_text(encoding="utf-8"))
    source = next(row for row in manifest["sources"] if row["id"] == "ccfa")
    for rel in (config, ADAPTER, source["curated_archive"], "third_party/research-skills/ccfa.receipt.json"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    (tmp_path / "studies/demo").mkdir(parents=True)
    skills.restore(tmp_path, manifest, only="ccfa")
    assert skills.validate_manifest(tmp_path, {"sources": [source]}, deep=True)["ok"]
    assert all(p == "LICENSE" or p.endswith(".md") for p in source["entries"])
    for spec in manifest["stages"].values():
        spec["sources"] = []  # isolate optional methods from unrelated third-party trees
        spec.pop("local_references", None)
    # Install the isolated registry in this temporary project. In-memory overrides
    # do not authorize a different set of skills than the registry on disk.
    (tmp_path / config).write_text(json.dumps(manifest), encoding="utf-8")
    return skills, manifest


@pytest.mark.parametrize("stage", CASES)
def test_selected_modules_and_single_adapter(installed, tmp_path, stage):
    skills, manifest = installed
    expected = CASES[stage]
    doc = skills.route(tmp_path, manifest, stage, "demo", [*expected, expected[0]])
    packet = json.loads(doc.with_suffix(".json").read_text(encoding="utf-8"))
    assert packet["execution_status"] == "planned" and packet["scientific_review_status"] == "UNVERIFIED"
    assert [p["entry"] for p in packet["sources"] if p["entry"].endswith("/SKILL.md")] == [
        name + "/SKILL.md" for name in expected
    ]
    assert [Path(p["path"]) for p in packet["local_references"]] == [tmp_path / ADAPTER]
    for row in packet["local_references"] + packet["sources"]:
        assert skills.sha256(Path(row["path"])) == row["sha256"]


def test_optional_adapter_fails_closed_only_when_selected(installed, tmp_path):
    skills, manifest = installed
    (tmp_path / ADAPTER).write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="Missing or changed local method"):
        skills.route(tmp_path, manifest, "review", "demo", ["ccf-integrity-auditor"])
    with pytest.raises(ValueError, match="Unknown condition"):
        skills.route(tmp_path, manifest, "figures", "demo", ["ccf-idea-reviewer"])
    assert not (tmp_path / "studies/demo/workflow").exists()
    doc = skills.route(tmp_path, manifest, "review", "demo")
    packet = json.loads(doc.with_suffix(".json").read_text(encoding="utf-8"))
    assert not packet["local_references"] and not packet["sources"]


def test_changed_original_is_rejected(installed, tmp_path):
    skills, manifest = installed
    path = tmp_path / "third_party/research-skills/ccfa/ccf-idea-reviewer/SKILL.md"
    path.write_text("modified", encoding="utf-8")
    with pytest.raises(ValueError, match="changed entry"):
        skills.route(tmp_path, manifest, "idea", "demo", ["ccf-idea-reviewer"])
    assert not (tmp_path / "studies/demo/workflow").exists()
