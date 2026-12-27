"""Study-local reminders. Only canonical method templates may be used by a runner.

Stored errors, prose, tags and identifiers are not policy or evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from . import core, isolation

# Sanitizer patterns to strip dataset-specific answer values while keeping statistical concepts (df, 95%, 1.96, p<0.05)
TEMPLATES = {
    "EPI_PREFILTER_SURVEY": "Always build svydesign() on the complete sample frame before calling survey::subset(); never pre-filter rows before svydesign().",
    "EPI_UNWEIGHTED_ON_SURVEY": "Use survey::svyglm() / survey::svymean() instead of unweighted lm()/glm() when complex survey weights and strata exist.",
    "INVALID_CI_ORDER": "Verify confidence interval ordering (ci_low < estimate < ci_high) using finite-df t quantile before writing output JSON.",
    "ESTIMATE_OUTSIDE_CI": "Ensure point estimate and confidence bounds share identical scale (e.g., both exponentiated HR/OR or both log scale).",
    "NON_CONVERGENCE": "Check predictor scaling, sparse strata, and model convergence warnings; narrow covariates or use pre-specified fallback if separation occurs.",
    "QUASI_SEPARATION": "Inspect cross-tabulated cell counts before fitting logistic/Cox regression to prevent quasi-complete separation.",
    "NON_FINITE_NUMBER": "Exclude NA/NaN values cleanly inside estimators (e.g., na.rm=TRUE) and guard against zero denominators before emitting JSON.",
    "SANDBOX_ERROR": "Recheck the analysis against the field dictionary and inspect execution errors.",
    "BLIND_FEEDBACK": "Verify the estimand, analytic denominator and supporting evidence in the independent review.",
    "BRANCH": "Compare primary and sensitivity analyses. Carry limitations of the selected branch into the brief.",
    "FEASIBILITY": "Verify eligibility, timing and sample support before launching an analysis.",
}

SAFE_NUMERIC_TOKENS = frozenset({"95", "95%", "90", "99", "0.05", "0.01", "1.96", "0", "1", "2"})
DECIMAL_VALUE_RE = re.compile(r"\b\d+\.\d{2,}\b%?")
RECORD_ID_RE = re.compile(r"\b(?:SC|MC|SET|SEQN|MTM|ID)[-_]?\d{2,}\b", re.IGNORECASE)
EXACT_PCT_RE = re.compile(r"\b\d{1,2}\.\d+%")


def sanitize_lesson_text(text: str) -> str:
    """Best effort display redaction. Prompt retrieval uses the fixed rule list only."""
    cleaned = RECORD_ID_RE.sub("<RECORD_ID>", str(text or "").strip())

    def _mask_decimal(m: re.Match[str]) -> str:
        tok = m.group(0)
        if tok in SAFE_NUMERIC_TOKENS:
            return tok
        return "<REDACTED_ESTIMATE>"

    cleaned = EXACT_PCT_RE.sub(_mask_decimal, cleaned)
    cleaned = DECIMAL_VALUE_RE.sub(_mask_decimal, cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _lesson_id(family: str, layer: str, rule_summary: str) -> str:
    raw = f"{family}|{layer}|{rule_summary.lower()}".encode("utf-8")
    return "MEM-" + hashlib.sha256(raw).hexdigest()[:10].upper()


_FAMILIES = frozenset({"general", "survey_subpopulation", "matched_case_control",
                       "survival_cohort", "interrupted_time_series"})
_LAYERS = frozenset({"statistical_analysis", "sensitivity_robustness", "blind_review", "topic_protocol"})


def scoped_path(source, explicit=None, *, work_dir=None):
    """Never consult or update a project-wide bank from research inputs."""
    study = isolation.containing_study(source, core.ROOT)
    output_study = isolation.containing_study(work_dir, core.ROOT) if work_dir is not None else None
    if work_dir is not None and study is not None and output_study != study:
        raise ValueError("Analysis work directory must stay in its study")
    study = study or output_study
    if study is not None:
        isolation.bind_study(study)
        path = study / "workflow/memory/guardbook.json"
        if path.resolve() != path or (explicit is not None and Path(explicit).absolute() != path):
            raise ValueError("Memory path must be the current study's local guardbook")
    elif explicit is not None:
        path = Path(explicit).absolute()
        if (isolation.containing_study(path, core.ROOT) is not None or path.resolve() != path
                or path.suffix.lower() != ".json"):
            raise ValueError("Use a standalone JSON bank outside study directories")
        # Explicit standalone tools can share a bank inside their own output area.
        anchor = Path(work_dir).resolve().parent if work_dir is not None else Path(source).resolve().parent
        if not path.is_relative_to(anchor):
            raise ValueError("Standalone memory must stay in the selected work area")
    elif work_dir is not None:
        path = Path(work_dir) / "memory/guardbook.json"
    else:
        return None
    return isolation.require_output(path, core.ROOT, owner=study)


def prompt_lessons(rows, family):
    """Project onto known local templates, never trust text in a cache or checkpoint."""
    clean = {}
    if family not in _FAMILIES or not isinstance(rows, list):
        return []
    for row in rows:
        if not isinstance(row, dict) or row.get("family") != family:
            continue
        text, layer = row.get("checklist_rule"), row.get("error_layer")
        if not isinstance(layer, str) or layer not in _LAYERS or text not in TEMPLATES.values():
            continue
        key = _lesson_id(family, layer, text)
        if row.get("lesson_id") != key:
            continue
        clean[key] = dict(lesson_id=key, family=family, error_layer=layer, checklist_rule=text)
    return list(clean.values())[:5]


class MemoryBank:
    """Only study-owned guardbooks participate in routine project research."""

    def __init__(self, path: Path) -> None:
        self.owner = isolation.containing_study(path, core.ROOT)
        self.path = Path(path).resolve()
        if self.owner is not None and (self.path != self.owner / "workflow/memory/guardbook.json"
                                      or self.path != Path(path).absolute()):
            raise ValueError("Study memory belongs only in workflow/memory/guardbook.json")

    def load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {
                "schema_version": 1,
                "study_owner": self.owner.name if self.owner else None,
                "created_at": core.now(),
                "updated_at": core.now(),
                "zero_answer_leakage_sanitized": False,
                "lessons": {},
                "metrics": {
                    "total_distill_events": 0,
                    "total_retrievals": 0,
                    "prevented_recurrences": 0,
                },
            }
        stored = core.json_read(self.path)
        if stored.get("study_owner") != (self.owner.name if self.owner else None):
            raise ValueError("Unscoped or foreign memory cannot be adopted by this study")
        stored["zero_answer_leakage_sanitized"] = False
        return stored

    def save(self, data: dict[str, Any]) -> None:
        if isolation.require_output(self.path, core.ROOT, owner=self.owner) != self.path:
            raise ValueError("Memory location changed")
        if data.get("study_owner") != (self.owner.name if self.owner else None):
            raise ValueError("Cannot save another study's memory")
        data["updated_at"] = core.now()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        core.json_write(self.path, data)

    def add_lesson(
        self,
        *,
        family: str,
        error_layer: str,
        symptom: str,
        checklist_rule: str,
        source_stage: str,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Sanitize and upsert a generalizable methodological lesson into the guardbook."""
        # Never promote review prose, study labels or unknown errors into shared prompt content.
        if source_stage == "S1_FEASIBILITY_AND_MEMORY":
            checklist_rule = TEMPLATES["FEASIBILITY"]
            symptom = "Feasibility barrier"
        if checklist_rule not in TEMPLATES.values():
            checklist_rule = TEMPLATES["SANDBOX_ERROR"]
            symptom = "Unrecognized lesson omitted"
            tags = []
        clean_symptom = sanitize_lesson_text(symptom)
        clean_rule = sanitize_lesson_text(checklist_rule)
        lid = _lesson_id(family, error_layer, clean_rule)

        bank = self.load()
        bank["metrics"]["total_distill_events"] += 1
        existing = bank["lessons"].get(lid)
        if existing:
            existing["occurrences"] += 1
            existing["last_seen_at"] = core.now()
            existing["tags"] = sorted(set(existing.get("tags", [])) | set(tags or []))
            lesson = existing
        else:
            lesson = {
                "lesson_id": lid,
                "family": family or "general",
                "error_layer": error_layer or "general",
                "symptom": clean_symptom,
                "checklist_rule": clean_rule,
                "source_stage": source_stage,
                "tags": sorted(set(tags or [])),
                "occurrences": 1,
                "retrieved_count": 0,
                "prevented_recurrences": 0,
                "created_at": core.now(),
                "last_seen_at": core.now(),
            }
            bank["lessons"][lid] = lesson
        self.save(bank)
        return lesson

    def distill_from_heal_trace(self, trace: dict[str, Any], *, family: str | None = None) -> list[dict[str, Any]]:
        """Extract reusable methodological lessons from R sandbox self-heal failures."""
        fam = family or trace.get("design_family") or "general"
        added: list[dict[str, Any]] = []
        for att in trace.get("attempts", []):
            if att.get("sandbox_status") == "ok":
                continue
            for err in att.get("errors", []):
                rid = str(err.get("rule_id") or "SANDBOX_ERROR")
                msg = str(err.get("message") or "")
                rid = rid if rid in TEMPLATES else "SANDBOX_ERROR"
                checklist = TEMPLATES[rid]
                added.append(self.add_lesson(
                    family=fam,
                    error_layer="statistical_analysis",
                    symptom=rid + (" (95% CI)" if "95% CI" in msg else ""),
                    checklist_rule=checklist,
                    source_stage="r_sandbox_self_heal",
                    tags=[fam, rid.lower(), "r_sandbox"],
                ))
        return added

    def distill_from_blind_loop(self, summary: dict[str, Any], *, family: str = "general") -> list[dict[str, Any]]:
        """Extract generalizable lessons from blind-review revision comments."""
        added: list[dict[str, Any]] = []
        env_id = "blind_review"
        for r in summary.get("rounds", []):
            verdict = r.get("blind_verdict") or {}
            if verdict.get("decision") == "accept":
                continue
            for comment in verdict.get("actionable_comments", []):
                added.append(self.add_lesson(
                    family=family,
                    error_layer=env_id,
                    symptom="Review requested correction",
                    checklist_rule=TEMPLATES["BLIND_FEEDBACK"],
                    source_stage="blind_review_loop",
                    tags=[family, env_id, "blind_review"],
                ))
        return added

    def distill_from_branch_summary(self, summary: dict[str, Any], *, family: str = "general") -> list[dict[str, Any]]:
        """Extract lessons from sensitivity divergences or protocol pivots."""
        added: list[dict[str, Any]] = []
        for caveat in summary.get("mandatory_manuscript_caveats", []):
            added.append(self.add_lesson(
                family=family,
                error_layer="sensitivity_robustness",
                symptom="Sensitivity or fallback limitation",
                checklist_rule=TEMPLATES["BRANCH"],
                source_stage="branch_explorer",
                tags=[family, "sensitivity", "robustness"],
            ))
        return added

    def retrieve(
        self,
        *,
        family: str | None = None,
        error_layer: str | None = None,
        tags: list[str] | None = None,
        limit: int = 5,
        record: bool = True,
    ) -> list[dict[str, Any]]:
        """Retrieve fixed reminders, optionally without changing usage metrics."""
        bank = self.load()
        tag_set = set(t.lower() for t in (tags or []))
        scored: list[tuple[float, dict[str, Any]]] = []
        for key, lesson in bank["lessons"].items():
            if (not isinstance(lesson, dict) or not isinstance(lesson.get("family"), str)
                    or key != lesson.get("lesson_id") or not prompt_lessons([lesson], lesson["family"])
                    or type(lesson.get("occurrences")) is not int or lesson["occurrences"] < 1
                    or type(lesson.get("retrieved_count")) is not int):
                continue
            if family and lesson["family"] != family:
                continue
            score = 0.0
            if family and lesson["family"] == family:
                score += 4.0
            elif lesson["family"] == "general":
                score += 1.0
            if error_layer and lesson["error_layer"] == error_layer:
                score += 3.0
            l_tags = {t.lower() for t in (lesson.get("tags") or []) if isinstance(t, str)}
            score += 1.5 * len(tag_set & l_tags)
            score += min(2.0, 0.25 * lesson.get("occurrences", 1))
            if score > 0:
                scored.append((score, lesson))

        scored.sort(key=lambda pair: (-pair[0], pair[1]["lesson_id"]))
        chosen = [item for _, item in scored[:limit]]
        if chosen and record:
            bank["metrics"]["total_retrievals"] += len(chosen)
            for item in chosen:
                bank["lessons"][item["lesson_id"]]["retrieved_count"] += 1
            self.save(bank)
        return [
            {
                "lesson_id": item["lesson_id"],
                "family": item["family"],
                "error_layer": item["error_layer"],
                "checklist_rule": item["checklist_rule"],
                "occurrences": item["occurrences"],
            }
            for item in chosen
        ]

    def record_first_pass(self, lesson_ids: list[str]) -> None:
        """Observe exposure and outcome only. This does not estimate a causal benefit."""
        bank = self.load()
        for lid in set(lesson_ids):
            if lid in bank["lessons"]:
                for dest in (bank["lessons"][lid], bank["metrics"]):
                    dest["retrieved_before_first_pass"] = dest.get("retrieved_before_first_pass", 0) + 1
        self.save(bank)

    def record_prevented_recurrence(self, lesson_ids: list[str]) -> None:
        bank = self.load()
        for lid in lesson_ids:
            if lid in bank["lessons"]:
                bank["lessons"][lid]["prevented_recurrences"] += 1
                bank["metrics"]["prevented_recurrences"] += 1
        self.save(bank)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="epistat memory", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    p_ls = sub.add_parser("list", help="List persisted guardbook lessons")
    p_ls.add_argument("--bank", type=Path, help="Explicit standalone bank or read-only inspection path")
    p_ls.add_argument("--study", help="Use only this study's workflow/memory")

    p_ret = sub.add_parser("retrieve", help="Retrieve top-k relevant pre-flight lessons")
    p_ret.add_argument("--bank", type=Path, help="Explicit standalone bank or read-only inspection path")
    p_ret.add_argument("--study", help="Use only this study's workflow/memory")
    p_ret.add_argument("--family", default=None)
    p_ret.add_argument("--layer", default=None)
    p_ret.add_argument("--limit", type=int, default=5)

    p_dis = sub.add_parser("distill", help="Distill lessons from a heal_trace.json or blind_loop_summary.json")
    p_dis.add_argument("--bank", type=Path, help="Explicit standalone bank or read-only inspection path")
    p_dis.add_argument("--study", help="Use only this study's workflow/memory")
    p_dis.add_argument("--from-json", required=True, type=Path)
    p_dis.add_argument("--kind", choices=("heal", "blind_loop", "branch"), required=True)
    p_dis.add_argument("--family", default="general")

    args = parser.parse_args(argv)
    if args.study and args.bank:
        parser.error("Choose either --study or --bank")
    owner = core.study_path(args.study) if args.study else None
    if owner is not None and not owner.is_dir():
        parser.error("Unknown study")
    path = owner / "workflow/memory/guardbook.json" if owner else args.bank
    if args.action == "distill":
        path = scoped_path(args.from_json, path)
    if path is None:
        parser.error("Specify a study or an explicit local bank. No global memory is loaded.")
    bank = MemoryBank(path)
    if args.action == "list":
        print(json.dumps(bank.load(), ensure_ascii=False, indent=2))
        return 0
    if args.action == "retrieve":
        res = bank.retrieve(family=args.family, error_layer=args.layer, limit=args.limit, record=False)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    payload = core.json_read(args.from_json)
    if args.kind == "heal":
        added = bank.distill_from_heal_trace(payload, family=args.family)
    elif args.kind == "blind_loop":
        added = bank.distill_from_blind_loop(payload, family=args.family)
    else:
        added = bank.distill_from_branch_summary(payload, family=args.family)
    print(json.dumps({"distilled_count": len(added), "lessons": added}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
