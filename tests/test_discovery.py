"""Fixed predictions, actual sandbox receipts, selection under a budget, and review isolation."""
import hashlib

import pytest

from epistat import challenge, convergence, core, discovery


@pytest.fixture
def design():
    return dict(question="Where does a harmonisation check fail?", decision="test alternative",
                closest="known limitations", anchors=[
                    dict(source=s, location="format", facet="coding", observation=o)
                    for s, o in (("A", "labels"), ("B", "numbers"))],
                replication="anchor", budget=4,
                candidates={"local": {"cost": 1, "signal": 0}, "other": {"cost": 2, "signal": 0}},
                predictions={"none": {"local": False, "other": False},
                             "source": {"local": True, "other": False},
                             "both": {"local": True, "other": True}},
                lesson=dict(origin="local", holdout="other", trigger="matching designs",
                            method="test timing", exclude="other structures"))


def test_discrimination_and_cost_rank(design):
    all_models = list(design["predictions"])
    ranks = discovery.rank(design, all_models, {}, 3)
    assert [r["case"] for r in ranks] == ["local", "other"]
    assert ranks[0]["pairs"] == 2
    assert not discovery.rank(design, ["none"], {}, 3)
    assert not discovery.rank(design, all_models, {"local"}, 1)
    design["predictions"]["fourth"] = dict(local=True, other=True)
    assert discovery.rank(design, list(design["predictions"]), {}, 3)[0]["case"] == "other"


@pytest.mark.parametrize("error", ["cost", "budget", "unlocated", "same", "truthy", "holdout"])
def test_invalid_plan(design, error):
    if error == "cost":
        design["candidates"]["other"]["cost"] = 0
    if error == "budget":
        design["budget"] = True
    if error == "unlocated":
        design["anchors"][1]["location"] = ""
    if error == "same":
        design["anchors"][1]["source"] = "A"
    if error == "truthy":
        design["predictions"]["none"]["local"] = 1
    if error == "holdout":
        design["lesson"]["origin"] = "other"
    with pytest.raises(ValueError):
        discovery.validate(design)


@pytest.fixture
def setup(tmp_path, design, monkeypatch):
    scripts, calls = {}, []
    outputs = {"anchor": {"n": 3}, "local": {"n": 2, "k": 1}, "other": {"n": 2, "k": 1}}
    (tmp_path / "analysis").mkdir()
    (tmp_path / "protocol").mkdir()

    def simulate(code, csv, design_family):
        calls.append(code)
        output = outputs[code]
        ok = output is not None
        return dict(status="ok" if ok else "failed", code_sha256=hashlib.sha256(code.encode()).hexdigest(),
                    output=output, data_sha256=core.digest(csv), raw_data_unmodified=True,
                    health_audit=dict(passed=ok, errors=[] if ok else ["failed"], warnings=[]))

    monkeypatch.setattr(convergence.r_sandbox, "run_r_in_sandbox", simulate)
    monkeypatch.setattr(core, "code_fingerprint", lambda: "engine")
    for name in outputs:
        (tmp_path / f"{name}.csv").write_text("label\n"+name)
        scripts[name] = f"analysis/{name}.R"
        (tmp_path / scripts[name]).write_text(name)
        anchor = name == "anchor"
        plan = dict(scope="synthetic", family="general", question="question", estimand="count",
                    dictionary="label", baseline="count", claim="value", alternative="other value",
                    decision="audit", gap="transfer", if_refuted="narrow", fields={"n": "count"},
                    targets=[dict(field="n", value=3 if anchor else 2, tolerance=.1,
                                  source="protocol", location="table")])
        if not anchor:
            plan["fields"]["k"] = "second count"
            plan["tests"] = [dict(left="n", right="k", expect="different", tolerance=0, meaning="different")]
        core.json_write(tmp_path / f"{name}.json", plan)
        challenge.prepare(tmp_path, name, f"{name}.json", f"{name}.csv")
    seal = core.json_read(tmp_path / "workflow/challenges/anchor/seal.json")
    core.json_write(tmp_path / "answer.json", dict(reviewer="independent", context="fixture", values={"n":3.1},
                    question_sha256=seal["blind_sha256"], data_sha256=seal["data_sha256"]))
    core.json_write(tmp_path / "protocol/discovery.json", design)
    return scripts, calls, outputs


def accept(study, name):
    x = core.json_read(study / f"workflow/dry/{name}/current.json")
    review = dict(context="independent", reviewer="reader", snapshot=x["snapshot"], decision="accept",
                  verified={"limit."+k: "fixture evidence" for k in x["limitations"]},
                  checks={k: dict(passed=True, evidence="test") for k in x["criteria"]})
    assert convergence.advance(study, name, review=review)["action"] == "checked"


def test_flow_freeze_execute_then_review(tmp_path, setup):
    scripts, calls, _ = setup
    assert discovery.drive(tmp_path, prepare=True, blind="answer.json")["next_case"] == "anchor"
    assert not calls
    report = discovery.drive(tmp_path, scripts=scripts)
    assert calls == ["anchor", "local", "other"] and report["remaining"] == ["both"]
    assert report["budget_left"] == 0 and report["lesson_status"] == "pending_evidence"
    assert report["follow_up"]["pending_reviews"] == ["anchor", "local", "other"]
    assert report["follow_up"]["action"] == "independent_review"
    assert report["follow_up"]["single_conflicts"] == {"source": "other"}
    local = report["observations"]["local"]
    assert local["excluded"] == ["none"] and local["retained"] == ["source", "both"]
    assert local["signal_index"] == 0 and local["signal"]["observed_left"] == 2
    assert core.digest(tmp_path / local["result"]["path"]) == local["result"]["sha256"]
    anchor = report["observations"]["anchor"]
    assert anchor["blind"]["agreement"] == 0 and anchor["precision"]["within_tolerance"] == 1
    assert discovery.drive(tmp_path, scripts=scripts) == report and len(calls) == 3
    for case in scripts:
        accept(tmp_path, case)
    reviewed = discovery.drive(tmp_path)
    assert reviewed["lesson_status"] == "local_candidate"
    assert reviewed["novelty"] == "UNVERIFIED" and reviewed["formal_review_effect"] == "none"
    with pytest.raises(ValueError, match="replace"):
        discovery.drive(tmp_path, prepare=True)


@pytest.mark.parametrize("fault", ["failed", "contrary", "no_budget", "control", "null_transfer", "anchor"])
def test_stop_or_preserve_evidence(tmp_path, setup, design, fault):
    scripts, calls, outputs = setup
    if fault == "failed":
        outputs["anchor"] = None
    if fault == "contrary":
        outputs["local"]["k"] = 2
    if fault == "no_budget":
        design["budget"] = 2
        core.json_write(tmp_path/"protocol/discovery.json",design)
    if fault == "control":
        outputs["local"]["n"] = 999
    if fault == "null_transfer":
        outputs["other"]["k"] = 2
    if fault == "anchor":
        outputs["anchor"]["n"] = 8
    discovery.drive(tmp_path, prepare=True)
    report = discovery.drive(tmp_path, scripts=scripts)
    if fault == "failed":
        assert calls == ["anchor"] and report["status"] == "repair_or_review_case"
        assert report["recovery"]["action"] == "repair" and report["recovery"]["issues"]
    if fault == "contrary":
        assert calls == ["anchor","local"] and report["remaining"] == ["none"]
    if fault == "no_budget":
        assert report["status"] == "budget_or_no_discriminator" and calls == ["anchor", "local"]
        assert report["follow_up"]["action"] == "budget_limit"
    if fault == "control":
        assert report["status"] == "check_controls" and "other" not in calls
        assert report["follow_up"]["single_conflicts"] == {}
        assert "excluded" not in report["observations"]["local"]
    if fault == "null_transfer":
        assert report["lesson_status"] == "not_supported"
    if fault == "anchor":
        assert calls == ["anchor"] and report["status"] == "check_replication"
        failure, = report["observations"]["anchor"]["failed_controls"]
        assert failure["kind"] == "targets" and failure["comparison"]["actual"] == 8
        assert report["budget_left"] == 3 and report["next_case"] is None
        assert report["remaining"] == list(design["predictions"])
        accept(tmp_path, "anchor")
        reviewed = discovery.drive(tmp_path, scripts=scripts)
        assert calls == ["anchor"] and reviewed["lesson_status"] == "not_tested"
        assert reviewed["follow_up"]["action"] == "check_replication"


@pytest.mark.parametrize("drift", ["data", "answer", "plan", "result", "status", "score", "script"])
def test_evidence_cannot_be_swapped(tmp_path, setup, drift):
    scripts, calls, _ = setup
    discovery.drive(tmp_path, prepare=True, blind="answer.json")
    if drift == "script":
        with pytest.raises(ValueError):
            discovery.drive(tmp_path, scripts=scripts | {"other": "other.csv"})
        assert not calls
        return
    if drift in ("data", "answer", "plan"):
        filename = {"data":"other.csv","answer":"answer.json","plan":"protocol/discovery.json"}[drift]
        path = tmp_path / filename
        path.write_bytes(path.read_bytes()+b" ")
    else:
        result = discovery.drive(tmp_path, scripts=scripts)
        state_path = tmp_path/"workflow/dry/anchor/current.json"
        state = core.json_read(state_path)
        if drift == "result":
            (tmp_path/result["observations"]["anchor"]["result"]["path"]).write_text("{}")
        elif drift == "status":
            state["action"] = "checked"
        else:
            state["challenge"]["matched_targets"] = 999
        core.json_write(state_path, state)
    with pytest.raises(ValueError):
        discovery.drive(tmp_path, scripts=scripts)


def test_manually_seen_holdout_cannot_be_reconstructed(tmp_path, setup):
    scripts, calls, _ = setup
    discovery.drive(tmp_path, prepare=True)
    for name in ("other", "anchor", "local"):
        convergence.advance(tmp_path, name, {"code": scripts[name]}, run_r="general")
        # A manually seen holdout cannot acquire an independent closure through the direct CLI either.
        ledger = tmp_path / f"workflow/dry/{name}/current.json"
        prior = ledger.read_bytes()
        with pytest.raises(ValueError, match="discovery"):
            accept(tmp_path, name)
        assert ledger.read_bytes() == prior
    assert calls == ["other", "anchor", "local"]
    assert discovery.drive(tmp_path)["lesson_status"] == "order_unverified"
    with pytest.raises(ValueError, match="previously unrun"):
        convergence.advance(tmp_path, "other", first_run_only=True)


def test_origin_change_after_seeing_holdout_forces_abstention(tmp_path, setup, monkeypatch):
    scripts, _, _ = setup
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    for name in scripts:
        accept(tmp_path, name)
    assert discovery.drive(tmp_path)["lesson_status"] == "local_candidate"
    monkeypatch.setattr(core, "code_fingerprint", lambda: "changed engine")
    convergence.advance(tmp_path, "local")
    accept(tmp_path, "local")
    r = discovery.drive(tmp_path)
    assert r["chronology"] == "method_or_run_changed" and r["lesson_status"] == "order_unverified"


def test_unresolved_alternative_cannot_promote_lesson(tmp_path, setup, design):
    design["predictions"].update(also_both=dict(local=True, other=True), reverse=dict(local=False, other=True))
    core.json_write(tmp_path/"protocol/discovery.json", design)
    scripts, _, _ = setup
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    for name in scripts:
        accept(tmp_path, name)
    r = discovery.drive(tmp_path)
    assert r["chronology"] == "recorded" and len(r["remaining"]) == 2
    assert r["status"] == "budget_or_no_discriminator" and r["lesson_status"] != "local_candidate"
    assert r["follow_up"]["action"] == "seek_new_discriminator"
    assert r["follow_up"]["indistinguishable"] == [["both", "also_both"]]


def registered(tmp_path, setup, design, *, shared=True):
    scripts, calls, outputs = setup
    scripts = scripts | {"other": scripts["local"]}
    design["validation"] = {
        k: dict(code=v, cohort=k, source=k, id_namespace="shared" if shared else k, id_column="label")
        for k, v in scripts.items()
    }
    design["predictions"]["extra"] = dict(local=True, other=True)
    core.json_write(tmp_path/"protocol/discovery.json", design)
    return scripts, calls


@pytest.mark.parametrize("change", ["first", "different", "same_bytes", "late_blind"])
def test_preserve_discovery_assignment_before_mutation(tmp_path, setup, design, monkeypatch, change):
    from epistat import finish

    scripts, calls = registered(tmp_path, setup, design)
    discovery.drive(tmp_path, prepare=True)
    if change != "first":
        discovery.drive(tmp_path, scripts=scripts)
        for name in scripts:
            accept(tmp_path, name)
        if change == "different":
            monkeypatch.setattr(core, "code_fingerprint", lambda: "new")
    alternate = "analysis/alternative.R"
    (tmp_path / alternate).write_text("local" if change == "same_bytes" else "other")
    bindings = {"code": alternate}
    if change == "late_blind":
        seal = core.json_read(tmp_path / "workflow/challenges/local/seal.json")
        replacement = core.json_read(tmp_path / "answer.json") | {
            "question_sha256": seal["blind_sha256"], "data_sha256": seal["data_sha256"]}
        core.json_write(tmp_path / "late.json", replacement)
        bindings = {"blind_answer": "late.json"}
    prior, count = finish._ledgers(tmp_path), len(calls)
    with pytest.raises(ValueError, match="frozen task"):
        convergence.advance(tmp_path, "local", bindings, run_r="general")
    assert finish._ledgers(tmp_path) == prior and len(calls) == count


def test_unreached_registered_assignment_still_matters(tmp_path, setup, design, monkeypatch):
    from epistat import finish

    scripts, _ = registered(tmp_path, setup, design)
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    for name in scripts:
        accept(tmp_path, name)
    monkeypatch.setattr(core, "code_fingerprint", lambda: "updated")
    convergence.advance(tmp_path, "local")
    convergence.advance(tmp_path, "other")
    # A legacy ledger may have changed only its binding to an identical copy.
    path = tmp_path / "workflow/dry/local/current.json"
    state = core.json_read(path)
    (tmp_path / "analysis/copy.R").write_bytes((tmp_path / scripts["local"]).read_bytes())
    state["files"]["code"]["path"] = "analysis/copy.R"
    state["snapshot"] = convergence._snapshot(tmp_path, "local", state["files"], state["limitations"], state, True)
    core.json_write(path, state)
    convergence.verify_case(tmp_path, "local", state)  # Locally coherent, inconsistent with the parent.
    prior = finish._ledgers(tmp_path)
    blocked = finish.inspect_study(tmp_path)
    assert not blocked["actions"] and "handoff" not in blocked
    with pytest.raises(ValueError):
        accept(tmp_path, "other")
    assert finish._ledgers(tmp_path) == prior


@pytest.mark.parametrize("damage", ["data", "script", "seal", "dispatched", "saved", "manual"])
def test_missing_work_is_not_authority_to_start(tmp_path, setup, design, damage):
    from epistat import finish

    scripts, calls = registered(tmp_path, setup, design)
    discovery.drive(tmp_path, prepare=True)
    case = "anchor"
    if damage in ("dispatched", "saved", "manual"):
        if damage == "manual":
            case = "solo"
            convergence.advance(tmp_path, case, dict(
                code=scripts["anchor"], protocol="anchor.json", data="anchor.csv"), run_r="general")
        else:
            discovery.drive(tmp_path, scripts=scripts)
            case = "local"
        accept(tmp_path, case)
        if damage != "dispatched":
            finish.run(tmp_path, lambda _: None)
        ledger = tmp_path / f"workflow/dry/{case}/current.json"
        result = tmp_path / core.json_read(ledger)["files"]["result"]["path"]
        result.unlink()
        result.parent.rmdir()
        ledger.unlink()
        if damage == "saved":
            order = tmp_path / "workflow/discovery/order.json"
            core.json_write(order, core.json_read(order) | {"steps": []})
    elif damage == "data":
        (tmp_path / "other.csv").write_text("label\nunplanned")
    elif damage == "script":
        (tmp_path / scripts["other"]).write_text("other")
    else:
        (tmp_path / "workflow/challenges/other/seal.json").unlink()

    n = len(calls)
    setup[2]["anchor"] = None
    inputs = (dict(code=scripts["anchor"], protocol="anchor.json", data="anchor.csv")
              if damage == "manual" else {"code": scripts[case]})
    with pytest.raises((ValueError, FileNotFoundError)):
        convergence.advance(tmp_path, case, inputs, limit=12, run_r="general")
    assert len(calls) == n and not (tmp_path / f"workflow/dry/{case}/current.json").exists()


@pytest.mark.parametrize("status", ["unrun", "review", "rerun"])
def test_omitted_member_never_dispatched_as_standalone(tmp_path, setup, monkeypatch, status):
    from epistat import finish

    scripts, _, _ = setup
    discovery.drive(tmp_path, prepare=True)
    if status != "unrun":
        discovery.drive(tmp_path, scripts=scripts)
    convergence.advance(tmp_path, "separate", dict(
        code=scripts["anchor"], protocol="anchor.json", data="anchor.csv"), run_r="general")
    path = tmp_path / "workflow/discovery/seal.json"
    saved = core.json_read(path)
    saved["inputs"].pop("other")
    core.json_write(path, saved)
    if status == "rerun":
        monkeypatch.setattr(core, "code_fingerprint", lambda: "updated")
    seen = []

    def respond(row):
        seen.append((row["case"], row["action"]))
        return {"rescan": True}

    before = finish._ledgers(tmp_path)
    report = finish.run(tmp_path, respond)
    assert seen == [("separate", "rerun" if status == "rerun" else "review")]
    assert before == finish._ledgers(tmp_path) and "handoff" not in report


def test_registered_method_and_origin_first(tmp_path, setup, design):
    scripts, calls = registered(tmp_path, setup, design)
    assert discovery.rank(design, list(design["predictions"]), {}, 3)[0]["case"] == "local"
    r = discovery.drive(tmp_path, prepare=True)
    assert not calls
    assert r["separation"] == dict(scripts_locked=True, independence="UNVERIFIED",
                                   holdout_comparisons={"anchor":"no_shared_key", "local":"no_shared_key"})
    with pytest.raises(ValueError, match="registered method"):
        discovery.drive(tmp_path, scripts=setup[0])
    assert not calls
    r = discovery.drive(tmp_path, scripts=scripts)
    assert list(r["observations"]) == ["anchor", "local", "other"] and calls == ["anchor", "local", "local"]
    assert discovery.drive(tmp_path) == r
    (tmp_path/scripts["local"]).write_text("other")
    with pytest.raises(ValueError, match="changed"):
        discovery.drive(tmp_path)
    assert len(calls) == 3


@pytest.mark.parametrize("problem", ["case", "namespace", "key", "cohort", "method", "empty", "unknown", "non_dict"])
def test_fail_before_seal(tmp_path, setup, design, problem):
    _, calls = registered(tmp_path, setup, design)
    row = design["validation"]["other"]
    if problem == "case":
        del design["validation"]["anchor"]
    if problem == "namespace":
        del row["id_namespace"]
    if problem == "key":
        row["id_column"] = "not_here"
    if problem == "cohort":
        row["cohort"] = " ANCHOR "
    if problem == "method":
        row["code"] = setup[0]["other"]
    if problem == "empty":
        row["source"] = " "
    if problem == "unknown":
        row["subject_key"] = "label"
    if problem == "non_dict":
        design["validation"] = None
    core.json_write(tmp_path/"protocol/discovery.json", design)
    with pytest.raises(ValueError):
        discovery.drive(tmp_path, prepare=True)
    assert not calls and not (tmp_path/"workflow/discovery/seal.json").exists()


@pytest.mark.parametrize("variant", ["identical", "reorder", "missing", "anchor", "local", "separate", "signal"])
def test_overlaps_and_controls(tmp_path, setup, design, variant):
    _, calls = registered(tmp_path, setup, design, shared=variant != "separate")
    key = "anchor" if variant == "anchor" else "local"
    data = tmp_path / "new.csv"
    contents = "label\n"+key+"\nunique\n"
    if variant == "missing":
        contents = "label\nNA\nunique\n"
    if variant == "identical":
        contents = (tmp_path/"local.csv").read_text()
    if variant == "reorder":
        contents = '\ufefflabel\n" local "\n'
    data.write_text(contents, encoding="utf-8")
    plan = core.json_read(tmp_path/"other.json")
    if variant == "signal":
        plan["tests"][0]["tolerance"] = .1
        data.write_text("label\ndistinct\nunique\n")
    core.json_write(tmp_path/"fresh.json", plan)
    challenge.prepare(tmp_path, "held", "fresh.json", "new.csv")
    for group in [design["validation"], design["candidates"], *design["predictions"].values()]:
        group["held"] = group.pop("other")
    design["lesson"]["holdout"] = "held"
    core.json_write(tmp_path/"protocol/discovery.json", design)
    if variant == "separate":
        out = discovery.drive(tmp_path, prepare=True)
        assert set(out["separation"]["holdout_comparisons"].values()) == {"keys_not_comparable"}
    else:
        match = {"signal":"same registered", "missing":"Missing validation key",
                 "identical":"Repeated input bytes", "reorder":"Repeated CSV"}.get(variant, "Overlapping subject keys")
        with pytest.raises(ValueError, match=match) as error:
            discovery.drive(tmp_path, prepare=True)
        assert "unique" not in str(error.value)
    assert not calls


def test_canonical_table(tmp_path):
    from epistat.transfer_audit import table
    path = tmp_path/"input.csv"
    path.write_text('id,x\n1,"a,b"\n2,c\n1,"a,b"\n')
    original = table(path, "id")
    path.write_text('\ufeffx,id\nc,2.0\n"a,b",1e0\n"a,b",01\n', encoding="utf-8")
    assert table(path, "id") == original
    path.write_text('x,id\nc,2.0\n"a,b",1e0\n')
    assert table(path, "id") != original
    for broken in ("x,x\n1,2", "x,\n1,2", "x,y\n1", "x,y\n", 'x,y\n1,"2'):
        path.write_text(broken)
        with pytest.raises(ValueError):
            table(path)


def test_preflight_needs_no_study_outputs_or_seals(tmp_path, design, monkeypatch, capsys):
    import json
    monkeypatch.setattr(core, "study_path", lambda _: tmp_path)
    (tmp_path / "protocol").mkdir()
    plan = tmp_path / "protocol/discovery.json"
    core.json_write(plan, design)
    assert discovery.main(["demo", "--design"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["plan_sha256"] == core.digest(plan) and out["status"] == "planning_only"
    assert out["minimum_total_budget"] == 4 and out["worst_remaining"] == 1
    assert out["predictions_by_outcome"] == {"consistent": ["source", "both"], "inconsistent": ["none"]}
    for extra in (["--code", "x=y"], ["--prepare"], ["--blind", "answer"]):
        with pytest.raises(SystemExit) as exc:
            discovery.main(["demo", "--design", *extra])
        assert exc.value.code == 2
    assert not (tmp_path / "workflow").exists()
    assert out["novelty"] == "UNVERIFIED" and out["formal_review_effect"] == "none"


def test_minimax_looks_past_an_expensive_first_split(tmp_path, design):
    (tmp_path / "protocol").mkdir()
    plan = tmp_path / "protocol/discovery.json"
    design["candidates"] = {c: dict(cost=cost, signal=0) for c, cost in
                            (("local", 1), ("other", 1), ("third", 1), ("expensive", 3))}
    design["predictions"] = {str(i): dict(local=i == 0, other=i == 1, third=i == 2, expensive=i < 2)
                             for i in range(4)}
    core.json_write(plan, design)
    out = discovery.design(tmp_path)
    assert out["action"] == "revisit_selection" and out["worst_remaining"] == 2
    assert out["after_replication"] == "expensive"
    design["selection"] = "minimax"
    core.json_write(plan, design)
    out = discovery.design(tmp_path)
    assert out["minimum_total_budget"] == 4 and out["worst_remaining"] == 1
    assert out["after_replication"] == "local" and out["ranking"][-1]["worst_remaining"] == 2
    design["budget"] = 3
    core.json_write(plan, design)
    out = discovery.design(tmp_path)
    assert out["action"] == "budget_limit" and out["worst_remaining"] == 2


@pytest.mark.parametrize("budget,expected", [(1, None), (2, "local")])
def test_preflight_flags_indistinguishable_predictions(tmp_path, design, budget, expected):
    (tmp_path / "protocol").mkdir()
    design["budget"] = budget
    design["predictions"]["same"] = dict(design["predictions"]["none"])
    core.json_write(tmp_path / "protocol/discovery.json", design)
    out = discovery.design(tmp_path)
    assert out["indistinguishable"] == [["none", "same"]]
    assert out["action"] == "seek_new_discriminator" and out["after_replication"] == expected
    assert out["minimum_total_budget"] is None


@pytest.mark.parametrize("budget,outcome", [(3, "budget_or_no_discriminator"), (4, "bounded"), (4, "unmodelled_result")])
def test_minimax_can_unlock_holdout_only_via_origin(tmp_path, setup, design, budget, outcome):
    scripts, calls = registered(tmp_path, setup, design)
    design.update(selection="minimax", budget=budget, predictions={
        "first": dict(local=True, other=True), "second": dict(local=True, other=False)})
    core.json_write(tmp_path / "protocol/discovery.json", design)
    if outcome == "unmodelled_result":
        setup[2]["local"]["k"] = 2
    plan = discovery.design(tmp_path)
    assert plan["minimum_total_budget"] == 4
    assert plan["after_replication"] == ("local" if budget == 4 else None)
    discovery.drive(tmp_path, prepare=True)
    report = discovery.drive(tmp_path, scripts=scripts)
    assert report["status"] == outcome and report["selection"] == "minimax"
    if outcome == "bounded":
        assert list(report["observations"]) == ["anchor", "local", "other"] and report["remaining"] == ["first"]
    elif outcome == "unmodelled_result":
        assert calls == ["anchor", "local"] and not report["remaining"]
        assert report["follow_up"]["action"] == "reconsider_explanations"
        assert report["observations"]["local"]["excluded"] == ["first", "second"]
    else:
        assert calls == ["anchor"] and report["follow_up"]["action"] == "budget_limit"


def test_replication_failed_test_blocks_even_when_targets_match(tmp_path, setup, design):
    import shutil

    from epistat import finish

    scripts, calls, outputs = setup
    outputs["anchor"]["k"] = 3
    new = core.json_read(tmp_path / "local.json")
    new["targets"][0]["value"] = 3
    core.json_write(tmp_path / "repcheck.json", new)
    challenge.prepare(tmp_path, "repcheck", "repcheck.json", "anchor.csv")
    design["replication"] = "repcheck"
    scripts["repcheck"] = scripts.pop("anchor")
    core.json_write(tmp_path / "protocol/discovery.json", design)
    discovery.drive(tmp_path, prepare=True)
    first = discovery.drive(tmp_path, scripts=scripts)
    assert first["status"] == "check_replication" and calls == ["anchor"]
    assert not first["unassessed_cases"]
    before = finish._ledgers(tmp_path)
    with pytest.raises(ValueError, match="discovery"):
        convergence.advance(tmp_path, "other", {"code": scripts["other"]}, run_r="general")
    assert calls == ["anchor"] and finish._ledgers(tmp_path) == before
    # Simulate an already exposed record in an isolated fixture with the
    # same synthetic inputs. No parent plan or dispatcher is edited.
    legacy = tmp_path / "fixture" / tmp_path.name
    (legacy / "analysis").mkdir(parents=True)
    for key in (scripts["other"], "other.json", "other.csv"):
        shutil.copyfile(tmp_path / key, legacy / key)
    challenge_dir = "workflow/challenges/other"
    shutil.copytree(tmp_path / challenge_dir, legacy / challenge_dir)
    prior = convergence.advance(legacy, "other", {"code": scripts["other"]}, run_r="general")
    for folder in ("workflow/dry_runs/other", "workflow/dry/other"):
        shutil.copytree(legacy / folder, tmp_path / folder, dirs_exist_ok=True)
    assert convergence.verify_case(tmp_path, "other", prior)
    report = discovery.drive(tmp_path, scripts=scripts)
    assert report["status"] == "check_replication" and calls == ["anchor", "other"]
    assert report["unassessed_cases"] == ["other"] and report["next_case"] is None
    assert "other" not in report["observations"] and "handoff" not in finish.inspect_study(tmp_path)
    row = report["observations"]["repcheck"]
    assert row["matched"] == row["targets"] == 1 and row["failed_controls"][0]["kind"] == "tests"


def test_invalid_or_duplicate_selection_fails_before_seal(tmp_path, setup, design):
    plan = tmp_path / "protocol/discovery.json"
    design.update(selection="typo")
    core.json_write(plan, design)
    with pytest.raises(ValueError, match="selection"):
        discovery.design(tmp_path)
    plan.write_text('{"selection":"greedy","selection":"minimax"}')
    for inspect in (discovery.design, lambda path: discovery.drive(path, prepare=True)):
        with pytest.raises(ValueError, match="Duplicate plan key"):
            inspect(tmp_path)
    assert not (tmp_path / "workflow/discovery/seal.json").exists()
    assert not setup[1]


def test_legacy_size_limit_is_advisory(tmp_path, design):
    (tmp_path / "protocol").mkdir()
    plan = tmp_path / "protocol/discovery.json"
    for i in range(63):
        design["predictions"][f"copy{i}"] = dict(design["predictions"]["none"])
    core.json_write(plan, design)
    out = discovery.design(tmp_path)
    assert out["search"] == "size_limit" and "worst_remaining" not in out
    design["selection"] = "minimax"
    with pytest.raises(ValueError, match="64 hypotheses"):
        discovery.validate(design)


@pytest.mark.parametrize("locked", [False, True])
def test_conditional_design_matches_enumeration(design, locked):
    """Solve every distinct three- or four-row binary table on three fixed-cost cases."""
    from itertools import combinations, product
    from epistat.experiment_design import preview

    names = ("local", "other", "extra")
    cost = (1, 2, 2)
    design["selection"] = "minimax"
    design["candidates"]["extra"] = dict(cost=2, signal=0)
    if locked:
        design["validation"] = {name: {} for name in names}

    def enumerate_tree(rows, unused, left):
        best = len(rows)
        for i in unused:
            if cost[i] > left or (locked and i == 1 and 0 in unused):
                continue
            # Include even uninformative experiments. The only pruning rule is feasibility.
            worst = max(enumerate_tree([r for r in rows if r[i] == bit], unused - {i}, left - cost[i])
                        for bit in (True, False))
            best = min(best, worst)
        return best

    for count in (3, 4):
        for rows in combinations(product((True, False), repeat=3), count):
            expected = [enumerate_tree(rows, {0, 1, 2}, funds) for funds in range(sum(cost) + 1)]
            design["predictions"] = {str(i): dict(zip(names, row, strict=True)) for i, row in enumerate(rows)}
            for budget, size in enumerate(expected, 1):
                design["budget"] = budget
                out = preview(design)
                assert out["worst_remaining"] == size
                assert out["minimum_total_budget"] == expected.index(1) + 1


@pytest.mark.parametrize(("answers", "actual", "matches_run", "matches_reference"), [
    ({"n": 999}, 3, False, False),
    ({}, 3, False, False),
    ({"n": "3"}, 3, False, False),
    ({"n": 3.100001}, 3, False, False),
    ({"n": 3.2}, 3.1, True, False),
    ({"n": 2.9}, 3.1, False, True),
])
def test_blind_conflict_stops_dependents(tmp_path, setup, answers, actual, matches_run, matches_reference):
    scripts, calls, outputs = setup
    path = tmp_path / "answer.json"
    core.json_write(path, core.json_read(path) | {"values": answers})
    outputs["anchor"]["n"] = actual
    discovery.drive(tmp_path, prepare=True, blind="answer.json")
    report = discovery.drive(tmp_path, scripts=scripts)
    assert calls == ["anchor"] and report["status"] == "check_replication"
    item = report["observations"]["anchor"]
    assert item["matched"] == item["targets"] == 1
    failure, = item["failed_controls"]
    assert failure["kind"] == "blind_targets" and failure["index"] == 0
    row = failure["comparison"]
    assert row["field"] == "n" and row["consistent"] is matches_run
    assert row["matches_reference"] is matches_reference
    assert row["missing_or_invalid"] == (type(answers.get("n")) not in (int, float))
    accept(tmp_path, "anchor")
    reviewed = discovery.drive(tmp_path, scripts=scripts)
    assert calls == ["anchor"] and reviewed["lesson_status"] == "not_tested"
    assert reviewed["follow_up"]["action"] == "check_replication"


@pytest.mark.parametrize("outcome", ["contrary", "conflict", "blind_missing"])
def test_finish_requires_a_verified_discovery_and_keeps_refutations(tmp_path, setup, outcome):
    from epistat import finish
    scripts, calls, outputs = setup
    if outcome == "conflict":
        outputs["anchor"]["n"] = 5
    if outcome == "contrary":
        outputs["other"]["k"] = 2
    if outcome == "blind_missing":
        path = tmp_path / "answer.json"
        core.json_write(path, core.json_read(path) | {"values": {}})
    discovery.drive(tmp_path, prepare=True, blind="answer.json")
    events = []

    def agent(row):
        events.append(row["action"])
        if row["action"] == "continue_discovery":
            discovery.drive(tmp_path, scripts=scripts)
        else:
            assert row["action"] == "review"
            accept(tmp_path, row["case"])
        return {"rescan": True}

    report = finish.run(tmp_path, agent)
    assert events[0] == "continue_discovery"
    if outcome == "contrary":
        assert events.count("review") == 3
        assert report["status"] == "ready_for_user"
        packet = report["handoff"]
        assert packet["discovery"]["lesson_status"] == "not_supported"
        assert packet["discovery"]["follow_up"]["action"] == "narrow_claim"
        assert all(x["scope"] == "synthetic" for x in packet["cases"])
        other = next(x for x in packet["cases"] if x["case"] == "other")
        assert other["fields"]["k"]["value"] == 2 and other["route"] == "narrow_claim"
    else:
        assert calls == ["anchor"] and "handoff" not in report
        assert report["status"] == "blocked" and report["blockers"][0]["reason"] == "check_replication"


def test_finish_catches_orphan_runs_and_discovery_drift(tmp_path, setup, monkeypatch):
    from epistat import finish
    scripts, _, _ = setup
    discovery.drive(tmp_path, prepare=True)
    report = finish.inspect_study(tmp_path)
    assert not report["blockers"] and [r["case"] for r in report["actions"]] == ["anchor"]
    discovery.drive(tmp_path, scripts=scripts)
    for case in scripts:
        accept(tmp_path, case)
    assert finish.inspect_study(tmp_path)["status"] == "ready_for_user"
    extra = tmp_path / "workflow/dry_runs/local/other_run"
    extra.mkdir()
    assert finish.inspect_study(tmp_path)["status"] == "blocked"
    extra.rmdir()
    inspect = finish._discovery

    def changed(*args):
        decision = inspect(*args)
        (tmp_path / "workflow/discovery/order.json").unlink()
        return decision

    monkeypatch.setattr(finish, "_discovery", changed)
    with pytest.raises(ValueError, match="changed while preparing"):
        finish.run(tmp_path, lambda _: None)
    assert "handoff" not in core.json_read(tmp_path / "workflow/finish/current.json")


def test_inquiry_respects_reviews_and_unobserved_case(tmp_path, setup):
    from epistat import inquiry
    scripts, calls, outputs = setup
    outputs["local"]["k"] = 2
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    waiting = inquiry.investigate(tmp_path)
    assert waiting["status"] == "resolve_evidence" and "observations" not in waiting
    for case in calls:
        accept(tmp_path, case)
    out = inquiry.investigate(tmp_path)
    assert calls == ["anchor", "local"] and out["outside_test"] == ["other"]
    assert out["next_step"] == "design_fresh_challenge" and out["lesson_status"] == "not_tested"
    (tmp_path / "local.csv").write_text("changed")
    assert inquiry.investigate(tmp_path)["status"] == "resolve_evidence"


def test_transfer_table_audit_uses_only_verified_inputs(tmp_path, setup, design):
    from epistat import inquiry
    scripts, _ = registered(tmp_path, setup, design)
    design["predictions"]["extra"] = dict(local=False, other=True)
    core.json_write(tmp_path / "protocol/discovery.json", design)
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    for case in scripts:
        accept(tmp_path, case)
    report = inquiry.investigate(tmp_path)
    assert report["lesson_status"] == "local_candidate"
    items = inquiry._tables(tmp_path, report)
    flags = inquiry._overlap(items, items)
    assert set(flags) == {"shared_cohort_label", "overlapping_keys", "same_normalized_table", "shared_source_label"}
    (tmp_path / "local.csv").write_text("changed")
    with pytest.raises(ValueError, match="Changed comparison data"):
        inquiry._tables(tmp_path, report)


@pytest.mark.parametrize("same_source", [True, False])
def test_inquiry_distinguishes_shared_declaration_from_duplicate_input(tmp_path, setup, design, same_source):
    from epistat import inquiry

    scripts, _ = registered(tmp_path, setup, design)
    design["predictions"]["extra"] = dict(local=False, other=True)
    design["validation"]["local"]["source"] = "Archive/Study"
    design["validation"]["other"]["source"] = " Archive/Study " if same_source else "Archive/study"
    core.json_write(tmp_path/"protocol/discovery.json", design)
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    assert "shared_source_checks" not in inquiry.investigate(tmp_path)
    for case in scripts:
        accept(tmp_path, case)
    report = inquiry.investigate(tmp_path)
    check = report["shared_source_checks"]
    assert report["remaining"] == ["both"] and check["independence"] == "UNVERIFIED"
    group, = check["groups"]
    assert group["shared"] == (["declared_source", "code"] if same_source else ["code"])
    assert group["missed_by_single_omission"] == ["none"] and "Archive" not in str(check)
    design["validation"]["local"]["source"] = "unsealed"
    core.json_write(tmp_path/"protocol/discovery.json", design)
    assert "shared_source_checks" not in inquiry.investigate(tmp_path)


def test_engine_change_invalidates_readback_and_transfer_but_keeps_original_order(reviewed_pair, monkeypatch):
    from epistat import finish, paper_evidence, workflow

    study, _ = reviewed_pair
    order = study / "workflow/discovery/order.json"
    original = order.read_bytes()
    assert paper_evidence.evidence(study)["status"] == "exploratory_only"
    monkeypatch.setattr(core, "code_fingerprint", lambda: "synthetic upgrade")
    decision = discovery.drive(study)
    assert not decision["observations"] and decision["next_case"] is None
    assert decision["lesson_status"] == "order_unverified" and decision["status"] == "repair_or_review_case"
    assert set(workflow.dry_status(study, []).values()) == {"needs_review"}
    packet = paper_evidence.evidence(study)
    assert packet["status"] == "continue" and "facts" not in packet
    assert {r["action"] for r in packet["actions"]} == {"rerun"}
    assert len(packet["actions"]) == 3 and order.read_bytes() == original
    for item in packet["actions"]:
        state = convergence.advance(study, item["case"])
        assert state["action"] == "review" and len(state["history"]) == 1
        pending = finish.inspect_study(study)
        assert (item["case"], "review") in {(a["case"], a["action"]) for a in pending["actions"]}
        assert "handoff" not in pending
        accept(study, item["case"])
    # No reconstruction of a blind sequence after a run change.
    assert discovery.drive(study)["chronology"] == "method_or_run_changed"
    assert "handoff" not in finish.inspect_study(study) and order.read_bytes() == original


@pytest.mark.parametrize("reviewed", [False, True])
@pytest.mark.parametrize("damage", ["missing_plan", "changed_plan", "missing_evidence"])
def test_failed_discovery_checks_withhold_only_dependent_reruns(tmp_path, setup, monkeypatch, reviewed, damage):
    from epistat import finish

    scripts, calls, _ = setup
    discovery.drive(tmp_path, prepare=True, blind="answer.json")
    discovery.drive(tmp_path, scripts=scripts)
    (tmp_path / "freestanding.csv").write_text("label\nindependent")
    (tmp_path / "task.txt").write_text("unrelated task")
    convergence.advance(tmp_path, "separate", dict(
        code="analysis/anchor.R", protocol="task.txt", data="freestanding.csv"), run_r="general")
    if reviewed:
        for name in (*scripts, "separate"):
            accept(tmp_path, name)
    finish.run(tmp_path, lambda _: None)
    prior = finish._ledgers(tmp_path)
    n = len(calls)
    plan = tmp_path / "protocol/discovery.json"
    if damage == "missing_plan":
        plan.unlink()
    elif damage == "changed_plan":
        core.json_write(plan, core.json_read(plan) | {"decision": "different"})
    else:
        (tmp_path / "answer.json").unlink()
    if reviewed:
        core.json_write(tmp_path / "protocol/provenance/broken data.json", {})
    monkeypatch.setattr(core, "code_fingerprint", lambda: "new engine")
    seen = []

    def actor(request):
        seen.append((request["case"], request["action"]))
        return {"rescan": True}

    result = finish.run(tmp_path, actor)
    assert any(b["reason"] == "inspect_discovery" for b in result["blockers"])
    assert seen == [("separate", "rerun")] and "handoff" not in result
    assert finish._ledgers(tmp_path) == prior and len(calls) == n


@pytest.mark.parametrize("damage", ["lost", "empty", "inputs", "first", "truncated", "swapped", "execution", "review"])
def test_broken_discovery_never_consumes_a_dependent_attempt(tmp_path, setup, monkeypatch, damage):
    from epistat import finish

    scripts, calls, _ = setup
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    (tmp_path / "standalone.csv").write_text("label\nseparate")
    (tmp_path / "task.txt").write_text("independent work")
    convergence.advance(tmp_path, "free", dict(
        code="analysis/anchor.R", protocol="task.txt", data="standalone.csv"), run_r="general")
    if damage in ("lost", "inputs", "truncated", "swapped"):
        for name in scripts:
            accept(tmp_path, name)
    order = tmp_path / "workflow/discovery/order.json"
    record = core.json_read(order)
    if damage == "lost":
        order.unlink()
    elif damage == "review":
        (tmp_path / "protocol/discovery.json").unlink()
    else:
        steps = record["steps"]
        if damage == "empty":
            steps.clear()
        elif damage == "inputs":
            record["inputs"] = "0"*64
        elif damage == "first":
            steps[0]["case"] = "local"
        elif damage == "truncated":
            steps.pop()
        elif damage == "swapped":
            steps[1:] = reversed(steps[1:])
        else:
            steps[1]["execution"] = "f"*64
        core.json_write(order, record)
    if damage != "review":
        monkeypatch.setattr(core, "code_fingerprint", lambda: "different")
    prior = finish._ledgers(tmp_path)
    seen = []

    def actor(request):
        seen.append((request["case"], request["action"]))
        return {"rescan": True}

    report = finish.run(tmp_path, actor)
    assert seen == [("free", "review" if damage == "review" else "rerun")]
    expected = "inspect_discovery" if damage == "review" else "audit_execution_order"
    assert any(b["reason"] == expected for b in report["blockers"])
    assert "handoff" not in report and finish._ledgers(tmp_path) == prior


def test_lost_discovery_inputs_while_waiting_for_review(tmp_path, setup):
    from epistat import finish

    scripts, _, _ = setup
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    prior = finish._ledgers(tmp_path)

    def actor(row):
        assert row["action"] == "review"
        (tmp_path / "protocol/discovery.json").unlink()
        return {"review": dict(context="independent", reviewer="fixture", decision="accept",
                               snapshot=row["snapshot"],
                               checks={k: dict(passed=True, evidence="synthetic") for k in convergence.CHECKS})}

    with pytest.raises(ValueError, match="current independent review"):
        finish.run(tmp_path, actor)
    assert finish._ledgers(tmp_path) == prior
    assert not finish.inspect_study(tmp_path)["actions"]


@pytest.mark.parametrize("already_reviewed", [True, False])
def test_changed_dispatch_cannot_relabel_a_rerun_as_first(tmp_path, setup, monkeypatch, already_reviewed):
    from epistat import finish

    scripts, _, _ = setup
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    path = tmp_path / "workflow/discovery/order.json"
    edits = core.json_read(path)
    if already_reviewed:
        for name in scripts:
            accept(tmp_path, name)
    monkeypatch.setattr(core, "code_fingerprint", lambda: "updated")
    for step in edits["steps"]:
        name = step["case"]
        state = convergence.advance(tmp_path, name)
        accept(tmp_path, name)
        step.update(result=state["files"]["result"], execution=state["execution"])
    assert discovery.drive(tmp_path)["chronology"] == "method_or_run_changed"
    core.json_write(path, edits)
    report = discovery.drive(tmp_path)
    assert not report["original_order_intact"] and report["chronology"] != "recorded"
    assert report["lesson_status"] != "local_candidate" and "lesson" not in report
    assert "handoff" not in finish.inspect_study(tmp_path)


@pytest.mark.parametrize("lost", ["protocol/discovery.json", "workflow/discovery/order.json"])
def test_direct_review_must_honor_parent_dependencies(tmp_path, setup, lost, monkeypatch):
    scripts, _, _ = setup
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    prior = core.digest(tmp_path / "workflow/dry/anchor/current.json")
    (tmp_path / lost).unlink()
    with pytest.raises(ValueError, match="discovery"):
        accept(tmp_path, "anchor")
    monkeypatch.setattr(core, "code_fingerprint", lambda: "changed")
    with pytest.raises(ValueError, match="discovery"):
        convergence.advance(tmp_path, "anchor", run_r="general")
    assert core.digest(tmp_path / "workflow/dry/anchor/current.json") == prior


def test_missing_historical_signal_cannot_block_independent_work(tmp_path, setup, monkeypatch):
    from epistat import finish

    scripts, _, _ = setup
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    for name in scripts:
        accept(tmp_path, name)
    (tmp_path / "standalone.csv").write_text("label\nseparate")
    (tmp_path / "task.txt").write_text("independent work")
    convergence.advance(tmp_path, "free", dict(
        code="analysis/anchor.R", protocol="task.txt", data="standalone.csv"), run_r="general")
    finish.run(tmp_path, lambda _: None)
    ledger = tmp_path / "workflow/dry/local/current.json"
    state = core.json_read(ledger)
    state["history"][0]["challenge"]["tests"] = []
    core.json_write(ledger, state)
    monkeypatch.setattr(core, "code_fingerprint", lambda: "updated")
    report = finish.inspect_study(tmp_path)
    assert [(a["case"], a["action"]) for a in report["actions"]] == [("free", "rerun")]
    assert report["blockers"] and "handoff" not in report


@pytest.mark.parametrize("fault", ["changed", "absent", "attachment", "failed", "strategy", "recover"])
def test_related_review_after_partial_recomputation_needs_intact_evidence(tmp_path, setup, monkeypatch, fault):
    from epistat import finish

    scripts, _, outputs = setup
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    extra = tmp_path / "note.txt"
    extra.write_text("support")
    convergence.advance(tmp_path, "local", {"note": "note.txt"})
    for name in scripts:
        accept(tmp_path, name)
    (tmp_path / "standalone.csv").write_text("label\nindependent")
    convergence.advance(tmp_path, "free", dict(
        code="analysis/anchor.R", protocol="anchor.json", data="standalone.csv"), run_r="general")
    accept(tmp_path, "free")
    monkeypatch.setattr(core, "code_fingerprint", lambda: "updated")
    convergence.advance(tmp_path, "other")
    assert ("other", "review") in {(a["case"], a["action"]) for a in finish.inspect_study(tmp_path)["actions"]}
    if fault in ("failed", "strategy", "recover"):
        outputs["local"] = None
        for index in range(3 if fault == "strategy" else 1):
            monkeypatch.setattr(core, "code_fingerprint", lambda i=index: f"replacement-{i}")
            state = convergence.advance(tmp_path, "local")
        action = "change_strategy" if fault == "strategy" else "repair"
        assert state["action"] == action
        if fault == "recover":
            def crash(*args, **kwargs):
                raise OSError("injected failure")
            with monkeypatch.context() as patch:
                patch.setattr(convergence.r_sandbox, "run_r_in_sandbox", crash)
                patch.setattr(core, "code_fingerprint", lambda: "interrupted")
                with pytest.raises(OSError, match="injected"):
                    convergence.advance(tmp_path, "local")
            action = "recover"
        monkeypatch.setattr(core, "code_fingerprint", lambda: "updated")
        assert ("local", action) in {(a["case"], a["action"]) for a in finish.inspect_study(tmp_path)["actions"]}
    prior = finish._ledgers(tmp_path)
    local = core.json_read(tmp_path / "workflow/dry/local/current.json")
    result = tmp_path / local["files"]["result"]["path"]
    if fault in ("absent", "failed", "recover"):
        result.unlink()
    elif fault in ("changed", "strategy"):
        result.write_text("{}")
    else:
        extra.write_text("changed")
    report = finish.inspect_study(tmp_path)
    assert any(b.get("case") == "local" and b["reason"] == "revalidate_evidence" for b in report["blockers"])
    assert [(a["case"], a["action"]) for a in report["actions"]] == [("free", "rerun")]
    with pytest.raises(ValueError, match="discovery"):
        accept(tmp_path, "other")
    assert finish._ledgers(tmp_path) == prior and "handoff" not in report


@pytest.mark.parametrize("mode", ["repair", "change_strategy", "recover"])
def test_dependent_retry_cannot_consume_budget_while_blocked(tmp_path, setup, monkeypatch, mode):
    from epistat import finish

    scripts, calls, outputs = setup
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    for name in scripts:
        accept(tmp_path, name)
    output = outputs["local"]
    outputs["local"] = None
    for index in range(3 if mode == "change_strategy" else 1):
        monkeypatch.setattr(core, "code_fingerprint", lambda i=index: f"replacement-{i}")
        state = convergence.advance(tmp_path, "local")
    if mode == "recover":
        def crash(*args, **kwargs):
            raise OSError("interrupted")
        with monkeypatch.context() as patch:
            patch.setattr(convergence.r_sandbox, "run_r_in_sandbox", crash)
            patch.setattr(core, "code_fingerprint", lambda: "interrupted")
            with pytest.raises(OSError, match="interrupted"):
                convergence.advance(tmp_path, "local")
    order = tmp_path / "workflow/discovery/order.json"
    original = order.read_bytes()
    order.unlink()
    monkeypatch.setattr(core, "code_fingerprint", lambda: "after")
    before = len(calls)
    count = len(state["history"]) + int(mode == "recover")
    ledger = tmp_path / "workflow/dry/local/current.json"
    for option in ({}, {"run_r": "general"}):
        with pytest.raises(ValueError, match="discovery"):
            convergence.advance(tmp_path, "local", **option)
        prior = core.json_read(ledger)
        assert len(calls) == before and len(prior["history"]) == count
        assert sum("interrupted_runs" in h for h in prior["history"]) == int(mode == "recover")
    # Restore the original synthetic file. No new task, seal or budget.
    order.write_bytes(original)
    assert ("local", mode) in {(row["case"], row["action"]) for row in finish.inspect_study(tmp_path)["actions"]}
    outputs["local"] = output
    fixed = convergence.advance(tmp_path, "local")
    assert len(calls) == before + 1 and fixed["action"] == "review"
    assert len(fixed["history"]) == count and fixed["limit"] == state["limit"]


def test_revised_method_checks_dependencies_before_spending_an_attempt(tmp_path, setup):
    scripts, calls, outputs = setup
    discovery.drive(tmp_path, prepare=True)
    discovery.drive(tmp_path, scripts=scripts)
    accept(tmp_path, "local")
    outputs["amended"] = outputs["local"]
    (tmp_path / scripts["local"]).write_text("amended")
    order = tmp_path / "workflow/discovery/order.json"
    original = order.read_bytes()
    order.unlink()
    ledger = tmp_path / "workflow/dry/local/current.json"
    before = ledger.read_bytes()
    with pytest.raises(ValueError, match="discovery"):
        convergence.advance(tmp_path, "local")
    assert ledger.read_bytes() == before and "amended" not in calls
    order.write_bytes(original)
    assert convergence.advance(tmp_path, "local")["action"] == "review"
    assert calls.count("amended") == 1 and "lesson" not in discovery.drive(tmp_path)


def test_handoff_rechecks_engine_after_producing_material(reviewed_pair, monkeypatch):
    from epistat import finish

    study, _ = reviewed_pair
    original = finish._discovery

    def change_during_read(*args):
        decision = original(*args)
        monkeypatch.setattr(core, "code_fingerprint", lambda: "changed while reading")
        return decision

    monkeypatch.setattr(finish, "_discovery", change_during_read)
    with pytest.raises(convergence.StaleExecution):
        finish.run(study, lambda _: None)
    assert "handoff" not in core.json_read(study / "workflow/finish/current.json")
