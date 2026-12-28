"""Replay simple arithmetic on bound study-local CSVs. Never run a supplied program."""
from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json
import re

from . import core, convergence


def _number(value):
    if type(value) not in (int, str, Decimal) or not re.fullmatch(
            r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?", str(value), re.ASCII):
        raise ValueError("Non-numeric input")
    parsed = Decimal(value)
    if len(parsed.as_tuple().digits) > 512 or abs(parsed.adjusted()) > 512:
        raise ValueError("Outside the arithmetic replay range")
    return Fraction(parsed)


def _replay(paths, sandbox):
    spec = core.json_read(paths["recalculation"])
    raw = paths["result"].read_text(encoding="utf-8-sig")
    core.strict_json(raw)  # reject duplicate keys and nonfinite numbers before exact parsing
    result = json.loads(raw, parse_float=Decimal)
    if sandbox:
        result = result["output"]
    if not spec or not isinstance(spec, dict) or not isinstance(result, dict) or spec.keys() != result.keys():
        raise ValueError("Every output requires an independent arithmetic rule")
    with paths["data"].open(encoding="utf-8-sig", newline="") as f:
        rows = csv.reader(f, strict=True)
        header = next(rows, [])
        if not header or any(not k.strip() for k in header) or len(header) != len(set(header)):
            raise ValueError("Ambiguous columns")
        columns = set()
        for rule in spec.values():
            if not isinstance(rule, dict) or set(rule) != {"column", "op"} or rule["column"] not in header:
                raise ValueError("Invalid rule")
            if rule["op"] not in ("sum", "count", "mean"):
                raise ValueError("Unknown operation")
            columns.add(rule["column"])
        indices = {name: header.index(name) for name in columns}
        totals = dict.fromkeys(columns, Fraction(0))
        n = 0
        for row in rows:
            if len(row) != len(header):
                raise ValueError("Ragged CSV")
            n += 1
            for name, index in indices.items():
                totals[name] += _number(row[index])
    if not n:
        raise ValueError("Empty CSV")
    for key, rule in spec.items():
        total = totals[rule["column"]]
        calculated = {"sum": total, "count": n, "mean": total / n}[rule["op"]]
        if type(result[key]) not in (int, Decimal) or _number(result[key]) != calculated:
            return None
    return len(result)


def check(study, state):
    """Return no subject data, result values or free-form exception messages."""
    files = state["files"]
    if "recalculation" not in files:
        return "recalculation_required", None
    try:
        keys = ("data", "result", "recalculation")
        paths = {k: convergence._file(study, files[k]["path"]) for k in keys}
        if len(set(paths.values())) != len(paths) or any(core.digest(paths[k]) != files[k]["sha256"] for k in keys):
            return "recalculation_invalid", None
        count = _replay(paths, bool(state.get("execution")))
    except (KeyError, OSError, ValueError, TypeError, InvalidOperation, csv.Error):
        return "recalculation_invalid", None
    if not count:
        return "recalculation_mismatch", None
    return None, dict(method="exact_csv_arithmetic", matched_fields=count,
                      specification_sha256=files["recalculation"]["sha256"],
                      scope="arithmetic_only", scientific_approval="UNVERIFIED")


def _numeric_output(study, state):
    path = convergence._file(study, state["files"]["result"]["path"])
    raw = path.read_text(encoding="utf-8-sig")
    core.strict_json(raw)
    receipt = json.loads(raw, parse_float=Decimal)
    obj = receipt["output"]
    if not isinstance(obj, dict) or not obj or any(type(v) not in (int, Decimal) for v in obj.values()):
        raise ValueError("Paired checks require flat numeric outputs")
    return receipt["code_sha256"], {k: _number(v) for k, v in obj.items()}


def compare_native(study, pending, cases, blockers):
    """Compare reciprocal bindings only after both native ledgers and reviews were verified."""
    for name, (state, item) in pending.items():
        files = state["files"]
        partner = [(other, row) for other, (row, _) in pending.items()
                   if other != name and row["files"]["code"] == files["reference_code"]
                   and row["files"]["reference_code"] == files["code"]
                   and row.get("family") == state.get("family")
                   and all(row["files"][k] == files[k] for k in ("protocol", "data"))]
        if (len(partner) != 1 or not state.get("execution") or not partner[0][1].get("execution")
                or files["code"]["sha256"] == files["reference_code"]["sha256"]
                or any("recalculation" in row["files"] for row in (state, partner[0][1]))):
            blockers.append(dict(case=name, reason="recalculation_pair_required"))
            continue
        other, control = partner[0]
        try:
            main_hash, primary = _numeric_output(study, state)
            reference_hash, reference = _numeric_output(study, control)
        except (KeyError, OSError, ValueError, TypeError, InvalidOperation):
            blockers.append(dict(case=name, reason="recalculation_invalid"))
            continue
        if main_hash == reference_hash:
            blockers.append(dict(case=name, reason="recalculation_identical_program"))
            continue
        if primary != reference:
            blockers.append(dict(case=name, reason="recalculation_mismatch"))
            continue
        item["recalculation"] = dict(method="paired_native_r", reference_case=other,
                                     reference_snapshot=control["snapshot"], matched_fields=len(primary),
                                     scope="exact_output_agreement", independent_methods="UNVERIFIED")
        cases.append(item)
