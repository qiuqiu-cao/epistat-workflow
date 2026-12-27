"""Contrast intervals must survive review without collapsing uncertainty into a negative."""
from itertools import combinations_with_replacement

import pytest

from epistat import challenge, convergence, core, discovery, finish, inquiry, paper_evidence


def test_all_closed_interval_relations_against_an_independent_finite_oracle():
    # Piecewise-linear predicates change only at 0 and +/-margin.
    # Half-grid representatives also test the interior and both closed endpoints.
    for lo, hi in combinations_with_replacement(range(-5, 6), 2):
        for margin in range(4):
            for k, predicate in {
                "stable": lambda x: -margin <= x <= margin,
                "different": lambda x: x < -margin or x > margin,
                "greater": lambda x: x > margin,
                "less": lambda x: x < -margin,
            }.items():
                possible = {predicate(x / 2) for x in range(2*lo, 2*hi + 1)}
                expected = possible.pop() if len(possible) == 1 else None
                assert challenge.interval_verdict(lo, hi, margin, k) is expected


def comparison():
    return dict(left="a", right="b", meaning="contrast exceeds margin", tolerance=1, expect="greater",
                interval={"lower": "lo", "upper": "hi", "basis": "fixed synthetic identification region"})


def plan():
    return dict(scope="synthetic", family="general", question="contrast?", estimand="difference",
                dictionary="table", baseline="sum", claim="over margin", alternative="ambiguous",
                decision="assess", gap="unobserved", if_refuted="limit",
                fields={k: k + " units" for k in ("a", "b", "lo", "hi")}, tests=[comparison()])


def test_validation_result_and_public_scope():
    base = plan()
    for bad in [None, [], {}, {"lower": "lo", "upper": "hi", "basis": " ", "extra": 3},
                *[comparison()["interval"] | {"lower": x} for x in ["hi", "unknown", "a", "", [], None]]]:
        with pytest.raises(ValueError):
            challenge.validate(base | {"tests": [comparison() | {"interval": bad}]})
    with pytest.raises(ValueError):
        challenge.validate(base | {"probe": dict(when="always", method="s", tests=[comparison()])})
    for invalid in [(2, 1), (4, 5), (-3, 0)]:
        report = challenge.assess(base, dict(a=3, b=1, lo=invalid[0], hi=invalid[1]))
        assert report["invalid_intervals"] == [0] and report["route"] == "repair_output"
    base["tests"][0]["secret"] = "not for the report"
    report = challenge.assess(base, dict(a=3, b=1, lo=-2, hi=4))
    test = challenge.public_row("tests", report["tests"][0])
    assert "secret" not in test and test["point_consistent"] and test["consistent"] is None
    assert report["route"] == "inconclusive" and not challenge.contradictions(report)
    assert inquiry._gap(test)["criterion_minus_tolerance"] == "-3"
    assert challenge.assess(base, dict(a=1, b=1, lo=-1, hi=1))["route"] == "narrow_claim"


def setup_study(study, monkeypatch, *, invalid=False, uncertain_control=False, change_basis=False,
                consensus=False, budget=None):
    from hashlib import sha256
    scripts = dict(anchor="analysis/a.R", origin="analysis/b.R", holdout="analysis/b.R")
    if consensus:
        scripts["third"]="analysis/b.R"
    (study/"analysis").mkdir(parents=True)
    (study/"protocol").mkdir()
    (study/"analysis/a.R").write_text("anchor")
    (study/"analysis/b.R").write_text("contrast")
    for name in scripts:
        protocol = plan()
        if name == "anchor":
            protocol["targets"] = [dict(field="a", value=3, tolerance=0, source="fixture", location="row")]
            if not uncertain_control:
                protocol.pop("tests")
        if name == "holdout" and change_basis:
            protocol["tests"][0]["interval"]["basis"] = "other bounds"
        core.json_write(study/f"{name}.json", protocol)
        (study/f"{name}.csv").write_text("id\n"+name)
        challenge.prepare(study, name, f"{name}.json", f"{name}.csv")
    prediction = dict(question="detect uncertainty", decision="check", closest="fixture",
        anchors=[dict(source=x, location="row", facet="test", observation=x) for x in "ab"],
        replication="anchor", budget=3,
        candidates={k: dict(cost=1, signal=0) for k in ("origin", "holdout")},
        predictions={f"h{i}{j}":dict(origin=bool(i), holdout=bool(j)) for i in (0,1) for j in (0,1)},
        lesson=dict(origin="origin", holdout="holdout", trigger="toy", method="sum", exclude="real"),
        validation={k:dict(code=v,cohort=k,source=k) for k,v in scripts.items()})
    if consensus:
        prediction["candidates"]["third"] = dict(cost=1,signal=0)
        prediction.update(budget=4, predictions={f"h{i}":dict(origin=bool(i),holdout=True,third=True)
                                                 for i in (0,1)})
    if budget is not None:
        prediction["budget"]=budget
    core.json_write(study/"protocol/discovery.json", prediction)
    def fake(code, csv, design_family):
        lower = 5 if invalid else 2 if csv.stem=="holdout" else 0
        return dict(status="ok", code_sha256=sha256(code.encode()).hexdigest(), data_sha256=core.digest(csv),
                    output=dict(a=3,b=1,lo=lower,hi=3), raw_data_unmodified=True,
                    health_audit=dict(passed=True, errors=[], warnings=[]))
    monkeypatch.setattr(convergence.r_sandbox, "run_r_in_sandbox", fake)
    monkeypatch.setattr(core, "code_fingerprint", lambda: "fixture")
    discovery.drive(study, prepare=True)
    return discovery.drive(study, scripts=scripts)


def test_no_false_discrimination_and_bounded_handoff(tmp_path, monkeypatch):
    result = setup_study(tmp_path, monkeypatch)
    assert result["budget_left"] == 0
    assert result["observations"]["origin"]["excluded"] == []
    assert result["remaining"] == ["h01", "h11"]
    assert result["follow_up"]["single_conflicts"] == {"h00":"holdout","h10":"holdout"}
    assert result["status"] == result["lesson_status"] == "inconclusive"
    assert "handoff" not in finish.inspect_study(tmp_path)
    for name in ("anchor", "origin", "holdout"):
        state = core.json_read(tmp_path / f"workflow/dry/{name}/current.json")
        assert ("inconclusive" in state["limitations"]) == (name=="origin")
        fake = dict(context="independent",reviewer="test_fixture",snapshot=state["snapshot"],decision="accept",
                    verified={"limit."+k: "fixture limitation" for k in state["limitations"]},
                    checks={k: dict(passed=True,evidence="synthetic only") for k in state["criteria"]})
        assert convergence.advance(tmp_path,name,review=fake)["action"] == "checked"
    decision = inquiry.investigate(tmp_path)
    assert decision["next_step"] == "retain_uncertainty"
    assert decision["remaining"] == result["remaining"]
    assert decision["decision_boundary"]["common_range"] == "empty"
    assert not decision["decision_boundary"]["both_met"]
    assert decision["revisit_first"] == ["holdout"]
    packet = paper_evidence.evidence(tmp_path)
    assert packet["formal_review_effect"] == "none"
    assert "证据不足" in paper_evidence.summary(packet)


def test_unresolved_control_invalid_bounds_and_method_drift(tmp_path, monkeypatch):
    assert setup_study(tmp_path/"first", monkeypatch, uncertain_control=True)["status"] == "check_replication"
    assert "handoff" not in finish.inspect_study(tmp_path/"first")
    assert setup_study(tmp_path/"second", monkeypatch, invalid=True)["status"] == "repair_or_review_case"
    state = core.json_read(tmp_path/"second/workflow/dry/origin/current.json")
    assert state["action"]=="repair" and state["history"][0]["issues"]["invalid_intervals"] == [0]
    with pytest.raises(ValueError,match="same registered comparison"):
        setup_study(tmp_path/"third", monkeypatch, change_basis=True)


def test_residual_consensus_does_not_hide_an_actual_budget_or_prerequisite(tmp_path,monkeypatch):
    study=tmp_path/"terminal"
    run=setup_study(study,monkeypatch,consensus=True)
    assert run["remaining"]==["h0","h1"] and run["budget_left"]==2
    assert run["status"]=="inconclusive" and run["follow_up"]["action"]=="retain_uncertainty"
    assert set(run["observations"])=={"origin","anchor"}
    assert "handoff" not in finish.inspect_study(study)
    for key in run["observations"]:
        state=core.json_read(study/f"workflow/dry/{key}/current.json")
        reply=dict(context="independent",reviewer="fixture",decision="accept",snapshot=state["snapshot"],
                   checks={k:dict(passed=True,evidence="synthetic validation") for k in state["criteria"]},
                   verified={"limit."+k:"synthetic only" for k in state["limitations"]})
        assert convergence.advance(study,key,review=reply)["action"]=="checked"
    assert "handoff" in finish.inspect_study(study)
    assert inquiry.investigate(study)["next_step"]=="retain_uncertainty"
    limited=setup_study(tmp_path/"limited",monkeypatch,budget=2)
    assert limited["follow_up"]["action"]=="budget_limit"
    assert "handoff" not in finish.inspect_study(tmp_path/"limited")


def test_exact_point_and_zero_width_interval_match_above_decimal_precision():
    t=10**28
    for rule in challenge.EXPECTATIONS:
        for x in (t-1,t,t+1,-t-1,-t,-t+1):
            assert challenge.interval_verdict(x,x,t,rule)==challenge.meets(x,0,t,rule)
