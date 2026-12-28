"""Prepare and audit an evidence-grounded idea cycle, without LLM/API calls.

Validation checks provenance, multi-lane active-work coverage, facet collision
bookkeeping, multi-round revision chains, and immutable bindings — never truth,
novelty, or formal approval. Supports both schema_version 1 (historical) and
schema_version 2 (white-space landscape, active-work anti-scoop lanes, 6-facet
collision audit, anti-triviality, and connected framing-neutral pairwise tradeoffs).
"""
from __future__ import annotations
import argparse
from collections import deque
from datetime import date
import hashlib
import json
from pathlib import Path
import re

from epistat import core, isolation

ROOT = Path(__file__).resolve().parents[1]
CORE_FIELDS = ("title", "population", "estimand", "hypothesis", "mechanism",
               "difference", "baseline", "data_feasibility", "minimal_test", "falsifier")
CANDIDATE_FIELDS = (*CORE_FIELDS, "public_health_value", "decision_reason")
_VALIDATION_SCOPE = "structure, identity, retained candidates, multi-lane active-work bookkeeping, and local content hashes only"
DECISIONS = {"shortlist", "hold", "reject", "duplicate"}
READING_SCOPES = {"metadata_only", "abstract", "scoped_fulltext", "fulltext"}
PROVENANCE_STATES = {"VERIFIED", "UNVERIFIED", "UNKNOWN"}

FACET_KEYS = (
    "problem",
    "population_domain",
    "estimand",
    "assumption_or_failure_mode",
    "method_mechanism",
    "evaluation_regime",
)
REQUIRED_LANES = (
    "peer_reviewed",
    "preprint",
    "registered_protocol",
    "active_code",
    "internal_prior_studies",
)
SEARCH_LANES = frozenset({*REQUIRED_LANES, "multi_lane", "internal_study"})
COLLISION_LANES = frozenset({*REQUIRED_LANES, "internal_study"})
QUERY_ANGLES = frozenset({
    "exact_core",
    "method_domain_stripped",
    "estimand_failure_mode",
    "active_work_scoop",
    "simple_baseline_falsifier",
    "exploratory",
    "targeted_followup",
})
ADVERSARIAL_ANGLES = frozenset({
    "method_domain_stripped",
    "active_work_scoop",
    "estimand_failure_mode",
})
ORIGIN_SIGNAL_KINDS = frozenset({
    "literature_gap",
    "empirical_data_anomaly",
    "protocol_transition",
    "cross_subdiscipline_transfer",
    "assumption_contradiction",
})
SCOOP_RISKS = frozenset({"low_provisional", "moderate", "high", "unknown"})
PIVOT_OPERATORS = frozenset({
    "none",
    "failure_boundary_inversion",
    "cross_domain_assumption_stress",
    "protocol_transition_audit",
    "information_regime_separation",
    "estimand_sharpening",
    "killed_already_solved",
    "killed_high_scoop_risk",
})
COLLISION_SEVERITIES = frozenset({"low", "partial", "high", "direct_overlap"})
ANTI_TRIVIALITY_FLAGS = (
    "not_only_dataset_swap",
    "not_only_routine_combo",
    "not_only_tuning_or_wider_ci",
)
# Normalized (lowercase alpha-only) keys forbidden anywhere in a v2 cycle.
FORBIDDEN_SCORE_KEYS_NORMALIZED = frozenset({
    "noveltyscore",
    "llmnoveltyscore",
    "elorating",
    "ainoveltyscore",
    "originalityscore",
    "noveltysubscore",
    "glickorating",
})

# Known database token -> lanes it can legitimately cover.
DATABASE_LANE_TOKENS = {
    "pubmed": {"peer_reviewed"},
    "medline": {"peer_reviewed"},
    "crossref": {"peer_reviewed"},
    "openalex": {"peer_reviewed", "preprint"},
    "openalex_snowball": {"peer_reviewed", "preprint"},
    "europe_pmc": {"peer_reviewed", "preprint"},
    "europepmc": {"peer_reviewed", "preprint"},
    "arxiv": {"preprint"},
    "medrxiv": {"preprint"},
    "biorxiv": {"preprint"},
    "osf": {"registered_protocol", "preprint"},
    "clinicaltrials": {"registered_protocol"},
    "prospero": {"registered_protocol"},
    "nih_reporter": {"registered_protocol"},
    "nihreporter": {"registered_protocol"},
    "github": {"active_code"},
    "r_universe": {"active_code"},
    "runiverse": {"active_code"},
    "cran": {"active_code"},
    "bioconductor": {"active_code"},
    "local_studies": {"internal_prior_studies"},
    "local_study": {"internal_prior_studies"},
}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_new(path, value, *, overwrite: bool = False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if overwrite and path.exists():
        # The CLI switch refreshes an existing validation report only.
        previous = read_json(path)
        if (not isinstance(previous, dict) or previous.get("scientific_approval") != "none"
                or type(previous.get("ok")) is not bool or not isinstance(previous.get("errors"), list)
                or not isinstance(previous.get("warnings"), list)
                or not (previous.get("kind") == "idea_validation" and previous.get("study") == value["study"]
                        or ("kind" not in previous and "study" not in previous
                            and previous.get("validation_scope") == _VALIDATION_SCOPE))):
            raise ValueError("Overwrite is limited to a validation report from this study")
        core.json_write(path, value)
        return
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def study_directory(project, study):
    if not isinstance(study, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", study):
        raise ValueError("Study must be a directory name")
    project = Path(project).resolve()
    directory = isolation.require_study(project / "studies" / study, project / "studies")
    if not directory.is_dir():
        raise ValueError("Study directory is absent or outside studies/")
    return directory


def prepare(project, study, name, as_of, *, fixed_question=None):
    project = Path(project).resolve()
    directory = study_directory(project, study)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise ValueError("Cycle name must be a simple directory name")
    date.fromisoformat(as_of)
    template = project / "templates/idea_cycle.json"
    methods = project / "config/idea_methods.json"
    registry = project / "config/research_skills.json"
    folder = directory / "protocol/idea_cycles" / name
    isolation.check_io(project, directory, registry, template, methods, output=folder)
    if any(path.resolve() != path for path in (template, methods, registry)):
        raise ValueError("An idea method, registry or template must not redirect")
    expected = {x["path"]: x["sha256"] for x in read_json(registry)["stages"]["idea"]["local_references"]}
    for identity, path in [("config/idea_methods.json", methods), ("templates/idea_cycle.json", template)]:
        if expected.get(identity) != sha256(path):
            raise ValueError("Current method/template does not match registered identity: " + identity)
    cycle = read_json(template)
    cycle.update(study=study, as_of=as_of, execution_status="planned",
                 scientific_review_status="UNVERIFIED")
    if fixed_question is not None:
        from epistat.convergence import _has_evidence
        if not _has_evidence(fixed_question) or "competition" not in cycle:
            raise ValueError("Specify the actual user question on a supported template")
        cycle["competition"].update(mode="fixed", question=fixed_question)
    folder.mkdir(parents=True, exist_ok=False)
    bindings = folder / "bindings"
    bindings.mkdir()
    cycle["method_binding"] = {}
    for key, identity, source in [("registry", "config/research_skills.json", registry),
                                  ("method", "config/idea_methods.json", methods),
                                  ("template", "templates/idea_cycle.json", template)]:
        target = bindings / source.name
        with target.open("xb") as stream:
            stream.write(source.read_bytes())
        cycle["method_binding"][key] = {"identity": identity,
                                        "path": target.relative_to(directory).as_posix(),
                                        "sha256": sha256(target)}
    cycle["baseline_binding"] = None
    write_new(folder / "cycle.json", cycle)
    if "competition" in cycle:
        write_new(bindings / "preparation.json", {"cycle": name, "sha256": sha256(folder / "cycle.json")})
    return folder / "cycle.json"


def _norm_lane(lane: str | None) -> str | None:
    if lane == "internal_study":
        return "internal_prior_studies"
    return lane


def _database_supported_lanes(database: str) -> set[str]:
    """Infer lanes legitimately supported by known database tokens in `search.database`."""
    db_raw = str(database or "").lower()
    normalized_space = re.sub(r"[^a-z0-9]+", " ", db_raw).strip()
    tokens = set(re.findall(r"[a-z0-9_]+", db_raw)) | set(normalized_space.split())
    supported: set[str] = set()
    for token, covered in DATABASE_LANE_TOKENS.items():
        if token in tokens:
            supported.update(covered)
    # Also recognize multi-word display names like 'europe pmc', 'nih reporter', 'r-universe', 'local studies'.
    for phrase, covered in (
        ("europe pmc", {"peer_reviewed", "preprint"}),
        ("nih reporter", {"registered_protocol"}),
        ("r universe", {"active_code"}),
        ("local studies", {"internal_prior_studies"}),
        ("clinical trials", {"registered_protocol"}),
        ("openalex snowball", {"peer_reviewed", "preprint"}),
    ):
        if phrase in normalized_space:
            supported.update(covered)
    return supported


def _search_covers_lane(search: dict, lane: str) -> bool:
    s_lane = _norm_lane(search.get("lane"))
    db_lanes = _database_supported_lanes(search.get("database", ""))
    # When database identifies one or more known sources, enforce that those sources actually support `lane`.
    if db_lanes and lane not in db_lanes:
        return False
    if s_lane == lane:
        return True
    if s_lane == "multi_lane":
        explicit = search.get("covered_lanes")
        if isinstance(explicit, list):
            return lane in {_norm_lane(x) for x in explicit if isinstance(x, str)}
        return lane in db_lanes
    return False


def _revision_chain_matches(ordered_revisions: list[dict], candidate_id: str, field: str, initial_val, final_val) -> bool:
    """Verify either a direct or multi-round sequential before->after revision chain."""
    steps = [
        r for r in ordered_revisions
        if r.get("candidate_id") == candidate_id
        and r.get("field") == field
        and isinstance(r.get("reason"), str) and bool(r["reason"].strip())
        and "before" in r and "after" in r
    ]
    if not steps:
        return False
    # Fast path: single step matches directly.
    if any(r["before"] == initial_val and r["after"] == final_val for r in steps):
        return True
    # Multi-round sequential replay (order-preserving DAG walk from initial_val to final_val).
    reachable = {0}  # indices into values list
    values = [initial_val]
    for step in steps:
        matched_before = any(values[idx] == step["before"] for idx in reachable)
        if matched_before:
            if step["after"] == final_val:
                return True
            values.append(step["after"])
            reachable.add(len(values) - 1)
    return False


def _facet_revision_chain_matches(
    ordered_revisions: list[dict], candidate_id: str, facet_key: str, initial_val, final_val
) -> bool:
    """Support direct, multi-round, and mixed whole-'facets' + dotted 'facets.<fk>' chains."""
    projected: list[dict] = []
    dotted = f"facets.{facet_key}"
    for r in ordered_revisions:
        if r.get("candidate_id") != candidate_id:
            continue
        if not (isinstance(r.get("reason"), str) and bool(r["reason"].strip()) and "before" in r and "after" in r):
            continue
        fld = r.get("field")
        if fld == dotted:
            projected.append(r)
        elif fld == "facets" and isinstance(r.get("before"), dict) and isinstance(r.get("after"), dict):
            if facet_key in r["before"] and facet_key in r["after"]:
                projected.append({
                    "candidate_id": candidate_id,
                    "field": dotted,
                    "before": r["before"][facet_key],
                    "after": r["after"][facet_key],
                    "reason": r["reason"],
                })
    return _revision_chain_matches(projected, candidate_id, dotted, initial_val, final_val)


def _check_reading_source(project, study, observations, binding, original, *, from_scan):
    """Confirm a separately registered original. This is not verification that it was read."""
    from epistat import documents

    registry = study / "literature/attachments.json"
    relevant = [registry, study / "literature/records.json", study / "literature/combined_records.json",
                study / "protocol/evidence_sources.json"]
    for path in relevant:
        isolation.check_io(project, study, path)
        if path.resolve() != path:
            raise ValueError("Redirected reading source registry")
    index = read_json(registry)
    source = binding.get("source_id")
    if (not isinstance(source, str) or not source.strip() or type(index.get("schema_version")) is not int
            or index.get("schema_version") != 1 or not isinstance(index.get("documents"), list)):
        raise ValueError("Reading snapshot requires a registered source")
    digest = binding["sha256"]
    linked = [r for r in index["documents"] if r.get("document_id") == r.get("original_sha256") == digest
              and r.get("source_id") == source]
    if (len(linked) != 1 or linked[0].get("visibility") not in ("study", "public")
            or linked[0].get("format") not in ("pdf", "docx")):
        raise ValueError("Reading snapshot must identify a single registered original")
    link = linked[0]
    root = project / "library" if link["visibility"] == "public" else study / "literature/documents"
    if original != root / "objects" / digest / ("original." + link["format"]):
        raise ValueError("Reading snapshot is not the registered original")
    from epistat.idea_radar import verify_reading_identity

    registered = documents.matching_source_records(study, source)
    verify_reading_identity(observations, registered, allow_original_url=from_scan)


def validate_cycle(project, study, cycle, *, baseline=None):
    project = Path(project).resolve()
    directory = study_directory(project, study)
    errors, warnings = [], []

    def error(message):
        errors.append(message)

    def text(value):
        return isinstance(value, str) and bool(value.strip())

    def in_known(value, known):
        return isinstance(value, str) and value in known

    def array(value, label):
        if not isinstance(value, list):
            error(label + " must be an array")
            return []
        return value

    def objects(value, label):
        records = array(value, label)
        result = []
        for item in records:
            if not isinstance(item, dict):
                error(label + " entries must be objects")
            else:
                result.append(item)
        return result

    def ids(records, label):
        result = {}
        for item in records:
            key = item.get("id")
            if not text(key):
                error(label + " entry needs an id")
            elif key in result:
                error(label + " duplicate id: " + key)
            else:
                result[key] = item
        return result

    def required(item, fields, label):
        for field in fields:
            if not text(item.get(field)):
                error(label + " requires " + field)

    def references(value, known, label, *, nonempty=True):
        refs = array(value, label)
        if nonempty and not refs:
            error(label + " must not be empty")
        for ref in refs:
            if not isinstance(ref, str) or ref not in known:
                error(label + " unknown reference: " + str(ref))
        return refs

    def scoped_snapshot(value, label):
        candidate = directory / value
        try:
            isolation.check_io(project, directory, candidate)
            if candidate.resolve() == candidate:
                return candidate
        except (OSError, ValueError):
            pass
        error(label + " snapshot outside this study or ambiguously linked")
        return None

    def snapshot(item, path_key, label, *, review=False) -> Path | None:
        value, expected = item.get(path_key), item.get("sha256")
        if not text(value) or not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
            error(label + " needs a path and lowercase SHA-256")
            return None
        candidate = scoped_snapshot(value, label)
        if candidate is None:
            return None
        allowed = [directory, project / "library"]
        if review:
            allowed.append(project / "workflow/tasks")
        if not any(candidate.is_relative_to(root) for root in allowed):
            error(label + " snapshot outside this study/public library")
            return None
        if not candidate.is_file():
            error(label + " snapshot missing")
            return None
        if sha256(candidate) != expected:
            error(label + " snapshot hash mismatch")
            return None
        return candidate

    def from_scan(raw):
        # Detect a saved radar response even after its output row was renamed or stripped.
        if raw is None:
            return False
        folder = raw.parent
        roots = [directory, project / "library"]
        for base in (folder, folder.parent) if folder.name == "raw" else (folder,):
            if not any(base.is_relative_to(root) for root in roots):
                continue
            manifest = base / "manifest.json"
            if not manifest.is_file():
                summary = base / "summary.json"
                if summary.is_file() and (base / "records.json").is_file():
                    if scoped_snapshot(summary, "scan summary") is None:
                        return True
                    try:
                        candidate = read_json(summary)
                    except (OSError, ValueError):
                        return True
                    if isinstance(candidate, dict) and "source_reports" in candidate:
                        return True
                continue
            if scoped_snapshot(manifest, "scan manifest") is None:
                return True
            try:
                data = read_json(manifest)
            except (OSError, ValueError):
                return (base / "summary.json").is_file() and (base / "records.json").is_file()
            if isinstance(data, dict) and data.get("kind") in ("idea_radar_scan", "idea_radar_snowball"):
                return True
        return False

    def bound_json(binding, label, *, identity=None):
        if not isinstance(binding, dict):
            error(label + " binding is required")
            return None
        value, expected = binding.get("path"), binding.get("sha256")
        if not text(value) or not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
            error(label + " needs a path and lowercase SHA-256")
            return None
        if identity and binding.get("identity") != identity:
            error(label + " identity mismatch")
            return None
        candidate = scoped_snapshot(value, label)
        if candidate is None:
            return None
        if not candidate.is_relative_to(directory):
            error(label + " must be a fixed snapshot inside this study")
            return None
        if identity and candidate.name != Path(identity).name:
            error(label + " snapshot filename does not match its identity")
            return None
        if not candidate.is_file() or sha256(candidate) != expected:
            error(label + " snapshot missing or hash mismatch")
            return None
        try:
            loaded = read_json(candidate)
            if not isinstance(loaded, dict):
                raise ValueError("not an object")
            return loaded
        except (OSError, ValueError, TypeError) as exc:
            error(label + " is not a readable JSON object: " + str(exc))
            return None

    def check_forbidden_scores_recursive(obj, location="cycle"):
        if isinstance(obj, dict):
            for k, v in obj.items():
                norm = re.sub(r"[^a-z]", "", str(k).lower())
                if norm in FORBIDDEN_SCORE_KEYS_NORMALIZED:
                    error(f"{location}.{k}: opaque model score is prohibited (use explicit prior-art collisions and framing-neutral tradeoffs)")
                check_forbidden_scores_recursive(v, f"{location}.{k}")
        elif isinstance(obj, list):
            for idx, v in enumerate(obj):
                check_forbidden_scores_recursive(v, f"{location}[{idx}]")

    if not isinstance(cycle, dict):
        return {"ok": False, "errors": ["cycle must be an object"], "warnings": [], "scientific_approval": "none"}
    schema_version = cycle.get("schema_version")
    if type(schema_version) is not int or schema_version not in (1, 2):
        error("schema_version must be 1 or 2")
    is_v2 = schema_version == 2
    if cycle.get("study") != study:
        error("cycle study identity mismatch")
    if cycle.get("scientific_review_status") != "UNVERIFIED":
        error("structure validation cannot grant scientific approval; status must remain UNVERIFIED")
    if not in_known(cycle.get("execution_status"), {"planned", "completed"}):
        error("execution_status must be planned or completed")
    cutoff = None
    try:
        cutoff = date.fromisoformat(cycle.get("as_of", ""))
    except (ValueError, TypeError):
        error("as_of must be an ISO date")
    complete = cycle.get("execution_status") == "completed"

    binding = cycle.get("method_binding")
    if not isinstance(binding, dict):
        error("method_binding is required for planned and completed cycles")
    else:
        identity_map = {"registry": "config/research_skills.json", "method": "config/idea_methods.json",
                        "template": "templates/idea_cycle.json"}
        bound = {key: bound_json(binding.get(key), "method_binding." + key, identity=identity)
                 for key, identity in identity_map.items()}
        if bound["registry"] is not None:
            try:
                refs = bound["registry"]["stages"]["idea"]["local_references"]
                expected = {x["path"]: x["sha256"] for x in refs}
                if len(expected) != len(refs):
                    raise ValueError("duplicate registered references")
                for key in ("method", "template"):
                    if not isinstance(binding.get(key), dict) or expected.get(identity_map[key]) != binding[key].get("sha256"):
                        error("method_binding." + key + " differs from fixed registry fingerprint")
            except (KeyError, TypeError, ValueError):
                error("method_binding.registry lacks valid idea method/template registrations")
        if bound["method"] is not None:
            mv = bound["method"].get("schema_version")
            if type(mv) is not int or mv not in (1, 2) or bound["method"].get("execution_mode") != "native_method_adaptation":
                error("method_binding.method is not the registered method document type")
            elif is_v2 and mv != 2:
                error("schema_version 2 cycle requires a schema_version 2 bound method document")
        if bound["template"] is not None:
            tv = bound["template"].get("schema_version")
            if type(tv) is not int or tv not in (1, 2) or bound["template"].get("scientific_review_status") != "UNVERIFIED":
                error("method_binding.template is not an unverified idea-cycle template")
            elif is_v2 and tv != 2:
                error("schema_version 2 cycle requires a schema_version 2 bound template")

    previous_format = not (isinstance(binding, dict) and isinstance(bound.get("template"), dict)
                           and "competition" in bound["template"])
    if not previous_format and "competition" not in cycle:
        error("Current template requires independent competition")
    if previous_format and "competition" in cycle:
        error("Prepare a new competition-enabled cycle, do not relabel old records")
    supplied_baseline = baseline
    frozen_baseline = None
    if complete or cycle.get("baseline_binding") is not None:
        frozen_baseline = bound_json(cycle.get("baseline_binding"), "baseline_binding")
        if frozen_baseline is not None:
            if frozen_baseline.get("execution_status") != "planned":
                error("baseline_binding must identify an initial planned pool, not a completed/self result")
            if not frozen_baseline.get("candidates") or not frozen_baseline.get("initial_candidate_ids"):
                error("baseline_binding must contain a nonempty frozen candidate pool")
            if frozen_baseline.get("baseline_binding") is not None:
                error("baseline_binding must identify the initial pool, not a later bound revision")
            if is_v2 and frozen_baseline.get("schema_version") != 2:
                error("schema_version 2 cycle requires a schema_version 2 frozen baseline_binding")
            if supplied_baseline is not None and supplied_baseline != frozen_baseline:
                error("Supplied baseline differs from the hash-bound initial pool")
        baseline = frozen_baseline
    elif supplied_baseline is not None:
        error("A supplied baseline requires baseline_binding; unbound objects are not trusted")
        baseline = None

    evidence = ids(objects(cycle.get("evidence", []), "evidence"), "evidence")
    searches = ids(objects(cycle.get("searches", []), "searches"), "searches")
    candidates = ids(objects(cycle.get("candidates", []), "candidates"), "candidates")
    chains = ids(objects(cycle.get("evolution_chains", []), "evolution_chains"), "evolution_chains")
    iterations = objects(cycle.get("iterations", []), "iterations")
    initial = array(cycle.get("initial_candidate_ids", []), "initial_candidate_ids")
    if any(not isinstance(key, str) for key in initial):
        error("initial_candidate_ids must contain strings")
    elif len(set(initial)) != len(initial):
        error("initial_candidate_ids has duplicates")
    for key in initial:
        if isinstance(key, str) and key not in candidates:
            error("Initial candidate was dropped: " + key)

    if is_v2:
        check_forbidden_scores_recursive(cycle, "cycle")

    for key, item in candidates.items():
        if not in_known(item.get("novelty_status"), {"PROVISIONAL", "UNKNOWN"}):
            error(key + ": unsupported novelty status; use PROVISIONAL or UNKNOWN")
        if not previous_format and key.strip().casefold() == "tie":
            error("Reserved comparison keyword cannot identify a candidate: tie")
        pending = not complete and not previous_format and item.get("decision") == "investigate"
        if not pending and not in_known(item.get("decision"), DECISIONS):
            error(key + ": invalid decision")
        if complete:
            required(item, CANDIDATE_FIELDS, key)
            references(item.get("evidence_ids", []), evidence, key + ".evidence_ids")
            references(item.get("closest_evidence_ids", []), evidence, key + ".closest_evidence_ids")
            if not array(item.get("limitations", []), key + ".limitations"):
                error(key + ": limitations/uncertainties must be explicit")
        if item.get("decision") == "duplicate":
            target = item.get("duplicate_of")
            if not in_known(target, candidates) or target == key:
                error(key + ": duplicate_of must name another retained candidate")

    # Reject cycles among duplicate labels, which could hide every substantive idea.
    for key, item in candidates.items():
        seen, current = {key}, item
        while current.get("decision") == "duplicate":
            target = current.get("duplicate_of")
            if not in_known(target, candidates):
                break
            if target in seen:
                error(key + ": cyclic duplicate mapping")
                break
            seen.add(target)
            current = candidates[target]

    lanes_covered = []
    if complete:
        if not candidates or not initial:
            error("Completed cycle must retain its initial candidate register")
        if not evidence or not searches or not chains or not iterations:
            error("Completed cycle needs evidence, searches, evolution chains and gap-driven iterations")
        evidence_files = {}
        internal_ids = set()
        for key, item in evidence.items():
            required(item, ("title", "url", "publication_type", "source_location", "supported_claim"), key)
            yr = item.get("year")
            if yr is None and is_v2 and text(item.get("year_gap")):
                pass  # Undated registrations/docs keep missing dates unknown rather than fabricated.
            elif type(yr) is not int or yr < 1800:
                error(key + ": year must be an integer >= 1800" + (" (or null with explicit year_gap)" if is_v2 else ""))
            elif cutoff and yr > cutoff.year:
                error(key + ": source is later than search cutoff")
            if not (text(item.get("doi")) or text(item.get("pmid")) or text(item.get("identifier_gap"))):
                error(key + ": missing DOI/PMID needs identifier_gap")
            if not in_known(item.get("metadata_status"), PROVENANCE_STATES):
                error(key + ": invalid metadata_status")
            if not in_known(item.get("reading_scope"), READING_SCOPES):
                error(key + ": invalid reading_scope")
            if text(item.get("source_location")) and item["source_location"].strip().upper().startswith("UNREAD_METADATA_DRAFT"):
                error(key + ": source_location still contains an unread metadata draft placeholder; inspect the source and record the actual location")
            if item.get("reading_scope") == "metadata_only":
                warnings.append(key + ": metadata cannot support substantive scientific claims")
            if is_v2 and not in_known(item.get("lane"), COLLISION_LANES):
                error(key + ": schema_version 2 evidence requires a valid lane in " + ", ".join(sorted(COLLISION_LANES)))
            if (str(item.get("url", "")).strip().casefold().startswith("local-project:")
                    or item.get("publication_type") in ("internal_protocol_note", "internal_idea_candidate")):
                if not in_known(item.get("lane"), {"internal_prior_studies", "internal_study"}):
                    error(key + ": internal study material is not external literature")
            if in_known(item.get("lane"), {"internal_prior_studies", "internal_study"}):
                internal_ids.add(key)
            candidate = directory / item["snapshot_path"] if text(item.get("snapshot_path")) else None
            if candidate is not None and key not in internal_ids:
                role = (isolation.normalized_parts(candidate.relative_to(directory).parts)
                        if candidate.is_relative_to(directory) else ())
                if (candidate.name.casefold() in {"summary.json", "manifest.json"}
                        or (role and role[0] in {"manuscript", "manuscripts", "protocol", "workflow", "runs",
                                                 "analysis", "data", "results", "reports", "exports", "config"})):
                    error(key + ": external evidence snapshot cannot be a draft, protocol, result or scan summary")
                    continue
            actual = snapshot(item, "snapshot_path", key)
            if actual is not None:
                evidence_files[key] = (actual, item["sha256"])

        scan_cache = {}
        source_bindings = {}
        matched_records = {}
        for key, item in searches.items():
            required(item, ("date", "query", "database"), key)
            raw = snapshot(item, "raw_path", key)
            result_ids = references(item.get("result_evidence_ids", []), evidence, key + ".results", nonempty=False)
            try:
                search_date = date.fromisoformat(item.get("date", ""))
            except (ValueError, TypeError):
                search_date = None
                error(key + ": date must be ISO")
            if item.get("status") == "failed" and result_ids:
                error(key + ": failed searches cannot supply results")
            # The day the archive was searched can follow its publication cutoff.
            # Only a dated source snapshot permits a retrospective search.
            retrospective = bool(cutoff and search_date and search_date > cutoff)
            if item.get("date_gap"):
                error(key + ": unresolved search date")
            if (retrospective or any(name in item for name in ("as_of", "scan_summary", "date_gap"))
                    or from_scan(raw)):
                try:
                    coverage = date.fromisoformat(item.get("as_of"))
                    if (cutoff and coverage > cutoff) or (search_date and coverage > search_date):
                        error(key + ": coverage extends beyond the cycle or actual search date")
                except (ValueError, TypeError):
                    error(key + ": invalid or missing coverage date")
                binding = item.get("scan_summary")
                if not isinstance(binding, dict):
                    error(key + ": a dated scan summary is required for separate coverage and search dates")
                else:
                    summary = snapshot(binding, "path", key + ".scan_summary")
                    if summary is not None and raw is not None:
                        from epistat.idea_radar import verify_scan_search

                        hits = [evidence[ref] for ref in result_ids if isinstance(ref, str) and ref in evidence]
                        try:
                            sources = verify_scan_search(summary, raw, item, hits, cache=scan_cache,
                                                         matched_records=matched_records)
                            for ref, files in sources.items():
                                source_bindings.setdefault(ref, set()).update(files)
                        except (OSError, AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
                            error(key + ": invalid scan binding: " + str(exc))
            if not in_known(item.get("status"), {"complete", "partial", "failed"}):
                error(key + ": invalid search status")
            gaps = array(item.get("gaps", []), key + ".gaps")
            if in_known(item.get("status"), {"partial", "failed"}) and not gaps:
                error(key + ": incomplete/failed searches must explain gaps")
            if is_v2:
                if "lane" in item and item["lane"] is not None and not in_known(item["lane"], SEARCH_LANES):
                    error(key + ": invalid search lane")
                if "query_angle" in item and item["query_angle"] is not None and not in_known(item["query_angle"], QUERY_ANGLES):
                    error(key + ": invalid query_angle")
                if "covered_lanes" in item and item["covered_lanes"] is not None:
                    cl = array(item["covered_lanes"], key + ".covered_lanes")
                    if any(not isinstance(x, str) or _norm_lane(x) not in REQUIRED_LANES for x in cl):
                        error(key + ": covered_lanes contains unknown lane")

        # One real article can be linked by several searches. Only the union of those
        # matching, verified source responses can be its retained discovery snapshot.
        for key, actual in evidence_files.items():
            hit = evidence[key]
            imported = key in source_bindings or hit.get("origin") == "idea_radar" or from_scan(actual[0])
            if imported and actual not in source_bindings.get(key, set()):
                error(key + ": evidence snapshot is not linked to a matching retained scan response")
            if key in matched_records:
                from epistat.idea_radar import verify_scan_identity

                try:
                    verify_scan_identity(hit, matched_records[key])
                except (AttributeError, KeyError, TypeError, ValueError) as exc:
                    error(key + ": inconsistent scan identifiers: " + str(exc))
            reading = hit.get("reading_snapshot")
            needs_original = (imported and key not in internal_ids and
                              (hit.get("reading_scope") in ("scoped_fulltext", "fulltext") or hit.get("fulltext_read")))
            if needs_original or reading is not None:
                if not isinstance(reading, dict):
                    error(key + ": missing separately registered reading snapshot")
                    continue
                original = snapshot(reading, "path", key + ".reading_snapshot")
                if original is not None:
                    try:
                        # The draft may omit identifiers or use a different access URL. Imported
                        # readings must bind directly to the observations retained by the scanner.
                        observations = matched_records.get(key, []) if imported else [hit]
                        _check_reading_source(project, directory, observations, reading, original, from_scan=imported)
                    except (OSError, KeyError, AttributeError, ValueError, TypeError) as exc:
                        error(key + ": invalid reading snapshot: " + str(exc))

        for key, item in chains.items():
            required(item, ("progression", "remaining_gap"), key)
            references(item.get("evidence_ids", []), evidence, key + ".evidence_ids")

        for i, item in enumerate(iterations):
            label = "iteration " + str(i + 1)
            required(item, ("knowledge_gap", "change"), label)
            if type(item.get("round")) is not int or item["round"] < 1:
                error(label + ": round must be positive integer")
            references(item.get("search_ids", []), searches, label + ".search_ids")
            references(item.get("candidate_ids", []), candidates, label + ".candidate_ids")
            if "revisions" in item and item["revisions"] is not None:
                array(item["revisions"], label + ".revisions")
            if "additions" in item and item["additions"] is not None:
                array(item["additions"], label + ".additions")

        review = cycle.get("independent_review", {})
        if not isinstance(review, dict) or not in_known(review.get("status"), {"completed", "not_performed", "pending"}):
            error("independent_review status must be completed, pending or not_performed")
        elif review.get("status") == "completed":
            required(review, ("reviewer",), "independent_review")
            snapshot(review, "artifact_path", "independent_review", review=True)
        else:
            warnings.append("Independent review is not completed; structure validity is not acceptance")

        # Schema v2 anti-duplication & active-work structural checks
        if is_v2:
            # 1. Pre-ideation landscape scan (crowding + white space + verified scan artifacts)
            landscape = cycle.get("landscape_scan")
            if not isinstance(landscape, dict):
                error("landscape_scan object is required in schema_version 2")
            else:
                crowded = array(landscape.get("crowded_zones"), "landscape_scan.crowded_zones")
                if not crowded or any(not text(z) for z in crowded):
                    error("landscape_scan.crowded_zones must list nonempty saturated/crowded zones to avoid")
                whitespaces = array(landscape.get("white_space_hypotheses"), "landscape_scan.white_space_hypotheses")
                if not whitespaces or any(not text(w) for w in whitespaces):
                    error("landscape_scan.white_space_hypotheses must list nonempty structural white-space hypotheses")
                anomalies = array(landscape.get("empirical_anomalies", []), "landscape_scan.empirical_anomalies")
                if not anomalies:
                    warnings.append("landscape_scan.empirical_anomalies is empty; consider pairing literature gaps with real data/protocol diagnostics")
                elif any(not text(a) for a in anomalies):
                    error("landscape_scan.empirical_anomalies entries must be nonempty strings")
                scan_arts = objects(landscape.get("scan_artifacts"), "landscape_scan.scan_artifacts")
                if not scan_arts:
                    error("landscape_scan.scan_artifacts must bind at least one landscape scan file")
                for idx, art in enumerate(scan_arts, start=1):
                    snap = snapshot(art, "path", f"landscape_scan.scan_artifacts[{idx}]")
                    if snap is not None:
                        if snap.stat().st_size == 0:
                            error(f"landscape_scan.scan_artifacts[{idx}] cannot be an empty file")
                        elif snap.suffix.lower() == ".json":
                            try:
                                parsed = read_json(snap)
                                if not isinstance(parsed, (dict, list)) or not parsed:
                                    error(f"landscape_scan.scan_artifacts[{idx}] must be a nonempty JSON object/array")
                            except (OSError, ValueError, TypeError) as exc:
                                error(f"landscape_scan.scan_artifacts[{idx}] invalid JSON: {exc}")

            # 2. Multi-lane active-work coverage (strict lane match + non-failed search required!)
            lane_cov = cycle.get("lane_coverage")
            if not isinstance(lane_cov, dict):
                error("lane_coverage object is required in schema_version 2")
            else:
                active_searched = 0
                for lane in REQUIRED_LANES:
                    entry = lane_cov.get(lane)
                    if not isinstance(entry, dict):
                        error(f"lane_coverage.{lane} is required")
                        continue
                    sids = references(entry.get("search_ids", []), searches, f"lane_coverage.{lane}.search_ids", nonempty=False)
                    gap_reason = entry.get("gap_reason")
                    valid_lane_sids = []
                    for sid in sids:
                        if not in_known(sid, searches):
                            continue
                        s_obj = searches[sid]
                        if s_obj.get("status") == "failed":
                            error(f"lane_coverage.{lane}: failed search '{sid}' cannot count as lane coverage; record a gap_reason instead")
                            continue
                        if not _search_covers_lane(s_obj, lane):
                            error(f"lane_coverage.{lane}: search '{sid}' (lane={s_obj.get('lane')}, database={s_obj.get('database')}) does not cover lane '{lane}'")
                            continue
                        valid_lane_sids.append(sid)
                    if not valid_lane_sids and not text(gap_reason):
                        error(f"lane_coverage.{lane} requires valid non-failed lane-matched search_ids or an explicit gap_reason")
                    if valid_lane_sids:
                        lanes_covered.append(lane)
                        if lane in {"preprint", "registered_protocol", "active_code"}:
                            active_searched += 1
                if active_searched == 0:
                    warnings.append("No active-work lane (preprint/registered_protocol/active_code) has valid linked search_ids; scoop risk remains unassessed")

            # 3. Non-failed adversarial query-angle coverage (prevent dataset-tunnel-vision searches)
            if not any(
                in_known(s.get("query_angle"), ADVERSARIAL_ANGLES) and in_known(s.get("status"), {"complete", "partial"})
                for s in searches.values()
            ):
                error("Completed v2 cycle requires at least one non-failed adversarial search (query_angle in method_domain_stripped, active_work_scoop, or estimand_failure_mode)")

            # 4. Candidate v2 facet, origin signal, scoop risk, anti-triviality, and collision checks
            shortlisted_ids = []
            for key, item in candidates.items():
                decision = item.get("decision")
                if decision == "shortlist":
                    shortlisted_ids.append(key)
                facets = item.get("facets")
                if not isinstance(facets, dict):
                    error(key + ": facets object is required in schema_version 2")
                else:
                    for fk in FACET_KEYS:
                        if not text(facets.get(fk)):
                            error(f"{key}.facets requires nonempty {fk}")
                origin = item.get("origin_signal")
                if not isinstance(origin, dict):
                    error(key + ": origin_signal object is required in schema_version 2")
                else:
                    if not in_known(origin.get("kind"), ORIGIN_SIGNAL_KINDS):
                        error(key + ": invalid origin_signal.kind")
                    if not text(origin.get("detail")):
                        error(key + ": origin_signal.detail is required")
                sr = item.get("scoop_risk")
                if not in_known(sr, SCOOP_RISKS):
                    error(key + ": scoop_risk must be low_provisional, moderate, high, or unknown")
                if not text(item.get("scoop_risk_basis")):
                    error(key + ": scoop_risk_basis is required")
                po = item.get("pivot_operator")
                if not in_known(po, PIVOT_OPERATORS):
                    error(key + ": invalid pivot_operator")

                if decision == "shortlist":
                    if sr == "high":
                        error(key + ": cannot shortlist a candidate with scoop_risk='high'; kill, hold, or pivot first")
                    if in_known(po, {"killed_already_solved", "killed_high_scoop_risk"}):
                        error(key + ": shortlisted candidate cannot carry a killed pivot_operator")

                anti = item.get("anti_triviality")
                if decision == "shortlist" or anti is not None:
                    if not isinstance(anti, dict):
                        error(key + ": anti_triviality object is required")
                    else:
                        for flag in ANTI_TRIVIALITY_FLAGS:
                            val = anti.get(flag)
                            if type(val) is not bool:
                                error(f"{key}.anti_triviality.{flag} must be Boolean")
                            elif decision == "shortlist" and val is not True:
                                error(f"{key}.anti_triviality.{flag} must be true to shortlist")
                        if not text(anti.get("justification")):
                            error(key + ": anti_triviality.justification is required")

                collisions = objects(item.get("prior_art_collisions", []), key + ".prior_art_collisions")
                if in_known(decision, {"shortlist", "hold"}) and not collisions:
                    error(key + ": shortlist/hold candidate requires at least one prior_art_collisions record")
                for cidx, col in enumerate(collisions, start=1):
                    clabel = f"{key}.prior_art_collisions[{cidx}]"
                    ev_id = col.get("evidence_id")
                    if not in_known(ev_id, evidence):
                        error(clabel + ": unknown evidence_id")
                    col_lane = col.get("lane")
                    if not in_known(col_lane, COLLISION_LANES):
                        error(clabel + ": invalid lane")
                    elif in_known(ev_id, evidence) and in_known(evidence[ev_id].get("lane"), COLLISION_LANES):
                        if _norm_lane(col_lane) != _norm_lane(evidence[ev_id]["lane"]):
                            error(f"{clabel}: collision lane '{col_lane}' mismatches evidence {ev_id} lane '{evidence[ev_id]['lane']}'")
                    cfacets = array(col.get("colliding_facets"), clabel + ".colliding_facets")
                    if not cfacets or any(not in_known(f, FACET_KEYS) for f in cfacets):
                        error(clabel + ": colliding_facets must be a nonempty subset of the 6 facet keys")
                    elif len(set(cfacets)) != len(cfacets):
                        error(clabel + ": colliding_facets contains duplicates")
                    if not text(col.get("non_colliding_residual")):
                        error(clabel + ": non_colliding_residual is required")
                    sev = col.get("collision_severity")
                    if not in_known(sev, COLLISION_SEVERITIES):
                        error(clabel + ": invalid collision_severity")
                    elif decision == "shortlist":
                        if sev == "direct_overlap":
                            error(clabel + ": cannot shortlist candidate with direct_overlap collision")
                        elif sev == "high" and po == "none":
                            error(clabel + ": high collision severity requires an explicit non-'none' pivot_operator to shortlist")

            # 5. Local overlap audit snapshot binding & content verification
            overlap = cycle.get("overlap_audit")
            if not isinstance(overlap, dict) or not in_known(overlap.get("status"), {"completed", "not_performed", "pending"}):
                error("overlap_audit status must be completed, pending, or not_performed in schema_version 2")
            elif overlap.get("status") == "completed":
                ov_path = snapshot(overlap, "artifact_path", "overlap_audit", review=True)
                if ov_path is not None:
                    try:
                        ov_doc = read_json(ov_path)
                        if not isinstance(ov_doc, dict) or ov_doc.get("kind") != "idea_overlap_audit":
                            error("overlap_audit artifact must be an epistat radar check-overlap JSON (kind='idea_overlap_audit')")
                        elif not re.fullmatch(r"[a-f0-9]{64}", str(ov_doc.get("candidates_sha256", ""))):
                            error("overlap_audit artifact missing valid candidates_sha256")
                        elif not isinstance(ov_doc.get("scan_bindings"), list) or not ov_doc["scan_bindings"]:
                            error("overlap_audit artifact must contain nonempty scan_bindings")
                        elif not isinstance(ov_doc.get("candidate_reports"), list) or not ov_doc["candidate_reports"]:
                            error("overlap_audit artifact must contain nonempty candidate_reports")
                        else:
                            audited_ids = {
                                r.get("candidate_id")
                                for r in ov_doc["candidate_reports"]
                                if isinstance(r, dict) and isinstance(r.get("candidate_id"), str)
                            }
                            active_cands = [
                                cid for cid, cobj in candidates.items()
                                if cobj.get("decision") in {"shortlist", "hold"}
                            ]
                            missing_audited = sorted(set(active_cands) - audited_ids)
                            if missing_audited:
                                error("overlap_audit artifact omits shortlist/hold candidate(s): " + ", ".join(missing_audited))
                    except (OSError, ValueError, TypeError) as exc:
                        error("overlap_audit artifact is not a readable JSON object: " + str(exc))
            else:
                if not text(overlap.get("gap_reason")):
                    error("overlap_audit with status pending/not_performed requires an explicit gap_reason")
                warnings.append("Local facet/proximity overlap_audit is not completed; run epistat radar check-overlap")

            # 6. Connected, duplicate-free, framing-neutral pairwise tradeoff comparisons (when >=2 shortlisted)
            comparisons = objects(cycle.get("pairwise_comparisons", []), "pairwise_comparisons")
            shortlisted_set = set(shortlisted_ids)
            adj: dict[str, set[str]] = {cid: set() for cid in shortlisted_set}
            seen_pairs: set[frozenset[str]] = set()
            for pidx, pair in enumerate(comparisons, start=1):
                plabel = f"pairwise_comparisons[{pidx}]"
                ca, cb = pair.get("candidate_a"), pair.get("candidate_b")
                if not isinstance(ca, str) or ca not in candidates or not isinstance(cb, str) or cb not in candidates or ca == cb:
                    error(plabel + ": candidate_a and candidate_b must be distinct valid candidate IDs")
                else:
                    pair_key = frozenset((ca, cb))
                    if pair_key in seen_pairs:
                        error(plabel + f": duplicate pairwise comparison for ({ca}, {cb})")
                    seen_pairs.add(pair_key)
                    if not in_known(pair.get("winner_or_tie"), {ca, cb, "tie"}):
                        error(plabel + ": winner_or_tie must be candidate_a, candidate_b, or 'tie'")
                    if ca in shortlisted_set and cb in shortlisted_set:
                        adj[ca].add(cb)
                        adj[cb].add(ca)
                dims = array(pair.get("compared_dimensions"), plabel + ".compared_dimensions")
                if not dims or any(not text(d) for d in dims):
                    error(plabel + ": compared_dimensions must be a nonempty array of strings")
                swapped = pair.get("swapped_order_checked")
                if type(swapped) is not bool:
                    error(plabel + ": swapped_order_checked must be Boolean")
                elif swapped is False:
                    warnings.append(plabel + ": swapped_order_checked is false; pairwise judgments are sensitive to order/framing (novelty-eval)")
                if not text(pair.get("reason")):
                    error(plabel + ": reason is required")
            if len(shortlisted_set) >= 2:
                if not comparisons:
                    error("Completed v2 cycle with >=2 shortlisted candidates requires framing-neutral pairwise_comparisons")
                else:
                    # Verify the shortlisted comparison graph is fully connected via BFS.
                    start_node = next(iter(shortlisted_set))
                    visited = {start_node}
                    queue = deque([start_node])
                    while queue:
                        curr = queue.popleft()
                        for nxt in adj[curr]:
                            if nxt not in visited:
                                visited.add(nxt)
                                queue.append(nxt)
                    unreached = sorted(shortlisted_set - visited)
                    if unreached:
                        error("Shortlisted pairwise_comparisons graph is disconnected; missing comparisons linking: " + ", ".join(unreached))
    else:
        warnings.append("Planned packet only; no search, candidate screening or science is certified")

    if baseline is not None:
        if not isinstance(baseline, dict) or baseline.get("study") != study:
            error("baseline study identity mismatch")
        else:
            before_candidates = ids(objects(baseline.get("candidates", []), "baseline candidates"), "baseline candidates")
            before_ids = baseline.get("initial_candidate_ids", list(before_candidates))
            if (
                not isinstance(before_ids, list)
                or any(not isinstance(x, str) for x in before_ids)
                or any(not isinstance(x, str) for x in initial)
                or set(before_ids) != set(initial)
            ):
                error("initial candidate register changed from baseline")
            # In v2, reject field-stripped skeleton baselines that could silently bypass revision tracking.
            if is_v2 and complete:
                for bkey, bitem in before_candidates.items():
                    for field in CORE_FIELDS:
                        if not text(bitem.get(field)):
                            error(f"baseline {bkey}: schema_version 2 baseline requires nonempty {field}")
                    bfacets = bitem.get("facets")
                    if not isinstance(bfacets, dict) or any(not text(bfacets.get(fk)) for fk in FACET_KEYS):
                        error(f"baseline {bkey}: schema_version 2 baseline requires all 6 nonempty facets")

            ordered_iterations = sorted(
                enumerate(iterations),
                key=lambda pair: (pair[1].get("round") if type(pair[1].get("round")) is int else 0, pair[0]),
            )
            revisions = [
                r
                for _, item in ordered_iterations
                for r in (item.get("revisions") if isinstance(item.get("revisions"), list) else [])
                if isinstance(r, dict)
            ]
            additions = [
                (item, r)
                for _, item in ordered_iterations
                for r in (item.get("additions") if isinstance(item.get("additions"), list) else [])
                if isinstance(r, dict)
            ]
            for key in set(candidates) - set(before_candidates):
                matches = [(item, addition) for item, addition in additions if addition.get("candidate_id") == key]
                valid = False
                for item, addition in matches:
                    query_ids, source_ids = addition.get("search_ids"), addition.get("evidence_ids")
                    item_cands = item.get("candidate_ids") if isinstance(item.get("candidate_ids"), list) else []
                    item_searches = item.get("search_ids") if isinstance(item.get("search_ids"), list) else []
                    cand_evs = candidates[key].get("evidence_ids") if isinstance(candidates[key].get("evidence_ids"), list) else []
                    if (text(addition.get("reason")) and key in item_cands
                            and isinstance(query_ids, list) and query_ids and isinstance(source_ids, list) and source_ids
                            and all(isinstance(q, str) and q in searches and q in item_searches for q in query_ids)
                            and all(isinstance(e, str) and e in evidence and e in cand_evs for e in source_ids)
                            and all(any(
                                e in (searches[q].get("result_evidence_ids") if isinstance(searches[q].get("result_evidence_ids"), list) else [])
                                for q in query_ids
                            ) for e in source_ids)):
                        valid = True
                if not valid:
                    error(key + ": new candidate lacks an explicit addition with reason and linked search/evidence")

            for key, before in before_candidates.items():
                if key not in candidates:
                    error("Baseline candidate was dropped: " + key)
                    continue
                for field in CORE_FIELDS:
                    if field in before and before[field] != candidates[key].get(field):
                        if not _revision_chain_matches(revisions, key, field, before[field], candidates[key].get(field)):
                            error(key + "." + field + ": changed without exact before/after revision record")
                if is_v2 and isinstance(before.get("facets"), dict) and before.get("facets") != candidates[key].get("facets"):
                    if not _revision_chain_matches(revisions, key, "facets", before["facets"], candidates[key].get("facets")):
                        after_facets = candidates[key].get("facets") if isinstance(candidates[key].get("facets"), dict) else {}
                        for fk in FACET_KEYS:
                            if fk in before["facets"] and before["facets"].get(fk) != after_facets.get(fk):
                                if not _facet_revision_chain_matches(revisions, key, fk, before["facets"].get(fk), after_facets.get(fk)):
                                    error(f"{key}.facets.{fk}: changed without exact before/after revision record")

    if complete and not previous_format and not errors:
        from epistat import competition
        try:
            competition.validate(directory, cycle, baseline)
        except (ValueError, TypeError, KeyError, OSError, AttributeError, IndexError) as exc:
            error("Invalid competition evidence: " + str(exc))

    return {
        "ok": not errors,
        "schema_version": schema_version,
        "errors": errors,
        "warnings": warnings,
        "counts": {
            "candidates": len(candidates),
            "shortlist": sum(x.get("decision") == "shortlist" for x in candidates.values()),
            "rejected": sum(x.get("decision") in {"reject", "duplicate"} for x in candidates.values()),
            "evidence": len(evidence),
            "searches": len(searches),
            "lanes_covered": lanes_covered,
        },
        "scientific_approval": "none",
        "validation_scope": _VALIDATION_SCOPE,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("prepare")
    start.add_argument("--study", required=True)
    start.add_argument("--name", required=True)
    start.add_argument("--as-of", required=True)
    start.add_argument("--fixed-question", help="Exact user-specified question only. Omit for autonomous discovery.")
    check = sub.add_parser("validate")
    check.add_argument("--study", required=True)
    check.add_argument("--input", required=True)
    check.add_argument("--baseline")
    check.add_argument("--output")
    check.add_argument("--overwrite", action="store_true", help="Replace existing --output validation report")
    args = parser.parse_args()
    try:
        # Preparing immutable bindings is a dedicated operation. Reports are generic outputs.
        with isolation.research_command(ROOT, generic=args.command == "validate"):
            directory = study_directory(ROOT, args.study)
            isolation.bind_study(directory)
            if args.command == "prepare":
                result = {"packet": str(prepare(ROOT, args.study, args.name, args.as_of, fixed_question=args.fixed_question)),
                          "execution_status": "planned", "scientific_review_status": "UNVERIFIED"}
            else:
                isolation.check_io(ROOT, directory, args.input, args.baseline, output=args.output)
                result = validate_cycle(ROOT, args.study, read_json(args.input),
                                        baseline=read_json(args.baseline) if args.baseline else None)
                result.update(kind="idea_validation", study=args.study)
                if args.output:
                    write_new(args.output, result, overwrite=args.overwrite)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0 if result.get("ok", True) else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
