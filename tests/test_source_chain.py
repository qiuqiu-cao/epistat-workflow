"""Verify provenance on synthetic files without contacting a data provider."""
from pathlib import Path

import pytest

from epistat import challenge, convergence, core, finish, source_chain
from epistat.contracts import RawDownloadReceipt


@pytest.fixture
def setup(tmp_path):
    (tmp_path / "data").mkdir()
    raw = tmp_path / "data/raw.txt"
    raw.write_bytes(b"value\n1\n")
    (tmp_path / "prep.py").write_text("# synthetic\n")
    (tmp_path / "data/dictionary.txt").write_text("synthetic field")
    receipt = RawDownloadReceipt("https://wwwn.cdc.gov/fixture", core.now(), core.digest(raw),
                                 "test-fixture", "data/raw.txt", raw.stat().st_size, "data/dictionary.txt")
    core.json_write(tmp_path / "receipt.json", receipt.to_dict())
    (tmp_path / "input.csv").write_bytes(raw.read_bytes())
    (tmp_path / "trial.R").write_text("# test")
    core.json_write(tmp_path / "result.json", {"fixture": 1})
    return dict(receipts=["receipt.json"], transforms=["prep.py"])


def trial(tmp_path):
    inputs = dict(data="input.csv", code="trial.R", protocol="prep.py", result="result.json")
    inputs["recalculation"] = "spec.json"
    core.json_write(tmp_path / "spec.json", {"fixture": {"op": "count", "column": "value"}})
    state = convergence.advance(tmp_path, "trial", inputs)
    convergence.advance(tmp_path, "trial", review=dict(
        context="independent", reviewer="fixture", decision="accept", snapshot=state["snapshot"],
        checks={k: {"passed": True, "evidence": "simulated test"} for k in convergence.CHECKS}))


@pytest.mark.parametrize("target", ["data/raw.txt", "receipt.json", "data/dictionary.txt", "prep.py",
                                    "input.csv", "protocol/provenance/trial.json"])
def test_registered_sources_block_tampering_before_and_after_run(tmp_path, setup, target):
    digest = source_chain.register(tmp_path, "trial", "input.csv", **setup)
    ok = source_chain.verify(tmp_path, "trial", "input.csv", sealed=digest)
    assert ok["authenticity"] == "UNVERIFIED" and ok["status"] == "bytes_match"
    trial(tmp_path)
    old = finish.run(tmp_path, lambda _: None)
    assert old["handoff"]["cases"][0]["provenance"]["registration"] == "supplemental"
    with (tmp_path / target).open("ab") as file:
        file.write(b" ")
    with pytest.raises(ValueError):
        source_chain.verify(tmp_path, "trial", "input.csv", sealed=digest)
    report = finish.run(tmp_path, lambda _: None)
    assert report["status"] == "blocked" and "handoff" not in report


@pytest.mark.parametrize("fault", ["incomplete", "missing", "altered"])
def test_source_failure_takes_precedence_over_recomputation(tmp_path, setup, monkeypatch, fault):
    import hashlib

    def run(script, table, design_family):
        return dict(code_sha256=hashlib.sha256(script.encode()).hexdigest(), status="ok",
                    data_sha256=core.digest(table), output={"n": 1}, health_audit={"passed": True},
                    raw_data_unmodified=True)

    monkeypatch.setattr(convergence.r_sandbox, "run_r_in_sandbox", run)
    source_chain.register(tmp_path, "trial", "input.csv", **setup)
    inputs = dict(data="input.csv", code="trial.R", protocol="prep.py")
    convergence.advance(tmp_path, "trial", inputs, run_r="general")
    assert finish.run(tmp_path, lambda _: None)["status"] == "continue"
    path = source_chain.manifest(tmp_path, "trial")
    ledger = tmp_path / "workflow/dry/trial/current.json"
    prior = ledger.read_bytes()
    if fault == "missing":
        path.unlink()
    elif fault == "incomplete":
        core.json_write(path, {"transforms": ["prep.py"]})
    else:
        (tmp_path / "data/raw.txt").write_text("value\n2\n")
    monkeypatch.setattr(core, "code_fingerprint", lambda: "new version")
    report = finish.inspect_study(tmp_path)
    assert report["status"] == "blocked" and not report["actions"]
    with pytest.raises((ValueError, OSError)):
        convergence.advance(tmp_path, "trial", run_r="general")
    assert ledger.read_bytes() == prior


def test_attach_supplement_needs_original_hashes_and_survives_deletion(tmp_path, setup):
    original = {p.relative_to(tmp_path).as_posix(): core.digest(p) for p in tmp_path.rglob("*") if p.is_file()}
    trial(tmp_path)
    for prior in (None, original | {"prep.py": "wrong"}):
        with pytest.raises(ValueError, match="previously"):
            source_chain.register(tmp_path, "trial", "input.csv", prior=prior, **setup)
    source_chain.register(tmp_path, "trial", "input.csv", prior=original, **setup)
    with pytest.raises(ValueError, match="replace"):
        source_chain.register(tmp_path, "trial", "input.csv", prior=original, **setup)
    assert finish.run(tmp_path, lambda _: None)["status"] == "ready_for_user"
    source_chain.manifest(tmp_path, "trial").unlink()
    for _ in range(2):
        report = finish.run(tmp_path, lambda _: None)
        assert report["status"] == "blocked" and report["blockers"][0]["reason"] == "missing_or_changed_seal"


def test_seal_detects_disappearing_receipt_chain_before_first_run(tmp_path, setup):
    source_chain.register(tmp_path, "trial", "input.csv", **setup)
    plan = dict(scope="synthetic", family="general", question="count?", estimand="count", dictionary="fixture",
                baseline="count rows", fields={"n": "count"}, claim="one", alternative="missing", decision="audit",
                gap="not real", if_refuted="stop",
                targets=[dict(field="n", source="fixture", location="row", value=1, tolerance=0)])
    core.json_write(tmp_path / "plan.json", plan)
    challenge.prepare(tmp_path, "trial", "plan.json", "input.csv")
    source_chain.manifest(tmp_path, "trial").unlink()
    with pytest.raises((OSError, ValueError)):
        convergence.advance(tmp_path, "trial", {"code": "trial.R"}, run_r="general")
    assert not (tmp_path / "workflow/dry_runs").exists()


@pytest.mark.parametrize("bad", ["../prep.py", "input.csv", "data/raw.txt", "workflow/hidden.R", "absolute"])
def test_no_unbound_inputs(tmp_path, setup, bad):
    if bad == "absolute":
        bad = str(Path(tmp_path / "prep.py").resolve())
    setup["transforms"] = [bad]
    with pytest.raises(ValueError):
        source_chain.register(tmp_path, "trial", "input.csv", **setup)
