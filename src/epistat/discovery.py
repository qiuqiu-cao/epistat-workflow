"""Predeclare competing predictions and select public dry experiments without fitting a novelty score."""
from __future__ import annotations

import argparse
import hashlib
from contextlib import nullcontext
from itertools import combinations
import json
import re
from pathlib import Path

from . import challenge, convergence, core, experiment_design, scouting, tasks, transfer_audit
from .experiment_design import rank


def contrasts(anchors):
    """Surface literal differences for a reader to investigate, never certify a contradiction."""
    return [{"facet": a["facet"], "left": a, "right": b} for a, b in combinations(anchors, 2)
            if a["facet"] == b["facet"] and a["source"] != b["source"] and a["observation"] != b["observation"]]


def validate(p):
    def require(row, keys):
        if not isinstance(row, dict) or not all(challenge._text(row.get(k)) for k in keys):
            raise ValueError("Missing question, evidence or lesson boundaries")
    require(p, ("question", "decision", "replication", "closest"))
    if not isinstance(p.get("anchors"), list):
        raise ValueError("Expected a list of references")
    for item in p["anchors"]:
        require(item, ("source", "location", "facet", "observation"))
    if not contrasts(p["anchors"]):
        raise ValueError("Supply two located, distinct source statements on a common facet")
    candidates = p["candidates"]
    if (not isinstance(candidates, dict) or p["replication"] in candidates
            or type(p["budget"]) is not int or p["budget"] < 1):
        raise ValueError("Separate the replication and experimental budget")
    if p.get("selection", "greedy") not in ("greedy", "minimax"):
        raise ValueError("Use greedy or minimax selection")
    for item in candidates.values():
        if (not isinstance(item, dict) or type(item["cost"]) is not int or item["cost"] <= 0
                or type(item["signal"]) is not int or item["signal"] < 0):
            raise ValueError("Invalid cost or comparison index")
    models = p["predictions"]
    if (not isinstance(models, dict) or len(models) < 2 or any(
            not isinstance(row, dict) or set(row) != set(candidates) or any(type(x) is not bool for x in row.values())
            for row in models.values())):
        raise ValueError("Specify each competing prediction before observing the output")
    if any(not challenge._text(name) for name in models):
        raise ValueError("Give each explanation a name")
    if p.get("selection") == "minimax" and not experiment_design.can_search(p):
        raise ValueError("Minimax requires at most 10 candidates and 64 hypotheses")
    lesson = p["lesson"]
    require(lesson, ("origin", "holdout", "trigger", "method", "exclude"))
    if lesson["origin"] == lesson["holdout"] or {lesson["origin"], lesson["holdout"]} - candidates.keys():
        raise ValueError("Separate the lesson source and transfer task")


def _read_plan(source):
    raw = source.read_bytes()
    p = core.strict_json(raw, label="plan")
    validate(p)
    for case in (p["replication"], *p["candidates"]):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", case):
            raise ValueError("Invalid case")
    return p, hashlib.sha256(raw).hexdigest()


def design(study):
    study = Path(study).resolve(strict=True)
    source = challenge_path(study, study / "protocol/discovery.json")
    p, digest = _read_plan(source)
    return dict(status="planning_only", plan_sha256=digest, question=p["question"], decision=p["decision"],
                prior_limit=p["closest"], novelty="UNVERIFIED", formal_review_effect="none",
                scout=scouting.preview(p), **experiment_design.preview(p))


def _inputs(study, p, blind):
    keys = [p["replication"], *p["candidates"]]
    frozen = {}
    for name in keys:
        root = challenge._folder(study, name)
        seal = core.json_read(challenge._path(study, root / "seal.json"))
        plan = core.json_read(challenge._path(study, seal["bindings"]["protocol"]))
        inputs = {"code": "pending.R"}
        if name == p["replication"] and blind:
            inputs["blind_answer"] = blind
        challenge.bind(study, name, inputs, {"history": [], "author": "current_codex"}, {}, plan["family"])
        if plan.get("probe") or (name == p["replication"] and not plan.get("targets")):
            raise ValueError("Use one registered R script per case and numerical replication targets")
        if name in p["candidates"] and p["candidates"][name]["signal"] >= len(plan.get("tests", [])):
            raise ValueError("Signal must reference a preregistered comparison")
        frozen[name] = {key: {"path": val, "sha256": core.digest(challenge._path(study, val))}
                        for key, val in inputs.items() if key != "code"}
    if len({r["data"]["sha256"] for r in frozen.values()}) != len(keys):
        raise ValueError("Repeated input bytes cannot serve as separate experiments")
    transfer_audit.audit(study, p, frozen)
    return frozen


def _require_assignment(expected, bound):
    if (any(bound.get(k) != v for k, v in expected.items())
            or ("blind_answer" in bound) != ("blind_answer" in expected)):
        raise ValueError("Run differs from the frozen task")


def _check_members(study, frozen):
    """Check even those cases which an early stop will leave unassessed."""
    for name, expected in frozen.items():
        path = challenge_path(study, study / "workflow/dry" / name / "current.json")
        if not path.is_file():
            continue
        state = core.json_read(path)
        for row in state["history"]:
            if "interrupted_runs" not in row:
                _require_assignment(expected, row["files"])
        if "files" in state:
            _require_assignment(expected, state["files"])
        for key in ("pending", "resume"):
            if key in state:
                inputs = state[key]["inputs"]
                relevant = {k: v for k, v in inputs.items() if k in expected or k == "blind_answer"}
                _require_assignment(expected, convergence._inventory(study, relevant))


def _membership_hint(path):
    """Look only for another record naming the case. Never validate evidence from this fallback."""
    if not path.is_file():
        return {}
    try:
        doc = core.json_read(path)
    except (ValueError, OSError):
        return {}
    return doc if isinstance(doc, dict) else {}


def membership_hints(study):
    """Plan and dispatch names can veto a new start but cannot authorize one."""
    plan = _membership_hint(challenge_path(study, study / "protocol/discovery.json"))
    order = _membership_hint(challenge_path(study, study / "workflow/discovery/order.json"))
    names = [plan.get("replication")]
    candidates = plan.get("candidates")
    if isinstance(candidates, dict):
        names.extend(candidates)
    steps = order.get("steps")
    if isinstance(steps, list):
        names.extend(row.get("case") for row in steps if isinstance(row, dict))
    return {k for k in names if isinstance(k, str)}


def check_assignment(study, case, proposed, *, starting=False):
    """Enforce the parent contract on direct calls, even when no R job would start."""
    parent = challenge_path(study, study / "workflow/discovery/seal.json")
    source = challenge_path(study, study / "protocol/discovery.json")
    order = challenge_path(study, parent.with_name("order.json"))
    saved = core.json_read(parent) if proposed and parent.is_file() else _membership_hint(parent)
    frozen = saved.get("inputs", {})
    if not isinstance(frozen, dict) or case not in frozen:
        # A lost seal or an omitted member does not turn a registered case
        # into an independent analysis. Check the remaining records by name.
        if case in membership_hints(study):
            raise ValueError("Missing discovery assignment for frozen task")
        return
    _require_assignment(frozen[case], proposed or {})
    if (saved["study"] != study.name or not source.is_file() or core.digest(source) != saved["plan_sha256"]
            or not order.is_file() or core.json_read(order).get("inputs") != convergence.fingerprint(frozen)):
        raise ValueError("Check discovery dependencies and the current independent review or execution request")
    _check_members(study, frozen)
    if starting:
        log = core.json_read(order)
        steps = log.get("steps")
        if not isinstance(steps, list) or any(not isinstance(s, dict) or s.get("case") == case for s in steps):
            raise ValueError("Missing ledger or invalid discovery sequence. Restore the original case.")
        if steps:
            convergence._require_dispatch(study, case, "continue_discovery")
        else:
            # Even an early manual inspection (never a blind transfer)
            # needs the untouched inputs of the entire registered design.
            p, _ = _read_plan(source)
            if _inputs(study, p, saved["blind"]) != frozen:
                raise ValueError("Frozen research inputs changed")


def _evidence(study, name, files, state):
    if (state.get("case") != name or state.get("action") not in ("review", "checked")
            or "pending" in state or state.get("open")):
        return None
    _require_assignment(files, state["files"])
    if not convergence.verify_case(study, name, state):
        raise ValueError("Missing discovery challenge")
    return state["challenge"]


def blind_precision(study, frozen, result):
    """Supplement exact matches with distances under the original publication tolerances."""
    output = core.json_read(study / result["path"])["output"]
    answers = core.json_read(study / frozen["blind_answer"]["path"])["values"]
    targets = core.json_read(study / frozen["protocol"]["path"])["targets"]
    differences = []
    for row in targets:
        key = row["field"]
        value = answers.get(key)
        valid = challenge.number(value)
        matched = valid and challenge._stable(value, output[key], row["tolerance"])
        reference = valid and challenge._stable(value, row["value"], row["tolerance"])
        difference = abs(value-output[key]) if valid else None
        differences.append({"field": key, "tolerance": row["tolerance"], "consistent": matched,
                            "matches_reference": reference, "missing_or_invalid": not valid,
                            "absolute_difference": difference if challenge.number(difference) else None})
    return {"target_rows": len(targets), "within_tolerance": sum(x["consistent"] for x in differences),
            "differences": differences}


def _chronology(study, frozen, log, completed):
    """Compare actual dispatcher receipts, never use file dates or reconstructed rank as evidence."""
    steps = log.get("steps", [])
    if not steps:
        return "unrecorded" if completed else "not_started"
    if log.get("inputs") != convergence.fingerprint(frozen) or len(steps) != len(completed):
        return "incomplete"
    for (name, row), step in zip(completed.items(), steps, strict=True):
        if step.get("case") != name:
            return "out_of_order"
        state = core.json_read(study / "workflow/dry" / name / "current.json")
        if (step.get("code") != state["files"]["code"] or step.get("result") != row["result"]
                or step.get("execution") != state.get("execution")):
            return "method_or_run_changed"
    return "recorded"


def _original_sequence(study, p, frozen, log):
    """Check the original dispatch record independently of the current results.

    Use the original receipts only to check the historical order, never for an observation,
    new allocation, replacement record or claim of renewed blinding.
    """
    steps = log.get("steps")
    if not isinstance(steps, list) or log.get("inputs") != convergence.fingerprint(frozen):
        return False
    seen = set()
    pool, funds, expected = list(p["predictions"]), p["budget"], p["replication"]
    for step in steps:
        if not isinstance(step, dict) or expected is None or step.get("case") != expected:
            return False
        name = expected
        path = challenge_path(study, study / "workflow/dry" / name / "current.json")
        if name in seen or not path.is_file():
            return False
        state = core.json_read(path)
        first = state["history"][0] if state["history"] else state
        files = first.get("files", {})
        # The first successful dispatch has no preceding interruption or changed method.
        if not isinstance(first.get("challenge"), dict) or first.get("snapshot") != convergence._snapshot(
                study, name, files, {}, {"history": [], "challenge": first["challenge"]}, True):
            return False
        if (not all(key in files and step.get(key) == files[key] for key in ("code", "result"))
                or any(files.get(k) != v for k, v in frozen[name].items())):
            return False
        execution = state.get("execution")
        result = convergence._file(study, files["result"]["path"])
        if core.digest(result) != files["result"]["sha256"]:
            return False
        if files["result"] != state["files"]["result"]:
            # Once a case has been rerun, only an independently bound original can confirm this step.
            receipt = core.json_read(result)
            runner = receipt.get("runner", {})
            inputs = {k: files[k]["sha256"] for k in ("data", "protocol", "code")}
            if not runner.get("program") or receipt.get("input_sha256") != inputs:
                return False
            execution = convergence.fingerprint([inputs, runner["family"], runner["program"]])
        if not execution or step.get("execution") != execution:
            return False
        seen.add(name)
        if name == p["replication"]:
            funds -= 1
        else:
            option = p["candidates"][name]
            funds -= option["cost"]
            tests = first["challenge"].get("tests")
            if not isinstance(tests, list) or not 0 <= option["signal"] < len(tests):
                return False
            value = tests[option["signal"]]["consistent"]
            if value is not None:
                pool = [h for h in pool if p["predictions"][h][name] is value]
        ranking = rank(p, pool, seen, funds)
        expected = ranking[0]["case"] if ranking else None
    for name in frozen.keys() - seen:
        path = challenge_path(study, study / "workflow/dry" / name / "current.json")
        if path.exists():
            state = core.json_read(path)
            if (state.get("action") in ("review", "checked")
                    or any("review" in r or "disposition" in r for r in state.get("history", []))):
                return False
    return True


def _next(study, p, frozen, log, revising=None):
    available = p["budget"]
    surviving = list(p["predictions"])
    completed = {}
    report = dict(question=p["question"], source_differences=contrasts(p["anchors"]), decision=p["decision"],
                  prior_limit=p["closest"], observations=completed, remaining=surviving, budget_left=available,
                  lesson_status="not_tested", novelty="UNVERIFIED", formal_review_effect="none",
                  status="pending", next_case=p["replication"], ranking=[], chronology="not_verified",
                  separation=transfer_audit.separation(p))
    states = {name: challenge_path(study, study / "workflow/dry" / name / "current.json") for name in frozen}
    while report["next_case"]:
        name = report["next_case"]
        path = states[name]
        if not path.is_file():
            break
        state = core.json_read(challenge_path(study, path))
        try:
            result = None if name == revising else _evidence(study, name, frozen[name], state)
        except convergence.StaleExecution:
            report.update(status="repair_or_review_case", next_case=None, blocked_case=name, ranking=[],
                          chronology="method_or_run_changed", lesson_status="order_unverified",
                          recovery={"action": "check_execution", "attempts": len(state["history"]), "limit": state["limit"]})
            break
        if result is None:
            report.update(status="repair_or_review_case", next_case=None, blocked_case=name, ranking=[],
                          recovery={"action": "inspect_pending" if "pending" in state else state.get("action"),
                                    "issues": sorted(state.get("open", {})), "attempts": len(state.get("history", [])),
                                    "limit": state.get("limit")})
            break
        item = dict(snapshot=state["snapshot"], review=state["action"], result=state["files"]["result"],
                    matched=result["matched_targets"], targets=result["target_count"], route=result["route"])
        if "blind" in result:
            item.update(blind=result["blind"], precision=blind_precision(study, frozen[name], item["result"]))
        completed[name] = item
        available -= 1 if name == p["replication"] else p["candidates"][name]["cost"]
        report.update(budget_left=available, next_case=None)
        replication = name == p["replication"]
        signal = None if replication else p["candidates"][name]["signal"]
        failed = [{"kind": kind, "index": i, "comparison": challenge.public_row(kind, row)}
                  for kind in ("targets", "tests") for i, row in enumerate(result[kind])
                  if not row["consistent"] and not (kind == "tests" and i == signal)]
        # Agreement with the run and agreement with the reference are not transitive at a tolerance.
        if "precision" in item:
            failed.extend({"kind": "blind_targets", "index": i, "comparison": row}
                          for i, row in enumerate(item["precision"]["differences"])
                          if not row["consistent"] or not row["matches_reference"])
        if failed:
            item.update(failed_controls=failed)
            report.update(status="check_replication" if replication else "check_controls",
                          blocked_case=name, ranking=[])
            break
        if not replication:
            item["ranking"] = report["ranking"]
            item["signal_index"] = signal
            item["signal"] = challenge.public_row("tests", result["tests"][signal])
            outcomes = experiment_design.branches(p, surviving, name)
            consistent = item["signal"]["consistent"]
            if consistent is None:
                # The observation consumed its budget, but discriminates neither binary prediction.
                item["excluded"] = []
                report.setdefault("inconclusive", []).append(name)
            else:
                item["excluded"] = outcomes["inconsistent" if consistent else "consistent"]
                surviving = outcomes["consistent" if consistent else "inconsistent"]
            item["retained"] = surviving
            report["remaining"] = surviving
        report["ranking"] = rank(p, surviving, completed, available)
        if report["ranking"]:
            report["next_case"] = report["ranking"][0]["case"]
    if "blocked_case" in report:
        # Never treat pre-existing later runs as unseen, verified, or evidence for selecting a hypothesis.
        report["unassessed_cases"] = [name for name, path in states.items() if path.exists()
                                      and name not in completed and name != report["blocked_case"]]
        return report
    if any(path.exists() and name not in completed for name, path in states.items()):
        raise ValueError("Out-of-order results require review; do not call them unseen")
    report["chronology"] = _chronology(study, frozen, log, completed)
    if report["next_case"]:
        report["status"] = "ready"
        return report
    report["status"] = ("unmodelled_result" if not surviving else "bounded" if len(surviving) == 1
                        else "budget_or_no_discriminator")
    # Only an untried split can justify withholding an inconclusive handoff for funds or prerequisites.
    if (report.get("inconclusive") and surviving
            and not any(all(experiment_design.branches(p, surviving, c).values())
                        for c in p["candidates"] if c not in completed)):
        report["status"] = "inconclusive"
        report["lesson_status"] = "inconclusive"
    lesson = p["lesson"]
    origin, holdout = lesson["origin"], lesson["holdout"]
    if origin in completed and holdout in completed:
        report["lesson_status"] = "not_supported"
        if report.get("inconclusive"):
            report["lesson_status"] = "inconclusive"
        elif (list(completed).index(origin) < list(completed).index(holdout) and len(surviving) == 1
                and all(completed[k]["signal"]["consistent"] for k in (origin, holdout))):
            anchor = completed[p["replication"]]
            ok = (all(row["review"] == "checked" for row in completed.values())
                  and anchor["route"] == "challenge_transfer" and anchor["matched"] == anchor["targets"])
            if report["chronology"] != "recorded":
                report["lesson_status"] = "order_unverified"
            else:
                report.update(lesson_status="local_candidate" if ok else "pending_evidence", lesson=lesson)
    return report


def _follow_up(p, report):
    """Separate what a signal discriminates from what may be adopted after independent review."""
    observations = report["observations"]
    remaining = report["remaining"]
    pending = [name for name, item in observations.items() if item["review"] != "checked"]
    groups = experiment_design.indistinguishable(p, remaining)
    status = report["status"]
    # Revisit every registered prediction against ALL valid signals, even after first exclusion.
    # Prioritize checks where a whole alternative hinges on one comparison.
    single_conflicts = {}
    for hypothesis, predictions in p["predictions"].items():
        conflicts = [case for case, item in observations.items()
                     if "signal" in item and item["signal"]["consistent"] is not None
                     and predictions[case] != item["signal"]["consistent"]]
        if len(conflicts) == 1:
            single_conflicts[hypothesis] = conflicts[0]
    out = dict(pending_reviews=pending, indistinguishable=groups, single_conflicts=single_conflicts)
    if report.get("inconclusive"):
        out["inconclusive"] = report["inconclusive"]
    if "blocked_case" in report:
        out["action"] = status
    elif status == "ready":
        case = report["next_case"]
        if report["chronology"] not in ("not_started", "recorded"):
            out["action"] = "audit_execution_order"
        elif case == p["replication"]:
            out["action"] = "replicate"
        else:
            out["action"] = "test_prediction"
            out["predictions_by_outcome"] = experiment_design.branches(p, remaining, case)
    elif status == "unmodelled_result":
        out["action"] = "reconsider_explanations"
    elif status == "budget_or_no_discriminator":
        if groups and len(groups[0]) == len(remaining):
            out["action"] = "seek_new_discriminator"
        else:
            unrestricted = rank(p, remaining, observations, sum(c["cost"] for c in p["candidates"].values()))
            out["action"] = "budget_limit" if unrestricted else "prerequisite_not_selectable"
    elif report.get("inconclusive"):
        out["action"] = "retain_uncertainty"
    elif report["lesson_status"] == "not_supported":
        out["action"] = "narrow_claim"
    elif report["chronology"] != "recorded":
        out["action"] = "audit_execution_order"
    elif pending:
        out["action"] = "independent_review"
    elif report["lesson_status"] == "local_candidate":
        out["action"] = "assess_local_applicability"
    else:
        out["action"] = "limit_to_tested_cases"
    if out["action"] in {"reconsider_explanations", "seek_new_discriminator", "narrow_claim",
                         "retain_uncertainty", "budget_limit", "prerequisite_not_selectable"}:
        if report.get("chronology", "recorded") != "recorded":
            out["action"] = "audit_execution_order"
        else:
            out["reentry"] = scouting.reentry(p, report, single_conflicts)
    return out


def challenge_path(study, path):
    if path.resolve() != path or not path.is_relative_to(study):
        raise ValueError("Unexpected ledger path")
    return path


def drive(study, *, prepare=False, blind=None, scripts=None, _revising=None):
    """No commands in a plan. Only explicit local bindings can start R."""
    study = Path(study).resolve(strict=True)
    folder = challenge_path(study, study / "workflow/discovery")
    path = challenge_path(study, folder / "seal.json")
    order = challenge_path(study, folder / "order.json")
    source = challenge._path(study, "protocol/discovery.json")
    # Read-only previews must work from an archived study without creating a lock file.
    writer = prepare or scripts
    if writer and _revising is not None:
        raise ValueError("Method revision preflight is read-only")
    lock = tasks.exclusive_file_lock(challenge_path(study, folder / ".lock"), busy_message="Discovery active")
    with lock if writer else nullcontext():
        saved = None if prepare else core.json_read(path)
        if not prepare:
            if blind:
                raise ValueError("Blind answers must be registered before running")
            blind = saved["blind"]
        p, plan_hash = _read_plan(source)
        frozen = _inputs(study, p, blind)
        signature = dict(plan_sha256=plan_hash, study=study.name, inputs=frozen, blind=blind)
        if prepare:
            if path.exists() or order.exists() or scripts or any(
                    (study/"workflow/dry"/name/"current.json").exists() for name in frozen):
                raise ValueError("Cannot replace a seal or retrospectively register results")
            tasks._atomic_json(path, signature)
            tasks._atomic_json(order, {"inputs": convergence.fingerprint(frozen), "steps": []})
        elif signature != saved:
            raise ValueError("Frozen research inputs changed")
        log = core.json_read(order) if order.is_file() else {}
        approved = {}
        if scripts:
            if set(scripts) != set(frozen):
                raise ValueError("Explicitly bind the reviewed R scripts for every planned case")
            for name, code in scripts.items():
                file = challenge._path(study, code)
                if file.suffix.lower() != ".r" or not file.is_relative_to(study / "analysis"):
                    raise ValueError("Only study-local analysis R scripts")
                approved[name] = core.digest(file)
                if "code" in frozen[name] and frozen[name]["code"] != {
                        "path": file.relative_to(study).as_posix(), "sha256": approved[name]}:
                    raise ValueError("Script differs from the registered method")
        while True:
            if core.digest(source) != plan_hash or core.json_read(path) != signature or _inputs(study, p, blind) != frozen:
                raise ValueError("Frozen research inputs changed during execution")
            _check_members(study, frozen)
            report = _next(study, p, frozen, log, _revising)
            report.update(plan_sha256=plan_hash, selection=p.get("selection", "greedy"))
            report["follow_up"] = _follow_up(p, report)
            # A current match can be a copied rerun. The two identities must be checked separately.
            report["original_order_intact"] = _original_sequence(study, p, frozen, log)
            if not report["original_order_intact"]:
                if report["chronology"] in ("recorded", "not_started"):
                    report["chronology"] = "unrecorded"
                report.pop("lesson", None)
                report["lesson_status"] = "order_unverified"
                report["follow_up"].pop("reentry", None)
                report["follow_up"]["action"] = "audit_execution_order"
            name = report["next_case"]
            if not name or not scripts:
                if not writer and (core.json_read(order) if order.is_file() else {}) != log:
                    raise ValueError("Discovery sequence changed during inspection")
                return report
            if report["chronology"] not in ("not_started", "recorded") or not report["original_order_intact"]:
                raise ValueError("First execution sequence is not intact. Preserve the existing evidence.")
            inputs = {"code": scripts[name]}
            if core.digest(challenge._path(study, inputs["code"])) != approved[name]:
                raise ValueError("Reviewed code changed")
            if blind and name == p["replication"]:
                inputs["blind_answer"] = blind
            family = core.json_read(study / frozen[name]["protocol"]["path"])["family"]
            started = core.now()
            state = convergence.advance(study, name, inputs, run_r=family, first_run_only=True)
            if (state["action"] == "review" and not state["history"]
                    and state["files"]["code"]["sha256"] == approved[name]
                    and core.json_read(order) == log):
                log["steps"].append({"case": name, "started": started, "finished": core.now(),
                                     "code": state["files"]["code"], "result": state["files"]["result"],
                                     "execution": state["execution"]})
                tasks._atomic_json(order, log)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="epistat discovery")
    parser.add_argument("study")
    parser.add_argument("--design", action="store_true", help="Read predictions only, without sealing or executing")
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--blind")
    parser.add_argument("--code", action="append", default=[], metavar="CASE=ANALYSIS.R")
    args = parser.parse_args(argv)
    try:
        scripts = dict(x.split("=", 1) for x in args.code)
        if len(scripts) != len(args.code):
            raise ValueError("Duplicate case")
        if args.design:
            if args.prepare or args.blind is not None or args.code:
                raise ValueError("--design cannot be combined with --prepare, --blind or --code")
            out = design(core.study_path(args.study))
        else:
            out = drive(core.study_path(args.study), prepare=args.prepare, blind=args.blind, scripts=scripts)
    except (ValueError, KeyError, TypeError, OSError, tasks.TaskConflict) as exc:
        parser.exit(2, str(exc))
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["status"] in ("planning_only", "ready", "bounded") else 1
