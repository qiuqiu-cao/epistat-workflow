"""Generic offline checks, independent of research records and external accounts."""
import json
from pathlib import Path
import sys

import pytest
import requests

from epistat import cli, core, discovery, idea_radar as radar, r_sandbox, research_eval, scouting


def proposal():
    return dict(question="Why does take-up differ?", decision="Choose an intervention",
                anchors=[dict(source=s, location="appendix", facet="use", observation=o, unit=u)
                         for s, o, u in (("A", "higher", "visit"), ("B", "same", "person"))],
                candidates={"cost": dict(needs=["price", "income"]), "timing": dict(needs=["shift"], cost=2)},
                predictions={"price barrier": dict(cost=True, timing=False), "shift work": dict(cost=False, timing=True)},
                resources=[dict(name=s, fields=f, source="codebook", version="edition", coverage="panel",
                                license="fixture", permitted=True) for s, f in (("one", ["price", "shift"]),
                                                                                ("two", ["income"]))])


def test_scope_and_joint_coverage():
    p = proposal()
    original = json.dumps(p)
    a = scouting.scout(p)
    assert a["action"] == "align_scope" and a["contrasts"][0]["different_context"] == ["unit"]
    assert a["next_test"] == "timing" and a["tests"]["cost"]["possible"] == []
    assert a["resource_jobs"][0]["jointly_required"] == ["income", "price"]
    assert json.dumps(p) == original
    p["resources"][0]["permitted"] = 1
    assert scouting.scout(p)["next_test"] is None
    p["resources"][0]["permitted"] = True
    p["candidates"]["timing"]["decision_if"] = dict(consistent="Same", inconsistent=" same ")
    assert scouting.scout(p)["next_test"] is None
    p["predictions"]["price barrier"]["cost"] = 1
    with pytest.raises(ValueError):
        scouting.scout(p)


def test_independence_never_inferred_from_dataset_name():
    p = proposal()
    p.update(follow_up_of="prior")
    with pytest.raises(ValueError):
        scouting.scout(p)
    p["prior_samples"] = ["cohort"]
    row = p["resources"][0]
    row.update(sample_id=" COHORT ", overlap_excluded=True, independence_basis="distinct rosters", outcomes_seen=False)
    assert scouting.scout(p)["next_test"] is None
    row.update(sample_id="another", independence_basis="待核")
    assert scouting.scout(p)["next_test"] is None
    row.update(independence_basis="distinct samples", outcomes_seen=True)
    assert scouting.scout(p)["next_test"] is None
    row.update(outcomes_seen=False, overlap_excluded=False)
    assert scouting.scout(p)["next_test"] is None
    row["overlap_excluded"] = True
    result = scouting.scout(p)
    assert result["next_test"] == "timing" and result["independence"] == "UNVERIFIED"


def test_estimand_requirements_and_legacy_preview():
    p = proposal()
    p["estimand_needs"] = ["policy"]
    a = scouting.scout(p)
    assert a["tests"]["timing"]["descriptive_only"] == ["one"] and not a["next_test"]
    assert a["structurally_indistinguishable_count"] == a["unresolved_pair_count"] == 1
    p["resources"][0]["fields"].append("policy")
    a = scouting.scout(p)
    assert a["next_test"] == "timing" and a["unresolved_pair_count"] == 1
    assert a["structurally_indistinguishable_count"] == 0 and a["prediction_validity"] == "UNVERIFIED"
    p["predictions"][" spaced "] = p["predictions"].pop("shift work")
    assert scouting.preview(p)["status"] == "unavailable"


def test_unverified_labels_do_not_clear_followup():
    p = proposal()
    p.update(follow_up_of="proposal", prior_samples=["previous"])
    r = p["resources"][0]
    r.update(sample_id="ｐanel A", overlap_excluded=True, outcomes_seen=False, independence_basis="pending",
             version="?", license="NA")
    result = scouting.scout(p, known_cohorts=["Panel A"])
    checks = result["tests"]["timing"]["source_checks"][0]
    assert set(checks["unresolved"]) == {"distinct_sample", "overlap_audit", "version", "license"}
    assert result["prior_binding"] == "UNVERIFIED" and not result["next_test"]


def test_budget_and_locked_holdout():
    p = proposal()
    p.update(budget=2, replication="copy", lesson=dict(origin="cost", holdout="timing"))
    assert scouting.scout(p)["next_test"] is None
    p.update(budget=10, selection="minimax", validation={})
    assert scouting.scout(p)["next_test"] is None
    p["resources"][1]["fields"].append("price")
    assert scouting.scout(p)["next_test"] == "cost"
    p["predictions"]["price barrier"] = dict(p["predictions"]["shift work"])
    assert scouting.scout(p)["remaining_pairs"][0]["seek"] == []


def test_blind_dispatch_and_prior_check(tmp_path, monkeypatch, capsys):
    p = proposal()
    p["recommended"] = "hide me"
    f = tmp_path / "protocol/choice.json"
    f.parent.mkdir()
    f.write_text(json.dumps(p))
    monkeypatch.setattr(cli, "_resolve_study", lambda name: (tmp_path, {}))
    monkeypatch.setattr(sys, "argv", ["epistat", "selection", "test", "--blind-request", "protocol/choice.json"])
    cli.main()
    blind = json.loads(capsys.readouterr().out)
    assert blind["input_sha256"] == core.digest(f)
    assert not {"recommended", "predictions", "resources", "next_test"} & blind.keys()
    assert all(set(a) == {"source", "location"} for a in blind["references"])
    p.update(follow_up_of="abc", prior_samples=["earlier"])
    f.write_text(json.dumps(p))
    monkeypatch.setattr(discovery, "drive", lambda study: dict(plan_sha256="wrong"))
    with pytest.raises(SystemExit):
        cli.main()
    assert "sealed outcome" in capsys.readouterr().err
    monkeypatch.setattr(discovery, "drive", lambda study: dict(plan_sha256="abc", original_order_intact=True,
                        chronology="method_or_run_changed", follow_up=dict(reentry={}, pending_reviews=["audit"])))
    with pytest.raises(SystemExit):
        cli.main()
    assert "sealed outcome" in capsys.readouterr().err
    monkeypatch.setattr(discovery, "drive", lambda study: dict(plan_sha256="abc", original_order_intact=True,
                        chronology="recorded", follow_up=dict(reentry={"cohorts": ["prior"]}, pending_reviews=["audit"])))
    sys.argv[-2] = "--scout"
    cli.main()
    assert json.loads(capsys.readouterr().out)["prior_review"] == ["audit"]
    sys.argv[-1] = "protocol/../choice.json"
    with pytest.raises(SystemExit):
        cli.main()


def test_failure_preserves_conflicts_and_budget():
    p = proposal()
    report = dict(status="unmodelled_result", remaining=[], budget_left=0,
                  observations={k: dict(review="checked", signal={"consistent": True}) for k in p["candidates"]})
    p["estimand_needs"] = ["policy", "outcome"]
    case = discovery._follow_up(p, report)["reentry"]
    assert case["comparisons"][0]["measurements"]["cost"] == ["income", "outcome", "policy", "price"]
    assert case["required_fields"]["timing"] == ["outcome", "policy", "shift"]
    assert case["conflict_checks"] == {"price barrier": ["timing"], "shift work": ["cost"]}
    assert not case["automatic_rerun"] and case["budget_left"] == 0
    report.update(chronology="method_or_run_changed", original_order_intact=True)
    assert "reentry" not in discovery._follow_up(p, report)
    report["blocked_case"] = "cost"
    assert "reentry" not in discovery._follow_up(p, report)


def receipt():
    return dict(channel="kns", query="可及性", date="2020-02-01", status="retrieved", gap="",
                records=[dict(title="服务可及性", url="https://kns.cnki.net/example", year=2019,
                              kind="journal", doi="10.1234/fixture"),
                         dict(title="同机制另一种术语", url="https://kns.cnki.net/thesis", year=2019, kind="thesis")])


def test_multi_source_collisions_keep_originals(tmp_path, monkeypatch):
    doc = radar._make_record(source="openalex", lane="peer_reviewed", title="Service uptake", abstract="",
                             doi="10.1234/FIXTURE", year=2019, published_date="", updated_date="", url="https://example.org/test")
    monkeypatch.setattr(radar, "_load_verified_scan", lambda folder: ([doc], {"scan_dir": str(folder)}))
    cnki = tmp_path / "receipt.json"
    cnki.write_text(json.dumps(receipt()))
    candidate = tmp_path / "c.json"
    candidate.write_text(json.dumps([dict(title="可及性")]))
    result = radar.check_overlap(candidate, [tmp_path], tmp_path / "out", cnki_path=cnki)
    assert not result["novelty_verified"] and result["corpus_size"] == 2
    assert result["domestic_search"]["sha256"] == core.digest(cnki)
    matches = result["candidate_reports"][0]["top_domestic_matches"]
    assert len(matches) == 2 and matches[0]["lexical_cosine"] > 0
    assert set(matches[0]["sources"]) == {"cnki", "openalex"}
    assert matches[1]["lane"] == "domestic_lead" and matches[1]["domestic_leads"][0]["kind"] == "thesis"


@pytest.mark.parametrize("bad", ["blocked", "portal", "spoof", "session", "fulltext", "wrong_type", "no_hits"])
def test_bad_imports(tmp_path, bad):
    r = receipt()
    if bad in ("blocked", "no_hits"):
        r.update(status=bad, gap="unknown")
    elif bad == "portal":
        r.update(channel="journal_portal")
    elif bad == "spoof":
        r["records"][0]["url"] = "https://kns.cnki.net@invalid.org/path"
    elif bad == "session":
        r["records"][0]["url"] += "?access_token=example"
    elif bad == "fulltext":
        r["records"][0]["fulltext_read"] = True
    else:
        r["records"][0]["year"] = True
    file = tmp_path / "cnki.json"
    file.write_text(json.dumps(r))
    with pytest.raises(ValueError):
        radar._cnki_leads(file)


@pytest.mark.parametrize("url", ["https://test.cbpt.cnki.net/paper", "https://kns.cnki.net/test?ticket=example",
                                 "https://kns.cnki.net/test;jsessionid=example"])
def test_cnki_channel_not_interchangeable(tmp_path, url):
    r = receipt()
    r["records"][1]["url"] = url
    file = tmp_path / "entry.json"
    file.write_text(json.dumps(r))
    with pytest.raises(ValueError):
        radar._cnki_leads(file)


def test_incomplete_search(tmp_path):
    path = tmp_path / "blocked.json"
    path.write_text(json.dumps(dict(receipt(), status="blocked", gap="no access", records=[])))
    assert radar._cnki_leads(path)[1]["status"] == "blocked"
    plan = radar.build_query_plan(output=tmp_path / "plan", query="timing effects")
    assert plan["domestic_search"]["translation_required"]
    assert radar._domestic_plan("timing", None, "时间冲突")["translation_required"]
    plan = radar.build_query_plan(output=tmp_path / "cn", query="timing", zh_query="上班时间", zh_method="时间冲突")
    assert len(plan["domestic_search"]["queries"]) == 2


def test_software_indexed_as_data_remains_only_a_lead():
    raw = dict(message={"total-results": 1, "items": [
        dict(type="dataset", DOI="10.1234/cran.package.fixture", title=["demo"], URL="https://example.org/item")]})
    leads, _, _ = radar._dataset_page(json.dumps(raw).encode(), "crossref")
    assert leads[0]["eligibility"] == "UNVERIFIED"
    assert leads[0]["check"] == "distinguish_software_from_data"


def test_dataset_provider_loss_and_hash(tmp_path):
    class Client:
        def get(self, url, params, **kw):
            assert params["filter"] == "type:dataset"
            if "crossref" in url:
                raise requests.Timeout("offline")
            res = requests.Response()
            res.status_code = 200
            res.url = url
            res._content = json.dumps(dict(meta=dict(count=4), results=[
                dict(type="dataset", id="https://example.org/id", title="a", primary_location={"license": "hint"}),
                dict(type="article")])).encode()
            return res

    output = tmp_path / "search"
    result = radar.search_datasets("public", output, transport=Client())
    assert result["status"] == "partial" and result["sources"]["crossref"]["status"] == "failed"
    assert result["records"][0]["eligibility"] == "UNVERIFIED" and result["sources"]["openalex"]["skipped"] == 1
    for row in core.json_read(output / "manifest.json")["artifacts"]:
        assert core.digest(output / row["path"]) == row["sha256"]
    with pytest.raises(FileExistsError):
        radar.search_datasets("public", output, transport=Client())


@pytest.mark.parametrize("statement,allowed", [
    ("stopifnot(all(dat$measure[dat$flag == 7] >= 1))", True),
    ("stopifnot(all(dat$measure[dat$flag == 7] <-1))", False),
    ("stopifnot(all(dat$measure[dat$flag == 7] >= 1))\ndat <- subset(dat, flag==7)", False),
    ("dat <- dat[dat$flag == 7,]\nstopifnot(all(dat$measure[dat$flag == 7] >= 1))", False),
    ("stopifnot({dat <- dat[dat$flag == 7,]; TRUE})", False),
])
def test_survey_guard(statement, allowed):
    report = r_sandbox.audit_r_code_static(statement + "\nd <- svydesign(id=~psu, weights=~w, data=dat)",
                                          design_family="survey_subpopulation")
    hits = [r["rule_id"] for r in report["statistical_antipatterns"]]
    assert ("EPI_PREFILTER_SURVEY" not in hits) is allowed


@pytest.mark.parametrize("test", ["v > 0", "v != 2", "v %in% c(1,2)", "is.finite(v)", "v == 1"])
def test_row_filter_independent_of_intervening_assertion(test):
    assertion = "stopifnot(all(z$y[z$x == 1] >= 0)) # valid"
    design = "d <- survey::svydesign(ids=~psu, weights=~w, data=z)"
    def check(code):
        return r_sandbox.audit_r_code_static(code, design_family="survey_subpopulation")["passed"]
    assert check(assertion + "\n" + design)
    for gap in ("", "#" + "x"*280 + "\n"):
        assert not check(f"z <- z[{test.replace('v', 'z$v')}, ]\n{gap}{assertion}\n{design}")


@pytest.mark.parametrize("before,frame,ok", [
    ("q <- M[1, 1]", "df", True),
    ("df <- df[order(df$id),]", "df", True),
    ("df <- df[, c(1, 2)]", "df", True),
    ("df <- df |> dplyr::filter(x > 2)", "df", False),
    ("df <- df %>% filter(x > 2)", "df", False),
    ("", "df[df$x > 2,]", False),
    ("", "filter(df, x > 2)", False),
    ("", "df |> dplyr::filter(x > 2)", False),
    ("", "df[order(df$id),]", True),
    ("", "df", True),
])
@pytest.mark.parametrize("assertion", ["", "stopifnot(all(df$w[df$x == 9] > 0))"])
def test_prefilter_tracks_input_frame(before, frame, ok, assertion):
    code = f"{before}\n{assertion}\nd <- survey::svydesign(ids=~I(psu), strata=~s, weights=~w, data={frame})"
    assert r_sandbox.audit_r_code_static(code, design_family="survey_subpopulation")["passed"] is ok


def test_wrong_rejection_does_not_improve_by_abstaining():
    rows = research_eval.cases()
    key = next(k for k in rows if rows[k][1] == "accept")
    replies = {a: dict(arm=a, model="fixture", settings="fixed", run_kind="fixture", cost_usd=0,
                       catalog_sha256=core.digest(research_eval.CATALOG), elapsed_seconds=1, answers=[])
               for a in research_eval.ARMS}
    a, b = research_eval.ARMS[:2]
    replies[a]["answers"].append(dict(id=key, decision="revise", reason="fixture"))
    result = research_eval.score(replies)
    assert result["conditions"][a]["false_reject_ids"] == [key]
    assert result["paired"][b]["reject_to_missing"] == [key]
    assert not result["paired"][b]["resolved_false_rejects"]


def test_task_facts_and_combined_route(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(core.ROOT / "scripts"))
    import research_skills
    import research_skill_advisor
    assert research_skill_advisor.recommend(core.ROOT, "idea", international_only=True)["suggestions"] == []
    with pytest.raises(ValueError):
        research_skill_advisor.recommend(core.ROOT, "idea", ["chinese_literature"], international_only=True)
    project = Path(tmp_path)
    (project / "studies/example").mkdir(parents=True)
    (project / "config").mkdir()
    conf = "config/research_skill_advisor.json"
    (project / conf).write_bytes((core.ROOT / conf).read_bytes())
    phase = dict(title="fixture", goal="test", deliverables=[], checks=[], sources=[],
                 optional_sources={"citation-api-audit": []})
    manifest = dict(stages={"idea": phase, "literature": phase}, sources=[], project_policy=[])
    (project / "config/research_skills.json").write_text(json.dumps(manifest))
    for stage in ("idea", "literature"):
        path = research_skills.route(project, manifest, stage, "example",
                                     include=["citation-api-audit"] if stage == "literature" else [])
        payload = core.json_read(path.with_suffix(".json"))
        facts = payload["skill_advisor"]["facts"]
        assert facts.count("chinese_literature") == 1
        assert ("citation_verification" in facts) == (stage == "literature")
        assert payload["scientific_review_status"] == "UNVERIFIED"

