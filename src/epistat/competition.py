"""Study-local competition checks for new idea cycles. Never grants approval."""
from __future__ import annotations

import hashlib
import re
from datetime import date

from . import core, isolation
from .convergence import _has_evidence, fingerprint

LENSES = {
    "evidence": "从相互矛盾的原始研究或理论预测出发，寻找能改变解释的观察。",
    "practice": "从实际公共卫生决定和现行做法的代价出发，寻找能改变行动的证据。",
    "limits": "从未能复现的结果、方法失效条件或意外反例出发，寻找值得检验的新问题。",
}
KINDS = ("discovery", "extension", "validation")
INTENT = ("kind", "decision", "endpoint", "sample_basis")
TOPIC = ("population", "estimand", "hypothesis", "mechanism")


def _texts(row, names):
    return isinstance(row, dict) and all(_has_evidence(row.get(k)) for k in names)


def _ids(items, allowed):
    return (isinstance(items, list) and bool(items)
            and all(isinstance(key, str) and key in allowed for key in items)
            and len(items) == len(set(items)))


def _expect(ok, message):
    if not ok:
        raise ValueError("Competition: " + message)


def _read(study, name):
    path = isolation.evidence_path(study, study / name)
    data = path.read_bytes()
    return core.strict_json(data), data


def _folder(name):
    _expect(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name),
            "invalid cycle name")
    return "protocol/idea_cycles/" + name + "/"


def _mode(cfg):
    _expect(isinstance(cfg, dict) and type(cfg.get("version")) is int and cfg["version"] == 1,
            "missing discovery contract")
    _expect((cfg.get("mode") == "open" and cfg.get("question") is None)
            or (cfg.get("mode") == "fixed" and _has_evidence(cfg.get("question"))),
            "use open discovery unless the user supplied a specific question")
    return cfg["mode"]


def requests(study, name):
    """Read the prepared request only. No candidate, ranking or search data in prompts."""
    plan, data = _read(study, _folder(name) + "cycle.json")
    receipt, _ = _read(study, _folder(name) + "bindings/preparation.json")
    _expect(receipt == {"cycle": name, "sha256": hashlib.sha256(data).hexdigest()},
            "changed prepared scope, methods or date")
    cfg = plan["competition"]
    mode = _mode(cfg)
    _expect(plan.get("study") == study.name and plan.get("execution_status") == "planned",
            "use the original prepared request")
    jobs = {}
    for lens, task in LENSES.items() if mode == "open" else []:
        content = dict(study=study.name, cycle=name, as_of=plan["as_of"], lens=lens, prepared=receipt["sha256"],
                       task=task, instruction="独立上下文，只看任务边界和公开原件，不看其他提案。保留可定位来源。"
                       "返回问题、决定、机制、反证办法。可以没有候选，说明依据。")
        jobs[lens] = dict(**content, request_sha256=fingerprint(content))
    return dict(mode=mode, question=cfg.get("question"), requests=jobs, scientific_approval="none",
                as_of=plan["as_of"], method_sha256=fingerprint(plan["method_binding"]))


def _origins(study, name, prior, keys):
    cfg = prior["competition"]
    plan = requests(study, name)
    _expect(plan["as_of"] == prior["as_of"] and plan["method_sha256"] == fingerprint(prior["method_binding"]),
            "pool date or method differs from preparation")
    _expect(_mode(cfg) == plan["mode"] and cfg.get("question") == plan["question"],
            "scope differs from preparation")
    _expect(_texts(cfg, ["coordinator"]), "identify the coordinator")
    actors = {_actor(cfg["coordinator"])}
    origins = cfg.get("origins")
    _expect(isinstance(origins, dict) and set(origins) == set(plan["requests"]),
            "bind each independent exploration, including no-result reports")
    mapped = set()
    for lens, job in plan["requests"].items():
        entry = origins[lens]
        report, data = _read(study, _folder(name) + "origins/" + lens + ".json")
        _expect(entry.get("sha256") == hashlib.sha256(data).hexdigest()
                and report.get("request_sha256") == job["request_sha256"], lens + " report or request changed")
        _expect(_texts(report, ["actor"]) and _actor(report["actor"]) not in actors,
                "explorers and coordinator must be separate")
        actors.add(_actor(report["actor"]))
        found, targets = report.get("findings"), entry.get("candidate_ids")
        _expect(isinstance(found, list) and isinstance(targets, list) and len(found) == len(targets),
                lens + " map all findings in original order")
        if not found:
            _expect(_texts(report, ["no_candidate", "source"]), lens + " justify empty findings")
        for item, key in zip(found, targets):
            _expect(_texts(item, ["question", "decision", "mechanism", "source", "check"])
                    and key in keys, lens + " missing observation, locator or candidate")
            mapped.add(key)
    _expect(not origins or mapped == keys, "every initial question needs an origin")
    return actors


def _actor(name):
    import unicodedata
    return " ".join(unicodedata.normalize("NFKC", name).split()).casefold()


def _scope(item):
    intent = item.get("intent")
    _expect(_texts(intent, INTENT) and intent["kind"] in KINDS, "record kind, decision, endpoint and sample basis")
    science = TOPIC + ("difference", "baseline", "data_feasibility", "minimal_test", "falsifier")
    precision = (item.get("contribution") or {}).get("precision_basis")
    return tuple(intent[k] for k in INTENT) + tuple(item.get(k) for k in science) + (precision,)


def inspect_pool(study, name, prior):
    """Before freezing, separate questions awaiting evidence from prior adverse findings."""
    from .selection import _source_keys
    initial = {c["id"]: c for c in prior["candidates"]}
    _expect(bool(initial) and len(initial) == len(prior["candidates"]) == len(prior["initial_candidate_ids"])
            and set(prior["initial_candidate_ids"]) == set(initial), "initial register mismatch")
    _expect(not any(k.strip().casefold() == "tie" for k in initial), "reserved candidate ID")
    actors = _origins(study, name, prior, set(initial))
    evidence = {e["id"]: e for e in prior.get("evidence", [])}
    _expect(len(evidence) == len(prior.get("evidence", [])), "duplicate prior source")
    for key, row in initial.items():
        _scope(row)
        _expect(row.get("decision") in ("investigate", "hold"), key + " do not preselect or pre-eliminate")
        if row["decision"] == "hold":
            _expect(_texts(row, ["decision_reason", "reopen_condition"])
                    and _ids(row.get("evidence_ids"), evidence)
                    and all(any(k[0] != "original" for k in _source_keys(evidence[i]))
                            for i in row["evidence_ids"]), key + " unsupported hold, use investigate")
    return actors


def blind_pool(study, name, prior=None):
    """One neutral view, identical fields for every original candidate. No ranking."""
    if prior is None:
        prior, _ = _read(study, _folder(name) + "initial_pool.json")
    _expect(prior["study"] == study.name and prior["execution_status"] == "planned",
            "expected an initial pool for this study")
    inspect_pool(study, name, prior)
    items = []
    for row in sorted(prior["candidates"], key=lambda c: c["id"]):
        _expect(_texts(row, ["population", "estimand", "mechanism", "locator"]),
                row["id"] + " add neutral population, estimand, mechanism and locator")
        items.append({k: row[k] for k in ("id", "population", "estimand", "mechanism", "locator")})
    brief = dict(study=study.name, cycle=name, candidates=items, pool_sha256=fingerprint(prior),
                 task="先独立看原件。逐题写最强反例和可改变决定的核查，指出被遗漏的替代机会。")
    return dict(**brief, request_sha256=fingerprint(brief))


def validate(study, cycle, prior):
    """Verify the evidence referenced by the frozen pool and the final competition."""
    prefix = cycle["baseline_binding"]["path"].split("/")
    _expect(len(prefix) == 4 and prefix[:2] == ["protocol", "idea_cycles"] and prefix[-1] == "initial_pool.json",
            "unexpected initial pool location")
    _expect(prior["competition"] == cycle["competition"] and prior["study"] == cycle["study"]
            and prior["as_of"] == cycle["as_of"]
            and prior["method_binding"] == cycle["method_binding"], "pool scope or method changed")
    actors = inspect_pool(study, prefix[2], prior)
    request = blind_pool(study, prefix[2], prior)
    first, raw = _read(study, _folder(prefix[2]) + "first_read.json")
    _expect(hashlib.sha256(raw).hexdigest() == cycle.get("first_read_sha256")
            and first.get("request_sha256") == request["request_sha256"]
            and _texts(first, ["reviewer", "outside_option"])
            and _actor(first["reviewer"]) not in actors, "missing or non-independent first read")
    _expect(set(first["judgments"]) == set(prior["initial_candidate_ids"])
            and all(_texts(x, ["objection", "decisive_check"]) for x in first["judgments"].values()),
            "first read must cover every initial candidate")
    if cycle["independent_review"].get("status") == "completed":
        _expect(first["reviewer"] == cycle["independent_review"]["reviewer"],
                "return to the same independent reviewer")
    docs = {i["id"]: i for i in cycle["evidence"]}
    for spec in (prior, cycle):
        budget = spec["exploration"]
        _expect(_texts(budget, ["unit"]) and budget["unit"] == prior["exploration"]["unit"]
                and type(budget.get("used")) is int and type(budget.get("limit")) is int
                and 0 < budget["limit"] and len(spec["candidates"]) <= budget["used"] <= budget["limit"]
                and budget.get("budget_exhausted") is (budget["used"] == budget["limit"]),
                "freeze resources, count candidates and additions, and report exhaustion accurately")
    _expect(cycle["exploration"]["used"] - prior["exploration"]["used"] >=
            len(cycle["candidates"]) - len(prior["candidates"]), "count all new questions against budget")
    for ev in prior.get("evidence", []):
        current = docs.get(ev["id"], {})
        if ev.get("reading_snapshot") is not None:
            _expect(current.get("reading_snapshot") == ev["reading_snapshot"], "original reading binding lost")
        _expect(ev.get("sha256") and all(current.get(k) == ev.get(k) for k in (
            "title", "url", "doi", "pmid", "sha256", "snapshot_path", "lane")),
            "retain the initial evidence and its identifiers")
    holds = {c["id"]: c for c in prior["candidates"] if c["decision"] == "hold"}
    for c in cycle["candidates"]:
        original = holds.get(c["id"])
        if original:
            _expect(set(original["evidence_ids"]) <= set(c["evidence_ids"])
                    and original["reopen_condition"] == c.get("reopen_condition"),
                    "do not drop prior hold evidence or replace its reopening condition")
        scope = _scope(c)
        if c["decision"] == "shortlist":
            val = c.get("contribution", {})
            _expect((val.get("kind"), val.get("decision")) == scope[:2], c["id"] + " inconsistent final intent")
    for pair in cycle["pairwise_comparisons"]:
        _expect(pair.get("reverse_winner_or_tie") in (pair["candidate_a"], pair["candidate_b"], "tie")
                and _texts(pair, ["reverse_reason"]), "record the second judgment with order reversed")


def _changes(cycle, prior):
    initial = {c["id"]: c for c in prior["candidates"]}
    changed = set()
    for row in cycle["candidates"]:
        key = row["id"]
        if key in initial:
            before, current = _scope(initial[key]), _scope(row)
            # First documenting precision is allowed. Losing or replacing an existing basis needs review.
            if before[:-1] != current[:-1] or (_has_evidence(before[-1]) and before[-1] != current[-1]):
                changed.add(key)
    return changed


def _successful(cycle):
    return {s["id"] for s in cycle["searches"] if s["status"] in ("complete", "partial")}


def _distinct(cycle):
    from .selection import _wording
    seen = set()
    for c in cycle["candidates"]:
        if c["decision"] == "duplicate":
            continue
        # A change in label or status alone cannot supply a different alternative.
        key = tuple(_wording(c[k]) for k in TOPIC)
        if key in seen:
            return False
        seen.add(key)
    return True


def _fresh_searches(cycle, prior, role):
    from .selection import _wording
    old = prior.get("searches", [])
    old_ids = {s["id"] for s in old}
    old_data = {s["sha256"] for s in old}
    for item in prior.get("evidence", []):
        old_data.add(item["sha256"])
        if item.get("reading_snapshot") is not None:
            old_data.add(item["reading_snapshot"]["sha256"])
    old_queries = {_wording(s["query"]) for s in old}
    # Compare actual execution days, never the publication coverage cutoff.
    latest = max((date.fromisoformat(s["date"]) for s in old), default=date.min)
    records = cycle["searches"]
    successful = _successful(cycle)
    return {s["id"] for s in records if s["id"] in successful and s["id"] not in old_ids
            and s["sha256"] not in old_data and s.get("purpose") == role
            and date.fromisoformat(s["date"]) >= latest
            and s.get("first_read_sha256") == cycle["first_read_sha256"]
            and (role != "outside" or _wording(s["query"]) not in old_queries)
            and not any(t["sha256"] == s["sha256"] and t.get("purpose") != role for t in records)}


def _prior_leads(frontier):
    """A renamed or dropped pending question is not a disposition."""
    pairs = [(x["test"], x["change_if_found"]) for x in frontier.get("leads", [])]
    if frontier.get("next_evidence") or frontier.get("change_if_found"):
        pairs.append((frontier.get("next_evidence"), frontier.get("change_if_found")))
    return set(pairs)


def _rechecked(cycle, prior, key, reset):
    row = next(r for r in cycle["candidates"] if r["id"] == key)
    if not _texts(reset, ["change", "alternative", "tradeoff"]):
        return False
    steps = cycle["iterations"]
    updates = [it["round"] for it in steps for field in ("revisions", "additions")
               for rev in (it.get(field) or []) if rev.get("candidate_id") == key]
    # An intent-only change still requires a follow-up. Re-listing a search cannot move its first use.
    cutoff = max(updates, default=min(it["round"] for it in steps))
    used = {s for it in steps if it["round"] <= cutoff for s in it["search_ids"]}
    prior_searches = [s for s in cycle["searches"] if s["id"] in used]
    old_data = {s["sha256"] for s in prior_searches}
    latest = max((date.fromisoformat(s["date"]) for s in prior_searches), default=date.min)
    later = {s for it in steps if key in it["candidate_ids"] and it["round"] > cutoff
             for s in it["search_ids"]}
    bound = {s["id"] for s in cycle["searches"] if s["sha256"] not in old_data
             and date.fromisoformat(s["date"]) >= latest
             and s.get("rechecks", {}).get(key) == scope_digest(row)}
    return _ids(reset.get("search_ids"), later & bound & _fresh_searches(cycle, prior, "recheck"))


def scope_digest(candidate):
    """Tie a new search to the actual contribution and its feasible measurement."""
    return fingerprint(_scope(candidate))


def _frontier(cycle, assessment, prior):
    frontier = cycle["exploration"]
    leads = frontier.get("leads")
    if not isinstance(leads, list) or not _texts(frontier, ["basis"]):
        return "document_frontier"
    if not _prior_leads(prior["exploration"]) <= _prior_leads(frontier):
        return "reconcile_frontier"
    if (frontier.get("next_evidence") or frontier.get("change_if_found")) and not any(
        x.get("test") == frontier.get("next_evidence") and x.get("change_if_found") == frontier.get("change_if_found")
        for x in leads
    ):
        return "reconcile_frontier"
    for lead in leads:
        if not _texts(lead, ["test", "change_if_found"]):
            return "document_frontier"
        if lead.get("status") == "open":
            return "report_unresolved_budget" if frontier.get("budget_exhausted") else "check_decisive_evidence"
        if (lead.get("status") not in ("resolved", "unavailable") or not _texts(lead, ["disposition"])
                or not _ids(lead.get("search_ids"), {s["id"] for s in cycle["searches"]})):
            return "document_frontier"
        if lead["status"] == "resolved" and not set(lead["search_ids"]) <= _successful(cycle):
            return "check_decisive_evidence"
    if frontier.get("can_change_choice") is not False:
        return "check_decisive_evidence"
    if not _texts(assessment, ["outside_option", "basis", "if_removed"]):
        return "independent_stop_review"
    return None


def _dispute(cycle, assessment, actions):
    """A dismissed alternative needs a disposition even if there is only one survivor."""
    judgments = assessment["judgments"]
    for row in cycle["candidates"]:
        key = row["id"]
        ref = judgments.get(key, {})
        if not _texts(ref, ["strongest_objection", "value_basis", "source_location", "design_limits"]):
            return "review_all_candidates"
        if row["decision"] == "shortlist":
            if actions[key] != "eligible_for_comparison":
                return "resolve_shortlist"
        elif (ref.get("decision") != row["decision"] or not isinstance(ref.get("unresolved"), list)
              or (row["decision"] != "hold" and ref["unresolved"])):
            return "resolve_disagreement"
        if row["decision"] == "hold" and not _texts(row, ["reopen_condition"]):
            return "identify_reopening_evidence"
    return None


def _contrast(cycle, selected, rival, stop):
    others = {x["id"] for x in cycle["candidates"] if x["decision"] != "duplicate"} - {selected}
    if selected is not None and others:
        if rival not in others:
            return "identify_strongest_alternative"
    elif rival is not None:
        return "identify_strongest_alternative"
    found = rival is None
    for pair in cycle["pairwise_comparisons"]:
        members = {pair["candidate_a"], pair["candidate_b"]}
        outcome = pair["winner_or_tie"]
        if pair["reverse_winner_or_tie"] != outcome:
            # Preserve both judgments. A third, evidence-based resolution is bound to the exact pair.
            resolution = stop.get("order_review", {}).get(fingerprint(pair), {})
            if (not _texts(resolution, ["reason", "source_location"])
                    or resolution.get("winner_or_tie") not in members | {"tie"}):
                return "reconcile_order_effect"
            outcome = resolution["winner_or_tie"]
        if selected in members and outcome not in (selected, "tie"):
            return "reconsider_preference"
        if members == {selected, rival}:
            found = True
    return None if found else "compare_strongest_alternative"


def _outside_addition(cycle, prior, outside):
    key = outside.get("candidate_id")
    candidate = next((c for c in cycle["candidates"] if c["id"] == key), None)
    if key in prior["initial_candidate_ids"] or not candidate or candidate["decision"] == "duplicate":
        return False
    entries = [(it, a) for it in cycle["iterations"] for a in (it.get("additions") or [])
               if a["candidate_id"] == key]
    if len(entries) != 1:
        return False
    step, entry = entries[0]
    if (key not in step["candidate_ids"] or not _texts(entry, ["reason"])
            or not _ids(entry.get("search_ids"), step["search_ids"])
            or not _ids(entry.get("evidence_ids"), candidate["evidence_ids"])):
        return False
    relevant = set(entry["search_ids"]).intersection(outside["search_ids"])
    return any(s["id"] in relevant and set(entry["evidence_ids"]).intersection(s["result_evidence_ids"])
               for s in cycle["searches"])


def _choice(cycle, prior, review, result):
    cfg = cycle["competition"]
    decision, stop = cycle.get("choice", {}), review.get("stop", {})
    if (not _texts(stop, ["review_of_scope"]) or stop.get("decision") != "stop"
            or "selected" not in stop or "alternative" not in stop):
        return "independent_stop_review"
    if cfg["mode"] == "fixed" and stop.get("user_question") != cfg["question"]:
        return "confirm_user_scope"
    if not _distinct(cycle):
        return "reconcile_duplicates"
    if any(c["id"].strip().casefold() == "tie" for c in cycle["candidates"]):
        return "invalid_competition_record"
    gap = _frontier(cycle, stop, prior) or _dispute(cycle, review, result["actions"])
    if gap:
        return gap
    if not (_texts(decision, ["status_quo", "if_removed", "basis"]) and "selected" in decision
            and "alternative" in decision):
        return "explain_opportunity_cost"
    selected, rival = decision["selected"], decision["alternative"]
    if selected != stop["selected"] or rival != stop["alternative"]:
        return "resolve_disagreement"
    if (selected is None) != (not result["eligible"]) or (selected is not None and selected not in result["eligible"]):
        return "reconcile_selection"
    if cfg["mode"] == "open":
        outside = decision.get("outside", {})
        if not (_texts(outside, ["different_mechanism", "finding", "reason"])
                and _ids(outside.get("search_ids"), _fresh_searches(cycle, prior, "outside"))):
            return "challenge_outside_pool"
        if outside.get("status") == "added":
            if not _outside_addition(cycle, prior, outside):
                return "integrate_challenger"
        elif outside.get("status") != "no_better_option":
            return "challenge_outside_pool"
    contrast = _contrast(cycle, selected, rival, stop)
    if contrast:
        return contrast
    changed = _changes(cycle, prior)
    flags = stop.get("reconsider")
    if not isinstance(flags, list) or not set(flags) <= {x["id"] for x in cycle["candidates"]}:
        return "independent_stop_review"
    for key in changed.union(flags):
        reset = decision.get("reconsider", {}).get(key, {})
        if not (_rechecked(cycle, prior, key, reset) and _texts(review["judgments"][key], ["after_change"])):
            return "reopen_competition"
    return None


def conclude(cycle, assessment, prior, result, *, valid):
    """Only a verified decision can narrow the eligible set. Stay fail-closed on disagreements."""
    if result["next_step"] not in ("compare", "report_no_selection"):
        return result
    if not valid:
        return dict(result, eligible=[], next_step="independent_stop_review")
    try:
        reason = _choice(cycle, prior, assessment, result)
    except (TypeError, KeyError, AttributeError, ValueError):
        reason = "invalid_competition_record"
    if reason:
        return dict(result, eligible=[], next_step=reason)
    selected = cycle["choice"]["selected"]
    return dict(result, eligible=[] if selected is None else [selected], competition_status="reviewed")
