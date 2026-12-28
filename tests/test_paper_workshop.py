"""Synthetic, local-only workshop checks. No clinical content or real draft."""
import json
import os

import pytest

from epistat import core, manuscript, paper_workshop as tool


DRAFT = """# 合成材料

## 摘要

目的：比较两个群体。

结果：甲组高于乙组。

## 引言

已有研究仍有不确定性。

## 方法

方案按分层、权重和 PSU 计算。

## 结果

表1显示甲组高于乙组，估计值为 2.50%。

|项目|结果|
|---|---|
|模拟|2.50%|

## 讨论

本研究具有重要意义。

可能有偏倚。

## 参考文献

仅测试排除。
"""


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "ROOT", tmp_path)
    monkeypatch.setattr(core, "STUDIES", tmp_path / "studies")
    folder = tmp_path / "studies/alpha/manuscript"
    folder.mkdir(parents=True)
    (folder / "a.md").write_text(DRAFT, encoding="utf8")
    return folder


def evaluate(**kwargs):
    return tool.workshop("alpha", design="survey", draft="manuscript/a.md", **kwargs)


def put(folder, data, name="notes.json"):
    (folder / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    return "manuscript/" + name


def test_entry_no_results_no_signoff_no_mutation(root, capsys):
    files = list(root.parent.rglob("*"))
    original = (root / "a.md").read_bytes()
    assert manuscript.main(["workshop", "alpha"]) == 0
    assert "本地交接条件" in capsys.readouterr().out
    assert manuscript.main(["workshop", "alpha", "--draft", "manuscript/a.md", "--design", "survey", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "independent_review_required"
    assert report["scientific_approval"] == "UNVERIFIED" and report["sent"] is False
    assert report["evidence_status"] == "blocked"
    assert len(report["review_lenses"]) == len(report["plan"]) == 6
    assert any("PSU" in t["task"] for t in report["plan"])
    assert {"rival", "mechanism_test", "bias_impact", "closest_work", "display", "padding"} <= {
        row["code"] for row in report["issues"]}
    assert report["read_across"] and report["journal"]["warnings"]
    assert list(root.parent.rglob("*")) == files and (root / "a.md").read_bytes() == original


def test_no_detector_and_honest_denominator(root):
    (root / "a.md").write_text("# 标题\n## 方法\n作者\n\n甲 乙\n\n编辑\n\n混合\n\n未明\n\n|表|\n\n## 参考文献\nX", encoding="utf8")
    seed = evaluate(seed=True)
    assert len(seed["origins"]) == 5
    untouched = evaluate()["authorship"]
    assert untouched["counts"]["unknown"] == 10 and untouched["counts"]["author"] == 0
    seed["origins"] = dict(zip(seed["origins"], ["author", "generated", "assisted", "mixed", "unknown"]))
    report = evaluate(notes=put(root, seed))
    assert report["authorship"]["counts"] == dict.fromkeys(tool.ORIGINS, 2)
    assert report["authorship"]["declared_generated_share"] == 0.2
    assert report["author_attention"] == [5, 9]
    assert "不是检测概率" in tool.render(report)
    (root / "a.md").write_text("# 空标题\n\n|内容|", encoding="utf8")
    assert evaluate()["authorship"]["declared_generated_share"] is None


@pytest.mark.parametrize("field,value", [
    ("study", "beta"), ("design", "simulation"), ("draft_sha256", None),
    ("origins", {"wrong": "author"}), ("argument", {"invent": "claim"}),
    ("journal", {"abstract_limit": True, "unit": "words"}), ("journal", {"checked_on": "3000-01-01"}),
    ("journal", {"url": "file:///local"}), ("journal", {"headings": "abstract"}),
    ("concerns", [{"id": "A"}]), ("displays", [{"id": "A"}, {"id": "A"}]),
    ("approval", "passed"),
])
def test_unbound_or_malformed_notes(root, field, value):
    notes = evaluate(seed=True)
    notes[field] = value
    with pytest.raises(ValueError):
        evaluate(notes=put(root, notes))


def test_no_duplicate_or_stale_author_declaration(root):
    seed = evaluate(seed=True)
    path = put(root, seed)
    (root / "a.md").write_text(DRAFT.replace("2.50%", "2.51%"), encoding="utf8")
    with pytest.raises(ValueError, match="exact draft"):
        evaluate(notes=path)
    (root / "notes.json").write_text('{"study":"wrong","study":"alpha"}', encoding="utf8")
    with pytest.raises(ValueError, match="Duplicate"):
        evaluate(notes=path)
    seed = evaluate(seed=True)
    seed["origins"][next(iter(seed["origins"]))] = "probably_human"
    with pytest.raises(ValueError, match="origin"):
        evaluate(notes=put(root, seed))


def test_journal_and_data_do_not_become_instructions(root):
    (root / "a.md").write_text(DRAFT + "\nPRIVATE", encoding="utf8")
    seed = evaluate(seed=True)
    seed["argument"].update(closest="PRIVATE nearest", difference="PRIVATE delta", falsifier="PRIVATE failure")
    seed["journal"].update(journal="PRIVATE", url="https://example.org/guide", checked_on="2025-02-02",
                           article_type="Article", abstract_limit=4, unit="characters", headings=["目的", "结论"])
    seed["displays"] = [{"id": "T1", "claim": "PRIVATE", "source": "case.n"}]
    report = evaluate(notes=put(root, seed))
    assert report["journal"]["count"] > 4
    assert any("超过" in x for x in report["journal"]["warnings"])
    assert any("结论" in x and "目的" not in x for x in report["journal"]["warnings"])
    assert report["displays"][0]["reference"] == "needs_source_review"
    assert "PRIVATE" not in report["gemini_questions"]
    assert "2.50" not in report["gemini_questions"]
    assert "不要写" in report["gemini_questions"]
    seed["journal"]["unit"] = "words"
    assert evaluate(notes=put(root, seed))["journal"]["count"] is None


def test_revision_requires_recheck_even_if_warning_disappears(root, capsys):
    old = evaluate(seed=True)
    old["concerns"] = [{"id": "R1", "location": "讨论", "issue": "遗漏反例", "criterion": "核对不利结果"}]
    old["origins"][next(iter(old["origins"]))] = "generated"
    original = put(root, old, "initial.json")
    (root / "old.md").write_bytes((root / "a.md").read_bytes())
    (root / "a.md").write_text(DRAFT.replace("本研究具有重要意义。", "检查外推。").replace("高于", "低于"),
                                encoding="utf8")
    args = dict(against="manuscript/old.md", prior_notes=original)
    seed = evaluate(seed=True, **args)
    assert seed["concerns"][0]["id"] == "R1"
    seed["origins"][next(iter(seed["origins"]))] = "author"
    seed["concerns"] = []
    report = evaluate(notes=put(root, seed), **args)
    assert report["authorship"]["blocks"][0]["conflict"]
    assert report["authorship"]["blocks"][0]["origin"] == "unknown"
    assert report["concerns"][0]["status"] == "open"
    assert any(i["code"] == "padding" and i["status"] == "not_seen_recheck" for i in report["prior_signals"])
    assert any(i["code"] == "direction_change" for i in report["issues"])
    assert manuscript.main(["workshop", "alpha", "--design", "survey", "--draft", "manuscript/a.md",
                            "--against", "manuscript/old.md", "--prior-notes", original]) == 1
    assert "R1" in capsys.readouterr().out
    seed["concerns"] = [dict(old["concerns"][0], response="已回复")]
    assert evaluate(notes=put(root, seed), **args)["concerns"][0]["status"] == "independent_recheck"
    seed["concerns"][0]["criterion"] = "降低要求"
    with pytest.raises(ValueError, match="criterion"):
        evaluate(notes=put(root, seed), **args)


@pytest.mark.parametrize("path", ["../a.md", "../beta/manuscript/a.md", "data/raw/a.md",
                                 "manuscript/../../beta/manuscript/a.md", "manuscript//a.md",
                                 "manuscript/.//a.md", "manuscript/a.md:stream.md",
                                 "manuscript/.. /a.md", "manuscript\\a.md"])
def test_input_boundary(root, path):
    with pytest.raises((ValueError, OSError)):
        tool.workshop("alpha", draft=path)


def test_hardlink_boundary_and_argument_requirements(root):
    external = root.parent.parent / "beta.md"
    external.write_text("elsewhere", encoding="utf8")
    os.link(external, root / "unsafe.md")
    with pytest.raises(ValueError):
        tool.workshop("alpha", draft="manuscript/unsafe.md")
    for options in [dict(against="manuscript/a.md"), dict(prior_notes="manuscript/a.json"),
                    dict(seed=True, notes="manuscript/notes.json")]:
        with pytest.raises(ValueError):
            tool.workshop("alpha", **options)


def test_readback_scope_preserves_unit_flags(root, monkeypatch):
    def simulated(study, **kw):
        assert study == root.parent and kw["draft"]
        return dict(status="exploratory_only", facts={"trial.n": {"value": 31}},
                    readback={"checks": [{"line": 3, "check": "unit_conflict"}]})

    monkeypatch.setattr(tool.paper_evidence, "evidence", simulated)
    seed = evaluate(seed=True)
    seed["displays"] = [{"id": "T1", "claim": "内部", "source": "trial.n"}]
    out = evaluate(notes=put(root, seed))
    assert out["evidence_flags"] == [{"line": 3, "check": "unit_conflict"}]
    assert out["revision_needed"] and out["scientific_approval"] == "UNVERIFIED"
    assert out["displays"][0]["reference"] == "field_found_check_context"
    assert "31" not in out["gemini_questions"]


def test_same_numbers_wrong_scope(root):
    body = ("## 摘要\n比较：乙组vs甲组\n参照组：甲组\nRR 2.0\n\n## 结果\n比较：甲组 vs 乙组\n"
            "参照组：乙组\nRR 2.0\n\n## 讨论\n时间窗：第一年\n")
    (root / "a.md").write_text(body, encoding="utf8")
    report = evaluate()
    assert {i["code"] for i in report["issues"]} >= {"contrast_reversal", "scope_mismatch"}
    assert "比较顺序" in report["gemini_questions"]
    assert report["revision_needed"]
    (root / "a.md").write_text(body.replace("乙组vs甲组", "甲组 VS.乙组").replace("参照组：甲组", "参照组：乙组"),
                               encoding="utf8")
    assert not {"contrast_reversal", "scope_mismatch"} & {i["code"] for i in evaluate()["issues"]}


def test_limited_declarations_do_not_create_a_detection_score(root):
    (root / "a.md").write_text("## 引言\n作者\n|表|列|\n|a|b|\n未标注", encoding="utf8")
    result = evaluate()
    assert result["authorship"]["declared_generated_share"] is None
    assert result["authorship"]["counts"]["unknown"] == 5
    notes = evaluate(seed=True)
    notes["origins"][next(iter(notes["origins"]))] = "generated"
    out = evaluate(notes=put(root, notes))
    assert out["author_work"]["tasks"][0]["line"] == 2
    assert "读者" in tool.render(out)
    assert "不能估计降幅" in out["author_work"]["comparison"]


def test_missing_paper_and_malformed_json_fail_closed(root, capsys):
    assert manuscript.main(["workshop", "alpha", "--seed"]) == 0
    seed = json.loads(capsys.readouterr().out)
    assert not seed["origins"] and seed["draft_sha256"] is None
    with pytest.raises(ValueError):
        tool.workshop("alpha", draft="manuscript/absent.md")
    with pytest.raises(ValueError):
        evaluate(notes=put(root, seed))
    with pytest.raises(ValueError):
        tool.workshop("alpha", prior_notes="")


def test_previous_source_remains_visible_without_new_declaration(root):
    seed = evaluate(seed=True)
    seed["origins"][next(iter(seed["origins"]))] = "generated"
    (root / "old.md").write_bytes((root / "a.md").read_bytes())
    (root / "a.md").write_text(DRAFT.replace("本研究具有重要意义。", "修改过讨论。"), encoding="utf8")
    report = evaluate(against="manuscript/old.md", prior_notes=put(root, seed))
    first = report["authorship"]["blocks"][0]
    assert first["origin"] == "unknown" and first["prior_matches"] == ["generated"]
    assert first["line"] in report["author_attention"]
    assert "历史来源" in tool.render(report)
    assert "不能比较" in report["author_work"]["comparison"]
    assert report["revision_needed"] and any("旧文仍在" in s for s in report["history_gaps"])


def test_identical_text_conflicting_sources_are_not_author_only(root):
    (root / "a.md").write_text("## 讨论\n重复段落。\n\n重复段落。", encoding="utf8")
    seed = evaluate(seed=True)
    seed["origins"] = dict(zip(seed["origins"], ["author", "mixed"]))
    report = evaluate(notes=put(root, seed))
    assert report["authorship"]["counts"]["author"] == 0
    assert report["revision_needed"]
    assert all(b["conflict"] for b in report["authorship"]["blocks"])


def test_display_map_must_cover_both_table_and_figure(root):
    (root / "a.md").write_text("## 结果\n表1所示。\n\n图2所示。", encoding="utf8")
    seed = evaluate(seed=True)
    seed["displays"] = [{"id": "T1", "claim": "分母", "source": "check.den"}]
    report = evaluate(notes=put(root, seed))
    assert [i["line"] for i in report["issues"] if i["code"] == "display"] == [4]
    assert report["displays"][0]["reference"] == "needs_source_review"


def test_comparison_without_old_notes_makes_missing_history_explicit(root):
    report = evaluate(against="manuscript/a.md")
    assert "不能比较" in report["author_work"]["comparison"]
    assert "无法核对旧意见" in tool.render(report)
    assert len(report["history_gaps"]) == 2 and report["revision_needed"]


def test_complete_and_mixed_declarations_are_reported_separately(root):
    (root / "a.md").write_text("## 讨论\n完全不同的旧文。", encoding="utf8")
    old = evaluate(seed=True)
    old["origins"] = dict.fromkeys(old["origins"], "generated")
    (root / "old.md").write_bytes((root / "a.md").read_bytes())
    (root / "a.md").write_text("## 讨论\n另一段。", encoding="utf8")
    args = dict(against="manuscript/old.md", prior_notes=put(root, old, "prior.json"))
    with pytest.raises(ValueError, match="history"):
        evaluate(notes=put(root, evaluate(seed=True)), **args)
    new = evaluate(seed=True, **args)
    for origin in ("author", "mixed", "unknown"):
        new["origins"] = dict.fromkeys(new["origins"], origin)
        report = evaluate(notes=put(root, new), **args)
        wording = report["author_work"]["comparison"]
        assert ("分别为 8 和 0" in wording) == (origin == "author")
        assert ("不能比较" in wording) == (origin != "author")


def test_three_drafts_do_not_erase_source_or_unanswered_review(root):
    def step(title):
        (root / "a.md").write_text(f"# {title}\n\n## 讨论\n不变的段落。", encoding="utf8")

    step("原稿")
    first = evaluate(seed=True)
    first["origins"] = dict.fromkeys(first["origins"], "generated")
    first["concerns"] = [dict(id="R1", location="讨论", issue="缺证据", criterion="对照原文")]
    (root / "first.md").write_bytes((root / "a.md").read_bytes())
    step("中间稿")
    p1 = dict(against="manuscript/first.md", prior_notes=put(root, first, "first.json"))
    middle = evaluate(seed=True, **p1)
    middle["concerns"] = []
    assert evaluate(notes=put(root, middle), **p1)["concerns"][0]["id"] == "R1"
    (root / "mid.md").write_bytes((root / "a.md").read_bytes())
    step("回稿")
    p2 = dict(against="manuscript/mid.md", prior_notes=put(root, middle, "mid.json"))
    final = evaluate(seed=True, **p2)
    assert final["concerns"][0]["id"] == "R1"
    final["origins"] = dict.fromkeys(final["origins"], "author")
    final["concerns"] = []
    for kw in [p2, {}]:
        report = evaluate(notes=put(root, final), **kw)
        row = report["authorship"]["blocks"][0]
        assert row["prior_matches"] == ["generated"] and row["conflict"]
        assert row["origin"] == "unknown" and report["revision_needed"]
        assert report["concerns"][0]["id"] == "R1" and report["concerns"][0]["status"] == "open"
    final["history"]["known"] = {}
    with pytest.raises(ValueError, match="history"):
        evaluate(notes=put(root, final), **p2)
    del final["history"]
    with pytest.raises(ValueError, match="history"):
        evaluate(notes=put(root, final), **p2)


def test_removed_and_reintroduced_paragraph_still_matches_original_source(root):
    first = evaluate(seed=True)
    first["origins"] = dict.fromkeys(first["origins"], "generated")
    (root / "first.md").write_bytes((root / "a.md").read_bytes())
    (root / "a.md").write_text("## 方法\n其他内容。", encoding="utf8")
    mid = evaluate(seed=True, against="manuscript/first.md", prior_notes=put(root, first, "first.json"))
    (root / "mid.md").write_bytes((root / "a.md").read_bytes())
    (root / "a.md").write_text("# 第三稿\n\n" + DRAFT, encoding="utf8")
    args = dict(against="manuscript/mid.md", prior_notes=put(root, mid, "mid.json"))
    last = evaluate(seed=True, **args)
    last["origins"] = dict.fromkeys(last["origins"], "author")
    report = evaluate(notes=put(root, last), **args)
    assert all(b["conflict"] for b in report["authorship"]["blocks"])


@pytest.mark.parametrize("terms", [
    ("Abstract", "Methods", "Results", "Discussion", "Contrast", "Denominator", "A vs B", "B vs A"),
    ("摘要", "方法", "结果", "讨论", "比较", "分母", "甲组vs乙组", "乙组vs甲组"),
])
def test_method_result_contradiction_cannot_be_hidden_by_union(root, terms):
    a, m, r, d, c, k, x, y = terms
    body = (f"## {a}\n{c}: {x}\n{k}: 100\n## {m}\n{c}: {x}\n| {k} | 100 |\n"
            f"## {r}\n{c}: {y}\n**{k}**：70\n## {d}\n{c}: {y}\n{k}: 70")
    (root / "a.md").write_text(body, encoding="utf8")
    report = evaluate()
    assert report["revision_needed"]
    assert any(i["code"] == "contrast_reversal" and i["line"] == 8 and i["other_line"] == 5
               for i in report["issues"])
    assert any(i["code"] == "scope_mismatch" and i["line"] == 9 and i["other_line"] == 6
               and "denominator" in i["advice"] for i in report["issues"])
    assert not any(v[1] == "denominator" for v in tool.estimand_audit._labels(body))
    assert not tool._across(body.replace(y, x).replace("70", "100") + f"\n原方案\n{k}: 42")


def test_render_neutralizes_resource_markers_without_touching_json(root):
    payload = "![Fig](https://example.org/img.png) <b>note</b> " + chr(96) * 4
    (root / "a.md").write_text(f"## 结果\n{payload}\n## 讨论\n有偏倚。", encoding="utf8")
    seed = evaluate(seed=True)
    seed["concerns"] = [dict(id="R1", location="结果", issue=payload, criterion=payload)]
    seed["displays"] = [dict(id="F1", claim=payload, source=payload)]
    seed["argument"]["closest"] = payload
    seed["journal"].update(journal=payload, headings=[payload])
    report = evaluate(notes=put(root, seed))
    assert report["read_across"][0]["text"] == report["concerns"][0]["issue"] == payload
    rendered = tool.render(report)
    assert "![Fig]" not in rendered and "<b>" not in rendered and "note" in rendered
    assert payload not in report["gemini_questions"]


@pytest.mark.parametrize("date", ["20250101", "2025-W12-1", "2025-02-29"])
def test_journal_requires_calendar_form(root, date):
    seed = evaluate(seed=True)
    seed["journal"]["checked_on"] = date
    with pytest.raises(ValueError):
        evaluate(notes=put(root, seed))


def test_incomplete_chain_stays_incomplete_when_both_sides_have_known_counts(root):
    second = evaluate(seed=True, against="manuscript/a.md")
    second["origins"] = dict.fromkeys(second["origins"], "generated")
    args = dict(against="manuscript/a.md", prior_notes=put(root, second, "second.json"))
    third = evaluate(seed=True, **args)
    third["origins"] = second["origins"]
    report = evaluate(notes=put(root, third), **args)
    assert "不能比较" in report["author_work"]["comparison"]
    assert any("返修链" in s for s in report["history_gaps"]) and report["revision_needed"]
    second["argument"]["decision"] = "不同的原稿记录"
    put(root, second, "second.json")
    with pytest.raises(ValueError, match="history mismatch"):
        evaluate(notes=put(root, third), **args)
