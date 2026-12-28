"""Exact two-group sensitivity to unresolved binary outcomes in a fixed denominator.

Purely algebraic, not an imputation, statistical inference or research approval.
"""
from fractions import Fraction
from math import ceil, floor
import re

from .convergence import _has_evidence


def _group(row):
    if (not isinstance(row, dict) or set(row) != {"name", "total", "events", "other", "unknown"}
            or not isinstance(row["name"], str) or not row["name"].strip()):
        raise ValueError("Each group needs a name, total, events, other and unknown")
    for field in ("total", "events", "other", "unknown"):
        if type(row[field]) is not int or not 0 <= row[field] <= 10**18:
            raise ValueError("Use nonnegative whole counts or fixed integer mass units")
    if row["total"] == 0 or row["events"] + row["other"] + row["unknown"] != row["total"]:
        raise ValueError("Reconcile the nonzero denominator first")
    return row


def _rate(row, added):
    return Fraction(row["events"] + added, row["total"])


def _boundary(row, other, threshold, left):
    """If just this group's missing outcomes were classified, could that settle the decision?"""
    low, high = _rate(other, 0), _rate(other, other["unknown"])
    n, y, u = row["total"], row["events"], row["unknown"]
    # For L-R > t, seek strict evidence for 'above', and inclusive evidence for 'at most'.
    if left:
        upper = (high + threshold)*n - y
        lower = (low + threshold)*n - y
        above = floor(upper) + 1
        at_most = floor(lower)
        return dict(group=row["name"], unknown_mass=u,
                    above_if_at_least=above if 0 <= above <= u else None,
                    at_most_if_at_most=at_most if 0 <= at_most <= u else None)
    upper = (high - threshold)*n - y
    lower = (low - threshold)*n - y
    above = ceil(lower) - 1
    at_most = ceil(upper)
    return dict(group=row["name"], unknown_mass=u,
                above_if_at_most=above if 0 <= above <= u else None,
                at_most_if_at_least=at_most if 0 <= at_most <= u else None)


def probe(spec):
    """Bounds condition on observed group totals and freely varying unresolved outcomes."""
    keys = {"left", "right", "unit", "source", "outcome", "threshold", "threshold_basis", "disjoint"}
    if (not isinstance(spec, dict) or set(spec) != keys or spec["disjoint"] is not True
            or spec["unit"] not in ("counts", "published_mass")
            or not all(_has_evidence(spec[k]) for k in ("source", "outcome", "threshold_basis"))):
        raise ValueError("Specify source, common outcome, threshold basis, units and disjoint groups")
    a, b = _group(spec["left"]), _group(spec["right"])
    if a["name"].strip().casefold() == b["name"].strip().casefold():
        raise ValueError("Require distinct groups")
    if not isinstance(spec["threshold"], str) or not re.fullmatch(r"-?(0|1)(?:[.]\d{1,12})?", spec["threshold"]):
        raise ValueError("Threshold must be a decimal proportion string")
    threshold = Fraction(spec["threshold"])
    if abs(threshold) > 1:
        raise ValueError("Threshold outside [-1,1]")
    lo = _rate(a, 0) - _rate(b, b["unknown"])
    hi = _rate(a, a["unknown"]) - _rate(b, 0)
    verdict = "above" if lo > threshold else "at_most" if hi <= threshold else "unresolved"
    checks = []
    if verdict == "unresolved":
        checks = [_boundary(a, b, threshold, True), _boundary(b, a, threshold, False)]
    return dict(input=spec, contrast="left minus right", rule="strictly greater than threshold",
                minimum=dict(exact=str(lo), percentage_points=float(100*lo), left_added=0, right_added=b["unknown"]),
                maximum=dict(exact=str(hi), percentage_points=float(100*hi), left_added=a["unknown"], right_added=0),
                decision=verdict, single_group_checks=checks,
                scope="fixed masses and unknown item outcomes only; scenarios are not observed",
                sampling_uncertainty="not assessed", scientific_approval="none")
