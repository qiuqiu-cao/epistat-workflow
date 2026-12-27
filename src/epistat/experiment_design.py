"""Use **only** registered binary predictions to plan discriminating experiments."""
from __future__ import annotations

from fractions import Fraction
from functools import lru_cache


def can_search(plan):
    return len(plan["candidates"]) <= 10 and len(plan["predictions"]) <= 64


def indistinguishable(plan, remaining):
    groups = {}
    for name in remaining:
        key = tuple(plan["predictions"][name][c] for c in plan["candidates"])
        groups.setdefault(key, []).append(name)
    return [group for group in groups.values() if len(group) > 1]


def branches(plan, remaining, case):
    return {outcome: [h for h in remaining if plan["predictions"][h][case] is value]
            for outcome, value in (("consistent", True), ("inconsistent", False))}


def _choices(p, remaining, done, available, *, prerequisites=False):
    origin, holdout = p["lesson"]["origin"], p["lesson"]["holdout"]
    locked = "validation" in p and origin not in done
    for name, option in p["candidates"].items():
        cost = option["cost"]
        if name in done or cost > available or (locked and name == holdout):
            continue
        yes = sum(p["predictions"][h][name] for h in remaining)
        no = len(remaining) - yes
        if not (yes and no):
            # A consensus origin may be the sole legal way to unlock an informative holdout.
            if not (prerequisites and locked and name == origin and holdout not in done
                    and cost + p["candidates"][holdout]["cost"] <= available
                    and all(branches(p, remaining, holdout).values())):
                continue
        yield dict(case=name, cost=cost, guaranteed_exclusions=min(yes, no), pairs=yes*no)


def _tie(row):
    return (-row["guaranteed_exclusions"], -Fraction(row["pairs"], row["cost"]), row["cost"], row["case"])


def _search(p, remaining, done, available, *, minimum_cost=False):
    """Solve a finite decision tree. Identical states share scores, never observations."""
    if not can_search(p):
        raise ValueError("Minimax requires at most 10 candidates and 64 hypotheses")

    @lru_cache(maxsize=None)
    def visit(pool, used, funds):
        if len(pool) <= 1:
            return 0 if minimum_cost else len(pool)
        rows = score(pool, used, funds)
        if minimum_cost:
            return min((row["required"] for row in rows), default=float("inf"))
        if not rows:
            return len(pool)
        if p.get("selection") == "minimax":
            return min(r["worst_remaining"] for r in rows)
        return min(rows, key=_tie)["worst_remaining"]

    def score(pool, used, funds):
        rows = list(_choices(p, pool, used, funds, prerequisites=minimum_cost or p.get("selection") == "minimax"))
        for row in rows:
            name, cost = row["case"], row["cost"]
            worst = max(visit(tuple(group), used | {name}, funds - cost)
                        for group in branches(p, pool, name).values() if group)
            if minimum_cost:
                row["required"] = worst + cost
            else:
                row["worst_remaining"] = worst
        return rows

    args = (tuple(remaining), frozenset(done), available)
    if minimum_cost:
        return visit(*args)
    return sorted(score(*args), key=lambda row: (row["worst_remaining"], _tie(row)))


def rank(p, remaining, done, available):
    """Keep the single-step order for legacy plans. Never silently change a sealed policy."""
    if p.get("selection") == "minimax":
        return _search(p, remaining, done, available)
    return sorted(_choices(p, remaining, done, available), key=_tie)


def preview(p):
    """Conditional on a valid replication, working controls and the specified explanations."""
    pool = list(p["predictions"])
    available = p["budget"] - 1
    ranking = rank(p, pool, (), available)
    first = ranking[0]["case"] if ranking else None
    groups = indistinguishable(p, pool)
    out = dict(selection=p.get("selection", "greedy"), replication=p["replication"], budget=p["budget"],
               indistinguishable=groups, after_replication=first, ranking=ranking,
               predictions_by_outcome=branches(p, pool, first) if first else {},
               search="exact" if can_search(p) else "size_limit")
    if can_search(p):
        # Distinct full prediction vectors can always be split with the whole budget.
        total = sum(c["cost"] for c in p["candidates"].values())
        required = None if groups else 1 + _search(p, pool, (), total, minimum_cost=True)
        if not ranking:
            worst = len(pool)
        elif p.get("selection") == "minimax":
            worst = ranking[0]["worst_remaining"]
        else:
            scores = _search(p, pool, (), available)
            worst = next(row["worst_remaining"] for row in scores if row["case"] == first)
        out.update(minimum_total_budget=required, worst_remaining=worst)
    if groups:
        out["action"] = "seek_new_discriminator"
    elif not can_search(p):
        out["action"] = "inspect_large_plan"
    elif out["minimum_total_budget"] > p["budget"]:
        out["action"] = "budget_limit"
    elif out["worst_remaining"] > 1:
        out["action"] = "revisit_selection"
    else:
        out["action"] = "check_protocol_and_sources"
    return out


def stress_design(plan):
    """Fixed test panels only. One lost observation/group erases its signals, not its prerequisites."""
    if not can_search(plan):
        return dict(status="size_limit", exact=False)
    cases = sorted(plan["candidates"])
    predictions = plan["predictions"]
    bit = {c: 1 << i for i, c in enumerate(cases)}
    signatures = {h: sum(bit[c] for c in cases if columns[c]) for h, columns in predictions.items()}
    occupied = set(signatures.values())
    masks = range(1 << len(cases))
    missing = next((m for m in masks if m not in occupied), None)
    coverage = dict(predicted_patterns=len(occupied), possible_patterns=len(masks),
                    covers_every_outcome=missing is None,
                    unpredicted_example=None if missing is None else {c: bool(bit[c] & missing) for c in cases})
    # At most 1024 masks; labels that make identical predictions stay indistinguishable.
    separates = [len({s & mask for s in occupied}) == len(predictions) for mask in masks]
    origin = bit[plan["lesson"]["origin"]]
    holdout = bit[plan["lesson"]["holdout"]]
    panels = sorted((1 + sum(plan["candidates"][c]["cost"] for c in cases if mask & bit[c]), mask)
                    for mask in masks if separates[mask] and (
                        "validation" not in plan or not mask & holdout or mask & origin))
    validation = plan.get("validation")
    validation = validation if isinstance(validation, dict) else {}

    def inspect(kind):
        buckets = {}
        if kind == "case":
            buckets = bit
        elif kind:
            for case in cases:
                row = validation.get(case)
                label = row.get(kind) if isinstance(row, dict) else None
                if not isinstance(label, str) or not label.strip():
                    return dict(status="undeclared")
                label = label.strip()
                if kind == "code":
                    label = label.replace("\\", "/").casefold()
                buckets[label] = buckets.get(label, 0) | bit[case]
        for cost, mask in panels:
            if all(separates[mask & ~group] for group in buckets.values()):
                return dict(status="fits" if cost <= plan["budget"] else "over_budget",
                            minimum_total_cost=cost, panel=[c for c in cases if mask & bit[c]])
        # A concrete witness helps the model choose a different measurement or an independent route.
        for group in list(buckets.values()) or [0]:
            seen = {}
            for name, signature in signatures.items():
                key = signature & ~group
                if key in seen:
                    return dict(status="impossible", pair=[seen[key], name],
                                omitted=[c for c in cases if group & bit[c]],
                                discriminate_with=[c for c in cases if (signatures[seen[key]] ^ signature) & bit[c]])
                seen[key] = name
        raise AssertionError("A nonseparating full panel must have an indistinguishable pair")

    return dict(status="conditional_on_valid_replication_and_controls", exact=True, coverage=coverage,
                fixed_panel=inspect(None), lose_one_case=inspect("case"),
                lose_one_declared_source=inspect("source"), lose_one_declared_script=inspect("code"),
                independence="UNVERIFIED")
