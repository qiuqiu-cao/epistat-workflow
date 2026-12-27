"""Traceability checks for local draft review. Synthetic snippets have no evidentiary status."""
import json

import pytest

from epistat import core, manuscript, paper_evidence as paper, writing_audit


def check(text, original=None):
    facts = {
        "a.n": dict(value=418, case="a", unit="count"),
        "b.n": dict(value=902, case="b", unit="count"),
        "a.change": dict(value=1.1523, case="a", unit="point"),
        "b.change": dict(value=1.145, case="b", unit="point"),
        "a.share": dict(value=.0364, case="a", unit="percent"),
        "a.negative": dict(value=-.79156, case="a", unit="point"),
    }
    sources = [dict(identifiers=["PMID 123456", "10.1234/abc"])]
    return paper._readback(text, facts, sources, "survey", original, {"origin":"a", "holdout":"b"})


@pytest.mark.parametrize(("text", "status"), [
    ("来源组 418 人", "check_context"),
    ("来源组 418%", "unit_conflict"),
    ("来源组 418 个百分点", "unit_conflict"),
    ("来源组 1.152 人", "unit_conflict"),
    ("留出样本 418 人", "case_conflict"),
    ("来源组 {{number:b.n}}", "case_conflict"),
    ("held-out sample 902", "check_context"),
    ("Origin and holdout had 418, 902 participants", "check_context"),
    ("误差为 1.15 个百分点", "ambiguous"),
    ("差距为 1.152 个百分点", "check_context"),
    ("差距为 1.152%", "unit_conflict"),
    ("{{number:a.share}} 个百分点", "unit_conflict"),
    ("{{number:a.change}}%", "modified_binding"),
    ("−{{number:a.change}}", "modified_binding"),
    ("{{number:bad}}", "unknown_binding"),
    ("{{number:unclosed", "malformed_binding"),
    ("0", "untraced"),
    ("−0.792 个百分点", "check_context"),
    ("0.792 个百分点", "untraced"),
    ("1e999", "untraced"),
    ("PMID 123456", "check_source_passage"),
    ("PMID 9999", "unlocated_reference"),
    ("10.1234/ABC.", "check_source_passage"),
    ("{{cite:unknown}}", "unlocated_reference"),
    ("[4]", "unlocated_reference"),
])
def test_search_leads_are_not_authorization(text, status):
    review = check(text)
    assert review["checks"][0]["check"] == status
    assert review["human_review_required"] and review["claim_support"] == "UNVERIFIED"


@pytest.mark.parametrize(("before", "after"), [
    ("## Results\nWomen 418. Men 902.", "## Results\nMen 418. Women 902."),
    ("来源组 418 人，留出组 902 人。", "留出组 418 人，来源组 902 人。"),
    ("指标准差为 1.15。", "指标标准误为 1.15。"),
    ("未调整 1.15。", "调整后 1.15。"),
    ("## Methods\nWomen [4].", "## Results\nWomen [4]."),
    ("可能上升 1.15 个百分点。", "上升 1.15 个百分点。"),
])
def test_same_digits_can_be_assigned_a_new_meaning(before, after):
    assert writing_audit.PROTECTED.findall(before) == writing_audit.PROTECTED.findall(after)
    assert any(x["code"] == "context_change" and x["line"] > 0 for x in check(after, before)["issues"])


def test_all_changed_values_including_deletion_have_locations():
    edits = check("## 结果\n902 人。\n1.15 个百分点。", "## 结果\n418 人。\n1.13 个百分点。\n[4]")
    where = [r["line"] for r in edits["issues"] if r["code"] == "protected_change"]
    assert where == [2, 3, 3]


def test_reviewed_fixture_retains_conflict_and_exact_binding(reviewed_pair):
    root, _ = reviewed_pair
    packet = paper.evidence(root, draft="留出组 4 人，来源组 {{number:origin.n}}。")
    assert "PRIVATE_NOTE" not in str(packet)
    assert "PRIVATE_NOTE" in str(core.json_read(root / "workflow/dry/origin/current.json"))
    assert packet["status"] == "exploratory_only" and packet["sent"] is False
    assert packet["discovery"]["lesson_status"] == "not_supported"
    assert packet["cases"]["origin"]["tests"][0]["consistent"] is False
    item = packet["cases"]["origin"]
    assert core.digest(root / item["result"]["path"]) == item["result"]["sha256"]
    assert packet["facts"]["origin.n"]["pointer"] == "/output/n"
    assert packet["facts"]["origin.n"]["value"] == 4
    assert packet["facts"]["origin.n"]["unit"] == "count"
    assert item["provenance"]["status"] == "not_registered"
    assert all(x["claim_support"] == "UNVERIFIED" for x in packet["sources"])
    assert "不符合预设条件" in paper.summary(packet)
    assert "样本疑似错配" in paper.summary(packet)


def test_no_handoff_no_facts_and_no_saved_draft(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(core, "STUDIES", tmp_path)
    study = tmp_path / "draft"
    study.mkdir()
    (study / "STATUS.md").write_text("# 暂停论文交接", encoding="utf-8")
    original = tmp_path / "user.txt"
    original.write_text("private claim 313", encoding="utf-8")
    assert manuscript.main(["evidence", "draft", "--draft", str(original), "--json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "blocked" and "facts" not in result and "readback" not in result
    assert "313" not in json.dumps(result) and not (study / "workflow").exists()
    assert "paper_handoff_paused" in paper.summary(result)


def test_recheck_after_drift(monkeypatch):
    first = dict(status="ready_for_user", handoff=dict(cases=[], discovery=None, instructions="local"))
    calls = iter([first, dict(status="blocked")])
    monkeypatch.setattr(paper.finish, "inspect_study", lambda _: next(calls))
    with pytest.raises(ValueError, match="changed"):
        paper.evidence(core.ROOT)

@pytest.mark.parametrize("before,after", [
    ("{{number:a.change}}", "-\n{{number:a.change}}"),
    ("{{number:a.change}}", "{{number:a.change}}\n%"),
    ("下限是 1.2", "下限是 −1.2"),
])
def test_multiline_modifiers(before, after):
    report = check(after, before)
    assert any(x["code"] == "protected_change" for x in report["issues"])
    if "{{" in before:
        assert report["checks"][0]["check"] == "modified_binding"


@pytest.mark.parametrize("mark", ["− ", "－", "−\n", "-\u00a0", "－\u2009"])
def test_negative_spacing_and_fullwidth_sign_preserve_direction(mark):
    facts = {k: dict(value=v, case="a", unit="point") for k, v in [("down", -.792), ("up", .792)]}
    original = "净差为 0.792 个百分点"
    packet = paper._readback("净差为 " + mark + "0.792 个百分点", facts, [], "survey", original, {})
    assert packet["checks"][0]["candidates"] == ["down"]
    assert "protected_change" in {item["code"] for item in packet["issues"]}


def test_numeric_readback_distinguishes_split_units_and_markdown():
    assert check("净差为 −0.792\n%")["checks"][0]["check"] == "unit_conflict"
    assert check("- 0.792 个百分点")["checks"][0]["check"] == "ambiguous"
    assert check("净差为 －7.92e−1 个百分点")["checks"][0]["candidates"] == ["a.negative"]


def test_unknown_unit_does_not_validate_a_percentage():
    result = paper._readback("418%", {"a.k": dict(value=418, case="a", unit="")}, [], "survey", None, {})
    assert result["checks"][0]["check"] == "unit_conflict"


def test_unclassified_design_is_a_prompt_not_a_specialist_review(tmp_path, capsys, reviewed_pair):
    draft = tmp_path / "note.md"
    draft.write_text("## Results\nData support a contrast.\n## Discussion\nThis causes delays.", encoding="utf-8")
    assert manuscript.main(["diagnose", str(draft), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["design"] == "general"
    assert {"causal_language", "design_scope"} <= {r["code"] for r in report["issues"]}
    assert "反向关系" not in str(report)
    root, _ = reviewed_pair
    packet = paper.evidence(root, draft="4 人/周")
    assert packet["readback"]["design"] == "general"
    assert "核对分母与时间尺度" in paper.summary(packet)
    assert "通用核查" in paper.summary(packet)
    with pytest.raises(ValueError, match="design"):
        paper.evidence(root, draft="4 人", design="typo")
    assert "PSU" in writing_audit.brief("survey")
    assert "反向关系" in writing_audit.brief("observational")
    assert "MCSE" in writing_audit.brief("simulation")
    with pytest.raises(SystemExit):
        manuscript.main(["prepare", "blank", "--primary", "mean", "mcse"])


def test_scales_keep_their_own_candidates_in_plain_and_bound_text():
    labels = {"n": "总人数", "v": "number of events", "h": "工时（人·小时）",
              "d": "Exposure (person-days)", "w": "人周", "m": "人月", "y": "人年"}
    facts = {"a." + key: dict(value=1418, case="a", unit=paper._declared(label)) for key, label in labels.items()}
    snippets = {"n": "participants", "v": "人次", "h": "participant-hours", "d": "人日",
                "w": "person weeks", "m": "person‑months", "y": "人 年"}
    for key, word in snippets.items():
        review = paper._readback("1,418\n" + word, facts, [], "general", None, {})
        assert review["checks"][0]["candidates"] == ["a." + key]
        if key != "n":
            assert check("{{number:a.n}} " + word)["checks"][0]["check"] == "unit_conflict"
    assert paper._declared("total at discount") == paper._declared("account") == ""
    assert paper._declared("人数差，百分点") == "point"
    assert paper._declared("share (percent)") == "percent"
    assert paper._declared("jobs per 100 people") == ""
    assert paper._declared("人次/人年") == paper._declared("event count") == "occurrence"
    assert paper._declared("时长（天）") == paper._declared("days") == "day"
    for unit in ["patient-years", "person-time", "小时", "天", "weeks"]:
        assert check("418 " + unit)["checks"][0]["check"] == "unit_conflict"


def test_rate_and_unit_reassignment_do_not_look_clean():
    for body in ["418人/周", "418 per 100 workers", "{{number:a.n}}／周", "每418人", "每周418人", "418 patients/year"]:
        row = check(body)["checks"][0]
        assert row["denominator_check"] and row["check"] == "denominator_check"
    assert check("418人日常出勤")["checks"][0]["check"] == "check_context"
    for before, after in [("418人，418人日", "418人日，418人"), ("418人/天", "418人/周"),
                          ("418 participants", "418 participant-years"), ("418次", "418"), ("每周418人", "418人")]:
        assert "unit_change" in [i["code"] for i in check(after, before)["issues"]]
    assert "unit_change" not in [i["code"] for i in check("account 418 [7]", "count 418")["issues"]]


def test_rates_do_not_hide_the_rate_field_or_recommend_the_raw_count():
    for plain, rate, unit in [("人数", "每周人数（人/周）", "人/周"), ("访视次数", "次/人年", "次/人年"),
                              ("visit count", "visits per person-year", " visits per person year")]:
        facts = {"a."+key: dict(case="a", value=73, unit=paper._declared(label), meaning=label)
                 for key, label in (("n", plain), ("rate", rate))}
        rows = paper._readback("73"+unit+"。{{number:a.rate}}"+unit, facts, [], "general", None, {})
        literal, bound = rows["checks"]
        assert literal["candidates"] == ["a.rate"] and literal["other_scales"] == ["a.n"]
        assert not literal["unit_conflicts"] and literal["check"] == bound["check"] == "denominator_check"
        summary = paper.summary(dict(study="fixture", readback=rows, status="exploratory_only",
                                     instructions="", cases={}, sources=[]))
        assert "核对分母与时间尺度  a.rate" in summary and "另查 a.n" in summary
    for term in ("event count", "visit count", "访视次数", "总次数"):
        assert paper._declared(term) == "occurrence"
        assert paper._wrong_unit("count", {"unit": paper._declared(term), "meaning": term})


def test_explicit_denominator_edits_in_plain_text():
    for old, new in [("每人年418次", "每人日418次"), ("每人418次", "418次"),
                     ("418 cases per year", "418 cases per day"),
                     ("418 events per admission", "418 events per procedure"),
                     ("{{number:a.n}}次/工时", "{{number:a.n}}次/班次"),
                     ("418 events per person day", "418 events per person year")]:
        assert check(old)["checks"][0]["denominator_check"]
        assert "unit_change" in {r["code"] for r in writing_audit.diagnose(new, "general", original=old)["issues"]}


def test_reporting_base_is_neither_an_observation_nor_a_rate():
    rows = {"n": (100, "人数"), "weekly": (100, "人/周"), "events": (73, "次数"), "rate": (73, "每百人事件次数"),
            "small": (10, "人数")}
    facts = {"a."+k: dict(case="a", value=n, meaning=s, unit=paper._declared(s)) for k, (n, s) in rows.items()}
    for body in ["73 events per 100 people", "每100人73次", "{{number:a.rate}}次/100人",
                 "每{{number:a.n}}人73次", "73 events per {{number:a.n}} people",
                 "每10万人73次", "每10 万人年73次", "每{{number:a.n}}万人73次"]:
        checks = paper._readback(body, facts, [], "general", None, {})["checks"]
        rate, base = sorted(checks, key=lambda row: bool(row.get("scale_base")))
        assert base["scale_base"] and base["denominator_check"]
        assert not base.get("candidates") and not base.get("other_scales")
        if "万" in body:
            assert base["multiplier"] == "万" and not base.get("base_matches")
        elif "fact" not in base:
            assert set(base["base_matches"]) == {"a.n", "a.weekly"}
        assert rate.get("fact") == "a.rate" or rate["candidates"] == ["a.rate"]
        assert rate["denominator_check"] and not rate.get("scale_base")
    assert "unit_change" in {row["code"] for row in check("每10万人年", "每10万人")["issues"]}
    assert check("418万人")["checks"][0]["check"] == "scale_check"
    assert check("1.152百分点")["checks"][0]["candidates"] == ["a.change"]


def test_multiplier_ends_before_punctuation_and_does_not_hide_a_rate():
    facts = {"a.n": dict(case="a", value=10, unit="count", meaning="人数")}
    for token in ("10", "{{number:a.n}}"):
        for ending in ("；本周", "（含重复）", "：", "余人", "/周", "／人年", "人/周", "次/人年", " per week"):
            text = token + "万" + ending
            row = paper._readback(text, facts, [], "general", None, {})["checks"][0]
            assert row["multiplier"] == "万" and not row.get("candidates")
            assert row["check"] in {"scale_check", "modified_binding"}
            if any(cue in ending for cue in ("/", "／", "per")):
                assert row["denominator_check"]
                assert "unit_change" in {r["code"] for r in check(token+"万/月", text)["issues"]}
    assert "unit_change" in {r["code"] for r in check("10万/周", "10万/日")["issues"]}
    assert "multiplier" not in check("10个百分点")["checks"][0]
    for text in ("10千克", "10百分比"):
        row = paper._readback(text, facts, [], "general", None, {})["checks"][0]
        assert row["check"] == "unit_conflict" and "multiplier" not in row
    unknown = check("{{number:a.unknown}}万/周")["checks"][0]
    assert unknown["check"] == "unknown_binding" and unknown["denominator_check"]
    assert check("每百万例418次")["checks"][0]["denominator_check"]


def test_summary_never_promotes_a_conflicting_unit_to_a_search_lead():
    facts = {"n": dict(case="a", value=73, unit="count"), "y": dict(case="a", value=73, unit="person-year")}
    result = paper._readback("73人/周", facts, [], "general", None, {})
    assert not result["checks"][0]["candidates"]
    lines = paper.summary(dict(study="x", status="exploratory_only", readback=result,
                               cases={}, sources=[], instructions="")).splitlines()
    assert all("y" not in s for s in lines if "L1" in s)
    assert any("冲突的字段 y" in s for s in lines) and any("另查 n" in s for s in lines)
