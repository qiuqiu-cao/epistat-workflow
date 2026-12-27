"""Observable identity, context, fixed-snapshot and capability boundaries."""
from __future__ import annotations

import copy
import importlib.util
import itertools
import json
from pathlib import Path
import sys

import pytest

from epistat import core, evidence, exports, tasks
from epistat.evidence_snapshot import create_snapshot, validate_snapshot, _fs


@pytest.fixture
def study(tmp_path):
    root = tmp_path / "p"
    folder = root / "studies/example"
    folder.mkdir(parents=True)
    return folder


def write(study, relative, content):
    path = _fs(study / relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def bibliography(study, rows):
    path = write(study, "literature/records.json", json.dumps(rows))
    return exports._bibliography(study, {"bibliography": "literature/records.json"},
                               {"literature/records.json": core.digest(path)})


@pytest.mark.parametrize("identifier", [None, "", "   "])
def test_missing_identifiers_never_merge_different_sources(study, identifier):
    first = {"source_id": "a", "title": "First real title", "doi": identifier, "pmid": identifier, "fulltext_read": False}
    second = {"source_id": "b", "title": "Different real title", "doi": identifier, "pmid": identifier, "fulltext_read": True}
    sources, aliases = bibliography(study, [first, second])
    assert set(sources) == {"a", "b"}
    assert aliases == {"a": "a", "b": "b"}
    assert sources["a"]["fulltext_read"] is False


def test_omitted_identifiers_and_different_valid_identifiers_remain_distinct(study):
    rows = [{"source_id": "a", "title": "a"}, {"source_id": "b", "title": "b", "doi": "10.1/b", "pmid": 123}]
    sources, _ = bibliography(study, rows)
    assert len(sources) == 2


def test_real_duplicate_identity_alias_does_not_transfer_review_states(study):
    rows = [{"source_id": "a", "title": "Same Title", "doi": "10.1/ABC", "pmid": None, "fulltext_read": False},
            {"source_id": "b", "title": "Same title.", "doi": " 10.1/abc ", "pmid": "123", "fulltext_read": True}]
    sources, aliases = bibliography(study, rows)
    assert len(sources) == 1
    assert aliases["b"] == "a"
    assert sources["a"]["fulltext_read"] is False
    assert sources["a"]["pmid"] is None


@pytest.mark.parametrize("primary", ["doi", "pmid"])
@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
def test_alias_chain_rejects_conflicting_secondary_identifier_in_every_order(study, primary, order):
    secondary = "pmid" if primary == "doi" else "doi"
    shared = "10.1/shared" if primary == "doi" else "100"
    values = [None, "201" if secondary == "pmid" else "10.1/one", "202" if secondary == "pmid" else "10.1/two"]
    rows = [{"source_id": f"r{i}", "title": "Same title", primary: shared, secondary: value,
             "fulltext_read": i != 0} for i, value in enumerate(values)]
    with pytest.raises(ValueError, match=f"Conflicting {secondary.upper()}"):
        bibliography(study, [rows[i] for i in order])


@pytest.mark.parametrize("primary", ["doi", "pmid"])
@pytest.mark.parametrize("unknown", [None, "", "   ", "omitted"])
def test_alias_secondary_fact_can_resolve_later_alias_without_transferring_raw_state(study, primary, unknown):
    secondary = "pmid" if primary == "doi" else "doi"
    shared = "10.1/shared" if primary == "doi" else "100"
    supplied = "201" if secondary == "pmid" else "10.1/ONE"
    rows = [{"source_id": "first", "title": "Same title", primary: shared,
             "fulltext_read": False, "claim_supported": False},
            {"source_id": "alias1", "title": "Same title", primary: shared, secondary: supplied,
             "fulltext_read": True, "claim_supported": True},
            {"source_id": "alias2", "title": "Same title", secondary: supplied,
             "fulltext_read": True, "claim_supported": True}]
    if unknown != "omitted": rows[0][secondary] = unknown
    original = copy.deepcopy(rows[0])
    sources, aliases = bibliography(study, rows)
    assert sources == {"first": original}
    assert aliases == {"first": "first", "alias1": "first", "alias2": "first"}
    assert rows[0] == original


@pytest.mark.parametrize("kind", ["abstract", "bibliographic_metadata", "fulltext_excerpt"])
@pytest.mark.parametrize("path", [None, "", "   ", "omitted", 42, {}, "../literature/records.json",
                                "literature/../protocol/internal.md", "literature//records.json", "literature/records.json\n",
                                "unregistered/records.json", "PUBLIC:/original.pdf", "ATTACHMENT:id/parse.json"])
def test_external_class_needs_usable_known_source_provenance(study, monkeypatch, kind, path):
    hit = {"evidence_class": kind, "claim_supported": False}
    if path != "omitted": hit["path"] = path
    before = copy.deepcopy(hit)
    monkeypatch.setattr(evidence, "search_index", lambda *a, **k: {"hits": [hit]})
    value = evidence.context_packet(study, "anything")
    assert value["literature_evidence"] == []
    assert value["author_working_material"] == [before]
    assert hit == before


@pytest.mark.parametrize("path", ["literature/records.json", "literature/fulltext/article.xml", "PUBLIC:registered-id/original.pdf",
                                "ATTACHMENT:registered-id/original.docx"])
def test_known_source_paths_keep_external_status_without_upgrading_reading(study, monkeypatch, path):
    hit = {"evidence_class": "fulltext_excerpt", "path": path,
           "verification": {"fulltext_read": False, "claim_supported": False}}
    before = copy.deepcopy(hit)
    monkeypatch.setattr(evidence, "search_index", lambda *a, **k: {"hits": [hit]})
    value = evidence.context_packet(study, "anything")
    assert value["literature_evidence"] == [before]
    assert value["author_working_material"] == []
    assert hit == before


@pytest.mark.parametrize("mutation", ["title", "doi", "pmid", "bridge", "source_id", "alias"])
def test_true_bibliography_conflicts_still_reject(study, mutation):
    rows = [{"source_id": "a", "title": "Same", "doi": "10.1/a", "pmid": "1"}]
    if mutation == "title":
        rows.append({"source_id": "b", "title": "Different", "doi": "10.1/a"})
    elif mutation == "doi":
        rows.append({"source_id": "b", "title": "Same", "doi": "10.1/b", "pmid": "1"})
    elif mutation == "pmid":
        rows.append({"source_id": "b", "title": "Same", "doi": "10.1/a", "pmid": "2"})
    elif mutation == "bridge":
        rows += [{"source_id": "b", "title": "Other", "doi": "10.1/b", "pmid": "2"},
                 {"source_id": "c", "title": "Same", "doi": "10.1/a", "pmid": "2"}]
    elif mutation == "source_id":
        rows.append({"source_id": "a", "title": "Changed"})
    else:
        rows[0]["aliases"] = ["shared"]
        rows.append({"source_id": "b", "title": "Different", "aliases": ["shared"]})
    with pytest.raises(ValueError):
        bibliography(study, rows)


def test_actual_nine_source_book_works_without_removing_null_keys():
    # Read-only historical artifact; no state or content is copied back.
    source = Path(__file__).resolve().parents[1] / "validation_inputs/legacy_book.json"
    rows = json.loads(source.read_text(encoding="utf-8"))
    assert len(rows) == 9
    library = source.parent
    sources, _ = exports._bibliography(library, {"bibliography": source.name}, {source.name: core.digest(source)})
    assert len(sources) == 9
    assert sum("doi" in row and row["doi"] is None for row in rows) > 0


@pytest.mark.parametrize("kind,path", [
    ("IMPLEMENTATION_VALIDATION", "manuscript/claim_evidence.csv"),
    ("UNKNOWN_INTERNAL_CLASS", "manuscript/claim_evidence.csv"),
    ("unexpected", "literature/unknown.json"),
    (None, "literature/unknown.json"),
    ("fulltext_excerpt", "manuscript/claim_evidence.csv"),
    ("abstract", "literature/claim_support.csv"),
    ("local_claim_record", "literature/records.json"),
])
def test_internal_and_unknown_context_never_become_external(study, monkeypatch, kind, path):
    hit = {"evidence_class": kind, "path": path, "claim_supported": False}
    monkeypatch.setattr(evidence, "search_index", lambda *a, **k: {"hits": [hit], "retrieval_is_not_verification": True})
    value = evidence.context_packet(study, "anything")
    assert value["literature_evidence"] == []
    assert value["author_working_material"] == [hit]
    assert hit["claim_supported"] is False


def test_context_preserves_external_source_and_result_separation(study, monkeypatch):
    classes = ["abstract", "bibliographic_metadata", "fulltext_excerpt", "DEMONSTRATION", "FORMAL_RUN_REPORT"]
    hits = [{"evidence_class": kind, "path": "literature/records.json" if index < 3 else "runs/run/report/report.md",
             "source_id": "RUN:run" if index >= 3 else "source"}
            for index, kind in enumerate(classes)]
    monkeypatch.setattr(evidence, "search_index", lambda *a, **k: {"hits": hits})
    result = evidence.context_packet(study, "anything")
    assert result["literature_evidence"] == hits[:3]
    assert result["result_evidence"] == hits[3:]
    assert result["author_working_material"] == []


def test_actual_lexical_index_unknown_local_csv_class_is_internal(study):
    write(study, "manuscript/claim_evidence.csv", "source_id,claim,evidence_class\nLOCAL:validation,ValidationSentinel,IMPLEMENTATION_VALIDATION\nLOCAL:new,UnknownSentinel,UNKNOWN_INTERNAL_CLASS\n")
    result = evidence.build_index(study)
    assert result["status"] == "ready"
    for query in ("ValidationSentinel", "UnknownSentinel"):
        context = evidence.context_packet(study, query, mode="lexical")
        assert context["hit_count"] == 1
        assert context["literature_evidence"] == []
        assert len(context["author_working_material"]) == 1


def selection(study, relative="protocol/source.md", role="protocol", location="section 1"):
    path = write(study, relative, "original evidence")
    return {"path": relative, "sha256": core.digest(path), "evidence_role": role, "location": location}


def test_snapshot_repeated_identical_selection_is_stable_and_does_not_upgrade(study):
    row = selection(study)
    first = create_snapshot(study, [row])
    second = create_snapshot(study, [row])
    assert first == second
    assert first["scientific_review_status"] == "UNVERIFIED"
    assert first["completion_effect"] == "none"
    assert len(first["inputs"]) == 2
    assert all("latest.json" not in path for path in first["inputs"])


def test_snapshot_source_change_retains_old_bytes_and_creates_new_identity(study):
    row = selection(study)
    old = create_snapshot(study, [row])
    write(study, row["path"], "new evidence")
    assert validate_snapshot(study, old["snapshot_receipt"]) == old
    with pytest.raises(ValueError, match="changed"):
        create_snapshot(study, [row])
    row["sha256"] = core.digest(study / row["path"])
    new = create_snapshot(study, [row])
    assert new["snapshot_id"] != old["snapshot_id"]
    assert validate_snapshot(study, old["snapshot_receipt"]) == old


@pytest.mark.parametrize("mutation", ["object", "location", "role", "state", "copied_path", "study"])
def test_snapshot_tampering_never_passes_validation(study, mutation):
    result = create_snapshot(study, [selection(study)])
    path = _fs(study / result["snapshot_receipt"])
    value = json.loads(path.read_text(encoding="utf-8"))
    if mutation == "object":
        _fs(study / value["files"][0]["snapshot_path"]).write_text("corrupted")
    else:
        if mutation == "location":
            value["selections"][0]["location"] = "rewritten"
        elif mutation == "role":
            value["files"][0]["evidence_role"] = "external_literature"
        elif mutation == "state":
            value["scientific_review_status"] = "accepted"
        elif mutation == "study":
            value["study_id"] = "other"
        else:
            value["files"][0]["snapshot_path"] = "../../escape"
        path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError):
        validate_snapshot(study, result["snapshot_receipt"])


@pytest.mark.parametrize("relative", ["knowledge/latest.json", "literature/attachments.json", "workflow/latest.json", "workflow/tasks/ledger.json", "data/raw/persons.csv", "data/processed/persons.csv", "../escape", "a/../escape"])
def test_snapshot_rejects_volatile_participant_and_traversal_inputs(study, relative):
    row = {"path": relative, "sha256": "a" * 64, "evidence_role": "protocol", "location": "1"}
    with pytest.raises(ValueError):
        create_snapshot(study, [row])


def test_snapshot_task_v1_binding_survives_latest_rebuild_but_not_copy_tamper(study, monkeypatch):
    study = _fs(study)
    monkeypatch.setattr(core, "ROOT", study.parents[1])
    snapshot = create_snapshot(study, [selection(study)])
    target = write(study, "protocol/result.md", "old")
    spec = {"id": "fixed", "role": "literature", "goal": "Use actual fixed evidence", "depends_on": [],
            "inputs": snapshot["inputs"], "targets": ["protocol/result.md"], "acceptance": ["Fixed bytes independently checked"]}
    tasks.plan_tasks(study, [spec])
    ledger = tasks.task_start(study, "fixed", "author")
    output = Path(ledger["tasks"]["fixed"]["attempts"][-1]["output_dir"])
    (output / "candidate.md").write_text("reviewed fixture")
    tasks.task_submit(study, "fixed", "author", [{"path": "candidate.md", "target": "protocol/result.md"}], ["Read frozen input"])
    tasks.task_review(study, "fixed", "independent-fixture", "accept", [{"criterion": "Fixed bytes independently checked", "passed": True, "evidence": "Fixture checksum"}], coordinator="current_codex")
    before = json.loads((study / "workflow/tasks/ledger.json").read_text())
    write(study, "knowledge/latest.json", '{"build": "different-index"}')
    write(study, "literature/attachments.json", '{"documents": []}')
    write(study, "protocol/source.md", "changed original source")
    after = tasks.task_status(study, refresh=True)
    assert after["schema_version"] == before["schema_version"] == 1
    assert after["tasks"]["fixed"]["state"] == "accepted"
    assert target.read_text() == "reviewed fixture"
    copied = next(path for path in snapshot["inputs"] if "/files/" in path)
    (study / copied).write_text("tampered copied evidence")
    assert tasks.task_status(study, refresh=True)["tasks"]["fixed"]["state"] == "stale"


def test_snapshot_task_remains_accepted_after_successful_real_index_rebuild(study, monkeypatch):
    # Keep SQLite's URI on a normal path and the longer v1 task file operations
    # on a Windows extended path. No index or task implementation is mocked.
    task_study = _fs(study)
    monkeypatch.setattr(core, "ROOT", task_study.parents[1])
    write(study, "literature/records.json", json.dumps([{"source_id": "s1", "title": "Original", "abstract": "FirstSentinel"}]))
    assert evidence.build_index(study)["status"] == "ready"
    assert evidence.context_packet(study, "FirstSentinel", mode="lexical")["literature_evidence"]
    old_index = core.digest(study / "knowledge/latest.json")
    snapshot = create_snapshot(task_study, [selection(task_study)])
    target = write(task_study, "protocol/result.md", "old")
    spec = {"id": "fixed", "role": "literature", "goal": "Use actual fixed evidence", "depends_on": [],
            "inputs": snapshot["inputs"], "targets": ["protocol/result.md"], "acceptance": ["Fixed bytes checked"]}
    tasks.plan_tasks(task_study, [spec])
    ledger = tasks.task_start(task_study, "fixed", "author")
    output = Path(ledger["tasks"]["fixed"]["attempts"][-1]["output_dir"])
    (output / "candidate.md").write_text("accepted local fixture")
    tasks.task_submit(task_study, "fixed", "author", [{"path": "candidate.md", "target": "protocol/result.md"}], ["Read fixed bytes"])
    tasks.task_review(task_study, "fixed", "independent-fixture", "accept", [{"criterion": "Fixed bytes checked", "passed": True,
                      "evidence": "Actual local fixture bytes"}], coordinator="current_codex")
    write(study, "literature/records.json", json.dumps([{"source_id": "s2", "title": "Replacement", "abstract": "SecondSentinel"}]))
    assert evidence.build_index(study)["status"] == "ready"
    assert core.digest(study / "knowledge/latest.json") != old_index
    context = evidence.context_packet(study, "SecondSentinel", mode="lexical")
    assert context["literature_evidence"] and context["literature_evidence"][0]["source_id"] == "s2"
    write(study, "protocol/source.md", "changed original")
    assert validate_snapshot(task_study, snapshot["snapshot_receipt"]) == snapshot
    assert tasks.task_status(task_study, refresh=True)["tasks"]["fixed"]["state"] == "accepted"
    assert target.read_text() == "accepted local fixture"


@pytest.fixture(scope="module")
def capability_module():
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    sys.path.insert(0, str(scripts))
    spec = importlib.util.spec_from_file_location("capability_candidate", scripts / "research_capabilities.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("capability,template", [("idea-development", "contribution_card.json"), ("paper-quality", "paper_quality_evidence.json")])
def test_blank_templates_cannot_establish_completed_science(capability_module, capability, template):
    root = Path(__file__).resolve().parents[1]
    value = json.loads((root / "templates" / template).read_text(encoding="utf-8"))
    result = capability_module.check_capability(root, capability, value)
    assert result["gaps"]
    assert result["scientific_review_status"] == "UNVERIFIED"
    assert result["completion_effect"] == "none"


def test_quality_supported_verdict_requires_existing_bound_evidence(study, capability_module):
    root = study.parents[1]
    artifact = {"evaluations": [{"criterion": "verified criterion", "verdict": "supported", "consequence": "bound", "evidence": [], "unresolved": []}]}
    assert not capability_module.check_capability(root, "paper-quality", artifact)["structure_valid"]
    source = write(study, "protocol/source.md", "source")
    artifact["evaluations"][0]["evidence"] = [{"path": str(source), "sha256": core.digest(source), "location": "section 1"}]
    result = capability_module.check_capability(root, "paper-quality", artifact)
    assert result["structure_valid"]
    assert result["scientific_review_status"] == "UNVERIFIED"
    source.write_text("changed")
    assert not capability_module.check_capability(root, "paper-quality", artifact)["structure_valid"]


@pytest.mark.parametrize("identifier,stage", [("idea-development", "idea"), ("innovation-audit", "idea"), ("paper-quality", "review")])
def test_capability_routes_use_existing_stages_with_fingerprinted_workflow(capability_module, identifier, stage, monkeypatch, tmp_path):
    project = _fs(tmp_path / "routing")
    catalog_root = Path(__file__).resolve().parents[1]
    catalog = json.loads((catalog_root / "config/research_capabilities.json").read_text(encoding="utf-8"))
    item = catalog["capabilities"][identifier]
    assert item["stage"] == stage
    assert len(catalog["capabilities"]) == 11
    for relative in ["config/research_capabilities.json", "config/research_tools.json", item["workflow_reference"], *item["templates"]]:
        path = project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if relative == "config/research_tools.json":
            path.write_text("{}")
        else:
            path.write_bytes((catalog_root / relative).read_bytes())
    def fake_existing_route(selected_project, registry, selected_stage, selected_study, conditions):
        assert selected_stage == stage
        assert conditions == item["conditions"]
        folder = selected_project / "packet"
        folder.mkdir()
        (folder / "packet.json").write_text(json.dumps({"sources": [], "scientific_review_status": "UNVERIFIED", "execution_status": "planned"}))
        (folder / "packet.md").write_text("Actual existing-stage call fixture")
        return folder / "packet.md"
    monkeypatch.setattr(capability_module, "route", fake_existing_route)
    document = capability_module.capability_route(project, {}, catalog, identifier, "example")
    packet = json.loads(document.with_suffix(".json").read_text(encoding="utf-8"))
    assert packet["scientific_review_status"] == "UNVERIFIED"
    assert packet["execution_status"] == "planned"
    assert packet["capability"]["id"] == identifier
    assert all(Path(row["path"]).is_file() and core.digest(row["path"]) == row["sha256"] for row in packet["capability_resources"])
