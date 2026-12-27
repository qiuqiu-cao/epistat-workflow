import importlib.util
from copy import deepcopy
from pathlib import Path
from epistat.core import default_config, digest, METHODS

from epistat import preflight as module


def fixture(tmp_path):
    config = default_config("example")
    files = {}
    for name in ["src/epistat/r/engine.R", "src/epistat/paired.py"]:
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("fixture bytes", encoding="utf-8")
        files[name] = digest(file)
    contract = {"schema_version": 1, "study_id": "example", "methods": METHODS,
                "config": {key: deepcopy(config[key]) for key in module.CONFIG_FIELDS},
                "implementation_files_sha256": files,
                "scenarios": ["MCAR_10", "MCAR_30", "MAR_10", "MAR_30", "MNAR_10", "MNAR_30"],
                "primary_comparison": {"scenario": "MAR_30", "first": "mi_design", "second": "mi_simple",
                                       "metric": "operational_coverage_difference"},
                "extensions_in_current_run": []}
    contract["config"]["formal_profile"] = deepcopy(config["profiles"]["formal"])
    return config, contract


def test_contract_rejects_silent_scope_or_iteration_changes(tmp_path):
    config, contract = fixture(tmp_path)
    assert module.contract_diagnostics(config, contract, tmp_path) == []
    config["profiles"]["formal"]["iterations"] = 12
    config["population"]["sampled_clusters"] = [2, 3, 4, 5]
    issues = module.contract_diagnostics(config, contract, tmp_path)
    assert any("formal_profile" in issue for issue in issues)
    assert any("population" in issue for issue in issues)


def test_contract_rejects_source_tamper_and_unimplemented_comparator(tmp_path):
    config, contract = fixture(tmp_path)
    (tmp_path / "src/epistat/r/engine.R").write_text("changed", encoding="utf-8")
    contract["methods"] = METHODS + ["multilevel_mi"]
    issues = module.contract_diagnostics(config, contract, tmp_path)
    assert any("source missing or changed" in issue for issue in issues)
    assert any("comparators differ" in issue for issue in issues)


def test_contract_rejects_extra_grid_and_unimplemented_extensions(tmp_path):
    config, contract = fixture(tmp_path)
    contract["scenarios"].append("MNAR_60")
    contract["extensions_in_current_run"] = ["PPS"]
    issues = module.contract_diagnostics(config, contract, tmp_path)
    assert any("scenario grid" in issue for issue in issues)
    assert any("unimplemented" in issue for issue in issues)


def test_contract_records_malformed_structure_and_boolean_schema(tmp_path):
    config, contract = fixture(tmp_path)
    assert module.contract_diagnostics(config, [], tmp_path)
    contract.update(schema_version=True, config=[], primary_comparison=[])
    issues = module.contract_diagnostics(config, contract, tmp_path)
    assert any("schema/study identity" in issue for issue in issues)
    assert any("config contract" in issue for issue in issues)
    assert any("Primary comparison" in issue for issue in issues)


def test_result_grid_requires_every_baseline_and_preserves_failures():
    import pandas as pd
    import pytest
    config = default_config("example")
    config["profiles"]["formal"]["repetitions"] = 2
    rows = [{"scenario": f"{m}_{round(r*100):02d}", "replicate": rep,
             "sample_seed": config["seed"]+rep*100, "method": method,
             "truth": 1+rep*.01, "status": "failed" if method == "mi_design" else "ok"}
            for m in config["missingness"]["mechanisms"] for r in config["missingness"]["rates"]
            for rep in [1, 2] for method in METHODS]
    frame = pd.DataFrame(rows)
    result = module.check_result_grid(frame, config)
    assert result["records"] == 60 and result["documented_failed_records"] == 12
    with pytest.raises(ValueError, match="Incomplete result grid"):
        module.check_result_grid(frame.iloc[1:], config)
    with pytest.raises(ValueError, match="Duplicate"):
        module.check_result_grid(pd.concat([frame, frame.iloc[:1]]), config)
    frame.loc[0, "truth"] = 100
    with pytest.raises(ValueError, match="truth differs"):
        module.check_result_grid(frame, config)
