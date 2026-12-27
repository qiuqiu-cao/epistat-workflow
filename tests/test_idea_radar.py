"""Offline tests for epistat.idea_radar (10-source radar, snowballing, query planner, calibrated overlap)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest
import requests

from epistat import core, embeddings, idea_radar


class _FakeResponse:
    def __init__(self, url: str, status_code: int = 200, payload=None, content_type: str = "application/json"):
        self.url = url
        self.status_code = status_code
        self.headers = {"Content-Type": content_type}
        if isinstance(payload, bytes):
            self.content = payload
        elif isinstance(payload, str):
            self.content = payload.encode("utf-8")
        else:
            self.content = json.dumps(payload).encode("utf-8")

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class _FakeTransport:
    def __init__(self, routes: dict[str, object]):
        self.routes = routes
        self.calls: list[tuple[str, str, dict]] = []

    def _dispatch(self, method: str, url: str, data: dict):
        self.calls.append((method, url, dict(data or {})))
        for prefix, handler in self.routes.items():
            if url.startswith(prefix):
                if isinstance(handler, Exception):
                    raise handler
                return handler(url, data or {}) if callable(handler) else handler
        return _FakeResponse(url, status_code=404, payload={"error": "not mocked"})

    def get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        return self._dispatch("GET", url, params or {})

    def post(self, url, json=None, headers=None, timeout=None, allow_redirects=True):
        return self._dispatch("POST", url, json or {})

    def close(self):
        pass


def _pubmed_xml():
    return """<PubmedArticleSet>
      <PubmedArticle>
        <MedlineCitation>
          <PMID>42095565</PMID>
          <Article>
            <ArticleTitle>Survey-weighted neural network diabetes screening in NHANES</ArticleTitle>
            <Journal><Title>Statistical Methods in Medical Research</Title>
              <JournalIssue><PubDate><Year>2026</Year><Month>Apr</Month><Day>12</Day></PubDate></JournalIssue>
            </Journal>
            <AuthorList><Author><LastName>Doe</LastName><ForeName>Jane</ForeName></Author></AuthorList>
            <Abstract><AbstractText>Complex survey weighted neural network prediction for diabetes screening.</AbstractText></Abstract>
            <PublicationTypeList><PublicationType>Journal Article</PublicationType></PublicationTypeList>
          </Article>
        </MedlineCitation>
        <PubmedData><ArticleIdList><ArticleId IdType="doi">10.1177/09622802261442893</ArticleId></ArticleIdList></PubmedData>
      </PubmedArticle>
    </PubmedArticleSet>"""


def _arxiv_atom():
    return """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom"
          xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"
          xmlns:arxiv="http://arxiv.org/schemas/atom">
      <opensearch:totalResults>1</opensearch:totalResults>
      <entry>
        <id>http://arxiv.org/abs/2605.01234v1</id>
        <published>2026-05-10T10:00:00Z</published>
        <updated>2026-09-01T10:00:00Z</updated>
        <title>Design-weighted calibration for non-nested multi-component survey nonresponse</title>
        <summary>We derive design-consistent raking calibration under non-nested component nonresponse with finite design degrees of freedom.</summary>
        <category term="stat.ME"/>
      </entry>
    </feed>"""


def _mock_routes(*, fail_europe_pmc: bool = False, arxiv_error: bool = False):
    return {
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi": lambda u, p: _FakeResponse(
            u, payload={"esearchresult": {"count": "1", "idlist": ["42095565"]}}
        ),
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi": lambda u, p: _FakeResponse(
            u, payload=_pubmed_xml(), content_type="application/xml"
        ),
        "https://api.openalex.org/works/https://doi.org/10.1016/j.ajcnut.2023.05.016": lambda u, p: _FakeResponse(
            u,
            payload={
                "id": "https://openalex.org/W4376105135",
                "doi": "https://doi.org/10.1016/j.ajcnut.2023.05.016",
                "title": "Anchor dietary calibration paper",
                "publication_year": 2023,
                "publication_date": "2023-05-16",
                "type": "article",
                "cited_by_count": 34,
                "primary_location": {"source": {"display_name": "AJCN", "type": "journal"}},
                "related_works": ["https://openalex.org/W999"],
            },
        ),
        "https://api.openalex.org/works": lambda u, p: _FakeResponse(
            u,
            payload={
                "meta": {"count": 3},
                "results": [
                    {
                        "id": "https://openalex.org/W1",
                        "doi": "https://doi.org/10.1177/09622802261442893",
                        "title": "Survey-weighted neural network diabetes screening in NHANES",
                        "publication_year": 2026,
                        "publication_date": "2026-04-12",
                        "updated_date": "2026-11-20",
                        "type": "article",
                        "cited_by_count": 7,
                        "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/42095565"},
                        "primary_location": {"source": {"display_name": "SMMR", "type": "journal"}},
                        "abstract_inverted_index": {"Complex": [0], "survey": [1], "neural": [2], "screening": [3]},
                    },
                    {
                        # Old 2016 PMC paper whose OpenAlex updated_date is 2026: MUST NOT be marked RECENT or PREPRINT!
                        "id": "https://openalex.org/W_OLD",
                        "doi": "https://doi.org/10.1111/biom.12413",
                        "title": "Older 2016 survey weighting paper hosted in PMC",
                        "publication_year": 2016,
                        "publication_date": "2016-03-01",
                        "updated_date": "2026-11-20",
                        "type": "article",
                        "cited_by_count": 40,
                        "ids": {},
                        "primary_location": {"source": {"display_name": "PubMed Central", "type": "repository"}},
                    },
                    {
                        "id": "https://openalex.org/W2",
                        "doi": "https://doi.org/10.1101/2026.08.01.26311111",
                        "title": "Calibration of oscillometric vs auscultatory blood pressure thresholds in adolescents",
                        "publication_year": 2026,
                        "publication_date": "2026-08-01",
                        "type": "preprint",
                        "cited_by_count": 0,
                        "ids": {},
                        "primary_location": {"source": {"display_name": "medRxiv", "type": "repository"}},
                        "abstract_inverted_index": {"Oscillometric": [0], "calibration": [1], "pediatric": [2], "thresholds": [3]},
                    },
                ],
            },
        ),
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search": (
            requests.ReadTimeout("simulated EBI timeout")
            if fail_europe_pmc
            else (lambda u, p: _FakeResponse(
                u,
                payload={
                    "hitCount": 1,
                    "resultList": {
                        "result": [
                            {
                                "id": "PPR999",
                                "source": "PPR",
                                "title": "Europe PMC preprint with null bookOrReportDetails",
                                "pubYear": "2026",
                                "bookOrReportDetails": None,
                            }
                        ]
                    },
                },
            ))
        ),
        "https://export.arxiv.org/api/query": lambda u, p: _FakeResponse(
            u,
            payload=(
                """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/api/errors#bad</id><title>Error</title><summary>bad query</summary></entry></feed>"""
                if arxiv_error
                else _arxiv_atom()
            ),
            content_type="application/atom+xml",
        ),
        "https://clinicaltrials.gov/api/v2/studies": lambda u, p: _FakeResponse(
            u,
            payload={
                "totalCount": 1,
                "studies": [
                    {
                        "protocolSection": {
                            "identificationModule": {
                                "nctId": "NCT06888888",
                                "briefTitle": "Prospective calibration of oscillometric blood pressure in youth",
                            },
                            "statusModule": {
                                "overallStatus": "RECRUITING",
                                "startDateStruct": {"date": "2026-02-01"},
                                "lastUpdatePostDateStruct": {"date": "2026-10-15"},
                            },
                            "descriptionModule": {"briefSummary": "Ongoing observational validation of blood pressure thresholds."},
                            "designModule": {"studyType": "OBSERVATIONAL"},
                        }
                    }
                ],
            },
        ),
        "https://api.osf.io/v2/registrations/": lambda u, p: _FakeResponse(
            u,
            payload={
                "links": {"meta": {"total": 1}},
                "data": [
                    {
                        "id": "abcde",
                        "attributes": {
                            "title": "Preregistered analysis of survey nonresponse sensitivity bounds",
                            "description": "Pre-registered sensitivity bounds for nonignorable missingness in national surveys.",
                            "date_registered": "2026-09-20T00:00:00",
                        },
                        "links": {"html": "https://osf.io/abcde/"},
                    }
                ],
            },
        ),
        "https://api.osf.io/v2/preprints/": lambda u, p: _FakeResponse(
            u, payload={"links": {"meta": {"total": 0}}, "data": []}
        ),
        "https://api.reporter.nih.gov/v2/projects/search": lambda u, p: _FakeResponse(
            u,
            payload={
                "meta": {"total": 1},
                "results": [
                    {
                        "project_num": "1R01HL199999-01",
                        "project_title": "Statistical methods for non-nested multi-component nonresponse in national surveys",
                        "abstract_text": "Developing finite-population raking and multiple imputation estimators.",
                        "fiscal_year": 2026,
                        "project_start_date": "2026-03-01T00:00:00",
                        "project_end_date": "2030-02-28T00:00:00",
                        "is_active": True,
                        "organization": {"org_name": "STATE UNIVERSITY"},
                        "project_detail_url": "https://reporter.nih.gov/project-details/999",
                    }
                ],
            },
        ),
        "https://api.github.com/search/repositories": lambda u, p: _FakeResponse(
            u,
            payload={
                "total_count": 1,
                "incomplete_results": False,
                "items": [
                    {
                        "full_name": "lab/survey-raking-mi",
                        "html_url": "https://github.com/lab/survey-raking-mi",
                        "description": "R package for non-nested raking calibration and survey multiple imputation",
                        "topics": ["survey", "raking", "multiple-imputation"],
                        "language": "R",
                        "stargazers_count": 14,
                        "archived": False,
                        "created_at": "2025-11-01T00:00:00Z",
                        "pushed_at": "2026-10-20T00:00:00Z",
                    }
                ],
            },
        ),
        "https://r-universe.dev/api/search": lambda u, p: _FakeResponse(
            u,
            payload={
                "total": 1,
                "results": [
                    {
                        "Package": "surveyMI",
                        "Title": "Design-consistent multiple imputation for complex surveys",
                        "Description": "Implements finite-PSU multiple imputation and raking calibration.",
                        "_user": "biostatlab",
                        "stars": 9,
                        "_usedby": 3,
                        "updated": "2026-09-12T00:00:00Z",
                    }
                ],
            },
        ),
    }


def _seed_local_project(tmp_path: Path) -> Path:
    proto = tmp_path / "studies/prior_study/protocol"
    proto.mkdir(parents=True)
    raw = tmp_path / "studies/prior_study/data/raw"
    raw.mkdir(parents=True)
    (raw / "secret_participants.csv").write_text("SEQN,SBP\nSECRET_PARTICIPANT_TOKEN_84729,180\n", encoding="utf-8")
    cycle = {
        "as_of": "2026-11-07",
        "candidates": [
            {
                "id": "C7",
                "title": "Bootstrap multiple imputation with finite PSU degrees of freedom",
                "population": "Complex survey population",
                "estimand": "Finite-population linear regression coefficient",
                "hypothesis": "Bootstrap MI plus finite df improves coverage",
                "mechanism": "Bootstrap multiple imputation recombination",
                "difference": "Previously audited and rejected",
                "decision": "reject",
                "decision_reason": "Prior innovation audit rejected generic Boot MI + finite df recombination.",
                "novelty_status": "UNKNOWN",
            }
        ],
    }
    (proto / "completed_cycle.json").write_text(json.dumps(cycle), encoding="utf-8")
    return tmp_path


def test_scan_landscape_all_10_sources_openalex_date_fix_and_crowding_matrix(tmp_path):
    project = _seed_local_project(tmp_path)
    out = tmp_path / "scan_out"
    transport = _FakeTransport(_mock_routes(fail_europe_pmc=True))
    summary = idea_radar.scan_landscape(
        "complex survey calibration blood pressure",
        out,
        sources=list(idea_radar.ALL_SOURCES), compare_studies=["prior_study"],
        as_of="2026-11-22",
        limit=10,
        project_root=project,
        transport=transport,
        min_interval=0.0,
    )
    assert summary["scientific_approval"] == "none"
    assert summary["failed_sources"] == ["europe_pmc"]
    assert summary["status"] == "partial"
    records = json.loads((out / "records.json").read_text(encoding="utf-8"))
    # OpenAlex 2016 PMC paper MUST NOT be marked RECENT or PREPRINT!
    old_rec = next(r for r in records if r["doi"] == "10.1111/biom.12413")
    assert old_rec["lane"] == "peer_reviewed"
    assert old_rec["is_recent_window"] is False
    assert old_rec["is_active_work"] is False
    # NIH RePORTER and R-universe populated registered_protocol and active_code lanes!
    assert any(r["nih_project_num"] == "1R01HL199999-01" for r in records)
    assert any(r["r_package"] == "surveyMI" for r in records)
    assert summary["counts_by_lane"]["registered_protocol"] >= 3
    assert summary["counts_by_lane"]["active_code"] >= 2
    assert "crowding_matrix" in summary
    assert "SECRET_PARTICIPANT_TOKEN_84729" not in (out / "records.json").read_text(encoding="utf-8")
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    for art in manifest["artifacts"]:
        assert hashlib.sha256((out / art["path"]).read_bytes()).hexdigest() == art["sha256"]


def test_europe_pmc_null_book_details_and_arxiv_error_entry_handled_cleanly(tmp_path):
    # Europe PMC explicit null bookOrReportDetails must NOT crash.
    out1 = tmp_path / "epmc_ok"
    s1 = idea_radar.scan_landscape(
        "survey", out1, sources=["europe_pmc"], as_of="2026-11-22",
        transport=_FakeTransport(_mock_routes(fail_europe_pmc=False)), min_interval=0.0,
    )
    assert s1["failed_sources"] == []
    assert s1["unique_records"] == 1

    # arXiv HTTP-200 error entry MUST fail the arxiv source cleanly instead of saving a bogus preprint!
    out2 = tmp_path / "arxiv_err"
    s2 = idea_radar.scan_landscape(
        "survey", out2, sources=["arxiv"], as_of="2026-11-22",
        transport=_FakeTransport(_mock_routes(arxiv_error=True)), min_interval=0.0,
    )
    assert s2["failed_sources"] == ["arxiv"]
    assert s2["unique_records"] == 0


def test_snowball_citations_fetches_forward_citations_and_plugs_into_overlap(tmp_path):
    out = tmp_path / "snow"
    s = idea_radar.snowball_citations(
        out,
        dois=["10.1016/j.ajcnut.2023.05.016"],
        as_of="2026-11-22",
        limit=10,
        transport=_FakeTransport(_mock_routes()),
        min_interval=0.0,
    )
    assert s["scientific_approval"] == "none"
    assert s["unique_records"] >= 3
    assert (out / "snowball_report.md").is_file()
    recs, meta = idea_radar._load_verified_scan(out)
    assert meta["kind"] == "idea_radar_snowball"
    assert len(recs) == s["unique_records"]


def test_query_plan_strips_english_and_chinese_domain_terms_and_rejects_non_dict_facets(tmp_path):
    facets = {
        "problem": "评估中国老年人NHANES糖尿病糖化血红蛋白缺失下筛查稳健性",
        "population_domain": "NHANES 2021-2023 US adults aged >=20",
        "estimand": "Design-weighted linear projection slope",
        "assumption_or_failure_mode": "Non-nested component nonresponse",
        "method_mechanism": "Two-phase raking calibration with replicate variance",
        "evaluation_regime": "Finite-population stratified cluster simulation",
    }
    out = tmp_path / "qplan"
    plan = idea_radar.build_query_plan(output=out, facets=facets, strip_terms=["screening"], as_of="2026-11-22")
    angles = {a["query_angle"]: a for a in plan["angles"]}
    stripped = angles["method_domain_stripped"]["query"].lower()
    assert "nhanes" not in stripped and "糖尿病" not in stripped and "中国" not in stripped
    assert "raking" in stripped and "calibration" in stripped
    with pytest.raises(ValueError, match="object"):
        idea_radar.build_query_plan(output=tmp_path / "bad_plan", facets=["not", "a", "dict"])


def test_check_overlap_auto_excludes_self_dedups_multi_scans_and_fails_closed_on_missing_manifest(tmp_path):
    project = _seed_local_project(tmp_path)
    # Create a current study with a cycle file inside studies/my_new_study/protocol/
    my_proto = project / "studies/my_new_study/protocol"
    my_proto.mkdir(parents=True)
    (my_proto / "project_context.md").write_text("# My New Study\nRaking calibration\n", encoding="utf-8")

    scan1 = tmp_path / "scan1"
    scan2 = tmp_path / "scan2"
    for sd in (scan1, scan2):
        idea_radar.scan_landscape(
            "survey calibration", sd, sources=list(idea_radar.DEFAULT_SOURCES), as_of="2026-11-22",
            compare_studies=["prior_study", "my_new_study"],
            limit=10, project_root=project, transport=_FakeTransport(_mock_routes()), min_interval=0.0,
        )

    cand_file = my_proto / "initial_pool.json"
    cand_file.write_text(json.dumps({
        "candidates": [
            {
                "id": "C1",
                "title": "Non-nested raking calibration for CHARLS dietary survey nonresponse",
                "facets": {
                    "problem": "Non-nested nonresponse bias",
                    "population_domain": "CHARLS older adults",
                    "estimand": "Design-consistent linear projection",
                    "assumption_or_failure_mode": "Non-nested component nonresponse with finite design degrees of freedom",
                    "method_mechanism": "Design-consistent raking calibration and survey multiple imputation",
                    "evaluation_regime": "Stratified cluster simulation",
                },
            },
            {
                "id": "C2",
                "title": "Bootstrap multiple imputation with finite PSU degrees of freedom",
                "facets": {
                    "problem": "Interval coverage under complex sampling",
                    "population_domain": "Complex survey population",
                    "estimand": "Finite-population linear regression coefficient",
                    "assumption_or_failure_mode": "Small PSU degrees of freedom",
                    "method_mechanism": "Bootstrap multiple imputation finite PSU recombination",
                    "evaluation_regime": "Monte Carlo simulation",
                },
            },
        ]
    }), encoding="utf-8")

    out = tmp_path / "overlap_multi"
    public = idea_radar.check_overlap(cand_file, [scan1, scan2], tmp_path / "public", project_root=project)
    assert public["compared_studies"] == [] and "prior_study" not in json.dumps(public)
    assert not any("internal_prior_rejection_alert" in x["triage_alerts"] for x in public["candidate_reports"])
    report = idea_radar.check_overlap(cand_file, [scan1, scan2], out, project_root=project,
                                     compare_studies=["prior_study", "my_new_study"])
    assert report["compared_studies"] == ["prior_study"]
    assert "my_new_study" in report["excluded_studies"]
    # Self study notes must NOT appear in matches!
    for cr in report["candidate_reports"]:
        assert all("[my_new_study]" not in m["title"] for m in cr["top_matches"])
    # Duplicate scan1 + scan2 must be deduplicated cleanly (no double-counting).
    recs_s1 = json.loads((scan1 / "records.json").read_text(encoding="utf-8"))
    expected_non_self = len([r for r in recs_s1 if r["venue_or_registry"] != "local study: my_new_study"])
    assert report["corpus_size"] == expected_non_self
    by_id = {c["candidate_id"]: c for c in report["candidate_reports"]}
    assert "active_work_scoop_alert" in by_id["C1"]["triage_alerts"]
    assert "method_transfer_collision_alert" in by_id["C1"]["triage_alerts"]
    assert "internal_prior_rejection_alert" in by_id["C2"]["triage_alerts"]

    # Deleting manifest.json MUST fail closed!
    (scan1 / "manifest.json").unlink()
    with pytest.raises(ValueError, match="missing manifest.json"):
        idea_radar.check_overlap(cand_file, [scan1], tmp_path / "no_man", project_root=project)


def test_semantic_calibration_avoids_false_positive_flood_and_keeps_private_out_of_cache(tmp_path, monkeypatch):
    project = _seed_local_project(tmp_path)
    scan_dir = tmp_path / "scan_sem"
    idea_radar.scan_landscape(
        "survey calibration", scan_dir, sources=["github"], as_of="2026-11-22",
        limit=5, project_root=project, transport=_FakeTransport(_mock_routes()), min_interval=0.0,
    )
    cand_file = tmp_path / "cands.json"
    cand_file.write_text(json.dumps([
        {"id": "C1", "title": "Malaria bed net cluster randomized trial in Kenya", "mechanism": "insecticide treated bed nets"},
    ]), encoding="utf-8")

    seen_flags = []
    seen_kinds = []

    def fake_chunk(root, texts, kind="passage"):
        return [[{"text": t[:100]}] for t in texts]

    def fake_encode(root, texts, kind="passage", public_flags=None):
        seen_flags.extend(list(public_flags or []))
        seen_kinds.append(kind)
        # Simulate E5 anisotropy: raw cosine ~0.82 between unrelated EN texts!
        if kind == "query":
            v = np.array([0.82, math.sqrt(1 - 0.82**2), 0.0, 0.0], dtype=np.float32)
        else:
            v = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        arr = np.tile(v, (len(texts), 1))
        return arr, {"model_id": "test-e5", "revision": "deadbeef"}

    import math
    monkeypatch.setattr(embeddings, "chunk_texts", fake_chunk)
    monkeypatch.setattr(embeddings, "encode_vectors", fake_encode)
    report = idea_radar.check_overlap(
        cand_file, [scan_dir], tmp_path / "sem_cal_out",
        semantic=True, include_local_studies=False, project_root=project,
    )
    assert seen_flags and all(flag is False for flag in seen_flags)
    # Batched encoding runs exactly 1 query call + 1 passage call.
    assert seen_kinds == ["query", "passage"]
    # Raw cosine 0.82 <= EN floor 0.825 -> calibrated 0.0 -> MUST NOT trigger high_collision or active_work alerts!
    alerts = report["candidate_reports"][0]["triage_alerts"]
    assert alerts == ["low_retrieval_overlap_check_recall"]


def test_export_evidence_draft_maps_v2_lanes_accurately_and_never_fabricates_dates(tmp_path):
    project = _seed_local_project(tmp_path)
    scan_dir = tmp_path / "scan_exp"
    idea_radar.scan_landscape(
        "survey calibration", scan_dir,
        sources=["pubmed", "osf", "europe_pmc", "nih_reporter", "r_universe", "local_studies"], compare_studies=["prior_study"],
        as_of="2026-11-22", limit=5, project_root=project,
        transport=_FakeTransport(_mock_routes(fail_europe_pmc=True)), min_interval=0.0,
    )
    out = tmp_path / "draft_out"
    public = idea_radar.export_evidence_draft([scan_dir], tmp_path / "public_only", project_root=project)
    assert not public["lane_coverage"]["internal_prior_studies"]["search_ids"]
    assert "prior_study" not in json.dumps(public)
    draft = idea_radar.export_evidence_draft([scan_dir], out, query_angle="active_work_scoop",
                                              compare_studies=["prior_study"], project_root=project)
    assert set(draft["lane_coverage"]) == set(idea_radar.LANE_COVERAGE_KEYS)
    # OSF must NEVER be counted under peer_reviewed; failed europe_pmc must NOT count in peer_reviewed/preprint!
    pr_sids = draft["lane_coverage"]["peer_reviewed"]["search_ids"]
    assert all("osf" not in s and "europe_pmc" not in s for s in pr_sids)
    # PubMed raw_path must bind efetch.xml (abstracts), not esearch.json!
    pm_search = next(s for s in draft["searches"] if s["database"] == "pubmed")
    assert pm_search["raw_path"].endswith("pubmed_efetch.xml")
    assert draft["lane_coverage"]["internal_prior_studies"]["search_ids"]
    assert draft["lane_coverage"]["registered_protocol"]["search_ids"]
    assert draft["lane_coverage"]["active_code"]["search_ids"]
    assert all(ev["supported_claim"] == "" and ev["reading_scope"] == "metadata_only" for ev in draft["evidence"])


def test_cli_radar_help_exits_zero():
    proc = subprocess.run(
        [sys.executable, "-m", "epistat", "radar", "--help"],
        cwd=core.ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "quick" in proc.stdout and "snowball" in proc.stdout and "check-overlap" in proc.stdout


def test_nih_reporter_calendar_year_renewal_priority_active_flag_and_no_false_truncation(tmp_path):
    routes = {
        "https://api.reporter.nih.gov/v2/projects/search": lambda u, p: _FakeResponse(
            u,
            payload={
                "meta": {"total": 3},
                "results": [
                    {
                        # Expired Year-1 row listed FIRST, sharing core_project_num & project_start_date with active renewal!
                        "core_project_num": "R01HL100001",
                        "project_num": "1R01HL100001-01",
                        "project_title": "Oct 2026 FY2027 Grant Year 1",
                        "abstract_text": "Grant abstract",
                        "fiscal_year": 2023,
                        "project_start_date": "2026-10-01T00:00:00",
                        "project_end_date": "2030-09-30T00:00:00",
                        "is_active": False,
                    },
                    {
                        # Active Oct 2026 grant with FY 2027 -> MUST use calendar year 2026 (NOT 2027) and win renewal dedup!
                        "core_project_num": "R01HL100001",
                        "project_num": "5R01HL100001-04",
                        "project_title": "Oct 2026 FY2027 Grant Active Renewal",
                        "abstract_text": "Active renewal abstract",
                        "fiscal_year": 2027,
                        "project_start_date": "2026-10-01T00:00:00",
                        "award_notice_date": "2026-10-15T00:00:00",
                        "project_end_date": "2030-09-30T00:00:00",
                        "is_active": True,
                    },
                    {
                        # Recently ended expired grant -> MUST NOT be flagged is_active_work=True!
                        "core_project_num": "R01HL200002",
                        "project_num": "5R01HL200002-05",
                        "project_title": "Expired 2025 grant ended in 2026",
                        "abstract_text": "Ended grant abstract",
                        "fiscal_year": 2025,
                        "project_start_date": "2025-05-01T00:00:00",
                        "project_end_date": "2026-06-30T00:00:00",
                        "is_active": False,
                    },
                ],
            },
        )
    }
    out = tmp_path / "nih_fix"
    summary = idea_radar.scan_landscape(
        "survey", out, sources=["nih_reporter"], as_of="2026-11-22",
        transport=_FakeTransport(routes), min_interval=0.0,
    )
    # 3 fetched rows == total 3 -> NOT truncated even though dedup reduced to 2 unique grants!
    assert summary["source_reports"][0]["truncated"] is False
    assert summary["status"] == "complete"
    recs = {r["nih_project_num"]: r for r in json.loads((out / "records.json").read_text(encoding="utf-8"))}
    assert len(recs) == 2
    active = recs["R01HL100001"]
    assert active["year"] == 2026  # Calendar start year, NOT FY 2027!
    assert active["post_cutoff"] is False
    assert active["updated_post_cutoff"] is False  # Never uses future project_end_date as updated_date!
    assert active["is_active_work"] is True
    assert "Active Renewal" in active["title"]
    expired = recs["R01HL200002"]
    assert expired["is_active_work"] is False


def test_github_retrospective_as_of_prevents_future_year_and_lookback_contamination(tmp_path):
    routes = {
        "https://api.github.com/search/repositories": lambda u, p: _FakeResponse(
            u,
            payload={
                "total_count": 1,
                "incomplete_results": False,
                "items": [
                    {
                        "full_name": "lab/retro-repo",
                        "html_url": "https://github.com/lab/retro-repo",
                        "description": "Created 2023, pushed 2026",
                        "language": "R",
                        "stargazers_count": 5,
                        "archived": False,
                        "created_at": "2023-01-10T00:00:00Z",
                        "pushed_at": "2026-10-01T00:00:00Z",
                    }
                ],
            },
        )
    }
    out = tmp_path / "gh_retro"
    idea_radar.scan_landscape(
        "survey", out, sources=["github"], as_of="2025-12-31",
        transport=_FakeTransport(routes), min_interval=0.0,
    )
    rec = json.loads((out / "records.json").read_text(encoding="utf-8"))[0]
    assert rec["year"] == 2023  # Matches created_at, NOT pushed_at 2026!
    assert rec["post_cutoff"] is False
    assert rec["updated_post_cutoff"] is True
    assert rec["is_recent_window"] is False
    assert rec["is_active_work"] is False


def test_snowball_multi_anchor_isolation_cutoff_filter_url_encoding_and_timeout_guard(tmp_path):
    seen_calls = []

    def works_handler(url, params):
        seen_calls.append((url, dict(params)))
        if "works/W100" in url:
            return _FakeResponse(
                url,
                payload={
                    "id": "https://openalex.org/W100/",
                    "title": "Anchor 1",
                    "publication_year": 2023,
                    "publication_date": "2023-05-01",
                    "type": "article",
                    "related_works": ["https://openalex.org/W200/"],
                },
            )
        if "works/W_BAD" in url:
            return _FakeResponse(url, status_code=404, payload={"error": "not found"})
        if "cites:W100" in params.get("filter", ""):
            assert "to_publication_date:2026-11-22" in params["filter"]
            return _FakeResponse(
                url,
                payload={
                    "meta": {"count": 1},
                    "results": [
                        {
                            "id": "https://openalex.org/W101",
                            "doi": "https://doi.org/10.1000/citer1",
                            "title": "Forward Citing Paper",
                            "publication_year": 2026,
                            "publication_date": "2026-06-01",
                            "type": "article",
                        }
                    ],
                },
            )
        if params.get("filter") == "openalex:W200":
            return _FakeResponse(url, payload={"results": []})
        return _FakeResponse(url, status_code=404, payload={"error": "unexpected"})

    transport = _FakeTransport({"https://api.openalex.org/works": works_handler})
    out = tmp_path / "snow_multi"
    idea_radar.snowball_citations(
        out,
        work_ids=["https://openalex.org/W100/", "W_BAD"],
        as_of="2026-11-22",
        limit=10,
        transport=transport,
        min_interval=0.0,
    )
    draft = idea_radar.export_evidence_draft([out], tmp_path / "snow_draft")
    s1, s2 = draft["searches"]
    assert s1["database"] == "openalex_snowball"
    assert s1["status"] == "complete"
    assert len(s1["result_evidence_ids"]) >= 1
    assert s2["database"] == "openalex_snowball"
    assert s2["status"] == "failed"
    assert s2["result_evidence_ids"] == []  # Failed anchor NEVER inherits Anchor 1's evidence!

    with pytest.raises(ValueError, match="timeout"):
        idea_radar.snowball_citations(tmp_path / "snow_nan", work_ids=["W100"], timeout=float("nan"))


def test_osf_partial_endpoint_failure_only_credits_succeeded_lane(tmp_path):
    routes = {
        "https://api.osf.io/v2/registrations/": requests.ReadTimeout("reg endpoint timeout"),
        "https://api.osf.io/v2/preprints/": lambda u, p: _FakeResponse(
            u,
            payload={
                "links": {"meta": {"total": 1}},
                "data": [
                    {
                        "id": "ppr01",
                        "attributes": {"title": "OSF Preprint Only", "description": "Desc", "date_published": "2026-08-01"},
                        "links": {"html": "https://osf.io/ppr01/"},
                    }
                ],
            },
        ),
    }
    scan_out = tmp_path / "osf_partial"
    summary = idea_radar.scan_landscape(
        "survey", scan_out, sources=["osf"], as_of="2026-11-22",
        transport=_FakeTransport(routes), min_interval=0.0,
    )
    assert summary["source_reports"][0]["covered_lanes"] == ["preprint"]
    draft = idea_radar.export_evidence_draft([scan_out], tmp_path / "osf_draft")
    assert draft["lane_coverage"]["preprint"]["search_ids"]
    assert draft["lane_coverage"]["registered_protocol"]["search_ids"] == []
    assert "did not cover registered_protocol" in draft["lane_coverage"]["registered_protocol"]["gap_reason"]


def test_dedup_corpus_across_scans_merges_osf_cross_id_keeps_longer_abstract_and_preserves_empty_titles():
    items = [
        {"record_id": "R1", "pmid": "12345", "doi": "", "title": "Complex Survey MI Calibration Methods", "abstract": "Short", "sources": ["pubmed"], "lanes": ["peer_reviewed"], "lane": "peer_reviewed"},
        {"record_id": "R2", "pmid": "12345", "doi": "10.1000/abc", "title": "Complex Survey MI Calibration Methods", "abstract": "Much longer detailed abstract text", "sources": ["openalex"], "lanes": ["peer_reviewed"], "lane": "peer_reviewed"},
        {"record_id": "R3", "osf_id": "xyz99", "title": "OSF Reg A", "abstract": "A", "sources": ["osf"], "lanes": ["registered_protocol"], "lane": "registered_protocol"},
        {"record_id": "R4", "osf_id": "xyz99", "title": "OSF Reg A", "abstract": "Longer OSF description", "sources": ["osf"], "lanes": ["registered_protocol"], "lane": "registered_protocol"},
        {"record_id": "R5", "title": "", "abstract": "Distinct empty-title record 1", "sources": ["github"], "lanes": ["active_code"], "lane": "active_code"},
        {"record_id": "R6", "title": "", "abstract": "Distinct empty-title record 2", "sources": ["github"], "lanes": ["active_code"], "lane": "active_code"},
    ]
    deduped = idea_radar._dedup_corpus_across_scans(items)
    assert len(deduped) == 4  # R1+R2 merged, R3+R4 merged, R5 & R6 NOT falsely collapsed!
    pm = next(r for r in deduped if r.get("pmid") == "12345")
    assert pm["doi"] == "10.1000/abc"
    assert pm["abstract"] == "Much longer detailed abstract text"
    osf = next(r for r in deduped if r.get("osf_id") == "xyz99")
    assert osf["abstract"] == "Longer OSF description"


def test_e5_calibration_bands_and_chinese_stripped_domain_terms(tmp_path):
    # Cross-script ZH->EN true translations (~0.8405-0.8475) must calibrate >= 0.60, unrelated (0.78) -> 0.0!
    fl_zh_en, ce_zh_en = idea_radar._e5_calibration_band("复杂抽样非嵌套无应答下的设计一致耙平校准方法", "Design-weighted calibration for survey nonresponse")
    assert idea_radar._calibrate_e5_cosine(0.78, floor=fl_zh_en, ceiling=ce_zh_en) == 0.0
    assert idea_radar._calibrate_e5_cosine(0.8405, floor=fl_zh_en, ceiling=ce_zh_en) >= 0.60
    assert idea_radar._calibrate_e5_cosine(0.8475, floor=fl_zh_en, ceiling=ce_zh_en) >= 0.65

    # EN->EN synonym (~0.8963) must calibrate >= 0.60, unrelated (0.82) -> 0.0!
    fl_en, ce_en = idea_radar._e5_calibration_band("Entropy balancing survey weights", "Design-weighted raking calibration")
    assert idea_radar._calibrate_e5_cosine(0.82, floor=fl_en, ceiling=ce_en) == 0.0
    assert idea_radar._calibrate_e5_cosine(0.8963, floor=fl_en, ceiling=ce_en) >= 0.60

    # EN-EN passage:passage near-dup (~0.9163) must calibrate >= 0.62!
    fl_pp, ce_pp = idea_radar._e5_calibration_band("Survey calibration method A", "Survey raking method B", symmetric=True)
    assert idea_radar._calibrate_e5_cosine(0.85, floor=fl_pp, ceiling=ce_pp) == 0.0
    assert idea_radar._calibrate_e5_cosine(0.9163, floor=fl_pp, ceiling=ce_pp) >= 0.62

    # Query plan stripped_domain_terms must list full 3+ char Chinese terms, not just bigrams!
    plan = idea_radar.build_query_plan(
        output=tmp_path / "zh_strip",
        query="中国老年人糖尿病糖化血红蛋白复杂抽样多重插补校准方法",
        as_of="2026-11-22",
    )
    a2 = next(a for a in plan["angles"] if a["query_angle"] == "method_domain_stripped")
    for expected_term in ("中国", "老年人", "糖尿病", "糖化血红蛋白"):
        assert expected_term in a2["stripped_domain_terms"]


def test_pubmed_phrasesnotfound_preserves_hits_while_fieldsnotfound_fails(tmp_path):
    # Real NCBI ESearch returns phrasesnotfound alongside valid hits (OR clauses / unindexed terms).
    routes_ok = {
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi": lambda u, p: _FakeResponse(
            u,
            payload={
                "esearchresult": {
                    "count": "1",
                    "idlist": ["42095565"],
                    "errorlist": {"phrasesnotfound": ["wtdrd1xyz"], "fieldsnotfound": []},
                }
            },
        ),
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi": lambda u, p: _FakeResponse(
            u, payload=_pubmed_xml(), content_type="application/xml"
        ),
    }
    s_ok = idea_radar.scan_landscape(
        "survey OR wtdrd1xyz", tmp_path / "pm_phrase", sources=["pubmed"], as_of="2026-11-22",
        transport=_FakeTransport(routes_ok), min_interval=0.0,
    )
    assert s_ok["failed_sources"] == []
    assert s_ok["unique_records"] == 1
    assert any("phrasesnotfound" in g for g in s_ok["source_reports"][0]["gaps"])

    # True syntax error (fieldsnotfound) MUST still fail PubMed cleanly.
    routes_bad = {
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi": lambda u, p: _FakeResponse(
            u,
            payload={
                "esearchresult": {
                    "count": "0",
                    "idlist": [],
                    "errorlist": {"phrasesnotfound": [], "fieldsnotfound": ["BADTAG"]},
                }
            },
        ),
    }
    s_bad = idea_radar.scan_landscape(
        "survey[BADTAG]", tmp_path / "pm_field_err", sources=["pubmed"], as_of="2026-11-22",
        transport=_FakeTransport(routes_bad), min_interval=0.0,
    )
    assert s_bad["failed_sources"] == ["pubmed"]


def test_clinicaltrials_withdrawn_and_terminated_not_marked_active_work(tmp_path):
    routes = {
        "https://clinicaltrials.gov/api/v2/studies": lambda u, p: _FakeResponse(
            u,
            payload={
                "totalCount": 2,
                "studies": [
                    {
                        "protocolSection": {
                            "identificationModule": {"nctId": "NCT06000001", "briefTitle": "Withdrawn trial"},
                            "statusModule": {
                                "overallStatus": "WITHDRAWN",
                                "startDateStruct": {"date": "2026-01-15"},
                                "lastUpdatePostDateStruct": {"date": "2026-06-01"},
                            },
                            "descriptionModule": {"briefSummary": "Withdrawn study."},
                            "designModule": {"studyType": "OBSERVATIONAL"},
                        }
                    },
                    {
                        "protocolSection": {
                            "identificationModule": {"nctId": "NCT06000002", "briefTitle": "Recruiting trial"},
                            "statusModule": {
                                "overallStatus": "RECRUITING",
                                "startDateStruct": {"date": "2026-02-01"},
                                "lastUpdatePostDateStruct": {"date": "2026-09-01"},
                            },
                            "descriptionModule": {"briefSummary": "Active recruiting study."},
                            "designModule": {"studyType": "OBSERVATIONAL"},
                        }
                    },
                ],
            },
        )
    }
    out = tmp_path / "ct_active"
    idea_radar.scan_landscape(
        "survey", out, sources=["clinicaltrials"], as_of="2026-11-22",
        transport=_FakeTransport(routes), min_interval=0.0,
    )
    by_nct = {r["nct_id"]: r for r in json.loads((out / "records.json").read_text(encoding="utf-8"))}
    assert by_nct["NCT06000001"]["is_active_work"] is False
    assert by_nct["NCT06000002"]["is_active_work"] is True


def test_undated_long_titles_dedup_zero_cites_not_truncated_and_post_cutoff_deduped(tmp_path):
    # 1. Undated identical long titles without IDs MUST deduplicate cleanly.
    undated = [
        {"record_id": "R1", "title": "Non-nested multi-component survey calibration methodology", "year": None, "sources": ["github"], "lanes": ["active_code"], "lane": "active_code"},
        {"record_id": "R2", "title": "Non-nested multi-component survey calibration methodology", "year": None, "sources": ["r_universe"], "lanes": ["active_code"], "lane": "active_code"},
    ]
    assert len(idea_radar._dedup_corpus_across_scans(undated)) == 1

    # 2. Snowball with 0 citations and limit=100 (>50) MUST NOT mark truncated/partial!
    def zero_cites_handler(url, params):
        if "works/W500" in url:
            return _FakeResponse(url, payload={"id": "https://openalex.org/W500", "title": "Brand New Anchor", "publication_year": 2026, "publication_date": "2026-10-01", "type": "article", "related_works": []})
        return _FakeResponse(url, payload={"meta": {"count": 0}, "results": []})

    snow_zero = tmp_path / "snow_zero"
    s0 = idea_radar.snowball_citations(
        snow_zero, work_ids=["W500"], as_of="2026-11-22", limit=100,
        transport=_FakeTransport({"https://api.openalex.org/works": zero_cites_handler}), min_interval=0.0,
    )
    assert s0["source_reports"][0]["truncated"] is False
    assert s0["status"] == "complete"

    # 3. Post-cutoff record shared by pubmed + openalex appears ONCE in excluded_post_cutoff!
    scan_dir = tmp_path / "post_cut"
    idea_radar.scan_landscape(
        "survey", scan_dir, sources=["pubmed", "openalex"], as_of="2025-12-31",
        transport=_FakeTransport(_mock_routes()), min_interval=0.0,
    )
    draft = idea_radar.export_evidence_draft([scan_dir], tmp_path / "post_draft")
    titles = [x["title"] for x in draft["excluded_post_cutoff"]]
    assert titles.count("Survey-weighted neural network diabetes screening in NHANES") == 1


def test_quick_check_strips_domain_terms_warns_on_cjk_only_and_supports_ephemeral_or_persisted(tmp_path):
    project = _seed_local_project(tmp_path)
    # 1. Ephemeral quick check (output=None): strips NHANES/diabetes, runs scan + optional anchor snowball cleanly.
    digest = idea_radar.quick_check(
        "NHANES diabetes non-nested raking calibration survey",
        dois=["10.1016/j.ajcnut.2023.05.016"],
        as_of="2026-11-22",
        limit=5,
        project_root=project,
        transport=_FakeTransport(_mock_routes()),
        min_interval=0.0,
    )
    assert digest["output"] is None
    assert digest["scientific_approval"] == "none"
    assert digest["novelty_verified"] is False
    assert "nhanes" not in digest["effective_query"].lower()
    assert "diabetes" not in digest["effective_query"].lower()
    assert "raking" in digest["effective_query"].lower()
    assert digest["cjk_warning"] is None
    assert digest["active_work_records"] >= 3
    assert "# Quick Anti-Scoop & Prior-Art Digest" in digest["markdown"]
    assert digest["snowball_anchors"]

    # 2. Pure Chinese query triggers explicit language-mismatch warning (never silently misleads as white space).
    zh_digest = idea_radar.quick_check(
        "糖尿病复杂抽样多重插补校准加权",
        as_of="2026-11-22",
        limit=3,
        sources=["local_studies"], compare_studies=["prior_study"],
        project_root=project,
        transport=_FakeTransport(_mock_routes()),
        min_interval=0.0,
    )
    assert zh_digest["cjk_warning"] is not None
    assert "Language Note" in zh_digest["markdown"]

    # 3. Mixed CJK + >=2 ASCII tokens strips CJK from external English query while keeping local matching.
    mixed = idea_radar.quick_check(
        "复杂抽样 非嵌套 UKB raking calibration",
        strip_terms=["MyCohort队列"],
        as_of="2026-11-22",
        limit=3,
        sources=["pubmed", "local_studies"], compare_studies=["prior_study"],
        project_root=project,
        transport=_FakeTransport(_mock_routes()),
        min_interval=0.0,
    )
    assert mixed["effective_query"] == "raking calibration"
    assert mixed["cjk_warning"] is not None
    assert "MyCohort队列" not in idea_radar._strip_domain_from_text("Test MyCohort队列 raking", extra_strip={"mycohort队列"})

    # 4. Preflight validation fails BEFORE creating output directory or running network calls!
    orphan_out = tmp_path / "should_not_exist"
    with pytest.raises(ValueError, match="Unknown source"):
        idea_radar.quick_check("raking", sources=["bogus"], output=orphan_out)
    assert not orphan_out.exists()
    with pytest.raises(ValueError, match="valid anchor"):
        idea_radar.quick_check("raking", pmids=["not_digits"], sources=["pubmed"], output=orphan_out)
    assert not orphan_out.exists()

    # 5. Persisted mode writes quick_summary.json, quick_digest.md, and auditable scan/manifest.json.
    out_dir = tmp_path / "quick_saved"
    saved = idea_radar.quick_check(
        "survey calibration nonresponse",
        dois=["10.1016/j.ajcnut.2023.05.016"],
        as_of="2026-11-22",
        limit=4,
        output=out_dir,
        project_root=project,
        transport=_FakeTransport(_mock_routes()),
        min_interval=0.0,
    )
    assert saved["output"] == str(out_dir.resolve())
    assert (out_dir / "quick_summary.json").is_file()
    assert (out_dir / "quick_digest.md").is_file()
    assert (out_dir / "scan" / "manifest.json").is_file()
    # Snowball anchors AND peer-reviewed literature MUST be visible in Markdown digest!
    assert "Snowball Anchors" in saved["markdown"]
    assert any(r["lane"] == "peer_reviewed" or r["is_snowball"] for r in saved["top_external"])


def test_quick_check_combined_status_offline_outage_and_cli_exit_codes(tmp_path, monkeypatch):
    project = _seed_local_project(tmp_path)

    # 1. Scan complete + failed snowball anchor -> status MUST be partial (NOT complete)!
    d_snow_fail = idea_radar.quick_check(
        "survey raking",
        dois=["10.9999/nonexistent"],
        sources=["pubmed"],
        as_of="2026-11-22",
        project_root=project,
        transport=_FakeTransport(_mock_routes()),
        min_interval=0.0,
    )
    assert d_snow_fail["status"] == "partial"
    assert any(s.startswith("snowball:") for s in d_snow_fail["failed_sources"])

    # 2. All external sources fail while local_studies succeeds -> MUST NOT mask offline outage!
    offline_routes = {
        "https://eutils.ncbi.nlm.nih.gov/": requests.ConnectionError("offline"),
        "https://api.openalex.org/": requests.ConnectionError("offline"),
    }
    d_offline = idea_radar.quick_check(
        "survey raking",
        sources=["pubmed", "openalex", "local_studies"], compare_studies=["prior_study"],
        as_of="2026-11-22",
        project_root=project,
        transport=_FakeTransport(offline_routes),
        min_interval=0.0,
    )
    assert d_offline["status"] == "failed"
    assert d_offline["crowding_signal"] == "external_sources_failed"
    assert "All requested external sources failed" in d_offline["markdown"]

    # 3. CLI `quick` returns exit 0 on success (--json & Markdown) and exit 1 on failed status.
    monkeypatch.setattr(idea_radar, "quick_check", lambda *a, **kw: {
        "status": "complete", "crowding_signal": "moderate_activity", "markdown": "# OK\n",
    })
    assert idea_radar.main(["quick", "--query", "raking calibration"]) == 0
    assert idea_radar.main(["quick", "--query", "raking calibration", "--json"]) == 0
    monkeypatch.setattr(idea_radar, "quick_check", lambda *a, **kw: {
        "status": "failed", "crowding_signal": "external_sources_failed", "markdown": "# FAIL\n",
    })
    assert idea_radar.main(["quick", "--query", "raking calibration"]) == 1


def test_local_comparison_is_named_current_and_never_implicit(tmp_path, monkeypatch):
    project = _seed_local_project(tmp_path)
    current = project / "studies/current"
    other = project / "studies/unrelated"
    for name in (current, other):
        (name / "protocol").mkdir(parents=True)
        (name / "protocol/project_context.md").write_text("# OUT_OF_SCOPE")
    assert all("local_studies" not in selection for selection in
               (idea_radar.DEFAULT_SOURCES, idea_radar.QUICK_SOURCES, idea_radar.PUBLIC_SOURCES))
    original = Path.open
    reads = []

    def trace(path, *args, **kw):
        if path.is_relative_to(other) or path.is_relative_to(current / "protocol"):
            pytest.fail("Implicitly read an unrelated or self-matching protocol")
        if path.is_relative_to(project / "studies/prior_study"):
            reads.append(path)
        return original(path, *args, **kw)

    monkeypatch.setattr(Path, "open", trace)
    monkeypatch.setattr(core, "ROOT", project)
    query = "calibration in surveys"
    default = idea_radar.quick_check(query, project_root=project, transport=_FakeTransport(_mock_routes()),
                                     min_interval=0.0)
    assert default["local_scanned_count"] == 0 and not reads
    scan = current / "literature/scan"
    cmd = ["scan", "--query", query, "--output", str(scan), "--sources", "local_studies"]
    assert idea_radar.main(cmd) != 0
    assert idea_radar.main([*cmd, "--compare-study", "../unrelated"]) != 0
    assert not reads and not scan.exists()
    assert idea_radar.main([*cmd, "--compare-study", "prior_study", "--compare-study", "current"]) == 0
    assert reads and all(path.parent.name == "protocol" for path in reads)
    records = core.json_read(scan / "records.json")
    assert records and {row["venue_or_registry"] for row in records} == {"local study: prior_study"}
    reads.clear()
    public = idea_radar.export_evidence_draft([scan], current / "external", project_root=project)
    assert not public["evidence"] and not public["searches"] and not reads
    named = idea_radar.export_evidence_draft([scan], current / "bound", project_root=project,
                                             compare_studies=["prior_study"])
    assert reads and all(not r["supported_claim"] and r["lane"] == "internal_prior_studies"
                         for r in named["evidence"])
    (project / "studies/prior_study/protocol/completed_cycle.json").write_text("{}")
    with pytest.raises(ValueError, match="changed"):
        idea_radar.export_evidence_draft([scan], current / "stale", project_root=project,
                                         compare_studies=["prior_study"])
    assert not (current / "stale").exists()


def test_all_public_search_never_implies_a_local_scan(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(idea_radar, "quick_check", lambda *a, **kw: seen.append(kw) or
                        {"status": "complete", "crowding_signal": "fixture", "markdown": "ok"})
    assert idea_radar.main(["quick", "--query", "survey calibration", "--sources", "all"]) == 0
    assert seen[0]["sources"] == list(idea_radar.PUBLIC_SOURCES)
    assert seen[0]["compare_studies"] == []
    assert "local_studies" not in seen[0]["sources"]


def _dated_work(source, day, doi, pmid):
    return idea_radar._make_record(source=source, lane="peer_reviewed",
                                   title="Synthetic identical titles in a calendar year", abstract="source",
                                   year=2026, published_date=day, updated_date="", doi=doi, pmid=pmid,
                                   url=f"https://example.invalid/{source}")


def _write_source_fixture(folder, rows):
    from datetime import date

    folder.mkdir(parents=True)
    reports = []
    for row in rows:
        source = row["sources"][0]
        file = folder / f"{source}.json"
        core.json_write(file, dict(title=row["title"], published_date=row["published_date"], doi=row["doi"], pmid=row["pmid"]))
        row["raw_artifacts"] = [{"source": source, "raw_path": file.name, "sha256": core.digest(file)}]
        reports.append(dict(source=source, lane="peer_reviewed", status="complete", query="synthetic",
                            primary_raw_response=file.name))
    records = idea_radar._deduplicate_records(rows, date(2026, 11, 22), 24)
    core.json_write(folder / "summary.json", {"source_reports": reports, "as_of": "2026-11-22",
                                             "started_at": "2026-12-22T03:00:00+08:00"})
    core.json_write(folder / "records.json", records)
    core.json_write(folder / "manifest.json", {"kind": "idea_radar_scan", "artifacts": [
        {"path": p.name, "sha256": core.digest(p)} for p in sorted(folder.glob("*.json"))]})
    return records


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("separate", [False, True])
@pytest.mark.parametrize("identifiers", ["doi", "pmid", "shared_pmid", "shared_doi", "same"])
@pytest.mark.parametrize("late", [False, True])
def test_scans_preserve_source_identity_and_dates(tmp_path, identifiers, reverse, separate, late):
    works = [_dated_work("pubmed", "2026-11-10", "" if identifiers == "pmid" else "10.9999/early",
                         "" if identifiers == "doi" else "10001"),
             _dated_work("openalex", "2026-12-01" if late else "2026-11-11",
                         "" if identifiers == "pmid" else "10.9999/early" if identifiers in ("same", "shared_doi") else "10.9999/late",
                         "" if identifiers == "doi" else "10001" if identifiers in ("same", "shared_pmid") else "10002")]
    if reverse:
        works.reverse()
    groups = [[r] for r in works] if separate else [works]
    scans = [tmp_path / f"scan_{i}" for i in range(len(groups))]
    rows = [r for folder, group in zip(scans, groups) for r in _write_source_fixture(folder, group)]
    expected = 1 if identifiers == "same" and not late else 2
    assert len(rows) == (2 if separate else expected)
    corpus = idea_radar._dedup_corpus_across_scans(rows)
    assert len(corpus) == expected
    draft = idea_radar.export_evidence_draft(scans, tmp_path / "draft")
    by_source = {s["database"]: s for s in draft["searches"]}
    assert len(draft["excluded_post_cutoff"]) == int(late)
    if late:
        assert draft["excluded_post_cutoff"][0]["published_date"] == "2026-12-01"
        assert not by_source["openalex"]["result_evidence_ids"]
    assert len(draft["evidence"]) == (1 if late else expected)
    found = {hit["id"]: hit for hit in draft["evidence"]}
    for source, s in by_source.items():
        linked = [found[label] for label in s["result_evidence_ids"]]
        assert len(linked) == int(not late or source == "pubmed")
        idea_radar.verify_scan_search(Path(s["scan_summary"]["path"]), Path(s["raw_path"]), s, linked, cache={})
        if linked:
            actual = next(row for row in works if row["sources"] == [source])
            assert (linked[0]["doi"] or "", linked[0]["pmid"] or "") == (actual["doi"], actual["pmid"])
    if expected == 1:
        assert {r["published_date"] for r in corpus[0]["source_observations"]} == {"2026-11-10", "2026-11-11"}


def test_missing_id_cannot_bridge_distinct_dois():
    records = [_dated_work("pubmed", "2026-11-10", "10.9999/a", ""),
               _dated_work("unknown", "2026-11-10", "", ""),
               _dated_work("openalex", "2026-11-10", "10.9999/b", "")]
    for reverse in (False, True):
        corpus = idea_radar._dedup_corpus_across_scans(records[::-1] if reverse else records)
        assert len(corpus) >= 2
        assert {row["doi"] for row in corpus if row.get("doi")} == {"10.9999/a", "10.9999/b"}
        assert not any({"pubmed", "openalex"} <= set(r["sources"]) for r in corpus)


def test_ambiguous_merged_legacy_records_do_not_prove_dates(tmp_path):
    a = _dated_work("pubmed", "2026-11-02", "10.9999/a", "1001")
    b = _dated_work("openalex", "2026-11-03", "10.9999/a", "1001")
    folder = tmp_path / "legacy"
    rows = _write_source_fixture(folder, [a, b])
    rows[0].pop("source_observations")
    core.json_write(folder / "records.json", rows)
    core.json_write(folder / "manifest.json", {"kind": "idea_radar_scan", "artifacts": [
        {"path": p.name, "sha256": core.digest(p)} for p in folder.glob("*.json") if p.name != "manifest.json"]})
    with pytest.raises(ValueError, match="source-specific"):
        idea_radar.export_evidence_draft([folder], tmp_path / "unverified")
    assert not (tmp_path / "unverified").exists()


@pytest.mark.parametrize("order", [(0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0)])
def test_deduplicated_identifier_chain_keeps_a_real_link_for_each_source(tmp_path, order):
    rows = [_dated_work("pubmed", "2026-11-02", "10.9999/a", ""),
            _dated_work("openalex", "2026-11-03", "10.9999/a", "123"),
            _dated_work("europe_pmc", "2026-11-04", "", "123")]
    folders = [tmp_path / ("scan" + str(i)) for i in range(3)]
    for i, row in enumerate(rows):
        row["title"] += " " + str(i)
        _write_source_fixture(folders[i], [row])
    draft = idea_radar.export_evidence_draft([folders[k] for k in order], tmp_path / "draft")
    hit, = draft["evidence"]
    assert hit["doi"] == "10.9999/a" and hit["pmid"] == "123"
    paths = set()
    for search in draft["searches"]:
        origins = idea_radar.verify_scan_search(Path(search["scan_summary"]["path"]), Path(search["raw_path"]),
                                               search, [hit], cache={})
        paths.update(origins[hit["id"]])
    assert len(paths) == 3 and (Path(hit["snapshot_path"]), hit["sha256"]) in paths


def test_conflicting_registration_ids_do_not_match_by_title_or_link(tmp_path):
    scan = tmp_path / "clinical"
    row = _dated_work("clinicaltrials", "2026-11-02", "", "")
    row.update(lane="registered_protocol", lanes=["registered_protocol"], nct_id="NCT00010001")
    _write_source_fixture(scan, [row])
    draft = idea_radar.export_evidence_draft([scan], tmp_path / "draft")
    hit, = draft["evidence"]
    s, = draft["searches"]
    hit["nct_id"] = "NCT00010002"
    with pytest.raises(ValueError):
        idea_radar.verify_scan_search(Path(s["scan_summary"]["path"]), Path(s["raw_path"]), s, [hit], cache={})


@pytest.mark.parametrize("reverse", [False, True])
def test_abstract_previews_do_not_decide_search_scores(tmp_path, reverse):
    from datetime import date

    doi = "10.0000/fixture"
    a, b, c = [_dated_work(s, "2026-11-02", doi, "") for s in ("pubmed", "openalex", "europe_pmc")]
    a["abstract"] = "ceramic thickness"
    b["abstract"] = "wind speed and tide gauges across a simulated coastline"
    c["abstract"] = ""
    records = [b, a] if reverse else [a, b]
    both, = idea_radar._deduplicate_records(records, date(2026, 11, 22), 24)
    assert both["abstract_status"] == "different_texts"
    assert {r["sources"][0]: r["abstract"] for r in both["source_observations"]} == {
        "pubmed": a["abstract"], "openalex": b["abstract"]}
    again, = idea_radar._dedup_corpus_across_scans([c, both])
    assert again["abstract"] == b["abstract"]  # Backward-compatible preview only.
    assert not idea_radar._search_abstract(again)
    assert len(again["source_observations"]) == 3
    folders = [tmp_path / "one", tmp_path / "two"]
    for folder, row in zip(folders, records):
        _write_source_fixture(folder, [row])
    candidates = tmp_path / "ideas.json"
    core.json_write(candidates, [{"id": "trial", "title": "wind tide gauges coastline"}])
    report = idea_radar.check_overlap(candidates, folders, tmp_path / "overlap", project_root=tmp_path)
    flagged, = report["abstract_review"]
    assert flagged["doi"] == doi and doi in idea_radar._abstract_notice(report)
    item, = report["candidate_reports"][0]["top_external_matches"]
    assert item["abstract_status"] == "different_texts"
    assert item["lexical_cosine"] == 0 and not report["novelty_verified"]


def test_abstract_agreement_missing_text_and_old_scans():
    a, b, c = [_dated_work(s, "2026-11-02", "10.0000/example", "") for s in ("pubmed", "openalex", "europe_pmc")]
    a["abstract"], b["abstract"], c["abstract"] = "net flux", "net   flux", ""
    for batch in ([a], [a,b], [c,b], [a,b,c], [c]):
        item, = idea_radar._dedup_corpus_across_scans(batch)
        assert "abstract_status" not in item
        assert " ".join(idea_radar._search_abstract(item).split()) == ("net flux" if batch != [c] else "")
    legacy, = idea_radar._dedup_corpus_across_scans([a,b])
    del legacy["source_observations"][1]["abstract"]
    for batch in ([legacy], [a,legacy], [legacy,c]):
        x, = idea_radar._dedup_corpus_across_scans(batch)
        assert x["abstract_status"] == "missing_source_text"
        assert not idea_radar._search_abstract(x)


def test_quick_and_scan_surface_version_differences_even_when_ranking_drops_the_text(tmp_path):
    item = dict(title="Synthetic sealed envelope", doi="10.0000/fixture")
    source = _FakeTransport({
        "https://api.openalex.org/works": _FakeResponse("", payload={
            "meta": {"count": 1}, "results": [
                dict(item, id="W00", publication_year=2025, abstract_inverted_index={"ceramic": [0]})]}),
        "https://www.ebi.ac.uk/europepmc": _FakeResponse("", payload={
            "hitCount": 1, "resultList": {"result": [
                dict(item, pubYear="2025", abstractText="tidal measurements variance estimation")]}}),
    })
    out = tmp_path / "quick"
    result = idea_radar.quick_check("tidal measurements", output=out, as_of="2026-11-15",
                                   sources=["openalex", "europe_pmc"], transport=source,
                                   project_root=tmp_path, min_interval=0)
    one, = result["abstract_review"]
    assert one["abstract_status"] == "different_texts" and item["doi"] in result["markdown"]
    assert result["top_external"][0]["relevance"] == 0
    scan, = out.glob("*/summary.json")
    summary = core.json_read(scan)
    assert summary["abstract_review"][0]["doi"] == item["doi"]
    assert not any(summary["crowding_matrix"]["counts_by_axis"].values())
    assert item["doi"] in (scan.parent / "landscape_report.md").read_text("utf-8")


def test_later_scan_cannot_repair_missing_source_observations():
    a, b = [_dated_work(s, "2026-11-02", "10.0000/ledger", "") for s in ("pubmed", "openalex")]
    for keep in (0, 1):
        old, = idea_radar._dedup_corpus_across_scans([a, b])
        old["source_observations"] = old["source_observations"][:keep]
        for batch in ([old], [old, b], [b, old], [a, old, b]):
            item, = idea_radar._dedup_corpus_across_scans(batch)
            assert item["abstract_status"] == "missing_source_text"
            assert not idea_radar._search_abstract(item)
        with pytest.raises(ValueError, match="source-specific"):
            list(idea_radar._scan_observations([old]))


@pytest.mark.parametrize("marker", [
    {"lanes": ["peer_reviewed", "internal_study"]}, {"publication_type": "internal_protocol_note"},
    {"raw_artifacts": [{"source": "local_studies"}]}, {"source_observations": []},
])
def test_nested_private_scan_record_never_scored_as_external(tmp_path, marker):
    a, b = [_dated_work(s, "2026-11-02", "10.0000/mixed", "") for s in ("pubmed", "openalex")]
    old, = idea_radar._dedup_corpus_across_scans([a, b])
    old["source_observations"][1].update(marker)
    candidates = tmp_path / "ideas.json"
    core.json_write(candidates, [{"id": "sample", "title": "sealed envelope"}])
    scan = tmp_path / "old"
    scan.mkdir()
    core.json_write(scan / "records.json", [old])
    core.json_write(scan / "summary.json", {})
    core.json_write(scan / "manifest.json", {"kind": "idea_radar_scan", "artifacts": [
        {"path": p.name, "sha256": core.digest(p)} for p in sorted(scan.glob("*.json"))]})
    with pytest.raises(ValueError, match="source observation"):
        idea_radar.check_overlap(candidates, [scan], tmp_path / "out", project_root=tmp_path)
    assert not (tmp_path / "out").exists()
    with pytest.raises(ValueError, match="source observation"):
        list(idea_radar._scan_observations([old]))


def test_one_collection_channel_can_supply_two_distinct_responses():
    channel = "openalex_snowball_1"

    def source(path, text):
        row = _dated_work(channel, "2026-11-02", "10.0000/responses", "")
        row.update(abstract=text, raw_artifacts=[dict(
            source=channel, raw_path=path, sha256=hashlib.sha256(text.encode()).hexdigest())])
        return row

    a, b = source("cited.json", "longer sample"), source("nearby.json", "short")
    complete, = idea_radar._dedup_corpus_across_scans([a, b])
    assert len(list(idea_radar._scan_observations([complete]))) == 2
    assert complete.pop("abstract_status") == "different_texts"
    for second in (a, source("nearby.json", a["abstract"])):
        consistent, = idea_radar._dedup_corpus_across_scans([a, second])
        assert idea_radar._search_abstract(consistent) == a["abstract"]
    combined = dict(a, raw_artifacts=complete["raw_artifacts"])
    for obs in (None, [a], [combined], [a, a], [a, dict(b, raw_artifacts=a["raw_artifacts"])]):
        old = dict(complete)
        if obs is None:
            del old["source_observations"]
        else:
            old["source_observations"] = obs
        for batch in ([old], [old, b], [b, old]):
            item, = idea_radar._dedup_corpus_across_scans(batch)
            assert item["abstract_status"] == "missing_source_text"
            assert not idea_radar._search_abstract(item)
        with pytest.raises(ValueError, match="source-specific"):
            list(idea_radar._scan_observations([old]))


def test_null_preview_stays_unattributed_when_merged_in_either_order():
    row = _dated_work("pubmed", "2026-11-02", "10.0000/prior", "")
    missing = dict(row, abstract=None)
    for batch in ([missing], [row, missing], [missing, row]):
        result, = idea_radar._dedup_corpus_across_scans(batch)
        assert result["abstract_status"] == "missing_source_text"
        assert not idea_radar._search_abstract(result)
        if len(batch) > 1:
            assert result["abstract"] == row["abstract"]
    blank, = idea_radar._dedup_corpus_across_scans([dict(row, abstract=""), row])
    assert idea_radar._search_abstract(blank) == row["abstract"]


def test_repository_title_and_language_cannot_restore_held_text():
    class GithubStub:
        def __init__(self, text, language):
            self.item = {"full_name": "demo/stamp", "description": text, "language": language}

        def get(self, *args, **kwargs):
            return {"raw_response": "sample", "sha256": "b"*64}, json.dumps({
                "total_count": 1, "items": [self.item]}), None

    items = []
    for description, language in (("tidal ceramic variance estimation", "Ruby"), ("short", "Perl")):
        (item,), _ = idea_radar._scan_github(GithubStub(description, language), "stamp", 2)
        assert description in idea_radar._search_text(item)
        items.append(item)
    for batch in (items, items[::-1]):
        merged, = idea_radar._dedup_corpus_across_scans(batch)
        assert merged["abstract_status"] == "different_texts"
        assert idea_radar._search_text(merged, context=True) == idea_radar._search_text(merged) == "demo/stamp"
        assert not any(idea_radar._compute_crowding_matrix([merged])["counts_by_axis"].values())
