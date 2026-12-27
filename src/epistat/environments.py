"""Unified 4-environment research engine with context-isolated 3-round blind review & task ledger.

Drives all four research environments through ONE shared core mechanism:
1. topic_protocol       - research question, estimand, data feasibility, proceed/narrow/abandon
2. literature_evidence  - verbatim quotation binding + independent semantic support judgment
3. statistical_analysis - executable analysis + independent R reference verification
4. writing_defense      - structured-result-bound prose/table/speech + denominator/unit/causal guard

Each environment independently binds its model, version, optional adapter, allowed tools,
role prompt, schemas, scorer, and isolated state directory, while sharing a single durable
task-ledger execution, blind-envelope isolation, revision, and recovery loop.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import difflib
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Callable

from . import core, isolation, tasks
from .model_runner import ModelConfig, ModelRequest, ModelRunRecord, ModelRunner

ENV_IDS: tuple[str, ...] = (
    "topic_protocol",
    "literature_evidence",
    "statistical_analysis",
    "writing_defense",
)

ENV_TO_TASK_ROLE = {
    "topic_protocol": "protocol",
    "literature_evidence": "literature",
    "statistical_analysis": "experiment",
    "writing_defense": "writing",
}

FORBIDDEN_BLIND_KEYS = {
    "author", "author_id", "author_model", "round", "round_index", "attempt",
    "previous_feedback", "prior_reviews", "chat_history", "conversation_history",
    "hidden_reference", "gold_answer", "reference_answer", "expected_verdict",
}

FORBIDDEN_BLIND_TEXT_PATTERNS = (
    re.compile(r"\b(?:round|attempt)\s*[#:]?\s*(?:[1-9]|1[0-2])\b", re.IGNORECASE),
    re.compile(r"第\s*(?:[1-9]|1[0-2]|[一二三四五六七八九十]|十[一二])\s*轮"),
    re.compile(r"(?:上轮|上一轮)(?:评审|意见|反馈)"),
)


@dataclass
class EnvironmentSpec:
    """Declarative configuration for one of the four research environments."""

    env_id: str
    display_name: str
    task_role: str
    model_config: ModelConfig
    allowed_tools: tuple[str, ...]
    role_rules: str
    input_fields: tuple[str, ...]
    output_fields: tuple[str, ...]
    scorer_id: str
    rubric: str
    state_dir: str
    frozen: bool = False
    frozen_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["model_config"] = self.model_config.to_dict()
        d["allowed_tools"] = list(self.allowed_tools)
        d["input_fields"] = list(self.input_fields)
        d["output_fields"] = list(self.output_fields)
        return d

    def fingerprint(self) -> str:
        payload = self.to_dict()
        payload.pop("frozen", None)
        payload.pop("frozen_sha256", None)
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def default_environments(
    state_root: Path,
    base_model: ModelConfig | None = None,
    *,
    overrides: dict[str, ModelConfig] | None = None,
) -> dict[str, EnvironmentSpec]:
    """Build all four research environments backed by one shared base model (or per-env overrides)."""
    base = base_model or ModelConfig()
    ov = overrides or {}
    root = Path(state_root)
    return {
        "topic_protocol": EnvironmentSpec(
            env_id="topic_protocol",
            display_name="选题与方案",
            task_role="protocol",
            model_config=ov.get("topic_protocol", base),
            allowed_tools=("topic-check", "literature", "radar"),
            role_rules=(
                "明确研究对象、估计目标、必要字段、时间顺序、替代解释和停止条件；"
                "先核对数据字典与交集样本再做推进/收窄/放弃决策；禁止按预实验 P 值筛题；"
                "预期结果接近零但数据充分且有公共卫生意义的好题应通过。"
            ),
            input_fields=("research_question", "data_path", "dictionary", "anchor_papers"),
            output_fields=("target_population", "estimand", "required_fields", "temporal_order", "stop_conditions", "decision", "rationale"),
            scorer_id="feasibility_scorer",
            rubric="核查目标人群、估计目标、关键变量、测量时点、交集样本与停止条件是否与实测数据一致，并确认未按 P 值筛题。",
            state_dir=str(root / "topic_protocol"),
        ),
        "literature_evidence": EnvironmentSpec(
            env_id="literature_evidence",
            display_name="文献与证据",
            task_role="literature",
            model_config=ov.get("literature_evidence", base),
            allowed_tools=("claim-check", "search", "context"),
            role_rules=(
                "只依据允许阅读的原文判断主张，返回精确原文位置、逐字短引、四类支持程度、"
                "适用人群/时窗范围与可接受改写；仅元数据不可支持实证结论。"
            ),
            input_fields=("claim", "source_snapshot"),
            output_fields=("verdict", "citations", "population", "time", "reason", "rewrite"),
            scorer_id="claim_evidence_scorer",
            rubric="核对引文是否为原文逐字匹配、位置是否准确、适用人群与时窗是否忠实、支持程度与改写是否越界。",
            state_dir=str(root / "literature_evidence"),
        ),
        "statistical_analysis": EnvironmentSpec(
            env_id="statistical_analysis",
            display_name="统计分析",
            task_role="experiment",
            model_config=ov.get("statistical_analysis", base),
            allowed_tools=("domain-estimate", "rscript_readonly_data"),
            role_rules=(
                "保留完整抽样设计框（权重、层、PSU 与零贡献整群），派生亚总体并交付可执行分析代码、"
                "完整分母、成员清单、点估计、标准误、有限设计自由度与置信区间；不得读取参考答案。"
            ),
            input_fields=("statistical_question", "data_path", "spec_path", "dictionary"),
            output_fields=("code", "metrics", "observed_member_ids", "summary_text"),
            scorer_id="benchmark_layered_scorer",
            rubric="核查入组样本与成员、抽样设计与零贡献整群保留、权重、点估计、有限自由度区间及边界声明。",
            state_dir=str(root / "statistical_analysis"),
        ),
        "writing_defense": EnvironmentSpec(
            env_id="writing_defense",
            display_name="写作与答辩",
            task_role="writing",
            model_config=ov.get("writing_defense", base),
            allowed_tools=("writing-render", "writing-check", "export_preview"),
            role_rules=(
                "按任务所给文件名返回结果段、表格和答辩稿。结果段直接回答研究问题，分清主分析、敏感性分析与后备分析。"
                "说明分母、估计尺度及精度。证据缺失时保留限制，不声称稳健、等效或创新。答辩稿解释判断，避免复读整张表。"
                "所有数字、分母、区间与 P 值必须通过 {{number:...}} 绑定至已验证结果字段；"
                "严格区分百分点与百分比、符合条件人数与可观测分析分母，禁止将横断面关联写成因果。"
            ),
            input_fields=("verified_result_packet", "design_kind", "limits"),
            output_fields=("results_template", "table_template", "speech_template"),
            scorer_id="writing_binding_scorer",
            rubric="逐段核对估计与不确定性、分母及单位和唯一来源。检查是否回答主问题、遗漏相反结果或后备分析、将关联写成因果或越界。给出原句和具体修改理由。",
            state_dir=str(root / "writing_defense"),
        ),
    }


def _strip_forbidden_keys(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_forbidden_keys(v)
            for k, v in obj.items()
            if str(k).lower() not in FORBIDDEN_BLIND_KEYS
        }
    if isinstance(obj, list):
        return [_strip_forbidden_keys(item) for item in obj]
    return obj


def build_blind_envelope(
    envelope_dir: Path,
    *,
    anonymous_output: Any,
    allowed_evidence: dict[str, Any],
    rubric: str,
) -> dict[str, Any]:
    """Construct a mechanically sanitized blind-review envelope containing ONLY allowed material."""
    envelope_dir = Path(envelope_dir)
    envelope_dir.mkdir(parents=True, exist_ok=True)
    clean_output = _strip_forbidden_keys(anonymous_output)
    clean_evidence = _strip_forbidden_keys(allowed_evidence)
    envelope = {
        "anonymous_submission": clean_output,
        "allowed_evidence": clean_evidence,
        "rubric": rubric,
    }
    envelope_path = envelope_dir / "blind_envelope.json"
    core.json_write(envelope_path, envelope)
    audit = audit_blind_envelope(envelope_path)
    core.json_write(envelope_dir / "envelope_audit.json", audit)
    if not audit["passed"]:
        raise ValueError(f"Blind review envelope failed isolation audit: {audit['violations']}")
    return {"envelope_path": str(envelope_path), "envelope": envelope, "audit": audit}


def audit_blind_envelope(envelope_path: Path) -> dict[str, Any]:
    """Mechanically verify that a blind-review envelope leaks no author/round/prior/reference metadata."""
    raw = Path(envelope_path).read_text(encoding="utf-8")
    data = json.loads(raw)
    violations: list[str] = []

    def walk(node: Any, path: str = "$") -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if str(k).lower() in FORBIDDEN_BLIND_KEYS:
                    violations.append(f"forbidden_key:{path}.{k}")
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{path}[{i}]")
        elif isinstance(node, str):
            for pat in FORBIDDEN_BLIND_TEXT_PATTERNS:
                m = pat.search(node)
                if m:
                    violations.append(f"forbidden_text:{path}:{m.group(0)}")

    walk(data)
    return {
        "passed": not violations,
        "envelope_sha256": core.digest(envelope_path),
        "violations": violations,
    }


def _filter_allowed_feedback(blind_verdict: dict[str, Any]) -> dict[str, Any]:
    """Return ONLY permitted revision comments to the author (stripping reviewer identity & internal meta)."""
    return {
        "decision": blind_verdict.get("decision", "revise"),
        "actionable_comments": list(blind_verdict.get("actionable_comments", [])),
    }


def _compute_diff(before: Any, after: Any) -> str:
    a_lines = json.dumps(before, ensure_ascii=False, indent=2, sort_keys=True).splitlines()
    b_lines = json.dumps(after, ensure_ascii=False, indent=2, sort_keys=True).splitlines()
    return "\n".join(difflib.unified_diff(a_lines, b_lines, fromfile="pre_review", tofile="post_revision", lineterm=""))


def run_blind_review_loop(
    study_dir: Path,
    env: EnvironmentSpec,
    task_id: str,
    task_input: dict[str, Any],
    allowed_evidence: dict[str, Any],
    *,
    author_runner: ModelRunner,
    reviewer_runner: ModelRunner,
    scorer: Callable[[Any], dict[str, Any]],
    max_rounds: int = 3,
    extra_rubric: str = "",
) -> dict[str, Any]:
    """Run up to `max_rounds` context-isolated blind review & revision rounds backed by tasks.py ledger.

    - Each round invokes `author_runner` with a fresh ModelRequest (zero implicit chat history)
      and `reviewer_runner` with a mechanically audited `blind_envelope.json`.
    - Records every round's pre-review output, blind verdict, actual edits, post-revision output,
      diff, and independent scorer results.
    - If blind review finds no actionable issues, stops honestly without fabricating edits.
    - Reports `first_attempt_score` and `final_revised_score` separately.
    """
    if type(max_rounds) is not int or not 1 <= max_rounds <= 12:
        raise ValueError("Blind review allows 1 to 12 attempts")
    study_dir = Path(study_dir).resolve()
    env_state = Path(env.state_dir)
    env_state.mkdir(parents=True, exist_ok=True)
    run_dir = env_state / task_id
    run_dir.mkdir(parents=True, exist_ok=True)

    # Persist environment configuration & input fingerprint
    input_path = run_dir / "task_input.json"
    core.json_write(input_path, task_input)
    input_rel = input_path.relative_to(study_dir).as_posix() if input_path.is_relative_to(study_dir) else str(input_path)

    # Plan durable task in tasks.py ledger (supports dispatch, submit, blind review, revision, recovery!)
    ledger_path = study_dir / "workflow/tasks/ledger.json"
    rev_limit = max_rounds - 1
    task_spec = {
        "id": task_id,
        "role": env.task_role,
        "goal": f"Execute {env.display_name} ({env.env_id}) blind-review loop for {task_id}",
        "inputs": [input_rel] if input_path.is_relative_to(study_dir) else [],
        "acceptance": ["blind_envelope_isolation", "rubric_substantive_review"],
    }
    if not ledger_path.exists():
        tasks.plan_tasks(study_dir, [task_spec], max_revision_rounds=rev_limit, dry_experiment=True)
    else:
        status_now = tasks.task_status(study_dir, refresh=False)
        max_rounds = min(max_rounds, 1 + status_now["max_revision_rounds"])
        if task_id not in status_now["tasks"]:
            existing_rev = status_now.get("max_revision_rounds", 2)
            tasks.plan_tasks(study_dir, [task_spec], max_revision_rounds=existing_rev, dry_experiment=True)

    rounds_log: list[dict[str, Any]] = []
    first_attempt_score: dict[str, Any] | None = None
    final_score: dict[str, Any] | None = None
    final_output: Any = None
    allowed_feedback: dict[str, Any] | None = None
    current_draft: Any = None
    stopped_reason = "max_rounds_reached"

    open_issues = []
    substantive = set()
    for r_idx in range(1, max_rounds + 1):
        # 1. Dispatch durable attempt in tasks.py ledger
        actor_name = f"author-{env.env_id}-{author_runner.config.model}"
        started_ledger = tasks.task_start(study_dir, task_id, actor_name)
        attempt = started_ledger["tasks"][task_id]["attempts"][-1]
        attempt_dir = Path(attempt["output_dir"])
        attempt_dir.mkdir(parents=True, exist_ok=True)

        # 2. Fresh-context author invocation (pre-review for round 1, or revision based ONLY on allowed feedback)
        author_payload: dict[str, Any] = {
            "task_input": task_input,
            "allowed_evidence": allowed_evidence,
        }
        if current_draft is not None and allowed_feedback is not None:
            author_payload["previous_draft"] = current_draft
            author_payload["allowed_feedback"] = allowed_feedback

        author_req = ModelRequest(
            env_id=env.env_id,
            role="author",
            system_prompt=env.role_rules,
            user_payload=author_payload,
            allowed_tools=env.allowed_tools,
        )
        author_rec: ModelRunRecord = author_runner.invoke(author_req)
        core.json_write(attempt_dir / "author_run_record.json", author_rec.to_dict())

        pre_output = author_rec.output
        core.json_write(attempt_dir / "output.json", {"output": pre_output, "exit_status": author_rec.exit_status})
        pre_score = scorer(pre_output) if author_rec.exit_status == "ok" else {
            "passed": False,
            "execution_status": author_rec.exit_status,
            "error": author_rec.error,
        }
        if first_attempt_score is None:
            first_attempt_score = pre_score

        # Submit durable attempt to tasks.py ledger
        tasks.task_submit(
            study_dir,
            task_id,
            actor=actor_name,
            artifacts=[{"path": "output.json", "kind": "candidate", "note": f"env={env.env_id} round={r_idx}"}],
            operations=[f"env={env.env_id} round={r_idx} model={author_rec.model} status={author_rec.exit_status}"],
            gaps=[] if pre_score.get("passed") else [str(pre_score.get("first_error_layer") or pre_score.get("error") or "needs_review")],
        )

        # 3. Mechanically build & audit isolated blind-review envelope (NO author, NO round, NO prior history, NO ref!)
        env_bundle = build_blind_envelope(
            attempt_dir / "blind_review_envelope",
            anonymous_output=pre_output,
            allowed_evidence=allowed_evidence,
            rubric=env.rubric + ("\n" + extra_rubric if extra_rubric else ""),
        )

        # 4. Fresh-context blind reviewer invocation
        reviewer_req = ModelRequest(
            env_id=env.env_id,
            role="blind_reviewer",
            system_prompt=(
                "你是独立盲审员。只依据盲审包内的匿名稿件、允许证据与固定量表做客观判断；"
                "优先提出最强替代解释，复核人群、参照、效应方向、缺失与失败分母、因果越界，查找修复引入的新问题。"
                "逐条指出位置、反例和可验证的关闭条件。阴性发现本身不是缺陷。"
                "若未发现实质缺陷则直接给出 decision='accept' 且 actionable_comments=[]，绝不为凑轮次制造修改。"
            ),
            user_payload=env_bundle["envelope"],
            allowed_tools=(),
        )
        reviewer_rec: ModelRunRecord = reviewer_runner.invoke(reviewer_req)
        core.json_write(attempt_dir / "reviewer_run_record.json", reviewer_rec.to_dict())

        verdict_raw = reviewer_rec.output if isinstance(reviewer_rec.output, dict) else {
            "decision": "revise",
            "actionable_comments": [str(reviewer_rec.output or reviewer_rec.error or "reviewer_error")],
        }
        decision = verdict_raw.get("decision", "revise")
        rejected = decision == "reject" and reviewer_rec.exit_status == "ok"
        raw_comments = verdict_raw.get("actionable_comments")
        if (reviewer_rec.exit_status != "ok" or not isinstance(raw_comments, list)
                or any(not isinstance(c, str) or not c.strip() for c in raw_comments)):
            decision, comments = "revise", ["Review unavailable or malformed. Repeat independent validation."]
        else:
            comments = list(raw_comments)
        if pre_score.get("passed") is not True:
            decision = "revise"
            if not comments and not pre_score.get("binding_errors"):
                comments.append("Mechanical checks failed: " + str(pre_score.get("first_error_layer") or "verify output"))
        if decision != "accept" and not comments and not pre_score.get("binding_errors"):
            comments = ["Reviewer did not accept. Check against every criterion."]
        if decision not in {"accept", "revise", "reject"}:
            decision = "revise"

        # A missed binding is an actionable defect even if the reviewer overlooks it.
        if env.env_id == "writing_defense" and pre_score.get("binding_errors"):
            comments = list(dict.fromkeys([*map(str, comments), *pre_score["binding_errors"]]))
            decision = "revise"

        # Preserve qualitative findings across rounds. The blind pass never sees previous comments.
        verified = {}
        if pre_score.get("passed") is True and decision == "accept" and not comments and open_issues:
            if current_draft == pre_output:
                comments = list(open_issues)
            elif substantive:
                followup = reviewer_runner.invoke(ModelRequest(
                    env_id=env.env_id, role="verify_repairs",
                    system_prompt="核对本轮证据能否逐条关闭已记录问题。返回 verified 对象，以问题原文为键，修复证据位置为值。未解决的不要填写。",
                    user_payload={"current": env_bundle["envelope"], "findings": sorted(substantive)},
                    allowed_tools=(),
                ))
                core.json_write(attempt_dir / "repair_verification.json", followup.to_dict())
                if followup.exit_status == "ok" and isinstance(followup.output, dict):
                    evidence = followup.output.get("verified")
                    if isinstance(evidence, dict):
                        verified = {k: v for k, v in evidence.items() if k in substantive
                                    and isinstance(v, str) and v.strip()}
                substantive.difference_update(verified)
                comments = sorted(substantive)
            if comments:
                decision = "revise"
        elif decision != "accept" or comments:
            # Mechanical faults are rechecked by the scorer. Qualitative findings need located evidence.
            if isinstance(raw_comments, list):
                substantive.update(c for c in raw_comments if isinstance(c, str) and c.strip())
            comments = list(dict.fromkeys(comments + sorted(substantive)))
        # 5. Record blind review in tasks.py ledger
        ledger_decision = "accept" if (decision == "accept" and not comments) else "revise"
        if rejected:
            ledger_decision = "reject"
        repeated = (len(rounds_log) >= 2 and ledger_decision != "accept"
                    and all(r["pre_review_output"] == pre_output and r["issues"] == comments
                            for r in rounds_log[-2:]))
        open_issues = comments
        review_note = "Blind review accepted with zero actionable issues." if ledger_decision == "accept" else "; ".join(str(c) for c in comments[:5])
        tasks.task_review(
            study_dir,
            task_id,
            reviewer=f"blind-reviewer-{reviewer_rec.model}",
            decision=ledger_decision,
            checks=[
                {
                    "criterion": "blind_envelope_isolation",
                    "passed": bool(env_bundle["audit"]["passed"]),
                    "evidence": f"envelope_sha256={env_bundle['audit']['envelope_sha256']}",
                },
                {
                    "criterion": "rubric_substantive_review",
                    "passed": ledger_decision == "accept",
                    "evidence": review_note,
                },
            ],
            findings=[] if ledger_decision == "accept" else [str(c) for c in comments[:10]],
            coordinator=started_ledger["coordinator"] if ledger_decision == "accept" else None,
        )

        # 6. Apply revision ONLY if reviewer found actionable issues and author is not already accepted
        round_entry: dict[str, Any] = {
            "round": r_idx,
            "attempt_id": attempt["attempt_id"],
            "author_record": author_rec.to_dict(),
            "reviewer_record": reviewer_rec.to_dict(),
            "envelope_audit": env_bundle["audit"],
            "pre_review_output": pre_output,
            "pre_review_score": pre_score,
            "blind_verdict": verdict_raw,
            "issues": comments,
            "effective_decision": ledger_decision,
            "verified_repairs": verified,
            "new_findings": [c for c in comments if not rounds_log or c not in rounds_log[-1]["issues"]],
            "diff_from_previous": _compute_diff(current_draft, pre_output) if current_draft is not None else "",
        }

        current_draft = pre_output
        final_output = pre_output
        final_score = pre_score
        rounds_log.append(round_entry)

        if ledger_decision == "accept":
            stopped_reason = "blind_review_accepted_no_issues"
            break
        if rejected:
            stopped_reason = "rejected"
            break
        if repeated:
            stopped_reason = "stalled"
            break
        allowed_feedback = _filter_allowed_feedback({"decision": decision, "actionable_comments": comments})

    summary = {
        "schema_version": 1,
        "env_id": env.env_id,
        "env_fingerprint": env.fingerprint(),
        "task_id": task_id,
        "accounting": {
            "category": "workflow_improvement_and_evaluation",
            "model_training": False,
            "optimizer_steps": 0,
            "trainable_weights_updated": False,
        },
        "model_used": env.model_config.to_dict(),
        "code_sha256": core.code_fingerprint(),
        "input_sha256": core.digest(input_path),
        "rounds_executed": len(rounds_log),
        "max_rounds": max_rounds,
        "stopped_reason": stopped_reason,
        "open_issues": open_issues,
        "closure": "reviewed" if stopped_reason == "blind_review_accepted_no_issues" else "unresolved",
        "first_attempt_score": first_attempt_score,
        "final_revised_score": final_score,
        "final_output": final_output,
        "rounds": rounds_log,
    }
    core.json_write(run_dir / "blind_loop_summary.json", summary)
    return summary


def freeze_environment(env: EnvironmentSpec, out_path: Path) -> dict[str, Any]:
    """Freeze an environment specification with its exact SHA-256 fingerprint for unseen transfer testing."""
    fp = env.fingerprint()
    env.frozen = True
    env.frozen_sha256 = fp
    record = {
        "schema_version": 1,
        "frozen_at": core.now(),
        "code_sha256": core.code_fingerprint(),
        "environment": env.to_dict(),
        "frozen_sha256": fp,
    }
    core.json_write(out_path, record)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="epistat env", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p_ls = sub.add_parser("list", help="Inspect the four unified research environment definitions")
    p_ls.add_argument("--state-root", type=Path, default=core.ROOT / "workflow" / "environments")
    p_ls.add_argument("--model", default="frozen-base-v1")
    p_ls.add_argument("--adapter-id", default=None)
    p_ls.add_argument("--adapter-path", default=None)

    p_fr = sub.add_parser("freeze", help="Freeze one environment specification with its SHA-256 fingerprint")
    p_fr.add_argument("env_id", choices=ENV_IDS)
    p_fr.add_argument("--out", required=True, type=Path)
    p_fr.add_argument("--model", default="frozen-base-v1")
    p_fr.add_argument("--adapter-id", default=None)
    p_fr.add_argument("--adapter-path", default=None)

    args = parser.parse_args(argv)
    base = ModelConfig(model=args.model, adapter_id=args.adapter_id, adapter_path=args.adapter_path)
    envs = default_environments(getattr(args, "state_root", core.ROOT / "workflow" / "environments"), base)
    if args.action == "list":
        print(json.dumps({k: {**v.to_dict(), "fingerprint": v.fingerprint()} for k, v in envs.items()}, ensure_ascii=False, indent=2))
        return 0
    if args.action == "freeze":
        isolation.check_io(core.ROOT, args.adapter_path, output=args.out)
        rec = freeze_environment(envs[args.env_id], args.out)
        print(json.dumps(rec, ensure_ascii=False, indent=2))
        return 0
    return 1


def blind_envelope_main(argv: list[str] | None = None) -> int:
    """Zero-API-key native CLI to build & audit blind-review envelopes for Codex/Antigravity subagents."""
    parser = argparse.ArgumentParser(prog="epistat blind-envelope", description="Build or audit zero-leakage blind-review envelopes")
    sub = parser.add_subparsers(dest="action", required=True)

    p_bld = sub.add_parser("build", help="Sanitize submission + allowed evidence into an audited blind_envelope.json")
    p_bld.add_argument("--env", choices=ENV_IDS, required=True)
    p_bld.add_argument("--submission", required=True, type=Path, help="Candidate output JSON or Markdown/text file")
    p_bld.add_argument("--evidence", type=Path, default=None, help="Optional allowed evidence JSON file")
    p_bld.add_argument("--rubric", default=None, help="Optional custom rubric override")
    p_bld.add_argument("--out-dir", required=True, type=Path, help="Directory to write blind_envelope.json & envelope_audit.json")

    p_aud = sub.add_parser("audit", help="Mechanically verify an existing blind_envelope.json leaks no forbidden metadata")
    p_aud.add_argument("--envelope", required=True, type=Path)

    args = parser.parse_args(argv)
    if args.action == "audit":
        res = audit_blind_envelope(args.envelope)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["passed"] else 2

    isolation.check_io(core.ROOT, args.submission, args.evidence, output=args.out_dir)
    sub_path = Path(args.submission).resolve()
    if sub_path.suffix.lower() == ".json":
        anon_out: Any = core.json_read(sub_path)
    else:
        anon_out = {"filename": sub_path.name, "content": sub_path.read_text(encoding="utf-8-sig")}

    allowed_ev = core.json_read(args.evidence) if args.evidence is not None else {}
    default_rubric = default_environments(args.out_dir, ModelConfig())[args.env].rubric
    bundle = build_blind_envelope(
        args.out_dir,
        anonymous_output=anon_out,
        allowed_evidence=allowed_ev,
        rubric=args.rubric or default_rubric,
    )
    print(json.dumps({
        "envelope_path": bundle["envelope_path"],
        "audit": bundle["audit"],
        "native_subagent_instruction": (
            f"Read ONLY '{bundle['envelope_path']}'. Act as an independent blind reviewer under the enclosed rubric. "
            "Do not inspect parent task history or author identity. Return JSON: "
            "{\"decision\": \"accept\"|\"revise\"|\"reject\", \"actionable_comments\": [...]}"
        ),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
