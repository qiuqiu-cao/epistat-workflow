"""Prespecification, negative results, triggered reruns, and independent closure."""
import hashlib
from pathlib import Path

import pytest

from epistat import challenge, convergence as loop, core


@pytest.fixture
def plan():
    return dict(scope="synthetic", family="general", question="How many rows?", estimand="count",
                dictionary="x: sample value", baseline="count rows", fields={"n": "sample size"},
                claim="Same count", alternative="selection changed", decision="Check population",
                gap="Compare with new data", if_refuted="Limit the population",
                targets=[dict(field="n", source="held key", location="table", value=2, tolerance=0)],
                probe=dict(when="discrepancy", method="alternative count",
                           tests=[dict(left="n", right="b", tolerance=0, expect="stable", meaning="same count")]))


@pytest.fixture
def case(tmp_path, plan, monkeypatch):
    calls = []

    def run(code, csv, design_family):
        calls.append(code)
        assert design_family == "general"
        fail = code.endswith("fail")
        output = {"primary": {"n": 1}, "match": {"n": 2}, "probe": {"b": 2}, "other": {"b": 1},
                  "missing": {"b": None}}.get(code)
        return dict(status="failed" if fail else "ok", code_sha256=hashlib.sha256(code.encode()).hexdigest(),
                    data_sha256=core.digest(csv), output=output, raw_data_unmodified=True,
                    health_audit=dict(passed=not fail, errors=["failed"] if fail else [], warnings=[]))

    monkeypatch.setattr(loop.r_sandbox, "run_r_in_sandbox", run)
    monkeypatch.setattr(core, "code_fingerprint", lambda: "engine")
    core.json_write(tmp_path / "plan.json", plan)
    (tmp_path / "data.csv").write_text("x\n1\n2\n")
    (tmp_path / "a.R").write_text("primary")
    (tmp_path / "b.R").write_text("probe")
    challenge.prepare(tmp_path, "trial", "plan.json", "data.csv")
    return calls


def start(path, **kw):
    return loop.advance(path, "trial", {"code": "a.R", "probe": "b.R"}, run_r="general", **kw)


def accept(state, **kw):
    return dict(snapshot=state["snapshot"], reviewer="reviewer", context="independent", decision="accept",
                checks={k: dict(passed=True, evidence="fixture test") for k in state["criteria"]}, **kw)


@pytest.mark.parametrize("bad", [None, -1, True, float("nan"), float("inf"), "1"])
def test_tolerance_must_be_finite_numeric(plan, bad):
    plan["targets"][0]["tolerance"] = bad
    with pytest.raises(ValueError):
        challenge.validate(plan)


def test_blind_packet_and_no_retrospective_registration(tmp_path, case):
    blind = core.json_read(tmp_path / "workflow/challenges/trial/blind.json")
    assert set(blind) == {"question", "estimand", "dictionary", "baseline", "fields"}
    assert "held key" not in str(blind)
    with pytest.raises(FileExistsError):
        challenge.prepare(tmp_path, "trial", "plan.json", "data.csv")
    start(tmp_path)
    with pytest.raises(ValueError, match="retrospectively"):
        challenge.prepare(tmp_path, "trial", "plan.json", "data.csv")
    with pytest.raises(ValueError, match="case"):
        challenge.prepare(tmp_path, "../", "plan.json", "data.csv")
    with pytest.raises(ValueError, match="study-local"):
        challenge.prepare(tmp_path, "outside", "plan.json", Path(__file__).resolve())


@pytest.mark.parametrize("file", ["data.csv", "plan.json", "workflow/challenges/trial/blind.json"])
def test_lock_before_first_run(tmp_path, case, file):
    path = tmp_path / file
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="Frozen"):
        start(tmp_path)
    assert not case


@pytest.mark.parametrize("key", ["result", "data", "diagnostic", "seal", "protocol", "question"])
def test_no_manual_overrides(tmp_path, case, key):
    with pytest.raises(ValueError, match="replace"):
        loop.advance(tmp_path, "trial", {key: "data.csv"})
    assert not case


def test_declared_comparison_without_known_answer(plan):
    del plan["targets"]
    plan["tests"] = plan.pop("probe")["tests"]
    plan["fields"]["b"] = "sample size B"
    plan["tests"][0].update(expect="different", tolerance=.5)
    challenge.validate(plan)
    assert challenge.assess(plan, {"n": 1, "b": 1.5})["route"] == "narrow_claim"
    assert challenge.assess(plan, {"n": 1, "b": 2})["route"] == "challenge_transfer"
    for bad in (None, True, float("inf")):
        assert challenge.assess(plan, {"n": 1, "b": bad})["missing"] == ["b"]
    plan["tests"][0]["right"] = "n"
    with pytest.raises(ValueError):
        challenge.validate(plan)


def test_trigger_and_reference_only(plan):
    assert challenge.assess(plan, {"n": 2})["route"] == "challenge_transfer"
    plan["probe"]["when"] = "always"
    assert challenge.assess(plan, {"n": 2})["route"] == "run_probe"
    assert challenge.assess(plan, {"n": 1}, {"b": 1})["route"] == "audit_reference"
    plan["scope"] = "private"
    with pytest.raises(ValueError):
        challenge.validate(plan)


def test_challenge_requires_independent_reconciliation(tmp_path, case):
    x = start(tmp_path)
    assert x["challenge"]["route"] == "narrow_claim"
    assert x["challenge"]["matched_targets"] == 0 and x["challenge"]["target_count"] == 1
    assert x["challenge"]["novelty"] == "UNVERIFIED" and x["action"] == "review"
    assert loop.advance(tmp_path, "trial") == x
    bad = loop.advance(tmp_path, "trial", review=accept(x))
    assert bad["action"] == "repair" and set(bad["open"]) == {"limit.challenge", "limit.reference"}
    (tmp_path / "report.md").write_text("Disclosed")
    fixed = loop.advance(tmp_path, "trial", {"manuscript": "report.md"})
    assert fixed["action"] == "review"
    review = accept(fixed, verified={k: "report.md" for k in bad["open"]})
    ok = loop.advance(tmp_path, "trial", review=review)
    assert ok["action"] == "checked" and ok["scientific_approval"] == "UNVERIFIED"
    assert loop.advance(tmp_path, "trial") == ok
    assert case == ["primary", "probe"]


@pytest.mark.parametrize("file,code,issue", [("a.R", "fail", "sandbox"), ("b.R", "fail", "probe.sandbox"),
                                             ("b.R", "missing", "incomplete_output")])
def test_failed_run_cannot_close(tmp_path, case, file, code, issue):
    (tmp_path / file).write_text(code)
    x = start(tmp_path)
    assert x["action"] == "repair" and issue in x["open"]
    if file == "a.R":
        assert case == ["fail"]
    with pytest.raises(ValueError, match="mechanical"):
        loop.advance(tmp_path, "trial", review=accept(x))


def test_retain_earlier_counterexample_and_rerun_only_changes(tmp_path, case):
    first = start(tmp_path)
    (tmp_path / "b.R").write_text("other")
    second = loop.advance(tmp_path, "trial")
    assert second["challenge"]["route"] == "audit_reference" and case == ["primary", "probe", "other"]
    assert second["history"][0]["challenge"] == first["challenge"]
    (tmp_path / "a.R").write_text("match")
    third = loop.advance(tmp_path, "trial")
    assert third["challenge"]["route"] == "challenge_transfer"
    assert "previous" in third["limitations"] and "diagnostic" not in third["files"]
    assert len(third["history"]) == 2 and case[-1] == "match"
    with pytest.raises(ValueError, match="independent"):
        loop.advance(tmp_path, "trial", review=accept(first))


def test_budget_includes_unreviewed_attempt(tmp_path, case):
    first = start(tmp_path, limit=1)
    (tmp_path / "a.R").write_text("match")
    with pytest.raises(ValueError, match="Last attempt"):
        loop.advance(tmp_path, "trial")
    assert case == ["primary", "probe"]
    (tmp_path / "a.R").write_text("primary")
    ok = loop.advance(tmp_path, "trial", review=accept(first, verified={
        "limit.challenge": "report", "limit.reference": "report"}))
    assert ok["action"] == "checked"
    (tmp_path / "note").write_text("changed")
    with pytest.raises(ValueError, match="Budget"):
        loop.advance(tmp_path, "trial", {"claims": "note"})


@pytest.mark.parametrize("key", ["diagnostic", "result", "seal"])
def test_changed_receipt_is_rejected(tmp_path, case, key):
    x = start(tmp_path)
    path = tmp_path / x["files"][key]["path"]
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="Changed"):
        loop.advance(tmp_path, "trial")


def answer(path, **changes):
    response = dict(reviewer="reader", context="restricted prompt", values={"n": 1},
                    question_sha256=core.digest(path / "workflow/challenges/trial/blind.json"),
                    data_sha256=core.digest(path / "data.csv"))
    core.json_write(path / "response.json", response | changes)
    return dict(blind_answer="response.json")


def test_blind_answer_is_locked_and_timing_is_permanent(tmp_path, case):
    start(tmp_path)
    x = loop.advance(tmp_path, "trial", answer(tmp_path))
    assert x["challenge"]["blind"]["binding"] == "late_binding" and "blind" in x["limitations"]
    assert loop.advance(tmp_path, "trial") == x
    with pytest.raises(ValueError, match="replace"):
        loop.advance(tmp_path, "trial", answer(tmp_path, values={"n": 2}))


@pytest.mark.parametrize("values,expected", [({}, 0), ({"n": True}, 0), ({"n": 1}, 1)])
def test_blind_missing_in_denominator(tmp_path, case, values, expected):
    files = dict(code="a.R", probe="b.R")
    with pytest.raises(ValueError, match="respondent"):
        loop.advance(tmp_path, "trial", files | answer(tmp_path, data_sha256="wrong"), run_r="general")
    x = loop.advance(tmp_path, "trial", files | answer(tmp_path, values=values), run_r="general")
    b = x["challenge"]["blind"]
    assert b["binding"] == "before_first_run" and b["denominator"] == 1
    assert b["agreement"] == expected and ("blind" in x["limitations"]) == (expected == 0)


def test_unreviewed_original_result_remains_bound(tmp_path, case):
    first = start(tmp_path)
    (tmp_path / "a.R").write_text("match")
    loop.advance(tmp_path, "trial")
    (tmp_path / first["files"]["result"]["path"]).write_text("{}")
    with pytest.raises(ValueError, match="evidence"):
        loop.advance(tmp_path, "trial")


@pytest.mark.parametrize("links", [{"probe": "plan.json"}, {"manuscript": "absent.txt"},
                                   {"bad.key": "plan.json"}, {"probe": "absent.R"}])
def test_invalid_binding_prevents_primary(tmp_path, case, links):
    with pytest.raises((ValueError, FileNotFoundError)):
        loop.advance(tmp_path, "trial", dict(code="a.R", probe="b.R") | links, run_r="general")
    assert not case
    assert not (tmp_path / "workflow/dry_runs/trial").exists()


@pytest.mark.parametrize("limit", [1, 3])
def test_recover_interruption_before_commit(tmp_path, case, monkeypatch, limit):
    original = loop.tasks._atomic_json

    def interrupt(path, obj):
        if path.name == "current.json" and "pending" not in obj:
            raise OSError("simulated interruption")
        return original(path, obj)

    with monkeypatch.context() as m:
        m.setattr(loop.tasks, "_atomic_json", interrupt)
        with pytest.raises(OSError, match="interruption"):
            start(tmp_path, limit=limit)
    assert case == ["primary", "probe"]
    links = dict(code="a.R", probe="b.R") | answer(tmp_path)
    x = loop.advance(tmp_path, "trial", links, run_r="general", limit=limit)
    assert len(x["history"][0]["interrupted_runs"]) == 2
    assert "interruption" in x["open"]
    if limit == 1:
        assert x["action"] == "budget_exhausted" and case == ["primary", "probe"]
    else:
        assert x["challenge"]["blind"]["binding"] == "late_binding"
        assert x["action"] == "review" and case == ["primary", "probe"] * 2
        assert loop.advance(tmp_path, "trial") == x
        closed = loop.advance(tmp_path, "trial", review=accept(x))
        assert closed["action"] == "repair" and "interruption" in closed["open"]
        old = x["history"][0]["interrupted_runs"][0]["path"]
        (tmp_path / old).write_text("{}")
        with pytest.raises(ValueError, match="interrupted"):
            loop.advance(tmp_path, "trial")

def test_boundary_and_changed_disagreement(plan):
    plan["targets"][0].update(value=.3, tolerance=.1)
    plan["probe"]["when"] = "always"
    plan["probe"]["tests"][0]["tolerance"] = .1
    within = challenge.assess(plan, {"n": .4}, {"b": .3})
    assert within["route"] == "challenge_transfer" and within["matched_targets"] == 1
    outside = challenge.assess(plan, {"n": .4000000000000001}, {"b": .3})
    reverse = challenge.assess(plan, {"n": .1}, {"b": .3})
    assert outside["route"] == reverse["route"] == "narrow_claim"
    assert challenge.contradictions(outside) != challenge.contradictions(reverse)
    other = challenge.assess(plan, {"n": .4}, {"b": .1})
    assert challenge.contradictions(outside) - challenge.contradictions(other)


def test_same_route_but_different_failure_requires_review(tmp_path, case, monkeypatch):
    x = start(tmp_path)
    runner = loop.r_sandbox.run_r_in_sandbox

    def rerun(*args, **kwargs):
        return runner(*args, **kwargs) | {"output": {"b": 0}}

    monkeypatch.setattr(loop.r_sandbox, "run_r_in_sandbox", rerun)
    (tmp_path / "b.R").write_text("other")
    y = loop.advance(tmp_path, "trial")
    assert x["challenge"]["route"] == y["challenge"]["route"] == "narrow_claim"
    assert "previous" in y["limitations"]


def test_moving_native_result_does_not_make_it_manual(tmp_path, case, monkeypatch):
    row = start(tmp_path)
    receipt = core.json_read(tmp_path / row["files"]["result"]["path"])
    monkeypatch.setattr(core, "code_fingerprint", lambda: "other")
    for old in (False, True):
        if old:
            del receipt["runner"]
        for ext in ("json", "txt"):
            name = "tally." + ext
            core.json_write(tmp_path / name, receipt)
            bindings = dict(code="a.R", data="data.csv", protocol="plan.json", result=name)
            with pytest.raises(ValueError, match="native.*manual"):
                loop.advance(tmp_path, f"copy{int(old)}{ext}", bindings)
    core.json_write(tmp_path / "external.json", dict(runner="outside", output={"n": 2}))
    assert loop.advance(tmp_path, "manual", dict(bindings, result="external.json"))["action"] == "review"


def test_external_program_metadata_is_not_a_native_receipt(tmp_path, case):
    from epistat import finish

    row = dict(runner={"program": "R 4.4", "family": "poisson"}, output={"boxes": 3, "items": 20})
    for ext in ("txt", "json"):
        core.json_write(tmp_path / ("outside." + ext), row)
    for case_id, keys in (("one", ["json", "txt"]), ("two", ["txt", "json"])):
        bindings = dict(code="a.R", data="data.csv", protocol="plan.json",
                        result="outside." + keys[0], diagnostic="outside." + keys[1])
        state = loop.advance(tmp_path, case_id, bindings)
        assert state["action"] == "review"
        assert loop.advance(tmp_path, case_id, review=accept(state))["action"] == "checked"
    assert finish.inspect_study(tmp_path)["checked_cases"] == ["one", "two"]


@pytest.mark.parametrize("fault", ["other_provenance", "missing_plan"])
def test_unrelated_registration_must_not_prevent_independent_recomputation(tmp_path, case, monkeypatch, fault):
    from epistat import finish

    start(tmp_path)
    bindings = dict(data="data.csv", code="a.R", protocol="plan.json")
    loop.advance(tmp_path, "other", bindings, run_r="general")
    if fault == "other_provenance":
        path = tmp_path / "protocol/provenance/broken data.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        core.json_write(path, {})
    else:
        path = tmp_path / "workflow/finish/current.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        core.json_write(path, {"seals": {"workflow/discovery/seal.json": "1" * 64}})
    monkeypatch.setattr(core, "code_fingerprint", lambda: "another engine")
    report = finish.inspect_study(tmp_path)
    assert report["blockers"] and "handoff" not in report
    allowed = {"other", "trial"} if fault == "other_provenance" else {"other"}
    assert {a["case"] for a in report["actions"] if a["action"] == "rerun"} == allowed


def test_stale_execution_keeps_checked_replication_blocker(tmp_path, case, monkeypatch):
    from epistat import finish

    first = start(tmp_path)
    loop.advance(tmp_path, "trial", review=accept(first, verified={
        "limit."+k: "synthetic fixture" for k in first["limitations"]}))
    assert finish.inspect_study(tmp_path)["blockers"][0]["reason"] == "check_replication"
    monkeypatch.setattr(core, "code_fingerprint", lambda: "other")
    report = finish.inspect_study(tmp_path)
    assert not report["actions"] and report["blockers"][0]["reason"] == "check_replication"


def test_resume_before_first_result_preserves_limit(tmp_path, case, monkeypatch):
    with monkeypatch.context() as m:
        def interrupted(*args, **kwargs):
            raise OSError("interrupted R")

        m.setattr(loop.r_sandbox, "run_r_in_sandbox", interrupted)
        with pytest.raises(OSError, match="interrupted R"):
            start(tmp_path, limit=2)
    x = loop.advance(tmp_path, "trial", limit=8)
    assert x["limit"] == 2 and len(x["history"]) == 1
    assert x["history"][0]["interrupted_runs"][0]["sha256"] is None
    assert x["action"] == "review" and case == ["primary", "probe"]


def test_engine_change_on_pending_pair_preserves_attempt_and_denies_delayed_review(tmp_path, case, monkeypatch):
    from epistat import finish, workflow

    first = start(tmp_path, limit=3)
    path = tmp_path / "workflow/dry/trial/current.json"
    baseline = path.read_bytes()
    monkeypatch.setattr(core, "code_fingerprint", lambda: "changed")
    report = finish.inspect_study(tmp_path)
    assert [a["action"] for a in report["actions"]] == ["rerun"] and "handoff" not in report
    assert workflow.dry_status(tmp_path, [])["trial"] == "needs_review"
    with pytest.raises(loop.StaleExecution):
        loop.advance(tmp_path, "trial", review=accept(first))
    assert path.read_bytes() == baseline and case == ["primary", "probe"]
    second = loop.advance(tmp_path, "trial")
    assert case == ["primary", "probe"] * 2 and second["action"] == "review"
    assert second["history"][0]["files"] == first["files"]
    assert second["history"][0]["disposition"] == "replaced_before_review"
    assert second["limit"] == first["limit"] and second["snapshot"] != first["snapshot"]
    for key in ("result", "diagnostic"):
        assert core.json_read(tmp_path / second["files"][key]["path"])["runner"]["program"] == "changed"
    accepted = loop.advance(tmp_path, "trial", review=accept(second, verified={
        "limit."+k: "synthetic fixture" for k in second["limitations"]}))
    assert accepted["action"] == "checked" and workflow.dry_status(tmp_path, [])["trial"] == "checked"


@pytest.mark.parametrize("pending", [True, False])
def test_no_extra_slot_after_program_drift(tmp_path, case, monkeypatch, pending):
    from epistat import finish

    first = start(tmp_path, limit=1)
    if not pending:
        loop.advance(tmp_path, "trial", review=accept(first, verified={
            "limit."+k: "synthetic fixture" for k in first["limitations"]}))
    path = tmp_path / "workflow/dry/trial/current.json"
    baseline = path.read_bytes()
    monkeypatch.setattr(core, "code_fingerprint", lambda: "different")
    report = finish.inspect_study(tmp_path)
    assert not report["actions"] and report["blockers"][0]["reason"] == "budget_exhausted"
    if not pending:
        assert any(b["reason"] == "check_replication" for b in report["blockers"])
    with pytest.raises(ValueError, match="Program changed|Last attempt"):
        loop.advance(tmp_path, "trial")
    assert path.read_bytes() == baseline and case == ["primary", "probe"]


@pytest.mark.parametrize("target", ["execution", "family", "probe_execution", "diagnostic"])
def test_missing_or_mismatched_runner_cannot_pass_as_manual_evidence(tmp_path, case, target):
    from epistat import finish

    state = start(tmp_path)
    if target == "diagnostic":
        state["probe_execution"]["execution"] = state["execution"]
    else:
        del state[target]
    core.json_write(tmp_path / "workflow/dry/trial/current.json", state)
    assert finish.inspect_study(tmp_path)["status"] == "blocked"
    with pytest.raises((ValueError, KeyError)):
        loop.advance(tmp_path, "trial", review=accept(state))
    assert case == ["primary", "probe"]
