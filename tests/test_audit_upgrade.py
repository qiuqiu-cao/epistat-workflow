"""Regression checks for errors exposed by the isolated architecture review."""
import hashlib
import json

import pytest
import yaml

from epistat import (autopilot, branch_explorer, core, evidence, exports, feasibility, live_benchmark,
                     memory_bank, reporting, review, r_sandbox, simulation_contract, training_eval,
                     unseen_eval, workflow)
from test_exports import exported_study, seal
from test_review import study_fixture, complete_plan, approve_fixture
from test_tasks import study, accept, active, plan, spec, submit


def scheduled(tmp_path, profile="demo"):
    run = tmp_path / "runs/abc"
    config = core.default_config(tmp_path.name)
    config["missingness"] = {"mechanisms":["MAR"], "rates":[.3]}
    config["profiles"][profile]["repetitions"] = 2
    sig = dict(kind="simulate", config=config, profile=profile, code_sha256=core.code_fingerprint())
    meta = dict(signature=sig, status="complete", created_at=core.now(), run_id="abc")
    core.json_write(run/"manifest.json", meta)
    core.json_write(run/"config_snapshot.json", config)
    for i in (1, 2):
        records = []
        for method in core.METHODS:
            row = dict(truth=0., method=method, elapsed_seconds=1.)
            if i == 2 and method == "mi_design":
                row.update(status="failed", error="test failure")
            else:
                from scipy.stats import t
                half = t.ppf(.975, 12) * .2
                row.update(status="ok", covered=True, estimate=.1, lower=.1-half, upper=.1+half,
                           variance=.04, se=.2, df=12., n=14 if method=="complete_case" else 20)
            records.append(row)
        core.json_write(run/f"checkpoints/MAR_30_r{i:04d}.json",
                        dict(truth=0., scenario="MAR_30", replicate=i, mechanism="MAR", rate=.3,
                             sample_n=20, population_n=500, sample_seed=config["seed"]+100*i,
                             missing_seed=config["seed"]+100*i+1, mi_seed=config["seed"]+100*i+500001,
                             missing_fraction=.3, records=records))
    meta.update(schema_version=2, execution_files=core._execution_files(run, "simulate"))
    core.json_write(run/"manifest.json", meta)
    return run, sig


def test_missing_checkpoint_refuses_fresh_report(tmp_path):
    run, sig = scheduled(tmp_path)
    table = reporting.summarize(reporting.flatten_checkpoints(run))
    row = table[table.method=="mi_design"].iloc[0]
    assert row.coverage_all_attempts == row.failure_rate == .5
    receipt = reporting.report_run(run)/"artifact_manifest.json"
    old = receipt.read_bytes()
    (run/"checkpoints/MAR_30_r0002.json").rename(tmp_path/"saved.json")
    simulation_contract.validate_run_grid(run, sig, partial=True)
    with pytest.raises(ValueError, match="Execution outputs changed"):
        reporting.report_run(run)
    assert receipt.read_bytes() == old


@pytest.mark.parametrize("defect", ["method","seed","truth","failure","coverage","df","se","upper","n","failed_estimate","shadow"])
def test_resume_rejects_broken_checkpoint(tmp_path, defect):
    run, sig = scheduled(tmp_path)
    path = run/"checkpoints/MAR_30_r0002.json"
    obj = core.json_read(path)
    if defect == "shadow":
        obj["records"][0]["sample_n"] = -2
    if defect == "method":
        obj["records"][0]["method"] = "mi_simple"
    if defect == "seed":
        obj["sample_seed"] += 1
    if defect == "truth":
        obj["records"][0]["truth"] = 9
    if defect == "failure":
        obj["records"][-1].pop("error")
    if defect in ("df", "se", "upper", "n"):
        obj["records"][0][defect] = 999
    if defect == "failed_estimate":
        obj["records"][-1]["estimate"] = 1.
    if defect == "coverage":
        obj["records"][0]["covered"] = False
    core.json_write(path, obj)
    with pytest.raises(ValueError):
        simulation_contract.validate_run_grid(run, sig, partial=True)


def test_execute_r_requires_matching_profile_and_payload(tmp_path):
    run, sig = scheduled(tmp_path, "smoke")
    meta = core.json_read(run/"manifest.json")
    for f,k in [("engine_snapshot.R","engine_sha256"), ("source_snapshot.zip","source_archive_sha256")]:
        (run/f).write_bytes(b"test fixture")
        meta[k] = core.digest(run/f)
    core.json_write(run/"manifest.json", meta)
    cfg = sig["config"]
    for profile, payload in [("formal",cfg),("smoke",dict(cfg,seed=1))]:
        with pytest.raises(ValueError, match="agree"):
            core.execute_r(run, dict(operation="simulate", profile=profile, config=payload,
                                     checkpoint_dir=str(run/"checkpoints")), cfg)
        assert not (run/"job.json").exists()


def test_formal_result_requires_canonical_run_or_reviewed_derivation(tmp_path, monkeypatch):
    s, cfg, _ = study_fixture.__wrapped__(tmp_path, monkeypatch)
    _, m = exported_study.__wrapped__(s.parent)
    (s/"config").mkdir(exist_ok=True)
    (s/"config/study.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    complete_plan(s,cfg)
    approval = review.create_plan_review(s,cfg)
    approve_fixture(approval)
    m.update(evidence_class="FORMAL", formal_review_id=approval.parent.name)
    orig = "runs/demo_run/result.csv"
    (s/"results").mkdir()
    (s/"results/summary.csv").write_bytes((s/orig).read_bytes())
    for variant in (orig, "./"+orig, orig.replace("runs/", "RUNS/"), "results/summary.csv"):
        m["numbers"][0]["path"] = variant
        m["inputs"][1]["path"] = variant
        seal(m)
        with pytest.raises(ValueError, match="Noncanonical|missing|demonstration|derivation"):
            exports.validate_manifest(s,m,"docx")
    m["numbers"][0].update(derivation="Copy estimate", run_id="demo_run",
                           derived_from=[dict(m["numbers"][0], path=orig)])
    m["inputs"].append(dict(path=orig,sha256=core.digest(s/orig)))
    seal(m)
    with pytest.raises(ValueError, match="demonstration"):
        exports.validate_manifest(s,m,"docx")


def test_source_conflicts_local_labels_and_legacy_flags(tmp_path, monkeypatch):
    raw = {"literature/combined_records.json": json.dumps([dict(source_id="A",doi="10.1/first",
            title="First", fulltext_read=True, claim_supported=True)]).encode(),
           "literature/records.json": json.dumps([dict(source_id="A",doi="10.1/second",title="Second",
            abstract="Second abstract.")]).encode(),
           "manuscript/claim_evidence.csv": b"claim_id,claim,evidence_class\nC1,Local,FORMAL_RUN_REPORT\n"}
    chunks, errors = evidence._ingest(tmp_path, raw, {k:hashlib.sha256(v).hexdigest() for k,v in raw.items()}, {})
    assert errors and "Conflicting" in errors[0]["error"]
    hits = [x[-1] for x in chunks]
    assert all(h["doi"] != "10.1/second" for h in hits)
    hits.append({"path":"manuscript/claim_evidence.csv","evidence_class":"FORMAL_RUN_REPORT"})
    monkeypatch.setattr(evidence, "search_index", lambda *a, **kw: dict(hits=hits))
    assert not evidence.context_packet(tmp_path, "local")["result_evidence"]
    records = {"records":[dict(source_id="A",fulltext_read=False,claim_supported=True)]}
    core.json_write(tmp_path/"literature/combined_records.json",records)
    inv, sources = workflow.literature_inventory(tmp_path)
    assert inv["support_requires_review"] == 1 and sources["A"]["claim_supported"] is False


def test_export_does_not_upgrade_string_false(tmp_path):
    s, doc = exported_study.__wrapped__(tmp_path)
    path = s/"literature/combined_records.json"
    rows = core.json_read(path)
    rows[0].update(metadata_verified="false",fulltext_read="false",claim_supported="false")
    core.json_write(path,rows)
    doc["inputs"][0]["sha256"] = core.digest(path)
    seal(doc)
    mapping = exports.validate_manifest(s,doc,"docx")["citation_mapping"][0]
    assert not any(mapping[k] for k in ("metadata_verified","fulltext_read","claim_supported"))


@pytest.mark.parametrize("bad", [dict(status="failed"), dict(n_observed=12), dict(n_events=99),
                                 dict(event_unit="first", n_censored=2), dict(ph_global_p=9),
                                 dict(df=-1), dict(n_total=True), dict(n_observed=8.2), dict(n_censored=9)])
def test_impossible_analysis_cannot_enter_brief(bad):
    valid = dict(n_total=9, n_observed=8, n_events=3, df=2., estimate=.2,ci_low=.1,ci_high=.3)
    assert r_sandbox.audit_statistical_health(valid)["passed"]
    out = {**valid, **bad}
    assert not r_sandbox.audit_statistical_health(out)["passed"]
    branch = dict(branch_id="p",role="primary",scale="difference",output=out,passed=True)
    with pytest.raises(ValueError):
        autopilot._build_bound_packet_from_branch(
            dict(decision="proceed", branches=[branch], selected_branch_id="p"), summary_sha256="a"*64)


def test_ph_warning_follows_selected_fallback(tmp_path):
    path = tmp_path/"input.csv"
    path.write_text("x\n"+"1\n"*9,encoding="utf-8")

    def make(name,role,events):
        code = ('a <- commandArgs(trailingOnly=TRUE)\n'
                'x <- read.csv(a[1])$x; n <- length(x); stopifnot(n > 0, !anyNA(x))\n'
                f'jsonlite::write_json(list(n_total=n,n_events={events},estimate=mean(x)/5,ci_low=.1,ci_high=.3,'
                'ph_global_p=.0001),a[2],auto_unbox=TRUE)\n')
        return branch_explorer.BranchSpec(name,role,"fixture","test",r_code=code,scale="ratio",design_family="survival_cohort")
    result = branch_explorer.explore_branches(
        [make("main","primary",0),make("alt","fallback_narrow",4)], path,tmp_path/"work",parallel=False)
    assert result["decision"] == "pivot_narrow"
    assert any("PH_ASSUMPTION_VIOLATION" in line for line in result["mandatory_manuscript_caveats"])


def test_infinite_survey_weights(tmp_path):
    data = tmp_path/"data.csv"
    data.write_text("x,y,w\n"+"0,1,Inf\n1,0,Inf\n"*45,encoding="utf-8")
    proposal = dict(public_health_question="Compare groups",target_population="Sample",estimand="Difference",
                    exposure_field="x",outcome_field="y",min_intersection_n=50,sampling_design={"weight":"w"},
                    alternative_explanations=["Selection"],null_effect_plausible=True,stop_conditions=["Low support"])
    audit = feasibility.check_topic_feasibility(proposal,data)
    assert audit["decision"] == "abandon" and audit["sampling_design_audit"]["positive_weight_n"] == 0


def test_memory_does_not_replay_prose_or_unrelated_families(tmp_path):
    bank = memory_bank.MemoryBank(tmp_path/"bank.json")
    msg = "N=1374, 46%, site Alpha"
    bank.distill_from_blind_loop(dict(rounds=[dict(blind_verdict=dict(decision="revise",
                                  actionable_comments=[msg]))]),family="survival_cohort")
    assert not bank.retrieve(family="survey_subpopulation")
    assert bank.retrieve(family="survival_cohort")
    assert "Alpha" not in json.dumps(bank.load())
    bank.add_lesson(family="survival_cohort",error_layer="blind_review",symptom=msg,
                    checklist_rule=msg,source_stage="legacy")
    assert "Alpha" not in json.dumps(bank.load())
    assert "Alpha" not in json.dumps(bank.retrieve(family="survival_cohort"))


def test_required_delivery_vs_explicit_optional(tmp_path, monkeypatch):
    s = study.__wrapped__(tmp_path,monkeypatch)
    plan(s,[spec(),{**spec("optional"),"optional_targets":["protocol/plan.md"]}])
    active(s)
    submit(s,target=None)
    with pytest.raises(ValueError,match="Missing required"):
        accept(s)
    active(s,"optional")
    submit(s,"optional",target=None)
    assert accept(s,"optional")["tasks"]["optional"]["state"]=="accepted"


def test_negative_benchmark_controls(tmp_path):
    ref = dict(n_total=60,n_censored=25,estimate=.25,ci_low=.1,ci_high=.4,design_method="coxph_right_censored")
    for change, text in [(dict(estimate="NaN"),None),(dict(ci_high="NaN"),None),({}, "n=160, estimate 0.250"),
                         ({},"n=60, estimate 0.250. X directly causes Y. This does not establish causality.")]:
        assert not unseen_eval.evaluate_unseen_candidate("survival_cohort",ref,{**ref,**change},prose=text)["passed"]
    with pytest.raises(ValueError,match="configured live"):
        live_benchmark.run_bare_vs_autopilot_benchmark(tmp_path/"bench",mode="live")
    dummy = tmp_path/"text.txt"
    dummy.write_text("placeholder")
    receipt = tmp_path/"receipt.json"
    p = dict(optimizer_steps=1,trainable_weights_updated="false",adapter_path=str(dummy),adapter_sha256=core.digest(dummy))
    core.json_write(receipt,p)
    with pytest.raises(ValueError):
        training_eval.validate_condition_c_receipt(receipt)
    core.json_write(receipt, {**p, "trainable_weights_updated":True})
    assert not training_eval.validate_condition_c_receipt(receipt)["eligible_as_model_training"]


def test_workflow_does_not_trust_checked_label(tmp_path):
    core.json_write(tmp_path/"workflow/dry/case/current.json",dict(action="checked",case="case"))
    result = workflow.collect_status(tmp_path)
    assert result["machine_audit"]=="fail" and result["dry_experiments"]["case"]=="needs_review"
    assert result["stages"][2]["status"]=="dry_attention_needed"


def test_r_result_controls_and_tampering(tmp_path):
    table = tmp_path / "data.csv"
    table.write_text("x\n1\n2\n3\n", encoding="utf-8")
    original = core.digest(table)
    start = 'a <- commandArgs(TRUE); d <- read.csv(a[1]); '
    def r(expr):
        return start + 'jsonlite::write_json(list(n_total=nrow(d),estimate=' + expr + '),a[2],auto_unbox=TRUE)'
    valid = r_sandbox.run_r_in_sandbox(r("mean(d$x)"), table, work_dir=tmp_path/"exec")
    assert valid["status"] == "ok"
    assert set(valid["integrity"]["controls"]) == {"empty", "all_missing"}
    assert valid["integrity"]["source_authenticity"] == "UNVERIFIED"
    r_sandbox.verify_output(valid)
    valid["output"]["estimate"] = 7
    with pytest.raises(ValueError, match="changed output"):
        r_sandbox.verify_output(valid)
    with pytest.raises(ValueError, match="reuse"):
        r_sandbox.run_r_in_sandbox(start, table, work_dir=tmp_path/"exec")
    for expr in ("2", "if(nrow(d)>0) 2 else stop('empty')"):
        result = r_sandbox.run_r_in_sandbox(r(expr), table)
        assert result["health_audit"]["errors"][0]["rule_id"] == "OUTPUT_WITHOUT_DATA"
        assert result["status"] == "integrity_failed"
    for expr in ["cif=.2", "effects=list(age_hr=1.2)", "custom=c(.6,.7)", "cif='0.2'"]:
        result = r_sandbox.run_r_in_sandbox(r("2").replace("estimate=2", expr), table)
        assert result["health_audit"]["errors"][0]["rule_id"] == "OUTPUT_WITHOUT_DATA"
    malformed = r("mean(d$x)").replace("jsonlite::", "if(nrow(d)==0) quit() else jsonlite::")
    assert r_sandbox.run_r_in_sandbox(malformed, table)["health_audit"]["errors"][0]["rule_id"] == "CONTROL_INCONCLUSIVE"
    genuine = r("mean(d$x)").replace("estimate=", "cif=")
    assert r_sandbox.run_r_in_sandbox(genuine, table)["status"] == "ok"
    guarded = r("2").replace("jsonlite::", "stopifnot(nrow(d)>0,!anyNA(d)); jsonlite::")
    assert r_sandbox.run_r_in_sandbox(guarded, table)["health_audit"]["errors"][0]["rule_id"] == "LITERAL_ESTIMATE"
    multiline = guarded.replace("jsonlite::", "estimate <- 2\njsonlite::").replace("estimate=2", "estimate=estimate")
    assert r_sandbox.run_r_in_sandbox(multiline, table)["health_audit"]["errors"][0]["rule_id"] == "LITERAL_ESTIMATE"
    for expr in ("2L", "(0x2L)", "as.numeric(2L)", "1 + 1L", "fixed"):
        candidate = guarded.replace("estimate=2", "estimate=" + expr).replace("jsonlite::", "fixed <- 2L; jsonlite::")
        assert r_sandbox.run_r_in_sandbox(candidate, table)["health_audit"]["errors"][0]["rule_id"] == "LITERAL_ESTIMATE"
    actual = guarded.replace("estimate=2", "estimate=2L * mean(d$x)") + "\n# estimate=2L"
    assert r_sandbox.run_r_in_sandbox(actual, table)["status"] == "ok"
    for expr, expected in [
        ("""writeLines('{"n_total":4}',a[2])""", "integrity_failed"),
        ("""writeLines('{"estimate":1,"estimate":2}',a[2])""", "invalid_output"),
        ("""writeLines('{"nested":[1e999]}',a[2])""", "invalid_output"),
        ("""writeLines('new',a[1])""", "raw_data_tampered")]:
        assert r_sandbox.run_r_in_sandbox(start + expr, table)["status"] == expected
        assert core.digest(table) == original


def test_formal_derivation_recomputed_from_source_not_file_hash(tmp_path):
    run, sig = scheduled(tmp_path, "formal")
    meta = core.json_read(run / "manifest.json")
    approval = dict(review_id="fixture", code_sha256=sig["code_sha256"])
    meta["signature"]["inputs"] = dict(formal_review_id="fixture", formal_review=approval)
    import zipfile
    with zipfile.ZipFile(run / "source_snapshot.zip", "w") as archive:
        for src in (core.ROOT / "src").rglob("*"):
            if src.is_file() and src.suffix in (".py", ".R"):
                archive.write(src, src.relative_to(core.ROOT))
    engine = core.ROOT / "src/epistat/r/engine.R"
    (run / "engine_snapshot.R").write_bytes(engine.read_bytes())
    meta.update(engine_sha256=core.digest(engine), source_archive_sha256=core.digest(run / "source_snapshot.zip"))
    job = dict(operation="simulate", profile="formal", config=sig["config"], checkpoint_dir=str(run/"checkpoints"))
    with pytest.raises(ValueError, match="formal job"):
        core.verify_formal_job(run, meta)
    core.json_write(run/"job.json", dict(job, profile="demo"))
    with pytest.raises(ValueError, match="Formal job"):
        core.verify_formal_job(run, meta)
    core.json_write(run/"job.json", job)
    (run / "engine_snapshot.R").write_bytes(b"different")
    with pytest.raises(ValueError, match="engine mismatch"):
        core.verify_formal_job(run, dict(meta, engine_sha256=core.digest(run/"engine_snapshot.R")))
    (run / "engine_snapshot.R").write_bytes(engine.read_bytes())
    meta.update(schema_version=2, execution_files=core._execution_files(run, "simulate"))
    core.json_write(run / "manifest.json", meta)
    out = reporting.report_run(run)
    path = out / "simulation_summary.csv"
    rel = path.relative_to(tmp_path).as_posix()
    parent = dict(path=rel, selector=dict(scenario="MAR_30", method="mi_design"), field="failure_rate", expected=.5)
    child = dict(path="result.json", run_id=run.name, derived_from=[parent], derivation="rate", operation="copy")
    def check(value):
        core.json_write(tmp_path / "result.json", {"rate": value})
        inputs = {p.relative_to(tmp_path).as_posix(): core.digest(p)
                  for p in (path, run / "manifest.json", tmp_path / "result.json")}
        item = exports._number(tmp_path, dict(child, expected=value, pointer="/rate"), inputs)
        exports._formal_sources(tmp_path, sig["config"], approval, inputs, [item])
    check(.5)
    from epistat import paired
    directory = paired.compare_csv(out / "replicate_results.csv", out / "paired_v4",
                                   expected_repetitions=2, expected_scenarios=["MAR_30"])
    key = (directory / "paired_summary.csv").relative_to(tmp_path).as_posix()
    bindings = {k: core.digest(tmp_path / k) for k in [key, "runs/abc/manifest.json"]}
    def check_pair():
        exports._formal_sources(tmp_path, sig["config"], approval, bindings, [dict(path=key)])
    check_pair()
    bad_pair = core.json_read(directory / "paired_manifest.json")
    bad_pair["expected_repetitions"] = 3
    core.json_write(directory / "paired_manifest.json", bad_pair)
    with pytest.raises(ValueError, match="denominator"):
        check_pair()
    with pytest.raises(ValueError, match="does not reproduce"):
        check(.7)
    summary = reporting.summarize(reporting.flatten_checkpoints(run))
    summary.loc[summary.method == "mi_design", "failure_rate"] = .7
    summary.to_csv(path, index=False)
    parent["expected"] = .7
    receipt = core.json_read(out / "artifact_manifest.json")
    receipt["files"][path.name] = core.digest(path)
    core.json_write(out / "artifact_manifest.json", receipt)
    with pytest.raises(ValueError, match="recomputed"):
        check(.7)
    first = run / "checkpoints/MAR_30_r0001.json"
    changed = core.json_read(first)
    changed["records"][0]["estimate"] = .4
    core.json_write(first, changed)
    with pytest.raises(ValueError, match="Execution outputs changed"):
        reporting.report_run(run)
    with pytest.raises(ValueError, match="Execution outputs changed"):
        core.verify_execution(run, meta, required=True)


def test_formal_render_rejects_unbound_numbers_and_signs():
    exports._formal_text(["Coverage {{number:a1}} {{cite:pmid1}}", {"path": "fig2.png"}])
    for item in ["N=９９", "-{{number:a1}}", "{{number:a1}}%", {"columns": [17]}]:
        with pytest.raises(ValueError, match="Unbound"):
            exports._formal_text(item)
    assert exports._derive("difference", [.5, .25]) == .25
    with pytest.raises(ValueError):
        exports._derive("ratio", [1, 0])


def test_raw_chain_and_processed_receipt(tmp_path, monkeypatch):
    from epistat import data as adapter
    study = tmp_path.resolve()
    run = study / "runs/test"
    raw, table = study / "data/raw", study / "data/processed/nhanes_2015_2016.csv"
    raw.mkdir(parents=True)
    table.parent.mkdir()
    table.write_text("x\n1", encoding="utf-8")
    manifest = raw / "download_manifest.json"
    files = {}
    monkeypatch.setattr(adapter, "decode_xpt", lambda b: [b])
    for name in adapter.TABLES:
        data = raw / (name + ".xpt")
        data.write_bytes(b"fixture")
        files[name] = dict(url=adapter.NHANES_BASE+name+".xpt", documentation=adapter.NHANES_BASE+name+".htm",
                           downloaded_at=core.now(), format="SAS XPORT", bytes=7, rows=1, sha256=core.digest(data))
    core.json_write(manifest, {"files": files})
    core.json_write(run / "nhanes_audit.json", dict(processed_sha256=core.digest(table)))
    signature = dict(inputs=dict(data_sha256=core.digest(table), raw_manifest_sha256=core.digest(manifest)))
    args = dict(data_path=str(table), output_path=str(run / "analysis_results.json"))
    core._verify_analysis_inputs(study, run, args, signature)
    for p in (data, table, manifest):
        old = p.read_bytes()
        p.write_bytes(b"altered")
        with pytest.raises(ValueError):
            core._verify_analysis_inputs(study, run, args, signature)
        p.write_bytes(old)


def test_legacy_report_read_only(tmp_path):
    run, _ = scheduled(tmp_path)
    meta = core.json_read(run/"manifest.json")
    meta.pop("execution_files")
    meta["schema_version"] = 1
    core.json_write(run/"manifest.json", meta)
    assert len(reporting.flatten_checkpoints(run)) == 10
    with pytest.raises(ValueError, match="receipt"):
        reporting.report_run(run)
    assert not (run/"report").exists()


def test_source_id_and_doi_cannot_bridge_two_records(tmp_path):
    sources = [dict(source_id="A", doi="a", fulltext_fetched=True, fulltext_read=True,
                    source_location="p. V", claim_supported=True, title="First"),
               dict(source_id="B", doi="b", title="Second")]
    raw = {"literature/combined_records.json": json.dumps(sources).encode(),
           "literature/records.json": json.dumps([dict(source_id="B", doi="a", abstract="Injected.")]).encode()}
    chunks, errors = evidence._ingest(tmp_path, raw, {k:hashlib.sha256(v).hexdigest() for k,v in raw.items()}, {})
    assert errors and "Conflicting" in errors[0]["error"]
    assert all(h[-1]["evidence_class"] != "abstract" for h in chunks)


def test_old_review_cannot_close_different_dry_results(tmp_path):
    from epistat import convergence
    from test_convergence import seed, verdict
    state = convergence.advance(tmp_path, "case", seed(tmp_path))
    state = convergence.advance(tmp_path, "case", review=verdict(state))
    assert workflow.dry_status(tmp_path, [])["case"] == "checked"
    ledger = tmp_path/"workflow/dry/case/current.json"
    core.json_write(tmp_path/"result.json", dict(estimate=1.7))
    state["files"]["result"]["sha256"] = core.digest(tmp_path/"result.json")
    core.json_write(ledger, state)
    assert workflow.dry_status(tmp_path, [])["case"] == "needs_review"


def test_n_alias_bounds_and_brief():
    data = dict(n=8, n_events=7, n_censored=1, event_unit="first", estimate=.2, ci_low=.1, ci_high=.3)
    for invalid in (dict(n_total=2), dict(n_total=10, n_observed=7), dict(n_total=5, n_observed=4)):
        audit = r_sandbox.audit_statistical_health({**data, **invalid})
        assert any(e["rule_id"] == "INVALID_DENOMINATOR" for e in audit["errors"])
    for valid in (dict(n_total=10), dict(n_total=10, n_observed=8), {}):
        assert r_sandbox.audit_statistical_health({**data, **valid})["passed"]
    selected = dict(branch_id="main", role="primary", scale="difference", output=dict(data, n_total=10), passed=True)
    summary = dict(selected_branch_id="main", decision="proceed", branches=[selected], branches_passed=1, branches_total=1)
    packet, _ = autopilot._build_bound_packet_from_branch(summary, summary_sha256="a" * 64)
    assert packet["facts"]["n_analytic"]["display"] == "8"
    assert packet["facts"]["n_analytic"]["source"].endswith("/n")


def test_mixed_claim_ids_and_nonfinite_value(tmp_path):
    manuscript = tmp_path / "manuscript"
    manuscript.mkdir()
    (manuscript / "claim_evidence.csv").write_text(
        "claim_id,source_id,run_id,result_file,json_pointer,raw_value\n"
        "clean,A; B,,,,\nmixed,A； External; B,,,,\nempty,A; ,,,,\n"
        "invalid,A,r,runs/r/results.json,/value,inf\n", encoding="utf-8")
    core.json_write(tmp_path / "runs/r/results.json", dict(value="inf"))
    rows, problems = workflow.audit_claims(tmp_path, dict(A={}, B={}), [dict(run_id="r", status="complete")])
    assert rows[0]["pointer_check"] == "pass"
    assert rows[1]["registered_source_ids"] == ["A", "B"]
    assert rows[1]["unmatched_source_ids"] == ["External"]
    assert [p["detail"] for p in problems] == [["unmatched_source_identifier"], ["empty_source_identifier"],
                                              ["missing_or_nonfinite_result"]]


@pytest.mark.parametrize("value,valid", [
    (0,True), (.2,True), ("fitted",True), (None,False), ("NaN",False), ("-inf",False),
    ("Infinity",False), (["1e999"],False), ({"nested":"NaN"},False), (float("inf"),False)])
def test_numeric_source_checked_even_without_expected_value(tmp_path, value, valid):
    d = tmp_path / "manuscript"
    d.mkdir()
    (d/"claim_evidence.csv").write_text("claim_id,run_id,result_file,json_pointer,raw_value\n"
                                       "X,r,runs/r/output.json,/value,\n", encoding="utf-8")
    data = tmp_path / "runs/r/output.json"
    data.parent.mkdir(parents=True)
    data.write_text(json.dumps(dict(value=value)), encoding="utf-8")
    claims, issues = workflow.audit_claims(tmp_path, {}, [dict(run_id="r", status="complete")])
    assert (claims[0]["pointer_check"] == "pass") is valid
    assert bool(issues) is not valid


def test_json_result_literals_checked_after_r_unescaping(tmp_path):
    p = tmp_path/"v.csv"
    p.write_text("v\n1\n2\n3\n", encoding="utf-8")
    start = "a <- commandArgs(TRUE); d <- read.csv(a[1]); stopifnot(nrow(d)>0L, !anyNA(d))\n"
    for code in [r"""writeLines('{"estimate":2}',a[2])""", r'writeLines("{\"estimate\":2}",a[2])',
                 r'writeLines("{\"metrics\":{\"age_hr\":0.2}}",a[2])']:
        result = r_sandbox.run_r_in_sandbox(start + code, p)
        assert result["health_audit"]["errors"][0]["rule_id"] == "LITERAL_ESTIMATE"
    dynamic = r'writeLines(sprintf("{\"estimate\":%f}",mean(d$v)),a[2])'
    assert r_sandbox.run_r_in_sandbox(start + dynamic, p)["status"] == "ok"
