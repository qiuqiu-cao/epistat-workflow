"""Exercise public argument parsers against disposable studies, without external runners or real ledgers."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from epistat import autopilot, branch_explorer, cli, core, environments, feasibility, r_sandbox, visual_qa, writing_render


@pytest.fixture
def pair(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    for owner in ("alpha", "beta"):
        study = root / "studies" / owner
        for name in ("data", "protocol", "figures", "drafts"):
            (study / name).mkdir(parents=True)
        (study / "data/table.csv").write_text("x\n1\n")
        (study / "trial.R").write_text("# placeholder")
        (study / "drafts/results.md").write_text("draft")
        (study / "figures/demo.png").write_bytes(b"fixture")
        core.json_write(study / "protocol/plan.json", {})
        core.json_write(study / "packet.json", {})
    monkeypatch.setattr(core, "ROOT", root)
    monkeypatch.setattr(core, "STUDIES", root / "studies")
    monkeypatch.setattr(cli, "ROOT", root)
    return root, root / "studies/alpha", root / "studies/beta"


def invoke(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["epistat", *map(str, args)])
    try:
        cli.main()
    except SystemExit as stopped:
        return stopped.code
    return 0


def stop(*args, **kwargs):
    pytest.fail("Unexpected analysis, render or execution")


@pytest.mark.parametrize("path", [
    "studies/beta/workflow/dry/x/current.json", "studies/beta/draft.json", "studies/alpha/data/raw/x.xpt",
    "studies/alpha/protocol/reviews/x/review.json", "studies/alpha/workflow/verification/result.json",
    "studies/alpha/figures/demo.png", "src/epistat/engine.py",
])
def test_visual_exports_never_replace_evidence_inputs_or_other_projects(pair, monkeypatch, path):
    root, first, _ = pair
    output = root / path
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"protected")
    monkeypatch.setattr(visual_qa, "audit_figure_programmatic", lambda *a, **kw: {"passed": True})
    assert invoke(monkeypatch, "visual-qa", "--image", first / "figures/demo.png", "--out", output) != 0
    assert output.read_bytes() == b"protected"
    assert not list(output.parent.glob(".write-*"))


def test_visual_folder_rejects_escape_and_protects_matched_inputs(pair, monkeypatch):
    _, first, second = pair
    monkeypatch.setattr(visual_qa, "audit_figure_programmatic", lambda *a, **kw: {"passed": True})
    base = ["visual-qa", "--dir", first / "figures"]
    assert invoke(monkeypatch, *base, "--glob", "../../beta/figures/*.png") != 0
    assert invoke(monkeypatch, *base, "--out", first / "figures/demo.png") != 0
    assert invoke(monkeypatch, *base, "--out", second / "new/qa.json") != 0
    assert not (second / "new").exists()
    target = first / "figures/check.json"
    assert invoke(monkeypatch, *base, "--out", target) == 0
    assert core.json_read(target)["images_checked"] == 1


def test_topic_checks_require_consistent_inputs_and_protect_them(pair, monkeypatch):
    _, first, second = pair
    data, plan = first / "data/table.csv", first / "protocol/plan.json"
    foreign = second / "protocol/plan.json"
    monkeypatch.setattr(feasibility, "check_topic_feasibility", lambda *a, **kw: {"tested": True})
    monkeypatch.setattr(feasibility, "compare_proposal_pair", lambda *a, **kw: {"tested": True})
    for flags in (["single", "--proposal", foreign], ["single", "--proposal", plan, "--dictionary", foreign],
                  ["pair", "--proposal-a", plan, "--proposal-b", foreign]):
        assert invoke(monkeypatch, "topic-check", *flags, "--data", data) != 0
    base = ["topic-check", "single", "--proposal", plan, "--data", data, "--out"]
    for out in (plan, data, second / "check.json", first / "data/raw/overwrite.json"):
        assert invoke(monkeypatch, *base, out) != 0
    assert not (first / "data/raw").exists() and not (second / "check.json").exists()
    assert core.json_read(plan) == {} and data.read_text() == "x\n1\n"
    assert invoke(monkeypatch, *base, first / "check.json") == 0


@pytest.mark.parametrize("switch", ["--primary", "--sens", "--fallback", "--estimand", "--spec", "nested"])
def test_branch_paths_checked_before_script_is_read(pair, monkeypatch, switch):
    _, first, second = pair
    other = second / ("protocol/plan.json" if switch in ("--spec", "--estimand") else "trial.R")
    spec = first / "policy.json"
    core.json_write(spec, {"branches": [{"branch_id": "test", "role": "primary", "r_script": str(other)}]})
    cmd = ["branch-explore", "--data", first / "data/table.csv", "--scale", "difference", "--out-dir", first / "out"]
    if switch == "nested":
        cmd.extend(["--spec", spec])
    else:
        if switch != "--primary":
            cmd.extend(["--primary", first / "trial.R"])
        cmd.extend([switch, other])
    original = Path.open

    def checked(path, *a, **kw):
        if path == other:
            pytest.fail("Foreign script or specification was read")
        return original(path, *a, **kw)

    monkeypatch.setattr(Path, "open", checked)
    monkeypatch.setattr(branch_explorer, "explore_branches", stop)
    assert invoke(monkeypatch, *cmd) != 0
    assert not (first / "out").exists()


@pytest.mark.parametrize("action", ["r-script", "domain", "config", "draft", "against", "envelope", "task", "import", "export", "radar", "claim"])
def test_other_inputs_cannot_override_the_selected_study(pair, monkeypatch, action):
    _, first, second = pair
    data, plan, foreign = first / "data/table.csv", first / "protocol/plan.json", second / "protocol/plan.json"
    cfg = second / "config.json"
    core.json_write(cfg, {"branches": [], "study_id": "alpha", "title": "test", "proposal": {}, "data_csv": str(data)})
    monkeypatch.setattr(r_sandbox, "run_r_in_sandbox", stop)
    monkeypatch.setattr(autopilot, "build_provider_config", stop)
    monkeypatch.setattr(subprocess, "run", stop)
    monkeypatch.setattr(environments, "build_blind_envelope", stop)
    monkeypatch.setattr(cli, "_resolve_study", lambda name: (first, {}))
    commands = {
        "r-script": ["r-sandbox", "run", "--script", second / "trial.R", "--data", data],
        "domain": ["domain-estimate", "--data", data, "--spec", foreign],
        "config": ["autopilot", "run", "--out-dir", first / "out", "--config", cfg],
        "draft": ["manuscript", "evidence", "alpha", "--draft", second / "drafts/results.md"],
        "against": ["manuscript", "evidence", "alpha", "--draft", first / "drafts/results.md",
                    "--against", second / "drafts/results.md"],
        "envelope": ["blind-envelope", "build", "--submission", plan, "--evidence", foreign,
                     "--env", environments.ENV_IDS[0], "--out-dir", first / "out"],
        "task": ["task", "plan", "alpha", "--input", foreign],
        "import": ["import-document", "alpha", second / "brief.pdf", "--source", "test"],
        "export": ["export", "alpha", "--input", foreign, "--preview"],
        "radar": ["radar", "query-plan", "--facets", foreign, "--output", first / "out"],
        "claim": ["claim-check", "--source", plan, "--claim", "test", "--review", foreign],
    }
    original = Path.open

    def watched(path, *a, **kw):
        if path.is_relative_to(second) and path != cfg:
            pytest.fail("Read foreign study material")
        return original(path, *a, **kw)

    monkeypatch.setattr(Path, "open", watched)
    assert invoke(monkeypatch, *commands[action]) != 0
    assert not (first / "out").exists()


@pytest.mark.parametrize("other", ["--packet", "--figure", "--caveats-json", "--drafts", "--manifest",
                                   "--out", "--study", "managed"])
def test_writing_render_scopes_every_file_before_render(pair, monkeypatch, other):
    _, first, second = pair
    monkeypatch.setattr(core, "resolve_study", lambda name: (core.study_path(name), {}))
    monkeypatch.setattr(writing_render, "validate_packet", stop)
    monkeypatch.setattr(writing_render, "build_packet_from_manifest", stop)
    args = {"--packet": first / "packet.json", "--drafts": first / "drafts", "--figure": first / "figures/demo.png",
            "--caveats-json": first / "protocol/plan.json", "--out": first / "out"}
    if other == "--study":
        args[other] = "beta"
    elif other == "managed":
        args["--out"] = first / "data/raw/output"
    elif other == "--manifest":
        del args["--packet"]
        args.update({"--manifest": second / "packet.json", "--study": "alpha"})
    else:
        args[other] = second / args[other].relative_to(first)
    assert invoke(monkeypatch, "writing-render", "render", "--latex",
                  *(item for pair in args.items() for item in pair)) != 0
    assert not (first / "out").exists() and not (second / "out").exists()


def test_project_details_are_read_only_even_for_a_single_task(pair, monkeypatch, capsys):
    root, _, _ = pair
    ledger = root / "workflow/tasks/ledger.json"
    core.json_write(ledger, {"schema_version": 1, "revision": 3, "study_id": root.name, "study_root": str(root),
                             "tasks": {"read": {"state": "accepted", "depends_on": []},
                                       "check": {"state": "planned", "depends_on": ["read"]}}})
    before = ledger.read_bytes()
    for args in ([], ["check"]):
        assert invoke(monkeypatch, "task", "status", "project", *args) == 0
        view = json.loads(capsys.readouterr().out)
        assert view["read_only"] and view["freshness"] == "recorded_only"
        assert len(view["tasks"]) == (1 if args else 2)
        assert view["tasks"]["check"]["blocked_by"] == []
    assert invoke(monkeypatch, "task", "plan", "project") != 0
    assert ledger.read_bytes() == before and list(ledger.parent.iterdir()) == [ledger]
