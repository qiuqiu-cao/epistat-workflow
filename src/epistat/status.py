"""Fast, read-only inventory. Recorded task states are not live actor states."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path

from . import core
from .runtime import resolve_rscript


def _read_object(path):
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def _inventory(scope):
    path = scope / "workflow/tasks/ledger.json"
    result = {"scope": scope.name, "path": str(scope), "ledger": str(path),
              "status": "no_ledger", "counts": {}, "attention": [], "gates": [], "errors": []}
    if path.is_file():
        try:
            ledger = _read_object(path)
            if ledger.get("schema_version") != 1 or not isinstance(ledger.get("tasks"), dict):
                raise ValueError("Unsupported task ledger schema")
            if ledger.get("study_id") != scope.name or Path(ledger.get("study_root", "")).resolve() != scope.resolve():
                raise ValueError("Task ledger belongs to a different directory")
            tasks = ledger["tasks"]
            from .tasks import STATES
            if any(not isinstance(t, dict) or t.get("state") not in STATES for t in tasks.values()):
                raise ValueError("Invalid recorded task state")
            result.update(status="recorded_only", revision=ledger.get("revision"),
                          counts=dict(sorted(Counter(t["state"] for t in tasks.values()).items())))
            for key, task in tasks.items():
                deps = task.get("depends_on", [])
                if not isinstance(deps, list) or any(not isinstance(d, str) or d not in tasks for d in deps):
                    raise ValueError(f"Invalid task dependencies: {key}")
                blocked = [d for d in deps if tasks[d]["state"] != "accepted"]
                if task["state"] != "accepted":
                    result["attention"].append({"id": key, "state": task["state"], "blocked_by": blocked})
        except (OSError, ValueError, TypeError) as exc:
            result.update(status="invalid", counts={}, attention=[])
            result["errors"].append({"path": str(path), "detail": str(exc)})
    # A recorded allow flag is not a validated formal review. Never combine gate
    # files into approval or pick the newest file as scientific authority.
    for gate in sorted((scope / "protocol").glob("method_gate*.json")):
        try:
            value = _read_object(gate)
            conditions = value.get("release_conditions", [])
            if not isinstance(conditions, list) or any(not isinstance(c, dict) for c in conditions):
                raise ValueError("Invalid release conditions")
            blocked = value.get("formal_allowed") is False or any(c.get("met") is not True for c in conditions)
            result["gates"].append({"path": str(gate), "recorded_formal_allowed": value.get("formal_allowed"),
                                    "status": "recorded_block" if blocked else "requires_formal_review"})
        except (OSError, ValueError, TypeError) as exc:
            result["errors"].append({"path": str(gate), "detail": str(exc)})
    return result


def _research(scope):
    """Rebuild dry status from local evidence. Do not disclose study results or private exception text."""
    from . import finish
    out = dict(status="not_started", checked_cases=0, case_ledgers=0, actions=[], blockers=[],
               local_handoff=False, saved_packet="absent", formal_review_effect="none")
    try:
        if scope.resolve() != scope:
            raise ValueError("Redirected study")
        if not any((scope / name).exists() for name in (
                "protocol/discovery.json", "workflow/challenges", "workflow/dry", "workflow/dry_runs",
                "workflow/discovery", "workflow/finish/current.json")) and not finish._paused(scope):
            return out
        report = finish.inspect_study(scope)
        saved = finish._local(scope, "workflow/finish/current.json")
        if saved.exists():
            prior = _read_object(saved)
            out["saved_packet"] = ("no_handoff" if "handoff" not in prior else
                                   "current" if prior == report else "stale")
        out.update(status=report["status"], checked_cases=len(report["checked_cases"]),
                   case_ledgers=len(report["ledgers"]), local_handoff="handoff" in report,
                   actions=[{k: row[k] for k in ("action", "case", "remaining") if k in row}
                            for row in report["actions"]],
                   blockers=[{k: row[k] for k in ("reason", "case", "cases") if k in row}
                             for row in report["blockers"]])
    except finish.INVALID:
        out.update(status="blocked", blockers=[{"reason": "revalidate_study"}], saved_packet="unverified")
    return out


def collect_status(root=None, study=None, *, research=False):
    root = Path(root or core.ROOT).resolve()
    if study and study != "project":
        import re
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", study):
            raise ValueError("Invalid study ID")
        scope = root / "studies" / study
        if not scope.is_dir() or not scope.resolve().is_relative_to(root / "studies"):
            raise ValueError(f"Study directory missing or outside project: {study}")
        scopes = [scope]
    else:
        studies = root / "studies"
        scopes = [root]
        if study != "project" and studies.is_dir():
            scopes += [p for p in sorted(studies.iterdir()) if p.is_dir() and p.resolve().is_relative_to(studies)]
    try:
        r = {"status": "located_not_probed", **resolve_rscript()}
    except RuntimeError as exc:
        r = {"status": "unavailable", "error": str(exc)}
    results = [_inventory(scope) for scope in scopes]
    for scope, item in zip(scopes, results, strict=True):
        if research and scope != root:
            item["research"] = _research(scope)
    attention = any(s["errors"] or s.get("research", {}).get("blockers")
                    or s.get("research", {}).get("saved_packet") == "stale" for s in results)
    return {"schema_version": 1, "project": str(root), "read_only": True,
            "scope": ("local dry evidence rechecked; no actor-liveness or scientific approval" if research else
                      "project ledger and studies/ only; recorded state, no freshness or actor-liveness verification"),
            "scientific_approval": "not_evaluated", "r": r, "scopes": results,
            "status": "attention" if r["status"] == "unavailable" or attention else "inventory_complete"}


def format_status(report):
    lines = [f"项目：{report['project']}", "只读总览：任务为账本记录，未核验输入是否变化，也未查询代理是否仍运行。"]
    if any("research" in item for item in report["scopes"]):
        lines[1] = "已只读回查干实验材料。任务状态取自账本，代理是否仍在运行需另查。"
    r = report["r"]
    lines.append(f"R：{r['path']}（来源：{r['source']}；尚未执行检查）" if r["status"] != "unavailable" else f"R：{r['error']}")
    for scope in report["scopes"]:
        counts = ", ".join(f"{key}={value}" for key, value in scope["counts"].items()) or scope["status"]
        lines.append(f"\n{scope['scope']}：{counts}")
        if "research" in scope:
            dry = scope["research"]
            lines.append(f"  干实验 [{dry['status']}] 已登记复核 {dry['checked_cases']} / 已建账 {dry['case_ledgers']}。"
                         f"本地材料 [{dry['saved_packet']}]")
            for row in dry["actions"]:
                lines.append(f"  下一步 {row['case']}  {row['action']}")
            for block in dry["blockers"]:
                lines.append(f"  待解决 {block.get('case') or scope['scope']}  {block['reason']}")
        # Keep the terminal compact; JSON includes every outstanding task.
        priority = {"running": 0, "submitted": 1, "interrupted": 2, "failed": 3, "revision_requested": 4}
        attention = sorted(scope["attention"], key=lambda t: (priority.get(t["state"], 5), t["id"]))
        for task in attention[:5]:
            blocked = f"；等待 {', '.join(task['blocked_by'])}" if task["blocked_by"] else ""
            lines.append(f"  {task['id']} [{task['state']}]{blocked}")
        if len(attention) > 5:
            lines.append(f"  另有 {len(attention)-5} 项，使用 --json 查看完整记录。")
        for gate in scope["gates"]:
            lines.append(f"  科研门槛：{Path(gate['path']).name} [{gate['status']}]")
        for error in scope["errors"]:
            lines.append(f"  读取失败：{error['path']}：{error['detail']}")
    lines += ["\n下一步：scripts\\run.ps1 doctor 检查统计环境；scripts\\health_current.py 核对依赖锁。",
              "任务详情：scripts\\run.ps1 task status project 只读。使用研究名时会刷新该题任务的失效状态。",
              "科研门槛与机器可用性分别判断；正式实验仍须通过原有 plan-review 和 --review 校验。"]
    return "\n".join(lines)
