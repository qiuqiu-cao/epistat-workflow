"""Freeze a public reproduction problem and test claims against predeclared alternatives."""
from __future__ import annotations

import argparse
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import re
import sys
import unicodedata

from . import core, source_chain, tasks


def number(x):
    return type(x) in (int, float) and -sys.float_info.max <= x <= sys.float_info.max


EXPECTATIONS = {"stable": "gap <= tolerance", "different": "gap > tolerance",
                "greater": "left - right > tolerance", "less": "right - left > tolerance"}


def meets(x, y, tolerance, expect):
    """Use the serialized decimals. Directional margins are strict, including at zero."""
    if not all(number(v) for v in (x, y, tolerance)) or tolerance < 0 or expect not in EXPECTATIONS:
        raise ValueError("Invalid comparison or margin")
    a, b, margin = (Fraction(Decimal(str(v))) for v in (x, y, tolerance))
    return _compare_exact(a, b, margin, expect)


def _compare_exact(a, b, margin, expect):
    if expect in ("greater", "less"):
        return (a - b if expect == "greater" else b - a) > margin
    return (abs(a - b) <= margin) == (expect == "stable")


def _stable(x, y, tolerance):
    return meets(x, y, tolerance, "stable")


def criterion_range(low, high, expect):
    if expect in ("stable", "different"):
        return (0 if low <= 0 <= high else min(abs(low), abs(high))), max(abs(low), abs(high))
    return (-high, -low) if expect == "less" else (low, high)


def interval_verdict(low, high, tolerance, expect):
    """All, none or some of a closed contrast interval satisfy the registered rule."""
    if (not all(number(v) for v in (low, high, tolerance))
            or tolerance < 0 or expect not in EXPECTATIONS):
        raise ValueError("Invalid contrast interval or criterion")
    # Absolute distance has an interior minimum when the interval straddles zero.
    a, b, margin = (Fraction(Decimal(str(v))) for v in (low, high, tolerance))
    if a > b:
        raise ValueError("Invalid contrast interval or criterion")
    lo, hi = criterion_range(a, b, expect)
    left, right = (bound <= margin if expect == "stable" else bound > margin for bound in (lo, hi))
    return left if left == right else None


_SCALES = {
    100: r"%|\bpercent(?:age)?\b|百分比|百分率|每(?:一)?百(?!万)",
    1000: r"‰|\bper[\s-]+(?:mille|thousand)\b|千分比|千分率|每(?:一)?千(?!万)",
    10000: r"‱|\bper ten thousand\b|万分比|万分率|每(?:一)?万",
    100000: r"\bper hundred thousand\b|每十万",
}
# Capture the entire numeric expression first. A partial match can turn
# "100 000" into "100" and reverse the direction of a comparison.
_PER = re.compile(r"(?:每|\bper[ -]*)\s*(\d+(?:(?:\s*[.,]\s*|\s+)\d+)*(?:e[+-]?\d+|[km]\b)?)")
_TIME = re.compile(r"(person|patient|人|\d+(?:\.\d+)?)[\s-]*(years?|months?|weeks?|days?|hours?|年|个月|月|周|天|日|小时)")
_CHANGE = re.compile(r"相对变化|变动率|增长率|变化率|降幅|增幅|relative (?:change|increase|decrease|reduction)|"
                     r"(?:%|percent(?:age)?) (?:change|increase|decrease|reduction)")


def _unit_text(label):
    label = unicodedata.normalize("NFKC", label).casefold()
    label = re.sub(r"每\s*(\d+)\s*万", lambda m: "每" + str(int(m[1]) * 10000), label)
    return re.sub(r"\d+(?:\.\d+)?\s*%\s*(?:ci\b|confidence|置信)", "", label)


def _scale(label):
    label = _unit_text(label)
    if re.search(r"百分点|\bpercent(?:age)?[- ]points?\b", label):
        return "points"
    scales = {s for s, pattern in _SCALES.items() if re.search(pattern, label)}
    for scale in _PER.findall(label):
        if not re.fullmatch(r"[1-9]\d*|[1-9]\d{0,2}(?:[ ,]\d{3})+", scale):
            raise ValueError("Unclear denominator grouping or scale")
        value = int(scale.replace(",", "").replace(" ", ""))
        if value not in _SCALES:
            raise ValueError("Normalize the reported denominator in the protocol")
        scales.add(value)
    if len(scales) > 1:
        raise ValueError("Ambiguous scales. Normalize units in the protocol.")
    return next(iter(scales), None)


def _dimensions(term):
    # Normalize spelling, not time bases. A percentage change and an absolute risk differ.
    label = _unit_text(term)
    units = {"年": "year", "月": "month", "个月": "month", "周": "week", "日": "day", "天": "day", "小时": "hour"}
    time = [("person" if amount in ("person", "patient", "人") else amount,
             units.get(unit, unit.rstrip("s"))) for amount, unit in _TIME.findall(label)]
    return bool(_CHANGE.search(label)), time


def _conversion(row, fields):
    terms = [fields.get(row[side], "") for side in ("left", "right")]
    left, right = map(_scale, terms)
    if left is not None and right is not None:
        if _dimensions(terms[0]) != _dimensions(terms[1]):
            raise ValueError("Clarify the estimand, observation window and denominator before comparing")
        if "interval" in row:
            for bound in ("lower", "upper"):
                unit = _scale(fields[row["interval"][bound]])
                if unit is not None and unit != left and not (left == 100 and unit == "points"):
                    raise ValueError("Contrast interval and estimates have incompatible units")
    if left == right:
        return Fraction(1)
    if not isinstance(left, int) or not isinstance(right, int):
        raise ValueError("Incompatible or missing units. Specify comparable units on both sides.")
    if "interval" in row:
        # A contrast is defined on a common scale, never by subtracting unlike raw units.
        raise ValueError("Normalize estimates before constructing the contrast interval.")
    return Fraction(left, right)


def observed_pair(row):
    """Compare in left units. Keep raw values and exact conversion separate for audit."""
    factor = Fraction(row.get("right_to_left_scale", "1"))
    x, y = (Fraction(Decimal(str(row[k]))) for k in ("observed_left", "observed_right"))
    return x, y * factor


def comparison_signature(row, fields):
    """Include interval construction and meaning, never the observed values."""
    spec = row.get("interval")
    keys = [row["left"], row["right"]]
    if spec:
        keys.extend((spec["lower"], spec["upper"]))
    return (row["expect"], row["tolerance"], row["meaning"], spec,
            tuple((key, fields.get(key)) for key in keys))


def contradictions(report):
    """Preserve which frozen comparisons failed and on which side of the reference."""
    failed = set()
    for group in ("targets", "tests", "probe"):
        for i, row in enumerate(report.get(group, [])):
            if row["consistent"] is False:
                if group == "targets":
                    x, y = row["actual"], row["value"]
                else:
                    x, y = observed_pair(row)
                failed.add((group, i, (x > y) - (x < y)))
    return failed


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def validate(plan):
    if not isinstance(plan, dict) or plan.get("scope") not in ("public", "synthetic"):
        raise ValueError("Only public or synthetic tasks")
    for key in ("question", "estimand", "dictionary", "baseline", "claim", "alternative",
                "decision", "gap", "if_refuted", "family"):
        if not _text(plan.get(key)):
            raise ValueError(f"Missing scientific specification: {key}")
    if plan["family"] not in ("general", "survey_subpopulation", "matched_case_control",
                              "survival_cohort", "interrupted_time_series"):
        raise ValueError("Unknown design family")
    fields = plan.get("fields")
    if not isinstance(fields, dict) or not fields or not all(
            re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", k) and _text(v) for k, v in fields.items()):
        raise ValueError("Declare numeric output fields, meanings and units")
    targets = plan.get("targets", [])
    tests = plan.get("tests", [])
    if not isinstance(targets, list) or not isinstance(tests, list) or not (targets or tests):
        raise ValueError("Specify a reproduction target or a falsifiable comparison")
    seen = set()
    for row in targets:
        if (not isinstance(row, dict) or not _text(row.get("source")) or not _text(row.get("location"))
                or not _text(row.get("field")) or row["field"] not in fields or not number(row.get("value"))):
            raise ValueError("Each target needs a field, numeric value, source and location")
        key = row["field"], row["source"], row["location"]
        if key in seen:
            raise ValueError("Duplicate target")
        if "interval" in row:
            raise ValueError("Targets are reproduction checks. Register an interval on a main comparison.")
        seen.add(key)
    probe = plan.get("probe")
    if probe is not None:
        if (not isinstance(probe, dict) or probe.get("when") not in ("discrepancy", "always")
                or not _text(probe.get("method")) or not isinstance(probe.get("tests"), list)
                or not probe["tests"]):
            raise ValueError("Declare a diagnostic method, trigger and observable tests")
    for diagnostic, group in ((False, tests), (True, probe["tests"] if probe else [])):
        for row in group:
            if (not isinstance(row, dict) or not _text(row.get("left")) or row["left"] not in fields
                    or not _text(row.get("right")) or not _text(row.get("meaning"))
                    or not _text(row.get("expect")) or row["expect"] not in EXPECTATIONS
                    or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", row["right"])
                    or (not diagnostic and (row["right"] not in fields or row["right"] == row["left"]))):
                raise ValueError("Invalid paired comparison")
            _conversion(row, fields)
            if "interval" in row:
                spec = row["interval"]
                if (diagnostic or not isinstance(spec, dict) or set(spec) != {"lower", "upper", "basis"}
                        or not _text(spec["basis"]) or any(not _text(spec[k]) or spec[k] not in fields
                                                        for k in ("lower", "upper"))
                        or len({spec["lower"], spec["upper"], row["left"], row["right"]}) != 4):
                    raise ValueError("Specify distinct bounds and a basis for the main left-minus-right interval")
    for row in [*targets, *tests, *(probe["tests"] if probe else [])]:
        if not number(row.get("tolerance")) or row["tolerance"] < 0:
            raise ValueError("Prespecify a nonnegative absolute tolerance in the same units")


def _folder(study, case):
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", case):
        raise ValueError("Invalid case")
    d = study / "workflow" / "challenges" / case
    if d.resolve() != d:
        raise ValueError("Unexpected challenge directory link")
    return d


def _path(study, name):
    path = (study / name).resolve(strict=True)
    if (not path.is_relative_to(study) or path.is_relative_to(study / "workflow/dry")
            or not path.is_file() or not path.stat().st_size):
        raise ValueError("Use a nonempty study-local file")
    return path


def _pack(study, plan_name, data_name):
    source, data = _path(study, plan_name), _path(study, data_name)
    if data.suffix.lower() != ".csv" or source == data:
        raise ValueError("Use a separate analysis CSV")
    plan = core.json_read(source)
    validate(plan)
    public = {k: plan[k] for k in ("question", "estimand", "dictionary", "baseline", "fields")}
    bindings = {"protocol": source.relative_to(study).as_posix(), "data": data.relative_to(study).as_posix()}
    sealed = {"bindings": bindings, "plan_sha256": core.digest(source), "data_sha256": core.digest(data)}
    return plan, public, sealed


def prepare(study, case, plan_name, data_name):
    study = Path(study).resolve(strict=True)
    d = _folder(study, case)
    plan, public, sealed = _pack(study, plan_name, data_name)
    if source_chain.manifest(study, case).exists():
        sealed["source_chain_sha256"] = source_chain.verify(study, case, sealed["bindings"]["data"])["sha256"]
    ledger = study / "workflow/dry" / case
    if ledger.resolve() != ledger or (ledger / ".lock").resolve() != ledger / ".lock":
        raise ValueError("Unexpected ledger link")
    with tasks.exclusive_file_lock(ledger / ".lock", busy_message="Case already active"):
        if (ledger / "current.json").exists():
            raise ValueError("Cannot retrospectively register a test")
        d.mkdir(parents=True, exist_ok=False)
        core.json_write(d / "blind.json", public)
        core.json_write(d / "seal.json", dict(sealed, case=case, study=study.name, created=core.now(),
                                              blind_sha256=core.digest(d / "blind.json")))
    return {"case": case, "action": "blind_reproduction", "question_file": str(d / "blind.json"),
            "data": sealed["bindings"]["data"], "family": plan["family"],
            "required_scripts": ["code", "probe"] if plan.get("probe") else ["code"],
            "scientific_approval": "UNVERIFIED"}


def bind(study, case, inputs, state, supplied, family):
    d = _folder(study, case)
    if not d.exists() and "challenge_seal" not in state:
        if "data" in inputs:
            source_chain.verify(study, case, inputs["data"])
        return None
    seal_file = _path(study, d / "seal.json")
    digest = core.digest(seal_file)
    if digest != state.get("challenge_seal", digest) or ("files" in state and "challenge_seal" not in state):
        raise ValueError("Changed or retrospective challenge")
    seal = core.json_read(seal_file)
    plan, public, expected = _pack(study, seal["bindings"]["protocol"], seal["bindings"]["data"])
    source_chain.verify(study, case, expected["bindings"]["data"], sealed=seal.get("source_chain_sha256"))
    blind = _path(study, d / "blind.json")
    if (seal["study"] != study.name or seal["case"] != case or core.digest(blind) != seal["blind_sha256"]
            or public != core.json_read(blind) or any(seal[k] != v for k, v in expected.items())):
        raise ValueError("Frozen challenge or inputs changed")
    if set(supplied) & {"protocol", "data", "result", "diagnostic", "seal", "question"}:
        raise ValueError("Do not replace frozen bindings or computed results")
    if family != plan["family"] or "code" not in inputs or bool(plan.get("probe")) != ("probe" in inputs):
        raise ValueError("Bind the reviewed R scripts and use the registered --run-r family")
    for attempt in [*state["history"], state]:
        for interrupted in attempt.get("interrupted_runs", []):
            if interrupted["sha256"] and core.digest(_path(study, interrupted["path"])) != interrupted["sha256"]:
                raise ValueError("Changed interrupted run")
        for key in ("result", "diagnostic"):
            artifact = attempt.get("files", {}).get(key)
            if artifact and core.digest(_path(study, artifact["path"])) != artifact["sha256"]:
                raise ValueError("Changed challenge evidence: " + key)
    if "blind_answer" in inputs:
        path = _path(study, inputs["blind_answer"])
        sha = core.digest(path)
        if sha != state.get("answer_sha256", sha):
            raise ValueError("Cannot replace a blind response")
        answer = core.json_read(path)
        if (not isinstance(answer, dict) or answer.get("question_sha256") != seal["blind_sha256"]
                or answer.get("data_sha256") != seal["data_sha256"] or not _text(answer.get("reviewer"))
                or answer["reviewer"].strip().casefold() == state["author"].strip().casefold()
                or not _text(answer.get("context")) or not isinstance(answer.get("values"), dict)):
            raise ValueError("Require a distinct respondent, context, input hashes and numeric answer mapping")
        state.setdefault("answer_timing", "late_binding" if "files" in state or state["history"] else "before_first_run")
        state["answer_sha256"] = sha
    inputs.update(seal["bindings"], seal=seal_file.relative_to(study).as_posix(),
                  question=blind.relative_to(study).as_posix())
    state["challenge_seal"] = digest
    return plan


def blind_agreement(study, inputs, state, plan, output):
    """Exact agreement with an independent submission, not a measure of correctness."""
    path = _path(study, inputs["blind_answer"])
    values = core.json_read(path)["values"]
    if core.digest(path) != state["answer_sha256"]:
        raise ValueError("Blind answer changed during the run")
    differences = [k for k in plan["fields"] if not number(values.get(k))
                   or not number(output.get(k)) or values[k] != output[k]]
    total = len(plan["fields"])
    return {"binding": state["answer_timing"], "agreement": total - len(differences),
            "denominator": total, "different_or_missing": differences, "isolation": "UNVERIFIED"}


def _compare(rows, left, right, fields=None):
    outcomes = []
    for row in rows:
        x, y = left[row["left"]], right[row["right"]]
        factor = _conversion(row, fields) if fields is not None else Fraction(1)
        if "right_to_left_scale" in row:
            raise ValueError("Conversion is derived from declared fields")
        result = dict(row, observed_left=x, observed_right=y)
        if factor != 1:
            result["right_to_left_scale"] = str(factor)
            matched = _compare_exact(*observed_pair(result), Fraction(str(row["tolerance"])), row["expect"])
        else:
            matched = meets(x, y, row["tolerance"], row["expect"])
        result["consistent"] = matched
        if "interval" in row:
            spec = row["interval"]
            low, high = left[spec["lower"]], left[spec["upper"]]
            a, b, lo, hi = (Fraction(Decimal(str(v))) for v in (x, y, low, high))
            if not lo <= a-b <= hi:
                result.update(consistent=None, invalid_interval=True)
            else:
                result.update(consistent=interval_verdict(low, high, row["tolerance"], row["expect"]))
            result.update(observed_lower=low, observed_upper=high, point_consistent=matched)
        outcomes.append(result)
    return outcomes


def public_row(kind, row):
    """Expose only defined comparisons. Never propagate unrelated protocol fields."""
    if kind == "targets":
        keys = ("field", "value", "tolerance", "source", "location", "actual", "consistent")
    elif kind in ("tests", "probe"):
        keys = ("left", "right", "expect", "tolerance", "meaning", "observed_left", "observed_right", "consistent")
        if "interval" in row:
            keys += ("interval", "observed_lower", "observed_upper", "point_consistent")
    else:
        raise ValueError("Unknown comparison type")
    if kind in ("tests", "probe") and "right_to_left_scale" in row:
        keys += ("right_to_left_scale",)
    return {key: row[key] for key in keys}


def assess(plan, output, diagnostic=None):
    """Account for every frozen field. A discrepancy is evidence, never a reroll request."""
    report = {"novelty": "UNVERIFIED", "approval": "none", "denominator": len(plan["fields"]),
              "target_count": len(plan.get("targets", [])), "claim": plan["claim"], "decision": plan["decision"],
              "missing": [k for k in plan["fields"] if not number(output.get(k))],
              "targets": [], "tests": [], "probe": [], "route": "repair_output"}
    if report["missing"]:
        return report
    for row in plan.get("targets", []):
        actual = output[row["field"]]
        report["targets"].append(dict(row, actual=actual, consistent=_stable(actual, row["value"], row["tolerance"])))
    report["matched_targets"] = sum(t["consistent"] for t in report["targets"])
    report["tests"] = _compare(plan.get("tests", []), output, output, plan["fields"])
    invalid = [i for i, row in enumerate(report["tests"]) if row.get("invalid_interval")]
    if invalid:
        report["invalid_intervals"] = invalid
        return report
    undecided = [i for i, row in enumerate(report["tests"]) if row["consistent"] is None]
    if undecided:
        report["inconclusive"] = undecided
    discrepancy = any(t["consistent"] is False for t in report["targets"] + report["tests"])
    probe = plan.get("probe")
    if probe and (probe["when"] == "always" or discrepancy):
        if diagnostic is None:
            report["route"] = "run_probe"
            return report
        report["missing"] = sorted({t["right"] for t in probe["tests"] if not number(diagnostic.get(t["right"]))})
        if report["missing"]:
            return report
        report["probe"] = _compare(probe["tests"], output, diagnostic, plan["fields"])
    contradicted = any(t["consistent"] is False for t in report["tests"] + report["probe"])
    report["route"] = ("narrow_claim" if contradicted else "audit_reference" if discrepancy
                       else "inconclusive" if undecided else "challenge_transfer")
    report["next_experiment"] = plan["if_refuted"] if contradicted else plan["alternative"] if discrepancy else plan["gap"]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog="epistat challenge")
    parser.add_argument("study")
    parser.add_argument("--case", required=True)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--data", required=True)
    args = parser.parse_args(argv)
    try:
        info = prepare(core.study_path(args.study), args.case, args.plan, args.data)
    except (ValueError, TypeError, KeyError, OSError, tasks.TaskConflict) as exc:
        parser.exit(2, str(exc))
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0
