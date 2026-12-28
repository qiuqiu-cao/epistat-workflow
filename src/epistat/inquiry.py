"""Pressure-test a proposed question and locate which observed facts could change the answer."""
from __future__ import annotations

import argparse
from decimal import Decimal, localcontext
import json
from pathlib import Path
import re

from . import challenge, core, discovery, experiment_design, finish, scouting, transfer_audit


def _plan(study):
    return discovery._read_plan(discovery.challenge_path(study, study / "protocol/discovery.json"))


def _weak_pairs(plan):
    """Structural redundancy only. Two checks may still share the same source of error."""
    predictions = plan["predictions"]
    groups = experiment_design.indistinguishable(plan, list(predictions))
    # Index distinct signatures by deleting one bit, avoiding a quadratic scan of all pairs.
    by_signature = {}
    for h, values in predictions.items():
        signature = tuple(values[c] for c in plan["candidates"])
        by_signature.setdefault(signature, []).append(h)
    weak = []
    for signature, hypotheses in by_signature.items():
        for i, case in enumerate(plan["candidates"]):
            if signature[i]:
                continue
            other = signature[:i] + (True,) + signature[i+1:]
            if other in by_signature:
                weak.append(dict(only_case=case, if_inconsistent=hypotheses, if_consistent=by_signature[other]))
    return groups, weak


def _prior_question(study, plan, previous):
    """The new study contributes only its proposed prediction table and source labels."""
    source_path = Path(previous).resolve(strict=True)
    if study == source_path:
        raise ValueError("A study cannot be its own transfer check")
    source = _read(source_path)
    if source["status"] != "exploratory_only":
        return _learning(source, {})
    old, digest = _plan(source_path)
    if source["plan_sha256"] != digest:
        raise ValueError("Changed source plan")
    cautions = ["target_measurements_not_read", "target_overlap_not_checked"]
    changed = [key for key in ("method", "trigger", "exclude") if plan["lesson"][key] != old["lesson"][key]]
    if changed:
        cautions.append("different_lesson_conditions")
    for key in ("cohort", "source"):
        def labels(parent, field=key):
            validation = parent.get("validation") or {}
            if not isinstance(validation, dict):
                return set()
            values = [v.get(field) for v in validation.values() if isinstance(v, dict)]
            return {v.strip() if field == "source" else v.strip().casefold()
                    for v in values if challenge._text(v)}
        if labels(plan) & labels(old):
            cautions.append(f"shared_{key}_label")
    if source["lesson_status"] == "not_supported":
        action = "try_to_reproduce_failure"
    elif source["lesson_status"] != "local_candidate":
        action = "resolve_source_limits"
    elif changed:
        action = "derive_new_prediction"
    else:
        action = "prespecify_fresh_test"
    return dict(status="question_only", source=source_path.name, source_sha256=digest,
                instruction_authority=False, changes_defaults=False,
                source_outcome=source["lesson_status"], prior_question=old["question"],
                prior_conditions={k: old["lesson"][k] for k in ("method", "trigger", "exclude")},
                changed_conditions=changed, source_boundary=source["decision_boundary"],
                source_counterexamples=[r["case"] for r in source["observations"] if r["signal"]["consistent"] is False],
                source_shared_checks=source["shared_source_checks"]["groups"],
                cautions=cautions, action=action, transfer=False, independence="UNVERIFIED")


def design(study, learn_from=None):
    study = Path(study).resolve(strict=True)
    plan, sha = _plan(study)
    preflight = experiment_design.preview(plan)
    groups, weak = _weak_pairs(plan)
    out = dict(status="planning_only", question=plan["question"], decision=plan["decision"],
                prior_limit=plan["closest"], plan_sha256=sha, design=preflight, scout=scouting.preview(plan),
                single_point_dependencies=weak, independence="UNVERIFIED",
                prediction_stress=experiment_design.stress_design(plan),
                next_step="propose_opposite_predictions" if groups else
                preflight["action"] if preflight["action"] != "check_protocol_and_sources" else
                "seek_independent_check" if weak else "test_scope_assumptions",
                novelty="UNVERIFIED", formal_review_effect="none")
    if learn_from is not None:
        out["learning"] = _prior_question(study, plan, learn_from)
        if _plan(study)[1] != sha:
            raise ValueError("Proposed plan changed during comparison")
    return out


def _gap(row):
    # Use decimal strings exactly as in challenge._stable. No difference of rounded display values.
    with localcontext() as ctx:
        ctx.prec = 700
        a, b = challenge.observed_pair(row)
        x, y = (Decimal(v.numerator) / Decimal(v.denominator) for v in (a, b))
        t = Decimal(str(row["tolerance"]))
        expect = row["expect"]
        point = challenge._compare_exact(a, b, t, expect)
        if point is not row.get("point_consistent", row["consistent"]):
            raise ValueError("Direction does not match the measured values")
        delta = x-y if expect == "greater" else y-x if expect == "less" else abs(x-y)
        interval = {}
        if "interval" in row:
            lo, hi = row["observed_lower"], row["observed_upper"]
            if (not Decimal(str(lo)) <= x-y <= Decimal(str(hi))
                    or challenge.interval_verdict(lo, hi, row["tolerance"], expect) is not row["consistent"]):
                raise ValueError("Inconsistent contrast interval")
            worst = challenge.criterion_range(lo, hi, expect)[int(expect == "stable")]
            interval = dict(least_favorable_criterion=str(worst), point_only_gap=True)
            delta = Decimal(str(worst))
        return dict(absolute_gap=str(abs(x-y)), signed_left_minus_right=str(x-y),
                    gap_minus_tolerance=str(abs(x-y)-t), criterion_minus_tolerance=str(delta-t),
                    at_boundary=delta == t, consistency_requires=challenge.EXPECTATIONS[expect], **interval)


def _refutation(conflicts, observed):
    """Find one inclusion-minimal set contradicting every registered account. Never drop evidence."""
    unresolved = [name for name, value in observed.items() if value is None]
    if not conflicts or not all(conflicts.values()):
        return dict(status="open", unresolved=unresolved, check=[], missing_explanation=False)
    # Delete redundant checks in reverse input order. Each retained check is the sole
    # contradiction for at least one hypothesis within this subset, not necessarily globally.
    cover = {case: [] for case in observed}
    sizes = {h: len(rows) for h, rows in conflicts.items()}
    for h, rows in conflicts.items():
        for case in rows:
            cover[case].append(h)
    retained = []
    for case, rules in reversed(list(cover.items())):
        if any(sizes[h] == 1 for h in rules):
            retained.append(case)
        else:
            for h in rules:
                sizes[h] -= 1
    return dict(status="all_registered_predictions_conflict", unresolved=unresolved,
                check=[dict(case=c, essential_for=[h for h in cover[c] if sizes[h] == 1])
                       for c in reversed(retained)], missing_explanation=True,
                interpretation="inclusion_minimal_not_minimum", changes_evidence=False,
                next_check="Re-extract these outcomes, check shared error and measurement units, "
                           "then propose a distinct explanation with a new falsifiable prediction.")


def pressure_test(plan, observations):
    """Condition on the other recorded signals, without calling this a fresh rerun or causal effect."""
    observed = {case: r["signal"]["consistent"] for case, r in observations.items() if "signal" in r}
    disagreement = {name: [c for c, actual in observed.items() if actual is not None and prediction[c] != actual]
                    for name, prediction in plan["predictions"].items()}
    survivors = [name for name, conflicts in disagreement.items() if not conflicts]
    checks = []
    for case in observed:
        item = observations[case]
        reversals = [h for h, conflicts in disagreement.items() if conflicts == [case]]
        checks.append(dict(case=case, signal_index=item["signal_index"], signal=item["signal"],
                           result=item["result"], snapshot=item["snapshot"], **_gap(item["signal"]),
                           compatible_without_this_check=survivors+reversals,
                           compatible_if_reversed=None if observed[case] is None else reversals))
    return dict(observations=checks, conflicts=disagreement, remaining=survivors,
                refutation=_refutation(disagreement, observed),
                revisit_first=[c["case"] for c in checks if c["compatible_if_reversed"]])


def _shared_sources(test, evidence, validation):
    """Condition on omitting one shared source declaration or implementation, not on independence."""
    groups = {}
    unverified = []
    for kind in ("declared_source", "code"):
        buckets = {}
        for row in test["observations"]:
            case = row["case"]
            if kind == "code":
                digest = evidence[case].get("code_sha256")
                key = digest.lower() if isinstance(digest, str) and re.fullmatch("[0-9a-fA-F]{64}", digest) else None
            else:
                # A shared citation is a lead, not proof of a shared cohort. Preserve URL case.
                source = validation.get(case, {}).get("source")
                key = source.strip() if isinstance(source, str) else None
            if not key:
                unverified.append(dict(case=case, kind=kind))
                continue
            buckets.setdefault(key, []).append(case)
        for members in buckets.values():
            if len(members) > 1:
                groups.setdefault(tuple(members), []).append(kind)

    checks = []
    for cases, kinds in groups.items():
        omitted = set(cases)
        restored = [h for h, conflicts in test["conflicts"].items()
                    if conflicts and omitted.issuperset(conflicts)]
        joint = [h for h in restored if len(test["conflicts"][h]) > 1]
        checks.append(dict(cases=list(cases), shared=kinds, newly_compatible=restored,
                           missed_by_single_omission=joint,
                           recheck=["verify_source_records" if kind == "declared_source" else "independent_recalculation"
                                    for kind in kinds]))
    return dict(basis="matching_source_labels_or_code_hashes", independence="UNVERIFIED",
                missing=unverified, groups=checks)


def _decision_boundary(plan, test, linked):
    """Invert the common comparison on recorded cases, never retune an experiment."""
    cases = [plan["lesson"][role] for role in ("origin", "holdout")]
    by_case = {o["case"]: o for o in test["observations"]}
    scope = {s["case"]: s for s in linked}
    if not set(cases) <= (scope.keys() & by_case.keys()):
        return dict(status="untested")
    measurements = []
    values = {}
    for case in cases:
        row = by_case[case]["signal"]
        item = scope[case]
        fields = item["field_meanings"]
        measurements.append((item["scope"], item["estimand"], item["code_sha256"],
                             challenge.comparison_signature(row, fields)))
        observed = _gap(row)
        signed = Decimal(observed["signed_left_minus_right"])
        values[case] = (Decimal(observed["least_favorable_criterion"]) if "interval" in row else
                        signed if row["expect"] == "greater" else signed.copy_negate()
                        if row["expect"] == "less" else signed.copy_abs())
    if measurements[0] != measurements[1]:
        return dict(status="different_measurements")
    # A stability criterion puts a lower bound on tolerance. A superiority criterion
    # puts a strict upper bound on the requested advantage, possibly an empty interval.
    stable = row["expect"] == "stable"
    boundary = (max if stable else min)(values.values())
    return dict(status="post_result_sensitivity", criterion=row["expect"], fixed_margin=row["tolerance"],
                common_range=("margin >= boundary" if stable else
                              "0 <= margin < boundary" if boundary > 0 else "empty"),
                boundary=str(boundary), limiting_cases=[c for c, v in values.items() if v == boundary],
                both_met=all(by_case[c]["signal"]["consistent"] is True for c in cases),
                independent_validation=False, changes_protocol=False)


def _read(study):
    """Use the original gates; no blind data in the planning path and no execution of R here."""
    plan, sha = _plan(study)
    checked = finish.inspect_study(study)
    if checked["status"] != "ready_for_user":
        return dict(status="resolve_evidence", actions=checked["actions"], blockers=checked["blockers"],
                    plan_sha256=sha, novelty="UNVERIFIED", formal_review_effect="none")
    decision = checked["handoff"]["discovery"]
    if not decision or decision["plan_sha256"] != sha:
        raise ValueError("Expected a verified discovery plan")
    report = discovery.drive(study)
    test = pressure_test(plan, report["observations"])
    if (report["plan_sha256"] != sha or test["remaining"] != report["remaining"]
            or any(report[k] != v for k, v in decision.items())
            or finish.inspect_study(study) != checked):
        raise ValueError("Study changed between checks")
    lesson = plan["lesson"]
    evidence = {x["case"]: x for x in checked["handoff"]["cases"]}
    cases = (lesson["origin"], lesson["holdout"])
    measured = {x["case"]: x["signal"]["consistent"] for x in test["observations"]}
    linked = [dict(case=c, scope=evidence[c]["scope"], estimand=evidence[c]["estimand"],
                   code_sha256=evidence[c]["code_sha256"], data_sha256=evidence[c]["data_sha256"],
                   field_meanings={k: v["meaning"] for k, v in evidence[c]["fields"].items()},
                   consistent=measured[c]) for c in cases if c in measured]
    split = {x["consistent"] for x in linked} == {True, False}
    untested = [c for c in cases if c not in measured]
    action = ("review_conflicting_evidence" if test["refutation"]["missing_explanation"] else
              "retain_uncertainty" if report.get("inconclusive") else
              "design_fresh_challenge" if untested else
              "isolate_assumptions" if split and report["separation"]["scripts_locked"] else
              "check_comparability" if split else
              "seek_counterexample" if report["lesson_status"] == "local_candidate" else "limit_claim")
    return dict(status="exploratory_only", study=study.name, question=plan["question"], decision=plan["decision"],
                prior_limit=plan["closest"], plan_sha256=sha, **test, test_scope=linked, outside_test=untested,
                shared_source_checks=_shared_sources(test, evidence, plan.get("validation", {})),
                decision_boundary=_decision_boundary(plan, test, linked),
                next_step=action, lesson=lesson, lesson_status=report["lesson_status"],
                separation=report["separation"], novelty="UNVERIFIED", formal_review_effect="none")


def _signature(report, role):
    name = report["lesson"].get(role)
    matches = [r["signal"] for r in report.get("observations", []) if r.get("case") == name]
    if not name or len(matches) != 1:
        return None
    signal = matches[0]
    if not (challenge._text(signal.get("left")) and challenge._text(signal.get("right"))
            and signal.get("expect") in challenge.EXPECTATIONS and challenge.number(signal.get("tolerance"))
            and signal["tolerance"] >= 0):
        return None
    scope = [row for row in report.get("test_scope", []) if row.get("case") == name]
    if len(scope) != 1:
        return None
    meanings = scope[0].get("field_meanings") or {}
    units = tuple(meanings.get(signal[k]) for k in ("left", "right"))
    if not all(challenge._text(text) for text in units) or not challenge._text(signal.get("meaning")):
        return None
    return challenge.comparison_signature(signal, meanings)


def _tables(study, report):
    # Keep normalized table fingerprints and subject keys in memory, never emit them in a report.
    plan, sha = _plan(study)
    seal = core.json_read(discovery.challenge_path(study, study / "workflow/discovery/seal.json"))
    if sha != report["plan_sha256"] or seal["plan_sha256"] != sha:
        raise ValueError("Changed transfer plan")
    rows = []
    for item in report["test_scope"]:
        name = item["case"]
        bound = seal["inputs"][name]
        row = plan.get("validation", {}).get(name, {})
        path = challenge._path(study, bound["data"]["path"])
        if core.digest(path) != item["data_sha256"]:
            raise ValueError("Changed comparison data")
        fingerprint, ids = transfer_audit.table(path, row.get("id_column"))
        if core.digest(path) != item["data_sha256"]:
            raise ValueError("Comparison data changed during inspection")
        rows.append((row, fingerprint, ids))
    return rows


def _overlap(left, right):
    flags = set()
    for a, table_a, keys_a in left:
        for b, table_b, keys_b in right:
            if table_a == table_b:
                flags.add("same_normalized_table")
            if a.get("cohort") and b.get("cohort") and a["cohort"].strip().casefold() == b["cohort"].strip().casefold():
                flags.add("shared_cohort_label")
            if a.get("source") and a["source"].strip() == b.get("source", "").strip():
                flags.add("shared_source_label")
            if transfer_audit.comparable(a, b) and keys_a & keys_b:
                flags.add("overlapping_keys")
    return sorted(flags)


def _learning(source, target, *, overlap=()):
    """Re-use a question, never transfer an effect, threshold or scientific sign-off."""
    if source["status"] != "exploratory_only":
        return dict(status="blocked_source", source_sha256=source["plan_sha256"], transfer=False,
                    blockers=[{k: r[k] for k in ("case", "reason", "cases") if k in r} for r in source["blockers"]],
                    pending=[{k: row[k] for k in ("case", "action") if k in row} for row in source.get("actions", [])])
    cautions = list(overlap)
    for key in ("method", "trigger", "exclude"):
        rule = source["lesson"].get(key)
        if not challenge._text(rule) or rule != target["lesson"].get(key):
            cautions.append("different_or_missing_" + key)
    for role in ("origin", "holdout"):
        rule = _signature(source, role)
        if rule is None or rule != _signature(target, role):
            cautions.append("different_or_missing_signal_" + role)
    if source["lesson_status"] != "local_candidate":
        cautions.append("source_not_supported_or_incomplete")
    if target["lesson_status"] != "local_candidate":
        cautions.append("target_not_supported_or_incomplete")
    if any(not d["separation"]["scripts_locked"] for d in (source, target)):
        cautions.append("methods_not_locked")
    for field in ("scope", "estimand", "code_sha256"):
        if len({x[field] for d in (source, target) for x in d["test_scope"]}) != 1:
            cautions.append("different_" + field)
    if ({x["data_sha256"] for x in source["test_scope"]} &
            {x["data_sha256"] for x in target["test_scope"]}):
        cautions.append("shared_input")
    return dict(status="warning_only" if cautions else "candidate_for_new_test", cautions=cautions,
                source=source["study"], source_sha256=source["plan_sha256"], transfer=False,
                exclusion=source["lesson"].get("exclude"), source_outcome=source["lesson_status"],
                independence="UNVERIFIED")


def investigate(study, learn_from=None):
    study = Path(study).resolve(strict=True)
    if learn_from is not None:
        other = Path(learn_from).resolve(strict=True)
        if study == other:
            raise ValueError("A study cannot be its own transfer check")
    report = _read(study)
    if learn_from is not None and report["status"] == "exploratory_only":
        source = _read(other)
        flags = []
        if source["status"] == "exploratory_only":
            flags = _overlap(_tables(other, source), _tables(study, report))
        report["learning"] = _learning(source, report, overlap=flags)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog="epistat inquiry")
    parser.add_argument("study")
    parser.add_argument("--design", action="store_true", help="Use proposed predictions only")
    parser.add_argument("--learn-from", metavar="STUDY", help="Check limits before reusing a previous research idea")
    args = parser.parse_args(argv)
    try:
        study = core.study_path(args.study)
        source = core.study_path(args.learn_from) if args.learn_from else None
        out = design(study, source) if args.design else investigate(study, source)
    except finish.INVALID as exc:
        parser.exit(2, str(exc))
    print(json.dumps(out, ensure_ascii=False, allow_nan=False, indent=2))
    return 1 if out["status"] == "resolve_evidence" else 0
