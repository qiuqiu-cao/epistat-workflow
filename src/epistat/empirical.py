"""Explicit formal path for general public-data studies. Never assigns a reviewer."""
from __future__ import annotations

from datetime import datetime, timezone
import math
import shutil
from pathlib import Path
import re
import sys
import uuid

from . import core, convergence, finish, review, selection, source_chain, tasks
from .contracts import RawDownloadReceipt
from .selection import artifact

PLAN = "protocol/empirical.json"
ROOT = "protocol/empirical_reviews"
ACTIVE = ROOT + "/current.json"
CHECKS = ("sources", "design", "statistical_validation", "implementation_scope", "selection")
REQUIRED = ("population", "eligibility", "estimand", "chronology", "comparison", "outcome",
            "bias", "sampling", "missingness", "primary", "sensitivity", "uncertainty",
            "failure_rule", "scope", "license", "version", "precision")
FIELDS = {"n", "n_total", "estimate", "se", "lower", "upper"}


def _file(study, name):
    return artifact(study, name, existing=False)


def _study(study):
    if study != core.study_path(study.name) or (study / "config/study.yaml").exists():
        raise ValueError("Use a general study, not a simulation")
    metadata = core.json_read(artifact(study, "config/study_meta.json"))
    if metadata.get("study_id") != study.name or metadata.get("study_kind") != "general":
        raise ValueError("General study identity mismatch")


def _env():
    packages = core.r_info()
    if "MISSING" in packages.values() or "R" not in packages:
        raise ValueError("Missing project R environment")
    return dict(python=sys.version, python_packages=core.dependencies(), r=packages,
                rscript_sha256=core.digest(core.rscript_path()), engine=core.code_fingerprint(),
                locks={k: core.digest(core.ROOT / k) for k in ("renv.lock", "requirements.lock")},
                idea_validation=core.digest(core.ROOT / "scripts/research_ideas.py"))


def _protocol(study):
    _study(study)
    plan = core.json_read(artifact(study, PLAN))
    if (plan.get("profile") != "formal" or plan.get("study") != study.name
            or plan.get("kind") != "empirical" or plan.get("data_origin") != "public_observed"):
        raise ValueError("Require an explicit formal empirical protocol with observed inputs")
    for key in REQUIRED:
        if not isinstance(plan.get(key), str) or not review._substantive(plan[key]):
            raise ValueError("Incomplete empirical protocol: " + key)
    if plan["family"] not in {"general", "survey_subpopulation"}:
        raise ValueError("Unsupported empirical design family")
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,43}", plan["case"]):
        raise ValueError("Invalid case ID")
    fields = plan["fields"]
    required = FIELDS | ({"design_df"} if plan["family"] == "survey_subpopulation" else set())
    if not isinstance(fields, dict) or not required <= fields.keys() or not all(
            k.strip() and isinstance(v, str) and review._substantive(v) for k, v in fields.items()):
        raise ValueError("Specify all result fields, definitions and units")
    return plan


def binding(study):
    path = artifact(study, PLAN)
    plan_sha = core.digest(path)
    plan = _protocol(study)
    decision = selection.assess(study, plan["cycle"])
    if decision.get("competition_status") == "historical_only":
        raise ValueError("Historical cycle for replay only. Reassess selection in a new prepared cycle before a new named review.")
    if decision["next_step"] != "compare" or plan["candidate"] not in decision["eligible"]:
        raise ValueError("Unresolved scientific or selection review")
    cycle = core.json_read(artifact(study, f"protocol/idea_cycles/{plan['cycle']}/cycle_final.json"))
    if core.digest(artifact(study, f"protocol/idea_cycles/{plan['cycle']}/cycle_final.json")) != decision["cycle_sha256"]:
        raise ValueError("Changed selection evidence")
    chosen = next(c for c in cycle["candidates"] if c["id"] == plan["candidate"])
    if chosen["estimand"] != plan["estimand"]:
        raise ValueError("Estimand changed since candidate review")
    data = plan["data"]
    if not data.startswith("data/processed/") or not data.endswith(".csv"):
        raise ValueError("Use a processed CSV, not a raw input")
    artifact(study, data)
    provenance = source_chain.verify(study, plan["case"], data)
    if provenance["status"] != "bytes_match":
        raise ValueError("Register actual receipts, dictionaries, preparation and analysis inputs")
    chain = core.json_read(source_chain.manifest(study, plan["case"]))
    for name in chain["sha256"]:
        artifact(study, name)
    for name in chain["receipts"]:
        receipt = RawDownloadReceipt(**core.json_read(artifact(study, name)))
        if not receipt.read_only_enforced:
            raise ValueError("Raw inputs require read-only provenance")
        if not receipt.local_path.startswith("data/raw/"):
            raise ValueError("Original data must stay in data/raw")
        artifact(study, receipt.data_dictionary_path)
        receipt.verify_on_disk(study, check_read_only=True)
    programs = {}
    for key in ("code", "reference_code"):
        code = artifact(study, plan[key])
        if code.suffix.lower() != ".r" or not plan[key].startswith("analysis/"):
            raise ValueError("Expected an analysis R program")
        programs[key] = core.digest(code)
    if (artifact(study, plan["code"]).read_text(encoding="utf-8-sig") ==
            artifact(study, plan["reference_code"]).read_text(encoding="utf-8-sig")):
        raise ValueError("Independent implementations required")
    if core.digest(path) != plan_sha:
        raise ValueError("Protocol changed during inspection")
    return dict(study=study.name, kind="empirical", profile="formal", plan_sha256=plan_sha,
                selection=decision, provenance=provenance, programs=programs,
                data_sha256=core.digest(study / data), environment=_env())


def _record(study, ident):
    if not isinstance(ident, str) or not re.fullmatch(r"emp_[0-9a-f]{32}", ident):
        raise ValueError("Specify the empirical review ID")
    current = core.json_read(artifact(study, ACTIVE))
    if current.get("review_id") != ident:
        raise ValueError("Superseded or foreign empirical review")
    record = core.json_read(artifact(study, f"{ROOT}/{ident}/review.json"))
    if any(record.get(k) != current.get(k) for k in ("review_id", "created_at", "binding_sha256")):
        raise ValueError("Wrong review snapshot")
    if (record.get("kind") != "empirical" or record.get("study") != study.name
            or convergence.fingerprint(record["binding"]) != current["binding_sha256"]):
        raise ValueError("Changed review binding")
    return record


def request_review(study, *, new=False):
    frozen = binding(study)
    lock = _file(study, ROOT + "/.lock")
    with tasks.exclusive_file_lock(lock, busy_message="Empirical review busy"):
        active = _file(study, ACTIVE)
        if active.exists() and not new:
            old = _record(study, core.json_read(active)["review_id"])
            if old["binding"] == frozen and old["decision"] in ("pending", "approved"):
                return old["review_id"]
            raise ValueError("Review no longer usable. Preserve it and explicitly request --new-review")
        ident = "emp_" + uuid.uuid4().hex
        header = dict(review_id=ident, created_at=core.now(), binding_sha256=convergence.fingerprint(frozen))
        folder = _file(study, ROOT + "/" + ident)
        folder.mkdir(exist_ok=False)
        review._write_new(folder / "review.json", dict(**header, kind="empirical", study=study.name,
                          binding=frozen, decision="pending", reviewer=None, reviewed_at=None,
                          checks=dict.fromkeys(CHECKS), findings=[], rationale=None))
        core.json_write(active, header)
        return ident


def validate_record(study, ident):
    record = _record(study, ident)
    if (record["decision"] != "approved" or not isinstance(record["reviewer"], str)
            or not review._substantive(record["reviewer"]) or not isinstance(record["rationale"], str)
            or not review._substantive(record["rationale"]) or record["findings"] != []
            or set(record["checks"]) != set(CHECKS) or not all(v is True for v in record["checks"].values())):
        raise ValueError("Explicit named empirical approval required, with no outstanding findings")
    start = review._timestamp(record["created_at"], "created_at")
    reviewed = review._timestamp(record["reviewed_at"], "reviewed_at")
    if not start <= reviewed <= datetime.now(timezone.utc):
        raise ValueError("Approval outside review window")
    if binding(study) != record["binding"]:
        raise ValueError("Approved plan, sources, code or environment changed")
    if _record(study, ident) != record:
        raise ValueError("Review changed during validation")
    return record


def _workspace(study, ident):
    return _file(study, f"workflow/empirical/{ident[4:20]}")


def _cases(plan):
    return {"primary": ("a.R", "b.R"), "reference": ("b.R", "a.R")}


def _audit_workspace(study, folder, ident, anchor, *, past):
    """Keep original review, frozen files and every native receipt tied to this attempt."""
    record = core.json_read(artifact(study, f"{ROOT}/{ident}/review.json"))
    bound = record["binding"]
    if (record["review_id"] != ident or record["study"] != study.name
            or anchor["approval"]["review_id"] != ident
            or convergence.fingerprint(record) != anchor["review_sha256"]
            or convergence.fingerprint(bound) != record["binding_sha256"]):
        raise ValueError("Changed original empirical approval")
    for name, digest in (("plan.json", bound["plan_sha256"]), ("data.csv", bound["data_sha256"]),
                         ("a.R", bound["programs"]["code"]), ("b.R", bound["programs"]["reference_code"])):
        if core.digest(artifact(folder, name)) != digest:
            raise ValueError("Changed empirical input snapshot")
    return _spent(folder, anchor["remaining_before_run"], past=past)


def _spent(folder, limit, *, past):
    """Charge interrupted and unsuccessful work as well as successful runs."""
    rows = []
    for name in ("primary", "reference"):
        path = _file(folder, f"workflow/dry/{name}/current.json")
        receipt_root = _file(folder, f"workflow/dry_runs/{name}")
        stamp = _file(folder, f"{name}.started.json")
        if not path.is_file() and (stamp.exists() or receipt_root.exists()):
            raise ValueError("Missing empirical case ledger")
        if path.is_file():
            state = core.json_read(path)
            convergence._check_budget(folder, name, state)
            if state["limit"] != limit:
                raise ValueError("Empirical ledger limit changed")
            convergence.verify_runs(folder, name, state)
            if past and state.get("action") in ("blocked", "budget_exhausted"):
                raise ValueError("Prior stop condition cannot be reset by a new approval")
            history = state["history"]
            extra = ("pending" in state or state.get("action") == "review")
            rows.append(max(1, len(history) + int(extra)))
    return max(rows, default=1)


def _open_run(study, plan, ident, anchor, *, create):
    """Keep immutable inputs per approval, with one continuing budget across approvals."""
    base = _file(study, "workflow/empirical")
    folder = _workspace(study, ident)
    history_file = _file(study, "workflow/empirical/attempts.json")
    history = core.json_read(history_file) if history_file.exists() else []
    previous, used = [], 0
    if len(history) != len(set(history)) or any(not re.fullmatch(r"emp_[0-9a-f]{32}", x) for x in history):
        raise ValueError("Invalid empirical history")
    if base.exists():
        for path in base.iterdir():
            if path.is_dir() and path.name not in {x[4:20] for x in history}:
                raise ValueError("Restore missing execution history")
    for old in history:
        if old == ident:
            if old != history[-1]:
                raise ValueError("Superseded execution")
            break
        prior = _workspace(study, old)
        old_start = core.json_read(artifact(prior, "start.json"))
        if old_start["approval"]["review_id"] != old or old_start["previous"] != previous:
            raise ValueError("Prior approval or attempt history changed")
        if old_start["remaining_before_run"] != 8 - used:
            raise ValueError("Changed historical attempt budget")
        count = _audit_workspace(study, prior, old, old_start, past=True)
        previous.append(dict(review=old, consumed=count, ledgers=finish._ledgers(prior)))
        used += count
    limit = 8 - used
    if limit <= 0:
        raise ValueError("Empirical budget exhausted")
    anchor.update(previous=previous, remaining_before_run=limit)
    if ident not in history:
        if not create or folder.exists():
            raise ValueError("No registered empirical execution")
        core.json_write(history_file, history + [ident])
    start = _file(folder, "start.json")
    if not start.exists():
        if not create or (folder / "workflow").exists():
            raise ValueError("Missing start record")
        folder.mkdir(parents=True, exist_ok=True)
        review._write_new(start, anchor)
    if core.json_read(start) != anchor:
        raise ValueError("Changed execution history, budget or approval")
    for local, original in (("plan.json", PLAN), ("a.R", plan["code"]), ("b.R", plan["reference_code"]),
                            ("data.csv", plan["data"])):
        target = _file(folder, local)
        path = artifact(study, original)
        if create and not target.exists() and not (folder / "workflow").exists():
            with path.open("rb") as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        if not target.is_file() or core.digest(target) != core.digest(path):
            raise ValueError("Missing or changed approved input snapshot")
    _audit_workspace(study, folder, ident, anchor, past=False)
    return folder, limit


def _check_numbers(plan, out):
    if (set(out) != set(plan["fields"]) or not all(type(x) in (int, float) and math.isfinite(x)
                                                  for x in out.values())):
        raise ValueError("Undeclared, missing or nonfinite field")
    if (not (0 < out["n"] <= out["n_total"]) or out["se"] < 0
            or any(int(out[k]) != out[k] for k in ("n", "n_total"))
            or not (out["lower"] <= out["estimate"] <= out["upper"]) or out.get("design_df", 1) <= 0):
        raise ValueError("Invalid sample counts, SE, interval or design degrees of freedom")


def _ensure_current(study, ident, anchor):
    record = _record(study, ident)
    if convergence.fingerprint(record) != anchor["review_sha256"]:
        raise ValueError("Changed approval")
    if core.digest(artifact(study, PLAN)) != record["binding"]["plan_sha256"]:
        raise ValueError("Changed protocol")
    return record


def _run(study, plan, ident, anchor, folder):
    result = {}
    limit = anchor["remaining_before_run"]
    for name, (code, ref) in _cases(plan).items():
        record = _ensure_current(study, ident, anchor)
        if record["binding"] != binding(study):
            raise ValueError("Inputs changed before execution")
        _audit_workspace(study, folder, ident, anchor, past=False)
        inputs = dict(protocol="plan.json", data="data.csv", code=code, reference_code=ref)
        ledger = _file(folder, f"workflow/dry/{name}/current.json")
        state = core.json_read(ledger) if ledger.exists() else {}
        if state and state.get("limit") != limit:
            raise ValueError("Changed budget")
        if not state or "resume" in state or "pending" in state:
            state = convergence.advance(folder, name, inputs, run_r=plan["family"], limit=limit)
        elif state.get("action") in ("checked", "review"):
            convergence.verify_case(folder, name, state)
        stamp = _file(folder, f"{name}.started.json")
        if not stamp.exists():
            review._write_new(stamp, dict(review_id=ident, case=name))
        result[name] = dict(action=state["action"], snapshot=state.get("snapshot"), issues=state["open"])
    if binding(study) != _ensure_current(study, ident, anchor)["binding"]:
        raise ValueError("Changed evidence during run")
    _audit_workspace(study, folder, ident, anchor, past=False)
    return dict(cases=result, formal_results=False, workspace=folder.relative_to(study).as_posix(),
                remaining_before_run=limit, next_step="independent review via empirical finish")


def _export(study, plan, ident, anchor, folder, *, verify):
    if finish._paused(study):
        raise ValueError("Study handoff paused")
    report = finish.inspect_study(folder)
    if report["status"] != "ready_for_user":
        raise ValueError("Finish and independently review every case before export")
    accepted = {x["case"]: x for x in report["handoff"]["cases"]}
    rows = []
    for name, (code, reference) in _cases(plan).items():
        item = accepted.get(name, {})
        if item.get("recalculation", {}).get("method") != "paired_native_r":
            raise ValueError("Missing reviewed native R pair")
        ledger = artifact(folder, f"workflow/dry/{name}/current.json")
        state = core.json_read(ledger)
        expected = dict(protocol="plan.json", data="data.csv", code=code, reference_code=reference)
        if (core.digest(ledger) != report["ledgers"][name] or state["family"] != plan["family"]
                or state.get("snapshot") != item["snapshot"] or any(
                    state["files"][k]["sha256"] != core.digest(artifact(folder, v))
                    or Path(state["files"][k]["path"]).as_posix() != v for k, v in expected.items())):
            raise ValueError("Wrong reviewed empirical input")
        receipt = artifact(folder, Path(item["result"]["path"]).as_posix())
        out = core.json_read(receipt)["output"]
        if core.digest(receipt) != item["result"]["sha256"]:
            raise ValueError("Changed result during export")
        _check_numbers(plan, out)
        rows.append(dict(case=name, ledger_sha256=core.digest(ledger), snapshot=item["snapshot"],
                         history_entries=item["history_entries"], review_sha256=item["review_sha256"],
                         result=dict(item["result"], path=receipt.relative_to(study).as_posix()), code_sha256=item["code_sha256"], limitations=item["limitations"]))
    path = _file(study, f"exports/empirical/{ident}/empirical.json")
    expected_packet = dict(**anchor, run_id=ident, profile="formal", kind="empirical",
                           paired_runs=rows, definitions=plan["fields"], values=out,
                           scope=plan["scope"], sent=False, manuscript_approved=False)
    record = _ensure_current(study, ident, anchor)
    if binding(study) != record["binding"]:
        raise ValueError("Inputs changed while preparing export")
    if verify or path.exists():
        if convergence.fingerprint(core.json_read(artifact(study, path.relative_to(study).as_posix()))) != convergence.fingerprint(expected_packet):
            raise ValueError("Changed export, never overwrite")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        review._write_new(path, expected_packet)
    return dict(path=path.relative_to(study).as_posix(), sha256=core.digest(path), sent=False)


def dispatch(study, action, ident):
    if action == "inspect":
        return dict(binding_sha256=convergence.fingerprint(binding(study)), formal_permission=False)
    if action not in ("run", "finish", "export", "verify"):
        raise ValueError("Invalid empirical action")
    _study(study)
    lock = _file(study, ROOT + "/.lock")
    with tasks.exclusive_file_lock(lock, busy_message="Empirical operation in progress"):
        record = _record(study, ident)
        approval = review.empirical_approval(study, ident)
        anchor = dict(approval=approval.to_metadata(), review_sha256=convergence.fingerprint(record))
        _ensure_current(study, ident, anchor)
        plan = _protocol(study)
        folder, _ = _open_run(study, plan, ident, anchor, create=action == "run")
        if action == "finish":
            if finish._paused(study):
                raise ValueError("Study handoff paused")
            report = finish.run(folder, finish._session)
            if binding(study) != _ensure_current(study, ident, anchor)["binding"]:
                raise ValueError("Changed evidence during review")
            _audit_workspace(study, folder, ident, anchor, past=False)
            return report
        if action == "run":
            return _run(study, plan, ident, anchor, folder)
        return _export(study, plan, ident, anchor, folder, verify=action == "verify")
