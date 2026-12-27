"""Scope guards are deliberately weaker than an independent reading of all prose."""
import hashlib

import pytest

from epistat import autopilot, convergence, core, environments, estimand_audit as audit, writing_render


PRIMARY = dict(measure="RR", population="all workers", outcome="any absence",
               contrast="night vs day", reference="day", time_window="first year",
               unit="ratio", adjustment="age only")
NARROW = dict(measure="RR", population="shift workers", outcome="sick leave",
              contrast="night vs evening", reference="evening", time_window="first quarter",
              unit="ratio", adjustment="age and sex")


def example():
    return dict(
        branches_passed=1, branches_total=2, decision="pivot_narrow", selected_branch_id="eligible",
        branches=[
            dict(branch_id="planned", role="primary", passed=False, scale="ratio",
                 metadata=PRIMARY.copy(), output=None),
            dict(branch_id="eligible", role="fallback_narrow", passed=True, scale="ratio",
                 metadata=NARROW.copy(), output=dict(n_observed=87, estimate=1.2, ci_low=.85, ci_high=1.7)),
        ],
    )


@pytest.mark.parametrize("field,label,section", [
    ("population", "Population", "results"), ("outcome", "结局", "table"),
    ("contrast", "Contrast", "speech"), ("reference", "参照组", "results"),
    ("time_window", "Follow-up window", "table"), ("adjustment", "Adjusted for", "speech"),
])
def test_identical_numbers_different_context(field, label, section):
    packet, drafts = autopilot._build_bound_packet_from_branch(example(), summary_sha256="a"*64)
    name = section + ".md"
    before = drafts[name]

    def score(value):
        sentence = f"| {label} | {value} |" if section == "table" else f"- **{label}：** {value}."
        return autopilot._score_draft(drafts | {name: before + sentence}, packet)

    clean = score(NARROW[field])
    wrong = score(PRIMARY[field])
    assert clean["passed"] and not wrong["passed"]
    assert clean["unbound_digit_count"] == wrong["unbound_digit_count"] == 0
    assert name in wrong["binding_errors"][0] and field in wrong["binding_errors"][0]
    assert wrong["estimand_check"]["labels"][name][0]["line"] == len(before.splitlines())+1


def test_evidence_projection_missing_fields_and_pointer(tmp_path):
    summary = example()
    meta = summary["branches"][1]["metadata"]
    meta.update(author="hidden", notes="private", adjustment=" ", unit="ratio\nsecond line")
    path = tmp_path / "summary.json"
    core.json_write(path, summary)
    packet, _ = autopilot._build_bound_packet_from_branch(summary, summary_sha256=core.digest(path))
    selected = packet["analysis_scope"]["selected"]
    assert selected["source_sha256"] == core.digest(path)
    pointed = writing_render.resolve_json_pointer(summary, selected["source"].split("#")[1])
    assert all(pointed[k] == v for k, v in selected["fields"].items())
    assert selected["missing"] == ["unit", "adjustment"]
    assert selected["fields"]["reference"] == "evening"
    assert selected["role"] == "fallback_narrow"
    assert "hidden" not in str(packet) and "private" not in str(packet)
    bundle = environments.build_blind_envelope(tmp_path/"envelope", anonymous_output="text",
        allowed_evidence={"selected_estimand": selected}, rubric="review")
    assert bundle["envelope"]["allowed_evidence"]["selected_estimand"] == selected


def test_free_prose_is_never_automatically_verified():
    scope = audit.context(example(), "results.json", "f"*64)
    text = "The initial plan covered all workers. We included shift workers.\n"
    assert audit.inspect(text, scope) == []
    assert audit.draft_review({"results.md": text}, scope)["review"] == "independent_review_required"
    row = audit.inspect("Population: workers on shifts", scope)[0]
    assert row["status"] == "unresolved"
    assert audit.inspect("Contrast: night versus evening", scope)[0]["status"] == "same_label"
    assert audit.inspect("Contrast: evening vs. night", scope)[0]["status"] == "reversed"


def test_single_analysis_uses_no_invented_comparator():
    one = example()
    one.update(branches=one["branches"][1:], decision="proceed", branches_total=1)
    one["branches"][0]["role"] = "primary"
    del one["branches"][0]["metadata"]["reference"]
    scope = audit.context(one, "results.json", "a"*64)
    assert "reference" in scope["selected"]["missing"] and not scope["alternatives"]
    assert audit.inspect("Reference group: day", scope)[0]["status"] == "unresolved"
    assert audit.inspect("Comparison: evening versus night", scope)[0]["status"] == "reversed"


def test_check_exact_artifacts_before_closing(tmp_path):
    links = dict(protocol="plan.md", data="data.csv", result="analysis.json", code="run.R", manuscript="paper.md")
    for k, name in links.items():
        (tmp_path/name).write_text(k, encoding="utf-8")
    doc = tmp_path/"paper.md"
    doc.write_text("Population: all workers", encoding="utf-8")
    summary = example()
    summary["branches"][1]["code_sha256"] = hashlib.sha256(b"code").hexdigest()
    summary["data_sha256"] = core.digest(tmp_path/"data.csv")
    core.json_write(tmp_path/"analysis.json", summary)

    def decision(state, verified):
        return dict(context="independent", reviewer="reader", snapshot=state["snapshot"],
                    decision="accept", verified=verified,
                    checks={k: dict(passed=True, evidence="fixture") for k in state["criteria"]})

    x = convergence.advance(tmp_path, "demo", links)
    assert "other_branch" in x["limitations"]["estimand"]
    assert "shift workers" in x["limitations"]["estimand"]
    y = convergence.advance(tmp_path, "demo", review=decision(x, {"limit.pivot": "noted"}))
    assert "limit.estimand" in y["open"]
    doc.write_text("Population: shift workers", encoding="utf-8")
    with pytest.raises(ValueError):
        convergence.advance(tmp_path, "demo", review=decision(x, {}))
    z = convergence.advance(tmp_path, "demo")
    assert "other_branch" not in z["limitations"]["estimand"] and z["action"] == "review"
    ok = decision(z, {"limit.pivot": "failure retained", "limit.estimand": "paper.md line one matches"})
    assert convergence.advance(tmp_path, "demo", review=ok)["action"] == "checked"
    doc.write_bytes(b"\xff\xff")
    assert "manual review" in convergence.advance(tmp_path, "demo")["limitations"]["estimand"]


def test_unknown_reference_and_no_prose(tmp_path):
    file = tmp_path / "short.txt"
    files = {"speech": {"path": file.name}, "result": {"path": "a", "sha256": "b"}}
    file.write_text("Reference group: night", encoding="utf8")
    assert "unresolved" in audit.review_scope(tmp_path, files, example())
    assert audit.review_scope(tmp_path, {"result": files["result"]}, example()) is None


def test_compare_the_rendered_window_even_when_number_token_is_valid():
    report = example()
    report["branches"][0]["metadata"]["time_window"] = "87 days"
    packet, drafts = autopilot._build_bound_packet_from_branch(report, summary_sha256="b"*64)
    drafts["speech.md"] += "Time window: {{number:n_analytic}} days"
    scored = autopilot._score_draft(drafts, packet)
    assert not scored["passed"] and scored["unbound_digit_count"] == 0
    assert "87 days" in scored["binding_errors"][0]


@pytest.mark.parametrize("name,line", [
    ("results.md", "- **比较：** {}"),
    ("table.md", "| 比较组 | {} |"),
    ("speech.md", "Contrast: {}."),
])
def test_compact_han_contrast_direction(name, line):
    summary = example()
    summary["branches"][0]["metadata"].update(contrast="夜班组 vs 轮班组", reference="轮班组")
    summary["branches"][1]["metadata"].update(contrast="夜班组 vs 日班组", reference="日班组")
    packet, drafts = autopilot._build_bound_packet_from_branch(summary, summary_sha256="a"*64)
    for value, expected in [
        ("夜班组vs日班组", "same_label"), ("日班组vs夜班组", "reversed"),
        ("日班组VS.夜班组", "reversed"), ("日班组 vs夜班组", "reversed"),
        ("夜班组vs轮班组", "other_branch"), ("日班组与夜班组", "unresolved"),
        ("日班组vs夜班组vs轮班组", "unresolved"), ("日班组vs夜班组的子集", "unresolved"),
    ]:
        verdict = autopilot._score_draft(drafts | {name: drafts[name] + line.format(value)}, packet)
        assert verdict["unbound_digit_count"] == 0
        assert verdict["passed"] == (expected in {"same_label", "unresolved"})
        check = verdict["estimand_check"]
        assert check["review"] == "independent_review_required"
        assert [r["status"] for r in check["labels"][name]] == [expected]


def test_compact_contrast_metadata_and_word_boundaries():
    summary = example()
    chosen = summary["branches"][1]["metadata"]
    chosen.update(contrast="夜班组vs日班组", reference="日班组", outcome="甲vs乙")
    scope = audit.context(summary, "summary.json", "a"*64)
    assert audit.inspect("比较：日班组 vs 夜班组", scope)[0]["status"] == "reversed"
    assert audit.inspect("结局：甲 vs 乙", scope)[0]["status"] == "unresolved"
    assert audit.inspect("日班组vs夜班组。", scope) == []
    chosen["contrast"] = "A vs B"
    scope = audit.context(summary, "summary.json", "a"*64)
    assert audit.inspect("Contrast: BvsA", scope)[0]["status"] == "unresolved"


def test_unit_case_and_exponents_do_not_collapse():
    summary = example()
    summary["branches"][0]["metadata"]["unit"] = "m**2"
    summary["branches"][1]["metadata"]["unit"] = "M2"
    scope = audit.context(summary, "f.json", "a"*64)
    for raw, expected in [("m**2", "other_branch"), ("m2", "unresolved"), ("M2", "same_label")]:
        assert audit.inspect(f"Unit: {raw}", scope)[0]["status"] == expected


@pytest.mark.parametrize("plan,actual", [("Original plan", "Final analysis"), ("原方案", "最终分析")])
def test_report_both_populations_but_check_the_final_one(plan, actual):
    packet, drafts = autopilot._build_bound_packet_from_branch(example(), summary_sha256="a"*64)
    text = drafts["results.md"] + f"## {plan}\nPopulation: all workers\n"
    assert not autopilot._score_draft(drafts | {"results.md": text}, packet)["passed"]
    text += f"## {actual}\nPopulation: shift workers\n"
    verdict = autopilot._score_draft(drafts | {"results.md": text}, packet)
    assert verdict["passed"] and "plan_requires_review" in next(audit.review_notes(verdict["estimand_check"]))
    text += "Population: all workers\n"
    assert not autopilot._score_draft(drafts | {"results.md": text}, packet)["passed"]


@pytest.mark.parametrize("window", ["survey round 2", "第二轮随访"])
def test_projection_and_round_isolation(tmp_path, window):
    summary = example()
    summary["branches"][1]["metadata"]["time_window"] = window
    scope = audit.context(summary, "a.json", "b"*64)
    proposal = dict(estimand={"population": "workers", "notes": "private", "reviewer": "private",
                              "time_window": window, "unit": {"extra": "private"}},
                    target_population="all workers", public_health_question="sick leave",
                    alternative_explanations=["selection", {"key": "private"}])
    evidence = audit.review_evidence(proposal, scope)
    assert "private" not in str(evidence) and evidence["proposed_population"] == "all workers"
    assert scope["selected"]["fields"]["time_window"] == window
    assert evidence["selected_estimand"]["fields"]["time_window"] != window
    assert environments.build_blind_envelope(tmp_path, anonymous_output="draft", allowed_evidence=evidence,
                                             rubric="review")["audit"]["passed"]
    for question, expected in (("第二轮随访的住院率是多少？", "随访波次二的住院率是多少？"),
                               ("What was the prevalence at survey round 2?", "What was the prevalence at survey wave 2?")):
        current = audit.review_evidence(proposal | {"public_health_question": question}, scope)
        assert current["proposed_question"] == expected
        assert environments.build_blind_envelope(tmp_path, anonymous_output="draft", allowed_evidence=current,
                                                 rubric="review")["audit"]["passed"]
    for question in ("reviewer feedback on survey round 2", "第二轮随访的审稿意见", "round 2"):
        current = audit.review_evidence(proposal | {"public_health_question": question}, scope)
        with pytest.raises(ValueError, match="isolation"):
            environments.build_blind_envelope(tmp_path, anonymous_output="draft", allowed_evidence=current,
                                              rubric="review")
    for leaked in ("review round 2", "survey round 2 reviewer notes", "第二轮随访，上一轮意见"):
        scope["selected"]["fields"]["time_window"] = leaked
        with pytest.raises(ValueError, match="isolation"):
            environments.build_blind_envelope(tmp_path, anonymous_output="draft",
                                               allowed_evidence=audit.review_evidence(proposal, scope),
                                               rubric="review")


def test_sensitivity_name_cannot_replace_review_evidence(tmp_path):
    links = dict(protocol="plan", data="data", code="script.R", result="result.json", manuscript="paper.md")
    for k, name in links.items():
        (tmp_path/name).write_text("Population: all workers" if k == "manuscript" else k)
    summary = example()
    summary["branches"][1]["code_sha256"] = core.digest(tmp_path/"script.R")
    summary["data_sha256"] = core.digest(tmp_path/"data")
    for name in ("estimand", "pivot", "sensitivity.estimand"):
        summary["branches"].append(dict(role="sensitivity", passed=False, branch_id=name))
    core.json_write(tmp_path/"result.json", summary)
    notes = convergence.advance(tmp_path, "guard", links)["limitations"]
    assert "other_branch" in notes["estimand"] and "failed primary" in notes["pivot"]
    assert len(notes) == 5 and "failed" in notes["sensitivity.estimand"]
