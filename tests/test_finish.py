"""Offline fixtures only. A simulated reviewer is never used for actual studies."""
import io
import json
import sys

import pytest

from epistat import convergence, core, finish


def seed(study, case="main", limit=8):
    paths = dict(protocol=case+".md", code=case+".R", data=case+".csv", result=case+".json", table=case+".txt")
    for key, name in paths.items():
        (study / name).write_text('{"private_number": 313}' if key == "result" else "private contents")
    (study / paths["data"]).write_text("x\n310\n3\n")
    paths["recalculation"] = case + "_replay.json"
    core.json_write(study / paths["recalculation"], {"private_number": {"op": "sum", "column": "x"}})
    return convergence.advance(study, case, paths, limit=limit)


def review(snapshot, issue=None):
    return dict(snapshot=snapshot, reviewer="fixture", context="independent",
                decision="revise" if issue else "accept",
                findings={issue: "fixture problem"} if issue else {},
                checks={k: dict(passed=True, evidence="fixture row") for k in convergence.CHECKS})


def saved(study):
    return core.json_read(study / "workflow/finish/current.json")


def test_returned_criteria_cannot_change_reviews_of_other_cases(tmp_path):
    expected = {"value", "design", "analysis", "challenge", "claims", "regression"}
    for name in ("pending", "accepted"):
        state = seed(tmp_path, name)
        if name == "accepted":
            state = convergence.advance(tmp_path, name, review=review(state["snapshot"]))
        assert state["criteria"] is not convergence.CHECKS
        state["criteria"].pop("design")
        assert set(convergence.CHECKS) == expected
        assert set(core.json_read(tmp_path / f"workflow/dry/{name}/current.json")["criteria"]) == expected
    fresh = seed(tmp_path, "other")
    deficient = review(fresh["snapshot"])
    deficient["checks"].pop("design")
    with pytest.raises(ValueError, match="Incomplete review coverage"):
        convergence.advance(tmp_path, "other", review=deficient)


def test_automatic_repairs_regressions_and_handoff(tmp_path):
    seed(tmp_path)
    requests = []

    def agent(row):
        case = row["case"]
        requests.append(row["action"])
        state = core.json_read(tmp_path / row["ledger"])
        if row["action"] == "review":
            issue = {1: "units", 3: "denominator"}.get(len(requests))
            reply = review(row["snapshot"], issue)
            reply["verified"] = {key: "recounted from table" for key in state["open"]}
            return {"review": reply}
        assert row["action"] == "repair"
        (tmp_path / "main.txt").write_text(str(len(requests)))
        convergence.advance(tmp_path, case)
        return {"rescan": True}

    report = finish.run(tmp_path, agent)
    assert requests == ["review", "repair", "review", "repair", "review"]
    assert report == saved(tmp_path) and report["status"] == "ready_for_user"
    assert report["sent"] is False and report["scientific_approval"] == "UNVERIFIED"
    assert report["formal_review_effect"] == "none" and report["manuscript_author"] == "Gemini"
    assert report["handoff"]["cases"][0]["history_entries"] == 3
    assert "private_number" not in json.dumps(report) and "private contents" not in json.dumps(report)
    assert finish.run(tmp_path, lambda _: pytest.fail("already reviewed")) == report
    (tmp_path / "main.txt").write_text("modified")
    assert finish.run(tmp_path, lambda _: None)["status"] == "blocked"
    assert "handoff" not in saved(tmp_path)


def test_stalled_case_does_not_starve_another_case(tmp_path):
    seed(tmp_path, "a")
    seed(tmp_path, "b")
    calls = []

    def agent(row):
        calls.append(row["case"])
        return {"rescan": True} if row["case"] == "a" else {"review": review(row["snapshot"])}

    report = finish.run(tmp_path, agent)
    assert calls == ["a", "b"] and report["status"] == "stalled" and "handoff" not in report
    assert report["actions"][0]["remaining"] == 8
    resumed = finish.run(tmp_path, lambda row: {"review": review(row["snapshot"])})
    assert resumed["status"] == "ready_for_user"
    (tmp_path / "workflow/dry/a/current.json").unlink()
    for _ in range(2):
        blocked = finish.run(tmp_path, lambda _: None)
        assert {"reason": "missing_case", "cases": ["a"]} in blocked["blockers"]
        assert "handoff" not in saved(tmp_path)


@pytest.mark.parametrize("action", ["reject", "revise"])
def test_rejected_or_exhausted_never_approved(tmp_path, action):
    state = seed(tmp_path, limit=1)
    reply = review(state["snapshot"], "analysis") | {"decision": action}
    report = finish.run(tmp_path, lambda _: {"review": reply})
    assert report["status"] == "blocked" and "handoff" not in saved(tmp_path)
    assert report["blockers"][0]["reason"] == ("blocked" if action == "reject" else "budget_exhausted")


@pytest.mark.parametrize("fault", ["self", "changed", "stale", "forged", "wrong_criteria"])
def test_cannot_use_model_opinion_as_evidence(tmp_path, fault):
    state = seed(tmp_path)
    verdict = review(state["snapshot"])
    if fault in ("forged", "wrong_criteria"):
        path = tmp_path / "workflow/dry/main/current.json"
        if fault == "forged":
            state["action"] = "checked"
        else:
            state = convergence.advance(tmp_path, "main", review=verdict)
            state["criteria"].pop("design")
        core.json_write(path, state)
        assert finish.run(tmp_path, lambda _: None)["status"] == "blocked"
    else:
        def agent(row):
            if fault == "self":
                verdict["reviewer"] = "CURRENT_CODEX"
            if fault == "changed":
                (tmp_path / "main.txt").write_text("changed during review")
            if fault == "stale":
                verdict["snapshot"] = "stale"
            return {"review": verdict}
        with pytest.raises(ValueError):
            finish.run(tmp_path, agent)
    assert "handoff" not in saved(tmp_path)


def test_empty_and_input_interruption(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(core, "study_path", lambda _: tmp_path)
    assert finish.main(["demo"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"
    state = seed(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert finish.main(["demo", "--session"]) == 1
    request, pending = map(json.loads, capsys.readouterr().out.splitlines())
    assert request["request"]["action"] == "review" and pending["status"] == "continue"
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"review": review(state["snapshot"])})))
    assert finish.main(["demo", "--session"]) == 0
    assert saved(tmp_path)["status"] == "ready_for_user"


def test_manual_case_cannot_skip_discovery(tmp_path):
    state = seed(tmp_path)
    convergence.advance(tmp_path, "main", review=review(state["snapshot"]))
    (tmp_path / "protocol").mkdir()
    core.json_write(tmp_path / "protocol/discovery.json", {})
    assert finish.inspect_study(tmp_path)["blockers"] == [{"reason": "unsealed_discovery"}]


def test_evidence_changed_during_handoff_withdraws_packet(tmp_path, monkeypatch):
    state = seed(tmp_path)
    convergence.advance(tmp_path, "main", review=review(state["snapshot"]))
    assert finish.run(tmp_path, lambda _: None)["status"] == "ready_for_user"
    material = finish._material

    def tamper(*args):
        summary = material(*args)
        (tmp_path / "main.json").write_text("{}")
        return summary

    monkeypatch.setattr(finish, "_material", tamper)
    with pytest.raises(ValueError, match="changed while preparing"):
        finish.run(tmp_path, lambda _: None)
    assert "handoff" not in saved(tmp_path)


def test_standalone_orphan_blocks_even_at_first_scan(tmp_path):
    state = seed(tmp_path)
    convergence.advance(tmp_path, "main", review=review(state["snapshot"]))
    sealed = tmp_path / "workflow/challenges/lost"
    sealed.mkdir(parents=True)
    core.json_write(sealed / "seal.json", {})
    runs = tmp_path / "workflow/dry_runs/lost/receipt"
    runs.mkdir(parents=True)
    core.json_write(runs / "sandbox.json", {})
    report = finish.inspect_study(tmp_path)
    assert report["status"] == "blocked" and "handoff" not in report
    assert report["blockers"][0]["reason"] == "missing_run_ledger"


def test_one_unreadable_case_does_not_stop_review(tmp_path, monkeypatch):
    seed(tmp_path, "a")
    seed(tmp_path, "b")
    actual = core.digest

    def read(path):
        if path.name == "current.json" and path.parent.name == "a":
            raise PermissionError("fixture only")
        return actual(path)

    monkeypatch.setattr(core, "digest", read)
    calls = []

    def agent(row):
        calls.append(row["case"])
        return {"review": review(row["snapshot"])}

    out = finish.run(tmp_path, agent)
    assert calls == ["b"] and out["blockers"][0]["case"] == "a"
    assert out["status"] == "blocked" and "handoff" not in out


@pytest.mark.parametrize("fault", ["limit", "prefix", "truncate", "missing_binding", "tampered_review", "reject"])
def test_previous_attempts_and_limits(tmp_path, fault):
    state = seed(tmp_path)
    failed = review(state["snapshot"], "unit")
    convergence.advance(tmp_path, "main", review=failed)
    (tmp_path / "main.txt").write_text("new table")
    row = convergence.advance(tmp_path, "main")
    verdict = review(row["snapshot"]) | {"verified": {"review.unit": "verified unit"}}
    state = convergence.advance(tmp_path, "main", review=verdict)
    if fault in ("prefix", "truncate"):
        assert finish.run(tmp_path, lambda _: None)["status"] == "ready_for_user"
    path = tmp_path / "workflow/dry/main/current.json"
    first = state["history"][0]
    if fault == "limit":
        state["limit"] = 12
    elif fault == "prefix":
        first["time"] = "edited"
    elif fault == "truncate":
        state["history"].pop(0)
    elif fault == "missing_binding":
        first["files"].pop("result")
    elif fault == "tampered_review":
        first["review_sha256"] = "invalid"
    else:
        first["review"]["decision"] = "reject"
        first["review_sha256"] = convergence.fingerprint(first["review"])
    core.json_write(path, state)
    for _ in range(2):
        assert finish.run(tmp_path, lambda _: None)["status"] == "blocked"
        assert "handoff" not in saved(tmp_path)


def test_legacy_budget_pinned_from_first_scan(tmp_path):
    state = seed(tmp_path)
    state.pop("budget_sha256")
    path = tmp_path / "workflow/dry/main/current.json"
    core.json_write(path, state)
    first = finish.run(tmp_path, lambda _: None)
    assert first["pins"]["main"]["budget_origin"] == "first_observed"
    state["limit"] = 12
    core.json_write(path, state)
    assert finish.run(tmp_path, lambda _: None)["status"] == "blocked"


@pytest.mark.parametrize("targets", [None, [], [{"field": "n"}]])
def test_non_target_blind_fields_must_also_be_checked(targets, monkeypatch):
    plan = {} if targets is None else {"targets": targets}
    state = dict(challenge=dict(matched_targets=0, target_count=0, blind={"different_or_missing": []}),
                 files={"result": {}})
    monkeypatch.setattr(finish.discovery, "blind_precision", lambda *args: {"differences": [
        dict(consistent=True, matches_reference=True)]})
    assert not finish._conflicted(None, state, plan)
    state["challenge"]["blind"]["different_or_missing"] = ["extra"]
    assert finish._conflicted(None, state, plan)


@pytest.mark.parametrize("scenario", ["missing_unstarted", "changed_unstarted", "missing_known_case"])
def test_saved_registration_never_disappears_or_restarts(tmp_path, scenario):
    sealed = tmp_path / "workflow/challenges/lost/seal.json"
    state = seed(tmp_path, "other")
    convergence.advance(tmp_path, "other", review=review(state["snapshot"]))
    if scenario == "missing_known_case":
        seed(tmp_path, "lost")
        finish.run(tmp_path, lambda _: None)
        (tmp_path / "workflow/dry/lost/current.json").unlink()
    sealed.parent.mkdir(parents=True)
    core.json_write(sealed, {"case": "lost"})
    if scenario != "missing_known_case":
        pending = finish.run(tmp_path, lambda _: None)
        assert pending["actions"][0]["action"] == "start_registered_challenge"
        if scenario == "missing_unstarted":
            sealed.unlink()
            sealed.parent.rmdir()
        else:
            core.json_write(sealed, {"case": "changed"})
    for _ in range(2):
        report = finish.run(tmp_path, lambda _: pytest.fail("must not start"))
        assert report["status"] == "blocked" and "handoff" not in report
        assert not report["actions"] and "challenges/lost" in report["seals"]
    with pytest.raises(ValueError, match="registration|ledger"):
        seed(tmp_path, "lost")
    seed(tmp_path, "unrelated")
    pending = finish.run(tmp_path, lambda _: None)
    assert [x["case"] for x in pending["actions"]] == ["unrelated"]
