"""Synthetic failure injection. No study is approved by these examples."""
import json

import pytest

from epistat import autopilot, branch_explorer as be, claim_check, convergence as loop, core
from epistat import environments, visual_qa, writing_audit
from epistat.model_runner import CallableRunner, ModelConfig


def row(key, role="primary", value=0.8, **changes):
    meta = dict(measure="OR", population="adults", outcome="outcome", contrast="A vs B",
                reference="B", unit="ratio", time_window="baseline", adjustment="age")
    return dict(branch_id=key, role=role, passed=True, scale="ratio", metadata=meta | changes,
                output=dict(n_total=100, estimate=value, ci_low=0.6, ci_high=1.4))


@pytest.mark.parametrize("field", be.DIMENSIONS)
def test_require_compatible_targets(field):
    primary, other = row("p"), row("s", "sensitivity", 1.1)
    assert be.compare_sensitivity(primary, other)["direction_reversed"]
    other["metadata"][field] = "RR" if field == "measure" else "different"
    assert be.compare_sensitivity(primary, other)["status"] == "not_comparable"
    del other["metadata"][field]
    assert be.compare_sensitivity(primary, other)["status"] == "not_comparable"


def test_duplicate_branches_never_run_or_replay(tmp_path):
    primary = be.BranchSpec("model", "primary", "primary", "model", scale="ratio")
    sens = be.BranchSpec("MODEL", "sensitivity", "sens", "model", scale="ratio")
    with pytest.raises(ValueError, match="Duplicate"):
        be.explore_branches([sens, primary], tmp_path / "missing", tmp_path / "out")
    assert not (tmp_path / "out").exists()
    with pytest.raises(ValueError, match="scale"):
        be.validate_branches([be.BranchSpec("p", "primary", "", "")])
    for rows in ([row("p"), row("p", "sensitivity", 1.2)], [row("p", "sensitivity"), row("p")]):
        with pytest.raises(ValueError, match="Duplicate"):
            autopilot._build_bound_packet_from_branch(dict(branches=rows), summary_sha256="f" * 64)
    with pytest.raises(ValueError, match="role"):
        be.selected_index(dict(branches=[row("s", "sensitivity")], selected_branch_id="s", decision="proceed"))
    with pytest.raises(ValueError, match="branch_id"):
        be.validate_ids(["../bad"])


def test_plot_excludes_wrong_measure(tmp_path):
    rows = [row("p"), row("s", "sensitivity", measure="RR")]
    summary = dict(branches=rows, selected_branch_id="p", decision="proceed_with_caveats")
    rec = visual_qa.render_sensitivity_forest_plot(summary, tmp_path / "plot.png")
    assert rec["plotted_branches"] == ["p"]
    with pytest.raises(ValueError, match="null"):
        visual_qa.render_sensitivity_forest_plot(summary, tmp_path / "other.png", null_value=0)


@pytest.mark.parametrize("fields", [{"ci_low": -0.2}, {"ci_high": None}, {"scale": "difference"}])
def test_invalid_primary_cannot_be_selected_or_rendered(tmp_path, monkeypatch, fields):
    p = row("p")
    p["output"].update(fields)
    monkeypatch.setattr(be.r_sandbox, "run_r_in_sandbox", lambda *a, **kw: dict(
        status="ok", code_sha256="0" * 64, output=p["output"], health_audit=dict(warnings=[], errors=[])))
    data = tmp_path / "input.csv"
    data.write_text("v\n1\n")
    spec = be.BranchSpec("p", "primary", "p", "p", r_code="fixture", scale="ratio", metadata=p["metadata"])
    assert be.explore_branches([spec], data, tmp_path / "run")["decision"] == "abandon"
    with pytest.raises(ValueError):
        be.selected_index(dict(branches=[p], decision="proceed", selected_branch_id="p"))


def test_wrong_effect_and_direction_are_not_render_ready():
    summary = dict(branches=[row("p")], branches_passed=1, branches_total=1, decision="proceed", selected_branch_id="p")
    packet, drafts = autopilot._build_bound_packet_from_branch(summary, summary_sha256="a" * 64)
    assert autopilot._score_draft(drafts, packet)["passed"]
    drafts["results.md"] += " The exposure had a higher risk ratio."
    assert not autopilot._score_draft(drafts, packet)["passed"]


def test_quote_is_not_a_review(tmp_path):
    empty = autopilot._verify_inline_claims([])
    assert not empty["all_verbatim_matched"] and empty["status"] == "not_assessed"
    matched = autopilot._verify_inline_claims([dict(quote="older", source_text="not older")])
    assert matched["status"] == "unresolved" and matched["all_verbatim_matched"]
    src, review = tmp_path / "source.json", tmp_path / "review.json"
    core.json_write(src, dict(source_id="synthetic", title="fixture", url="local",
                              access="excerpt", passages=[dict(location="a", text="example")]))
    claim = "an example"
    item = dict(claim_id="c", claim=claim, source_path=str(src), review_path=str(review))
    decision = claim_check.check_claim(src, claim)["review_template"]
    decision.update(verdict="supported", population="mock", time="baseline", reason="test fixture",
                    citations=[dict(location="a", quote="example")])
    core.json_write(review, decision)
    assert autopilot._verify_inline_claims([item])["status"] == "unresolved"
    source = core.json_read(src)
    source.update(access="full_text", metadata_verified=True, fulltext_fetched=True,
                  fulltext_read=True, doi_or_pmid="synthetic-id")
    core.json_write(src, source)
    decision["source_sha256"] = core.digest(src)
    core.json_write(review, decision)
    assert autopilot._verify_inline_claims([item])["status"] == "unresolved"
    decision.update(reviewer="current_codex", context="independent")
    core.json_write(review, decision)
    assert autopilot._verify_inline_claims([item])["status"] == "unresolved"
    decision.update(reviewer="independent_review")
    core.json_write(review, decision)
    assert autopilot._verify_inline_claims([item])["status"] == "supported"
    with pytest.raises(ValueError, match="claim_sha256"):
        autopilot._verify_inline_claims([item | {"claim": "new wording"}])
    src.write_bytes(src.read_bytes() + b" ")
    with pytest.raises(ValueError, match="source_sha256"):
        autopilot._verify_inline_claims([item])


@pytest.mark.parametrize("original,edited,code", [
    ("A组比B组高12%", "A组比B组低12%", "direction_change"),
    ("Group A higher", "Group A lower", "direction_change"),
    ("Group A higher", "Group C higher", "group_change"),
    ("OR 1.2", "RR 1.2", "measure_change"),
    ("risk higher", "risk not higher", "negation_change"),
    ("风险增加", "风险未增加", "negation_change"),
])
def test_semantic_drift(original, edited, code):
    audit = writing_audit.diagnose(edited, "observational", original=original)
    assert code in {issue["code"] for issue in audit["issues"]}


def seed(study):
    inputs = dict(data="data.csv", code="main.R", protocol="plan.md", result="result.json", manuscript="draft.md")
    for key, name in inputs.items():
        (study / name).write_text('{"estimate": 0.2}' if key == "result" else key, encoding="utf8")
    return inputs


def verdict(state, issues=None, verified=None):
    return dict(context="independent", reviewer="other", snapshot=state["snapshot"],
                decision="revise" if issues else "accept", findings=issues or {}, verified=verified or {},
                checks={k: dict(passed=True, evidence="fixture table A") for k in loop.CHECKS})


def test_repair_regression_and_reopen(tmp_path):
    state = loop.advance(tmp_path, "x", seed(tmp_path))
    first = verdict(state, {"denominator": "check analytic n"})
    state = loop.advance(tmp_path, "x", review=first)
    assert state["action"] == "repair" and len(state["history"]) == 1
    assert loop.advance(tmp_path, "x", review=first) == state
    (tmp_path / "main.R").write_text("repaired")
    assert loop.advance(tmp_path, "x")["action"] == "repair"
    assert loop.advance(tmp_path, "x")["action"] == "repair"
    core.json_write(tmp_path / "result.json", {"estimate": 0.1})
    state = loop.advance(tmp_path, "x")
    assert state["action"] == "review" and "manuscript" in state["limitations"]
    with pytest.raises(ValueError, match="independent"):
        loop.advance(tmp_path, "x", review=first)
    state = loop.advance(tmp_path, "x", review=verdict(state, {"unit": "correct unit"},
                         {"rerun": "new run", "review.denominator": "verified count"}))
    assert set(state["open"]) == {"review.unit", "limit.manuscript"}
    (tmp_path / "draft.md").write_text("reconciled")
    state = loop.advance(tmp_path, "x")
    state = loop.advance(tmp_path, "x", review=verdict(state, verified={k: "see revised table" for k in state["open"]}))
    assert state["action"] == "checked" and not state["open"] and state["formal_review_effect"] == "none"
    assert loop.advance(tmp_path, "x")["action"] == "checked"
    (tmp_path / "draft.md").write_text("modified")
    assert loop.advance(tmp_path, "x")["action"] == "review"
    (tmp_path / "plan.md").write_text("changed after analysis")
    with pytest.raises(ValueError, match="Locked"):
        loop.advance(tmp_path, "x")


def test_native_r_error_to_recovery(tmp_path):
    files = seed(tmp_path)
    del files["result"]
    (tmp_path / "data.csv").write_text("x\n1\n2\n3\n")
    code = tmp_path / "main.R"
    code.write_text('stop("deliberate failure")')
    state = loop.advance(tmp_path, "demo", files, run_r="generic")
    assert state["action"] == "repair" and state["open"]["sandbox"]
    assert loop.advance(tmp_path, "demo") == state
    code.write_text('args <- commandArgs(trailingOnly=TRUE)\nx <- read.csv(args[1])$x\nstopifnot(length(x)>0, !anyNA(x))\n'
                    'writeLines(sprintf(\'{"n_total":%d,"estimate":%f,"se":0.5,"ci_low":1,"ci_high":3}\','
                    'length(x),mean(x)),args[2])')
    state = loop.advance(tmp_path, "demo")
    assert state["action"] == "review"
    artifact = core.json_read(tmp_path / state["files"]["result"]["path"])
    assert artifact["output"]["estimate"] == 2
    result = loop.advance(tmp_path, "demo", review=verdict(state, verified={"sandbox": "R rerun OK", "limit.manuscript": "checked against new data"}))
    assert result["action"] == "checked"


def test_dry_budget_is_explicit_and_preserved(tmp_path):
    from epistat import tasks

    task = dict(id="experiment", role="quality_control", goal="challenge result", acceptance=["evidence"])
    ledger = tasks.plan_tasks(tmp_path, [task], dry_experiment=True)
    assert ledger["max_revision_rounds"] == 7
    with pytest.raises(ValueError):
        tasks.plan_tasks(tmp_path, [task], dry_experiment=True, max_revision_rounds=12)


@pytest.mark.parametrize("kind", ["sandbox", "branches"])
def test_other_script_cannot_supply_selected_result(tmp_path, kind):
    inputs = seed(tmp_path)
    common = dict(data_sha256=core.digest(tmp_path / "data.csv"))
    if kind == "sandbox":
        common.update(code_sha256="0" * 64, status="ok", raw_data_unmodified=True, health_audit={"passed": True})
    else:
        common.update(branches=[row("p") | {"code_sha256": "0" * 64}], decision="proceed", selected_branch_id="p")
    core.json_write(tmp_path / "result.json", common)
    state = loop.advance(tmp_path, "x", inputs)
    assert "script" in state["open"] and state["action"] == "repair"


def test_native_guardrails(tmp_path):
    entered = loop.advance(tmp_path, "z", seed(tmp_path), limit=1)
    for invalid in ({"reviewer": "current_codex"}, {"checks": {}}, {"decision": "unsupported"}):
        with pytest.raises(ValueError):
            loop.advance(tmp_path, "z", review=verdict(entered) | invalid)
    end = loop.advance(tmp_path, "z", review=verdict(entered, {"a": "repair"}))
    assert end["action"] == "budget_exhausted"
    assert loop.advance(tmp_path, "z")["action"] == "budget_exhausted"
    (tmp_path / "main.R").write_text("different")
    assert loop.advance(tmp_path, "z") == end


def test_wrong_receipt_or_renamed_result_cannot_unlock_review(tmp_path):
    inputs = seed(tmp_path)
    loop.advance(tmp_path, "x", inputs)
    (tmp_path / "main.R").write_text("modified")
    (tmp_path / "other.json").write_bytes((tmp_path / "result.json").read_bytes())
    assert loop.advance(tmp_path, "x", {"result": "other.json"})["action"] == "repair"
    core.json_write(tmp_path / "result.json", dict(status="ok", health_audit={"passed": True},
                                                raw_data_unmodified=True, input_sha256={"data": "bad"}))
    state = loop.advance(tmp_path, "other", inputs)
    assert "provenance" in state["open"] and state["action"] == "repair"


@pytest.mark.parametrize("initial", ["reject", "revise"])
def test_blind_rejection_or_unverified_defect_stays_open(tmp_path, initial):
    config = ModelConfig()
    env = environments.default_environments(tmp_path / "workflow/environments", config)["writing_defense"]
    calls = []

    def review(req, cfg):
        calls.append(1)
        if len(calls) == 1:
            return {"decision": initial, "actionable_comments": ["Population mismatch"]}
        return {"decision": "accept", "actionable_comments": []}

    result = environments.run_blind_review_loop(
        tmp_path, env, "test", {}, {}, author_runner=CallableRunner(config, lambda *_: {"draft": len(calls)}),
        reviewer_runner=CallableRunner(config, review), scorer=lambda out: {"passed": True}, max_rounds=4)
    assert result["closure"] == "unresolved" and "Population mismatch" in result["open_issues"]
    if initial == "reject":
        assert result["rounds_executed"] == 1 and result["stopped_reason"] == "rejected"


@pytest.mark.parametrize("stall", [False, True])
def test_review_does_not_stop_at_two_repairs(tmp_path, stall):
    config = ModelConfig()
    env = environments.default_environments(tmp_path / "workflow/environments", config)["writing_defense"]
    sent = []

    def generate(request, cfg):
        sent.append(1)
        return {"text": "same" if stall else str(len(sent))}

    def review(request, cfg):
        assert "previous_draft" not in json.dumps(request.user_payload)
        return {"decision": "accept", "actionable_comments": []}

    result = environments.run_blind_review_loop(
        tmp_path, env, "example", {}, {}, author_runner=CallableRunner(config, generate),
        reviewer_runner=CallableRunner(config, review), scorer=lambda output: {"passed": output["text"] == "5"},
        max_rounds=8)
    assert result["rounds_executed"] == (3 if stall else 5)
    assert result["closure"] == ("unresolved" if stall else "reviewed")
    assert bool(result["open_issues"]) == stall
