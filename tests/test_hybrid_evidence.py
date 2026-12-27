import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from epistat import embeddings
from epistat.evidence import build_index, context_packet, index_status, search_index


@pytest.fixture
def study(tmp_path):
    root = tmp_path / "study"
    (root / "literature").mkdir(parents=True)
    (root / "protocol").mkdir()
    (root / "literature/records.json").write_text(json.dumps([
        {"source_id": "PMID123", "pmid": "123", "doi": "10.1/paper", "title": "Survey inference",
         "abstract": "Weighted calibration accounts for unequal selection.", "fulltext_read": False, "claim_supported": False},
        {"source_id": "PMID456", "pmid": "456", "doi": "10.1/other", "title": "Other topic",
         "abstract": "Independent observations."}]), encoding="utf-8")
    (root / "protocol/design.md").write_text("# Design\n\n复杂抽样方案。\n", encoding="utf-8")
    return root


@pytest.fixture
def fake_model(monkeypatch):
    identity = {"model_id": embeddings.MODEL_ID, "revision": embeddings.REVISION,
                "dimensions": 384, "manifest_sha256": "fixed", "identity_sha256": "fixed",
                "chunk_tokens": 384, "overlap": 64}
    monkeypatch.setattr(embeddings, "knowledge_config", lambda root: {})
    monkeypatch.setattr(embeddings, "model_identity", lambda config: identity.copy())
    def chunks(root, texts):
        result = []
        for text in texts:
            pieces, start = [], 0
            while start < len(text):
                end = min(len(text), start + 380)
                pieces.append({"start": start, "end": end, "text": text[start:end], "token_count": end - start + 4})
                if end == len(text):
                    break
                start = end - 64
            result.append(pieces)
        return result
    def encode(root, texts, kind="passage", public_flags=None):
        matrix = np.zeros((len(texts), 384), dtype=np.float32)
        for no, text in enumerate(texts):
            matrix[no, 0 if "weighted" in text.lower() or "不等概率" in text else 1] = 1
        return matrix, identity.copy()
    monkeypatch.setattr(embeddings, "chunk_texts", chunks)
    monkeypatch.setattr(embeddings, "encode_vectors", encode)
    return identity


def test_cross_language_hybrid_finds_semantic_passage_and_preserves_flags(study, fake_model):
    built = build_index(study, mode="hybrid")
    assert built["status"] == "ready"
    manifest = json.loads(Path(built["manifest"]).read_text())
    assert manifest["schema_version"] == 2
    assert manifest["rrf_k"] == 60 and manifest["candidate_limit"] == 50
    result = search_index(study, "不等概率", mode="hybrid")
    assert result["hits"][0]["source_id"] == "PMID123"
    hit = result["hits"][0]
    assert hit["fulltext_read"] is False and hit["claim_supported"] is False
    assert hit["semantic_rank"] == 1
    assert hit["token_count"] <= 384 and len(hit["chunk_id"]) == 64
    assert result["retrieval_is_not_verification"] is True


def test_source_filter_and_old_default_lexical_behavior(study, fake_model):
    build_index(study, mode="hybrid")
    assert search_index(study, "weighted")["mode"] == "lexical"
    assert search_index(study, "weighted", source_id="10.1/paper")["hit_count"] == 1
    result = search_index(study, "不等概率", source_id="PMID456", mode="semantic")
    assert result["hit_count"] == 2
    assert {h["source_id"] for h in result["hits"]} == {"PMID456"}
    assert search_index(study, "weighted", source_id="' OR 1=1 --", mode="hybrid")["hit_count"] == 0


def test_token_windows_have_exact_offsets_overlap_and_stable_ids(study, fake_model):
    text = "weighted " * 180
    (study / "protocol/design.md").write_text(text, encoding="utf-8")
    first = build_index(study, mode="hybrid")
    hits = search_index(study, "weighted", source_id="LOCAL:protocol/design.md", mode="semantic", limit=20)["hits"]
    ordered = sorted(hits, key=lambda h: h["chunk_offset"])
    assert len(ordered) > 3
    assert all(b["chunk_offset"] == a["chunk_offset"] + a["chunk_length"] - 64 for a, b in zip(ordered, ordered[1:]))
    ids = {h["chunk_id"] for h in ordered}
    build_index(study, mode="hybrid")
    assert {h["chunk_id"] for h in search_index(study, "weighted", source_id="LOCAL:protocol/design.md", mode="semantic", limit=20)["hits"]} == ids
    assert Path(first["index"]).exists()


@pytest.mark.parametrize("file", ["vectors.npy", "vector_ids.json"])
def test_corrupt_vector_artifacts_refuse_search(study, fake_model, file):
    built = build_index(study, mode="hybrid")
    target = Path(built["index"]).parent / file
    target.write_bytes(target.read_bytes() + b"tamper")
    assert index_status(study)["status"] == "failed"
    with pytest.raises(RuntimeError, match="vector SHA-256"):
        search_index(study, "weighted", mode="hybrid")


def test_model_identity_change_refuses_query(study, fake_model, monkeypatch):
    build_index(study, mode="hybrid")
    monkeypatch.setattr(embeddings, "model_identity", lambda c: {**fake_model, "manifest_sha256": "changed"})
    assert "model identity" in index_status(study)["reason"]
    with pytest.raises(RuntimeError, match="different local model"):
        search_index(study, "weighted", mode="semantic")


def test_missing_model_failed_build_preserves_previous_lexical_pointer(study, fake_model, monkeypatch):
    first = build_index(study)
    pointer = (study / "knowledge/latest.json").read_bytes()
    monkeypatch.setattr(embeddings, "chunk_texts", lambda *a: (_ for _ in ()).throw(RuntimeError("Local model missing")))
    failed = build_index(study, mode="hybrid")
    assert failed["status"] == "failed" and failed["latest_updated"] is False
    assert (study / "knowledge/latest.json").read_bytes() == pointer
    assert search_index(study, "weighted")["build_id"] == first["build_id"]
    with pytest.raises(RuntimeError, match="requires a hybrid index"):
        search_index(study, "weighted", mode="semantic")


def test_context_separates_author_drafts_and_actual_result_reports(study, fake_model):
    (study / "manuscript").mkdir()
    (study / "manuscript/results.md").write_text("Weighted draft discussion", encoding="utf-8")
    run = study / "runs/test/report"
    run.mkdir(parents=True)
    (run.parent / "manifest.json").write_text(json.dumps({"status": "complete", "run_id": "test", "signature": {"profile": "demo"}}))
    (run / "report.md").write_text("Weighted demonstration results", encoding="utf-8")
    build_index(study, mode="hybrid")
    packet = context_packet(study, "weighted", limit=20)
    assert any(h["evidence_class"] == "abstract" for h in packet["literature_evidence"])
    assert any(h["evidence_class"] == "manuscript_draft" for h in packet["author_working_material"])
    assert packet["result_evidence"][0]["evidence_class"] == "DEMONSTRATION"


def test_input_change_and_invalid_modes_remain_explicit(study, fake_model):
    build_index(study, mode="hybrid")
    (study / "protocol/design.md").write_text("Changed design", encoding="utf-8")
    assert index_status(study)["status"] == "stale"
    with pytest.raises(RuntimeError, match="stale"):
        search_index(study, "weighted", mode="hybrid")
    with pytest.raises(ValueError, match="Index mode"):
        build_index(study, mode="semantic")
    with pytest.raises(ValueError, match="Search mode"):
        search_index(study, "weighted", mode="invalid")


def test_source_supported_flag_does_not_review_abstract_or_xml_passage(study, fake_model):
    file = study / "literature/records.json"
    records = json.loads(file.read_text())
    records[0]["claim_supported"] = True
    records[0]["local_claims"] = [{"claim": "Weighted restricted claim", "supported": True,
                                  "scope": "Abstract only", "location": "Abstract"}]
    file.write_text(json.dumps(records), encoding="utf-8")
    fulltext = study / "literature/fulltext/own.xml"
    fulltext.parent.mkdir()
    fulltext.write_text('<article><front><article-meta><article-id pub-id-type="pmid">123</article-id>'
                        '<article-id pub-id-type="doi">10.1/paper</article-id><title-group><article-title>Survey inference</article-title>'
                        '</title-group></article-meta></front><body><p>Weighted unreviewed XML passage.</p></body></article>', encoding="utf-8")
    build_index(study, mode="hybrid")
    hits = search_index(study, "weighted", source_id="PMID123", limit=20, mode="hybrid")["hits"]
    abstract = next(h for h in hits if h["evidence_class"] == "abstract")
    claim = next(h for h in hits if h["evidence_class"] == "local_claim_record")
    xml = next(h for h in hits if h["evidence_class"] == "fulltext_excerpt")
    assert abstract["source_support_recorded"] is True and abstract["claim_status"] is None
    assert not abstract["source_claim_supported"] and not abstract["claim_supported"]
    assert abstract["passage_verification"]["status"] == "unreviewed"
    assert xml["source_support_recorded"] is False and xml["claim_status"] is None
    assert not xml["source_claim_supported"] and not xml["claim_supported"]
    assert xml["passage_verification"]["status"] == "unreviewed"
    assert claim["claim_status"] is True
    assert claim["passage_verification"]["covered_claim"] == "Weighted restricted claim"
    assert claim["passage_verification"]["scope"] == "Abstract only"
