"""Evidence-sensitive routing. A route never confers originality or formal approval."""
from __future__ import annotations

import re
import subprocess
import sys
import unicodedata
from urllib.parse import parse_qsl, unquote, urlsplit
from pathlib import Path

from . import core, feasibility, isolation
from .convergence import fingerprint, _has_evidence


def artifact(study, relative, *, existing=True):
    if not isinstance(relative, str) or Path(relative).is_absolute() or any(
            v in {"", ".", ".."} or v != v.rstrip(" .") or ":" in v or "\\" in v for v in relative.split("/")):
        raise ValueError("Expected a canonical study-relative path")
    path = isolation.evidence_path(study, study / relative)
    if existing and (not path.is_file() or not path.stat().st_size):
        raise ValueError("Missing study artifact: " + relative)
    return path


def compare_sources(study, spec):
    """Hold the estimand fixed. Different providers may use different column names."""
    rows, seen = [], set()
    review_precision = []
    for item in spec["sources"]:
        table = artifact(study, item["data"])
        dictionary = artifact(study, item["dictionary"])
        key = core.digest(table)
        if key in seen:
            raise ValueError("The same input is not an independent data source")
        seen.add(key)
        mapping = item["mapping"]
        if set(mapping) - {"exposure_field", "outcome_field", "time_fields", "sampling_design",
                          "covariate_fields"}:
            raise ValueError("Cannot change the scientific question for one provider")
        base = spec["proposal"]
        for role in ("time_fields", "sampling_design"):
            if role in mapping and not set(base.get(role, {})) <= set(mapping[role]):
                raise ValueError("Cannot drop required time or design fields")
        if ("covariate_fields" in mapping and
                len(set(mapping["covariate_fields"])) != len(base.get("covariate_fields", []))):
            raise ValueError("Cannot drop required adjustment fields")
        proposal = {**base, **mapping}
        for role in ("exposure_field", "outcome_field"):
            if base.get(role) and not proposal.get(role):
                raise ValueError("Cannot drop a required measurement")
        roles = ["exposure_field", "outcome_field"]
        def columns(definition):
            return ([definition.get(k) for k in roles if definition.get(k)]
                    + list(definition.get("covariate_fields", []))
                    + list(definition.get("time_fields", {}).values())
                    + list(definition.get("sampling_design", {}).values()))
        required = columns(proposal)
        if (any(not isinstance(k, str) or not k.strip() for k in required)
                or len(set(required)) < len(set(columns(base)))
                or len(set(required)) != len(required)):
            raise ValueError("A source mapping collapsed distinct required variables")
        metadata = core.json_read(dictionary)
        definitions = metadata.get("variables", metadata)
        if (not isinstance(definitions, dict) or not definitions
                or any(not definitions.get(k) for k in required)):
            rows.append(dict(data_sha256=key, decision="supplement_evidence",
                             missing=["dictionary"], dictionary_sha256=core.digest(dictionary),
                             sample=None, blockers=[], narrow=[], gaps=["Incomplete source dictionary"]))
            continue
        check = feasibility.check_topic_feasibility(proposal, table, dictionary_path=dictionary)
        restrictions = [k for k in ("license", "version", "coverage", "measurement")
                        if not _has_evidence(item.get(k))]
        decision = check["decision"]
        if item.get("permitted") is not True or restrictions:
            decision = "supplement_evidence" if decision != "abandon" else decision
        elif "min_intersection_n" not in proposal and check["sample_audit"]["n_intersection"] > 0:
            # A default size warning cannot establish that a different source is needed.
            # Retain the original gate and all reasons. Never promote a source here.
            reasons = check["blockers"] + check["narrow_reasons"] + check["supplement_reasons"]
            if len(reasons) == 1 and reasons[0].startswith(
                ("insufficient_intersection_sample:", "borderline_intersection_sample:")
            ):
                review_precision.append(key)
        rows.append(dict(data_sha256=key, decision=decision, missing=restrictions,
                         dictionary_sha256=check["dictionary_sha256"], sample=check["sample_audit"],
                         blockers=check["blockers"], narrow=check["narrow_reasons"],
                         gaps=check["supplement_reasons"]))
    if not rows:
        raise ValueError("No sources supplied")
    next_step = "review_precision" if review_precision else "seek_other_sources"
    if any(row["decision"] == "proceed" for row in rows):
        next_step = "compare_fit"
    return dict(sources=sorted(rows, key=lambda r: r["data_sha256"]), scientific_approval="none",
                p_value_screened=False, next_step=next_step, review_precision_sources=sorted(review_precision))


def snapshot(cycle):
    return fingerprint({k: v for k, v in cycle.items() if k != "independent_review"})


def _wording(value):
    # Keep comparison signs, negation and decimal points meaningful.
    return " ".join(unicodedata.normalize("NFKC", str(value)).casefold().split()).rstrip(".!?。！？” ")


def _original_hash(row):
    # A search response may contain many articles. Only a single registered original
    # (or a manual single-document snapshot) can serve as a content identity.
    if row.get("reading_snapshot") is not None:
        value = row["reading_snapshot"].get("sha256")
    elif row.get("origin") == "idea_radar":
        return ""
    else:
        value = row.get("sha256")
    return value.lower() if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{64}", value) else ""


def _source_keys(row):
    """Matches can prevent reopening. Distinct identifiers cannot prove independence."""
    from .idea_radar import _record_dedup_keys
    keys = set()
    digest = _original_hash(row)
    if digest:
        keys.add(("original", digest))
    if row.get("lane") in {"internal_study", "internal_prior_studies"}:
        # A named local collision can identify an earlier check, never an outside finding.
        local = str(row.get("url") or "")
        if (re.fullmatch(r"local-project:studies/[a-z][a-z0-9_-]{0,63}/protocol/"
                         r"(?:(?:project_context|candidate_questions|innovation_audit_v1)\.md|"
                         r"(?:completed_cycle|idea_cycles/[A-Za-z0-9_-]+/cycle_final)\.json#[^#/\\]+)", local)
                and re.fullmatch(r"[0-9a-fA-F]{64}", str(row.get("sha256") or ""))
                and _has_evidence(row.get("title"))):
            keys.add(("local_overlap", local))
        return keys
    for stable in _record_dedup_keys(row):
        kind, _, token = stable.partition(":")
        if token and kind not in {"doi", "pmid", "title"}:
            keys.add((kind, token))
    title = _wording(row.get("title") or "")
    if title:
        keys.add(("title", title))
    for field in ("url", "doi", "pmid"):
        raw = str(row.get(field) or "").strip()
        if not raw:
            continue
        if field == "doi" and not re.match(r"^(?:https?://)?(?:www\.|dx\.)?doi\.org/", raw, re.I):
            value = re.sub(r"^doi:\s*", "", unquote(raw), flags=re.I).strip().casefold()
            if value:
                keys.add(("doi", value))
            continue
        if field == "pmid" and re.fullmatch(r"(?:pmid\s*:?\s*)?[0-9]+", raw, re.I):
            keys.add(("pmid", re.search(r"[0-9]+$", raw).group().lstrip("0")))
            continue
        url = urlsplit(raw if "://" in raw else "//" + raw)
        host = (url.hostname or "").lower().removeprefix("www.")
        path = unquote(url.path).rstrip("/")
        if host in {"doi.org", "dx.doi.org"}:
            keys.add(("doi", path.lstrip("/").casefold()))
        elif host in {"pubmed.ncbi.nlm.nih.gov", "ncbi.nlm.nih.gov"} and re.fullmatch(
                r"/(?:pubmed/)?[0-9]+", path, re.I):
            keys.add(("pmid", path.split("/")[-1].lstrip("0")))
        elif host == "clinicaltrials.gov" and re.fullmatch(r"/(?:ct2/show|study)/NCT[0-9]{8}", path, re.I):
            keys.add(("nct", path.split("/")[-1].upper()))
        elif host:
            query = tuple(sorted((k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
                                 if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}))
            keys.add(("url", host, path, query))
    return keys


def _prior_keys(prior, known):
    """Join aliases transitively, including bridges from registered full text to a stable ID."""
    seen = {k for ev in prior for k in _source_keys(ev)}
    records = {key: _source_keys(row) for key, row in known.items()}
    by_key = {}
    for keys in records.values():
        for k in keys:
            by_key.setdefault(k, []).append(keys)
    pending = list(seen)
    while pending:
        for group in by_key.pop(pending.pop(), []):
            pending.extend(group - seen)
            seen.update(group)
    return seen, records


def _budget_changed(prior, frontier):
    original = prior.get("exploration", {})
    if not isinstance(original, dict):
        return True
    if not ({"limit", "used"} & original.keys()):
        return False
    limit, start, used = original.get("limit"), original.get("used", 0), frontier.get("used")
    return (any(type(v) is not int for v in (limit, start, used))
            or not 0 <= start <= used <= limit or frontier.get("limit") != limit
            or ("budget_exhausted" in original and original["budget_exhausted"] is not (start == limit)))


def route(cycle, assessment, prior):
    """Only after full cycle validation. Missing evidence never counts as a favourable finding."""
    candidates = {x["id"]: x for x in cycle["candidates"]}
    old = {x["id"]: x for x in prior["candidates"]}
    known = {x["id"]: x for x in cycle["evidence"]}
    review = cycle.get("independent_review", {})
    valid = (review.get("status") == "completed" and assessment.get("context") == "independent"
             and assessment.get("reviewer") == review.get("reviewer")
             and _has_evidence(assessment.get("reviewer"))
             and assessment.get("snapshot") == snapshot(cycle))
    results = {}
    # Compare substance independently of title, input order and database labels.
    def identity(c):
        return tuple(_wording(c.get(field, ""))
                     for field in ("population", "estimand", "hypothesis", "mechanism"))
    groups = {}
    for c in candidates.values():
        if c["decision"] == "shortlist":
            groups.setdefault(identity(c), []).append(c["id"])
    for key, c in candidates.items():
        d = c["decision"]
        value = c.get("contribution", {})
        ref = assessment.get("judgments", {}).get(key, {}) if valid else {}
        if d in {"reject", "duplicate"}:
            results[key] = d
            continue
        if d == "hold" or ref.get("decision") in {"hold", "reject", "revise"}:
            results[key] = "hold" if d == "hold" else ref["decision"]
            continue
        if d != "shortlist" or value.get("already_answered") is True:
            results[key] = "withdraw_claim"
            continue
        if value.get("all_results_equivalent") is True:
            results[key] = "stop_redundant"
            continue
        if any(x["collision_severity"] == "direct_overlap" for x in c["prior_art_collisions"]):
            results[key] = "withdraw_claim"
            continue
        needed = ("decision", "alternative", "prediction", "counterprediction", "derivation",
                  "if_supported", "if_opposite", "if_near_zero", "if_uncertain", "precision_basis")
        if (value.get("kind") not in {"discovery", "extension", "validation"}
                or any(not _has_evidence(value.get(k)) for k in needed)
                or value.get("already_answered") is not False or value.get("all_results_equivalent") is not False
                or _wording(value["prediction"]) == _wording(value["counterprediction"])
                or len({_wording(value[k]) for k in needed if k.startswith("if_")}) == 1):
            results[key] = "clarify_decision"
            continue
        if value["kind"] == "validation" and (not all(_has_evidence(value.get(k)) for k in (
                "prior_dispute", "independence_basis", "added_information"))
                or value.get("independence_verified") is not True):
            results[key] = "verify_independence"
            continue
        if len(groups.get(identity(c), [])) > 1:
            results[key] = "reconcile_duplicates"
            continue
        critical = {row["evidence_id"] for row in c["prior_art_collisions"]
                    if row["collision_severity"] in {"high", "partial"} and "evidence_id" in row
                    and known[row["evidence_id"]].get("lane") not in {"internal_study", "internal_prior_studies"}}
        required_sources = critical | set(c["closest_evidence_ids"])
        if not c["closest_evidence_ids"] or not required_sources <= set(c["evidence_ids"]):
            results[key] = "check_primary_sources"
            continue
        linked = [known[x] for x in required_sources]
        if not linked or not all(row.get("reading_scope") in {"fulltext", "scoped_fulltext"}
                                 and row.get("metadata_status") == "VERIFIED"
                                 and row.get("lane") not in {"internal_study", "internal_prior_studies"}
                                 and _has_evidence(row.get("source_location")) for row in linked):
            results[key] = "check_primary_sources"
            continue
        previous_holds = [r for r in old.values() if r["decision"] == "hold" and
                          (r["id"] == key or identity(r) == identity(c))]
        if previous_holds:
            old_sources = prior.get("evidence", [])
            seen, records = _prior_keys(old_sources, known)
            prior_ids = {v for record in previous_holds for v in record.get("evidence_ids", [])}
            fresh = [known[x] for x in c["evidence_ids"] if x not in prior_ids]
            reopening = ref.get("reopen_evidence_id")
            identified = {ev["id"] for ev in old_sources
                          if any(k[0] != "original" for k in _source_keys(ev))}
            if "competition" in prior and (not prior_ids <= set(c["evidence_ids"])
                    or any(h["reopen_condition"] != ref.get("reopen_condition") for h in previous_holds)):
                results[key] = "hold"
                continue
            if not (prior_ids and prior_ids <= identified
                    and _has_evidence(ref.get("reopen_basis")) and _has_evidence(ref.get("reopen_condition"))
                    and any(r["id"] == reopening and _original_hash(r)
                            and len(records[r["id"]]) > 1 and not records[r["id"]] & seen
                            and r.get("metadata_status") == "VERIFIED"
                            and r.get("reading_scope") in {"fulltext", "scoped_fulltext"}
                            and r.get("lane") in {"peer_reviewed", "preprint", "registered_protocol"}
                            and _has_evidence(r.get("source_location")) for r in fresh)):
                results[key] = "hold"
                continue
        checks = ("strongest_objection", "value_basis", "source_location", "design_limits")
        if ref.get("unresolved"):
            results[key] = "hold"
            continue
        if (ref.get("decision") != "accept" or ref.get("unresolved") != []
                or not all(_has_evidence(ref.get(k)) for k in checks)):
            results[key] = "independent_review"
        else:
            results[key] = "eligible_for_comparison"
    frontier = cycle.get("exploration", {})
    eligible = sorted(k for k, v in results.items() if v == "eligible_for_comparison")
    if (cycle.get("overlap_audit", {}).get("status") != "completed"
            or any(pair.get("swapped_order_checked") is not True for pair in cycle.get("pairwise_comparisons", []))):
        action = "complete_comparison_checks"
        eligible = []
    elif _budget_changed(prior, frontier) or type(frontier.get("budget_exhausted", False)) is not bool:
        action = "report_unresolved_budget"
    elif (("used" in frontier or "limit" in frontier) and
          (type(frontier.get("used")) is not int or type(frontier.get("limit")) is not int
           or not 0 <= frontier["used"] <= frontier["limit"] or frontier["limit"] < 1
           or (frontier["used"] == frontier["limit"]) != (frontier.get("budget_exhausted") is True))):
        action = "report_unresolved_budget"
    elif frontier.get("budget_exhausted") is True:
        used, limit = frontier.get("used"), frontier.get("limit")
        if (type(used) is not int or type(limit) is not int or not 0 < limit <= used
                or not _has_evidence(frontier.get("basis")) or frontier.get("can_change_choice") is not False):
            action, eligible = "report_unresolved_budget", []
        else:
            action = "compare" if eligible else "report_no_selection"
    elif frontier.get("can_change_choice") is False and _has_evidence(frontier.get("basis")):
        action = "compare" if eligible else "report_no_selection"
    elif _has_evidence(frontier.get("next_evidence")) and _has_evidence(frontier.get("change_if_found")):
        action = "check_decisive_evidence"
    else:
        action = "seek_alternative_or_resolve_gap"
    if action != "compare":
        eligible = []
    result = dict(actions=results, next_step=action, eligible=eligible, scientific_approval="none",
                  snapshot=snapshot(cycle))
    if "competition" in cycle or "competition" in prior:
        from .competition import conclude
        return conclude(cycle, assessment, prior, result, valid=valid)
    return result


def assess(study, name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise ValueError("Select one explicit cycle")
    prefix = f"protocol/idea_cycles/{name}/"
    path = artifact(study, prefix + "cycle_final.json")
    initial = artifact(study, prefix + "initial_pool.json")
    for active, legacy in ((path, "completed_cycle.json"), (initial, "initial_pool.json")):
        other = artifact(study, "protocol/" + legacy, existing=False)
        if other.exists() and core.digest(other) != core.digest(active):
            raise ValueError("Conflicting cycle inputs")
    cycle_hash = core.digest(path)
    cycle = core.json_read(path)
    if cycle.get("study") != study.name:
        raise ValueError("Foreign cycle")
    if (cycle.get("schema_version") != 2 or cycle.get("execution_status") != "completed"
            or cycle["baseline_binding"]["path"] != prefix + "initial_pool.json"):
        raise ValueError("Current completed v2 cycle and original pool required")
    cmd = [sys.executable, "-B", "-X", "utf8", str(core.ROOT / "scripts/research_ideas.py"),
           "validate", "--study", study.name, "--input", str(path), "--baseline", str(initial)]
    result = subprocess.run(cmd, cwd=core.ROOT, capture_output=True, timeout=180)
    if result.returncode or core.strict_json(result.stdout).get("ok") is not True:
        raise ValueError("Validate the original cycle and its evidence before comparison")
    if cycle_hash != core.digest(path) or core.digest(initial) != cycle["baseline_binding"]["sha256"]:
        raise ValueError("Changed cycle")
    assessment = {}
    review = cycle["independent_review"]
    if review.get("status") == "completed":
        record = artifact(study, review["artifact_path"])
        assessment = core.json_read(record)
        if core.digest(record) != review["sha256"]:
            raise ValueError("Changed independent review")
    prior = core.json_read(initial)
    if "competition" in cycle:
        from .competition import validate
        validate(study, cycle, prior)
    result = route(cycle, assessment, prior)
    if "competition" not in cycle:
        result["competition_status"] = "historical_only"
    return dict(result, cycle_sha256=cycle_hash)
