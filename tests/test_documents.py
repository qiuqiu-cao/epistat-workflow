import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

from epistat import documents, workflow
from epistat.evidence import build_index, index_status, search_index


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "studies/a/literature").mkdir(parents=True)
    (root / "studies/b/literature").mkdir(parents=True)
    for name, sid in (("a", "OLD123"), ("b", "PMID123")):
        (root / f"studies/{name}/literature/records.json").write_text(json.dumps([
            {"source_id": sid, "doi": "10.1000/paper", "pmid": "123", "title": "Shared paper",
             "metadata_verified": True, "fulltext_fetched": name == "a", "source_location": "PDF page 2",
             "fulltext_read": name == "a", "claim_supported": name == "a"}]), encoding="utf-8")
    return root


@pytest.fixture
def parser(monkeypatch):
    def parse(*args):
        return {"status": "parsed", "segments": [
            {"text": "Shared weighted imputation evidence.", "location": "PDF page 2", "page": 2, "section": "Methods"}], "gaps": []}
    monkeypatch.setattr(documents, "parse_document", parse)


def original(project, content=b"%PDF-1.4\nfixture"):
    path = project / "paper.pdf"
    path.write_bytes(content)
    return path


def test_obtaining_an_attachment_is_independent_of_binding_a_reading(project, parser):
    study = project / "studies/b"
    f = original(project)
    documents.import_document(study, f, "PMID123", "study")
    count, records = workflow.literature_inventory(study)
    assert count["fulltext_downloaded"] == 1 and count["fulltext_read"] == 0
    assert records["PMID123"]["fulltext_fetched"] and not records["PMID123"]["claim_supported"]
    # A different version does not erase availability, and must never inherit the review.
    path = study / "literature/records.json"
    items = json.loads(path.read_text(encoding="utf8"))
    items[0].update(fulltext_sha256="b"*64, fulltext_read=True, claim_supported=True)
    path.write_text(json.dumps(items), encoding="utf8")
    count, records = workflow.literature_inventory(study)
    assert count["fulltext_downloaded"] == 1 and count["fulltext_read"] == 0
    assert not records["PMID123"]["claim_supported"]
    assert build_index(study)["status"] == "ready"
    hit = search_index(study, "weighted")["hits"][0]
    assert hit["verification"]["fulltext_fetched"] and not hit["fulltext_read"]


def test_public_original_dedup_aliases_and_study_review_isolation(project, parser):
    file = original(project)
    first = documents.import_document(project / "studies/a", file, "OLD123", "public")
    second = documents.import_document(project / "studies/b", file, "PMID123", "public")
    assert first["original"] == second["original"]
    assert first["binding"]["library_source_id"] == second["binding"]["library_source_id"]
    with sqlite3.connect(project / "library/catalog.sqlite3") as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1
        aliases = {x[0] for x in conn.execute("SELECT alias FROM aliases")}
        assert {"OLD123", "PMID123", "DOI:10.1000/paper"} <= aliases
        metadata = json.loads(conn.execute("SELECT metadata FROM sources").fetchone()[0])
        assert "fulltext_read" not in metadata
        assert "claim_supported" not in metadata
        assert "metadata_verified" not in metadata
    # An old declaration without a version cannot establish that this particular PDF was read.
    study = project / "studies/a"
    assert build_index(study)["status"] == "ready"
    unbound = search_index(study, "weighted")["hits"][0]
    assert unbound["verification"]["recorded_read"] and not unbound["fulltext_read"]
    assert not unbound["claim_supported"] and not unbound["source_claim_supported"]
    # Simulate a new, explicit review of that version in a alone. No change to the public library.
    path = study / "literature/records.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows[0].update(fulltext_sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                   fulltext_read=True, claim_supported=True, source_location="PDF page 2")
    path.write_text(json.dumps(rows), encoding="utf-8")
    for name, reviewed in (("a", True), ("b", False)):
        study = project / "studies" / name
        assert build_index(study)["status"] == "ready"
        hit = search_index(study, "weighted")["hits"][0]
        assert hit["fulltext_read"] is reviewed
        assert hit["claim_supported"] is reviewed
        assert hit["source_claim_supported"] is reviewed
        assert hit["claim_status"] is None
        assert hit["passage_verification"]["status"] == "unreviewed"
        assert hit["passage_verification"]["source_support_applies_to_all_passages"] is False
        assert hit["page"] == 2
        assert "PDF page 2" in hit["location"]
        assert hit["source_sha256"] == hashlib.sha256(file.read_bytes()).hexdigest()


def test_other_study_public_addition_does_not_stale_associated_index(project, parser):
    study = project / "studies/a"
    documents.import_document(study, original(project), "OLD123", "public")
    build_index(study)
    documents.import_document(project / "studies/b", original(project, b"%PDF-1.4\nother"), "PMID123", "public")
    assert index_status(study)["status"] == "ready"


def test_public_metadata_links_are_idempotent_and_do_not_share_review(project):
    study = project / "studies/a"
    linked = documents.link_public_sources(study)
    assert linked["sources"] == 1 and linked["review_state_shared"] is False
    initial = Path(linked["registry"]).read_bytes()
    documents.link_public_sources(study)
    assert Path(linked["registry"]).read_bytes() == initial
    build_index(study)
    documents.link_public_sources(project / "studies/b")
    assert index_status(study)["status"] == "ready"
    with sqlite3.connect(project / "library/catalog.sqlite3") as conn:
        assert "fulltext_read" not in json.loads(conn.execute("SELECT metadata FROM sources").fetchone()[0])


def test_same_local_source_name_in_different_studies_is_scoped(project):
    for name, doi, pmid in (("a", "10.1000/first", "111"), ("b", "10.1000/second", "222")):
        file = project / f"studies/{name}/literature/records.json"
        file.write_text(json.dumps([{"source_id": "S1", "doi": doi, "pmid": pmid, "title": name}]))
        documents.link_public_sources(project / "studies" / name)
    with sqlite3.connect(project / "library/catalog.sqlite3") as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM alias_scopes WHERE alias='S1'").fetchone()[0] == 2


def test_concurrent_public_import_publishes_complete_shared_original(project, parser):
    file = original(project, b"%PDF-1.4\n" + b"fixture" * 200000)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(documents.import_document, project / "studies" / name, file, sid, "public")
                   for name, sid in (("a", "OLD123"), ("b", "PMID123"))]
        results = [future.result() for future in futures]
    assert results[0]["original"] == results[1]["original"]
    assert Path(results[0]["original"]).read_bytes() == file.read_bytes()


def test_private_default_and_idempotent_binding(project, parser):
    study, file = project / "studies/a", original(project)
    first = documents.import_document(study, file, "10.1000/paper")
    second = documents.import_document(study, file, "OLD123")
    assert first["binding"] == second["binding"]
    assert Path(first["original"]).is_relative_to(study)
    assert not (project / "library").exists()
    assert len(json.loads((study / "literature/attachments.json").read_text())["documents"]) == 1
    with pytest.raises(ValueError, match="conflicts"):
        documents.import_document(study, file, "OLD123", "public")
    assert not (project / "library").exists()


def test_source_conflict_and_unregistered_are_rejected(project, parser):
    file = original(project)
    with pytest.raises(ValueError, match="not registered"):
        documents.import_document(project / "studies/a", file, "unknown", "public")
    documents.import_document(project / "studies/a", file, "OLD123", "public")
    rec = project / "studies/b/literature/records.json"
    values = json.loads(rec.read_text())
    values[0]["doi"] = "10.1000/conflict"
    rec.write_text(json.dumps(values), encoding="utf-8")
    with pytest.raises(ValueError, match="identifier conflict"):
        documents.import_document(project / "studies/b", file, "PMID123", "public")


def test_corrupt_original_refuses_reimport_and_index(project, parser):
    study = project / "studies/a"
    first = documents.import_document(study, original(project), "OLD123")
    Path(first["original"]).write_bytes(b"altered")
    with pytest.raises(ValueError, match="Immutable"):
        documents.import_document(study, project / "paper.pdf", "OLD123")
    assert build_index(study)["status"] == "failed"


def test_webpage_and_raw_participant_documents_are_rejected(project, parser):
    study = project / "studies/a"
    with pytest.raises(ValueError, match="not a PDF"):
        documents.import_document(study, original(project, b"<html>download failure</html>"), "OLD123")
    raw = study / "data/raw/participants.pdf"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"%PDF-1.4")
    with pytest.raises(ValueError, match="Participant"):
        documents.import_document(study, raw, "OLD123")


@pytest.mark.parametrize("kind", ["direct", "link", "directory"])
def test_manuscript_cannot_enter_public_library(project, parser, kind):
    study = project / "studies/a"
    original = study / "manuscript/private.pdf"
    original.parent.mkdir()
    original.write_bytes(b"%PDF-1.4 private fixture")
    path = original
    if kind == "link":
        path = study / "literature/incoming.pdf"
        path.symlink_to(original)
    elif kind == "directory":
        alias = study / "literature/incoming"
        alias.symlink_to(original.parent, target_is_directory=True)
        path = alias / original.name
    with pytest.raises((ValueError, PermissionError)):
        documents.import_document(study, path, "OLD123", "public")
    assert not (project / "library").exists()


def test_identity_preflight_before_any_public_write(project, parser):
    study = project / "studies/a"
    path = study / "literature/records.json"
    valid = dict(source_id="dial", pmid="71", title="dial")
    bad = dict(source_id="PMID707", pmid="808", title="fixture")
    path.write_text(json.dumps([valid, bad]), encoding="utf8")
    library = project / "library"
    with pytest.raises(ValueError, match="Conflicting PMID"):
        documents.register_public(library, bad, scope=study)
    with pytest.raises(ValueError, match="Conflicting PMID"):
        documents.link_public_sources(study)
    with pytest.raises(ValueError, match="Conflicting PMID"):
        documents.import_document(study, original(project), "PMID707", "public")
    assert not library.exists()
    documents.register_public(library, dict(source_id="PMID707", pmid="707"), scope=project / "studies/b")


def test_registration_and_refresh_agree_before_writing(project, parser):
    from xml.etree import ElementTree
    from epistat import literature
    study = project / "studies/a"
    folder = study / "literature"
    path = folder / "records.json"
    prior = json.loads(path.read_bytes())[0]
    path.write_text("[]", encoding="utf8")
    (folder / "retrieved_ids.json").write_text(json.dumps([dict(source_id="ref", pmid="123", doi=prior["doi"])]))
    other = dict(prior, source_id="manual", doi="10.1000/other")
    file = original(project)
    library = project / "library"
    with pytest.raises(ValueError, match="Conflicting DOI"):
        documents.register_public(library, other, scope=study)
    path.write_text(json.dumps([other]), encoding="utf8")
    with pytest.raises(ValueError, match="Conflicting DOI"):
        documents.link_public_sources(study)
    for visibility in ("public", "study"):
        with pytest.raises(ValueError, match="Conflicting DOI"):
            documents.import_document(study, file, "manual", visibility)
    assert not library.exists() and not (folder / "documents").exists()

    # Reverse direction in an independent study with an attachment and no search history.
    fresh = project / "studies/b"
    documents.import_document(fresh, file, "PMID123", "study")
    lit = fresh / "literature"
    (lit / "records.json").write_text("[]", encoding="utf8")
    with pytest.raises(ValueError, match="Conflicting DOI"):
        literature._publish(lit, [dict(other, authors=[], journal="", year="", url="")],
                            ElementTree.Element("PubmedArticleSet"), {}, [])
    assert not (lit / "retrieved_ids.json").exists() and not (lit / "review_matrix.csv").exists()
    path.write_text(json.dumps([prior]), encoding="utf8")
    assert documents.link_public_sources(study)["sources"] == 1


def test_legacy_key_and_implicit_public_doi_are_checked_without_promoting_support(project, parser):
    study = project / "studies/a"
    lit = study / "literature"
    paper = {"pmid": "707", "doi": "https://doi.org/10.1000/Clock"}
    (lit / "records.json").write_text(json.dumps([paper]), encoding="utf8")
    documents.import_document(study, original(project), "PMID707")
    report, _ = workflow.literature_inventory(study)
    assert report["fulltext_downloaded"] == 1 and report["fulltext_read"] == 0
    assert build_index(study)["status"] == "ready"
    hits = search_index(study, "weighted", source_id="PMID707")["hits"]
    assert hits[0]["source_id"] == "DOI:10.1000/clock" and not hits[0]["source_claim_supported"]
    library = project / "library"
    documents.register_public(library, dict(source_id="public", pmid="707", doi="10.1000/other"), project / "studies/b")
    (lit / "records.json").write_text('[{"pmid":"707"}]', encoding="utf8")
    earlier = (library / "catalog.sqlite3").read_bytes()
    with pytest.raises(ValueError, match="Conflicting DOI"):
        documents.link_public_sources(study)
    assert not (lit / "library_links.json").exists() and earlier == (library / "catalog.sqlite3").read_bytes()


def test_implicit_name_has_same_reading_owner_as_explicit_name(project, parser):
    study = project / "studies/a"
    folder = study / "literature"
    current = folder / "records.json"
    old = dict(source_id="manual", pmid="707", title="Clock", fulltext_read=False, claim_supported=False)
    current.write_text(json.dumps([old]), encoding="utf8")
    ref = documents.import_document(study, original(project), "manual")["binding"]
    (folder / "combined_records.json").write_text(json.dumps([dict(old, doi="10.1000/dial")]), encoding="utf8")
    note = dict(doi="10.1000/dial", fulltext_sha256=ref["original_sha256"],
                fulltext_read=True, claim_supported=True, source_location="p1")
    for row, expected in [(note, False), (dict(note, source_id="DOI:10.1000/dial"), False),
                          (dict(note, source_id="manual", pmid="707"), True)]:
        current.write_text(json.dumps([row]), encoding="utf8")
        assert workflow.literature_inventory(study)[0]["sources_with_reviewed_local_claim"] == int(expected)
        assert build_index(study)["status"] == "ready"
        for term in ("Clock", "weighted"):
            hits = search_index(study, term)["hits"]
            assert hits and all(h["source_claim_supported"] is expected for h in hits)


@pytest.mark.parametrize("change", ["name", "alias", "notice", "url"])
def test_ambiguous_name_cannot_silence_a_warning_or_inherit_a_review(project, parser, change):
    study = project / "studies/a"
    lit = study / "literature"
    row = dict(source_id="URL:https://example.org/item", title="Clock", pmid="707", pmcid="PMC444")
    (lit / "records.json").write_text(json.dumps([row]), encoding="utf8")
    f = documents.import_document(study, original(project), row["source_id"])["binding"]
    reading = dict(fulltext_sha256=f["original_sha256"], fulltext_read=True, claim_supported=True, source_location="p1")
    if change == "url":
        (lit / "combined_records.json").write_text(json.dumps([row]), encoding="utf8")
        row = dict(url="https://example.org/item", pmcid="PMC444")
    else:
        alert = {"source_id": row["source_id"], "publication_alerts": ["Correction"]}
        if change == "name":
            row["source_id"] += " "
        elif change == "alias":
            row["aliases"] = ["dial "]
        else:
            alert["source_id"] += " "
        (lit / "publication_alerts.json").write_text(json.dumps([alert]), encoding="utf8")
    (lit / "records.json").write_text(json.dumps([{**row, **reading}]), encoding="utf8")
    with pytest.raises(ValueError):
        workflow.literature_inventory(study)
    assert build_index(study)["status"] == "failed"


def test_invisible_separator_is_not_a_distinct_warning_owner(project, parser):
    study = project / "studies/a"
    lit = study / "literature"
    doc = documents.import_document(study, original(project), "OLD123")["binding"]
    path = lit / "records.json"
    row = json.loads(path.read_bytes())[0]
    row["fulltext_sha256"] = doc["original_sha256"]
    path.write_text(json.dumps([row]), encoding="utf8")
    assert workflow.literature_inventory(study)[0]["sources_with_reviewed_local_claim"] == 1
    for fields in (dict(source_id="OLD123\u2063"), dict(source_id="ref", aliases=["OLD\u2060123"]),
                   dict(source_id="ref", pmid="12\u200e3"), dict(source_id="OLD123\u034f")):
        notice = dict(fields, publication_alerts=["Correction"])
        (lit / "publication_alerts.json").write_text(json.dumps([notice]), encoding="utf8")
        with pytest.raises(ValueError, match="bibliographic"):
            workflow.literature_inventory(study)
        assert build_index(study)["status"] == "failed"


def test_reverse_bridge_must_be_checked_before_applying_notices(project):
    study = project / "studies/a"
    lit = study / "literature"
    (lit / "publication_alerts.json").write_text(json.dumps([
        dict(source_id="former", pmid=456, publication_alerts=["RetractionIn 7"])
    ]), encoding="utf8")
    path = lit / "combined_records.json"
    path.write_text(json.dumps([dict(source_id="OLD123", doi_or_pmid="456.0")]), encoding="utf8")
    with pytest.raises(ValueError, match="bibliographic"):
        workflow.source_registry(study)
    path.unlink()
    extra = lit / "fulltext/other.xml"
    extra.parent.mkdir()
    for pmid in ("808", "123"):
        extra.write_text('<article><front><article-meta>'
                         f'<article-id pub-id-type="pmid">{pmid}</article-id>'
                         '<article-id pub-id-type="doi">Not available</article-id>'
                         '</article-meta></front><body><p>Clock</p></body></article>', encoding="utf8")
        if pmid == "808":
            assert "OLD123" in workflow.source_registry(study)[0]
        else:
            with pytest.raises(ValueError):
                workflow.source_registry(study)
        assert build_index(study)["status"] == "failed"


def test_public_candidates_preserve_raw_metadata_types(project):
    library = project / "library"
    sid = documents.register_public(library, dict(source_id="previous", pmid="808"))
    for raw in ('{', '{"pmcid":true}', '{"pmcid":1}'):
        with sqlite3.connect(library / "catalog.sqlite3") as conn:
            conn.execute("UPDATE sources SET metadata=? WHERE id=?", (raw, sid))
            result = documents._public_index(conn, [{"pmcid": "pmc1"}])
            if raw == '{"pmcid":1}':
                assert result["pmcid", "pmc1"] == sid
            else:
                assert not result
                with pytest.raises(ValueError):
                    documents._public_index(conn, [{"pmid": "808"}])


def test_invalid_warning_bridge_is_not_a_missing_link(project):
    study = project / "studies/a"
    lit = study / "literature"
    notice = dict(source_id="former", publication_alerts=["RetractionIn 7"])
    (lit / "publication_alerts.json").write_text(json.dumps([notice]), encoding="utf8")
    for origin in ("review_matrix.csv", "retrieved_ids.json", "combined_records.json"):
        path = lit / origin
        for number in ("123.0", "123", "808"):
            row = dict(source_id="former", pmid=number)
            text = f"source_id,pmid\nformer,{number}\n" if origin.endswith("csv") else json.dumps([row])
            path.write_text(text, encoding="utf8")
            if number.endswith(".0"):
                with pytest.raises(ValueError, match="bibliographic"):
                    workflow.source_registry(study)
            else:
                registered, _ = workflow.source_registry(study)
                active, = [row for row in registered.values() if row.get("doi") == "10.1000/paper"]
                assert bool(active.get("publication_alerts")) == (number == "123")
        path.unlink()


def test_disjoint_legacy_corruption_does_not_prevent_registration(project):
    library = project / "library"
    old = documents.register_public(library, dict(source_id="previous", pmid="808", doi="10.1000/other"))
    with sqlite3.connect(library / "catalog.sqlite3") as conn:
        conn.execute("UPDATE sources SET doi=? WHERE id=?", ("10.1000/o\u2063ther", old))
    assert documents.link_public_sources(project / "studies/a")["sources"] == 1
    with pytest.raises(ValueError, match="bibliographic"):
        documents.register_public(library, dict(source_id="current", pmid="808"))


def test_validate_a_notice_or_a_retained_identifier_before_filtering(project, parser):
    study = project / "studies/a"
    lit = study / "literature"
    doc = documents.import_document(study, original(project), "OLD123")["binding"]
    path = lit / "records.json"
    active = json.loads(path.read_bytes())[0]
    active["fulltext_sha256"] = doc["original_sha256"]
    path.write_text(json.dumps([active]), encoding="utf8")
    for route in ("links", "retained_identities", "alert"):
        for number in (123, 808, "1\u206323", 123.0, ["123"], True, "123.0"):
            association = dict(source_id="former", pmid=number)
            notice = dict(source_id="former", publication_alerts=["Correction"])
            links = {"links": []}
            if route == "alert":
                notice.update(association)
            else:
                links[route] = [association]
            (lit / "library_links.json").write_text(json.dumps(links), encoding="utf8")
            (lit / "publication_alerts.json").write_text(json.dumps([notice]), encoding="utf8")
            if type(number) is int:
                assert workflow.literature_inventory(study)[0]["sources_with_reviewed_local_claim"] == int(number == 808)
            else:
                with pytest.raises(ValueError, match="bibliographic"):
                    workflow.literature_inventory(study)


def test_opaque_local_number_cannot_join_a_different_pmid(project):
    study = project / "studies/a"
    path = study / "literature/records.json"
    first = dict(source_id="707", doi="10.1000/dial")
    second = dict(source_id="clock", pmid="707")
    path.write_text(json.dumps([first, second]), encoding="utf8")
    with pytest.raises(ValueError, match="Ambiguous"):
        documents.resolve_source(study, "707")
    resolved = documents.resolve_source(study, "PMID707")
    assert resolved["source_id"] == "clock" and not resolved.get("doi")
    documents.register_public(project / "library", first, study)
    documents.register_public(project / "library", second, project / "studies/b")


def test_public_link_conflict_rolls_back_the_entire_batch(project):
    study = project / "studies/a"
    library = project / "library"
    foreign = dict(source_id="alone", doi="10.1000/public", pmid="606")
    prior = documents.register_public(library, foreign, project / "studies/b")
    rows = [dict(source_id="clock", pmid="707"), dict(source_id="new", doi="10.1000/other", pmid="606")]
    (study / "literature/records.json").write_text(json.dumps(rows), encoding="utf8")
    with pytest.raises(ValueError, match="identifier conflict"):
        documents.link_public_sources(study)
    with sqlite3.connect(library / "catalog.sqlite3") as conn:
        assert conn.execute("SELECT id FROM sources").fetchall() == [(prior,)]
        assert conn.execute("SELECT DISTINCT source_id FROM aliases").fetchall() == [(prior,)]
        assert not conn.execute("SELECT * FROM alias_scopes WHERE study_root=?", (str(study),)).fetchall()
    assert not (study / "literature/library_links.json").exists()


def test_public_pmcid_cannot_overwrite_a_different_kind_or_disappear(project):
    library = project / "library"
    put = documents.register_public
    with pytest.raises(ValueError, match="PMCID"):
        put(library, dict(source_id="old", pmid="808", pmcid="PMID707"), project / "studies/a")
    assert not library.exists()
    first = put(library, dict(source_id="one", pmid="707", aliases=["PMC123"]), project / "studies/a")
    assert put(library, dict(source_id="two", pmid="707", pmcid=""), project / "studies/b") == first
    with pytest.raises(ValueError, match="PMCID"):
        put(library, dict(source_id="three", pmid="707", pmcid="PMC124"), project / "studies/c")


@pytest.mark.parametrize("extra", [{"pmid": "707"}, {"aliases": ["PMID707"]},
                                   {"source_id": "PMID707"}, {"doi_or_pmid": "707"}])
def test_same_study_numeric_ambiguity_all_routes(project, parser, extra):
    study = project / "studies/a"
    rows = [dict(source_id="707", title="Dial", doi="10.1000/dial"),
            {**dict(source_id="clock", title="Clock", doi="10.1000/clock", publication_alerts=["Correction"]), **extra}]
    (study / "literature/records.json").write_text(json.dumps(rows), encoding="utf8")
    with pytest.raises(ValueError, match="Ambiguous"):
        documents.import_document(study, original(project), "707", "public")
    assert not (project / "library").exists()
    a = documents.import_document(study, original(project), "10.1000/dial", "public")
    b = documents.import_document(study, original(project, b"%PDF-1.4 clock"), "PMID707", "public")
    assert a["binding"]["library_source_id"] != b["binding"]["library_source_id"]
    assert documents.link_public_sources(study)["sources"] == 2
    assert build_index(study)["status"] == "ready"
    with pytest.raises(ValueError, match="Ambiguous"):
        search_index(study, "weighted", source_id="707")
    hits = search_index(study, "weighted", source_id="PMID707")["hits"]
    assert len(hits) == 1 and hits[0]["publication_alerts"] == ["Correction"]


@pytest.mark.parametrize("reverse", [True, False])
def test_sparse_declared_alias_is_one_public_work(project, reverse):
    study = project / "studies/a"
    rows = [dict(source_id="first", aliases=["clock2"], doi="10.1000/dial"), dict(source_id="clock2", pmid="707")]
    (study / "literature/records.json").write_text(json.dumps(rows[::-1] if reverse else rows), encoding="utf8")
    links = documents.link_public_sources(study)
    assert links["sources"] == 1 and links["aliases"] == 2
    rec = dict(source_id="other", doi="10.1000/dial", pmid="707")
    shared = documents.register_public(project / "library", rec, project / "studies/b")
    assert {r["library_source_id"] for r in json.loads(Path(links["registry"]).read_text("utf8"))["links"]} == {shared}


@pytest.mark.parametrize("visibility", ["study", "public"])
def test_same_document_reassigned_to_another_article_is_not_evidence(project, parser, visibility):
    study = project / "studies/a"
    f = original(project)
    documents.import_document(study, f, "OLD123", visibility)
    record = dict(source_id="OLD123", pmid="808", title="Other work", fulltext_read=True, metadata_verified=True,
                  source_location="PDF page 2", fulltext_sha256=hashlib.sha256(f.read_bytes()).hexdigest(), claim_supported=True)
    (study / "literature/records.json").write_text(json.dumps([record]), encoding="utf8")
    with pytest.raises(ValueError):
        documents.import_document(study, f, "OLD123", visibility)
    with pytest.raises(ValueError):
        workflow.literature_inventory(study)
    assert build_index(study)["status"] == "failed"


def test_legacy_without_versioned_identity_is_searchable_only_as_local_text(project, parser):
    study = project / "studies/a"
    f = original(project)
    documents.import_document(study, f, "OLD123")
    registry = study / "literature/attachments.json"
    doc = json.loads(registry.read_bytes())
    doc["documents"][0].pop("source_identity", None)
    registry.write_text(json.dumps(doc), encoding="utf8")
    count, _ = workflow.literature_inventory(study)
    assert count["fulltext_downloaded"] == count["fulltext_read"] == 0
    assert count["attachments_pending_identity"] == 1
    assert build_index(study)["status"] == "ready"
    hit = search_index(study, "weighted")["hits"][0]
    assert hit["evidence_class"] == "unverified_attachment" and not hit["pmid"] and not hit["claim_supported"]
    from epistat.exports import _cited_original
    name = "literature/incoming.pdf"
    (study / name).write_bytes(f.read_bytes())
    sha = hashlib.sha256(f.read_bytes()).hexdigest()
    declared = {"source_id": "OLD123", "fulltext_sha256": sha}
    assert not _cited_original(study, declared, {"path": name}, {name: sha})


def test_identical_public_file_cannot_be_registered_as_two_articles(project, parser):
    f = original(project)
    documents.import_document(project / "studies/a", f, "OLD123", "public")
    study = project / "studies/b"
    other = dict(source_id="other", pmid="808")
    (study / "literature/records.json").write_text(json.dumps([other]), encoding="utf8")
    with pytest.raises(ValueError, match="another article"):
        documents.import_document(study, f, "other", "public")
    assert not (study / "literature/attachments.json").exists()
    with sqlite3.connect(project / "library/catalog.sqlite3") as conn:
        assert conn.execute("select pmid from sources").fetchall() == [("123",)]


def test_reused_local_id_cannot_inherit_public_search_key(project):
    study = project / "studies/a"
    path = study / "literature/records.json"
    local = dict(source_id="dial", pmid="707", title="Clock")
    path.write_text(json.dumps([local]), encoding="utf8")
    documents.link_public_sources(study)
    other = dict(source_id="gauge", pmid="707", doi="10.1000/dial")
    documents.register_public(project / "library", other, project / "studies/b")
    assert build_index(study)["status"] == "ready"
    assert search_index(study, "clock", source_id=other["doi"])["hits"][0]["pmid"] == "707"
    path.write_text(json.dumps([dict(local, pmid="808")]), encoding="utf8")
    assert build_index(study)["status"] == "failed"
    with pytest.raises(ValueError, match="Conflicting PMID"):
        workflow.source_registry(study)
    with pytest.raises(RuntimeError, match="rebuild"):
        search_index(study, "clock", source_id=other["doi"])


@pytest.mark.parametrize("identity", [{"pmid": "NA"}, {"pmcid": "PMID707"}, {"doi": "unknown"}])
def test_invalid_private_identifier_is_not_a_version_binding(project, parser, identity):
    study = project / "studies/a"
    path = study / "literature/records.json"
    file = original(project)
    rec = dict(source_id="dial", title="Fixture", **identity)
    path.write_text(json.dumps([rec]), encoding="utf8")
    entry = documents.import_document(study, file, "dial")
    rec.update(title="Other", fulltext_read=True, claim_supported=True, metadata_verified=True,
               fulltext_sha256=entry["binding"]["original_sha256"], source_location="p.2")
    path.write_text(json.dumps([rec]), encoding="utf8")
    report, _ = workflow.literature_inventory(study)
    assert report["attachments_pending_identity"] == 1 and report["sources_with_reviewed_local_claim"] == 0
    assert build_index(study)["status"] == "ready"
    hit = search_index(study, "weighted")["hits"][0]
    assert hit["evidence_class"] == "unverified_attachment" and not hit["source_claim_supported"]


@pytest.mark.parametrize("visibility", ["study", "public", "linked"])
def test_omitting_identifier_cannot_evade_alert_or_matrix_conflict(project, parser, visibility):
    study = project / "studies/a"
    folder = study / "literature"
    src = folder / "records.json"
    saved = json.loads(src.read_bytes())[0]
    if visibility == "linked":
        documents.link_public_sources(study)
    else:
        saved["fulltext_sha256"] = documents.import_document(study, original(project), "OLD123", visibility)["binding"]["original_sha256"]
    saved.pop("pmid")
    src.write_text(json.dumps([saved]), encoding="utf8")
    (folder / "publication_alerts.json").write_text(json.dumps([dict(source_id="notice", pmid="123",
                                                                    publication_alerts=["Correction"])]), encoding="utf8")
    if visibility == "linked":
        src.write_text("[]", encoding="utf8")
        documents.link_public_sources(study)
        assert not workflow.source_registry(study)[0]
        retained, _ = workflow.source_registry(study, [dict(source_id="OLD123")])
        assert retained["OLD123"]["publication_alerts"] == ["Correction"]
        src.write_text(json.dumps([saved]), encoding="utf8")
        documents.link_public_sources(study)
    report, _ = workflow.literature_inventory(study)
    assert report["publication_alerts"] == {"OLD123": ["Correction"]}
    assert report["sources_with_reviewed_local_claim"] == 0
    assert build_index(study)["status"] == "ready"
    hits = search_index(study, "shared")["hits"]
    assert hits and all(hit["publication_alerts"] == ["Correction"] for hit in hits)
    (folder / "review_matrix.csv").write_text("source_id,pmid\nOLD123,808\n", encoding="utf8")
    with pytest.raises(ValueError, match="Conflicting PMID"):
        workflow.literature_inventory(study)
    assert build_index(study)["status"] == "failed"


def test_legacy_raw_pmid_in_scopes_does_not_occupy_a_numeric_local_name(project):
    study = project / "studies/a"
    prior = documents.register_public(project / "library", dict(source_id="clock", pmid="707"), study)
    with sqlite3.connect(project / "library/catalog.sqlite3") as conn:
        conn.execute("INSERT OR IGNORE INTO alias_scopes VALUES (?,?,?)", ("707", str(study), prior))
    rows = [dict(source_id="clock", pmid="707"), dict(source_id="707", doi="10.1000/other")]
    (study / "literature/records.json").write_text(json.dumps(rows), encoding="utf8")
    assert documents.link_public_sources(study)["sources"] == 2
    with sqlite3.connect(project / "library/catalog.sqlite3") as conn:
        assert conn.execute("SELECT source_id FROM alias_scopes WHERE alias='707'").fetchall() == [(prior,)]
    with pytest.raises(ValueError, match="Ambiguous"):
        documents.resolve_source(study, "707")


def test_old_public_pmcid_stored_only_in_metadata_is_still_a_constraint(project):
    library = project / "library"
    first = documents.register_public(library, dict(source_id="dial", pmcid="PMC444", pmid="707"), project / "studies/a")
    with sqlite3.connect(library / "catalog.sqlite3") as conn:
        conn.execute("DELETE FROM aliases WHERE alias='PMC444'")
        conn.execute("DELETE FROM alias_scopes WHERE alias='PMC444'")
    with pytest.raises(ValueError, match="identifier conflict"):
        documents.register_public(library, dict(source_id="clock", pmcid="PMC444", pmid="808"), project / "studies/b")
    assert documents.register_public(library, dict(source_id="same", pmcid="PMC444", doi="10.1000/dial"), project / "studies/b") == first


@pytest.mark.parametrize("linked", [False, True])
def test_prior_name_still_carries_warning_without_granting_a_reading(project, parser, linked):
    study = project / "studies/a"
    registry = study / "literature/records.json"
    rec = dict(source_id="dial", doi="10.1000/dial", pmid="707", title="Clock", aliases=["shelf"])
    registry.write_text(json.dumps([rec]), encoding="utf8")
    if linked:
        documents.link_public_sources(study)
        registry.write_text("[]", encoding="utf8")
        documents.link_public_sources(study)
    else:
        documents.import_document(study, original(project), "dial")
    rec.pop("aliases")
    registry.write_text(json.dumps([rec]), encoding="utf8")
    if linked:
        documents.link_public_sources(study)
    (study / "literature/publication_alerts.json").write_text(json.dumps([
        dict(source_id="shelf", publication_alerts=["Correction"])]), encoding="utf8")
    count, records = workflow.literature_inventory(study)
    assert count["publication_alerts"] == {"dial": ["Correction"]}
    assert not records["dial"]["claim_supported"]
    with pytest.raises(ValueError, match="not registered"):
        documents.resolve_source(study, "shelf")
    assert build_index(study)["status"] == "ready"
    assert search_index(study, "clock")["hits"][0]["publication_alerts"] == ["Correction"]


@pytest.mark.parametrize("empty", [False, True])
def test_bare_history_cannot_resolve_current_material(project, parser, empty):
    study = project / "studies/a"
    p = study / "literature/records.json"
    p.write_text(json.dumps([dict(source_id="dial", doi="10.1000/dial")]), encoding="utf8")
    documents.link_public_sources(study)
    if empty:
        p.write_text("[]", encoding="utf8")
        documents.link_public_sources(study)
    p.write_text(json.dumps([dict(source_id="dial", pmid="808", title="Brass")]), encoding="utf8")
    with pytest.raises(ValueError):
        documents.import_document(study, original(project), "10.1000/dial")
    assert not (study / "literature/attachments.json").exists()
    with pytest.raises(ValueError, match="no common"):
        workflow.source_registry(study)
    assert build_index(study)["status"] == "failed"


def test_public_conflict_blocks_only_connected_works(project):
    library = project / "library"
    study = project / "studies/a"
    documents.register_public(library, dict(source_id="one", pmid="707", pmcid="PMC444"), study)
    with sqlite3.connect(library / "catalog.sqlite3") as conn:
        meta = dict(source_id="two", pmid="808", pmcid="PMC444")
        conn.execute("INSERT INTO sources VALUES (?,?,?,?)", ("second", None, "808", json.dumps(meta)))
    assert documents.register_public(library, dict(source_id="other", pmid="909"), study)
    for pmid in ["808", "707"]:
        with pytest.raises(ValueError, match="Conflicting|Ambiguous"):
            documents.register_public(library, dict(source_id="collision", pmid=pmid), study)


def test_import_keeps_study_roles_even_outside_cli(project, parser):
    study = project / "studies/a"
    other = project / "studies/b/draft.pdf"
    other.write_bytes(b"%PDF-1.4 fixture")
    with pytest.raises(PermissionError, match="another study"):
        documents.import_document(study, other, "OLD123")
    raw = study / "data/raw"
    raw.mkdir(parents=True)
    (study / "literature/documents").symlink_to(raw, target_is_directory=True)
    with pytest.raises(ValueError, match="redirect"):
        documents.import_document(study, original(project), "OLD123")
    assert not list(raw.iterdir())


def test_raw_symlink_and_escaping_document_store_are_rejected(project, parser, tmp_path):
    study, file = project / "studies/a", original(project)
    raw = study / "data/raw/linked.pdf"
    raw.parent.mkdir(parents=True)
    try:
        raw.symlink_to(file)
    except OSError as exc:
        pytest.skip("Symlink creation unavailable: " + str(exc))
    with pytest.raises(ValueError, match="Participant"):
        documents.import_document(study, raw, "OLD123")
    external = tmp_path / "external-store"
    external.mkdir()
    (study / "literature/documents").symlink_to(external, target_is_directory=True)
    with pytest.raises(ValueError, match="escapes"):
        documents.import_document(study, file, "OLD123")
    assert not list(external.iterdir())


def test_escaping_public_library_is_rejected_before_catalog_mutation(project, parser, tmp_path):
    external = tmp_path / "external-library"
    external.mkdir()
    try:
        (project / "library").symlink_to(external, target_is_directory=True)
    except OSError as exc:
        pytest.skip("Symlink creation unavailable: " + str(exc))
    study = project / "studies/a"
    with pytest.raises(ValueError, match="escapes"):
        documents.import_document(study, original(project), "OLD123", "public")
    with pytest.raises(ValueError, match="escapes"):
        documents.link_public_sources(study)
    assert not list(external.iterdir())


@pytest.mark.parametrize("status,gaps", [("needs_ocr", [{"page": 1, "reason": "needs_ocr_or_empty_page"}]),
                                          ("encrypted", [{"reason": "encrypted_document"}])])
def test_scanned_and_encrypted_gaps_are_preserved(project, monkeypatch, status, gaps):
    monkeypatch.setattr(documents, "parse_document", lambda *a: {"status": status, "segments": [], "gaps": gaps})
    study = project / "studies/a"
    result = documents.import_document(study, original(project), "OLD123")
    assert result["status"] == status and result["gaps"] == gaps
    built = build_index(study)
    manifest = json.loads(Path(built["manifest"]).read_text())
    assert manifest["document_gaps"][0]["gaps"] == gaps
    assert built["status"] == ("failed" if status == "encrypted" else "ready")


def bundled_runtime():
    config = Path(__file__).resolve().parents[1] / "config/tool_runtime.json"
    if config.exists():
        return json.loads(config.read_text(encoding="utf-8-sig"))["python"]
    candidate = Path("C:/Users/Administrator/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe")
    if candidate.exists():
        return str(candidate)
    pytest.skip("Bundled document runtime unavailable")


def test_real_pdf_parser_preserves_page_and_encryption(tmp_path):
    runtime = bundled_runtime()
    file = tmp_path / "sample.pdf"
    script = "from reportlab.pdfgen import canvas; import sys; c=canvas.Canvas(sys.argv[1]); c.drawString(60,720,'First page evidence'); c.showPage(); c.drawString(60,720,'Second page imputation'); c.save()"
    subprocess.run([runtime, "-c", script, str(file)], check=True)
    project = tmp_path
    (project / "config").mkdir()
    (project / "config/tool_runtime.json").write_text(json.dumps({"python": runtime}), encoding="utf-8")
    parsed = documents.parse_document(file, project)
    assert parsed["status"] == "parsed"
    assert [s["page"] for s in parsed["segments"]] == [1, 2]
    assert "Second page imputation" in parsed["segments"][1]["text"]
    encrypted = tmp_path / "encrypted.pdf"
    script = "from pypdf import PdfReader,PdfWriter; import sys; w=PdfWriter(); w.append(PdfReader(sys.argv[1])); w.encrypt('secret'); w.write(sys.argv[2])"
    subprocess.run([runtime, "-c", script, str(file), str(encrypted)], check=True)
    assert documents.parse_document(encrypted, project)["status"] == "encrypted"


def test_real_docx_parser_preserves_heading_paragraph_table(tmp_path):
    runtime = bundled_runtime()
    file = tmp_path / "sample.docx"
    script = "from docx import Document; import sys; d=Document(); d.add_heading('Methods',1); d.add_paragraph('Sampling evidence'); t=d.add_table(rows=1, cols=2); t.cell(0,0).text='PSU'; t.cell(0,1).text='design variance'; d.save(sys.argv[1])"
    subprocess.run([runtime, "-c", script, str(file)], check=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config/tool_runtime.json").write_text(json.dumps({"python": runtime}), encoding="utf-8")
    parsed = documents.parse_document(file, tmp_path)
    assert parsed["status"] == "parsed"
    assert parsed["segments"][1]["paragraph_number"] == 2
    assert parsed["segments"][1]["section"] == "Methods"
    assert parsed["segments"][3]["location"] == "Word table 1, row 1, cell 2"
