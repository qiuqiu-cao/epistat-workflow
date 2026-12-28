"""Offline integrity tests. All paper/idea content below is synthetic fixture text."""
from copy import deepcopy
from datetime import date
import importlib.util
import json
from pathlib import Path
import pytest

def module(name):
    path = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location("test_" + name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result

@pytest.fixture
def api():
    return module("research_ideas")

def method_binding(project, api):
    (project / "config").mkdir(exist_ok=True)
    (project / "templates").mkdir(exist_ok=True)
    method = project / "config/idea_methods.json"
    template = project / "templates/idea_cycle.json"
    method.write_text(json.dumps({"schema_version": 1, "execution_mode": "native_method_adaptation"}), encoding="utf-8")
    template.write_text(json.dumps({"schema_version": 1, "scientific_review_status": "UNVERIFIED",
                                   "candidates": [], "initial_candidate_ids": []}), encoding="utf-8")
    registry = {"stages": {"idea": {"local_references": [
        {"path": "config/idea_methods.json", "sha256": api.sha256(method)},
        {"path": "templates/idea_cycle.json", "sha256": api.sha256(template)}]}}}
    (project / "config/research_skills.json").write_text(json.dumps(registry), encoding="utf-8")
    return api.read_json(api.prepare(project, "example", "prepared", "2026-11-07"))["method_binding"]

@pytest.fixture
def bundle(tmp_path, api):
    project = tmp_path
    study = project / "studies/example"
    study.mkdir(parents=True)
    raw = study / "abstract.txt"
    raw.write_text("SYNTHETIC FIXTURE, not scientific evidence", encoding="utf-8")
    item = {"id": "E1", "title": "Fixture paper", "year": 2026,
            "url": "https://example.org/fixture", "identifier_gap": "Synthetic test record",
            "publication_type": "fixture", "metadata_status": "UNVERIFIED",
            "reading_scope": "abstract", "source_location": "fixture abstract",
            "supported_claim": "Fixture claim", "snapshot_path": "abstract.txt", "sha256": api.sha256(raw)}
    candidate = {key: "Fixture " + key for key in api.CANDIDATE_FIELDS}
    candidate.update(id="C1", decision="shortlist", evidence_ids=["E1"], closest_evidence_ids=["E1"],
                     limitations=["Synthetic test only"], novelty_status="PROVISIONAL")
    other = deepcopy(candidate)
    other.update(id="C2", decision="reject", decision_reason="Fixture prior-work duplication")
    cycle = {"schema_version": 1, "study": "example", "as_of": "2026-11-07",
             "execution_status": "completed", "scientific_review_status": "UNVERIFIED",
             "initial_candidate_ids": ["C1", "C2"], "evidence": [item],
             "searches": [{"id": "S1", "date": "2026-11-07", "query": "fixture query",
                           "database": "fixture", "status": "complete", "result_evidence_ids": ["E1"],
                           "raw_path": "abstract.txt", "sha256": api.sha256(raw), "gaps": []}],
             "evolution_chains": [{"id": "H1", "evidence_ids": ["E1"], "progression": "Fixture progression",
                                   "remaining_gap": "Fixture uncertainty"}],
             "candidates": [candidate, other],
             "iterations": [{"round": 1, "knowledge_gap": "Fixture gap", "change": "Fixture narrowing",
                             "search_ids": ["S1"], "candidate_ids": ["C1"], "revisions": []}],
             "independent_review": {"status": "not_performed"}}
    cycle["method_binding"] = method_binding(project, api)
    pool = deepcopy(cycle)
    pool["execution_status"] = "planned"
    pool["baseline_binding"] = None
    pool_path = study / "initial_pool.json"
    api.write_new(pool_path, pool)
    cycle["baseline_binding"] = {"path": "initial_pool.json", "sha256": api.sha256(pool_path)}
    return project, cycle, raw

def test_complete_record_validates_without_scientific_approval(api, bundle):
    project, cycle, _ = bundle
    before = deepcopy(cycle)
    result = api.validate_cycle(project, "example", cycle, baseline=api.read_json(project / "studies/example/initial_pool.json"))
    assert result["ok"]
    assert result["scientific_approval"] == "none"
    assert result["counts"]["rejected"] == 1
    assert cycle == before

@pytest.mark.parametrize("change", ["missing_evidence", "false_novelty", "missing_baseline", "missing_falsifier",
                                    "failed_search_without_gap", "unknown_citation", "future_search"])
def test_unsubstantiated_completed_records_fail(api, bundle, change):
    project, cycle, _ = bundle
    if change == "missing_evidence":
        cycle["evidence"] = []
    elif change == "false_novelty":
        cycle["candidates"][0]["novelty_status"] = "VERIFIED"
    elif change == "missing_baseline":
        cycle["candidates"][0]["baseline"] = ""
    elif change == "missing_falsifier":
        cycle["candidates"][0].pop("falsifier")
    elif change == "failed_search_without_gap":
        cycle["searches"][0]["status"] = "failed"
    elif change == "unknown_citation":
        cycle["candidates"][0]["evidence_ids"] = ["NOT_FOUND"]
    elif change == "future_search":
        cycle["searches"][0]["date"] = "2026-11-08"
    assert not api.validate_cycle(project, "example", cycle)["ok"]

def test_dropped_candidate_and_edited_register_cannot_evade_baseline(api, bundle):
    project, cycle, _ = bundle
    initial = api.read_json(project / "studies/example/initial_pool.json")
    cycle["candidates"] = cycle["candidates"][:1]
    cycle["initial_candidate_ids"] = ["C1"]
    result = api.validate_cycle(project, "example", cycle, baseline=initial)
    assert not result["ok"]
    assert any("dropped" in x for x in result["errors"])

def test_reasoned_revision_requires_exact_prior_value(api, bundle):
    project, cycle, _ = bundle
    initial = api.read_json(project / "studies/example/initial_pool.json")
    old = cycle["candidates"][0]["hypothesis"]
    cycle["candidates"][0]["hypothesis"] = "Narrower fixture hypothesis"
    assert not api.validate_cycle(project, "example", cycle, baseline=initial)["ok"]
    cycle["iterations"][0]["revisions"] = [{"candidate_id": "C1", "field": "hypothesis",
                                            "before": old, "after": "Narrower fixture hypothesis",
                                            "reason": "Fixture counterevidence"}]
    assert api.validate_cycle(project, "example", cycle, baseline=initial)["ok"]

def test_mutated_snapshot_is_detected(api, bundle):
    project, cycle, raw = bundle
    raw.write_text("changed", encoding="utf-8")
    result = api.validate_cycle(project, "example", cycle)
    assert not result["ok"]
    assert any("hash mismatch" in x for x in result["errors"])

def test_cross_study_source_and_self_duplicate_are_rejected(api, bundle):
    project, cycle, _ = bundle
    foreign = project / "studies/other/private.txt"
    foreign.parent.mkdir()
    foreign.write_text("not authorized evidence", encoding="utf-8")
    cycle["evidence"][0].update(snapshot_path=str(foreign), sha256=api.sha256(foreign))
    cycle["candidates"][0].update(decision="duplicate", duplicate_of="C1")
    result = api.validate_cycle(project, "example", cycle)
    assert not result["ok"]
    assert any("outside" in x for x in result["errors"])
    assert any("duplicate" in x for x in result["errors"])

def test_prepare_is_new_plan_and_refuses_overwrite(api, tmp_path):
    (tmp_path / "studies/example").mkdir(parents=True)
    method_binding(tmp_path, api)
    packet = api.prepare(tmp_path, "example", "first", "2026-11-07")
    cycle = api.read_json(packet)
    assert cycle["execution_status"] == "planned"
    assert cycle["scientific_review_status"] == "UNVERIFIED"
    assert api.validate_cycle(tmp_path, "example", cycle)["ok"]
    with pytest.raises(FileExistsError):
        api.prepare(tmp_path, "example", "first", "2026-11-07")
    with pytest.raises(ValueError):
        api.prepare(tmp_path, "example", "../escape", "2026-11-07")

def test_live_idea_registry_binds_current_method_files():
    project = Path(__file__).resolve().parents[1]
    manifest = json.loads((project / "config/research_skills.json").read_text(encoding="utf-8"))
    bindings = module("research_skills").local_method_references(project, manifest["stages"]["idea"])
    bound = {Path(item["path"]).relative_to(project).as_posix() for item in bindings}
    assert {".agents/skills/epistat-research/references/idea_discovery.md", "templates/idea_card.md"} <= bound


def test_route_binds_native_methods_and_rejects_change_before_writing(tmp_path):
    skills = module("research_skills")
    (tmp_path / "studies/example").mkdir(parents=True)
    (tmp_path / "docs").mkdir()
    reference = tmp_path / "docs/native.md"
    reference.write_text("Project-native method", encoding="utf-8")
    stage = {"title": "Idea", "goal": "Fixture", "sources": [], "deliverables": [], "checks": [],
             "local_references": [{"path": "docs/native.md", "sha256": skills.sha256(reference)}]}
    manifest = {"sources": [], "stages": {"idea": stage}, "project_policy": []}
    (tmp_path / "config").mkdir()
    (tmp_path / "config/research_skills.json").write_text(json.dumps(manifest), encoding="utf-8")
    first = skills.route(tmp_path, manifest, "idea", "example")
    packet = json.loads(first.with_suffix(".json").read_text(encoding="utf-8"))
    assert packet["local_references"][0]["sha256"] == skills.sha256(reference)
    assert packet["execution_status"] == "planned"
    reference.write_text("Changed method", encoding="utf-8")
    assert not skills.validate_manifest(tmp_path, manifest)["ok"]
    count = len(list((tmp_path / "studies/example/workflow/skills").iterdir()))
    with pytest.raises(ValueError):
        skills.route(tmp_path, manifest, "idea", "example")
    assert len(list((tmp_path / "studies/example/workflow/skills").iterdir())) == count

@pytest.mark.parametrize("change", ["absent_binding", "wrong_hash", "changed_bytes", "self_result", "different_object"])
def test_completed_requires_hash_bound_initial_pool(api, bundle, change):
    project, cycle, _ = bundle
    supplied = None
    if change == "absent_binding":
        cycle.pop("baseline_binding")
    elif change == "wrong_hash":
        cycle["baseline_binding"]["sha256"] = "0" * 64
    elif change == "changed_bytes":
        pool = project / "studies/example/initial_pool.json"
        value = api.read_json(pool)
        value["candidates"].pop()
        pool.write_text(json.dumps(value), encoding="utf-8")
    elif change == "self_result":
        target = project / "studies/example/self.json"
        api.write_new(target, cycle)
        cycle["baseline_binding"] = {"path": "self.json", "sha256": api.sha256(target)}
    elif change == "different_object":
        supplied = deepcopy(cycle)
    assert not api.validate_cycle(project, "example", cycle, baseline=supplied)["ok"]

def test_omitting_cli_baseline_does_not_skip_retention(api, bundle):
    project, cycle, _ = bundle
    assert api.validate_cycle(project, "example", cycle)["ok"]
    cycle["candidates"].pop()
    cycle["initial_candidate_ids"].pop()
    result = api.validate_cycle(project, "example", cycle)
    assert not result["ok"]
    assert any("dropped" in x for x in result["errors"])

@pytest.mark.parametrize("state", ["planned", "completed"])
@pytest.mark.parametrize("change", ["absent", "method_hash", "template_hash", "identity", "path_substitution", "registry_mismatch"])
def test_method_and_template_bindings_are_enforced(api, bundle, state, change):
    project, cycle, _ = bundle
    cycle["execution_status"] = state
    if change == "absent":
        cycle.pop("method_binding")
    elif change == "method_hash":
        cycle["method_binding"]["method"]["sha256"] = "0" * 64
    elif change == "template_hash":
        cycle["method_binding"]["template"]["sha256"] = "0" * 64
    elif change == "identity":
        cycle["method_binding"]["method"]["identity"] = "templates/idea_cycle.json"
    elif change == "path_substitution":
        cycle["method_binding"]["method"]["path"] = cycle["method_binding"]["template"]["path"]
        cycle["method_binding"]["method"]["sha256"] = cycle["method_binding"]["template"]["sha256"]
    else:
        binding = cycle["method_binding"]["method"]
        file = project / "studies/example" / binding["path"]
        value = api.read_json(file)
        value["alteration"] = "substituted but self-consistently rehashed"
        file.write_text(json.dumps(value), encoding="utf-8")
        binding["sha256"] = api.sha256(file)
    assert not api.validate_cycle(project, "example", cycle)["ok"]

def test_historical_binding_survives_new_current_methods(api, bundle):
    project, cycle, _ = bundle
    (project / "config/idea_methods.json").write_text('{"different":true}', encoding="utf-8")
    (project / "templates/idea_cycle.json").write_text('{"different":true}', encoding="utf-8")
    (project / "config/research_skills.json").write_text('{"different":true}', encoding="utf-8")
    assert api.validate_cycle(project, "example", cycle)["ok"]

def test_new_candidate_needs_gap_driven_addition_record(api, bundle):
    project, cycle, _ = bundle
    new = deepcopy(cycle["candidates"][0])
    new["id"] = "C3"
    cycle["candidates"].append(new)
    assert not api.validate_cycle(project, "example", cycle)["ok"]
    cycle["iterations"][0]["candidate_ids"].append("C3")
    assert not api.validate_cycle(project, "example", cycle)["ok"]
    addition = {"candidate_id": "C3", "reason": "Fixture source establishes a different scope",
                "search_ids": ["S1"], "evidence_ids": ["E1"]}
    cycle["iterations"][0]["additions"] = [addition]
    assert api.validate_cycle(project, "example", cycle)["ok"]
    addition["evidence_ids"] = ["UNKNOWN"]
    assert not api.validate_cycle(project, "example", cycle)["ok"]


def _method_binding_v2(project, api):
    (project / "config").mkdir(exist_ok=True)
    (project / "templates").mkdir(exist_ok=True)
    method = project / "config/idea_methods.json"
    template = project / "templates/idea_cycle.json"
    method.write_text(json.dumps({"schema_version": 2, "execution_mode": "native_method_adaptation"}), encoding="utf-8")
    template.write_text(json.dumps({
        "schema_version": 2, "scientific_review_status": "UNVERIFIED",
        "landscape_scan": {"crowded_zones": [], "empirical_anomalies": [], "white_space_hypotheses": [], "scan_artifacts": []},
        "lane_coverage": {lane: {"search_ids": [], "gap_reason": None} for lane in api.REQUIRED_LANES},
        "candidates": [], "initial_candidate_ids": [],
        "overlap_audit": {"status": "pending", "artifact_path": None, "sha256": None},
        "pairwise_comparisons": [],
    }), encoding="utf-8")
    registry = {"stages": {"idea": {"local_references": [
        {"path": "config/idea_methods.json", "sha256": api.sha256(method)},
        {"path": "templates/idea_cycle.json", "sha256": api.sha256(template)}]}}}
    (project / "config/research_skills.json").write_text(json.dumps(registry), encoding="utf-8")
    return api.read_json(api.prepare(project, "example", "prepared_v2", "2026-11-22"))["method_binding"]


@pytest.fixture
def bundle_v2(tmp_path, api):
    project = tmp_path
    study = project / "studies/example"
    study.mkdir(parents=True)
    raw = study / "scan.json"
    raw.write_text('{"synthetic": true}', encoding="utf-8")
    overlap_doc = study / "overlap.json"
    overlap_doc.write_text(json.dumps({
        "kind": "idea_overlap_audit",
        "candidates_sha256": "a" * 64,
        "scan_bindings": [{"scan_dir": "scan_dir", "records_sha256": "b" * 64}],
        "candidate_reports": [
            {"candidate_id": "C1", "triage_alerts": ["low_retrieval_overlap_check_recall"]},
            {"candidate_id": "C2", "triage_alerts": ["low_retrieval_overlap_check_recall"]},
            {"candidate_id": "C3", "triage_alerts": ["high_collision_alert"]},
        ],
    }), encoding="utf-8")
    ev = {"id": "E1", "title": "Fixture preprint", "year": 2026,
          "url": "https://example.org/preprint", "identifier_gap": "Synthetic test record",
          "lane": "preprint", "publication_type": "preprint", "metadata_status": "VERIFIED",
          "reading_scope": "abstract", "source_location": "fixture abstract",
          "supported_claim": "Fixture claim", "snapshot_path": "scan.json", "sha256": api.sha256(raw)}
    facets = {fk: "Fixture " + fk for fk in api.FACET_KEYS}
    c1 = {key: "Fixture " + key for key in api.CANDIDATE_FIELDS}
    c1.update(
        id="C1", decision="shortlist", evidence_ids=["E1"], closest_evidence_ids=["E1"],
        limitations=["Synthetic test only"], novelty_status="PROVISIONAL",
        facets=deepcopy(facets),
        origin_signal={"kind": "empirical_data_anomaly", "detail": "Fixture anomaly in survey protocol"},
        scoop_risk="low_provisional", scoop_risk_basis="No direct preprint or registered overlap found in bounded scan",
        pivot_operator="failure_boundary_inversion",
        anti_triviality={
            "not_only_dataset_swap": True, "not_only_routine_combo": True,
            "not_only_tuning_or_wider_ci": True, "justification": "Distinct failure mechanism tested under shared information",
        },
        prior_art_collisions=[{
            "evidence_id": "E1", "lane": "preprint", "colliding_facets": ["method_mechanism"],
            "non_colliding_residual": "Finite-PSU non-nested variance propagation under public-use design constraints",
            "collision_severity": "partial",
        }],
    )
    c2 = deepcopy(c1)
    c2.update(id="C2", title="Second fixture candidate")
    c3 = deepcopy(c1)
    c3.update(id="C3", decision="reject", decision_reason="Already covered by preprint",
              scoop_risk="high", pivot_operator="killed_already_solved",
              anti_triviality={
                  "not_only_dataset_swap": False, "not_only_routine_combo": True,
                  "not_only_tuning_or_wider_ci": True, "justification": "Dataset swap only",
              })
    cycle = {
        "schema_version": 2, "study": "example", "as_of": "2026-11-22",
        "execution_status": "completed", "scientific_review_status": "UNVERIFIED",
        "landscape_scan": {
            "crowded_zones": ["Generic NHANES ML diabetes screening"],
            "empirical_anomalies": ["Non-nested component response counts"],
            "white_space_hypotheses": ["Finite-PSU boundary of existing simple calibration"],
            "scan_artifacts": [{"path": "scan.json", "sha256": api.sha256(raw)}],
        },
        "lane_coverage": {
            "peer_reviewed": {"search_ids": ["S1"], "gap_reason": None},
            "preprint": {"search_ids": ["S1"], "gap_reason": None},
            "registered_protocol": {"search_ids": [], "gap_reason": "Methodological simulation; ClinicalTrials/OSF scanned with zero matching protocols"},
            "active_code": {"search_ids": ["S1"], "gap_reason": None},
            "internal_prior_studies": {"search_ids": ["S1"], "gap_reason": None},
        },
        "initial_candidate_ids": ["C1", "C2", "C3"],
        "evidence": [ev],
        "searches": [{
            "id": "S1", "date": "2026-11-22", "query": "fixture method query",
            "database": "openalex+arxiv+github+local_studies", "lane": "multi_lane",
            "covered_lanes": ["peer_reviewed", "preprint", "active_code", "internal_prior_studies"],
            "query_angle": "method_domain_stripped", "status": "complete",
            "result_evidence_ids": ["E1"], "raw_path": "scan.json", "sha256": api.sha256(raw), "gaps": [],
        }],
        "evolution_chains": [{"id": "H1", "evidence_ids": ["E1"], "progression": "Fixture progression", "remaining_gap": "Fixture gap"}],
        "candidates": [c1, c2, c3],
        "iterations": [{"round": 1, "knowledge_gap": "Fixture gap", "change": "Fixture pivot", "search_ids": ["S1"], "candidate_ids": ["C1"], "revisions": []}],
        "overlap_audit": {"status": "completed", "artifact_path": "overlap.json", "sha256": api.sha256(overlap_doc)},
        "pairwise_comparisons": [{
            "candidate_a": "C1", "candidate_b": "C2", "winner_or_tie": "C1",
            "compared_dimensions": ["scoop_risk", "identifiability", "public_health_value"],
            "swapped_order_checked": True, "reason": "C1 has tighter identifiability under public-use design variables",
        }],
        "independent_review": {"status": "not_performed"},
    }
    cycle["method_binding"] = _method_binding_v2(project, api)
    pool = deepcopy(cycle)
    pool["execution_status"] = "planned"
    pool["baseline_binding"] = None
    pool_path = study / "initial_pool_v2.json"
    api.write_new(pool_path, pool)
    cycle["baseline_binding"] = {"path": "initial_pool_v2.json", "sha256": api.sha256(pool_path)}
    return project, cycle


def test_v2_cycle_validates_and_enforces_anti_duplication_guards(api, bundle_v2):
    project, cycle = bundle_v2
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"], result["errors"]
    assert result["schema_version"] == 2
    assert result["scientific_approval"] == "none"
    assert "preprint" in result["counts"]["lanes_covered"]


@pytest.mark.parametrize("tamper", [
    "missing_crowded_zones",
    "missing_lane_gap",
    "failed_search_in_lane_coverage",
    "cross_lane_pubmed_spoof",
    "pubmed_multi_lane_spoof",
    "pubmed_underscore_spoof",
    "empty_covered_lanes_fallback",
    "no_adversarial_angle",
    "failed_adversarial_search",
    "high_scoop_shortlist",
    "direct_overlap_shortlist",
    "high_collision_no_pivot_shortlist",
    "collision_lane_mismatch",
    "missing_evidence_lane",
    "unread_draft_source_location",
    "duplicate_colliding_facets",
    "dataset_swap_shortlist",
    "opaque_novelty_score",
    "nested_case_insensitive_score",
    "elo_rating_in_pairwise",
    "missing_pairwise_for_two_shortlists",
    "disconnected_pairwise_graph",
    "duplicate_pairwise_pair",
    "dummy_overlap_artifact",
    "empty_stub_overlap_audit",
    "overlap_omits_shortlist_candidate",
    "overlap_not_performed_without_gap",
    "untracked_facet_edit",
    "killed_operator_shortlist",
    "invalid_negative_year",
    "skeleton_v2_baseline",
    "unhashable_initial_candidate_ids",
    "unhashable_lane_coverage_and_enums",
])
def test_v2_anti_duplication_rejections(api, bundle_v2, tamper):
    project, cycle = bundle_v2
    if tamper == "missing_crowded_zones":
        cycle["landscape_scan"]["crowded_zones"] = []
    elif tamper == "missing_lane_gap":
        cycle["lane_coverage"]["registered_protocol"]["gap_reason"] = ""
    elif tamper == "failed_search_in_lane_coverage":
        cycle["searches"][0]["status"] = "failed"
        cycle["searches"][0]["gaps"] = ["network timeout"]
    elif tamper == "cross_lane_pubmed_spoof":
        cycle["searches"][0]["lane"] = "peer_reviewed"
        cycle["searches"][0]["database"] = "pubmed"
        cycle["searches"][0].pop("covered_lanes", None)
    elif tamper == "pubmed_multi_lane_spoof":
        cycle["searches"][0]["lane"] = "multi_lane"
        cycle["searches"][0]["database"] = "pubmed"
        cycle["searches"][0]["covered_lanes"] = ["peer_reviewed", "preprint", "active_code", "internal_prior_studies"]
    elif tamper == "pubmed_underscore_spoof":
        cycle["searches"][0]["lane"] = "multi_lane"
        cycle["searches"][0]["database"] = "pubmed_esearch"
        cycle["searches"][0]["covered_lanes"] = ["peer_reviewed", "preprint", "active_code", "internal_prior_studies"]
    elif tamper == "empty_covered_lanes_fallback":
        cycle["searches"][0]["lane"] = "multi_lane"
        cycle["searches"][0]["covered_lanes"] = []
    elif tamper == "no_adversarial_angle":
        cycle["searches"][0]["query_angle"] = "exact_core"
    elif tamper == "failed_adversarial_search":
        cycle["searches"].append({
            "id": "S2", "date": "2026-11-22", "query": "ok", "database": "openalex+github+local_studies",
            "lane": "multi_lane", "covered_lanes": ["peer_reviewed", "preprint", "active_code", "internal_prior_studies"],
            "query_angle": "exact_core", "status": "complete", "result_evidence_ids": ["E1"],
            "raw_path": "scan.json", "sha256": cycle["searches"][0]["sha256"], "gaps": [],
        })
        for ln in ("peer_reviewed", "preprint", "active_code", "internal_prior_studies"):
            cycle["lane_coverage"][ln]["search_ids"] = ["S2"]
        cycle["searches"][0]["status"] = "failed"
        cycle["searches"][0]["gaps"] = ["timeout"]
    elif tamper == "high_scoop_shortlist":
        cycle["candidates"][0]["scoop_risk"] = "high"
    elif tamper == "direct_overlap_shortlist":
        cycle["candidates"][0]["prior_art_collisions"][0]["collision_severity"] = "direct_overlap"
    elif tamper == "high_collision_no_pivot_shortlist":
        cycle["candidates"][0]["prior_art_collisions"][0]["collision_severity"] = "high"
        cycle["candidates"][0]["pivot_operator"] = "none"
    elif tamper == "collision_lane_mismatch":
        cycle["candidates"][0]["prior_art_collisions"][0]["lane"] = "active_code"
    elif tamper == "missing_evidence_lane":
        cycle["evidence"][0].pop("lane", None)
    elif tamper == "unread_draft_source_location":
        cycle["evidence"][0]["source_location"] = "UNREAD_METADATA_DRAFT_REPLACE_AFTER_READING"
    elif tamper == "duplicate_colliding_facets":
        cycle["candidates"][0]["prior_art_collisions"][0]["colliding_facets"] = ["method_mechanism", "method_mechanism"]
    elif tamper == "dataset_swap_shortlist":
        cycle["candidates"][0]["anti_triviality"]["not_only_dataset_swap"] = False
    elif tamper == "opaque_novelty_score":
        cycle["candidates"][0]["llm_novelty_score"] = 4.8
    elif tamper == "nested_case_insensitive_score":
        cycle["candidates"][0]["origin_signal"]["Novelty_Score"] = 9.9
    elif tamper == "elo_rating_in_pairwise":
        cycle["pairwise_comparisons"][0]["elo_rating"] = 1650
    elif tamper == "missing_pairwise_for_two_shortlists":
        cycle["pairwise_comparisons"] = []
    elif tamper == "disconnected_pairwise_graph":
        c3 = deepcopy(cycle["candidates"][0])
        c3["id"] = "C3"
        c4 = deepcopy(cycle["candidates"][1])
        c4["id"] = "C4"
        cycle["candidates"] = [cycle["candidates"][0], cycle["candidates"][1], c3, c4]
        cycle["initial_candidate_ids"] = ["C1", "C2", "C3", "C4"]
        ov = project / "studies/example/overlap_4.json"
        ov.write_text(json.dumps({
            "kind": "idea_overlap_audit", "candidates_sha256": "a" * 64,
            "scan_bindings": [{"scan_dir": "s", "records_sha256": "b" * 64}],
            "candidate_reports": [{"candidate_id": cid} for cid in ("C1", "C2", "C3", "C4")],
        }), encoding="utf-8")
        cycle["overlap_audit"] = {"status": "completed", "artifact_path": "overlap_4.json", "sha256": api.sha256(ov)}
        pool = deepcopy(cycle)
        pool["execution_status"] = "planned"
        pool["baseline_binding"] = None
        p_path = project / "studies/example/pool_4.json"
        api.write_new(p_path, pool)
        cycle["baseline_binding"] = {"path": "pool_4.json", "sha256": api.sha256(p_path)}
        cycle["pairwise_comparisons"].append({
            "candidate_a": "C3", "candidate_b": "C4", "winner_or_tie": "C3",
            "compared_dimensions": ["scoop_risk"], "swapped_order_checked": True, "reason": "Isolated island",
        })
    elif tamper == "duplicate_pairwise_pair":
        cycle["pairwise_comparisons"].append(deepcopy(cycle["pairwise_comparisons"][0]))
    elif tamper == "dummy_overlap_artifact":
        dummy = project / "studies/example/dummy_overlap.json"
        dummy.write_text('{"fake": true}', encoding="utf-8")
        cycle["overlap_audit"] = {"status": "completed", "artifact_path": "dummy_overlap.json", "sha256": api.sha256(dummy)}
    elif tamper == "empty_stub_overlap_audit":
        stub = project / "studies/example/empty_overlap.json"
        stub.write_text(json.dumps({
            "kind": "idea_overlap_audit", "candidates_sha256": "a" * 64,
            "scan_bindings": [], "candidate_reports": [],
        }), encoding="utf-8")
        cycle["overlap_audit"] = {"status": "completed", "artifact_path": "empty_overlap.json", "sha256": api.sha256(stub)}
    elif tamper == "overlap_omits_shortlist_candidate":
        partial_ov = project / "studies/example/partial_overlap.json"
        partial_ov.write_text(json.dumps({
            "kind": "idea_overlap_audit", "candidates_sha256": "a" * 64,
            "scan_bindings": [{"scan_dir": "s", "records_sha256": "b" * 64}],
            "candidate_reports": [{"candidate_id": "C1"}],
        }), encoding="utf-8")
        cycle["overlap_audit"] = {"status": "completed", "artifact_path": "partial_overlap.json", "sha256": api.sha256(partial_ov)}
    elif tamper == "overlap_not_performed_without_gap":
        cycle["overlap_audit"] = {"status": "not_performed"}
    elif tamper == "untracked_facet_edit":
        cycle["candidates"][0]["facets"]["estimand"] = "Silently edited estimand"
    elif tamper == "killed_operator_shortlist":
        cycle["candidates"][0]["pivot_operator"] = "killed_high_scoop_risk"
    elif tamper == "invalid_negative_year":
        cycle["evidence"][0]["year"] = -5
    elif tamper == "skeleton_v2_baseline":
        skel = deepcopy(api.read_json(project / "studies/example/initial_pool_v2.json"))
        skel["candidates"][0].pop("facets")
        p_path = project / "studies/example/skel_pool.json"
        api.write_new(p_path, skel)
        cycle["baseline_binding"] = {"path": "skel_pool.json", "sha256": api.sha256(p_path)}
    elif tamper == "unhashable_initial_candidate_ids":
        cycle["initial_candidate_ids"] = [{"not": "a_string"}]
    elif tamper == "unhashable_lane_coverage_and_enums":
        cycle["lane_coverage"]["peer_reviewed"]["search_ids"] = [{"bad": "sid"}]
        cycle["candidates"][0]["novelty_status"] = ["PROVISIONAL"]
        cycle["evidence"][0]["lane"] = {"bad": "lane"}
    result = api.validate_cycle(project, "example", cycle)
    assert not result["ok"], f"Expected failure for {tamper}"


def test_v2_multi_round_revision_chain_and_null_safe_iterations(api, bundle_v2):
    project, cycle = bundle_v2
    h0 = cycle["candidates"][0]["hypothesis"]
    h1 = "Round 1 narrowed hypothesis"
    h2 = "Round 2 final narrowed hypothesis"
    cycle["candidates"][0]["hypothesis"] = h2
    cycle["iterations"] = [
        {"round": 1, "knowledge_gap": "Gap 1", "change": "Narrow 1", "search_ids": ["S1"], "candidate_ids": ["C1"],
         "revisions": [{"candidate_id": "C1", "field": "hypothesis", "before": h0, "after": h1, "reason": "R1 evidence"}]},
        {"round": 2, "knowledge_gap": "Gap 2", "change": "Narrow 2", "search_ids": ["S1"], "candidate_ids": ["C1"],
         "revisions": [{"candidate_id": "C1", "field": "hypothesis", "before": h1, "after": h2, "reason": "R2 evidence"}],
         "additions": None},
    ]
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"], result["errors"]


def test_v2_allows_null_year_with_explicit_year_gap(api, bundle_v2):
    project, cycle = bundle_v2
    cycle["evidence"][0]["year"] = None
    cycle["evidence"][0]["year_gap"] = "Undated official protocol specification"
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"], result["errors"]


def test_v2_tracked_facet_edit_passes_and_unswapped_pairwise_warns(api, bundle_v2):
    project, cycle = bundle_v2
    old = cycle["candidates"][0]["facets"]["estimand"]
    cycle["candidates"][0]["facets"]["estimand"] = "Narrowed estimand"
    cycle["iterations"][0]["revisions"].append({
        "candidate_id": "C1", "field": "facets.estimand",
        "before": old, "after": "Narrowed estimand", "reason": "Narrowed after preprint collision",
    })
    cycle["pairwise_comparisons"][0]["swapped_order_checked"] = False
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"], result["errors"]
    assert any("swapped_order_checked" in w for w in result["warnings"])


def test_v2_mixed_whole_facets_then_dotted_facet_revision_chain_passes(api, bundle_v2):
    project, cycle = bundle_v2
    f0 = deepcopy(cycle["candidates"][0]["facets"])
    f1 = deepcopy(f0)
    f1["estimand"] = "Round 1 refined estimand"
    f2 = deepcopy(f1)
    f2["estimand"] = "Round 2 final estimand"
    cycle["candidates"][0]["facets"] = f2
    cycle["iterations"] = [
        {"round": 1, "knowledge_gap": "G1", "change": "Whole facets update", "search_ids": ["S1"], "candidate_ids": ["C1"],
         "revisions": [{"candidate_id": "C1", "field": "facets", "before": f0, "after": f1, "reason": "R1 refactor"}]},
        {"round": 2, "knowledge_gap": "G2", "change": "Dotted facet refinement", "search_ids": ["S1"], "candidate_ids": ["C1"],
         "revisions": [{"candidate_id": "C1", "field": "facets.estimand", "before": f1["estimand"], "after": f2["estimand"], "reason": "R2 sharpen"}]},
    ]
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"], result["errors"]





@pytest.fixture
def retrospective_search(api, bundle_v2):
    """An archive searched in December may describe a literature window ending in November."""
    from epistat import core, idea_radar

    project, cycle = bundle_v2
    study = project / "studies/example"
    scan = study / "literature/retrieved"
    raw = scan / "source.json"
    core.json_write(raw, {"synthetic": True, "abstract": "Synthetic test source for the earlier record."})
    row = {"source": "pubmed", "lane": "peer_reviewed", "status": "complete",
           "primary_raw_response": raw.name, "query": "synthetic question"}
    core.json_write(scan / "summary.json", {"as_of": "2026-11-22", "started_at": "2026-12-22T00:03:00+08:00",
                                          "source_reports": [row]})
    core.json_write(scan / "records.json", [
        {"record_id": "recent", "title": "synthetic later result", "url": "https://example.invalid/later", "year": 2026, "published_date": "2026-12-01",
         "lane": "peer_reviewed", "sources": ["pubmed"], "post_cutoff": True},
        {"record_id": "early", "title": "synthetic earlier result", "year": 2026, "published_date": "2026-11-05",
         "url": "https://example.invalid/synthetic", "doi": "10.0000/synthetic-first", "lane": "peer_reviewed", "sources": ["pubmed"],
         "raw_artifacts": [{"source": "pubmed", "raw_path": raw.name, "sha256": core.digest(raw)}],
         "post_cutoff": False}])
    core.json_write(scan / "manifest.json", {"kind": "idea_radar_scan", "artifacts": [
        {"path": name, "sha256": core.digest(scan / name)} for name in ("summary.json", "records.json", raw.name)]})
    draft = idea_radar.export_evidence_draft([scan], study / "draft", study_dir=study, project_root=project)
    search = draft["searches"][0]
    assert len(draft["evidence"]) == 1 and search["date"] == "2026-12-22" and search["as_of"] == "2026-11-22"
    assert "2026-11-22" in draft["excluded_post_cutoff"][0]["reason"]
    assert "2026-12-22" not in draft["excluded_post_cutoff"][0]["reason"]
    # Incorporate the retained result as a second, separately labelled metadata-only lead.
    found = draft["evidence"][0]
    assert not found["fulltext_read"] and not found["supported_claim"]
    found["id"] = "E2"
    search["result_evidence_ids"] = ["E2"]
    cycle["evidence"].append(found)
    cycle["searches"].append(search)
    cycle["lane_coverage"]["peer_reviewed"]["search_ids"].append(search["id"])
    assert not api.validate_cycle(project, "example", cycle)["ok"]  # Imported metadata cannot pass alone.
    source = core.json_read(study / found["snapshot_path"])
    found.update(source_location="synthetic fixture, abstract", reading_scope="abstract",
                 supported_claim=source["abstract"])
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"], result["errors"]
    assert result["scientific_approval"] == "none"
    return project, cycle, scan


def test_search_after_cutoff_keeps_real_date_and_validates_bound_coverage(api, retrospective_search):
    from epistat import core

    project, cycle, scan = retrospective_search
    for changes in ({"date": None}, {"as_of": None}, {"as_of": "2026-11-23"}, {"date": "2026-12-02"},
                    {"scan_summary": None}, {"date_gap": "unknown"}):
        invalid = deepcopy(cycle)
        invalid["searches"][-1].update(changes)
        assert not api.validate_cycle(project, "example", invalid)["ok"]
    core.json_write(scan / "summary.json", {"started_at": "2026-11-22", "as_of": "2026-11-22"})
    assert not api.validate_cycle(project, "example", cycle)["ok"]


@pytest.mark.parametrize("problem", [
    "query", "database", "other_summary", "other_raw", "other_hit", "late_hit", "internal_hit",
    "covered_lanes", "status", "lane", "missing_manifest", "records_drift", "summary_only",
    "invalid_index", "manifest_digest", "stripped", "stripped_missing_manifest", "conflicting_doi",
])
def test_scan_binding_rejects_misassigned_sources(api, retrospective_search, problem):
    from epistat import core

    project, cycle, scan = retrospective_search
    item = cycle["searches"][-1]
    entry = cycle["evidence"][-1]
    other = scan.parent / "same_day"
    raw = other / "source.json"
    second = core.json_read(scan / "summary.json")
    second["source_reports"][0].update(source="crossref", query="synthetic unrelated search")
    core.json_write(raw, {"synthetic": True, "abstract": "Different query."})
    core.json_write(other / "summary.json", second)
    core.json_write(other / "records.json", [])
    core.json_write(other / "manifest.json", {"kind": "idea_radar_scan", "artifacts": [
        {"path": name, "sha256": core.digest(other / name)} for name in ("summary.json", "records.json", raw.name)]})
    if problem == "query":
        item["query"] = "second unrelated query"
    elif problem == "database":
        item["database"] = "crossref"
    elif problem == "other_summary":
        item["scan_summary"].update(path="literature/same_day/summary.json", sha256=core.digest(other / "summary.json"),
                                    manifest_sha256=core.digest(other / "manifest.json"))
    elif problem == "other_raw":
        item.update(raw_path="literature/same_day/source.json", sha256=core.digest(raw))
    elif problem == "other_hit":
        item["result_evidence_ids"] = ["E1"]
    elif problem == "late_hit":
        entry.update(title="synthetic later result", url="https://example.invalid/later", doi=None)
    elif problem == "internal_hit":
        entry.update(lane="internal_prior_studies", url="local-project:example")
    elif problem == "covered_lanes":
        item["covered_lanes"] = ["peer_reviewed", "active_code", "internal_prior_studies"]
    elif problem == "lane":
        item["lane"] = "multi_lane"
    elif problem == "status":
        item.update(status="partial", gaps=["synthetic example"])
    elif problem == "missing_manifest":
        (scan / "manifest.json").unlink()
    elif problem == "records_drift":
        core.json_write(scan / "records.json", [])
    elif problem == "summary_only":
        item["scan_summary"] = {k: v for k, v in item["scan_summary"].items() if k in ("path", "sha256")}
    elif problem == "invalid_index":
        item["scan_summary"]["report_index"] = True
    elif problem == "manifest_digest":
        item["scan_summary"]["manifest_sha256"] = "a" * 64
    elif problem in ("stripped", "stripped_missing_manifest"):
        if problem == "stripped_missing_manifest":
            (scan / "manifest.json").unlink()
        for k in ("scan_summary", "as_of", "date_gap"):
            item.pop(k)
        item["date"] = cycle["as_of"]
        cycle["lane_coverage"]["peer_reviewed"]["search_ids"][-1] = "Snew"
        item["id"] = "Snew"
    elif problem == "conflicting_doi":
        entry["doi"] = "10.0000/synthetic-second"
    report = api.validate_cycle(project, "example", cycle)
    assert not report["ok"], problem
    assert any("scan" in e for e in report["errors"]), report["errors"]


def test_scan_distinct_evidence_id_and_supplementary_gaps(api, retrospective_search):
    project, cycle, _ = retrospective_search
    item = cycle["searches"][-1]
    item["gaps"].append("Scope limitation recorded during independent abstract review")
    # An enriched abstract and a different URL can describe the same retained DOI.
    cycle["evidence"][-1].update(title="Synthetic title after reading", url="https://example.invalid/resolved")
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"] and result["scientific_approval"] == "none", result["errors"]


def test_scan_rechecks_each_source_and_result_without_losing_deduplication(api, bundle_v2):
    from epistat import core, idea_radar

    project, cycle = bundle_v2
    study = project / "studies/example"
    scan = study / "literature/retrieved"
    rows = []
    files = []
    for db, status, gaps in (("pubmed", "complete", []), ("openalex", "partial", ["truncated"]),
                             ("arxiv", "failed", ["unavailable"]), ("github", "complete", [])):
        report = {"source": db, "status": status, "query": "synthetic question", "gaps": gaps,
                  "lane": "multi_lane", "raw_responses": []}
        if status != "failed":
            rel = "raw/" + db + ".json"
            files.append(rel)
            report["raw_responses"] = [rel]
            core.json_write(scan / rel, {"synthetic": db})
        rows.append(report)
    core.json_write(scan / "summary.json", {"as_of": "2026-11-22", "started_at": "2026-11-22T05:21:00+00:00",
                                           "source_reports": rows})
    # Build an actual deduplicated result, retaining each source instead of supplying only a merged row.
    observations = [idea_radar._make_record(
        source=db, lane="peer_reviewed", title="Deduplicated synthetic example", year=2026,
        published_date="2026-10-10", updated_date="", abstract="synthetic", doi="10.0000/synthetic",
        url="https://example.invalid/synthetic", raw_artifact={"source": db, "raw_path": "raw/" + db + ".json",
                                                             "sha256": core.digest(scan / "raw" / (db + ".json"))})
        for db in ("pubmed", "openalex")]
    core.json_write(scan / "records.json", idea_radar._deduplicate_records(observations, date(2026, 11, 22), 24))
    core.json_write(scan / "manifest.json", {"kind": "idea_radar_scan", "artifacts": [
        {"path": name, "sha256": core.digest(scan / name)} for name in ["summary.json", "records.json", *files]]})
    draft = idea_radar.export_evidence_draft([scan], study / "draft", study_dir=study, project_root=project)
    hit, = draft["evidence"]
    assert [x["result_evidence_ids"] for x in draft["searches"]] == [["E001"], ["E001"], [], []]
    hit.update(source_location="synthetic fixture", reading_scope="abstract", supported_claim="test only")
    cycle["evidence"].append(hit)
    cycle["searches"].extend(draft["searches"])
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"], result["errors"]
    assert result["scientific_approval"] == "none"
    alternate = deepcopy(cycle)
    alternate["evidence"][-1].update(snapshot_path="literature/retrieved/raw/openalex.json",
                                      sha256=core.digest(scan / "raw/openalex.json"))
    assert api.validate_cycle(project, "example", alternate)["ok"]
    alternate["searches"][2]["result_evidence_ids"] = []
    assert not api.validate_cycle(project, "example", alternate)["ok"]
    for i, changes in ((1, {"gaps": ["unrelated reason"]}), (1, {"status": "complete"}),
                       (2, {"result_evidence_ids": ["E001"]}), (3, {"result_evidence_ids": ["E001"]})):
        invalid = deepcopy(cycle)
        invalid["searches"][1 + i].update(changes)
        assert not api.validate_cycle(project, "example", invalid)["ok"]
    wrong = deepcopy(cycle)
    wrong["searches"][1]["scan_summary"]["report_index"] = 2
    assert not api.validate_cycle(project, "example", wrong)["ok"]


def test_scan_validation_does_not_accept_relabelled_manual_evidence(api, bundle_v2):
    project, cycle = bundle_v2
    changed = deepcopy(cycle)
    changed["evidence"][0]["url"] = "local-project:studies/example/protocol/project_context.md"
    assert not api.validate_cycle(project, "example", changed)["ok"]
    changed = deepcopy(cycle)
    bad = deepcopy(changed["searches"][0])
    bad.update(id="S2", status="failed", gaps=["no response"])
    changed["searches"].append(bad)
    assert not api.validate_cycle(project, "example", changed)["ok"]


def test_scan_internal_link_needs_exact_named_scope(api, bundle_v2):
    from epistat import core, idea_radar

    project, cycle = bundle_v2
    study = project / "studies/example"
    previous = project / "studies/other/protocol/project_context.md"
    previous.parent.mkdir(parents=True)
    previous.write_text("# Synthetic earlier study\nSynthetic material only.", encoding="utf-8")
    found, source = idea_radar._scan_local_studies(project, "synthetic", compare_studies=["other"])
    scan = study / "literature/internal"
    core.json_write(scan / "summary.json", {"as_of": "2026-11-22", "started_at": "2026-11-22T00:03:00+08:00",
                                           "source_reports": [source]})
    core.json_write(scan / "records.json", found)
    core.json_write(scan / "manifest.json", {"kind": "idea_radar_scan", "artifacts": [
        {"path": name, "sha256": core.digest(scan / name)} for name in ("summary.json", "records.json")]})
    draft = idea_radar.export_evidence_draft([scan], study / "draft", study_dir=study,
                                             project_root=project, compare_studies=["other"])
    hit, = draft["evidence"]
    assert hit["lane"] == "internal_prior_studies" and hit["metadata_status"] == "UNVERIFIED"
    hit.update(source_location="internal fixture", reading_scope="scoped_fulltext", supported_claim="scope only")
    cycle["evidence"].append(hit)
    cycle["searches"].extend(draft["searches"])
    previous.unlink()  # Validation must use only the retained report, without reopening the other project.
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"] and result["scientific_approval"] == "none", result["errors"]
    hit["url"] = hit["url"].replace("/other/", "/unrelated/")
    assert not api.validate_cycle(project, "example", cycle)["ok"]


@pytest.mark.parametrize("role", [
    "manuscript/draft.md", "protocol/project_context.md", "unrelated/summary.json", "literature/retrieved/summary.json",
    "literature/retrieved/manifest.json", "literature/other-response.json", "workflow/dry/result.json", "runs/source.txt",
])
def test_external_hit_cannot_point_to_an_unrelated_snapshot(api, retrospective_search, role):
    from epistat import core

    project, cycle, _ = retrospective_search
    path = project / "studies/example" / role
    if not path.exists():
        core.json_write(path, {"text": "Different local source"})
    hit = cycle["evidence"][-1]
    hit.update(snapshot_path=role, sha256=core.digest(path))
    report = api.validate_cycle(project, "example", cycle)
    assert not report["ok"] and any("snapshot" in s for s in report["errors"])


def test_registered_reading_is_separate_from_the_imported_result(api, retrospective_search):
    from epistat import core

    project, cycle, _ = retrospective_search
    study = project / "studies/example"
    hit = cycle["evidence"][-1]
    hit["reading_scope"] = "scoped_fulltext"
    assert not api.validate_cycle(project, "example", cycle)["ok"]
    core.json_write(study / "literature/records.json", [{"source_id": "synthetic", "doi": hit["doi"]}])
    fake = b"%PDF-1.7\nSynthetic identity fixture only"
    import hashlib
    digest = hashlib.sha256(fake).hexdigest()
    file = study / "literature/documents/objects" / digest / "original.pdf"
    file.parent.mkdir(parents=True)
    file.write_bytes(fake)
    associations = study / "literature/attachments.json"
    core.json_write(associations, {"schema_version": 1, "documents": [{
        "document_id": digest, "source_id": "synthetic", "visibility": "study", "format": "pdf",
        "original_sha256": digest}]})
    reading = {"source_id": "synthetic", "path": file.relative_to(study).as_posix(), "sha256": digest}
    hit["reading_snapshot"] = reading
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"] and result["scientific_approval"] == "none", result["errors"]
    for fields in ({"path": hit["snapshot_path"], "sha256": hit["sha256"]}, {"source_id": "wrong"}):
        hit["reading_snapshot"] = {**reading, **fields}
        assert not api.validate_cycle(project, "example", cycle)["ok"]
    hit["reading_snapshot"] = reading
    core.json_write(study / "literature/records.json", [{"source_id": "synthetic", "doi": "10.0000/other"}])
    assert not api.validate_cycle(project, "example", cycle)["ok"]


def test_earlier_idea_schema_requires_the_original_external_source(api, bundle):
    from epistat import core, idea_radar

    project, cycle, _ = bundle
    study = project / "studies/example"
    scan = study / "literature/pubmed"
    raw = scan / "raw/a.json"
    core.json_write(raw, {"synthetic": True})
    core.json_write(scan / "summary.json", {"as_of": "2026-11-07", "started_at": "2026-11-07T13:04:00+08:00",
        "source_reports": [{"source": "pubmed", "query": "earlier fixture", "status": "complete",
                             "lane": "peer_reviewed", "primary_raw_response": "raw/a.json"}]})
    core.json_write(scan / "records.json", [{"sources": ["pubmed"], "title": "Earlier synthetic result",
        "record_id": "one", "lane": "peer_reviewed", "year": 2024, "url": "https://example.invalid/earlier",
        "pmid": "123", "raw_artifacts": [{"source": "pubmed", "raw_path": "raw/a.json", "sha256": core.digest(raw)}]}])
    core.json_write(scan / "manifest.json", {"kind": "idea_radar_scan", "artifacts": [
        {"path": name, "sha256": core.digest(scan / name)} for name in ("summary.json", "records.json", "raw/a.json")]})
    draft = idea_radar.export_evidence_draft([scan], study / "draft_v1", study_dir=study, project_root=project)
    hit, = draft["evidence"]
    hit.update(id="E1", source_location="fixture only", reading_scope="abstract", supported_claim="test only")
    search, = draft["searches"]
    search.update(id="S1", result_evidence_ids=["E1"])
    cycle.update(searches=[search], evidence=[hit])
    report = api.validate_cycle(project, "example", cycle)
    assert report["ok"] and report["scientific_approval"] == "none", report["errors"]
    hit.update(snapshot_path="abstract.txt", sha256=core.digest(study / "abstract.txt"))
    assert not api.validate_cycle(project, "example", cycle)["ok"]


def test_unobserved_publication_number_cannot_be_added_to_a_real_link(api, retrospective_search):
    project, cycle, _ = retrospective_search
    hit = cycle["evidence"][-1]
    assert hit["doi"] and not hit.get("pmid")
    hit.update(pmid="99999999")
    report = api.validate_cycle(project, "example", cycle)
    assert not report["ok"] and any("identifier" in issue for issue in report["errors"])


def test_a_claimed_link_cannot_join_two_disconnected_identifiers(api, retrospective_search):
    from epistat import core, idea_radar

    project, cycle, _ = retrospective_search
    study = project / "studies/example"
    other = study / "literature/only_pmid"
    source = other / "response.json"
    core.json_write(source, {"synthetic": True, "pmid": "221"})
    core.json_write(other / "summary.json", {"as_of": "2026-11-22", "started_at": "2026-11-22T00:00:00+08:00",
        "source_reports": [{"source": "openalex", "query": "synthetic", "status": "complete", "lane": "peer_reviewed",
                             "primary_raw_response": "response.json"}]})
    core.json_write(other / "records.json", [{"title": "Another synthetic result", "sources": ["openalex"],
        "record_id": "other", "lane": "peer_reviewed", "year": 2026, "url": "https://example.invalid/other",
        "pmid": "221", "raw_artifacts": [{"source": "openalex", "raw_path": source.name, "sha256": core.digest(source)}]}])
    core.json_write(other / "manifest.json", {"kind": "idea_radar_scan", "artifacts": [
        {"path": name, "sha256": core.digest(other / name)} for name in ("summary.json", "records.json", source.name)]})
    draft = idea_radar.export_evidence_draft([other], study / "draft_2", study_dir=study, project_root=project)
    search = draft["searches"][0]
    search["result_evidence_ids"] = ["E2"]
    cycle["searches"].append(search)
    cycle["evidence"][-1].update(pmid="221")
    report = api.validate_cycle(project, "example", cycle)
    assert not report["ok"] and any("identifier" in issue for issue in report["errors"])


def _fixture_original(project, study, hit, records, visibility):
    """Local registration fixtures exercise identity only, without a document parser or reader."""
    import hashlib
    from epistat import core

    body = b"%PDF-1.7\nSynthetic reading registration."
    digest = hashlib.sha256(body).hexdigest()
    folder = project / "library" if visibility == "public" else study / "literature/documents"
    original = folder / "objects" / digest / "original.pdf"
    original.parent.mkdir(parents=True, exist_ok=True)
    original.write_bytes(body)
    core.json_write(study / "literature/attachments.json", {"schema_version": 1, "documents": [{
        "document_id": digest, "source_id": "article", "visibility": visibility,
        "format": "pdf", "original_sha256": digest}]})
    core.json_write(study / "literature/records.json", [dict(r, source_id="article") for r in records])
    hit.update(reading_scope="scoped_fulltext", source_location="Synthetic identity test, p.1",
               supported_claim="Synthetic fixture only", reading_snapshot={
                   "path": str(original), "source_id": "article", "sha256": digest})


@pytest.mark.parametrize("case,accepted", [
    ("hidden_doi", False), ("hidden_pmid", False), ("edited_url", False), ("nct_conflict", False),
    ("duplicate_registry_conflict", False), ("same_doi_new_url", True), ("original_url", True),
    ("same_nct_new_url", True), ("same_pmid_new_url", True), ("shared_public_original", True),
    ("disjoint_numbers", False), ("substituted_registry_number", False), ("matching_sparse", True),
])
def test_reading_is_verified_against_observations_not_edited_draft(api, bundle_v2, case, accepted):
    from epistat import core, idea_radar

    project, cycle = bundle_v2
    study = project / "studies/example"
    scan = study / "literature/fixture"
    original_url = "https://example.invalid/original"
    other_url = "https://example.invalid/new-access"
    stable = {"doi": "10.9999/early", "pmid": "123456"}
    registered = [{"doi": "https://doi.org/10.9999/EARLY", "url": other_url}]
    edits = {}
    if case == "hidden_doi":
        edits = {"doi": None}
        registered = [{"doi": "10.9999/unrelated", "pmid": "123456", "url": original_url}]
    elif case == "hidden_pmid":
        edits = {"pmid": None}
        registered = [{"doi": "10.9999/early", "pmid": "000", "url": other_url}]
    elif case in ("edited_url", "disjoint_numbers"):
        stable = {"doi": "10.9999/early"}
        edits = {"url": other_url}
        registered = [{"pmid": "999", "url": other_url if case == "edited_url" else original_url}]
    elif case in ("nct_conflict", "same_nct_new_url", "duplicate_registry_conflict"):
        stable = {"nct_id": "NCT00010001"}
        good = {"nct_id": "NCT00010001", "url": other_url}
        bad = {"nct_id": "NCT00010002", "url": original_url}
        registered = [good] if case == "same_nct_new_url" else [bad, good] if case == "duplicate_registry_conflict" else [bad]
    elif case == "original_url":
        stable = {}
        registered = [{"url": original_url}]
    elif case == "substituted_registry_number":
        stable["nct_id"] = "NCT00010001"
        edits = {"nct_id": None}
        registered = [{"doi": "10.9999/early", "nct_id": "NCT00010002", "url": original_url}]
    elif case == "matching_sparse":
        edits = {"doi": None}
    elif case == "same_pmid_new_url":
        registered = [{"pmid": "123456", "url": other_url}]
    core.json_write(scan / "raw.json", {"synthetic": True, **stable})
    core.json_write(scan / "summary.json", {"as_of": "2026-11-22", "started_at": "2026-11-22T05:21:00+00:00",
        "source_reports": [{"source": "openalex", "status": "complete", "query": "synthetic",
                             "lane": "multi_lane", "primary_raw_response": "raw.json"}]})
    core.json_write(scan / "records.json", [{"record_id": "one", "title": "Example source record for reading",
        "year": 2026, "url": original_url, "lane": "peer_reviewed", "sources": ["openalex"], **stable,
        "raw_artifacts": [{"source": "openalex", "raw_path": "raw.json", "sha256": core.digest(scan / "raw.json")}]}])
    core.json_write(scan / "manifest.json", {"kind": "idea_radar_scan", "artifacts": [
        {"path": name, "sha256": core.digest(scan / name)} for name in ("summary.json", "records.json", "raw.json")]})
    draft = idea_radar.export_evidence_draft([scan], study / "draft", study_dir=study, project_root=project)
    hit, = draft["evidence"]
    hit.update(edits)
    _fixture_original(project, study, hit, registered, "public" if case == "shared_public_original" else "study")
    cycle["evidence"].append(hit)
    cycle["searches"].extend(draft["searches"])
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"] is accepted, result["errors"]
    assert result["scientific_approval"] == "none"
    if not accepted:
        assert any("reading snapshot" in e for e in result["errors"]), result["errors"]


@pytest.mark.parametrize("field,first,second", [
    ("doi", "10.9999/a", "10.9999/b"), ("pmid", "112", "113"), ("nct_id", "NCT00010001", "NCT00010002"),
    ("arxiv_id", "2412.12345", "2412.12346"), ("osf_id", "abc12", "abc13"),
    ("nih_project_num", "1R01ZZ000000-01", "1R01ZZ000000-02"),
    ("repo_full_name", "synthetic/package", "synthetic/other"), ("r_package", "methodA", "methodB"),
])
def test_reading_cannot_discard_a_conflict_even_when_another_key_matches(field, first, second):
    from epistat.idea_radar import verify_reading_identity

    shared = {"pmid": "123456"} if field == "doi" else {"doi": "10.9999/shared"}
    observed = [{**shared, "url": "https://example.invalid/shared"}, {**shared, field: first}]
    registered = [{**shared, "url": "https://example.invalid/new", field: first}]
    verify_reading_identity(observed, registered, allow_original_url=True)
    contradictory = [{**shared, field: second, "url": "https://example.invalid/shared"}]
    for rows in (contradictory, contradictory + registered, registered + contradictory):
        with pytest.raises(ValueError):
            verify_reading_identity(observed, rows, allow_original_url=True)


@pytest.mark.parametrize("alternate_first", [False, True])
def test_reading_uses_all_original_hits_in_either_order(api, retrospective_search, alternate_first):
    from epistat import core, idea_radar

    project, cycle, _ = retrospective_search
    hit = cycle["evidence"][-1]
    assert hit["doi"] and not hit.get("pmid")
    study = project / "studies/example"
    other = study / "literature/secondary"
    raw = other / "alternate.json"
    core.json_write(raw, {"synthetic": True, "pmid": "221", "doi": hit["doi"]})
    core.json_write(other / "summary.json", {"as_of": "2026-11-22", "started_at": "2026-11-22T00:00:00+08:00",
        "source_reports": [{"source": "openalex", "query": "second synthetic", "status": "complete",
                             "lane": "peer_reviewed", "primary_raw_response": raw.name}]})
    core.json_write(other / "records.json", [{"title": "Same work with a verified second key", "sources": ["openalex"],
        "record_id": "other", "lane": "peer_reviewed", "year": 2026, "url": "https://example.invalid/other", "doi": hit["doi"],
        "pmid": "221", "raw_artifacts": [{"source": "openalex", "raw_path": raw.name, "sha256": core.digest(raw)}]}])
    core.json_write(other / "manifest.json", {"kind": "idea_radar_scan", "artifacts": [
        {"path": name, "sha256": core.digest(other / name)} for name in ("summary.json", "records.json", raw.name)]})
    draft = idea_radar.export_evidence_draft([other], study / "alternate", study_dir=study, project_root=project)
    search, = draft["searches"]
    search.update(result_evidence_ids=[hit["id"]])
    cycle["searches"].insert(1 if alternate_first else 2, search)
    _fixture_original(project, study, hit, [{"pmid": "221"}], "study")
    good = api.validate_cycle(project, "example", cycle)
    assert good["ok"] and good["scientific_approval"] == "none", good["errors"]
    core.json_write(study / "literature/records.json", [{"source_id": "article", "pmid": "222", "doi": hit["doi"]}])
    bad = api.validate_cycle(project, "example", cycle)
    assert not bad["ok"] and any("reading snapshot" in e for e in bad["errors"])



def test_named_cycle_has_no_implicit_fallback(tmp_path):
    skills = module("research_skills")
    study = tmp_path / "studies/example"
    cycle = study / "protocol/idea_cycles/fixed"
    cycle.mkdir(parents=True)
    stage = dict(title="Idea", goal="Synthetic only", sources=[], deliverables=[], checks=[])
    manifest = dict(sources=[], stages={"idea": stage}, project_policy=[])
    (tmp_path / "config").mkdir()
    (tmp_path / "config/research_skills.json").write_text(json.dumps(manifest))
    (cycle / "initial_pool.json").write_text("{}")
    path = skills.route(tmp_path, manifest, "idea", "example", cycle="fixed")
    packet = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert packet["idea_cycle"] == "fixed" and packet["inputs"][0]["sha256"] == skills.sha256(cycle / "initial_pool.json")
    assert packet["execution_status"] == "planned"
    (study / "protocol/initial_pool.json").write_text('{"older":true}')
    for tag in ("fixed", "missing", "../other"):
        with pytest.raises(ValueError):
            skills.route(tmp_path, manifest, "idea", "example", cycle=tag)


def test_selection_and_cycle_validation_together(api, bundle_v2, monkeypatch):
    import shutil
    from epistat import selection, core
    project, cycle = bundle_v2
    study = project / "studies/example"
    folder = study / "protocol/idea_cycles/one"
    folder.mkdir(parents=True)
    (project / "scripts").mkdir()
    shutil.copy2(api.__file__, project / "scripts/research_ideas.py")
    monkeypatch.setattr(core, "ROOT", project)
    shutil.copy2(study / "initial_pool_v2.json", folder / "initial_pool.json")
    cycle["baseline_binding"]["path"] = "protocol/idea_cycles/one/initial_pool.json"
    c = cycle["candidates"][0]
    c["contribution"] = {k: "synthetic option " + k for k in (
        "decision", "alternative", "prediction", "counterprediction", "derivation",
        "if_supported", "if_opposite", "if_near_zero", "if_uncertain", "precision_basis")}
    c["contribution"].update(kind="extension", already_answered=False, all_results_equivalent=False)
    cycle["candidates"][1]["decision"] = "hold"
    cycle["exploration"] = dict(can_change_choice=False, basis="synthetic boundary reached")
    cycle["evidence"][0]["reading_scope"] = "fulltext"
    ref = dict(decision="accept", unresolved=[], strongest_objection="measurement",
               value_basis="relevant limitation", source_location="test location", design_limits="selection")
    review = dict(context="independent", reviewer="fixture", snapshot=selection.snapshot(cycle),
                  judgments={"C1": ref})
    core.json_write(study / "synthetic.json", review)
    cycle["independent_review"] = dict(status="completed", reviewer="fixture", artifact_path="synthetic.json",
                                       sha256=core.digest(study / "synthetic.json"))
    core.json_write(folder / "cycle_final.json", cycle)
    result = api.validate_cycle(project, "example", cycle)
    assert result["ok"], result["errors"]
    assert selection.assess(study, "one")["eligible"] == ["C1"]
    cycle["exploration"]["basis"] = "changed"
    core.json_write(folder / "cycle_final.json", cycle)
    assert selection.assess(study, "one")["eligible"] == []
