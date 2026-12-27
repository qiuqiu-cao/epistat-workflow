"""Scientific direction, pre-outcome fault tolerance and transfer of measurement definitions."""

from itertools import combinations, product

import pytest

from epistat import challenge, experiment_design, inquiry


@pytest.mark.parametrize(("x", "y", "t", "stable", "greater", "less"), [
    (.3, .2, .1, True, False, False), (.2, .3, .1, True, False, False),
    (0, 0, 0, True, False, False), (-.1, -.3, .1, False, True, False),
    (.29999, .4, .1, False, False, True), (1e308, -1e308, 1e308, False, True, False),
])
def test_directional_contrast(x, y, t, stable, greater, less):
    for expect, met in (("stable", stable), ("different", not stable), ("greater", greater), ("less", less)):
        row = dict(left="A", right="B", tolerance=t, expect=expect, meaning="signed margin")
        observed = challenge._compare([row], {"A": x}, {"B": y})[0]
        assert observed["consistent"] is met
        if x == .2 and expect == "greater":
            assert not inquiry._gap(observed)["at_boundary"]
        assert inquiry._gap(observed)["consistency_requires"] == challenge.EXPECTATIONS[expect]
        with pytest.raises(ValueError, match="Direction"):
            inquiry._gap(observed | {"consistent": not met})


def _proposed():
    return dict(budget=4, candidates={c: dict(cost=i) for c, i in zip("abcd", (1, 2, 1, 1), strict=True)},
                predictions={"zero": dict.fromkeys("abcd", False),
                             "one": dict(a=False, b=True, c=True, d=True)},
                lesson={"origin": "a", "holdout": "b"},
                validation={c: dict(source=c, code="shared.R") for c in "abcd"})


def test_fixed_panel_cost_is_not_an_adaptive_budget_or_an_independence_claim():
    plan = _proposed()
    result = experiment_design.stress_design(plan)
    assert result["fixed_panel"]["minimum_total_cost"] == 2
    assert result["lose_one_case"] == dict(status="fits", minimum_total_cost=3, panel=["c", "d"])
    assert result["lose_one_declared_source"] == result["lose_one_case"]
    failure = result["lose_one_declared_script"]
    assert failure["status"] == "impossible" and failure["discriminate_with"] == ["b", "c", "d"]
    assert result["coverage"]["unpredicted_example"] not in plan["predictions"].values()
    assert not result["coverage"]["covers_every_outcome"] and result["independence"] == "UNVERIFIED"
    del plan["validation"]["c"]["source"]
    assert experiment_design.stress_design(plan)["lose_one_declared_source"]["status"] == "undeclared"
    plan["predictions"] = {str(v): dict(zip("abcd", v, strict=True)) for v in product((False, True), repeat=4)}
    full = experiment_design.stress_design(plan)
    assert full["coverage"]["covers_every_outcome"] and full["coverage"]["unpredicted_example"] is None
    assert full["fixed_panel"]["status"] == "over_budget" and full["lose_one_case"]["status"] == "impossible"
    plan["predictions"]["duplicate"] = next(iter(plan["predictions"].values()))
    assert experiment_design.stress_design(plan)["fixed_panel"]["status"] == "impossible"
    plan["candidates"].update({f"other{i}": {} for i in range(7)})
    assert not experiment_design.stress_design(plan)["exact"]


def test_exhaustive_panels_against_literal_subsets():
    plan = _proposed()
    for outcome in product((False, True), repeat=4):
        plan["predictions"]["two"] = dict(zip("abcd", outcome, strict=True))
        result = experiment_design.stress_design(plan)
        for key in ("fixed_panel", "lose_one_case", "lose_one_declared_source", "lose_one_declared_script"):
            possible = []
            for length in range(1, 5):
                for subset in combinations("abcd", length):
                    if "b" in subset and "a" not in subset:
                        continue
                    keep = [subset] if key == "fixed_panel" else (
                        [()] if key.endswith("script") else [set(subset) - {i} for i in subset])
                    if all(len({tuple(h[c] for c in sorted(cols))
                                for h in plan["predictions"].values()}) == 3 for cols in keep):
                        possible.append(1 + sum(plan["candidates"][c]["cost"] for c in subset))
            assert result[key].get("minimum_total_cost") == min(possible, default=None)


@pytest.mark.parametrize(("expect", "values", "edge", "met"), [
    ("stable", (.01,.02), "0.02", True),
    ("different", (-.02,.03), "0.02", False),
    ("greater", (-.01,.03), "-0.01", False),
    ("less", (-.04,-.03), "0.03", True),
])
def test_decision_boundary_is_sensitivity_only(expect, values, edge, met):
    plan = dict(lesson=dict(origin="a",holdout="b"))
    observed = []
    scopes = []
    for case, x in zip("ab",values,strict=True):
        signal = dict(expect=expect, tolerance=.02, left="x", right="y", meaning="difference", observed_left=x,
                      observed_right=0, consistent=challenge.meets(x,0,.02,expect))
        observed.append(dict(case=case,signal=signal))
        scopes.append(dict(case=case,estimand="common",scope="public",code_sha256="same",
                           field_meanings={"x":"one","y":"two"}))
    result = inquiry._decision_boundary(plan,dict(observations=observed),scopes)
    assert result["boundary"] == edge and result["both_met"] is met
    assert result["status"] == "post_result_sensitivity" and not result["changes_protocol"]
    assert (result["common_range"] == "empty") == edge.startswith("-")
    scopes[0]["field_meanings"]["y"] = "different unit"
    assert inquiry._decision_boundary(plan,dict(observations=observed),scopes)["status"] == "different_measurements"
    assert inquiry._decision_boundary(plan,dict(observations=observed),scopes[:1])["status"] == "untested"


def test_prospective_transfer_reads_only_target_predictions(tmp_path, monkeypatch, reviewed_pair):
    from epistat import core
    from pathlib import Path

    old, _ = reviewed_pair
    target = tmp_path / "fresh"
    plan = core.json_read(old / "protocol/discovery.json")
    plan["lesson"]["trigger"] = "changed eligibility"
    core.json_write(target / "protocol/discovery.json", plan)
    (target / "workflow").mkdir()
    (target / "workflow/results.json").write_text("unreadable")
    real_open = Path.open

    def guarded(file, *args, **kwargs):
        if file.is_relative_to(target):
            assert file == target / "protocol/discovery.json"
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    r = inquiry.design(target, old)
    assert r["status"] == "planning_only"
    reuse = r["learning"]
    assert not reuse["transfer"] and "trigger" in reuse["changed_conditions"]
    assert "shared_source_label" in reuse["cautions"] and reuse["source_counterexamples"] == ["origin"]
    assert reuse["action"] == "try_to_reproduce_failure"
    with pytest.raises(ValueError, match="own transfer"):
        inquiry.design(target, target)


def test_blocked_source_does_not_disclose_private_material(tmp_path, monkeypatch, prediction_plan):
    from epistat import core

    path = tmp_path / "new"
    plan = prediction_plan
    core.json_write(path / "protocol/discovery.json", plan)
    monkeypatch.setattr(inquiry, "_read", lambda _: dict(status="resolve_evidence", plan_sha256="a",
                        blockers=[{"reason":"invalid", "detail":"PRIVATE DETAILS"}], actions=[]))
    row = inquiry.design(path, tmp_path)["learning"]
    assert row["status"] == "blocked_source" and "PRIVATE DETAILS" not in str(row)
