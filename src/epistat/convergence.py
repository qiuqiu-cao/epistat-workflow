"""Native Codex dry-experiment loop. Consume files and reviews, never execute their contents."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import uuid

from . import branch_explorer as branches, challenge, core, estimand_audit, r_sandbox, tasks

CHECKS = {
    "value": "Which decision changes, what is the nearest alternative, and what would refute the contribution?",
    "design": "Check population, estimand, temporality, selection, measurement, confounding and missingness.",
    "analysis": "Check the locked comparison, denominators including failures, uncertainty, design and independent reproduction.",
    "challenge": "Try the strongest competing explanation. Locate contradictory evidence and limits of sensitivity analyses.",
    "claims": "Trace conclusions, numbers, references and limitations across results, figures, abstract and manuscript.",
    "regression": "Recheck fixed issues against the current files and identify newly introduced problems.",
}


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _file(study, name):
    path = (study / name).resolve(strict=True)
    if (not path.is_relative_to(study) or not path.is_file()
            or path.is_relative_to((study / "workflow/dry").resolve())):
        raise ValueError("Use a study-local input outside the dry loop ledger")
    return path


def _inventory(study, bindings):
    files = {}
    for key, name in sorted(bindings.items()):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", key):
            raise ValueError("Invalid binding key")
        path = _file(study, name)
        if not path.stat().st_size:
            raise ValueError("Empty artifact: " + key)
        files[key] = {"path": path.relative_to(study).as_posix(), "sha256": core.digest(path)}
    return files


_NONRESULT_FIELDS = frozenset({
    "status", "passed", "success", "ok", "message", "error", "errors", "warning", "warnings",
    "note", "notes", "log", "logs", "metadata", "timestamp", "elapsed_seconds", "returncode",
})


def _says_failed(row):
    status = "_".join(str(row.get("status", "")).strip().casefold().replace("-", "_").split())
    return (status in {"error", "fail", "failed", "failure", "invalid", "timeout", "aborted", "cancelled",
                       "canceled", "incomplete", "interrupted", "blocked", "pending", "running", "skipped",
                       "abandon", "abandoned", "refused", "rejected", "stale", "tampered", "missing",
                       "unavailable", "unsupported", "unresolved", "empty", "no_results", "no_attempts"}
            or status.startswith(("blocked_", "failed_", "invalid_", "abandoned_", "refused_", "skipped_",
                                  "stale_", "rejected_", "missing_", "not_reached_"))
            or status.endswith(("_error", "_failed", "_failure", "_timeout", "_tampered", "_unavailable",
                                "_refused", "_rejected", "_abandoned", "_stale", "_invalid"))
            or row.get("raw_data_unmodified") is False
            or any(row.get(key) is False for key in ("passed", "success", "ok"))
            or row.get("returncode") not in (None, 0))


def _has_payload(value):
    """Look inside envelopes. A failed method stays in its denominator but cannot be the only result."""
    if isinstance(value, list):
        return any(_has_payload(item) for item in value)
    if isinstance(value, dict):
        if _says_failed(value):
            return False
        # Prefer the declared payload over unrelated identifiers or counts.
        for key in ("output", "results", "result", "rows", "methods", "analyses", "replicates", "branches"):
            if key in value and (key in {"output", "results", "result"} or isinstance(value[key], (dict, list))
                                 or value[key] is None):
                return _has_payload(value[key])
        return any(_has_payload(row) for field, row in value.items() if field not in _NONRESULT_FIELDS)
    return bool(value.strip()) if isinstance(value, str) else value is not None


def _inspect(study, bindings):
    if not {"protocol", "data", "code", "result"} <= bindings.keys():
        raise ValueError("Bind protocol, data, code and result")
    files = _inventory(study, bindings)
    defects, disclose = {}, {}
    def verify_code(record):
        code = study / files["code"]["path"]
        if code.suffix.lower() == ".r":
            actual = hashlib.sha256(code.read_text(encoding="utf-8-sig").encode("utf8")).hexdigest()
            if record.get("code_sha256") != actual:
                defects["script"] = "The bound R script differs from the executed branch."
        else:
            disclose["source_manifest"] = "Check the selected script hash against the full source manifest."

    result = study / files["result"]["path"]
    if result.suffix.lower() == ".json":
        report = core.json_read(result)
        if isinstance(report, dict) and "health_audit" in report:
            if report.get("status") == "ok" and not _has_payload(report.get("output")):
                defects["empty_result"] = "No usable sandbox output."
        elif isinstance(report, dict) and _says_failed(report):
            defects["failed_result"] = "The supplied analysis reports failure."
        elif not isinstance(report, (dict, list)) or not _has_payload(report):
            defects["empty_result"] = "No usable analysis output. Preserve the failure and rerun."
        if isinstance(report, dict) and "health_audit" in report and "input_sha256" in report:
            bound = report["input_sha256"]
            if not isinstance(bound, dict) or any(bound.get(k) != files[k]["sha256"]
                                                   for k in ("code", "protocol", "data")):
                defects["provenance"] = "Sandbox result belongs to different inputs. Re-execute."
        if isinstance(report, dict) and "health_audit" in report:
            verify_code(report)
            if report.get("status") == "ok":
                r_sandbox.verify_output(report)
            if report.get("data_sha256") != files["data"]["sha256"]:
                defects["input"] = "Missing or different sandbox data fingerprint."
            if report.get("status") != "ok" or report["health_audit"].get("passed") is not True:
                defects["sandbox"] = report["health_audit"].get("errors") or ["R execution failed"]
            if report.get("raw_data_unmodified") is not True:
                defects["raw"] = "Input integrity failure"
            for idx, warning in enumerate(report["health_audit"].get("warnings", [])):
                disclose[f"warning-{idx}"] = warning
        if isinstance(report, dict) and "selected_branch_id" in report:
            if report.get("data_sha256") != files["data"]["sha256"]:
                defects["input"] = "Result does not match the bound data."
            if report.get("decision") == "abandon":
                defects["analysis"] = "No successful prespecified analysis. Diagnose before retrying."
            else:
                selected = report["branches"][branches.selected_index(report)]
                verify_code(selected)
                scope_note = estimand_audit.review_scope(study, files, report)
                if scope_note:
                    disclose["estimand"] = scope_note
                if not branches.comparison_key(selected):
                    defects["estimand"] = "Missing or inconsistent selected estimand."
                if report.get("decision") == "pivot_narrow":
                    disclose["pivot"] = "Account for failed primary and the prespecified narrower target."
                for other in report["branches"]:
                    if other.get("role") == "sensitivity":
                        check = branches.compare_sensitivity(selected, other)
                        if not check["concordant"]:
                            disclose["sensitivity." + other["branch_id"]] = check.get("detail", "Explain divergent results.")
                for n, note in enumerate(report.get("mandatory_manuscript_caveats", [])):
                    disclose[f"note-{n}"] = note
            if report.get("visual_qa_programmatic", {}).get("passed") is False:
                defects["figure"] = "Fix the failed visual audit and rerender."
        if isinstance(report, dict) and "resolution" in report:
            for n, note in enumerate(report["resolution"]["pending"]):
                disclose[f"pending-{n}"] = note
    return files, defects, disclose


def _has_evidence(text):
    """Reject bare verdicts and placeholders. Only a reviewer can validate the substance."""
    if not isinstance(text, str):
        return False
    token = re.sub(r"[\W_]+", "", text.casefold())
    return len(token) > 1 and token not in {"ok", "yes", "na", "none", "tbd", "pass", "passed",
                                          "approved", "done", "通过", "已核实", "无问题", "待补", "待核"}


def _review(record, digest, author, prior, disclose):
    reviewer = record.get("reviewer")
    if (record.get("snapshot") != digest or record.get("context") != "independent"
            or not isinstance(reviewer, str) or not reviewer.strip()
            or reviewer.strip().casefold() == author.strip().casefold()):
        raise ValueError("Require an independent review for this exact snapshot")
    checks = record["checks"]
    if not isinstance(checks, dict) or set(checks) != set(CHECKS):
        raise ValueError("Incomplete review coverage")
    issues = {}
    for key, row in checks.items():
        if (not isinstance(row, dict) or type(row.get("passed")) is not bool
                or not _has_evidence(row.get("evidence"))):
            raise ValueError("Each check needs a verdict and evidence location")
        if not row["passed"]:
            issues[key] = row["evidence"]
    for key, text in record.get("findings", {}).items():
        if not re.fullmatch(r"[\w.-]{1,96}", key) or not isinstance(text, str) or not text.strip():
            raise ValueError("Invalid finding")
        issues["review." + key] = text
    for key in (set(prior) - issues.keys()) | {"limit." + k for k in disclose}:
        reason = record.get("verified", {}).get(key)
        if not _has_evidence(reason):
            issues[key] = prior.get(key, "Document this limitation and its effect on the conclusion")
    if record.get("decision") not in ("accept", "revise", "reject"):
        raise ValueError("Unknown review decision")
    if record["decision"] != "accept" and not issues:
        raise ValueError("Explain the review finding")
    return issues


def _run_identity(study, inputs, family, program=None):
    paths = {k: _file(study, inputs[k]) for k in ("code", "data", "protocol")}
    if paths["code"].suffix.lower() != ".r" or paths["data"].suffix.lower() != ".csv":
        raise ValueError("Native runner needs a reviewed R script and CSV")
    bound = {k: core.digest(p) for k, p in paths.items()}
    token = fingerprint([bound, family, core.code_fingerprint() if program is None else program])
    return paths, bound, token


def _execute(study, inputs, state, case, family, checkpoint=None):
    program = core.code_fingerprint()
    paths, bound, token = _run_identity(study, inputs, family, program)
    if state.get("execution") == token:
        result = _file(study, inputs["result"])
        if core.digest(result) != state["files"]["result"]["sha256"]:
            raise ValueError("Changed sandbox result")
        return
    if state.get("execution") and state["family"] != family:
        raise ValueError("Changing design requires a separate case")
    runs = study / "workflow" / "dry_runs" / case
    if runs.resolve() != runs:
        raise ValueError("Unexpected runs link")
    dest = runs / uuid.uuid4().hex
    if checkpoint:
        checkpoint((dest / "sandbox.json").relative_to(study).as_posix())
    dest.mkdir(parents=True, exist_ok=False)
    outcome = r_sandbox.run_r_in_sandbox(paths["code"].read_text(encoding="utf-8-sig"), paths["data"],
                                         design_family=family)
    if any(core.digest(p) != bound[k] for k, p in paths.items()):
        raise ValueError("Inputs changed during execution")
    # Retain diagnostics, not a second copy of the CSV or unrestricted console output.
    record = {k: v for k, v in outcome.items() if k not in ("stdout", "stderr")}
    record["input_sha256"] = bound
    record["runner"] = dict(program=program, family=family)
    result = dest / "sandbox.json"
    tasks._atomic_json(result, record)
    inputs["result"] = str(result.relative_to(study))
    state.update(execution=token, family=family)


def verify_runs(study, case, state):
    """Recheck archived runner receipts, including deliberately absent interrupted outputs."""
    root = study / "workflow/dry_runs" / case
    if root.resolve() != root:
        raise ValueError("Unexpected runs link")
    known = set()

    def native_path(path, label):
        if path.parent.parent != root or path.name != "sandbox.json" or path.resolve() != path:
            raise ValueError("Invalid " + label + " path")

    def check(run, interrupted=False):
        path = study / run["path"]
        if not path.is_relative_to(root) and not interrupted:
            return  # A manually supplied result may have been revised in place.
        label = "interrupted run" if interrupted else "sandbox result evidence"
        native_path(path, label)
        if run["sha256"] is None:
            if not interrupted or path.exists():
                raise ValueError("Changed " + label)
        elif not path.is_file() or core.digest(path) != run["sha256"]:
            raise ValueError("Changed " + label)
        known.add(path)

    for entry in [*state["history"], state]:
        for key in ("result", "diagnostic"):
            if key in entry.get("files", {}):
                check(entry["files"][key])
        for run in entry.get("interrupted_runs", []):
            check(run, True)
    if "pending" in state:
        # A checkpoint reserves paths before execution. Outputs may not yet
        # exist. Only recovery records their presence and charges the attempt.
        runs = state["pending"]["runs"]
        if not isinstance(runs, list) or not runs:
            raise ValueError("Missing pending attempt")
        for name in runs:
            path = study / name
            native_path(path, "pending run")
            if path in known or (path.exists() and not path.is_file()):
                raise ValueError("Invalid pending attempt")
            known.add(path)
    for directory in root.iterdir() if root.is_dir() else ():
        if directory.is_dir() and directory / "sandbox.json" not in known:
            raise ValueError("Unaccounted sandbox attempt")


class StaleExecution(ValueError):
    """Historical runner output cannot be adopted under the active program."""


def _detached_receipt(path):
    """Recognize native envelopes even when copied to a hand-named, non-JSON file."""
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(4096), b""):
            first = part.lstrip(b"\xef\xbb\xbf \r\n\t")
            if first:
                if not first.startswith(b"{"):
                    return False
                break
        else:
            return False
    try:
        obj = core.json_read(path)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False  # A non-JSON draft, table or other manual artifact.
    if not isinstance(obj, dict):
        return False
    # Both generations of native receipts bind the same inputs. External analyses
    # can also identify their runner and family without using this sandbox.
    inputs = obj.get("input_sha256")
    return (isinstance(inputs, dict) and {"code", "data", "protocol"} <= inputs.keys()
            and {"health_audit", "code_sha256", "data_sha256", "raw_data_unmodified"} <= obj.keys())


def require_current(study, case, files, state):
    """Check the same execution identity as the native R runner. Never run or re-sign old results."""
    folder = study / "workflow/dry_runs"
    primary = (study / files["result"]["path"]).is_relative_to(folder)
    if not primary:
        if any(k in state for k in ("execution", "probe_execution", "challenge_seal")):
            raise ValueError("Missing native runner result")
        if any(_detached_receipt(_file(study, files[k]["path"])) for k in ("result", "diagnostic") if k in files):
            raise ValueError("Cannot adopt a native receipt as a manual result. Use its original case.")
        return  # External analyses keep their original, separate review path.
    if ("diagnostic" in files) != ("probe_execution" in state):
        raise ValueError("Missing diagnostic binding")
    program = core.code_fingerprint()
    stale = False
    for result, code, run in (("result", "code", state), ("diagnostic", "probe", state.get("probe_execution"))):
        if result not in files:
            continue
        path = _file(study, files[result]["path"])
        if path.parent.parent != folder / case or path.name != "sandbox.json":
            raise ValueError("Wrong sandbox case")
        token = run.get("execution")
        family = run.get("family")
        if (not isinstance(token, str) or not re.fullmatch("[0-9a-f]{64}", token)
                or not isinstance(family, str) or not family.strip() or family != state.get("family")):
            raise ValueError("Missing or inconsistent native execution identity")
        receipt = core.json_read(path)
        inputs = {k: files[code if k == "code" else k]["sha256"] for k in ("code", "protocol", "data")}
        expected = fingerprint([inputs, family, program])
        if (receipt.get("input_sha256") != inputs or receipt.get("status") != "ok"
                or receipt.get("health_audit", {}).get("passed") is not True
                or receipt.get("raw_data_unmodified") is not True):
            raise ValueError("Expected a successful bound native execution")
        if "runner" in receipt:
            stamp = receipt["runner"]
            if stamp["family"] != family or fingerprint([inputs, family, stamp["program"]]) != token:
                raise ValueError("Inconsistent native execution receipt")
        elif token == expected:
            raise ValueError("Missing current native execution receipt")
        stale |= token != expected
    if stale:
        raise StaleExecution("Program changed. Recompute the original case and review the new snapshot.")


def _preserve_attempt(study, inputs, state):
    """A new computation must not erase an unreviewed attempt or bypass its budget."""
    if state.get("action") != "review":
        return
    primary = _run_identity(study, inputs, state["family"])[2]
    changed = primary != state["execution"]
    if state.get("probe_execution"):
        diagnostic = _run_identity(study, dict(inputs, code=inputs["probe"]), state["family"])[2]
        changed |= diagnostic != state["probe_execution"]["execution"]
    if not changed:
        return
    if len(state["history"]) + 1 >= state["limit"]:
        raise ValueError("Last attempt awaits review. Cannot replace it with another run.")
    entry = {"snapshot": state["snapshot"], "files": state["files"], "issues": {}, "time": core.now(),
             "disposition": "replaced_before_review"}
    if "challenge" in state:
        entry["challenge"] = state["challenge"]
    state["history"].append(entry)


def _checkpoint(study, path, state, inputs, family, request=None):
    # Save the pre-run state, even if the primary has finished when the probe starts.
    frozen = deepcopy(state)
    locked = {k: core.digest(_file(study, inputs[k])) for k in ("data", "protocol")}
    frozen["pending"] = {"runs": [], "inputs": {k: str(v) for k, v in inputs.items()},
                         "family": family, "locked": locked}

    def before_execution(result):
        # Only a new attempt needs permission to start. A diagnostic in
        # that attempt uses the same request, not its own pending checkpoint.
        if request and not frozen["pending"]["runs"]:
            _require_dispatch(study, state["case"], request)
        frozen["pending"]["runs"].append(result)
        tasks._atomic_json(path, frozen)

    return before_execution


def _recover(study, path, state):
    """An interrupted primary/probe pair consumes one attempt, even without a usable result."""
    pending = state.pop("pending")
    receipts = []
    for name in pending["runs"]:
        sha = core.digest(_file(study, name)) if (study / name).is_file() else None
        receipts.append({"path": name, "sha256": sha})
    issue = {"interruption": "Inspect interrupted runs, disclose missing results and reconcile before closing."}
    state["history"].append({"snapshot": fingerprint(receipts), "files": {}, "issues": issue,
                             "interrupted_runs": receipts, "time": core.now()})
    state["open"].update(issue)
    state["resume"] = {"inputs": pending["inputs"], "family": pending["family"], "locked": pending.get("locked", {})}
    exhausted = len(state["history"]) >= state["limit"]
    state.update(action="budget_exhausted" if exhausted else "repair", criteria=CHECKS.copy(),
                 next="Preserve interrupted runs. Report unresolved issues." if exhausted else issue["interruption"])
    tasks._atomic_json(path, state)


def _challenge_pass(study, case, inputs, state, plan, can_run, checkpoint):
    """A failed primary never triggers diagnostics. A contrary result is retained."""
    if core.digest(_file(study, inputs["seal"])) != state["challenge_seal"]:
        raise ValueError("Seal changed mid-run")
    _, defects, _ = _inspect(study, inputs)
    report = {"route": "repair_execution", "novelty": "UNVERIFIED", "approval": "none"}
    limits = {}
    output = {}
    if "empty_result" in defects:
        report["missing"] = list(plan["fields"])
    if not defects:
        output = core.json_read(_file(study, inputs["result"]))["output"]
        report = challenge.assess(plan, output)
    if report["route"] == "run_probe":
        probe = {"code": inputs["probe"], "data": inputs["data"], "protocol": inputs["protocol"]}
        run = state.setdefault("probe_execution", {})
        if "diagnostic" in inputs:
            probe["result"] = inputs["diagnostic"]
        if can_run:
            _execute(study, probe, run, case, plan["family"], checkpoint)
        elif "result" not in probe or "files" not in run:
            raise ValueError("A diagnostic run is required before review")
        files, errors, warnings = _inspect(study, probe)
        if not can_run and files != run["files"]:
            raise ValueError("Changed diagnostic run")
        run["files"] = files
        inputs["diagnostic"] = probe["result"]
        defects.update({"probe." + key: val for key, val in errors.items()})
        limits.update({"probe." + key: val for key, val in warnings.items()})
        if errors:
            report["route"] = "repair_probe"
            if "empty_result" in errors:
                report["missing"] = sorted({row["right"] for row in plan["probe"]["tests"]})
        else:
            diagnostic = core.json_read(_file(study, probe["result"]))["output"]
            report = challenge.assess(plan, output, diagnostic)
    else:
        inputs.pop("diagnostic", None)
        state.pop("probe_execution", None)
    if report.get("missing"):
        defects["incomplete_output"] = report["missing"]
    if report.get("invalid_intervals"):
        defects["invalid_intervals"] = report["invalid_intervals"]
    if report.get("inconclusive"):
        limits["inconclusive"] = ("The contrast interval crosses a registered decision boundary. "
                                  "Check its construction and retain uncertainty for tests " + str(report["inconclusive"]))
    if "blind_answer" in inputs:
        blind = challenge.blind_agreement(study, inputs, state, plan, output)
        report["blind"] = blind
        if blind["different_or_missing"] or blind["binding"] == "late_binding":
            limits["blind"] = "Disclose late binding or disagreement. Check blinding, missing fields and coding."
    if report["route"] in ("audit_reference", "narrow_claim"):
        limits["challenge"] = report["next_experiment"]
    if any(not row["consistent"] for row in report.get("targets", [])):
        limits["reference"] = "Reconcile unmatched fields and source comparability. Never tune to a published number."
    seal = core.json_read(study / inputs["seal"])
    if (core.digest(study / inputs["seal"]) != state["challenge_seal"]
            or any(core.digest(_file(study, inputs[k])) != seal[v] for k, v in
                   (("protocol", "plan_sha256"), ("data", "data_sha256"), ("question", "blind_sha256")))):
        raise ValueError("Frozen challenge inputs changed mid-run")
    now = challenge.contradictions(report)
    if any(challenge.contradictions(h.get("challenge", {})) - now for h in state["history"]):
        limits["previous"] = "Reconcile the earlier contradictory result and the reason for the change."
    state["challenge"] = report
    return defects, limits


def _check_budget(study, case, state):
    history, limit = state["history"], state["limit"]
    if (state["case"] != case or type(limit) is not int or not 1 <= limit <= 12 or len(history) > limit):
        raise ValueError("Inconsistent case or budget")
    if ("budget_sha256" in state and state["budget_sha256"]
            != fingerprint([study.name, case, state["author"], state["limit"]])):
        raise ValueError("Initial dry budget changed")


def _snapshot(study, case, files, disclose, state, plan):
    digest = fingerprint([study.name, case, files, CHECKS])
    if "estimand" in disclose:
        digest = fingerprint([digest, disclose["estimand"]])
    if plan:
        digest = fingerprint([digest, state["challenge"]])
    interrupted = [h["snapshot"] for h in state["history"] if "interrupted_runs" in h]
    if interrupted:
        digest = fingerprint([digest, interrupted])
    return digest


def verify_case(study, case, state):
    """Rebuild the snapshot without running code or changing an old ledger."""
    if "pending" in state or "resume" in state:
        raise ValueError("Interrupted run requires recovery")
    _check_budget(study, case, state)
    verify_runs(study, case, state)
    files = state["files"]
    inputs = {key: row["path"] for key, row in files.items()}
    checked, defects, limits = _inspect(study, inputs)
    if checked != files or defects or state["criteria"] != CHECKS or state.get("needs_rerun"):
        raise ValueError("Recheck current evidence and criteria")
    record = deepcopy(state)
    plan = challenge.bind(study, case, inputs, record, {}, record.get("family"))
    if plan:
        errors, warnings = _challenge_pass(study, case, inputs, record, plan, False, None)
        if errors or record["challenge"] != state["challenge"]:
            raise ValueError("Recheck the challenge against the actual output")
        limits.update(warnings)
    elif "challenge" in state:
        raise ValueError("Missing original challenge")
    digest = _snapshot(study, case, files, limits, record, plan)
    if digest != state["snapshot"] or any(state["limitations"].get(k) != v for k, v in limits.items()):
        raise ValueError("Evidence or limitations changed")
    if state["action"] == "review":
        require_current(study, case, files, state)
        return plan

    history = state["history"]
    if not history or state["open"] or state["action"] != "checked":
        raise ValueError("No independent closure")
    prior = {}
    for entry in history[:-1]:
        if "review" in entry:
            prior = {}
        prior.update(entry["issues"])
    last = history[-1]
    review = last["review"]
    if (last["files"] != files or last["snapshot"] != digest or last["issues"]
            or last["review_sha256"] != fingerprint(review) or review["decision"] != "accept"
            or _review(review, digest, state["author"], prior, state["limitations"])):
        raise ValueError("Independent acceptance does not cover the current evidence")
    require_current(study, case, files, state)
    return plan


def _require_dispatch(study, case, action, snapshot=None):
    """The direct CLI and an interactive reply must obey the same parent constraints."""
    from . import finish

    if action == "revise_method":
        report = finish.inspect_study(study, _revising=case)
        action = "repair"
    else:
        report = finish.inspect_study(study)
    if not any(row["case"] == case and row["action"] == action
               and (snapshot is None or row.get("snapshot") == snapshot) for row in report["actions"]):
        raise ValueError("Check discovery dependencies and the current independent review or execution request")


def advance(study, case, bindings=None, review=None, *, author="current_codex", limit=8, run_r=None,
            first_run_only=False):
    """Idempotently request the next native action or validate an independent review."""
    from . import discovery, finish

    study = Path(study).resolve(strict=True)
    if (not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", case) or not author.strip()
            or type(limit) is not int or not 1 <= limit <= 12):
        raise ValueError("Invalid case, author or attempt limit")
    folder = study / "workflow" / "dry" / case
    if any(p.resolve() != p for p in (folder.parent.parent, folder.parent, folder)):
        raise ValueError("Unexpected dry workflow link")
    path = folder / "current.json"
    if any((folder / f).resolve() != folder / f for f in ("current.json", ".lock")):
        raise ValueError("Unexpected ledger link")
    with tasks.exclusive_file_lock(folder / ".lock", busy_message="Dry loop in progress"):
        if first_run_only and path.exists():
            raise ValueError("Discovery requires a previously unrun case")
        starting = not path.exists()
        state = core.json_read(path) if not starting else {
            "case": case, "author": author, "limit": limit, "history": [], "open": {},
            "budget_sha256": fingerprint([study.name, case, author, limit]),
            "scientific_approval": "UNVERIFIED", "formal_review_effect": "none"}
        _check_budget(study, case, state)
        saved = discovery.challenge_path(study, study / "workflow/finish/current.json")
        if saved.is_file():
            previous = core.json_read(saved)
            pin = previous.get("pins", {}).get(case)
            if starting and (pin or case in previous.get("ledgers", {})):
                raise ValueError("Missing case ledger. Restore the original history and budget.")
            if pin:
                finish._audit_history(study, case, state, pin)
            seal = previous.get("seals", {}).get("challenges/" + case)
            if seal:
                record = discovery.challenge_path(study, challenge._folder(study, case) / "seal.json")
                if not record.is_file() or core.digest(record) != seal:
                    raise ValueError("Restore the original challenge registration before continuing")
        if "pending" in state:
            verify_runs(study, case, state)
            _recover(study, path, state)
        history = state["history"]
        if len(history) >= state["limit"] and state["action"] != "checked":
            return state
        verify_runs(study, case, state)
        inputs = {k: v["path"] for k, v in state.get("files", {}).items()}
        if ("result" in inputs and (study / inputs["result"]).is_relative_to(study / "workflow/dry_runs")
                and not state.get("execution")):
            raise ValueError("Missing native execution identity")
        locked = {}
        request = state.get("action")
        if "resume" in state:
            request = "recover"
            if review is not None:
                raise ValueError("Resume the interrupted case before independent review")
            resume = state.pop("resume")
            inputs.update(resume["inputs"])
            if run_r and run_r != resume["family"]:
                raise ValueError("Cannot change design after interruption")
            run_r = resume["family"]
            locked = resume.get("locked", {})
        inputs.update(bindings or {})
        if any(core.digest(_file(study, inputs[key])) != digest for key, digest in locked.items()):
            raise ValueError("Locked input changed after interruption")
        plan = challenge.bind(study, case, inputs, state, bindings or {}, run_r or state.get("family"))
        checkpoint = None
        inventory = _inventory(study, inputs) if plan else None
        discovery.check_assignment(study, case, inventory, starting=starting)
        if plan:
            if any(Path(inventory[k]["path"]).suffix.lower() != ".r" for k in ("code", "probe") if k in inputs):
                raise ValueError("Bind reviewed .R scripts before starting a challenge")
        if state.get("execution") and "result" in (bindings or {}):
            raise ValueError("Cannot substitute a manually supplied sandbox result")
        if "recalculation" in state.get("files", {}):
            rule = _inventory(study, {"recalculation": inputs["recalculation"]})
            if rule["recalculation"] != state["files"]["recalculation"]:
                raise ValueError("Locked recalculation changed. Review the study design.")
        for key in ("data", "protocol"):
            if "files" in state and core.digest(_file(study, inputs[key])) != state["files"][key]["sha256"]:
                raise ValueError("Locked data or protocol changed. Assess a new design.")
        if review is not None and (state.get("snapshot") is None or bindings or run_r):
            raise ValueError("Freeze the snapshot before submitting an independent review")
        if run_r is not None or state.get("execution"):
            if state.get("action") == "blocked":
                return state
            if run_r is not None and "result" in (bindings or {}):
                raise ValueError("Do not supply result with the R runner")
            if review is not None and state.get("execution"):
                if any(core.digest(_file(study, inputs[k])) != state["files"][k]["sha256"] for k in inputs):
                    raise ValueError("Inputs changed before independent verification")
            if len(history) < state["limit"] and review is None:
                family = run_r or state["family"]
                if state.get("execution"):
                    _preserve_attempt(study, inputs, state)
                if plan and request in ("checked", "review"):
                    # A changed user script is a method revision. An unchanged
                    # script under another runner needs a scheduled rerun.
                    same = all(core.digest(_file(study, inputs[k])) == state["files"][k]["sha256"]
                               for k in ("code", "probe") if k in inputs)
                    request = "rerun" if same else "revise_method"
                checkpoint = _checkpoint(study, path, state, inputs, family, request if plan else None)
                _execute(study, inputs, state, case, family, checkpoint)
        if plan:
            extra, limits = _challenge_pass(study, case, inputs, state, plan,
                                            review is None and len(history) < state["limit"], checkpoint)
        files, defects, disclose = _inspect(study, inputs)
        if plan:
            defects.update(extra)
            disclose.update(limits)
        if "files" in state:
            for key in ("data", "protocol"):
                if files[key]["sha256"] != state["files"][key]["sha256"]:
                    raise ValueError("Locked data or protocol changed. Preserve this case and assess a new design.")
            same_result = files["result"]["sha256"] == state["files"]["result"]["sha256"]
            if files["code"]["sha256"] != state["files"]["code"]["sha256"] and same_result:
                defects["rerun"] = "Code changed. Bind a fresh result with a new input receipt, even if estimates are identical."
            if state.get("needs_rerun") and same_result:
                defects["rerun"] = state["open"]["rerun"]
        digest = _snapshot(study, case, files, disclose, state, plan)
        if len(history) >= state["limit"] and digest != state.get("snapshot"):
            raise ValueError("Budget exhausted. Cannot change a completed experiment.")
        if not defects:
            require_current(study, case, files, state)
        if review is not None and digest != state.get("snapshot"):
            raise ValueError("Inputs changed. Obtain an independent review of a new snapshot")
        if digest != state.get("snapshot"):
            if state.get("action") == "blocked":
                raise ValueError("Rejected design. Preserve the case and assess the decision.")
            if "files" in state and any(files.get(k) != state["files"].get(k) for k in ("result", "diagnostic")):
                for name in ("figure", "table", "manuscript", "abstract"):
                    if name in files and files[name] == state["files"].get(name):
                        disclose[name] = "Result changed. Verify unchanged downstream artifact: " + name
            for k, v in state.get("limitations", {}).items():
                if k in ("figure", "table", "manuscript", "abstract") and state["files"][k] == files.get(k):
                    disclose[k] = v
            state.update(files=files, snapshot=digest, limitations=disclose, action="review", needs_rerun="rerun" in defects)
            if defects and len(history) < state["limit"]:
                history.append({"snapshot": digest, "files": files, "issues": defects, "time": core.now()})
                if plan:
                    history[-1]["challenge"] = state["challenge"]
            state["open"].update(defects)
        if defects:
            if review is not None:
                raise ValueError("Repair mechanical failures before review")
            state["action"] = "repair"
        if review is not None:
            if not isinstance(review, dict):
                raise ValueError("Expected a review record")
            if history and history[-1].get("review_sha256") == fingerprint(review) and history[-1]["snapshot"] == digest:
                return state
            if any(r.get("review_sha256") == fingerprint(review) for r in history):
                raise ValueError("An old independent review cannot close a reopened problem")
            if state["action"] != "review":
                raise ValueError("Bind changed artifacts before a new review")
            if plan:
                _require_dispatch(study, case, "review", digest)
            issues = _review(review, digest, state["author"], state["open"], state["limitations"])
            history.append({"snapshot": digest, "files": files, "review_sha256": fingerprint(review),
                            "review": review, "issues": issues, "time": core.now()})
            if plan:
                history[-1]["challenge"] = state["challenge"]
            state.update(open=issues, action="repair" if issues else "checked")
            if review["decision"] == "reject":
                state["action"] = "blocked"
        if state["action"] not in ("checked", "blocked") and len(history) >= state["limit"]:
            state["action"] = "budget_exhausted"
        elif state["action"] == "repair" and len(history) >= 3 and all(
                set(row["issues"]) == set(state["open"]) for row in history[-3:]):
            state["action"] = "change_strategy"
        state["criteria"] = CHECKS.copy()
        state["next"] = {
            "review": "Send this exact snapshot for independent challenge, then reconcile all prior findings.",
            "repair": "Reproduce each issue. Fix causes, rerun affected checks and revisit dependent claims.",
            "checked": "Return the bounded conclusion with evidence, limits and unresolved scientific decisions.",
            "change_strategy": "Isolate a minimal failing example and use an independent method to diagnose it.",
            "budget_exhausted": "Preserve failed attempts. Summarize remaining uncertainty and any decisions required.",
            "blocked": "The design was rejected. Preserve it and explain which assumption failed.",
        }[state["action"]]
        if not path.exists() or core.json_read(path) != state:
            discovery.check_assignment(study, case, files if plan else None)
            tasks._atomic_json(path, state)
        return state


def main(argv=None):
    parser = argparse.ArgumentParser(prog="epistat converge")
    parser.add_argument("study")
    parser.add_argument("--case", default="main")
    parser.add_argument("--bind", action="append", default=[], metavar="KEY=STUDY_PATH")
    parser.add_argument("--review", type=Path)
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--run-r", metavar="DESIGN_FAMILY", help="Run bound R code on change via the local R sandbox")
    args = parser.parse_args(argv)
    try:
        links = dict(x.split("=", 1) for x in args.bind)
        if len(links) != len(args.bind):
            raise ValueError("Duplicate binding")
        study = core.study_path(args.study)
        if args.review:
            from . import isolation
            isolation.check_io(core.ROOT, study, args.review)
        state = advance(study, args.case, links,
                        core.json_read(args.review) if args.review else None, limit=args.limit, run_r=args.run_r)
    except (ValueError, TypeError, KeyError, OSError, tasks.TaskConflict) as exc:
        parser.exit(2, str(exc))
    print(json.dumps({k: v for k, v in state.items() if k != "history"} | {"rounds": len(state["history"])},
                     ensure_ascii=False, indent=2))
    return 0 if state["action"] == "checked" else 1
