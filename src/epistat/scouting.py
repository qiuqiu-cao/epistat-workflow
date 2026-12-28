"""Read-only design triage. Declared codebook coverage never establishes access or validity."""
from __future__ import annotations

from itertools import combinations, islice

from . import experiment_design, transfer_audit


def _texts(values, field):
    if not isinstance(values, list) or not all(isinstance(x, str) and x.strip() == x and x for x in values):
        raise ValueError(f"Expected a list of nonempty names in {field}")
    if len(set(values)) != len(values):
        raise ValueError(f"Repeated name in {field}")
    return set(values)


def _has(row, field):
    return isinstance(row.get(field), str) and bool(row[field].strip())


def _specified(row, key):
    if not _has(row, key):
        return False
    label = transfer_audit._label(row, key)
    return any(c.isalnum() for c in label) and label not in {
        "unknown", "unverified", "none", "n/a", "na", "null", "tbd", "pending", "not checked",
        "待核", "未知", "未核实", "待定", "待补", "无"
    }


def _resource(row, prior):
    if not isinstance(row, dict) or not _has(row, "name"):
        raise ValueError("Provide a named resource")
    gaps = [x for x in ("license", "version", "coverage", "source") if not _specified(row, x)]
    if row.get("permitted") is not True:
        gaps.append("permission")
    if prior:
        if not _specified(row, "sample_id") or transfer_audit._label(row, "sample_id") in prior:
            gaps.append("distinct_sample")
        if row.get("outcomes_seen") is not False:
            gaps.append("unseen_outcomes")
        if row.get("overlap_excluded") is not True or not _specified(row, "independence_basis"):
            gaps.append("overlap_audit")
    return row["name"], _texts(row.get("fields", []), "fields"), gaps


def _evidence(anchors):
    if not isinstance(anchors, list) or any(not isinstance(a, dict) or not all(
            _has(a, k) for k in ("source", "location", "facet", "observation")) for a in anchors):
        raise ValueError("Provide located primary statements")
    comparisons = []
    for a, b in combinations(anchors, 2):
        if a["facet"] != b["facet"] or a["source"] == b["source"] or a["observation"] == b["observation"]:
            continue
        axes = ("estimand", "population", "window", "unit")
        unknown = [k for k in axes if not (_specified(a, k) and _specified(b, k))]
        different = [k for k in axes if k not in unknown and a[k] != b[k]]
        comparisons.append(dict(facet=a["facet"], sources=[a["source"], b["source"]],
                                missing_context=unknown, different_context=different,
                                action="reconcile_scope" if different or unknown else "verify_contrast"))
    return comparisons


def preview(p):
    """Preserve old design previews even when optional metadata has a different format."""
    try:
        return scout(p)
    except ValueError as error:
        return dict(status="unavailable", reason=str(error), formal_review_effect="none")


def scout(p, *, known_cohorts=()):
    """Use only proposed evidence, predictions and requirements. Never read outcomes or change dispatch."""
    if not isinstance(p, dict) or not all(_has(p, k) for k in ("question", "decision")):
        raise ValueError("State the question and decision")
    cases, models = p.get("candidates"), p.get("predictions")
    if not isinstance(cases, dict) or not cases or not isinstance(models, dict) or len(models) < 2:
        raise ValueError("Supply tests and at least two competing explanations")
    _texts(list(cases), "candidates")
    _texts(list(models), "predictions")
    if any(not isinstance(row, dict) or row.keys() != cases.keys()
           or any(type(v) is not bool for v in row.values()) for row in models.values()):
        raise ValueError("Every explanation needs one binary prediction per test")
    if "budget" in p and (type(p["budget"]) is not int or p["budget"] < 1):
        raise ValueError("Invalid budget")
    if ("validation" in p or "lesson" in p) and (
            not isinstance(p.get("lesson"), dict)
            or any(not _has(p["lesson"], k) or p["lesson"][k] not in cases for k in ("origin", "holdout"))
            or p["lesson"]["origin"] == p["lesson"]["holdout"]):
        raise ValueError("Specify locked validation tasks")
    anchors = p.get("anchors", [])
    comparisons = _evidence(anchors)
    prior = {transfer_audit._label({"id": x}, "id") for x in _texts(p.get("prior_samples", []), "prior_samples")}
    target = _texts(p.get("estimand_needs", []), "estimand_needs")
    if "follow_up_of" in p and (not prior or not _has(p, "follow_up_of") or any(
            not _specified({"id": x}, "id") for x in prior)):
        raise ValueError("Post-hoc studies need the earlier protocol and prior sample identities")
    prior.update(transfer_audit._label({"id": x}, "id") for x in known_cohorts)
    resources = p.get("resources", [])
    if not isinstance(resources, list):
        raise ValueError("Expected a list of resources")
    catalog = [_resource(row, prior) for row in resources]
    _texts([name for name, _, _ in catalog], "resources")
    available, audits, jobs = {}, {}, []
    for name, case in cases.items():
        if not isinstance(case, dict) or type(case.get("cost", 1)) is not int or case.get("cost", 1) < 1:
            raise ValueError("Expected a positive test cost")
        local = _texts(case.get("needs", []), "needs")
        needs = local | target
        split = experiment_design.branches(p, models, name)
        matches = [dict(resource=key, missing=sorted(needs - fields), unresolved=gaps)
                   for key, fields, gaps in catalog]
        fits = [r["resource"] for r in matches if local and not (r["missing"] or r["unresolved"])]
        audits[name] = dict(requirements=sorted(needs), branches=split, source_checks=matches, possible=fits,
                            descriptive_only=[key for key, fields, gaps in catalog if
                                              local and local <= fields and target - fields and not gaps])
        if "decision_if" in case:
            effects = case["decision_if"]
            if not isinstance(effects, dict) or effects.keys() != split.keys() or not all(_has(effects, k) for k in split):
                raise ValueError("Describe decisions for both prediction branches")
            if len({" ".join(x.split()).casefold() for x in effects.values()}) == 1:
                audits[name]["priority"] = "no_decision_contrast"
                continue
        if fits:
            available[name] = dict(cost=case.get("cost", 1))
        elif all(split.values()):
            jobs.append(dict(test=name, jointly_required=sorted(needs),
                             action="verify_or_seek_codebook" if local else "define_measurements"))
    # Reuse the registered selection policy without letting an unavailable test unlock a holdout.
    plan = dict(p, candidates=available, lesson=p.get("lesson", dict(origin=None, holdout=None)))
    locked = "validation" in p
    if locked and not {p["lesson"]["holdout"], p["lesson"]["origin"]} <= available.keys():
        available.pop(p["lesson"]["holdout"], None)
        plan.pop("validation")
    if plan.get("selection", "greedy") not in ("greedy", "minimax") or (
            plan.get("selection") == "minimax" and not experiment_design.can_search(plan)):
        raise ValueError("Unsupported selection policy or search size")
    budget = p["budget"] - int("replication" in p) if "budget" in p else sum(r["cost"] for r in available.values())
    ranking = experiment_design.rank(plan, list(models), (), budget) if available else []
    same = experiment_design.indistinguishable(plan, models)
    pair_count = sum(len(g) * (len(g) - 1) // 2 for g in same)
    pairs = ((a, b) for group in same for a, b in combinations(group, 2))
    unresolved = [dict(explanations=[a, b], seek=[c for c in cases if models[a][c] != models[b][c]])
                  for a, b in islice(pairs, 100)]
    locators = [{k: a[k] for k in ("source", "location")} for a in anchors]
    blind = dict(question=p["question"], decision=p["decision"], references=locators,
                 dictionaries=[r["source"] for r in resources if _has(r, "source")],
                 task="Read originals first. Identify prior solutions, competing explanations, decisive predictions, "
                      "sample overlap, scope and fatal design flaws before seeing the proposed selection.")
    return dict(status="planning_only", formal_review_effect="none", independence="UNVERIFIED",
                novelty="UNVERIFIED", contrasts=comparisons, blind_request=blind, tests=audits,
                next_test=ranking[0]["case"] if ranking else None, remaining_pairs=unresolved,
                resource_jobs=jobs, review="pending", structurally_indistinguishable_count=pair_count,
                unresolved_pair_count=len(models) * (len(models) - 1) // 2,
                estimand_fields=sorted(target), prediction_validity="UNVERIFIED",
                prior_binding="UNVERIFIED" if "follow_up_of" in p else "not_applicable",
                follow_up_of=p.get("follow_up_of"), origin="post_hoc" if "follow_up_of" in p else "proposal",
                action="check_originals" if not comparisons else
                "align_scope" if any(c["action"] == "reconcile_scope" for c in comparisons) else
                "challenge_design" if ranking else "seek_discriminator" if unresolved else "check_budget")


def reentry(p, report, conflicts):
    """Generate post-hoc questions without rewriting the registered experiment."""
    remaining = report["remaining"] or list(p["predictions"])
    models = p["predictions"]
    proposals = []
    measurements = {}
    for case, definition in p["candidates"].items():
        try:
            fields = _texts(p.get("estimand_needs", []), "estimand_needs") | _texts(definition.get("needs", []), "needs")
            measurements[case] = sorted(fields)
        except ValueError:
            measurements[case] = None  # Legacy metadata cannot establish requirements.
    for a, b in islice(combinations(remaining, 2), 100):
        distinct = [c for c in p["candidates"] if models[a][c] != models[b][c]]
        proposals.append(dict(explanations=[a, b], untried=[c for c in distinct if c not in report["observations"]],
                              measurements={c: measurements[c] for c in distinct},
                              action="audit_disagreements" if distinct else "propose_opposite_prediction"))
    if report["status"] == "unmodelled_result":
        question = "Which measurement assumption failed, or which omitted explanation predicts the observed pattern?"
    elif report.get("inconclusive"):
        question = "What observation would separate insufficient precision from a genuinely small difference?"
    elif proposals:
        question = "Which additional observation separates the surviving explanations?"
    else:
        question = "Under which independently observed conditions does the proposed effect fail to transfer?"
    return dict(status="post_hoc_only", trigger=report["status"], prior_question=p["question"],
                question=question, comparisons=proposals, audit_first=conflicts, required_fields=measurements,
                cohorts=sorted({row["cohort"] for row in p.get("validation", {}).values()
                                if isinstance(row, dict) and _has(row, "cohort")}),
                pair_count=len(remaining) * (len(remaining) - 1) // 2, budget_left=report.get("budget_left"),
                inconclusive=report.get("inconclusive", []), prior_plan_sha256=report.get("plan_sha256"),
                conflict_checks={h: [k for k, row in report["observations"].items() if "signal" in row and
                                     row["signal"]["consistent"] is not None and pred[k] != row["signal"]["consistent"]]
                                 for h, pred in models.items()},
                next_steps=["check_original_sources_and_failures", "renew_bilingual_search", "new_protocol",
                            "independent_design_review", "verify_unseen_sample_and_overlap"],
                automatic_rerun=False, independence="UNVERIFIED", formal_review_effect="none")

