"""Original synthetic declarations. No patient records, real findings or external services."""
from __future__ import annotations

import json
import pytest
from epistat import core, manuscript
from epistat import paper_review as r
from epistat import paper_workshop as w

TXT = """# 合成材料
## 摘要
比较甲乙。RR=1.20 (95% CI 1.01–1.40)。
## 引言
研究甲乙的差异。
## 方法
比较两组比例。
## 结果
表1。RR=1.20 (95% CI 1.01–1.40)。
## 讨论
观察的差异可能源于选择过程。
## 结论
仅限当前样本。
"""
KEYS = ["case.point", "case.lower", "case.upper"]


@pytest.fixture()
def loc(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "ROOT", tmp_path)
    monkeypatch.setattr(core, "STUDIES", tmp_path / "studies")
    folder = tmp_path / "studies/alpha/manuscript"
    folder.mkdir(parents=True)
    write(folder, TXT)
    return folder


def write(folder, text):
    (folder / "current.md").write_text(text, encoding="utf8")


def save(folder, notes, name="current.json"):
    (folder / name).write_text(json.dumps(notes, ensure_ascii=False), encoding="utf8")
    return "manuscript/" + name


def review(**kwargs):
    return w.workshop("alpha", draft="manuscript/current.md", design="observational", **kwargs)


def annotations(**kwargs):
    record = review(seed=True, **kwargs)
    record["argument"].update(bias="未测因素方向不定", limit="仅限纳入者")
    record["displays"] = [dict(id="T1", claim="组间比较", source=KEYS[0])]
    record["review"].update(
        claims=[dict(id="C1", role="primary", at=dict(abstract=3, introduction=5, methods=7,
                     results=9, discussion=11, conclusion=13), fields=KEYS.copy(), displays=["T1"])],
        comparisons=[dict(id="A1", claim="C1", identifier="PMID:111", location="测试页",
                          relation="increment", difference="条件不同", falsifier="方向相同")],
        mechanisms=[dict(id="M1", claim="C1", line=11, prediction="higher", rival="lower",
                         observed="higher", test="预设比较", basis="测试结果")])
    return record


def codes(report):
    return {a["code"] for a in report["critical_review"]["actions"]}


def evidence(monkeypatch, values=(1.2, 1.01, 1.4)):
    monkeypatch.setattr(w.paper_evidence, "evidence", lambda *a, **kw: dict(
        status="exploratory_only", facts={k: dict(value=v, case="case", unit="") for k, v in zip(KEYS, values)}))


@pytest.mark.parametrize("text,signal", [
    ("RR=1.2 (95% CI 1.0–1.4), significantly higher.", "precision_conflict"),
    ("风险差为−0.1（95%置信区间−0.2至0.0）显著降低。", "precision_conflict"),
    ("OR=0.9 (95% CI -0.2 to 1.2).", "interval_order"),
    ("HR 0.9 (95% CI 1.1–0.74).", "interval_order"),
    ("RD=0.4 (95% CI 0.2–0.3).", "point_outside"),
    ("两组差异无统计学意义，因此等效。", "equivalence"),
    ("两组差异证实了该机制。", "mechanism_assertion"),
    ("RR 0.9 (95% CI 0.8–1.04), not significantly lower.", None),
    ("HR 0.8 (95% CI 0.6–0.9), significantly lower.", None),
    ("MD 1.1 (95% CI 0.8–1.4), significantly higher.", None),
    ("RD=-0.03 (95% CI -0.05 to -0.01), significantly lower.", None),
    ("RR 1.1 (95% CI 0.98–1.3). The second effect was significantly higher.", None),
    ("未证实机制，也不能得出等效结论。", None),
])
def test_scale_and_semantic_controls(loc, text, signal):
    write(loc, "## 结果\n" + text + "\n## 参考文献\nHR 0.9 (95% CI 1.1–0.82).")
    rep = review()
    assert codes(rep) - {"no_main"} == ({signal} if signal else set())
    if signal:
        assert rep["critical_review"]["actions"][0]["line"] == 2
    assert rep["scientific_approval"] == "UNVERIFIED"


def test_no_paper_no_facts_no_upload(loc):
    report = w.workshop("alpha")
    assert report["critical_review"]["first"] == []
    assert report["evidence_status"] == "blocked" and not report["sent"]
    report = review(notes=save(loc, annotations()))
    assert {"source_missing", "figure_gap"} <= codes(report)
    assert all(k not in report["gemini_questions"] for k in KEYS + ["RR=1.20", "甲乙", "PMID:111"])


@pytest.mark.parametrize("values,expect", [
    ((1.204, 1.009, 1.40), None),
    ((1.20, 1.02, 1.40), "source_conflict"),
    ((1.20, 1.01, 1.42), "source_conflict"),
    ((1.21, 1.01, 1.40), "source_conflict"),
    ((1.2, 1.01, None), "source_missing"),
    ((True, 1.01, 1.40), "source_missing"),
    ((1.2, 1.01), "source_missing"),
])
def test_field_checks_do_not_grant_approval(loc, monkeypatch, values, expect):
    evidence(monkeypatch, values)
    report = review(notes=save(loc, annotations()))
    assert codes(report) == ({expect} if expect else set())
    assert report["critical_review"]["novelty"] == "UNVERIFIED" and report["critical_review"]["no_signoff"]
    assert report["scientific_approval"] == "UNVERIFIED"


@pytest.mark.parametrize("edit", ["RR=1.02", "OR=1.20", "RR=1.20 (90% CI 1.01–1.40)"])
def test_same_claim_across_sections(loc, edit):
    write(loc, TXT.replace("RR=1.20 (95% CI 1.01–1.40)", edit if "CI" in edit else edit + " (95% CI 1.01–1.40)", 1))
    result = review(notes=save(loc, annotations()))
    assert result["revision_needed"]
    pair = next(i for i in result["critical_review"]["first"] if i["code"] == "claim_drift")
    assert pair["line"] == 3 and pair["linked_line"] == 9
    assert "第 9 行" in result["gemini_questions"]


def test_distinct_analyses_require_links(loc):
    write(loc, TXT.replace("表1。", "表1。RR=1.6 (95% CI 1.4–2.0)。"))
    assert "claim_drift" not in codes(review())
    assert "ambiguous_effect" in codes(review(notes=save(loc, annotations())))


def test_novelty_scope_and_primary_path(loc):
    write(loc, TXT.replace("研究甲乙", "首次研究甲乙"))
    obj = annotations()
    x = obj["review"]
    x["comparisons"][0].update(relation="answered", location="")
    del x["claims"][0]["at"]["methods"]
    report = review(notes=save(loc, obj))
    assert {"already_answered", "redundant_priority", "comparison_gap", "broken_path"} <= codes(report)
    assert report["critical_review"]["first"][0]["priority"] == 1
    assert len(report["critical_review"]["first"]) == 3
    x["claims"][0]["role"] = "exploratory"
    assert {"no_main", "exploratory_lead"} <= codes(review(notes=save(loc, obj)))


@pytest.mark.parametrize("pred,other,result,match", [
    ("higher", "higher", "higher", "no_discrimination"),
    ("higher", "lower", "lower", "counterprediction"),
    ("higher", "lower", "uncertain", "no_test"),
    ("higher", "lower", "untested", "no_test"),
    ("higher", "lower", "same", "counterprediction"),
    ("uncertain", "lower", "same", "no_test"),
])
def test_discriminating_tests(loc, pred, other, result, match):
    obj = annotations()
    obj["review"]["mechanisms"][0].update(prediction=pred, rival=other, observed=result)
    out = review(notes=save(loc, obj))
    assert match in codes(out)
    if match != "counterprediction":
        assert "counterprediction" not in codes(out)
    assert "测试结果" not in out["gemini_questions"]


def test_missing_observation_cannot_be_promoted(loc):
    obj = annotations()
    obj["review"]["mechanisms"][0].update(basis="", observed="lower")
    out = review(notes=save(loc, obj))
    assert "no_test" in codes(out) and "counterprediction" not in codes(out)


@pytest.mark.parametrize("group,patch", [
    ("claims", dict(at={"results": 3})), ("claims", dict(at={"methods": True})),
    ("claims", dict(fields=["x"])), ("claims", dict(fields=["x", "x", "x"])),
    ("claims", dict(id="A/B")), ("claims", dict(approved=True)),
    ("claims", dict(role="verified")), ("mechanisms", dict(observed="yes")),
    ("mechanisms", dict(line=9)), ("mechanisms", dict(claim="C2")),
    ("comparisons", dict(location="a\nb")), ("comparisons", dict(relation="verified")),
])
def test_invalid_anchors_and_decisions(loc, group, patch):
    obj = annotations()
    obj["review"][group][0].update(patch)
    with pytest.raises(ValueError):
        review(notes=save(loc, obj))


def prior(loc, first):
    (loc / "prior.md").write_bytes((loc / "current.md").read_bytes())
    return {"against": "manuscript/prior.md", "prior_notes": save(loc, first, "prior.json")}


def test_existing_seeds_with_no_review_still_load(loc):
    first = review(seed=True)
    del first["review"]
    args = prior(loc, first)
    second = review(seed=True, **args)
    del second["review"]
    report = review(notes=save(loc, second), **args)
    assert not report["history_gaps"]
    assert report["origin_review"]["status"] == "incomplete"


def test_rebuttal_requires_changed_lines_or_reason_for_defence(loc):
    first = annotations()
    first["concerns"] = [dict(id="R1", location="结果", issue="缺少依据", criterion="核第一行")]
    args = prior(loc, first)
    second = review(seed=True, **args)
    second["concerns"][0]["response"] = "已修改"
    second["review"]["replies"] = [dict(id="R1", lines=[9], action="change", basis="PRIVATE")]
    report = review(notes=save(loc, second), **args)
    assert {"lost_claim", "unchanged_reply"} <= codes(report)
    assert report["critical_review"]["replies"][0]["status"] == "unchanged_text"
    assert "PRIVATE" not in report["gemini_questions"]
    second["review"]["replies"][0]["action"] = "defend"
    out = review(notes=save(loc, second), **args)
    assert out["critical_review"]["replies"][0]["status"] == "check_defence"
    assert out["concerns"][0]["status"] == "independent_recheck"
    second["review"]["replies"][0]["action"] = "defer"
    assert "reply_gap" in codes(review(notes=save(loc, second), **args))
    second["review"]["replies"][0]["id"] = "R99"
    with pytest.raises(ValueError):
        review(notes=save(loc, second), **args)


def test_raw_note_edit_breaks_parent_link(loc):
    first = annotations()
    args = prior(loc, first)
    second = annotations(**args)
    first["review"]["mechanisms"][0]["observed"] = "lower"
    save(loc, first, "prior.json")
    with pytest.raises(ValueError, match="history mismatch"):
        review(notes=save(loc, second), **args)


def test_removal_or_insertion_does_not_prove_human_rewrite(loc):
    write(loc, "## 讨论\n一段。\n\n一段。\n\n其他。")
    first = review(seed=True)
    first["origins"] = dict(zip(first["origins"], ["generated", "generated", "author"]))
    args = prior(loc, first)
    write(loc, "## 讨论\n一段。\n\n其他。\n\n新段。")
    second = review(seed=True, **args)
    second["origins"] = dict(zip(second["origins"], ["generated", "author", "unknown"]))
    result = review(notes=save(loc, second), **args)
    src = result["origin_review"]
    assert src["generated_removed_or_changed"] == [4]
    assert src["sections"]["discussion"]["generated"] == 3
    assert src["status"] == "incomplete"
    assert "不能证明" in w.render(result)
    assert "不能比较" in result["author_work"]["comparison"]


@pytest.mark.parametrize("words,expected", [(6, "within_declared_length_only"),
                                              (7, "over_preference"), (9, "over_limit")])
def test_separate_preference_from_limit(loc, words, expected):
    write(loc, "## Abstract\n**Question:** Test\nMethods: study\nConclusion: " + "answer " * (words - 5))
    note = review(seed=True)
    note["journal"].update(abstract_limit=8, unit="words", headings=["Question", "Methods", "Conclusion"])
    note["review"]["preferred_words"] = 6
    result = review(notes=save(loc, note))
    assert result["journal"]["count"] == words
    assert result["journal"]["length"] == expected
    assert "journal_structure" not in codes(result)
    assert ("journal_soft" in codes(result)) == (words == 7)
    assert ("journal_hard" in codes(result)) == (words == 9)
    assert result["journal"]["source_status"] == "user_declared_only"


def test_not_eligible_for_english_limit_or_unknown_preference(loc):
    obj = review(seed=True)
    obj["journal"].update(abstract_limit=25, unit="words")
    obj["review"]["preferred_words"] = 20
    assert review(notes=save(loc, obj))["journal"]["length"] == "not_assessed"
    obj["review"]["preferred_words"] = True
    with pytest.raises(ValueError):
        review(notes=save(loc, obj))


def test_heading_order_empty_duplicate_and_terms_not_in_references(loc):
    write(loc, "## 摘要\n结论：字样。\n方法：\n方法：说明。\n目标：文字。\n## 参考文献\n字样。")
    obj = review(seed=True)
    obj["journal"].update(headings=["目标", "方法", "结论"])
    obj["review"]["terms"] = [dict(id="T1", preferred="目标词", variant="字样")]
    out = review(notes=save(loc, obj))
    assert {"term_variant", "journal_structure"} <= codes(out)
    assert len([x for x in out["critical_review"]["actions"] if x["code"] == "term_variant"]) == 1
    for msg in ["重复标签", "空栏目", "次序"]:
        assert msg in w.render(out)
    assert "目标词" not in out["gemini_questions"]


def test_cli_never_transfers_annotations_and_surfaces_conflict(loc, capsys):
    write(loc, TXT.replace("RR=1.20", "RR=1.01", 1))
    obj = annotations()
    obj["review"]["comparisons"][0].update(difference="![PRIVATE](https://example.org/image)")
    path = save(loc, obj)
    before = {f.name: f.read_bytes() for f in loc.iterdir()}
    opts = ["workshop", "alpha", "--draft", "manuscript/current.md", "--design", "observational", "--notes", path]
    assert manuscript.main(opts) == 1
    md = capsys.readouterr().out
    assert "优先核查" in md and "![PRIVATE]" not in md
    assert manuscript.main([*opts, "--json"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert not out["sent"] and "PRIVATE" not in out["gemini_questions"]
    assert {f.name: f.read_bytes() for f in loc.iterdir()} == before


def test_structured_abstract_subheadings():
    labels, issues = r._structure("## 摘要\n### 目的\n一。\n### 结果\n二。\n## 方法\n目的：字。", ["目的", "结果"])
    assert [x["line"] for x in labels] == [2, 4] and not issues


@pytest.mark.parametrize("text", [
    "RR 1.20 (95% CI 0.93–1.34)，组间未见显著降低。",
    "RR 1.00 (95% CI 0.88–1.24)，差异并非显著降低。",
    "OR 1.25 (95% CI 0.89-1.64) was not statistically significant.",
    "本研究无法证实该机制。结果并不能说明两者等效。",
    "This was not the first study to report that observation.",
])
def test_negated_conclusions(loc, text):
    write(loc, "## 讨论\n" + text)
    assert not codes(review()) & {"precision_conflict", "equivalence", "mechanism_assertion", "priority_check"}


def test_multiple_effects_same_sentence_require_disambiguation(loc):
    write(loc, "## Results\nRR 1.1 (95% CI 0.9–1.3), RR 1.5 (95% CI 1.4–1.6) significantly higher.")
    assert codes(review()) == {"ambiguous_effect"}


def test_rounding_requires_a_check_without_claiming_contradiction(loc):
    write(loc, TXT.replace("1.20", "1.203", 1))
    report = review(notes=save(loc, annotations()))
    assert "rounding_review" in codes(report) and "claim_drift" not in codes(report)
    write(loc, TXT.replace("1.01", "1.0", 1))
    assert "claim_drift" in codes(review(notes=save(loc, annotations())))


def test_reflow_across_multiple_blocks_requires_author_review(loc):
    text = "旧稿中有一整段声明为工具起草的例句需要回来核查。"
    write(loc, "## 讨论\n" + text)
    first = review(seed=True)
    first["origins"] = dict.fromkeys(first["origins"], "generated")
    args = prior(loc, first)
    write(loc, "## 讨论\n" + text[:12] + "\n\n" + text[12:])
    other = review(seed=True, **args)
    other["origins"] = dict.fromkeys(other["origins"], "author")
    result = review(notes=save(loc, other), **args)
    assert result["revision_needed"] and result["author_attention"] == [2, 4]
    assert result["origin_review"]["status"] == "incomplete"
    assert result["authorship"]["declared_generated_share"] is None
    assert "不能比较" in result["author_work"]["comparison"]
    assert "拆段" in w.render(result)


def test_deleting_a_primary_claim_is_visible_after_two_returns(loc):
    first = annotations()
    args = prior(loc, first)
    write(loc, TXT.replace("研究甲乙", "再研究甲乙"))
    second = review(seed=True, **args)
    assert "lost_claim" in codes(review(notes=save(loc, second), **args))
    args = prior(loc, second)
    write(loc, TXT.replace("研究甲乙", "又研究甲乙"))
    third = review(seed=True, **args)
    assert "lost_claim" in codes(review(notes=save(loc, third), **args))
    third["history"]["primary_claims"] = []
    with pytest.raises(ValueError, match="history"):
        review(notes=save(loc, third), **args)


def test_wrong_table_source_does_not_pass_as_same_claim(loc, monkeypatch):
    def evidence_stub(*a, **kw):
        facts = dict(zip(KEYS, [{"value": n} for n in (1.20, 1.01, 1.40)]))
        return dict(status="exploratory_only", facts={**facts, "other.point": {"value": 1.20}})

    monkeypatch.setattr(w.paper_evidence, "evidence", evidence_stub)
    rec = annotations()
    rec["displays"][0]["source"] = "other.point"
    rep = review(notes=save(loc, rec))
    assert "figure_gap" in codes(rep)


def test_specific_objections_outrank_a_duplicate_generic_warning(loc):
    args = prior(loc, annotations())
    write(loc, TXT.replace("1.20", "1.11", 1).replace("研究甲乙", "首次研究甲乙"))
    note = annotations(**args)
    note["review"]["mechanisms"][0]["observed"] = "lower"
    note["review"]["comparisons"][0]["relation"] = "answered"
    report = review(notes=save(loc, note), **args)
    assert "rewrite" in codes(report)
    assert {x["code"] for x in report["critical_review"]["first"]} == {
        "claim_drift", "redundant_priority", "counterprediction"}
    assert "预测不符" in report["gemini_questions"]


@pytest.mark.parametrize("phrase", [
    "RR 0.86 (95% CI 0.74–0.92), significantly higher.",
    "OR 1.70 (95% CI 1.10 to 2.40), significantly lower.",
    "RD=−0.2（95%置信区间 −0.3 至 −0.1），风险显著升高。",
    "风险比为1.7（95%置信区间 1.11至2.01），风险降低。",
])
def test_direct_reverse_direction(loc, phrase):
    write(loc, "## Results\n" + phrase)
    rep = review()
    assert "direction_conflict" in codes(rep) and rep["revision_needed"]


@pytest.mark.parametrize("phrase", [
    "RR 0.86 (95% CI 0.74–0.92), significantly lower.",
    "OR 1.70 (95% CI 1.10 to 2.40), not significantly lower.",
    "RR 0.86 (95% CI 0.74–0.92). In the other comparison, risk was higher.",
    "RR 0.86 (95% CI 0.74–0.92), significantly higher in the reference group.",
    "RR 0.86 (95% CI 0.74–0.92)，对照组风险显著升高。",
    "RD=−0.2（95%置信区间 −0.3 至 −0.1），风险未见显著升高。",
    "RR 0.86 (95% CI 0.74–0.92), OR 1.7 (95% CI 1.05 to 2.3), significantly higher.",
])
def test_direction_not_automatic_when_reversed_or_unclear(loc, phrase):
    write(loc, "## Results\n" + phrase)
    assert "direction_conflict" not in codes(review())


def test_split_generation_suspicion_survives_another_round(loc):
    write(loc, "## 讨论\nThe early sample was incomplete. The later sample was larger.")
    first = review(seed=True)
    first["origins"] = dict.fromkeys(first["origins"], "generated")
    args = prior(loc, first)
    write(loc, "## 讨论\nThe early sample was incomplete.\n\nThe later sample was larger.")
    for _ in range(2):
        obj = review(seed=True, **args)
        obj["origins"] = dict.fromkeys(obj["origins"], "author")
        rep = review(notes=save(loc, obj), **args)
        assert rep["authorship"]["counts"]["author"] == 0
        assert rep["authorship"]["counts"]["unknown"] == 52
        assert rep["origin_review"]["status"] == "incomplete" and rep["revision_needed"]
        assert {i["line"] for i in rep["author_work"]["tasks"]} == {2, 4}
        assert rep["authorship"]["declared_generated_share"] is None
        args = prior(loc, obj)


@pytest.mark.parametrize("first_line,changed", [
    ("The early sample was incomplete.", True),
    ("The later sample was larger.", True),
    ("A completely different piece of writing.", False),
])
def test_retained_sentence_and_new_paragraph_control(loc, first_line, changed):
    write(loc, "## 讨论\nThe early sample was incomplete. The later sample was larger.")
    original = review(seed=True)
    original["origins"] = dict.fromkeys(original["origins"], "generated")
    args = prior(loc, original)
    write(loc, "## 讨论\n" + first_line)
    current = review(seed=True, **args)
    current["origins"] = dict.fromkeys(current["origins"], "author")
    rep = review(notes=save(loc, current), **args)
    assert bool(rep["authorship"]["counts"]["unknown"]) == changed
    assert bool(rep["author_work"]["tasks"]) == changed


def live_format(monkeypatch, special=""):
    values = (1.2, 1.01, 1.4)
    fields = {k: dict(case="case", unit="", value=v, meaning="synthetic") for k, v in zip(KEYS, values)}
    if special == "keys":
        fields["validation.upper"] = dict(case="validation", unit="", value=1.4, meaning="synthetic")
    if special == "unit":
        fields[KEYS[0]]["unit"] = "percent"
    if special == "case":
        fields[KEYS[2]]["case"] = "validation"

    def recorded(study, draft, design, original):
        checks = w.paper_evidence._readback(draft, fields, [], design, original, {})
        return dict(status="exploratory_only", facts=fields, readback=checks)
    monkeypatch.setattr(w.paper_evidence, "evidence", recorded)


@pytest.mark.parametrize("kind", ["case", "keys", "unit"])
def test_conflicting_bound_fact_context(loc, monkeypatch, kind):
    obj = annotations()
    live_format(monkeypatch, kind)
    if kind == "keys":
        obj["review"]["claims"][0]["fields"][2] = "validation.upper"
    rep = review(notes=save(loc, obj))
    assert "field_context" in codes(rep)


def test_actual_readback_distinguishes_confidence_from_measured_values(loc, monkeypatch):
    live_format(monkeypatch)
    simple = TXT.replace("表1。", "")
    write(loc, simple)
    rep = review(notes=save(loc, annotations()))
    assert "confidence_level" in codes(rep)
    assert not any(i["priority"] == 1 for i in rep["critical_review"]["actions"])
    assert not rep["revision_needed"]
    write(loc, simple.replace("95% CI", "90% CI", 1))
    assert "claim_drift" in codes(review(notes=save(loc, annotations())))
    write(loc, simple.replace("比较甲乙。", "实际率95%。"))
    assert "readback" in codes(review(notes=save(loc, annotations())))


def test_chinese_scale_alias_and_real_scale_change(loc):
    write(loc, TXT.replace("RR=", "风险比为", 1))
    assert "claim_drift" not in codes(review(notes=save(loc, annotations())))
    write(loc, TXT.replace("RR=", "HR=", 1))
    assert "claim_drift" in codes(review(notes=save(loc, annotations())))


def test_missing_test_or_uncertain_observation(loc):
    note = annotations()
    mech = note["review"]["mechanisms"][0]
    mech.update(test="", observed="lower")
    report = review(notes=save(loc, note))
    assert "no_test" in codes(report) and "counterprediction" not in codes(report)
    for observed, label in [("uncertain", "已有观察"), ("untested", "尚未检验")]:
        mech.update(test="明确判断", observed=observed)
        assert label in w.render(review(notes=save(loc, note)))


def test_reply_tracks_each_paragraph(loc):
    original = annotations()
    original["concerns"] = [dict(id="U", location="引言、讨论", issue="范围", criterion="复查两处")]
    args = prior(loc, original)
    write(loc, TXT.replace("研究甲乙", "描述甲乙"))
    note = annotations(**args)
    note["concerns"][0]["response"] = "说明"
    note["review"]["replies"] = [dict(id="U", action="change", lines=[5, 11], basis="依据")]
    rep = review(notes=save(loc, note), **args)
    assert any(a["code"] == "unchanged_reply" and a["line"] == 11 for a in rep["critical_review"]["actions"])
    assert rep["critical_review"]["replies"][0]["unchanged_lines"] == [11]


def test_legacy_history_gets_a_read_only_warning_on_new_overlap(loc):
    write(loc, "## 讨论\nThe early sample was incomplete. The later sample was larger.")
    first = review(seed=True)
    del first["review"]
    first["origins"] = dict.fromkeys(first["origins"], "generated")
    args = prior(loc, first)
    write(loc, "## 讨论\nThe early sample was incomplete.")
    old = review(seed=True)
    del old["review"]
    old["history"] = w._history(old, first)
    old["origins"] = dict.fromkeys(old["origins"], "author")
    path = save(loc, old)
    before = (loc / "current.json").read_bytes()
    result = review(notes=path, **args)
    assert result["revision_needed"] and "旧记录" in w.render(result)
    assert result["authorship"]["counts"]["author"] == 0
    assert before == (loc / "current.json").read_bytes()


def test_same_line_numerical_confidence_and_outcome_distinguished():
    text = "比例 95%。RR=1.2 (95% CI 1.0–1.5)"
    checks = [dict(line=1, column=i+1, check="unit_conflict") for i in [text.index("95"), text.rindex("95")]]
    flags = r.evidence_flags(text, checks)
    assert "role" not in flags[0] and flags[1]["role"] == "confidence_level"


def test_retained_first_sentence_restored_as_author_and_merged(loc):
    write(loc, "## 讨论\nThe early sample was incomplete.\n\nThe later sample was larger.")
    first = review(seed=True)
    first["origins"] = dict.fromkeys(first["origins"], "mixed")
    args = prior(loc, first)
    write(loc, "## 讨论\nThe early sample was incomplete. The later sample was larger.")
    for _ in range(2):
        obj = review(seed=True, **args)
        obj["origins"] = dict.fromkeys(obj["origins"], "assisted")
        rep = review(notes=save(loc, obj), **args)
        assert rep["authorship"]["counts"]["unknown"] == 52
        assert rep["author_attention"] == [2] and rep["revision_needed"]
        args = prior(loc, obj)


@pytest.mark.parametrize("text", [
    "与对照组相比，试验组风险显著升高（RR 1.18，95%置信区间 0.89至1.66）。",
    "Compared with the control group, risk was significantly higher (RR 1.18, 95% CI 0.89–1.66).",
    "The reference group was significantly lower (HR 1.06, 95% CI 0.99–1.21).",
    "Mortality was significantly higher in the control group (RR 1.22, 95% CI 0.81–1.7).",
])
def test_reference_group_does_not_hide_imprecision(loc, text):
    write(loc, "## Results\n" + text)
    assert "precision_conflict" in codes(review()) and review()["revision_needed"]


@pytest.mark.parametrize("text", [
    "HR 0.85 (95% CI 0.75–0.95) in the higher exposure group.",
    "HR 1.30 (95% CI 1.25–1.45) in the lower exposure group.",
    "In the higher-dose group, RR 0.80 (95% CI 0.7 to 0.9).",
    "The higher income stratum had HR 0.85 (95% CI 0.75–0.95).",
    "Compared with the control group, risk was not significantly higher (RR 0.98, 95% CI 0.9–1.2).",
    "与对照组相比，试验组风险未见显著升高（RR 1.18，95%置信区间 0.89至1.66）。",
    "Compared with the reference, RR 1.18 (95% CI 0.89–1.66), OR 1.5 (95% CI 1.2–1.7) significantly higher.",
])
def test_group_qualifiers_or_negation_are_not_outcome_claims(loc, text):
    write(loc, "## Results\n" + text)
    assert not codes(review()) & {"precision_conflict", "direction_conflict"}


def test_outcome_direction_after_exposure_modifier(loc):
    write(loc, "## Results\nIn the higher exposure group, risk was lower (RR 1.6, 95% CI 1.3–1.9).")
    assert "direction_conflict" in codes(review())
