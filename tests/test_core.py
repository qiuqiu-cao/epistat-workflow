from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from epistat import core


def config_file(tmp_path, monkeypatch, edit=None):
    monkeypatch.setattr(core, "STUDIES", tmp_path)
    config = core.default_config("example")
    if edit:
        edit(config)
    location = tmp_path / "example/config"
    location.mkdir(parents=True)
    (location / "study.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    return config


def test_valid_config_roundtrip(tmp_path, monkeypatch):
    config = config_file(tmp_path, monkeypatch)
    study, loaded = core.load_config("example")
    assert study == tmp_path / "example"
    assert loaded == config


@pytest.mark.parametrize("edit", [
    lambda c: c.update(schema_version=2),
    lambda c: c.update(study_id="mismatch"),
    lambda c: c.update(confidence=1),
    lambda c: c.update(seed=-1),
    lambda c: c.update(analysis_formula="y ~ x"),
    lambda c: c["population"].update(sampled_clusters=[3]),
    lambda c: c["population"].update(sampled_clusters=[1, 8, 11, 14]),
    lambda c: c["population"].update(sampled_clusters=[200, 8, 11, 14]),
    lambda c: c["population"].update(cluster_size=2),
    lambda c: c["profiles"]["smoke"].update(imputations=1),
    lambda c: c["profiles"]["smoke"].update(repetitions=0),
    lambda c: c["missingness"].update(rates=[0]),
    lambda c: c["missingness"].update(mechanisms=["unknown"]),
    lambda c: c["missingness"].update(mechanisms=[]),
    lambda c: c["missingness"].update(rates=[]),
    lambda c: c["missingness"].update(rates=[float("nan")]),
    lambda c: c.update(seed=12.5),
    lambda c: c["runtime"].update(timeout_seconds=0),
    lambda c: c["missingness"].update(rates=[0.101, 0.104]),
    lambda c: c["missingness"].update(mechanisms=["MCAR", "MCAR"]),
])
def test_invalid_scientific_config_refused(tmp_path, monkeypatch, edit):
    config_file(tmp_path, monkeypatch, edit)
    with pytest.raises(ValueError):
        core.load_config("example")


@pytest.mark.parametrize("name", ["../outside", "", "Uppercase", "x/y", "x\\y", "研究", "a" * 65])
def test_study_ids_cannot_escape_root(name):
    with pytest.raises(ValueError):
        core.study_path(name)


@pytest.fixture
def isolated_signature(monkeypatch):
    # Resume policy tested without network, R launch or reliance on installed package versions.
    monkeypatch.setattr(core, "r_info", lambda config: {"R": "4.4.1", "survey": "4.5"})
    monkeypatch.setattr(core, "dependencies", lambda: {"numpy": "2.3"})
    monkeypatch.setattr(core, "code_fingerprint", lambda: "code-A")


def test_resume_reuses_run_only_when_signature_is_identical(tmp_path, isolated_signature):
    config = core.default_config("test")
    run = core.create_run(tmp_path, config, "simulate", "smoke", extra={"data_sha256": "input-A"})
    resumed = core.create_run(tmp_path, config, "simulate", "smoke", resume=run.name,
                              extra={"data_sha256": "input-A"})
    assert resumed == run
    manifest = core.json_read(run / "manifest.json")
    assert manifest["resumed_at"]
    assert manifest["status"] == "running"


@pytest.mark.parametrize("change", ["config", "code", "python_packages", "r_packages", "inputs", "profile", "kind"])
def test_resume_refuses_changed_config_code_environment_and_data(tmp_path, monkeypatch, isolated_signature, change):
    config = core.default_config("test")
    run = core.create_run(tmp_path, config, "simulate", "smoke", extra={"data_sha256": "input-A"})
    args = {"kind": "simulate", "profile": "smoke", "resume": run.name, "extra": {"data_sha256": "input-A"}}
    changed = deepcopy(config)
    if change == "config":
        changed["seed"] += 1
    elif change == "code":
        monkeypatch.setattr(core, "code_fingerprint", lambda: "code-B")
    elif change == "python_packages":
        monkeypatch.setattr(core, "dependencies", lambda: {"numpy": "2.4"})
    elif change == "r_packages":
        monkeypatch.setattr(core, "r_info", lambda config: {"R": "4.4.1", "survey": "4.6"})
    elif change == "inputs":
        args["extra"]["data_sha256"] = "input-B"
    else:
        args[change] = "formal" if change == "profile" else "analyze"
    before = (run / "manifest.json").read_bytes()
    with pytest.raises(ValueError, match="Resume refused"):
        core.create_run(tmp_path, changed, **args)
    assert (run / "manifest.json").read_bytes() == before


def test_r_engine_is_part_of_code_signature():
    # The production R core must be under the signed tree; statistics-only changes invalidate resumes.
    engine = Path(core.__file__).parent / "r/engine.R"
    assert engine.is_file()
    assert engine.is_relative_to(core.ROOT / "src")


@pytest.mark.parametrize("name,delete", [("source_snapshot.zip", False), ("engine_snapshot.R", False), ("engine_snapshot.R", True)])
def test_resume_refuses_changed_or_missing_snapshots_before_manifest_mutation(tmp_path, isolated_signature, name, delete):
    config = core.default_config("test")
    run = core.create_run(tmp_path, config, "simulate", "smoke")
    before = (run / "manifest.json").read_bytes()
    if delete:
        (run / name).unlink()
    else:
        (run / name).write_bytes(b"altered")
    with pytest.raises(ValueError, match="snapshot integrity"):
        core.create_run(tmp_path, config, "simulate", "smoke", resume=run.name)
    assert (run / "manifest.json").read_bytes() == before


def test_execution_never_falls_back_to_current_engine_when_snapshot_is_missing(tmp_path, isolated_signature, monkeypatch):
    config = core.default_config("test")
    run = core.create_run(tmp_path, config, "simulate", "smoke")
    (run / "engine_snapshot.R").unlink()
    def must_not_launch(*args, **kwargs):
        raise AssertionError("Damaged run must not launch R")
    monkeypatch.setattr(core.subprocess, "run", must_not_launch)
    with pytest.raises(ValueError, match="snapshot integrity"):
        core.execute_r(run, {}, config)
    assert core.json_read(run / "manifest.json")["status"] == "failed"
    assert not (run / "job.json").exists()


def test_run_root_symlink_cannot_escape_the_study(tmp_path):
    study = tmp_path / "study"
    outside = tmp_path / "outside"
    study.mkdir(); outside.mkdir()
    try:
        (study / "runs").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks unavailable")
    with pytest.raises(ValueError, match="escapes"):
        core.create_run(study, core.default_config("example"), "simulate", "smoke")
    assert not list(outside.iterdir())
