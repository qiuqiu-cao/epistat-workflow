"""Positive and negative unit tests for typed domain contracts (`epistat.contracts`)."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import pytest

from epistat import contracts, core, review


# ---------------------------------------------------------------------------
# RunProfile
# ---------------------------------------------------------------------------
def test_validate_run_profile_accepts_known_and_rejects_unknown() -> None:
    assert contracts.validate_run_profile("smoke") == "smoke"
    assert contracts.validate_run_profile("demo") == "demo"
    assert contracts.validate_run_profile("formal") == "formal"
    for bad in ("prod", "FORMAL", "final", "", "test"):
        with pytest.raises(ValueError, match="Unknown run profile"):
            contracts.validate_run_profile(bad)


# ---------------------------------------------------------------------------
# EvidenceState
# ---------------------------------------------------------------------------
def test_evidence_state_keeps_four_states_strictly_independent_and_roundtrips() -> None:
    s0 = contracts.EvidenceState(source_id="PMID12345678")
    assert not s0.metadata_verified
    assert not s0.fulltext_fetched
    assert not s0.fulltext_read
    assert not s0.claim_supported

    # Metadata verification does not imply fulltext fetched/read/claim supported
    s1 = s0.mark_metadata_verified(doi_or_pmid="10.1000/test")
    assert s1.metadata_verified is True
    assert s1.fulltext_fetched is False
    assert s1.fulltext_read is False
    assert s1.claim_supported is False

    # Fetching fulltext NEVER marks it as read or supporting a claim
    s2 = s1.mark_fulltext_fetched()
    assert s2.fulltext_fetched is True
    assert s2.fulltext_read is False
    assert s2.claim_supported is False

    # Reading fulltext NEVER auto-marks claim_supported
    s3 = s2.mark_fulltext_read()
    assert s3.fulltext_read is True
    assert s3.claim_supported is False

    # Claim support requires fulltext_read=True and explicit source_location
    s4 = s3.mark_claim_supported("Table 2, p. 412")
    assert s4.claim_supported is True
    assert s4.source_location == "Table 2, p. 412"

    # Roundtrip via to_dict / from_record preserves all four states without implicit promotion
    dumped = s4.to_dict()
    rebuilt = contracts.EvidenceState.from_record(dumped)
    assert rebuilt == s4

    from_meta_only = contracts.EvidenceState.from_record(
        {"source_id": "PMID99", "doi": "10.1000/x", "metadata_verified": True, "fulltext_file": "fulltext/a.xml"}
    )
    assert from_meta_only.metadata_verified is True
    # A reference to a path cannot verify that its bytes were retrieved.
    assert from_meta_only.fulltext_fetched is False
    assert from_meta_only.fulltext_read is False
    assert from_meta_only.claim_supported is False


def test_evidence_state_rejects_invalid_shortcuts_and_non_bools() -> None:
    # Cannot read fulltext that has not been fetched
    with pytest.raises(ValueError, match="fulltext_fetched=False"):
        contracts.EvidenceState(source_id="S1", fulltext_fetched=False, fulltext_read=True)

    # Metadata verification alone CANNOT support a claim (strict four-state separation)
    with pytest.raises(ValueError, match="fulltext_read=False"):
        contracts.EvidenceState(
            source_id="S1", metadata_verified=True, claim_supported=True, source_location="Abstract"
        )

    # Cannot support claim without non-empty source_location even after reading full text
    with pytest.raises(ValueError, match="source_location"):
        contracts.EvidenceState(
            source_id="S1", fulltext_fetched=True, fulltext_read=True, claim_supported=True, source_location="   "
        )

    # Reject non-boolean status flags
    with pytest.raises(TypeError, match="must be a bool"):
        contracts.EvidenceState(source_id="S1", metadata_verified="yes")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# FormalApproval (unforgeable token)
# ---------------------------------------------------------------------------
def test_formal_approval_cannot_be_forged_directly_or_via_internal_helper() -> None:
    fake_sha = "a" * 64
    with pytest.raises(PermissionError, match="cannot be constructed directly"):
        contracts.FormalApproval(
            study_id="demo_study",
            review_id="rev_1",
            reviewer="self",
            reviewed_at="2026-11-24T10:00:00+08:00",
            binding_sha256=fake_sha,
        )

    # Even calling _issue_from_review from outside epistat.review is blocked!
    with pytest.raises(PermissionError, match="only be issued by epistat.review"):
        contracts.FormalApproval._issue_from_review(
            study_id="demo_study",
            review_id="rev_1",
            reviewer="attacker",
            reviewed_at="2026-11-24T10:00:00+08:00",
            binding_sha256=fake_sha,
        )


def test_formal_approval_issued_only_via_verified_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(core, "STUDIES", tmp_path / "studies")
    monkeypatch.setattr(core, "code_fingerprint", lambda: "fixed-code-hash")
    monkeypatch.setattr(review, "code_fingerprint", lambda: "fixed-code-hash")
    monkeypatch.setattr(review, "_validation_diagnostics", lambda binding: [])
    monkeypatch.setattr(review, "_runtime_diagnostics", lambda config: [])

    study = core.new_study("gov_contract_study")
    _, config = core.load_config("gov_contract_study")
    config["purpose"] = "Formal evaluation of survey missingness estimators"
    import yaml

    (study / "config" / "study.yaml").write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    plan_path = study / "protocol" / "formal_plan.yaml"
    plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
    plan["status"] = "formal"
    plan["purpose"] = "Formal simulation study evaluating design-aware MI coverage."
    for key in review.PLAN_FIELDS:
        plan[key] = f"Substantive pre-registered specification for {key} covering estimand and validation."
    plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")

    # Pending review must be rejected by issue_formal_approval
    rev_path = review.create_plan_review(study, config)
    rev_id = rev_path.parent.name
    with pytest.raises(ValueError):
        review.issue_formal_approval(study, config, rev_id)

    # Approve the review record legitimately
    record = core.json_read(rev_path)
    record.update(
        decision="approved",
        reviewer="independent_biostatistician",
        reviewed_at=core.now(),
        findings=[{"id": "F1", "description": "Checked design df formula", "resolved": True}],
        implementation_scope_checked=True,
        statistical_validation_checked=True,
    )
    core.json_write(rev_path, record)

    token = review.issue_formal_approval(study, config, rev_id)
    assert isinstance(token, contracts.FormalApproval)
    assert token.study_id == "gov_contract_study"
    assert token.review_id == rev_id
    assert token.reviewer == "independent_biostatistician"
    assert token.to_metadata()["review_id"] == rev_id

    # Valid formal StatisticalResultContract accepts the verified token
    res = contracts.StatisticalResultContract(
        run_id="20261124_simulate_formal",
        profile="formal",
        method="mi_design",
        n_attempted=2000,
        n_failed=5,
        mcse=0.0048,
        design_df=34.0,
        estimate=0.698,
        result_file="simulation_summary.csv",
        study_id="gov_contract_study",
        approval=token,
    )
    assert res.evidence_class == "FORMAL_REVIEWED_CONFIGURATION"
    assert res.n_successful == 1995
    assert res.failure_rate == pytest.approx(5 / 2000)

    # Formal result missing mcse, design_df, result_file, or mismatched study_id must fail
    with pytest.raises(ValueError, match="finite mcse"):
        contracts.StatisticalResultContract(
            run_id="r", profile="formal", method="mi_design", n_attempted=10, n_failed=0,
            mcse=None, design_df=10.0, result_file="sum.csv", approval=token,
        )
    with pytest.raises(ValueError, match="finite design_df"):
        contracts.StatisticalResultContract(
            run_id="r", profile="formal", method="mi_design", n_attempted=10, n_failed=0,
            mcse=0.01, design_df=None, result_file="sum.csv", approval=token,
        )
    with pytest.raises(ValueError, match="non-empty result_file"):
        contracts.StatisticalResultContract(
            run_id="r", profile="formal", method="mi_design", n_attempted=10, n_failed=0,
            mcse=0.01, design_df=10.0, result_file="", approval=token,
        )
    with pytest.raises(ValueError, match="does not match result study_id"):
        contracts.StatisticalResultContract(
            run_id="r", profile="formal", method="mi_design", n_attempted=10, n_failed=0,
            mcse=0.01, design_df=10.0, result_file="sum.csv", study_id="other_study", approval=token,
        )
    # Non-formal run carrying a FormalApproval token must fail
    with pytest.raises(ValueError, match="Only formal runs"):
        contracts.StatisticalResultContract(
            run_id="r", profile="demo", method="mi_design", n_attempted=10, n_failed=0,
            mcse=0.01, design_df=10.0, approval=token,
        )


# ---------------------------------------------------------------------------
# StatisticalResultContract
# ---------------------------------------------------------------------------
def test_statistical_result_contract_enforces_denominators_types_mcse_and_df() -> None:
    demo = contracts.StatisticalResultContract(
        run_id="20261124_simulate_demo",
        profile="demo",
        method="mi_design",
        n_attempted=100,
        n_failed=2,
        mcse=0.021,
        design_df=30.0,
    )
    assert demo.evidence_class == "DEMONSTRATION"
    assert demo.n_successful == 98

    with pytest.raises(ValueError, match="FormalApproval"):
        contracts.StatisticalResultContract(
            run_id="r1", profile="formal", method="mi_design", n_attempted=100, n_failed=0,
            mcse=0.01, design_df=30.0, result_file="s.csv", approval=None,
        )

    with pytest.raises(ValueError, match="n_failed"):
        contracts.StatisticalResultContract(
            run_id="r1", profile="demo", method="mi_design", n_attempted=10, n_failed=11,
            mcse=0.01, design_df=10.0,
        )

    # bool masquerading as int must fail
    with pytest.raises(TypeError, match="int \\(not bool\\)"):
        contracts.StatisticalResultContract(
            run_id="r1", profile="demo", method="mi_design", n_attempted=True, n_failed=0,  # type: ignore[arg-type]
            mcse=0.01, design_df=10.0,
        )

    with pytest.raises(ValueError, match="design_df"):
        contracts.StatisticalResultContract(
            run_id="r1", profile="demo", method="mi_design", n_attempted=10, n_failed=0,
            mcse=0.01, design_df=0.0,
        )

    with pytest.raises(ValueError, match="finite number"):
        contracts.StatisticalResultContract(
            run_id="r1", profile="demo", method="mi_design", n_attempted=10, n_failed=0,
            mcse=float("nan"), design_df=10.0,
        )


# ---------------------------------------------------------------------------
# RawDownloadReceipt
# ---------------------------------------------------------------------------
def test_raw_download_receipt_enforces_sha_readonly_escape_and_no_fallback(tmp_path: Path) -> None:
    raw_file = tmp_path / "data" / "raw" / "DEMO_J.xpt"
    raw_file.parent.mkdir(parents=True)
    payload = b"HEADER RECORD*******LIBRARY HEADER RECORD"
    raw_file.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()

    receipt = contracts.RawDownloadReceipt(
        source_url="https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2017/DataFiles/DEMO_J.xpt",
        downloaded_at="2026-11-24T12:00:00Z",
        sha256=digest,
        file_format="SAS XPORT",
        local_path="data/raw/DEMO_J.xpt",
        bytes_size=len(payload),
        data_dictionary_path="https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2017/DataFiles/DEMO_J.htm",
        read_only_enforced=False,
    )
    receipt.verify_on_disk(tmp_path)

    # Read-only enforcement check: fails while writable, passes once read-only bit set
    ro_receipt = contracts.RawDownloadReceipt(
        source_url=receipt.source_url,
        downloaded_at=receipt.downloaded_at,
        sha256=digest,
        file_format=receipt.file_format,
        local_path=receipt.local_path,
        bytes_size=len(payload),
        data_dictionary_path=receipt.data_dictionary_path,
        read_only_enforced=True,
    )
    with pytest.raises(PermissionError, match="writable"):
        ro_receipt.verify_on_disk(tmp_path)
    os.chmod(raw_file, stat.S_IREAD)
    try:
        ro_receipt.verify_on_disk(tmp_path)
    finally:
        os.chmod(raw_file, stat.S_IREAD | stat.S_IWRITE)

    # Same-length byte tampering must specifically trigger SHA-256 mismatch
    same_len_tamper = b"X" + payload[1:]
    assert len(same_len_tamper) == len(payload)
    raw_file.write_bytes(same_len_tamper)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        receipt.verify_on_disk(tmp_path)

    # Missing file triggers FileNotFoundError
    raw_file.unlink()
    with pytest.raises(FileNotFoundError):
        receipt.verify_on_disk(tmp_path)

    # Path escape rejected
    esc = contracts.RawDownloadReceipt(
        source_url=receipt.source_url,
        downloaded_at=receipt.downloaded_at,
        sha256=digest,
        file_format=receipt.file_format,
        local_path="../outside.xpt",
        bytes_size=len(payload),
        data_dictionary_path=receipt.data_dictionary_path,
    )
    with pytest.raises(ValueError, match="escapes root"):
        esc.verify_on_disk(tmp_path)

    # Zero-byte raw file, empty data_dictionary_path, and simulated fallback must fail
    with pytest.raises(ValueError, match="bytes_size must be >= 1"):
        contracts.RawDownloadReceipt(
            source_url=receipt.source_url, downloaded_at=receipt.downloaded_at, sha256=digest,
            file_format="SAS XPORT", local_path="data/raw/a.xpt", bytes_size=0, data_dictionary_path="dict.csv",
        )
    with pytest.raises(ValueError, match="data_dictionary_path"):
        contracts.RawDownloadReceipt(
            source_url=receipt.source_url, downloaded_at=receipt.downloaded_at, sha256=digest,
            file_format="SAS XPORT", local_path="data/raw/a.xpt", bytes_size=10, data_dictionary_path=" ",
        )
    with pytest.raises(ValueError, match="simulated fallback"):
        contracts.RawDownloadReceipt(
            source_url=receipt.source_url, downloaded_at=receipt.downloaded_at, sha256=digest,
            file_format="SAS XPORT", local_path="data/raw/a.xpt", bytes_size=10,
            data_dictionary_path="dict.csv", is_simulated_fallback=True,
        )
