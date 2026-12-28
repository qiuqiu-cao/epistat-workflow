from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
import importlib.metadata
import math
import os
from typing import Any
import zipfile

from .contracts import RunProfile, validate_run_profile

ROOT: Path = Path(__file__).resolve().parents[2]
STUDIES: Path = ROOT / "studies"
METHODS: list[str] = ["complete_reference", "complete_case", "mean_imputation", "mi_simple", "mi_design"]

def now() -> str:
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")

def digest(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def json_write(path: str | Path, value: Any) -> None:
    from .isolation import guard_write
    path = Path(path)
    # Windows tempfile retries PermissionError as a name collision. Fail before allocating.
    guard_write(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Allocate a private file for this write. Never open an existing .tmp file or follow its links.
    payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".write-", suffix=".tmp")
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)

def strict_json(raw: str | bytes, *, label: str = "JSON") -> Any:
    """Reject ambiguous evidence before a second value can replace the first."""
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError(f"Duplicate {label} key")
        return values

    def finite(value: str) -> float:
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("Nonfinite JSON number")
        return number
    return json.loads(raw, object_pairs_hook=unique, parse_float=finite, parse_constant=finite)

def json_read(path: str | Path) -> Any:
    return strict_json(Path(path).read_text(encoding="utf-8-sig"))

def code_fingerprint() -> str:
    files = sorted((ROOT / "src").rglob("*.py")) + sorted((ROOT / "src").rglob("*.R"))
    h = hashlib.sha256()
    for path in files:
        h.update(path.relative_to(ROOT).as_posix().encode())
        h.update(path.read_bytes())
    return h.hexdigest()

def study_path(name: str) -> Path:
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name):
        raise ValueError("Study ID must be 1–64 ASCII characters: lowercase letters, digits, '-' or '_'.")
    from .isolation import bind_study, require_study
    study = require_study(STUDIES / name, STUDIES)
    bind_study(study)
    return study

def default_config(name):
    return {
        "schema_version": 1, "study_id": name, "seed": 20261007,
        "purpose": "Demonstration; not publication evidence", "confidence": 0.95,
        "estimand": "finite_population_linear_projection_coefficient_x",
        "analysis_formula": "y ~ x + z + sex",
        "population": {"strata": 4, "clusters_per_stratum": 200, "cluster_size": 30,
                       "sampled_clusters": [5, 8, 11, 14], "cluster_sd": 0.7},
        "missingness": {"mechanisms": ["MCAR", "MAR", "MNAR"], "rates": [0.1, 0.3]},
        "profiles": {"smoke": {"repetitions": 3, "imputations": 3, "iterations": 2},
                     "demo": {"repetitions": 100, "imputations": 10, "iterations": 5},
                     "formal": {"repetitions": 2000, "imputations": 20, "iterations": 10}},
        "nhanes": {"cycle": "2015-2016", "adult_min_age": 20, "imputations": 20, "iterations": 5},
        "runtime": {"rscript": None, "timeout_seconds": 14400},
    }

def new_study(name):
    import yaml
    path = study_path(name)
    if path.exists():
        raise ValueError(f"Study already exists: {path}")
    for folder in ["config", "literature", "protocol", "data/raw", "data/processed", "runs", "reports", "manuscript", "knowledge", "workflow"]:
        (path / folder).mkdir(parents=True, exist_ok=True)
    (path / "config/study.yaml").write_text(yaml.safe_dump(default_config(name), sort_keys=False), encoding="utf-8")
    (path / "protocol/project_context.md").write_text(
        "# Project context\n\nStatus: DEMONSTRATION / research question not yet novelty-verified.\n\n"
        "Question: Which missing-data workflows retain reliable interval inference under complex sampling?\n\n"
        "Target: finite-population associational regression projection, not a causal effect.\n\n"
        "Venue: English epidemiology/biostatistics journal; target journal remains to be selected after evidence review.\n",
        encoding="utf-8")
    (path / "manuscript/claim_evidence.csv").write_text("claim_id,claim,run_id,result_file,source_id,verification_status,result_location,evidence_class,scope_note\n", encoding="utf-8")
    from .review import ensure_formal_plan
    ensure_formal_plan(path, default_config(name))
    return path


def new_general_study(name, title=None):
    """Create a general (non-simulation) observational/clinical/software study directory."""
    path = study_path(name)
    if path.exists():
        raise ValueError(f"Study already exists: {path}")
    for folder in ["config", "literature", "protocol", "data/raw", "data/processed",
                   "results", "manuscript", "knowledge", "workflow", "exports"]:
        (path / folder).mkdir(parents=True, exist_ok=True)
    json_write(path / "config/study_meta.json", {
        "schema_version": 1,
        "study_id": name,
        "study_kind": "general",
        "title": title or name,
        "created_at": now(),
    })
    (path / "protocol/project_context.md").write_text(
        f"# {title or name}\n\nStatus: DEMONSTRATION / general non-simulation study.\n",
        encoding="utf-8",
    )
    (path / "manuscript/claim_evidence.csv").write_text(
        "claim_id,claim,run_id,result_file,source_id,verification_status,result_location,evidence_class,scope_note\n",
        encoding="utf-8",
    )
    return path


def resolve_study(name):
    """Resolve a study directory for generic commands without requiring simulation config.

    Simulation studies (carrying config/study.yaml) still undergo strict load_config validation.
    General studies (without config/study.yaml) return (path, None).
    """
    path = study_path(name)
    if not path.is_dir():
        raise ValueError(f"Study directory does not exist: {path}")
    if (path / "config/study.yaml").is_file():
        return load_config(name)
    return path, None

def load_config(name):
    import yaml
    path = study_path(name)
    file = path / "config/study.yaml"
    config = yaml.safe_load(file.read_text(encoding="utf-8"))
    validate_simulation_config(config)
    if config["study_id"] != name:
        raise ValueError("Invalid config schema or study ID")
    return path, config


def validate_simulation_config(config, profile=None):
    """Check the raw configuration before range(), counting, R preflight or grid reuse."""
    if not isinstance(config, dict):
        raise ValueError("Simulation configuration must be an object")
    try:
        _validate_simulation_fields(config, profile)
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("Malformed or incomplete simulation configuration") from exc


def seed_layout(scenarios: int, repetitions: int) -> tuple[int, int]:
    """Mirror simulation_seeds in engine.R for locked inputs and downstream validation."""
    stride = max(100, scenarios + 1)
    return stride, max(500000, (repetitions + 1) * stride)


def _validate_simulation_fields(config, profile):
    def count(value, minimum):
        return type(value) is int and value >= minimum

    pop = config["population"]
    sd = pop["cluster_sd"]
    if type(sd) not in (float, int) or not math.isfinite(sd) or sd < 0:
        raise ValueError("cluster_sd must be finite and nonnegative")
    if not count(config["schema_version"], 1) or config["schema_version"] != 1:
        raise ValueError("Invalid config schema or study ID")
    if config["analysis_formula"] != "y ~ x + z + sex" or config["estimand"] != "finite_population_linear_projection_coefficient_x":
        raise ValueError("v1 supports the documented continuous-outcome regression estimand only")
    if (not count(pop["strata"], 1) or not count(pop["cluster_size"], 3)
            or not count(pop["clusters_per_stratum"], 3)
            or not isinstance(pop["sampled_clusters"], list)
            or pop["strata"] != len(pop["sampled_clusters"])):
        raise ValueError("Invalid population dimensions")
    if any(not count(n, 2) or n >= pop["clusters_per_stratum"] for n in pop["sampled_clusters"]):
        raise ValueError("Each stratum needs >=2 sampled PSUs and fewer than the population PSU count")
    if (not 0 < config["confidence"] < 1 or not isinstance(config["seed"], int)
            or isinstance(config["seed"], bool) or not 0 <= config["seed"] < 2_000_000_000):
        raise ValueError("Invalid confidence or seed")
    if profile is not None:
        validate_run_profile(profile)
    profiles = config["profiles"]
    if not isinstance(profiles, dict) or not profiles or (profile is not None and profile not in profiles):
        raise ValueError("Missing or invalid simulation profile")
    for settings in profiles.values():
        if (not count(settings["repetitions"], 1) or not count(settings["imputations"], 2)
                or not count(settings["iterations"], 1)):
            raise ValueError("Profiles require integer repetitions>=1, imputations>=2, iterations>=1")
    if "nhanes" in config:
        analysis = config["nhanes"]
        if (not count(analysis["imputations"], 2) or not count(analysis["iterations"], 1)
                or not count(analysis["adult_min_age"], 0) or analysis["adult_min_age"] > 80):
            raise ValueError("NHANES counts and minimum age must be integers in range")
    rates = config["missingness"]["rates"]
    mechanisms = config["missingness"]["mechanisms"]
    if not isinstance(rates, list) or not isinstance(mechanisms, list) or not rates or not mechanisms:
        raise ValueError("Missingness rates and mechanisms must be non-empty")
    if any(not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate <= 0 or rate >= 1 for rate in rates):
        raise ValueError("Missingness rates must be between 0 and 1")
    if len({round(rate*100) for rate in rates}) != len(rates):
        raise ValueError("Missingness rates produce duplicate rounded-percent scenario labels")
    if len(set(mechanisms)) != len(mechanisms):
        raise ValueError("Duplicate missingness mechanisms")
    if not set(mechanisms).issubset({"MCAR", "MAR", "MNAR"}):
        raise ValueError("Unknown missingness mechanism")
    # Mirror simulation_seeds in engine.R. Deliberately share samples across scenarios.
    scenarios = len(rates) * len(mechanisms)
    repetitions = max(s["repetitions"] for s in profiles.values())
    stride, offset = seed_layout(scenarios, repetitions)
    if config["seed"] + stride * repetitions + scenarios + offset > 2147483647:
        raise ValueError("Simulation exceeds the supported R seed range")
    timeout = config["runtime"]["timeout_seconds"]
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Runtime timeout must be positive and finite")

def rscript_path(config=None):
    from .runtime import resolve_rscript
    from .isolation import require_tool_path
    chosen = resolve_rscript(config)
    return str(require_tool_path(chosen["path"], ROOT, rscript=chosen["source"] == "environment"))


def r_environment():
    from .runtime import build_r_environment
    return build_r_environment(ROOT)


def r_info(config=None):
    expression = '.libPaths(c(Sys.getenv("R_LIBS_USER"), .libPaths())); p<-c("survey","mice","mitools","jsonlite","renv"); for(x in p) cat(x,"=",if(requireNamespace(x,quietly=TRUE)) as.character(packageVersion(x)) else "MISSING","\\n",sep=""); cat("R=",as.character(getRversion()),"\\n",sep="")'
    proc = subprocess.run([rscript_path(config), "--vanilla", "-e", expression], cwd=ROOT,
                          env=r_environment(), capture_output=True, timeout=60)
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
    return dict(line.strip().split("=", 1) for line in proc.stdout.decode("ascii", errors="replace").splitlines() if "=" in line)

def dependencies():
    return {name: importlib.metadata.version(name) for name in ["numpy", "pandas", "scipy", "matplotlib", "PyYAML", "requests", "pyreadstat"]}

def verify_run_snapshots(run, meta):
    for name, field in [("source_snapshot.zip", "source_archive_sha256"), ("engine_snapshot.R", "engine_sha256")]:
        file = run / name
        if (not file.resolve().is_relative_to(run.resolve()) or not meta.get(field)
                or not file.is_file() or digest(file) != meta[field]):
            raise ValueError(f"Run snapshot integrity check failed: {name}. Preserve the run and start a new one.")

def report_input_files(run, kind):
    names = ["manifest.json", "config_snapshot.json", "job.json", "engine_snapshot.R", "source_snapshot.zip"]
    files = [run / name for name in names if (run / name).is_file()]
    if kind == "simulate":
        files += sorted((run / "checkpoints").glob("*.json"))
    else:
        files += [run / name for name in ["analysis_results.json", "nhanes_audit.json"] if (run / name).is_file()]
    for file in files:
        if not file.resolve().is_relative_to(run.resolve()):
            raise ValueError("Report input path escapes its run")
    return files

def inspect_completed_smoke(study: Path, run: Path) -> dict[str, Any]:
    """Inspect the retained inputs to a no-work resume. Never run R or open a writer."""
    from .simulation_contract import validate_run_grid

    study, run = Path(study).absolute(), Path(run).absolute()
    if (study != ROOT / "studies" / study.name or study != study_path(study.name)
            or run.parent != study / "runs" or run.resolve() != run
            or not re.fullmatch(r"[A-Za-z0-9_-]+", run.name)):
        raise ValueError("Expected an exact local smoke run in this study")
    required = [study / "config/study.yaml", *(run / key for key in
                ("manifest.json", "config_snapshot.json", "job.json", "source_snapshot.zip", "engine_snapshot.R"))]
    directory = run / "checkpoints"
    if directory.resolve() != directory or not directory.is_dir():
        raise ValueError("Expected this run's own checkpoint directory")
    required.extend(sorted(directory.glob("*.json")))

    def snapshot():
        result = {}
        for path in required:
            if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
                raise ValueError(f"Missing or aliased smoke input: {path.name}")
            result[path.relative_to(study).as_posix()] = digest(path)
        return result

    before = snapshot()
    _, config = load_config(study.name)
    meta = json_read(run / "manifest.json")
    job = json_read(run / "job.json")
    signature = meta.get("signature", {})
    if (meta.get("run_id") != run.name or meta.get("status") != "complete"
            or signature.get("profile") != "smoke" or signature.get("kind") != "simulate"
            or job.get("profile") != "smoke" or job.get("operation") != "simulate"
            or Path(job.get("checkpoint_dir") or ".") != directory):
        raise ValueError("Smoke job, identity or completion status differs from the requested run")
    fixed = json.dumps(config, sort_keys=True, allow_nan=False)
    for item in (signature.get("config"), job.get("config"), json_read(run / "config_snapshot.json")):
        if json.dumps(item, sort_keys=True, allow_nan=False) != fixed:
            raise ValueError("Smoke configuration differs from the recorded study")
    verify_run_snapshots(run, meta)
    try:
        with zipfile.ZipFile(run / "source_snapshot.zip") as archive:
            member = "src/epistat/r/engine.R"
            if (archive.namelist().count(member) != 1
                    or archive.getinfo(member).file_size != (run / "engine_snapshot.R").stat().st_size
                    or archive.read(member) != (run / "engine_snapshot.R").read_bytes()):
                raise ValueError("Smoke source archive does not contain the retained engine")
    except (KeyError, zipfile.BadZipFile) as exc:
        raise ValueError("Invalid smoke source archive") from exc
    verify_execution(run, meta, required=True)
    validate_run_grid(run, signature)
    if before != snapshot() or {p.name for p in directory.glob("*.json")} != {
            p.name for p in required if p.parent == directory}:
        raise ValueError("Retained smoke evidence changed during preflight")
    return {"study": study.name, "run": run.name, "mode": "read_only", "resumed": False,
            "completed_grid_verified": True, "checkpoints": len(meta["execution_files"]),
            "code_matches_current": signature.get("code_sha256") == code_fingerprint(),
            "engine_matches_current": meta["engine_sha256"] == digest(ROOT / "src/epistat/r/engine.R"),
            "runtime_compatibility": "not_probed", "scientific_approval": "UNVERIFIED",
            "input_digest": hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()}


def verify_formal_job(run, meta):
    """Rebind the actual job and engine to the approved implementation before formal reuse."""
    verify_run_snapshots(run, meta)
    sig = meta["signature"]
    job = run / "job.json"
    if not job.is_file() or job.resolve() != run.resolve() / "job.json":
        raise ValueError("Missing or unsafe formal job")
    actual = json_read(job)
    if (not isinstance(actual, dict) or actual.get("profile") != "formal"
            or actual.get("operation") != "simulate"
            or json.dumps(actual.get("config"), sort_keys=True, allow_nan=False) != json.dumps(sig["config"], sort_keys=True, allow_nan=False)
            or Path(actual.get("checkpoint_dir") or ".").resolve() != run.resolve() / "checkpoints"):
        raise ValueError("Formal job differs from approved run")
    if sig.get("code_sha256") != code_fingerprint() or meta["engine_sha256"] != digest(ROOT / "src/epistat/r/engine.R"):
        raise ValueError("Formal code or engine mismatch")
    try:
        with zipfile.ZipFile(run / "source_snapshot.zip") as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ValueError("Duplicate source archive members")
            for path in (ROOT / "src").rglob("*"):
                if path.is_file() and path.suffix in (".py", ".R"):
                    if archive.read(path.relative_to(ROOT).as_posix()) != path.read_bytes():
                        raise ValueError("Formal source archive differs from approved code")
    except (KeyError, zipfile.BadZipFile) as exc:
        raise ValueError("Invalid formal source archive") from exc


def _execution_files(run, kind):
    files = (sorted((run / "checkpoints").glob("*.json")) if kind == "simulate"
             else [p for p in (run / "analysis_results.json",) if p.exists()])
    if any(p.resolve() != run.resolve() / p.relative_to(run) for p in files):
        raise ValueError("Unexpected execution output link")
    return {p.relative_to(run).as_posix(): digest(p) for p in files}


def verify_execution(run, meta, *, required=False):
    """Do not bless existing or edited checkpoints by resuming or rebuilding their report."""
    if type(meta.get("schema_version", 1)) is not int:
        raise ValueError("Invalid execution receipt schema")
    if not required and meta.get("schema_version", 1) == 1 and "execution_files" not in meta:
        return  # Historical evidence remains readable. Never issue a new receipt for it.
    current = _execution_files(run, meta["signature"]["kind"])
    if current != meta.get("execution_files") or (meta.get("status") == "complete" and not current):
        raise ValueError("Execution outputs changed or missing execution receipt")


def _verify_analysis_inputs(study, run, payload, signature):
    from .workflow import audit_raw
    table = study / "data/processed/nhanes_2015_2016.csv"
    raw = study / "data/raw/download_manifest.json"
    inputs = signature.get("inputs", {})
    output = run.resolve() / "analysis_results.json"
    if (Path(payload.get("data_path") or ".").resolve() != table
            or Path(payload.get("output_path") or ".").resolve() != output
            or raw.resolve() != raw or not table.is_file() or not raw.is_file()
            or digest(table) != inputs.get("data_sha256")
            or digest(raw) != inputs.get("raw_manifest_sha256")
            or json_read(run / "nhanes_audit.json").get("processed_sha256") != digest(table)
            or audit_raw(study)[0]["status"] != "pass"):
        raise ValueError("Analysis inputs, raw receipt or output path differ from the scheduled run")


def create_run(
    study: str | Path,
    config: dict[str, Any],
    kind: str,
    profile: RunProfile | str | None = None,
    resume: str | None = None,
    extra: dict[str, Any] | None = None,
) -> Path:
    study = Path(study)
    if kind == "simulate":
        if profile is not None:
            profile = validate_run_profile(profile)
        validate_simulation_config(config, profile)
    run_root = study / "runs"
    if not run_root.resolve().is_relative_to(study.resolve()):
        raise ValueError("Run directory escapes its study")
    # Reject changing the operation/profile on a resume before any preflight.
    if resume:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", resume):
            raise ValueError("Invalid run ID")
        if not (run_root / resume).resolve().is_relative_to(study.resolve()):
            raise ValueError("Run directory escapes its study")
        prior = json_read(study / "runs" / resume / "manifest.json")["signature"]
        if prior["kind"] != kind or prior["profile"] != profile:
            raise ValueError("Resume refused: config, code, environment or input fingerprints changed. Start a new run.")
    if kind == "simulate" and profile == "formal":
        from .review import issue_formal_approval, validate_formal_review
        extra = dict(extra or {})
        review_id = extra.get("formal_review_id")
        # Issue an unforgeable FormalApproval token to verify approval binding at runtime,
        # while retaining the legacy dict schema under extra["formal_review"] for compatibility.
        issue_formal_approval(study, config, review_id)
        extra["formal_review"] = validate_formal_review(study, config, review_id)
        from .simulation_contract import verify_implementation
        verify_implementation(study, config)
    rdeps = r_info(config)
    missing = [k for k, v in rdeps.items() if v == "MISSING"]
    if missing:
        raise RuntimeError("Missing R packages: " + ", ".join(missing) + "; run scripts/bootstrap.py")
    signature = {"config": config, "code_sha256": code_fingerprint(), "python": sys.version,
                 "python_packages": dependencies(), "r_packages": rdeps, "kind": kind, "profile": profile,
                 "inputs": extra or {}}
    if resume:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", resume):
            raise ValueError("Invalid run ID")
        run = study / "runs" / resume
        meta = json_read(run / "manifest.json")
        if json.dumps(meta["signature"], sort_keys=True, allow_nan=False) != json.dumps(signature, sort_keys=True, allow_nan=False):
            raise ValueError("Resume refused: config, code, environment or input fingerprints changed. Start a new run.")
        verify_run_snapshots(run, meta)
        verify_execution(run, meta, required=True)
        if kind == "simulate":
            from .simulation_contract import validate_run_grid
            validate_run_grid(run, signature, partial=True)
        meta["resumed_at"] = now()
    else:
        label = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%dT%H%M%S%f")
        run = study / "runs" / f"{label}_{kind}_{profile or 'public'}"
        run.mkdir(parents=True)
        meta = {"schema_version": 2, "execution_files": {}, "run_id": run.name, "created_at": now(), "signature": signature}
        with zipfile.ZipFile(run / "source_snapshot.zip", "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for folder in [ROOT / "src", ROOT / "scripts"]:
                for source in sorted(folder.rglob("*")):
                    if source.is_file() and source.suffix in [".py", ".R"]:
                        archive.write(source, source.relative_to(ROOT).as_posix())
        shutil.copy2(Path(__file__).parent / "r/engine.R", run / "engine_snapshot.R")
        meta["source_archive_sha256"] = digest(run / "source_snapshot.zip")
        meta["engine_sha256"] = digest(run / "engine_snapshot.R")
    meta["status"] = "running"
    try:
        meta["git_commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL, text=True).strip()
    except subprocess.CalledProcessError:
        meta["git_commit"] = None
    json_write(run / "manifest.json", meta)
    json_write(run / "config_snapshot.json", config)
    return run

def execute_r(run, payload, config):
    meta = json_read(run / "manifest.json")
    from .review import validate_formal_review
    from .simulation_contract import validate_run_grid, verify_implementation
    study = Path(run).resolve().parent.parent
    signature = meta.get("signature", {})
    try:
        verify_run_snapshots(run, meta)
    except ValueError as exc:
        meta.update(status="failed", finished_at=now(), error=str(exc))
        json_write(run / "manifest.json", meta)
        raise
    profile = signature.get("profile")
    kind = signature.get("kind")
    fixed = json.dumps(signature.get("config"), sort_keys=True, allow_nan=False)
    if (kind not in ("simulate", "analyze") or kind != payload.get("operation")
            or profile != payload.get("profile") or meta.get("run_id") != run.name
            or any(json.dumps(item, sort_keys=True, allow_nan=False) != fixed
                   for item in (config, payload.get("config"), json_read(run / "config_snapshot.json")))):
        raise ValueError("Run signature, operation, config and payload must agree")
    if kind == "simulate":
        validate_run_profile(profile)
        intended = run.resolve() / "checkpoints"
        if intended.resolve() != intended or Path(payload.get("checkpoint_dir") or ".").resolve() != intended:
            raise ValueError("Use the scheduled run checkpoint directory")
    elif profile is not None:
        raise ValueError("Unexpected profile for analysis")
    if profile == "formal":
        inputs = signature.get("inputs") or {}
        binding = validate_formal_review(study, config, inputs.get("formal_review_id"))
        if (binding != inputs.get("formal_review") or signature.get("code_sha256") != binding["code_sha256"]
                or config.get("study_id") != study.name
                or meta["engine_sha256"] != digest(Path(__file__).parent / "r/engine.R")):
            raise ValueError("Formal run differs from approved plan or engine")
        verify_implementation(study, config)
    if kind == "simulate":
        validate_run_grid(run, signature, partial=True)
    else:
        _verify_analysis_inputs(study, run, payload, signature)
        if (run / "analysis_results.json").exists():
            raise ValueError("Use a fresh analysis run")
    verify_execution(run, meta, required=True)
    json_write(run / "job.json", payload)
    engine = run / "engine_snapshot.R"
    command = [rscript_path(config), "--vanilla", str(engine), str(run / "job.json")]
    meta["command"] = command
    json_write(run / "manifest.json", meta)
    print(f"RUN_ID={run.name}", flush=True)
    try:
        # R flushes progress after every replicate; a log remains available during execution.
        with (run / "engine.log").open("ab") as log:
            proc = subprocess.run(command, cwd=ROOT, env=r_environment(), stdout=log,
                                  stderr=subprocess.STDOUT, timeout=config["runtime"]["timeout_seconds"])
        if proc.returncode:
            tail = (run / "engine.log").read_bytes()[-6000:].decode("utf-8", errors="replace")
            raise RuntimeError(f"R exited {proc.returncode}; checkpointed work retained.\n{tail}")
        if kind == "simulate":
            validate_run_grid(run, signature)
        else:
            _verify_analysis_inputs(study, run, payload, signature)
            if not (run / "analysis_results.json").is_file():
                raise ValueError("Missing analysis results")
        meta.update(status="complete", finished_at=now(), execution_files=_execution_files(run, kind))
    except BaseException as exc:
        if kind == "simulate":
            meta["execution_files"] = _execution_files(run, kind)
        meta.update(status="failed", finished_at=now(), error=str(exc))
        json_write(run / "manifest.json", meta)
        raise
    json_write(run / "manifest.json", meta)
    return run
