"""Independent synthetic maintenance cases. No manuscript, provider data or real sign-off."""
import json

import pandas as pd
import pytest

from epistat import (challenge, claim_check, convergence, core, data, exports, finish, manuscript,
                     paper_workshop, transfer_audit, workflow, writing_render)


@pytest.mark.parametrize("sep", ["", ".", "e", "E+", "．", "\u200b", "**", "<!-- -->", "</strong><em>", "\\.", "\u2063", "\ufe0f", "<span class=x>", "<wbr>", "\u202f", ","])
def test_assembled_number(sep):
    t = "值为{{number:a}}" + sep + "{{number:b}}。"
    facts = {"a": {"display": "4", "meaning": "test"}, "b": {"display": "8", "meaning": "test"}}
    with pytest.raises(ValueError):
        writing_render.render_markdown(t.encode(), "results", facts, list(facts))
    with pytest.raises(ValueError):
        exports._formal_text([{"paragraphs": [t]}])
    with pytest.raises(ValueError):
        manuscript._structure(f"# 标题\n## 摘要\n{t}\n## 引言\n背景\n## 方法\n方法\n## 结果\n{t}\n## 讨论\n局限", list(facts))


@pytest.mark.parametrize("sep", [" 人，另有 ", "–", "-", "~", " / ", ", ", "、"])
def test_distinct_numbers(sep):
    t = "值为{{number:a}}" + sep + "{{number:b}}。"
    facts = {"a": {"display": "4", "meaning": "test"}, "b": {"display": "8", "meaning": "test"}}
    assert ("4"+sep+"8") in writing_render.render_markdown(t.encode(), "results", facts, list(facts))[0].decode()
    exports._formal_text([{"paragraphs": [t]}])


def ordinary(study, result, recipe, table="x\n5\n7\n15\n"):
    files = dict(protocol="design.md", data="input.csv", code="code.R", result="result.json")
    for name, body in zip(files.values(), ["synthetic sum", table, "# fixture", result], strict=True):
        (study / name).write_text(body)
    if recipe is not None:
        files["recalculation"] = "spec.json"
        (study / "spec.json").write_text(recipe)
    state = convergence.advance(study, "toy", files)
    convergence.advance(study, "toy", review=dict(
        context="independent", reviewer="fixture", decision="accept", snapshot=state["snapshot"],
        checks={k: dict(passed=True, evidence="synthetic assertion only") for k in convergence.CHECKS}))
    return finish.inspect_study(study)


SPEC = '{"total":{"op":"sum","column":"x"}}'


@pytest.mark.parametrize("value,recipe", [
    ('{"total":17}', None), ('{"total":17}', SPEC), ('{"total":27}', None),
    ('{"total":27,"other":17}', SPEC),
    ('{"total":27}', SPEC.replace("sum", "calculate")), ('{"total":true}', SPEC)])
def test_unsupported_result_with_text_only_review(tmp_path, value, recipe):
    report = ordinary(tmp_path, value, recipe)
    assert report["status"] == "blocked" and "handoff" not in report
    assert report["blockers"][0]["reason"].startswith("recalculation_")


def test_check_arithmetic_limits_disclosure(tmp_path):
    report = ordinary(tmp_path, '{"total":0.3}', SPEC, "x\n0.1\n0.2\n")
    assert report["status"] == "ready_for_user" and report["scientific_approval"] == "UNVERIFIED"
    row = report["handoff"]["cases"][0]
    assert row["recalculation"]["matched_fields"] == 1 and "total" not in json.dumps(row)


def provider_files(root):
    ids = [1, 2, 3, 4]
    tables = dict(DEMO_I=pd.DataFrame(dict(SEQN=ids, RIDSTATR=[2]*4, RIDAGEYR=[18, 20, 64, 65],
                                           RIAGENDR=[1, 2]*2, WTMEC2YR=[1.]*4, SDMVPSU=[1, 2]*2, SDMVSTRA=[1, 1, 2, 2])),
                  BPX_I=pd.DataFrame(dict(SEQN=ids, BPXSY1=[110]*4, BPXSY2=[111]*4, BPXSY3=[112]*4)),
                  BMX_I=pd.DataFrame(dict(SEQN=ids, BMXBMI=[24.]*4)))
    raw = root / "data/raw"
    raw.mkdir(parents=True)
    (root / "data/processed").mkdir()
    files = {}
    for k in tables:
        f = raw / (k + ".xpt")
        f.write_bytes(k.encode())
        files[k] = dict(url=data.NHANES_BASE+k+".xpt", documentation=data.NHANES_BASE+k+".htm",
                        downloaded_at=core.now(), format="SAS XPORT", bytes=f.stat().st_size, rows=4, sha256=core.digest(f))
    core.json_write(raw / "download_manifest.json", dict(files=files))
    return tables


@pytest.mark.parametrize("age,count", [(18, 4), (20, 3), (65, 1)])
def test_age_target(tmp_path, monkeypatch, age, count):
    tables = provider_files(tmp_path)
    monkeypatch.setattr(data, "decode_xpt", lambda b: tables[b.decode()])
    cfg = core.default_config("synthetic")
    cfg["nhanes"]["adult_min_age"] = age
    path, report = data.prepare_nhanes(tmp_path, cfg)
    assert report["analysis_domain_n"] == count == pd.read_csv(path)["eligible"].sum()
    assert f">={age} " in report["target"] and report["adult_min_age"] == age
    assert f">={age} " in (path.parent / "data_dictionary.csv").read_text(encoding="utf-8")
    assert workflow.audit_raw(tmp_path)[0]["status"] == "pass"


@pytest.mark.parametrize("field,value", [("url", "absent"), ("bytes", -1), ("bytes", 99), ("format", "fake"),
                                         ("downloaded_at", "unknown"), ("documentation", "missing"), ("is_simulated_fallback", True)])
def test_receipt_not_only_digest(tmp_path, monkeypatch, field, value):
    tables = provider_files(tmp_path)
    monkeypatch.setattr(data, "decode_xpt", lambda b: tables[b.decode()])
    path = tmp_path / "data/raw/download_manifest.json"
    doc = core.json_read(path)
    doc["files"]["DEMO_I"][field] = value
    core.json_write(path, doc)
    assert workflow.audit_raw(tmp_path)[0]["status"] == "fail"
    with pytest.raises(ValueError):
        data.prepare_nhanes(tmp_path, core.default_config("synthetic"))


def comparison():
    return dict(scope="synthetic", family="general", question="risk", estimand="difference", dictionary="fixture",
                baseline="reference", claim="contrast", alternative="opposite", decision="review", gap="difference",
                if_refuted="report", fields=dict(a="percentage %", b="per thousand ‰"),
                tests=[dict(left="a", right="b", meaning="compare risks", expect="less", tolerance=0)])


def test_rescale_before_decision():
    plan = comparison()
    challenge.validate(plan)
    for x, y, verdict in [(3, 30, False), (0.07, 0.7, False), (3, 31, True)]:
        row = challenge.assess(plan, dict(a=x, b=y))["tests"][0]
        assert row["consistent"] is verdict
        assert row["observed_right"] == y and row["right_to_left_scale"] == "1/10"
    plan["tests"][0]["tolerance"] = 0.1
    assert not challenge.assess(plan, dict(a=3, b=31))["tests"][0]["consistent"]
    plan["fields"]["b"] = "people"
    with pytest.raises(ValueError):
        challenge.validate(plan)


@pytest.mark.parametrize("sentence,fragment", [("We found no increase in risk.", "increase in risk"),
                                                ("未观察到风险升高。", "风险升高"),
                                                ("暴露不增加风险。", "增加风险"), ("风险并不升高。", "升高")])
def test_omitted_negative(sentence, fragment):
    meta = dict(claim_sha256="mock", source_sha256="fixture")
    packet = dict(**meta, access="abstract_only", passages=[dict(location="results", text=sentence)], publication_alerts=[])
    record = dict(**meta, verdict="supported", citations=[dict(location="results", quote=fragment)],
                  population="synthetic", time="test", reason="synthetic", rewrite="")
    with pytest.raises(ValueError, match="context"):
        claim_check._review(record, packet)
    record["citations"][0]["quote"] = sentence
    assert claim_check._review(record, packet)["verdict"] == "supported"


@pytest.fixture
def manuscript_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "ROOT", tmp_path)
    monkeypatch.setattr(core, "STUDIES", tmp_path / "studies")
    folder = tmp_path / "studies/toy/manuscript"
    folder.mkdir(parents=True)
    return folder


@pytest.mark.parametrize("phrase,expected", [
    ("暴露组风险高于对照组（RR 0.73，95% CI 0.64 至 0.94）。", True),
    ("暴露组风险低于对照组（RR 0.73，95% CI 0.64 至 0.94）。", False),
    ("暴露组风险低于对照组（RR 1.23，95% CI 1.14 至 1.34）。", True),
    ("暴露组风险高于对照组（RR 1.23，95% CI 1.14 至 1.34）。", False),
    ("与对照组相比，暴露组风险升高（RR 0.73，95%置信区间 0.64至0.94）。", True),
    ("与对照组相比，暴露组风险降低（RR 0.73，95%置信区间 0.64至0.94）。", False),
    ("Compared with the control group, risk was higher (RR 0.73, 95% CI 0.64 to 0.94).", True),
    ("Risk ratio 0.73 (95% CI 0.64 to 0.94), significantly higher.", True),
    ("Risk ratio 0.73 (95% CI 0.64 to 0.94), significantly lower.", False)])
def test_direction(manuscript_dir, phrase, expected):
    (manuscript_dir/"x.md").write_text("## Results\n"+phrase, encoding="utf-8")
    out = paper_workshop.workshop("toy", draft="manuscript/x.md")
    assert any(a["code"] == "direction_conflict" for a in out["critical_review"]["actions"]) is expected


def test_nonadjacent_reintroduction(manuscript_dir):
    a = "这里是一段专供合成测试使用且不含任何真实信息的文字。"
    prior = {}
    for i, (body, origin) in enumerate([(a, "generated"), ("完全不同的段落。", "author"), ("另述，"+a, "author")]):
        (manuscript_dir/f"{i}.md").write_text("## 讨论\n"+body, encoding="utf-8")
        opts = dict(draft=f"manuscript/{i}.md", **prior)
        notes = paper_workshop.workshop("toy", seed=True, **opts)
        assert a not in json.dumps(notes, ensure_ascii=False)
        notes["origins"] = dict.fromkeys(notes["origins"], origin)
        core.json_write(manuscript_dir/f"{i}.json", notes)
        out = paper_workshop.workshop("toy", notes=f"manuscript/{i}.json", **opts)
        prior = dict(against=opts["draft"], prior_notes=f"manuscript/{i}.json")
    assert out["authorship"]["blocks"][0]["origin"] == "unknown" and out["history_gaps"]


def test_possible_shared_ids(tmp_path):
    keys = []
    for i, ids in enumerate(["012\n41.0", "１２\n４１"]):
        f = tmp_path/f"{i}.csv"
        f.write_text("sample\n"+ids+"\n", encoding="utf-8")
        keys.append(transfer_audit.table(f, "sample")[1])
    assert len(keys[0] & keys[1]) == 2


@pytest.mark.parametrize("sd", [-0.1, None, True, float("nan"), float("inf")])
def test_cluster_dispersion(sd):
    cfg = core.default_config("synthetic")
    cfg["population"]["cluster_sd"] = sd
    with pytest.raises(ValueError):
        core.validate_simulation_config(cfg)


def test_r_seed_range():
    cfg = core.default_config("synthetic")
    cfg["profiles"]["formal"]["repetitions"] = 30_000_000
    with pytest.raises(ValueError):
        core.validate_simulation_config(cfg)


@pytest.mark.integration
def test_seed_grid_and_repeatability(tmp_path):
    import subprocess

    check = """
    source('src/epistat/r/engine.R')
    for (n in c(6, 99, 100, 102, 303)) {
      s <- unlist(lapply(1:3, function(i) {
        grid <- vapply(seq_len(n), function(k) unlist(simulation_seeds(17, 6000, n, i, k)), numeric(3))
        stopifnot(length(unique(grid[1,])) == 1)
        c(grid[1,1], grid[2,], grid[3,])
      }))
      stopifnot(!anyDuplicated(s))
      stopifnot(simulation_seeds(17, 6000, n, 1, 1)$mi > simulation_seeds(17, 6000, n, 6000, n)$missing)
    }
    stopifnot(all(unlist(simulation_seeds(17, 2000, 6, 3, 4)) == c(317, 321, 500321)))
    """
    script = tmp_path / "seeds.R"
    script.write_text(check, encoding="utf8")
    proc = subprocess.run([core.rscript_path(), "--vanilla", str(script)], cwd=core.ROOT,
                          env=core.r_environment(), capture_output=True, timeout=60)
    assert proc.returncode == 0, proc.stderr.decode(errors="replace")


@pytest.mark.integration
@pytest.mark.parametrize("different", [False, True, "same_text"])
def test_real_paired_r(tmp_path, different):
    (tmp_path / "csv.csv").write_text("x\n5\n7\n15\n")
    (tmp_path / "protocol.md").write_text("synthetic unweighted mean")
    for name, expression in [("main", "mean(d$x)"), ("second", "sum(d$x) / nrow(d)" + (" + 1" if different else ""))]:
        (tmp_path / (name + ".R")).write_text(
            "args <- commandArgs(trailingOnly = TRUE)\nd <- read.csv(args[1])\n"
            "jsonlite::write_json(list(n = nrow(d), estimate = "+expression+"), args[2], auto_unbox=TRUE)\n")
    if different == "same_text":
        # Different raw hashes, identical R code after decoding and newline normalization.
        (tmp_path/"second.R").write_text((tmp_path/"main.R").read_text(), encoding="utf-8-sig", newline="\n")
    for case, control in [("main", "second"), ("second", "main")]:
        files = dict(protocol="protocol.md", data="csv.csv", code=case+".R", reference_code=control+".R")
        state = convergence.advance(tmp_path, case, files, run_r="general")
        assert state["action"] == "review", state.get("open")
        convergence.advance(tmp_path, case, review=dict(
            context="independent", reviewer="fixture", decision="accept", snapshot=state["snapshot"],
            checks={k: dict(passed=True, evidence="synthetic assertion only") for k in convergence.CHECKS}))
        if case == "main":
            assert finish.inspect_study(tmp_path)["status"] == "blocked"
    report = finish.inspect_study(tmp_path)
    if different == "same_text":
        assert report["status"] == "blocked"
        assert {b["reason"] for b in report["blockers"]} == {"recalculation_identical_program"}
    elif different:
        assert report["status"] == "blocked"
        assert {b["reason"] for b in report["blockers"]} == {"recalculation_mismatch"}
    else:
        assert report["status"] == "ready_for_user"
        assert len(report["handoff"]["cases"]) == 2
        assert all(c["recalculation"]["matched_fields"] == 2 for c in report["handoff"]["cases"])
        (tmp_path / "second.R").write_text("# source changed")
        assert finish.inspect_study(tmp_path)["status"] == "blocked"


def test_refutation_core_crosschecked_by_enumeration():
    from itertools import product

    from epistat import inquiry

    observed = dict(a=True, b=False, c=True, inconclusive=None)
    for bits in product([False, True], repeat=9):
        conflicts = {h: [c for c, fail in zip("abc", bits[i*3:i*3+3], strict=True) if fail]
                     for i, h in enumerate("XYZ")}
        actual = inquiry._refutation(conflicts, observed)
        assert actual["unresolved"] == ["inconclusive"]
        assert actual["missing_explanation"] == all(conflicts.values())
        if actual["missing_explanation"]:
            cases = {row["case"] for row in actual["check"]}
            assert cases <= set("abc") and all(cases.intersection(items) for items in conflicts.values())
            for c in cases:
                assert not all((cases-{c}).intersection(items) for items in conflicts.values())


def test_review_packet_and_duplicate_evidence(manuscript_dir):
    path = manuscript_dir / "x.md"
    path.write_text("## 引言\n研究目的\n## 方法\n公开数据\n## 结果\n结果接近显著。\n## 讨论\n隐藏判断", encoding="utf8")
    args = dict(draft="manuscript/x.md")
    notes = paper_workshop.workshop("toy", seed=True, **args)
    notes["review"]["claims"] = [dict(id="a", role="primary", at=dict(introduction=2, methods=4, results=6,
                                        discussion=8), fields=[], displays=[])]
    notes["review"]["comparisons"] = [
        dict(claim="a", id=i, identifier="PMID:123", location=loc, relation=rel,
             difference="PRIVATE", falsifier="PRIVATE")
        for i, loc, rel in [("x", "Table 1", "increment"), ("y", "TABLE  1", "answered")]]
    core.json_write(manuscript_dir/"x.json", notes)
    out = paper_workshop.workshop("toy", notes="manuscript/x.json", **args)
    audit = out["critical_review"]
    assert {"source_disagreement", "borderline_language"} <= {a["code"] for a in audit["actions"]}
    blind = json.dumps(audit["evidence_first"], ensure_ascii=False)
    assert not any(x in blind for x in ["PRIVATE", "隐藏判断", "answered", "increment", "disputed"])
    assert audit["evidence_first"][0]["source_locations"] == [dict(identifier="PMID:123", location="Table 1")]
    assert "PRIVATE" not in out["gemini_questions"]


def test_scaled_inquiry():
    from epistat import inquiry

    plan = comparison()
    report = challenge.assess(plan, dict(a=3, b=30))
    row = report["tests"][0]
    assert challenge.public_row("tests", row)["right_to_left_scale"] == "1/10"
    assert challenge.contradictions(report) == {("tests", 0, 0)}
    assert inquiry._gap(row)["at_boundary"] is True
    assert report["route"] == "narrow_claim"


@pytest.mark.parametrize("table", ["x,x\n27,27\n", "x\n27\n\n", "x\n27\nNaN\n", "x\n27\n1,2\n", "x\n27.00000000000000001\n"])
def test_arithmetic_does_not_drop_rows_or_round(tmp_path, table):
    report = ordinary(tmp_path, '{"total":27}', SPEC, table)
    assert report["status"] == "blocked" and "handoff" not in report


def test_review_snapshot_must_include_recipe(tmp_path):
    assert ordinary(tmp_path, '{"total":27}', None)["status"] == "blocked"
    (tmp_path / "spec.json").write_text(SPEC)
    state = convergence.advance(tmp_path, "toy", {"recalculation": "spec.json"})
    assert state["action"] == "review"
    assert finish.inspect_study(tmp_path)["status"] == "continue"
    (tmp_path / "spec.json").write_text(SPEC.replace("sum", "mean"))
    with pytest.raises(ValueError, match="Locked recalculation"):
        convergence.advance(tmp_path, "toy")


@pytest.mark.parametrize("incompatible", ["person-years ‰", "12 months ‰", "percentage points", "% or ‰"])
def test_scale_cannot_override_estimand(incompatible):
    plan = comparison()
    plan["fields"]["b"] = incompatible
    with pytest.raises(ValueError):
        challenge.validate(plan)


def test_alias_negative_locations():
    from epistat.contracts import location_key

    assert location_key("sec.1") == location_key("Sec. １")
    assert location_key("Table 1 2") != location_key("Table 12")


def test_extended_grid_matches_streams_and_strict_reuse(tmp_path):
    from epistat import simulation_contract as grid

    cfg = core.default_config("synthetic")
    cfg["profiles"]["smoke"]["repetitions"] = 2
    cfg["missingness"]["rates"] = [i / 100 for i in range(1, 35)]
    scenarios = [(m, i) for m in ["MCAR", "MAR", "MNAR"] for i in range(1, 35)]
    for rep in (1, 2):
        for index, (mechanism, rate) in enumerate(scenarios, 1):
            scenario = f"{mechanism}_{rate:02d}"
            sample = cfg["seed"] + rep * 103
            path = tmp_path/"checkpoints"/f"{scenario}_r{rep:04d}.json"
            obj = dict(scenario=scenario, mechanism=mechanism, rate=rate/100, replicate=rep, truth=0.1,
                       sample_seed=sample, missing_seed=sample+index, mi_seed=sample+index+500000,
                       sample_n=5, population_n=25, missing_fraction=0.2,
                       records=[dict(method=k, status="failed", error="fixture", truth=0.1) for k in core.METHODS])
            core.json_write(path, obj)
    rows = [dict(**{k: record[k] for k in ("scenario", "sample_seed", "missing_seed", "mi_seed", "replicate")}, **r)
            for _, record in grid.checkpoints(tmp_path, cfg, "smoke") for r in record["records"]]
    df = pd.DataFrame(rows)
    assert grid.check_result_grid(df, cfg, "smoke")["documented_failed_records"] == 1020
    for field in ("sample_seed", "missing_seed", "mi_seed"):
        wrong = df.copy()
        wrong.loc[0, field] -= 3
        with pytest.raises(ValueError, match="seed"):
            grid.check_result_grid(wrong, cfg, "smoke")
        core.json_write(path, {**obj, field: obj[field]-3})
        with pytest.raises(ValueError, match="seed"):
            list(grid.checkpoints(tmp_path, cfg, "smoke", partial=True))
    legacy = dict(obj)
    for field in ("missing_seed", "mi_seed"):
        legacy.pop(field)
    core.json_write(path, legacy)
    with pytest.raises(ValueError, match="seed"):
        list(grid.checkpoints(tmp_path, cfg, "smoke"))


def test_raw_files_without_receipts_are_an_audit_failure(tmp_path):
    provider_files(tmp_path)
    (tmp_path/"data/raw/download_manifest.json").unlink()
    report, errors = workflow.audit_raw(tmp_path)
    assert report["status"] == "fail" and errors


@pytest.mark.parametrize("a,b", [("风险（每100人）", "风险（每1000人）"), ("风险（每百人）", "风险（每千人）"),
                                 ("风险（每１００人）", "风险（每千人）"), ("1 year risk %", "1-year risk ‰"),
                                 ("per 100 persons", "per 1,000 persons"), ("每万人", "每十万人"), ("每1万人", "每10万人")])
def test_denominator_words_and_time(a, b):
    plan = comparison()
    plan["fields"] = dict(a=a, b=b)
    challenge.validate(plan)
    assert not challenge.assess(plan, dict(a=3, b=30))["tests"][0]["consistent"]


@pytest.mark.parametrize("a,b", [("risk at 1 week %", "risk at 2 weeks ‰"),
                                 ("患病率（%）", "相对变化率（%）"), ("1周风险%", "3周风险‰"),
                                 ("risk per 100 persons", "incidence per 1000 person-years")])
def test_reject_different_dimensions(a, b):
    plan = comparison()
    plan["fields"] = dict(a=a, b=b)
    with pytest.raises(ValueError):
        challenge.validate(plan)
    with pytest.raises(ValueError):
        challenge.assess(plan, dict(a=3, b=30))


@pytest.mark.parametrize("evidence", ["x", "通过。", "OK", "...", "N/A"])
def test_placeholder_is_not_a_location(evidence):
    review = dict(snapshot="s", reviewer="fixture", context="independent", decision="accept",
                  checks={k: dict(passed=True, evidence=evidence) for k in convergence.CHECKS})
    with pytest.raises(ValueError, match="evidence location"):
        convergence._review(review, "s", "primary", {}, {})


@pytest.mark.parametrize("group", [" ", ",", "\u202f", "\u00a0", "\u2009", ""])
def test_grouped_denominator_preserves_decision(group):
    plan = comparison()
    plan["fields"] = dict(a="risk per 100 persons", b=f"risk per 100{group}000 persons")
    challenge.validate(plan)
    assert challenge.assess(plan, dict(a=3, b=30))["route"] == "narrow_claim"
    plan["fields"]["b"] = f"风险（每1{group}000人）"
    assert challenge.assess(plan, dict(a=3, b=30))["tests"][0]["right_to_left_scale"] == "1/10"


@pytest.mark.parametrize("number", ["100 00", "100,00", "100.000", "100 0000", "1 000 000", "1e5", "100k"])
def test_ambiguous_denominator_blocks(number):
    plan = comparison()
    plan["fields"] = dict(a="risk per 100 persons", b=f"risk per {number} persons")
    with pytest.raises(ValueError):
        challenge.validate(plan)


@pytest.mark.parametrize("clause,alert", [
    ("不良事件风险升高", True), ("暴露组不良反应发生率高于对照组", True), ("不同人群的风险升高", True),
    ("暴露组风险并不升高", False), ("不良反应发生率并不增加", False), ("不良事件风险没有升高", False),
    ("暴露组风险不显著升高", False), ("暴露组风险没有明显升高", False)])
def test_negative_or_noun(manuscript_dir, clause, alert):
    body = "## 结果\n" + clause + "（RR 0.73，95% CI 0.64 至 0.94）。"
    (manuscript_dir/"x.md").write_text(body, encoding="utf-8")
    out = paper_workshop.workshop("toy", draft="manuscript/x.md")
    assert any(a["code"] == "direction_conflict" for a in out["critical_review"]["actions"]) is alert
