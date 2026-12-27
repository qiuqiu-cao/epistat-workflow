"""Disposable retained-run and document-tool fixtures. No live study or renderer is executed."""
import importlib.util
from pathlib import Path
import sys
import zipfile

import pytest

from epistat import core, exports


def _script():
    target = Path(__file__).parents[1] / "scripts/verify_delivery.py"
    spec = importlib.util.spec_from_file_location("delivery_probe", target)
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    return api


def _checkpoint(config, *, all_failed=False):
    from scipy.special import stdtrit
    width = float(stdtrit(4, 0.975))
    rows = []
    for method in core.METHODS:
        row = {"method": method, "truth": 0.0, "status": "failed", "error": "synthetic method failure"}
        if not all_failed and method == "complete_reference":
            row = {"method": method, "truth": 0.0, "status": "ok", "estimate": 0.0, "lower": -width,
                   "upper": width, "covered": True, "n": 3, "se": 1.0, "variance": 1.0, "df": 4}
        rows.append(row)
    return {"scenario": "MCAR_10", "replicate": 1, "sample_seed": config["seed"] + 100,
            "mechanism": "MCAR", "rate": 0.1, "truth": 0.0, "sample_n": 3, "population_n": 10,
            "missing_fraction": 0, "records": rows, "elapsed_seconds": 0.1}


@pytest.fixture
def project(tmp_path, monkeypatch):
    api = _script()
    monkeypatch.setattr(api, "ROOT", tmp_path)
    monkeypatch.setattr(core, "ROOT", tmp_path)
    monkeypatch.setattr(core, "STUDIES", tmp_path / "studies")
    a = tmp_path / "studies/alpha"
    config = core.default_config("alpha")
    config["missingness"] = {"mechanisms": ["MCAR"], "rates": [0.1]}
    for profile in ("demo", "smoke"):
        config["profiles"][profile]["repetitions"] = 1
    core.json_write(a / "config/study.yaml", config)
    engine = tmp_path / "src/epistat/r/engine.R"
    engine.parent.mkdir(parents=True)
    engine.write_text("# synthetic fixture only\n", encoding="utf-8")
    left, right, smoke = tmp_path / ".development-runs/left", a / "runs/right", a / "runs/smoke"
    for run in (left, right, smoke):
        profile = "smoke" if run == smoke else "demo"
        key = "checkpoints/MCAR_10_r0001.json"
        checkpoint = _checkpoint(config)
        if run == right:
            checkpoint["elapsed_seconds"] = 2.5
        core.json_write(run / key, checkpoint)
        core.json_write(run / "config_snapshot.json", config)
        core.json_write(run / "job.json", {"operation": "simulate", "config": config, "profile": profile,
                                           "checkpoint_dir": str(run / "checkpoints")})
        (run / "engine_snapshot.R").write_bytes(engine.read_bytes())
        with zipfile.ZipFile(run / "source_snapshot.zip", "w") as archive:
            archive.write(engine, "src/epistat/r/engine.R")
        core.json_write(run / "manifest.json", {"status": "complete", "run_id": run.name, "schema_version": 2,
            "engine_sha256": core.digest(engine), "source_archive_sha256": core.digest(run / "source_snapshot.zip"),
            "execution_files": {key: core.digest(run / key)},
            "signature": {"profile": profile, "kind": "simulate", "config": config, "code_sha256": core.code_fingerprint()}})
    return api, left, right, smoke, a / "reports/result.json"


def run_report(project, monkeypatch, *args):
    api, left, right, smoke, output = project
    monkeypatch.setattr(sys, "argv", ["verify_delivery", "--first", str(left), "--second", str(right),
                                    "--output", str(output), *map(str, args)])
    api.main()
    return core.json_read(output)


def replace_fixture_checkpoint(run, fn):
    key = "checkpoints/MCAR_10_r0001.json"
    data = core.json_read(run / key)
    fn(data)
    core.json_write(run / key, data)
    meta = core.json_read(run / "manifest.json")
    meta["execution_files"][key] = core.digest(run / key)
    core.json_write(run / "manifest.json", meta)


@pytest.mark.parametrize("issue", ["null", "empty", "placeholders", "boolean", "duplicate", "no_failure_reason",
                                    "coverage_type", "float_int", "changed_receipt", "alias"])
def test_invalid_comparison_cannot_return_success(project, monkeypatch, issue):
    _, left, right, _, output = project
    for run in (left, right):
        def change(data):
            rows = data["records"]
            if issue == "null":
                data["records"] = [None]
            if issue == "empty":
                data["records"] = []
            if issue == "placeholders":
                data["records"] = [{} for _ in rows]
            if issue == "duplicate":
                rows[1] = rows[0]
            if issue == "no_failure_reason":
                rows[1].pop("error")
            if issue == "coverage_type":
                rows[0]["covered"] = 1
            if issue == "boolean":
                rows[0]["extra"] = False if run == left else 0
            if issue == "float_int":
                rows[0]["extra"] = 1 if run == left else 1.0

        replace_fixture_checkpoint(run, change)
    if issue == "changed_receipt":
        with (left / "checkpoints/MCAR_10_r0001.json").open("a") as stream:
            stream.write("\n")
    if issue == "alias":
        (right / "checkpoints/MCAR_10_r0001.json").unlink()
        (right / "checkpoints/MCAR_10_r0001.json").hardlink_to(left / "checkpoints/MCAR_10_r0001.json")
    with pytest.raises((ValueError, RuntimeError, PermissionError)):
        run_report(project, monkeypatch)
    assert not output.exists()


def test_exact_equality_includes_failed_rows_and_allows_elapsed_time(project, monkeypatch):
    out = run_report(project, monkeypatch)
    assert out["normalized_first_sha256"] == out["normalized_second_sha256"]
    assert out["all_core_results_equal"] and out["records_compared"] == len(core.METHODS)
    assert out["failed_records"] == len(core.METHODS) - 1
    assert out["scientific_approval"] == "UNVERIFIED"


def test_equal_all_failed_runs_do_not_supply_successes(project, monkeypatch):
    for run in project[1:3]:
        config = core.json_read(run / "config_snapshot.json")
        replace_fixture_checkpoint(run, lambda x: x.update(_checkpoint(config, all_failed=True)))
    out = run_report(project, monkeypatch)
    assert out["failed_records"] == out["records_compared"] == len(core.METHODS)
    assert out["successful_records"] == 0 and out["scientific_approval"] == "UNVERIFIED"


@pytest.mark.parametrize("issue", ["imports", "other", "unfinished", "job", "identity", "missing", "profile",
                                    "record", "config", "snapshot", "execution", "alias"])
def test_bad_smoke_identity_or_receipt_never_launches_cli(project, tmp_path, monkeypatch, issue):
    api, _, _, smoke, dest = project
    if issue in ("imports", "other"):
        import shutil
        path = tmp_path / ("imports/studies" if issue == "imports" else "studies") / "beta/runs/smoke"
        shutil.copytree(smoke, path)
        smoke = path
    elif issue in ("unfinished", "identity", "profile", "execution"):
        m = core.json_read(smoke / "manifest.json")
        if issue == "unfinished":
            m["status"] = "running"
        elif issue == "identity":
            m["run_id"] = "wrong"
        elif issue == "profile":
            m["signature"]["profile"] = "demo"
        else:
            m["execution_files"] = {}
        core.json_write(smoke / "manifest.json", m)
    elif issue == "missing":
        (smoke / "checkpoints/MCAR_10_r0001.json").unlink()
    elif issue == "record":
        replace_fixture_checkpoint(smoke, lambda data: data.update(records=[None]))
    elif issue == "job":
        core.json_write(smoke / "job.json", {})
    elif issue == "config":
        core.json_write(smoke / "config_snapshot.json", {})
    elif issue == "snapshot":
        (smoke / "source_snapshot.zip").write_bytes(b"changed")
    elif issue == "alias":
        (tmp_path / "alias.json").hardlink_to(smoke / "manifest.json")
    monkeypatch.setattr(api.subprocess, "run", lambda *a, **kw: pytest.fail("dispatched a real resume"))
    with pytest.raises((ValueError, PermissionError, RuntimeError)):
        run_report(project, monkeypatch, "--smoke", smoke)
    assert not dest.exists()


def fake_runtime(root):
    cfg = {"bundle_version": "1.0"}
    for key in ("node", "python", "node_modules", "render_docx", "presentation_skill", "soffice",
                "poppler_bin", "doc_pydeps", "ppt_effects_root", "ppt_master_root", "open_kimi_ppt_root"):
        path = root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        if key in {"node", "python", "render_docx", "soffice"}:
            path.write_bytes(b"fixture only")
        else:
            path.mkdir(exist_ok=True)
        cfg[key] = str(path)
    return cfg


@pytest.mark.parametrize("field", ["node", "python", "node_modules", "render_docx", "presentation_skill", "soffice",
                                  "poppler_bin", "doc_pydeps", "ppt_effects_root", "ppt_master_root", "open_kimi_ppt_root"])
def test_runtime_rejects_any_field_from_untrusted_material(tmp_path, field):
    project = tmp_path / "project"
    runtime = fake_runtime(tmp_path / "explicit-tools")
    assert exports._runtime(project, runtime)["python"] == runtime["python"]
    for source in ("studies/alpha/results", "studies/beta/manuscript", "library", "workflow/tasks/outputs"):
        bad = fake_runtime(project / source)
        with pytest.raises((ValueError, PermissionError)):
            exports._runtime(project, {**runtime, field: bad[field]})


def test_runtime_rejects_tool_alias_and_rechecks_bundle_selection(tmp_path, monkeypatch):
    project = tmp_path / "project"
    provided = fake_runtime(tmp_path / "explicit-tools")
    foreign = fake_runtime(project / "studies/beta")
    alias = tmp_path / "explicit-tools/alias"
    alias.hardlink_to(foreign["python"])
    with pytest.raises((ValueError, PermissionError)):
        exports._runtime(project, {**provided, "python": str(alias)})
    monkeypatch.setattr(exports, "_resolve_runtime_paths", lambda rt: {**rt, "render_docx": foreign["render_docx"]})
    with pytest.raises((ValueError, PermissionError)):
        exports._runtime(project, provided)


def test_rotated_installation_is_still_usable(tmp_path):
    project = tmp_path / "project"
    rt = fake_runtime(tmp_path / "explicit-tools")
    bundle = tmp_path / "tool-cache"
    new_doc = bundle / "documents/1.1/skills/documents/render_docx.py"
    new_doc.parent.mkdir(parents=True)
    new_doc.write_text("# fixture\n", encoding="utf-8")
    new_pres = bundle / "presentations/1.1/skills/presentations"
    new_pres.mkdir(parents=True)
    rt.update(render_docx=str(bundle / "documents/1.0/skills/documents/render_docx.py"))
    observed = exports._runtime(project, rt)
    assert observed["render_docx"] == str(new_doc) and observed["presentation_skill"] == str(new_pres)


def test_local_synthetic_repeat_can_be_rechecked(project, monkeypatch):
    api, _, repeat, _, report = project
    for _ in range(2):
        value = run_report(project, monkeypatch)
        assert value["records_compared"] == len(core.METHODS)
    unchanged = core.digest(report)
    with pytest.raises(ValueError, match="own reproduction"):
        run_report((api, repeat, repeat, None, report), monkeypatch)
    assert core.digest(report) == unchanged


def test_real_check_resume_cli_confirms_matching_frozen_grid_without_writes(project, tmp_path, monkeypatch):
    # Only copy trusted source, no projects, packages, credentials, or study files.
    import shutil
    origin = Path(__file__).parents[1] / "src/epistat"
    for py in origin.rglob("*.py"):
        dest = tmp_path / "src/epistat" / py.relative_to(origin)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(py, dest)
    _, _, _, smoke, report = project
    studies = tmp_path / "studies"

    def retained():
        return {p: (core.digest(p), p.stat().st_mtime_ns) for p in studies.rglob("*")
                if p.is_file() and p != report}

    before = retained()
    value = run_report(project, monkeypatch, "--smoke", smoke)
    assert retained() == before
    audit = value["smoke_preflight"]
    assert audit["mode"] == "read_only" and not audit["resumed"] and audit["completed_grid_verified"]
    assert audit["runtime_compatibility"] == "not_probed"
    assert not audit["code_matches_current"]  # copied code postdates the fixture
    assert audit["engine_matches_current"] and audit["checkpoints"] == 1


@pytest.mark.parametrize("where", ["studies/alpha", "studies/beta", "library", "workflow/tasks"])
def test_r_discovery_does_not_authorize_study_programs(tmp_path, monkeypatch, where):
    project = tmp_path / "fixture"
    monkeypatch.setattr(core, "ROOT", project)
    candidate = project / where / "Rscript.exe"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("# synthetic command, not executable evidence\n", encoding="utf-8")
    candidate.chmod(0o700)
    monkeypatch.setenv("EPISTAT_RSCRIPT", str(candidate))
    with pytest.raises(PermissionError):
        core.rscript_path()


def test_rejected_renderer_never_reaches_version_selection(tmp_path, monkeypatch):
    root = tmp_path / "project"
    runtime = fake_runtime(tmp_path / "tools")
    runtime["render_docx"] = str(root / "studies/alpha/oldversion/skills/documents/render_docx.py")
    monkeypatch.setattr(exports, "_resolve_runtime_paths", lambda value: pytest.fail("must check old location first"))
    with pytest.raises(PermissionError):
        exports._runtime(root, runtime)


def test_smoke_configuration_must_match_retained_source_even_if_receipt_matches(project, monkeypatch):
    api, _, _, smoke, _ = project
    archive = smoke / "source_snapshot.zip"
    archive.write_bytes(b"damaged fixture")
    receipt = core.json_read(smoke / "manifest.json")
    receipt["source_archive_sha256"] = core.digest(archive)
    core.json_write(smoke / "manifest.json", receipt)
    monkeypatch.setattr(api.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected launch"))
    with pytest.raises(ValueError, match="archive"):
        run_report(project, monkeypatch, "--smoke", smoke)


@pytest.mark.parametrize("field,value", [
    ("profiles.demo.repetitions", True), ("profiles.demo.repetitions", 1.0),
    ("profiles.demo.repetitions", "1"), ("profiles.demo.repetitions", 0),
    ("profiles.demo.imputations", 3.0), ("profiles.demo.iterations", True),
    ("population.strata", 4.0), ("population.cluster_size", 30.0),
    ("population.clusters_per_stratum", 200.0), ("population.sampled_clusters", [5.0, 8, 11, 14]),
    ("nhanes.imputations", 20.0), ("nhanes.iterations", True),
    ("nhanes.adult_min_age", True), ("schema_version", True),
    ("runtime.timeout_seconds", True), ("seed", True),
])
def test_two_malformed_configurations_never_define_a_denominator(project, monkeypatch, field, value):
    from epistat import simulation_contract

    _, left, right, _, output = project
    for run in (left, right):
        meta = core.json_read(run / "manifest.json")
        config = meta["signature"]["config"]
        replace_fixture_checkpoint(run, lambda x: x.update(_checkpoint(config, all_failed=True)))
        body = config
        *parts, key = field.split(".")
        for part in parts:
            body = body[part]
        body[key] = value
        meta["execution_files"] = core.json_read(run / "manifest.json")["execution_files"]
        core.json_write(run / "manifest.json", meta)
        core.json_write(run / "config_snapshot.json", config)
    core.json_write(right.parent.parent / "config/study.yaml", config)
    with pytest.raises(ValueError):
        run_report(project, monkeypatch)
    assert not output.exists()
    with pytest.raises(ValueError):
        core.load_config("alpha")
    with pytest.raises(ValueError):
        simulation_contract.validate_run_grid(left, meta["signature"], partial=True)
    monkeypatch.setattr(core, "r_info", lambda *_: pytest.fail("R preflight reached before config validation"))
    with pytest.raises(ValueError):
        core.create_run(right.parent.parent, config, "simulate", "demo")


def test_boolean_repetition_is_not_an_integer_in_dataframe_or_formal_contract():
    from copy import deepcopy
    import pandas as pd
    from epistat import simulation_contract as sc

    config = core.default_config("alpha")
    config["missingness"] = {"mechanisms": ["MCAR"], "rates": [0.1]}
    config["profiles"]["formal"]["repetitions"] = 1
    rows = [{"scenario": "MCAR_10", "replicate": 1, "sample_seed": config["seed"] + 100,
             "method": method, "truth": 0.1, "status": "failed"} for method in core.METHODS]
    original = pd.DataFrame(rows)
    assert sc.check_result_grid(original, config)["documented_failed_records"] == len(core.METHODS)
    altered = original.copy()
    altered["replicate"] = True
    with pytest.raises(ValueError):
        sc.check_result_grid(altered, config)
    other = deepcopy(config)
    other["profiles"]["formal"]["repetitions"] = True
    with pytest.raises(ValueError):
        sc.check_result_grid(original, other)
    contract = {key: config[key] for key in sc.CONFIG_FIELDS}
    contract["formal_profile"] = other["profiles"]["formal"]
    issues = sc.contract_diagnostics(config, {"config": contract})
    assert any("formal_profile" in issue for issue in issues)


def test_historical_read_only_comparison_does_not_issue_an_execution_receipt(project, monkeypatch):
    for run in project[1:3]:
        meta = core.json_read(run / "manifest.json")
        meta["schema_version"] = 1
        del meta["execution_files"]
        core.json_write(run / "manifest.json", meta)
    out = run_report(project, monkeypatch)
    assert out["receipt_present"] == {"first": False, "second": False}
    assert out["scientific_approval"] == "UNVERIFIED"
    assert all("execution_files" not in core.json_read(p / "manifest.json") for p in project[1:3])


def test_a_boolean_manifest_version_cannot_exempt_execution_files(project, monkeypatch):
    for run in project[1:3]:
        meta = core.json_read(run / "manifest.json")
        meta["schema_version"] = True
        del meta["execution_files"]
        core.json_write(run / "manifest.json", meta)
    with pytest.raises(ValueError):
        run_report(project, monkeypatch)
    assert not project[-1].exists()
