"""No live task status, raw data, or completed packet is trusted by a preview."""
import json

import pytest

from epistat import convergence as loop, core, finish, status


def make(tmp_path, name="demo", *, accept=True):
    study = tmp_path / "studies" / name
    study.mkdir(parents=True)
    inputs = dict(protocol="plan.md", code="a.R", data="data.csv", result="run.json")
    for text, path in zip(("plan", "sample", "x\n313", '{"private_number":313}'), inputs.values(), strict=True):
        (study / path).write_text(text)
    inputs["recalculation"] = "spec.json"
    core.json_write(study / "spec.json", {"private_number": {"op": "sum", "column": "x"}})
    state = loop.advance(study, "trial", inputs)
    if accept:
        loop.advance(study, "trial", review=verdict(state["snapshot"]))
    return study


def verdict(snapshot):
    return dict(snapshot=snapshot, reviewer="fixture", context="independent", decision="accept",
                checks={k: dict(passed=True, evidence="fixture check") for k in loop.CHECKS})


def snapshot(root):
    return {p: (core.digest(p), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("text", ["## 暂停论文交接", "\ufeff**暂停论文交接**", "暂停论文交接（补充验证）",
                                  "### Paper handoff paused", "暂停论文交接。", "## Paper handoff paused.",
                                  "## 暂停论文交接.", "## Paper handoff paused!", "暂停论文交付！"])
def test_pause_only_withholds_handoff_and_old_packet(tmp_path, text):
    study = make(tmp_path)
    finish.run(study, lambda _: None)
    (study / "STATUS.md").write_text(text, encoding="utf-8")
    before = snapshot(tmp_path)
    result = status.collect_status(tmp_path, "demo", research=True)
    assert result["status"] == "attention"
    row = result["scopes"][0]["research"]
    assert row["saved_packet"] == "stale" and not row["local_handoff"] and row["checked_cases"] == 1
    assert "paper_handoff_paused" in status.format_status(result)
    assert snapshot(tmp_path) == before
    assert "handoff" not in finish.run(study, lambda _: None)
    assert "handoff" not in core.json_read(study / "workflow/finish/current.json")
    (study / "STATUS.md").write_text("## 已解除暂停论文交接\n> 暂停论文交接\n~~~\n暂停论文交接\n~~~", encoding="utf-8")
    assert finish.inspect_study(study)["status"] == "ready_for_user"


def test_pending_actions_continue_during_pause(tmp_path):
    study = make(tmp_path, accept=False)
    (study / "STATUS.md").write_text("# 暂停论文交接", encoding="utf-8")
    seen = []

    def respond(row):
        seen.append(row["action"])
        return {"review": verdict(row["snapshot"])}

    report = finish.run(study, respond)
    assert seen == ["review"] and report["status"] == "blocked" and "handoff" not in report


def test_other_studies_and_private_material_remain_isolated(tmp_path):
    first = make(tmp_path, "a")
    make(tmp_path, "b", accept=False)
    (tmp_path / "studies/c").mkdir()
    finish.run(first, lambda _: None)
    (first / "run.json").write_text('{"private_number":311}')
    before = snapshot(tmp_path)
    result = status.collect_status(tmp_path, research=True)
    rows = {r["scope"]: r["research"] for r in result["scopes"] if "research" in r}
    assert rows["a"]["saved_packet"] == "stale" and rows["a"]["status"] == "blocked"
    assert rows["b"]["actions"] == [dict(action="review", case="trial", remaining=8)]
    assert rows["c"]["status"] == "not_started"
    assert "private_number" not in json.dumps(result)
    assert "revalidate_evidence" in status.format_status(result)
    assert all("research" not in r for r in status.collect_status(tmp_path)["scopes"])
    assert snapshot(tmp_path) == before


def test_pause_while_checking(tmp_path, monkeypatch):
    study = make(tmp_path)
    original = finish._material

    def pause(*args):
        (study / "STATUS.md").write_text("# 暂停论文交接", encoding="utf-8")
        return original(*args)

    monkeypatch.setattr(finish, "_material", pause)
    with pytest.raises(ValueError, match="paused"):
        finish.run(study, lambda _: None)
    assert "handoff" not in core.json_read(study / "workflow/finish/current.json")
