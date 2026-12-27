"""End-to-end 7-stage autonomous epidemiology & biostatistics research orchestrator.

Unifies and surpasses ARIS, AutoResearchClaw, data-to-paper, AI-Scientist-v2, and
AgentLaboratory specifically for epidemiology and biostatistics:
  S1_FEASIBILITY_AND_MEMORY     -> Guardbook lesson retrieval + data-grounded feasibility gate (no P-hacking)
  S2_MULTI_BRANCH_SANDBOX       -> Primary + pre-specified sensitivity/fallback branches via R sandbox self-healing
  S3_EVIDENCE_GROUNDING         -> Optional verbatim claim-evidence source audit (claim_check)
  S4_CROSS_MODEL_BLIND_REVIEW   -> ARIS-style cross-model adversarial blind review (tasks.py ledger + blind envelope)
  S5_DATA_CHAINED_PUBLICATION   -> Single-source-of-truth bound Markdown, Table, Speech, LaTeX, PNG, DOCX, PPTX
  S6_VISUAL_AND_INTEGRITY_QA    -> Programmatic + VLM visual QA (with auto re-render) & unbound-digit zero-tolerance check
  S7_EVOLUTION_AND_MANIFEST     -> Zero-leakage guardbook distillation, budget/cost accounting, and resumable manifest
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import hashlib
import json
from pathlib import Path
import time
import uuid
from typing import Any

from . import (
    branch_explorer,
    claim_check,
    core,
    environments,
    estimand_audit,
    feasibility,
    isolation,
    memory_bank,
    tasks,
    visual_qa,
    writing_audit,
    writing_render,
)
from .branch_explorer import BranchSpec
from .contracts import EvidenceState
from .model_runner import (
    BudgetTracker,
    ModelRunner,
    OpenAICompatibleRunner,
    PROVIDER_DEFAULTS,
    build_provider_config,
    describe_cross_model_pairing,
)

STAGES: tuple[str, ...] = (
    "S1_FEASIBILITY_AND_MEMORY",
    "S2_MULTI_BRANCH_SANDBOX",
    "S3_EVIDENCE_GROUNDING",
    "S4_CROSS_MODEL_BLIND_REVIEW",
    "S5_DATA_CHAINED_PUBLICATION",
    "S6_VISUAL_AND_INTEGRITY_QA",
    "S7_EVOLUTION_AND_MANIFEST",
)
CHECKPOINT_MODES: tuple[str, ...] = (
    "autonomous",
    "checkpoint_after_feasibility",
    "checkpoint_after_analysis",
    "checkpoint_before_export",
)
REVIEW_TIERS: dict[str, str] = {
    "standard": "Verify the actual design, estimand, denominators, uncertainty and limits on causal interpretation.",
    "strict_journal": "Check reporting guidance for the actual design, selection, missingness, uncertainty, units and sensitivity. Check STROBE for observational studies and design degrees of freedom for survey estimates where applicable.",
    "adversarial_peer": "Adversarial peer-review mode: actively attempt to refute the causal scope, denominator mapping, sensitivity robustness, and every numerical claim.",
}


@dataclass
class AutopilotConfig:
    """Configuration contract for one resumable autonomous research run."""

    study_id: str
    title: str
    proposal: dict[str, Any]
    data_csv: Path
    branches: list[BranchSpec]
    dictionary_path: Path | None = None
    design_family: str = "general"
    checkpoint_mode: str = "autonomous"
    review_tier: str = "strict_journal"
    max_heal_rounds: int = 6
    max_review_rounds: int = 8
    x_label: str = "Estimate (95% CI)"
    null_value: float | None = None
    scale_percent: bool = False
    claims_to_verify: list[dict[str, Any]] = field(default_factory=list)
    memory_bank_path: Path | None = None
    data_visibility: str = "private"


def _build_schema_preview(data_csv: Path) -> dict[str, Any]:
    import csv

    with data_csv.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers = list(reader.fieldnames or [])
        sample_rows: list[dict] = []
        n_rows = 0
        for row in reader:
            n_rows += 1
            if len(sample_rows) < 3:
                sample_rows.append(row)
    return {"columns": headers, "n_rows": n_rows, "head_rows": sample_rows}


def _build_bound_packet_from_branch(
    branch_summary: dict[str, Any],
    *,
    summary_sha256: str,
    scale_percent: bool = False,
    source_dir: str = "s2_branches",
) -> tuple[dict[str, Any], dict[str, str]]:
    """Bind the actual selected output in the immutable checkpoint, including fallback analyses."""
    index = branch_explorer.selected_index(branch_summary)
    if scale_percent and branch_summary["branches"][index].get("scale") != "proportion":
        raise ValueError("Percentage display requires a proportion scale")
    out = branch_summary["branches"][index]["output"]
    src_label = f"{source_dir}/branch_exploration_summary.json#/branches/{index}/output"

    def fmt_est(v: float) -> str:
        return f"{v * 100.0:.2f}%" if scale_percent else f"{v:.3f}"

    def fmt_se(v: float) -> str:
        return f"{v * 100.0:.2f} percentage points" if scale_percent else f"{v:.4f}"

    n_field = next((k for k in ("n_observed", "n") if out.get(k) is not None), "n_total")
    n_val = out.get(n_field)
    if not isinstance(n_val, (int, float)) or isinstance(n_val, bool) or n_val <= 0 or int(n_val) != n_val:
        raise ValueError("A results brief needs an explicit positive analytic denominator")
    est, lo, hi = (float(out[key]) for key in ("estimate", "ci_low", "ci_high"))
    se_raw = out.get("se")
    df_raw = out.get("df")

    facts: dict[str, dict[str, Any]] = {
        "n_analytic": {
            "display": str(int(n_val)),
            "meaning": "Verified analytic sample denominator from sandboxed R execution",
            "source": f"{src_label}/{n_field}",
            "source_sha256": summary_sha256,
        },
        "primary_est": {
            "display": fmt_est(est),
            "meaning": "Selected primary (or amended fallback) point estimate",
            "source": f"{src_label}/estimate",
            "source_sha256": summary_sha256,
        },
        "primary_ci_low": {
            "display": fmt_est(lo),
            "meaning": "Lower confidence interval bound",
            "source": f"{src_label}/ci_low",
            "source_sha256": summary_sha256,
        },
        "primary_ci_high": {
            "display": fmt_est(hi),
            "meaning": "Upper confidence interval bound",
            "source": f"{src_label}/ci_high",
            "source_sha256": summary_sha256,
        },
        "branches_passed": {
            "display": str(branch_summary["branches_passed"]),
            "meaning": "Count of executed pre-specified analytic branches passing health checks",
            "source": f"{source_dir}/branch_exploration_summary.json#/branches_passed",
            "source_sha256": summary_sha256,
        },
        "branches_total": {
            "display": str(branch_summary["branches_total"]),
            "meaning": "Total pre-specified analytic branches executed",
            "source": f"{source_dir}/branch_exploration_summary.json#/branches_total",
            "source_sha256": summary_sha256,
        },
    }
    if se_raw is not None:
        facts["primary_se"] = {
            "display": fmt_se(float(se_raw)),
            "meaning": "Standard error (expressed in percentage points for proportions)",
            "source": f"{src_label}/se",
            "source_sha256": summary_sha256,
        }
    if df_raw is not None:
        facts["design_df"] = {
            "display": str(df_raw),
            "meaning": "Finite-sample design or residual degrees of freedom",
            "source": f"{src_label}/df",
            "source_sha256": summary_sha256,
        }

    req_keys = ["n_analytic", "primary_est", "primary_ci_low", "primary_ci_high"]
    scope = estimand_audit.context(branch_summary, f"{source_dir}/branch_exploration_summary.json", summary_sha256)
    packet = {
        "schema_version": 1,
        "facts": facts,
        "estimand": scope["selected"]["fields"],
        "analysis_scope": scope,
        "estimate": est,
        "required": {
            "results": list(req_keys),
            "table": list(req_keys),
            "speech": list(req_keys),
        },
    }

    fallback = branch_summary["decision"] == "pivot_narrow"
    comparisons = [branch_explorer.compare_sensitivity(branch_summary["branches"][index], row)
                   for row in branch_summary["branches"] if row.get("role") == "sensitivity"]
    if fallback:
        caveat = "The primary analysis failed. The estimate is from the prespecified narrower analysis."
    elif any(row["status"] == "failed" for row in comparisons):
        caveat = "At least one sensitivity analysis failed. Its estimate could not be compared with the primary estimate."
    elif any(row["status"] == "not_comparable" for row in comparisons):
        caveat = "We could not compare all sensitivity intervals on a common scale."
    elif any(row["direction_reversed"] for row in comparisons):
        caveat = "A sensitivity analysis reversed the direction of the estimate."
    elif any(not row["same_direction"] for row in comparisons):
        caveat = "One of the estimates was at the null."
    elif any(row.get("ci_overlaps_primary") is False for row in comparisons):
        caveat = "At least one sensitivity interval did not overlap the primary interval."
    elif branch_summary.get("mandatory_manuscript_caveats"):
        caveat = "Diagnostic warnings limit interpretation of the estimate."
    elif comparisons and all(row.get("ci_overlaps_primary") is True for row in comparisons):
        caveat = "Each sensitivity interval overlapped the primary interval. Overlap does not establish equivalence."
    else:
        caveat = "The available results do not establish robustness to alternative specifications."
    point = "the fallback estimate" if fallback else "the primary estimate"
    drafts = {
        "results.md": (
            "Among {{number:n_analytic}} observations, " + point + " was {{number:primary_est}} "
            "(confidence interval {{number:primary_ci_low}} to {{number:primary_ci_high}}). " + caveat + "\n"
        ),
        "table.md": (
            "| Item | Verified Value |\n|---|---|\n"
            "| Analytic sample (n) | {{number:n_analytic}} |\n"
            "| Point estimate | {{number:primary_est}} |\n"
            "| Lower confidence bound | {{number:primary_ci_low}} |\n"
            "| Upper confidence bound | {{number:primary_ci_high}} |\n"
            + ("| Standard error | {{number:primary_se}} |\n" if "primary_se" in facts else "")
            + ("| Degrees of freedom | {{number:design_df}} |\n" if "design_df" in facts else "")
            + "| Branches passed / total | {{number:branches_passed}} / {{number:branches_total}} |\n"
        ),
        "speech.md": (
            "We analysed {{number:n_analytic}} observations. " + point.capitalize() + " was {{number:primary_est}}, "
            "with a confidence interval from {{number:primary_ci_low}} to {{number:primary_ci_high}}. "
            + caveat + "\n"
        ),
    }
    if n_field == "n_total":
        facts["n_analytic"]["meaning"] = "Total rows reported. Analytic denominator unknown."
        for key in drafts:
            drafts[key] = (drafts[key]
                           .replace("Analytic sample (n)", "Reported total (analytic sample unknown)")
                           .replace("Among {{number:n_analytic}} observations, ",
                                    "The reported total was {{number:n_analytic}}. The analytic count was unavailable and ")
                           .replace("We analysed {{number:n_analytic}} observations.",
                                    "The reported total was {{number:n_analytic}}. The analytic count was unavailable."))
    return packet, drafts


def _score_draft(out: Any, packet: dict[str, Any]) -> dict[str, Any]:
    errors = []
    unbound = 0
    rendered = {}
    for section in writing_render.SECTIONS:
        body = out.get(section + ".md") if isinstance(out, dict) else None
        if not isinstance(body, str):
            errors.append(f"{section}: missing text")
            continue
        unbound += len(writing_render.check_unbound_digits(body.encode()))
        for message in writing_audit.estimate_conflicts(body, packet.get("estimand", {}), packet.get("estimate")):
            errors.append(f"{section}: {message}")
        try:
            text, _ = writing_render.render_markdown(body.encode(), section, packet["facts"], packet["required"][section])
            rendered[section + ".md"] = text.decode("utf-8")
        except ValueError as exc:
            errors.append(str(exc))
    checks = {}
    if "analysis_scope" in packet:
        checks = estimand_audit.draft_review(rendered, packet["analysis_scope"])
        for name, rows in checks["labels"].items():
            for row in rows:
                if row["status"] in {"other_branch", "reversed"}:
                    errors.append(f"{name} {estimand_audit.describe(row)}")
    return {"passed": not errors, "binding_errors": errors, "unbound_digit_count": unbound,
            "estimand_check": checks}


def _verify_inline_claims(claims: list[dict[str, Any]], *, scope: Path | None = None) -> dict[str, Any]:
    """Verify supplied verbatim quotes against exact supplied source texts (never upgrades unverified claims)."""
    results: list[dict[str, Any]] = []
    passed = 0
    ids = set()
    for item in claims:
        key = item.get("claim_id", f"claim-{len(results)+1}")
        if not isinstance(key, str) or not key.strip() or key in ids:
            raise ValueError("Missing or duplicate claim_id")
        ids.add(key)
        if item.get("source_path"):
            checked = claim_check.check_claim(item["source_path"], item["claim"], item.get("review_path"), scope=scope)
            if item.get("source_id", checked["source_id"]) != checked["source_id"]:
                raise ValueError("Claim source ID mismatch")
            matched = checked.get("citation_status") == "verbatim_verified"
            passed += int(matched)
            source = core.json_read(item["source_path"])
            if core.digest(item["source_path"]) != checked["source_sha256"]:
                raise ValueError("Evidence snapshot changed")
            # A bibliography-level claim flag cannot establish support for a different assertion.
            state = EvidenceState.from_record({**source, "claim_supported": False, "source_location": ""})
            attestation = core.json_read(item["review_path"]) if item.get("review_path") else {}
            if attestation and core.digest(item["review_path"]) != checked["review_sha256"]:
                raise ValueError("Review changed during evidence verification")
            reviewer = attestation.get("reviewer")
            independent = (attestation.get("context") == "independent" and isinstance(reviewer, str)
                           and bool(reviewer.strip()) and not reviewer.strip().casefold().startswith(
                               ("auto", "generator", "self", "author", "current_codex"))
                           and reviewer.strip().casefold() != str(item.get("author", "")).strip().casefold()
                           and not attestation.get("self_signed") and not attestation.get("generated_by_author"))
            if (independent and matched and checked["verdict"] == "supported" and checked["access"] == "full_text"
                    and source.get("fulltext_fetched") is True and not checked["publication_alerts"]
                    and state.metadata_verified and state.fulltext_read and state.doi_or_pmid):
                state = state.mark_claim_supported(checked["citations"][0]["location"])
            results.append({
                "evidence_state": state.to_dict(), "independent_attestation": independent,
                "claim_id": key, "source_id": checked["source_id"],
                "access": checked["access"], "claim_sha256": checked["claim_sha256"],
                "source_sha256": checked["source_sha256"], "review_sha256": checked.get("review_sha256"),
                "locations": [c["location"] for c in checked.get("citations", [])],
                "verbatim_quote_matched": matched,
                "semantic_support_review": checked["verdict"] or "requires_independent_reviewer",
            })
            continue
        if item.get("review_path"):
            raise ValueError("A semantic review requires a bound source_path")
        quote = item.get("quote") or ""
        source_text = item.get("source_text") or ""
        if not isinstance(source_text, str) or not isinstance(quote, str):
            raise ValueError("Expected source text and quotation")
        quote = quote.strip()
        found = bool(quote) and (quote in source_text)
        if found:
            passed += 1
        results.append({
            "claim_id": item.get("claim_id", f"claim-{len(results)+1}"),
            "source_id": item.get("source_id", "unknown"),
            "evidence_state": EvidenceState(source_id=item.get("source_id", "unknown")).to_dict(),
            "verbatim_quote_matched": found,
            "semantic_support_review": "requires_independent_reviewer",
        })
    return {
        "claims_checked": len(results),
        "verbatim_matched": passed,
        "all_verbatim_matched": bool(results) and passed == len(results),
        "status": ("not_assessed" if not results else
                   "supported" if all(r["evidence_state"]["claim_supported"] for r in results) else "unresolved"),
        "unresolved_ids": [r["claim_id"] for r in results if not r["evidence_state"]["claim_supported"]],
        "items": results,
    }


def _run_bindings(
    cfg: AutopilotConfig,
    author: ModelRunner,
    reviewer: ModelRunner,
    vlm: ModelRunner | None,
) -> dict[str, Any]:
    def fingerprint(value: Any) -> str:
        payload = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    config = asdict(cfg)
    # A pause is an invocation policy: continue with a different stop point.
    del config["checkpoint_mode"]
    for key in ("data_csv", "dictionary_path", "memory_bank_path"):
        value = config[key]
        config[key] = str(Path(value).resolve()) if value is not None else None
    return {
        "configuration_sha256": fingerprint(config),
        "engine_sha256": core.code_fingerprint(),
        "claim_inputs_sha256": fingerprint([[core.digest(Path(row[k])) if row.get(k) else None
                                             for k in ("source_path", "review_path")] for row in cfg.claims_to_verify]),
        "data_sha256": core.digest(cfg.data_csv),
        "dictionary_sha256": core.digest(cfg.dictionary_path) if cfg.dictionary_path is not None else None,
        "author_sha256": fingerprint(author.config.to_dict()),
        "reviewer_sha256": fingerprint(reviewer.config.to_dict()),
        "vlm_sha256": fingerprint(vlm.config.to_dict()) if vlm is not None else None,
    }


def _terminal_status(state: dict[str, Any]) -> str | None:
    outputs = state["stage_outputs"]
    if outputs.get(STAGES[0], {}).get("decision") == "abandon":
        return "abandoned_at_feasibility"
    if outputs.get(STAGES[3], {}).get("stopped_reason") == "rejected":
        return "abandoned_at_review"
    if outputs.get(STAGES[1], {}).get("decision") == "abandon":
        return "abandoned_at_analysis"
    if state["completed_stages"] == list(STAGES):
        return "completed"
    return None


def _check_deliverables(work_dir, stage):
    pub = work_dir / "s5_published"
    image = pub / "sensitivity_forest.png"
    if Path(stage["figure_path"]) != image or not stage["deliverables"].get(image.name):
        raise ValueError("Invalid checkpoint figure binding")
    for name, digest in stage["deliverables"].items():
        artifact = pub / name
        if (Path(name).name != name or artifact.resolve() != artifact or not artifact.is_file()
                or artifact.stat().st_nlink != 1 or core.digest(artifact) != digest):
            raise ValueError(f"Changed output on resume: {name}")


def _read_stage_summary(stage: dict[str, Any], work_dir: Path) -> Any:
    path = Path(stage["summary_path"])
    if (not path.is_relative_to(work_dir) or path.resolve() != path
            or not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("Checkpoint stage summary must belong to its own run")
    contents = path.read_bytes()
    if hashlib.sha256(contents).hexdigest() != stage["summary_sha256"]:
        raise ValueError(f"Checkpoint stage output changed: {path.name}")
    return json.loads(contents.decode("utf-8"))


def run_autopilot(
    cfg: AutopilotConfig,
    work_dir: Path,
    *,
    author_runner: ModelRunner,
    reviewer_runner: ModelRunner,
    vlm_runner: ModelRunner | None = None,
    budget: BudgetTracker | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    """Execute or resume the 7-stage autonomous epidemiology research pipeline."""
    branch_explorer.validate_branches(cfg.branches)
    if any(type(n) is not int or not 1 <= n <= 12 for n in (cfg.max_review_rounds, cfg.max_heal_rounds)):
        raise ValueError("Specify 1 to 12 attempts per dry experiment phase")
    if cfg.data_visibility != "public" and any(getattr(r.config, "allow_network", False)
                                              for r in (author_runner, reviewer_runner, vlm_runner) if r):
        raise ValueError("Only public data may use a network runner")
    if cfg.checkpoint_mode not in CHECKPOINT_MODES:
        raise ValueError(f"Unsupported checkpoint_mode: {cfg.checkpoint_mode}")
    if cfg.review_tier not in REVIEW_TIERS:
        raise ValueError(f"Unsupported review_tier: {cfg.review_tier}")

    memory_bank.scoped_path(cfg.data_csv, cfg.memory_bank_path, work_dir=work_dir)
    paths = [row.get(key) for row in cfg.claims_to_verify for key in ("source_path", "review_path")
             if row.get(key)]
    owner = isolation.check_io(core.ROOT, cfg.data_csv, cfg.dictionary_path, *paths, output=work_dir)
    work_dir = isolation.require_result(work_dir, core.ROOT, owner=owner, attempt=True)
    owner = isolation.containing_study(work_dir, core.ROOT)
    if owner and owner.name != cfg.study_id:
        raise ValueError("Analysis configuration belongs to another study")
    if cfg.claims_to_verify:
        _verify_inline_claims(cfg.claims_to_verify, scope=work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    with tasks.exclusive_file_lock(work_dir / ".autopilot.lock", busy_message="Autopilot run directory is busy"):
        return _run_locked(cfg, work_dir, author_runner, reviewer_runner, vlm_runner, budget, resume)


def _run_locked(
    cfg: AutopilotConfig,
    work_dir: Path,
    author_runner: ModelRunner,
    reviewer_runner: ModelRunner,
    vlm_runner: ModelRunner | None,
    budget: BudgetTracker | None,
    resume: bool,
) -> dict[str, Any]:
    started = time.monotonic()
    ckpt_path = work_dir / "checkpoint.json"
    manifest_path = work_dir / "autopilot_manifest.json"

    def recheck_claims(outputs):
        if STAGES[2] in outputs and outputs[STAGES[2]] != _verify_inline_claims(cfg.claims_to_verify, scope=work_dir):
            raise ValueError("Claim inputs changed after evidence review")

    if resume:
        if not ckpt_path.is_file():
            raise ValueError("No Autopilot checkpoint in this directory. Start a new run without --resume.")
        state = core.json_read(ckpt_path)
        if (not isinstance(state, dict) or state.get("schema_version") not in (1, 2)
                or state.get("study_id") != cfg.study_id):
            raise ValueError("Checkpoint schema or study ID differs from this run")
        stages = state.get("completed_stages")
        outputs = state.get("stage_outputs")
        if (not isinstance(stages, list) or stages != list(STAGES[:len(stages)])
                or not isinstance(outputs, dict) or set(stages) != outputs.keys()
                or any(not isinstance(output, dict) for output in outputs.values())):
            raise ValueError("Checkpoint has an invalid stage sequence")
        terminal = _terminal_status(state)
        if state["schema_version"] == 1 and not (terminal and manifest_path.is_file()):
            raise ValueError("Legacy checkpoint lacks input bindings. Start a new run in a different directory.")
        if state["schema_version"] == 2:
            bindings = _run_bindings(cfg, author_runner, reviewer_runner, vlm_runner)
            previous = state.get("bindings")
            if not isinstance(previous, dict) or previous.keys() != bindings.keys():
                raise ValueError("Checkpoint input bindings are missing or invalid")
            changes = sorted(key for key, value in bindings.items() if previous.get(key) != value)
            if changes:
                raise ValueError(f"Checkpoint inputs changed ({', '.join(changes)}). Start a new run in a different directory.")
        if state["schema_version"] == 2 and STAGES[4] in outputs:
            _check_deliverables(work_dir, outputs[STAGES[4]])
        recheck_claims(outputs)
        if terminal and manifest_path.is_file():
            manifest = core.json_read(manifest_path)
            if terminal == "completed" and "resolution" in manifest:
                for key in (STAGES[1], STAGES[3]):
                    _read_stage_summary(outputs[key], work_dir)
            if (manifest.get("study_id") != cfg.study_id or manifest.get("status") != terminal
                    or manifest.get("completed_stages") != stages or manifest.get("stage_outputs") != outputs):
                raise ValueError("Terminal manifest disagrees with its checkpoint")
            return manifest
        if manifest_path.exists():
            raise ValueError("Existing Autopilot manifest has no matching terminal state")
    else:
        if any(entry.name != ".autopilot.lock" for entry in work_dir.iterdir()):
            raise ValueError("Autopilot requires an empty output directory for a new run. Use --resume to continue.")
        state = {
            "schema_version": 2,
            "study_id": cfg.study_id,
            "completed_stages": [],
            "paused_at_checkpoint": None,
            "stage_outputs": {},
            "human_interventions": 0,
            "bindings": _run_bindings(cfg, author_runner, reviewer_runner, vlm_runner),
        }

    def _save_ckpt(paused_stage: str | None = None) -> None:
        state["paused_at_checkpoint"] = paused_stage
        state["updated_at"] = core.now()
        core.json_write(ckpt_path, state)

    if not resume:
        _save_ckpt()

    bank_path = memory_bank.scoped_path(cfg.data_csv, cfg.memory_bank_path, work_dir=work_dir)
    bank = memory_bank.MemoryBank(bank_path)
    # Project research consumes fixed reminders read-only. Only an explicit, separate
    # standalone bank outside the project has opted into recording its own events.
    record_bank = (cfg.memory_bank_path is not None and bank.owner is None
                   and not bank.path.is_relative_to(core.ROOT))
    pairing = describe_cross_model_pairing(author_runner, reviewer_runner)

    def _abandon(status: str) -> dict[str, Any]:
        manifest = {
            "schema_version": 1,
            "study_id": cfg.study_id,
            "status": status,
            "completed_stages": state["completed_stages"],
            "cross_model_pairing": pairing,
            "stage_outputs": state["stage_outputs"],
            "budget": budget.snapshot() if budget else None,
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "accounting": {"workflow_execution": True, "model_training": False, "optimizer_steps": 0},
        }
        core.json_write(manifest_path, manifest)
        return manifest

    # ── Stage 1: Feasibility Gate & Cross-Run Guardbook Retrieval ──
    if "S1_FEASIBILITY_AND_MEMORY" not in state["completed_stages"]:
        lessons = bank.retrieve(family=cfg.design_family, limit=5, record=record_bank)
        feas = feasibility.check_topic_feasibility(
            cfg.proposal,
            cfg.data_csv,
            dictionary_path=cfg.dictionary_path,
        )
        core.json_write(work_dir / "s1_feasibility.json", feas)
        state["stage_outputs"]["S1_FEASIBILITY_AND_MEMORY"] = {
            "decision": feas["decision"],
            "retrieved_lessons": lessons,
            "n_intersection": feas["sample_audit"]["n_intersection"],
            "blockers": feas["blockers"],
            "limits": [*feas.get("narrow_reasons", []), *feas.get("supplement_reasons", [])],
        }
        state["completed_stages"].append("S1_FEASIBILITY_AND_MEMORY")
        if feas["decision"] == "abandon":
            _save_ckpt()
            if record_bank:
                for b in feas["blockers"]:
                    bank.add_lesson(
                        family=cfg.design_family,
                        error_layer="topic_protocol",
                        symptom=b,
                        checklist_rule=f"Check data feasibility upfront to prevent blocker: {b}",
                        source_stage="S1_FEASIBILITY_AND_MEMORY",
                        tags=[cfg.design_family, "feasibility"],
                    )
            return _abandon("abandoned_at_feasibility")

        if cfg.checkpoint_mode == "checkpoint_after_feasibility":
            state["human_interventions"] += 1
            _save_ckpt(paused_stage="S1_FEASIBILITY_AND_MEMORY")
            return {
                "schema_version": 1,
                "study_id": cfg.study_id,
                "status": "paused_for_human_checkpoint",
                "paused_after": "S1_FEASIBILITY_AND_MEMORY",
                "completed_stages": state["completed_stages"],
                "stage_outputs": state["stage_outputs"],
            }
        _save_ckpt()

    s1 = state["stage_outputs"]["S1_FEASIBILITY_AND_MEMORY"]
    if s1["decision"] == "abandon":
        return _abandon("abandoned_at_feasibility")
    retrieved_lessons = memory_bank.prompt_lessons(s1["retrieved_lessons"], cfg.design_family)

    # ── Stage 2: Multi-Branch Pre-Specified Analysis + R Sandbox Self-Healing ──
    if "S2_MULTI_BRANCH_SANDBOX" not in state["completed_stages"]:
        schema_preview = _build_schema_preview(cfg.data_csv)
        branch_dir = work_dir / "s2_branches"
        if resume and branch_dir.exists():
            # An interrupted attempt is evidence. Never reuse its partial output files.
            branch_dir = work_dir / ("s2_recovery_" + uuid.uuid4().hex)
        br_summary = branch_explorer.explore_branches(
            cfg.branches,
            cfg.data_csv,
            branch_dir,
            author_runner=author_runner,
            schema_preview=schema_preview,
            memory_lessons=retrieved_lessons,
            max_heal_rounds=cfg.max_heal_rounds,
            select_by_min_pvalue=False,
        )
        summary_path = branch_dir / "branch_exploration_summary.json"
        state["stage_outputs"]["S2_MULTI_BRANCH_SANDBOX"] = {
            "decision": br_summary["decision"],
            "selected_branch_id": br_summary["selected_branch_id"],
            "branches_passed": br_summary["branches_passed"],
            "branches_total": br_summary["branches_total"],
            "anti_p_hacking_lock": br_summary["anti_p_hacking_lock"],
            "protocol_amendment": br_summary["protocol_amendment"],
            "mandatory_manuscript_caveats": br_summary["mandatory_manuscript_caveats"],
            "summary_path": str(summary_path),
            "summary_sha256": core.digest(summary_path),
        }
        state["completed_stages"].append("S2_MULTI_BRANCH_SANDBOX")
        if br_summary["decision"] == "abandon":
            _save_ckpt()
            if record_bank:
                bank.distill_from_branch_summary(br_summary, family=cfg.design_family)
            return _abandon("abandoned_at_analysis")

        if cfg.checkpoint_mode == "checkpoint_after_analysis":
            state["human_interventions"] += 1
            _save_ckpt(paused_stage="S2_MULTI_BRANCH_SANDBOX")
            return {
                "schema_version": 1,
                "study_id": cfg.study_id,
                "status": "paused_for_human_checkpoint",
                "paused_after": "S2_MULTI_BRANCH_SANDBOX",
                "completed_stages": state["completed_stages"],
                "stage_outputs": state["stage_outputs"],
            }
        _save_ckpt()

    s2 = state["stage_outputs"]["S2_MULTI_BRANCH_SANDBOX"]
    if s2["decision"] == "abandon":
        return _abandon("abandoned_at_analysis")
    br_summary = _read_stage_summary(s2, work_dir)
    if s1["decision"] != "proceed":
        # Continue independent exploration. Keep unresolved scope/evidence on every downstream review.
        notes = s1.get("limits") or ["Recheck eligibility before interpreting this analysis"]
        br_summary["mandatory_manuscript_caveats"].extend(
            f"feasibility:{s1['decision']}:{note}" for note in notes
        )
    branch_dir = Path(s2["summary_path"]).parent

    # ── Stage 3: Evidence & Claim Grounding ──
    if "S3_EVIDENCE_GROUNDING" not in state["completed_stages"]:
        ev_res = _verify_inline_claims(cfg.claims_to_verify, scope=work_dir)
        core.json_write(work_dir / "s3_evidence_grounding.json", ev_res)
        state["stage_outputs"]["S3_EVIDENCE_GROUNDING"] = ev_res
        state["completed_stages"].append("S3_EVIDENCE_GROUNDING")
        _save_ckpt()

    evidence = state["stage_outputs"][STAGES[2]]
    audit_scope = {"status": evidence["status"], "unresolved_count": len(evidence["unresolved_ids"]),
                   "rule": "Do not claim support from an unchecked source or an exact quote alone."}
    # ── Stage 4: Cross-Model Adversarial Blind Review Loop (tasks.py ledger + blind envelope) ──
    if "S4_CROSS_MODEL_BLIND_REVIEW" not in state["completed_stages"]:
        study_workspace = work_dir / "s4_rev"
        if resume and study_workspace.exists():
            study_workspace = work_dir / ("s4_recovery_" + uuid.uuid4().hex)
        study_workspace.mkdir(parents=True, exist_ok=True)
        (study_workspace / "workflow" / "tasks").mkdir(parents=True, exist_ok=True)
        envs = environments.default_environments(study_workspace / "workflow" / "environments", author_runner.config)
        write_env = envs["writing_defense"]

        packet_preview, default_drafts = _build_bound_packet_from_branch(
            br_summary, summary_sha256=s2["summary_sha256"], scale_percent=cfg.scale_percent, source_dir=branch_dir.name
        )
        blind_summary = environments.run_blind_review_loop(
            study_workspace,
            write_env,
            "ms-review",
            task_input={
                "study_title": cfg.title,
                "review_tier": cfg.review_tier,
                "review_rubric": REVIEW_TIERS[cfg.review_tier],
                "bound_facts": packet_preview["facts"],
                "default_bound_drafts": default_drafts,
                "sensitivity_decision": br_summary["decision"],
                "evidence_limits": audit_scope,
                "mandatory_caveats": br_summary["mandatory_manuscript_caveats"],
                "memory_lessons": retrieved_lessons,
            },
            allowed_evidence={
                "review_tier": cfg.review_tier,
                "review_rubric": REVIEW_TIERS[cfg.review_tier],
                "bound_facts": packet_preview["facts"],
                "branch_decision": br_summary["decision"],
                "evidence_limits": audit_scope,
                **estimand_audit.review_evidence(cfg.proposal, packet_preview["analysis_scope"]),
                "sensitivity_checks": br_summary["sensitivity_comparisons"],
                "branches_passed": br_summary["branches_passed"],
                "branches_total": br_summary["branches_total"],
                "caveats": br_summary["mandatory_manuscript_caveats"],
            },
            author_runner=author_runner,
            reviewer_runner=reviewer_runner,
            scorer=lambda out: _score_draft(out, packet_preview),
            max_rounds=cfg.max_review_rounds,
            extra_rubric=REVIEW_TIERS[cfg.review_tier],
        )
        summary_path = study_workspace / "workflow" / "environments" / "writing_defense" / "ms-review" / "blind_loop_summary.json"
        state["stage_outputs"]["S4_CROSS_MODEL_BLIND_REVIEW"] = {
            "rounds_executed": blind_summary["rounds_executed"],
            "stopped_reason": blind_summary["stopped_reason"],
            "open_issues": blind_summary["open_issues"],
            "first_attempt_score": blind_summary["first_attempt_score"],
            "final_revised_score": blind_summary["final_revised_score"],
            "cross_model_pairing": pairing,
            "review_tier": cfg.review_tier,
            "summary_path": str(summary_path),
            "summary_sha256": core.digest(summary_path),
        }
        state["completed_stages"].append("S4_CROSS_MODEL_BLIND_REVIEW")
        recheck_claims(state["stage_outputs"])
        if blind_summary["stopped_reason"] == "rejected":
            _save_ckpt()
            return _abandon("abandoned_at_review")
        if cfg.checkpoint_mode == "checkpoint_before_export":
            state["human_interventions"] += 1
            _save_ckpt(paused_stage="S4_CROSS_MODEL_BLIND_REVIEW")
            return {
                "schema_version": 1,
                "study_id": cfg.study_id,
                "status": "paused_for_human_checkpoint",
                "paused_after": "S4_CROSS_MODEL_BLIND_REVIEW",
                "completed_stages": state["completed_stages"],
                "stage_outputs": state["stage_outputs"],
            }
        _save_ckpt()

    blind_summary = _read_stage_summary(state["stage_outputs"]["S4_CROSS_MODEL_BLIND_REVIEW"], work_dir)

    if blind_summary["stopped_reason"] == "rejected":
        return _abandon("abandoned_at_review")
    # ── Stage 5: Data-Chained Publication Package (MD + Table + Speech + LaTeX + PNG + DOCX + PPTX) ──
    pub_dir = work_dir / "s5_published"
    if "S5_DATA_CHAINED_PUBLICATION" not in state["completed_stages"]:
        packet, default_drafts = _build_bound_packet_from_branch(
            br_summary, summary_sha256=s2["summary_sha256"], scale_percent=cfg.scale_percent, source_dir=branch_dir.name
        )
        draft_dir = work_dir / "s5_drafts"
        draft_dir.mkdir(parents=True, exist_ok=True)
        # Prefer reviewer-approved author drafts if they satisfy zero unbound digits; otherwise fall back cleanly
        cand = blind_summary.get("final_output")
        use_author = (
            blind_summary["stopped_reason"] == "blind_review_accepted_no_issues"
            and blind_summary["final_revised_score"].get("passed") is True
            and _score_draft(cand, packet)["passed"]
        )
        chosen_drafts = {k: cand[k] for k in ("results.md", "table.md", "speech.md")} if use_author else default_drafts
        for fname, txt in chosen_drafts.items():
            (draft_dir / fname).write_text(txt, encoding="utf-8")

        packet_path = work_dir / "s5_fact_packet.json"
        core.json_write(packet_path, packet)
        render_audit = writing_render.render_deliverables(
            packet_path.read_bytes(),
            draft_dir,
            pub_dir,
            title=cfg.title,
            emit_docx=True,
            emit_pptx=True,
            input_paths=[packet_path],
        )

        # Render 300-DPI sensitivity forest plot
        fig_path = pub_dir / "sensitivity_forest.png"
        plot_rec = visual_qa.render_sensitivity_forest_plot(
            br_summary,
            fig_path,
            title=cfg.title,
            x_label=cfg.x_label,
            null_value=cfg.null_value,
        )

        # A results brief is only the starting point for native, evidence-grounded manuscript writing.
        handoff = pub_dir / "writing_brief.md"
        design = writing_audit.design_for_family(cfg.design_family)
        notes = ["# 论文写作交接 · UNVERIFIED", "", "以下为原方案的相关字段，需逐项对照实际运行。"]
        for field, value in estimand_audit.planned_fields(cfg.proposal).items():
            if value:
                notes.append(f"- {field} · {value}")
        scope = packet["analysis_scope"]
        selected = scope["selected"]
        label_check = estimand_audit.draft_review(
            {name: (pub_dir / name).read_text(encoding="utf-8") for name in chosen_drafts}, scope)
        notes.extend(["", "## 最终选用分支的声明（待对照代码与样本核实）", "",
                      selected["source"], selected["source_sha256"],
                      *[f"- {k} · {v}" for k, v in selected["fields"].items()],
                      "未声明字段 · " + (", ".join(selected["missing"]) or "无"),
                      "逐份核查结果、表格和讲稿，特别注意参照方向和时间窗。标签匹配不能证明自由文本正确。",
                      *estimand_audit.review_notes(label_check)])
        notes.extend(["", "## 待核论断", evidence["status"], *evidence["unresolved_ids"],
                      "## 独立复核", blind_summary["stopped_reason"], *blind_summary["open_issues"]])
        notes.extend(["", "## 已选分析与限制", "", br_summary["decision"],
                      *br_summary["mandatory_manuscript_caveats"], "",
                      "先复核 s5_fact_packet.json 的来源，再用 manuscript prepare 将正文绑定至研究运行和参考文献。",
                      "", writing_audit.brief(design)])
        handoff.write_text("\n".join(notes) + "\n", encoding="utf-8")
        tex_path = pub_dir / "manuscript.tex"
        writing_render.write_data_chained_latex(
            tex_path,
            title=cfg.title,
            facts=packet["facts"],
            sections=[
                ("Results brief", (pub_dir / "results.md").read_text(encoding="utf-8")),
                ("Structured Results Table", (pub_dir / "table.md").read_text(encoding="utf-8")),
            ],
            figure_path=fig_path,
            caveats=br_summary.get("mandatory_manuscript_caveats") or [
                "Check the estimand and design assumptions before interpreting any estimate. Association alone does not establish causality."
            ],
        )

        state["stage_outputs"]["S5_DATA_CHAINED_PUBLICATION"] = {
            "numeric_binding": render_audit["numeric_binding"],
            "used_reviewed_author_drafts": use_author,
            "estimand_check": label_check,
            "writing_scope": "results_brief_only",
            "manuscript_review": "pending",
            "deliverables": {
                **render_audit["deliverables"],
                "sensitivity_forest.png": plot_rec["png_sha256"],
                "manuscript.tex": core.digest(tex_path),
                "writing_brief.md": core.digest(handoff),
            },
            "published_dir": str(pub_dir),
            "figure_path": str(fig_path),
        }
        state["completed_stages"].append("S5_DATA_CHAINED_PUBLICATION")
        _save_ckpt()

    # ── Stage 6: Visual QA (Programmatic + Optional VLM with Auto Re-Render Recovery) ──
    if "S6_VISUAL_AND_INTEGRITY_QA" not in state["completed_stages"]:
        publication = state["stage_outputs"][STAGES[4]]
        _check_deliverables(work_dir, publication)
        fig_path = Path(publication["figure_path"])
        sel_id = br_summary["selected_branch_id"]
        sel_out = br_summary["branches"][branch_explorer.selected_index(br_summary)]["output"]

        vqa = visual_qa.run_visual_qa(
            fig_path,
            caption=cfg.title,
            expected_numbers={"selected_branch": sel_id, "estimate": sel_out.get("estimate")},
            vlm_runner=vlm_runner,
        )
        visual_repaired = False
        if not vqa["automated_visual_qa_passed"]:
            # Auto-repair render with wider padding & clearer typography and re-audit once
            candidate = work_dir / ("visual_repair_" + uuid.uuid4().hex + ".png")
            repair = visual_qa.render_sensitivity_forest_plot(
                br_summary,
                candidate,
                title=cfg.title,
                x_label=cfg.x_label,
                null_value=cfg.null_value,
                dpi=300,
                pad_inches=0.40,
                font_size=11,
            )
            _check_deliverables(work_dir, publication)
            if core.digest(candidate) != repair["png_sha256"]:
                raise ValueError("Changed rerendered figure")
            candidate.replace(fig_path)
            publication["deliverables"][fig_path.name] = repair["png_sha256"]
            _save_ckpt()
            vqa = visual_qa.run_visual_qa(
                fig_path,
                caption=cfg.title,
                expected_numbers={"selected_branch": sel_id, "estimate": sel_out.get("estimate")},
                vlm_runner=vlm_runner,
            )
            visual_repaired = vqa["automated_visual_qa_passed"]

        _check_deliverables(work_dir, publication)
        core.json_write(work_dir / "s6_visual_qa.json", vqa)
        state["stage_outputs"]["S6_VISUAL_AND_INTEGRITY_QA"] = {
            "automated_visual_qa_passed": vqa["automated_visual_qa_passed"],
            "visual_repaired_automatically": visual_repaired,
            "human_visual_signoff": vqa["human_visual_signoff"],
            "programmatic_passed": vqa["programmatic_audit"]["passed"],
            "vlm_status": vqa["vlm_review"]["status"],
        }
        state["completed_stages"].append("S6_VISUAL_AND_INTEGRITY_QA")
        _save_ckpt()

    # Stage 7 records the memory policy and produces the manifest.
    if "S7_EVOLUTION_AND_MANIFEST" not in state["completed_stages"]:
        distilled: list[dict[str, Any]] = []
        if record_bank:
            # Distill from any branch self-heal traces
            for b in br_summary.get("branches", []):
                trace_p = branch_dir / f"branch_{b['branch_id']}" / "heal_trace.json"
                if trace_p.is_file():
                    distilled.extend(bank.distill_from_heal_trace(core.json_read(trace_p), family=cfg.design_family))
            distilled.extend(bank.distill_from_blind_loop(blind_summary, family=cfg.design_family))
            distilled.extend(bank.distill_from_branch_summary(br_summary, family=cfg.design_family))

            # Record co-occurrence only. Benefit requires a paired comparison.
            if retrieved_lessons and all(b.get("rounds_attempted", 1) == 1 and b.get("passed") for b in br_summary["branches"]):
                bank.record_first_pass([l["lesson_id"] for l in retrieved_lessons])

        state["stage_outputs"]["S7_EVOLUTION_AND_MANIFEST"] = {
            "memory_mode": "standalone_record" if record_bank else "read_only",
            "distilled_lessons_count": len(distilled),
            "memory_bank_path": str(bank_path),
            "bank_metrics": bank.load()["metrics"],
        }
        state["completed_stages"].append("S7_EVOLUTION_AND_MANIFEST")
        _save_ckpt()

    recheck_claims(state["stage_outputs"])
    pending = [f"evidence:{k}" for k in evidence["unresolved_ids"]]
    if not state["stage_outputs"][STAGES[4]]["used_reviewed_author_drafts"]:
        pending.extend(blind_summary["open_issues"] or ["review default brief"])
    if not state["stage_outputs"][STAGES[5]]["automated_visual_qa_passed"]:
        pending.append("visual checks failed")
    pending.extend(br_summary["mandatory_manuscript_caveats"])
    manifest = {
        "schema_version": 1,
        "resolution": {"state": "needs_work" if pending else "brief_checked",
                       "pending": pending, "scientific_approval": "UNVERIFIED"},
        "completed_at": core.now(),
        "code_sha256": core.code_fingerprint(),
        "study_id": cfg.study_id,
        "title": cfg.title,
        "status": "completed",
        "completed_stages": state["completed_stages"],
        "cross_model_pairing": pairing,
        "review_tier": cfg.review_tier,
        "checkpoint_mode": cfg.checkpoint_mode,
        "human_interventions": state["human_interventions"],
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "budget": budget.snapshot() if budget else None,
        "stage_outputs": state["stage_outputs"],
        "accounting": {
            "category": "autonomous_workflow_execution",
            "model_training": False,
            "optimizer_steps": 0,
            "human_peer_review": "pending",
            "human_visual_signoff": "pending",
        },
    }
    core.json_write(manifest_path, manifest)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="epistat autopilot", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    p_run = sub.add_parser("run", help="Run or resume a 7-stage autonomous epidemiology research pipeline from a config JSON")
    p_run.add_argument("--config", required=True, type=Path, help="Autopilot JSON config (proposal, data_csv, branches)")
    p_run.add_argument("--out-dir", required=True, type=Path)
    p_run.add_argument("--author-provider", default="openai", choices=PROVIDER_DEFAULTS)
    p_run.add_argument("--author-model", default=None)
    p_run.add_argument("--reviewer-provider", default="deepseek", choices=PROVIDER_DEFAULTS)
    p_run.add_argument("--reviewer-model", default=None)
    p_run.add_argument("--allow-network", action="store_true", help="Explicit opt-in for external LLM API calls (public data only)")
    p_run.add_argument("--max-cost-usd", type=float, default=0.50)
    p_run.add_argument("--max-calls", type=int, default=30)
    p_run.add_argument("--checkpoint-mode", choices=CHECKPOINT_MODES, default="autonomous")
    p_run.add_argument("--review-tier", choices=tuple(REVIEW_TIERS.keys()), default="strict_journal")
    p_run.add_argument("--resume", action="store_true")

    args = parser.parse_args(argv)
    isolation.check_io(core.ROOT, args.config, output=args.out_dir)
    raw = core.json_read(args.config)
    owner = isolation.check_io(core.ROOT, args.config, raw["data_csv"], raw.get("dictionary_path"),
                               output=args.out_dir)
    memory_bank.scoped_path(raw["data_csv"], raw.get("memory_bank_path"), work_dir=args.out_dir)
    if owner and owner.name != raw["study_id"]:
        raise isolation.WriteBoundary("Analysis configuration belongs to another study")
    branches = [BranchSpec(**b) for b in raw["branches"]]
    cfg = AutopilotConfig(
        study_id=raw["study_id"],
        title=raw["title"],
        proposal=raw["proposal"],
        data_csv=Path(raw["data_csv"]),
        branches=branches,
        dictionary_path=Path(raw["dictionary_path"]) if raw.get("dictionary_path") else None,
        design_family=raw.get("design_family", "general"),
        checkpoint_mode=args.checkpoint_mode,
        review_tier=args.review_tier,
        data_visibility=raw.get("data_visibility", "private"),
        max_heal_rounds=raw.get("max_heal_rounds", 6),
        max_review_rounds=raw.get("max_review_rounds", 8),
        scale_percent=bool(raw.get("scale_percent", False)),
        x_label=raw.get("x_label", "Estimate (95% CI)"),
        null_value=raw.get("null_value"),
        claims_to_verify=raw.get("claims_to_verify", []),
        memory_bank_path=Path(raw["memory_bank_path"]) if raw.get("memory_bank_path") else None,
    )
    budget = BudgetTracker(max_calls=args.max_calls, max_cost_usd=args.max_cost_usd)
    author_cfg = build_provider_config(args.author_provider, model=args.author_model, allow_network=args.allow_network)
    reviewer_cfg = build_provider_config(args.reviewer_provider, model=args.reviewer_model, allow_network=args.allow_network)
    try:
        manifest = run_autopilot(
            cfg,
            args.out_dir,
            author_runner=OpenAICompatibleRunner(author_cfg, budget=budget),
            reviewer_runner=OpenAICompatibleRunner(reviewer_cfg, budget=budget),
            budget=budget,
            resume=args.resume,
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{parser.prog}: {exc}\n")
    print(json.dumps({
        "status": manifest["status"],
        "resolution": manifest.get("resolution"),
        "completed_stages": manifest["completed_stages"],
        "cross_model_pairing": manifest.get("cross_model_pairing"),
        "budget": manifest.get("budget"),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
