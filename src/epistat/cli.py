from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys
import importlib.metadata
from typing import Any
from .core import ROOT, study_path, load_config, resolve_study, new_study, new_general_study, r_info, create_run, execute_r, json_read, json_write, digest

def doctor(all_tools: bool = False) -> int:
    info: dict[str, Any] = {"project": str(ROOT), "python": sys.version.split()[0], "isolated_python": Path(sys.prefix).resolve() == (ROOT / ".venv").resolve(),
            "unicode_path": any(ord(c)>127 for c in str(ROOT)), "status": "ready"}
    info["python_packages"] = {}
    missing = []
    for name in ["numpy", "pandas", "scipy", "matplotlib", "PyYAML", "requests", "pyreadstat"]:
        try:
            info["python_packages"][name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            info["python_packages"][name] = "MISSING"; missing.append(name)
    try:
        from .runtime import resolve_rscript
        info["r_runtime"] = resolve_rscript()
        info["r"] = r_info()
        if "MISSING" in info["r"].values(): info["status"] = "missing_r_dependencies"
    except Exception as exc:
        info.update(status="r_unavailable", error=str(exc))
    if missing:
        info.update(status="missing_python_dependencies", missing_python_dependencies=missing)
    if all_tools:
        from .capabilities import tool_capabilities
        info["tools"] = tool_capabilities()
        if info["tools"]["status"] != "ready" and info["status"] == "ready":
            info["status"] = "incomplete_tools"
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0 if info["status"] == "ready" and info["isolated_python"] else 1

def simulate(args: argparse.Namespace) -> Path:
    from .reporting import report_run
    study, config = load_config(args.study)
    review_id = getattr(args, "review", None)
    if review_id and args.profile != "formal":
        raise ValueError("--review is only applicable to the formal profile")
    run = create_run(study, config, "simulate", args.profile, args.resume,
                     extra={"formal_review_id": review_id} if review_id else None)
    execute_r(run, {"operation": "simulate", "config": config, "profile": args.profile,
                   "checkpoint_dir": str(run / "checkpoints")}, config)
    report_run(run)
    return run

def analyze(args: argparse.Namespace) -> Path:
    from .data import prepare_nhanes
    from .reporting import report_run
    study, config = load_config(args.study)
    data, audit = prepare_nhanes(study, config)
    run = create_run(study, config, "analyze", extra={"data_sha256": digest(data), "raw_manifest_sha256": digest(study / "data/raw/download_manifest.json")})
    json_write(run / "nhanes_audit.json", audit)
    execute_r(run, {"operation": "analyze", "config": config, "data_path": str(data), "output_path": str(run / "analysis_results.json")}, config)
    report_run(run)
    return run

def _resolve_study(name: str):
    """Resolve simulation or general studies while preserving cli.load_config hooks."""
    try:
        return load_config(name)
    except FileNotFoundError:
        return resolve_study(name)


def main() -> None:
    from .isolation import WriteBoundary, research_command
    # General tools have no authority to create or update raw data, seals or review records.
    generic = {"bounds", "visual-qa", "topic-check", "branch-explore", "r-sandbox", "writing-render", "preflight",
               "domain-estimate", "autopilot", "blind-envelope", "radar", "benchmark", "env", "eval-suite",
               "train-prep", "live-bench", "research-eval", "claim-check"}
    try:
        with research_command(ROOT, generic=len(sys.argv) > 1 and sys.argv[1] in generic):
            _dispatch()
    except WriteBoundary as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


def _dispatch() -> None:
    # Windows consoles and redirected logs must preserve Chinese paths and text.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) >= 2 and sys.argv[1] == "radar":
        from .idea_radar import main as radar_main
        raise SystemExit(radar_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "claim-check":
        from .claim_check import main as claim_check_main
        raise SystemExit(claim_check_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "benchmark":
        from .benchmark import main as benchmark_main
        raise SystemExit(benchmark_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "env":
        from .environments import main as env_main
        raise SystemExit(env_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "topic-check":
        from .feasibility import main as topic_check_main
        raise SystemExit(topic_check_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "inquiry":
        from .inquiry import main as inquiry_main
        raise SystemExit(inquiry_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "discovery":
        from .discovery import main as discovery_main
        raise SystemExit(discovery_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "challenge":
        from .challenge import main as challenge_main
        raise SystemExit(challenge_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "finish":
        from .finish import main as finish_main
        raise SystemExit(finish_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "converge":
        from .convergence import main as converge_main
        raise SystemExit(converge_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "research-eval":
        from .research_eval import main as eval_main
        raise SystemExit(eval_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "manuscript":
        from .manuscript import main as manuscript_main
        raise SystemExit(manuscript_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "writing-render":
        from .writing_render import main as writing_render_main
        raise SystemExit(writing_render_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "eval-suite":
        from .unseen_eval import main as eval_suite_main
        raise SystemExit(eval_suite_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "train-prep":
        from .training_eval import main as train_prep_main
        raise SystemExit(train_prep_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "r-sandbox":
        from .r_sandbox import main as r_sandbox_main
        raise SystemExit(r_sandbox_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "memory":
        from .memory_bank import main as memory_main
        raise SystemExit(memory_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "autopilot":
        from .autopilot import main as autopilot_main
        raise SystemExit(autopilot_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "live-bench":
        from .live_benchmark import main as live_bench_main
        raise SystemExit(live_bench_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "preflight":
        from .preflight import main as preflight_main
        raise SystemExit(preflight_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "branch-explore":
        from .branch_explorer import main as branch_explore_main
        raise SystemExit(branch_explore_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "visual-qa":
        from .visual_qa import main as visual_qa_main
        raise SystemExit(visual_qa_main(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "blind-envelope":
        from .environments import blind_envelope_main
        raise SystemExit(blind_envelope_main(sys.argv[2:]))
    parser = argparse.ArgumentParser(description="Epidemiology / biostatistics research workflow")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("doctor", help="Check isolated Python, R and statistical dependencies")
    p.add_argument("--all", action="store_true", help="Also check local knowledge, document and rendering tools")
    p = sub.add_parser("status", help="Read-only project/study inventory; no evidence or task-state changes")
    p.add_argument("study", nargs="?", help="Study ID or project; omit to list project and studies")
    p.add_argument("--json", action="store_true", help="Show all outstanding tasks, state counts and gate records as JSON")
    p.add_argument("--research", action="store_true", help="Recheck dry evidence and show next actions without results")
    p = sub.add_parser("new-study", help="Create an independent study workspace")
    p.add_argument("study")
    p.add_argument("--kind", choices=["simulation", "general"], default="general",
                   help="General by default. Use simulation explicitly for the finite-population ADEMP example.")
    p = sub.add_parser("literature", help="Search public metadata; export evidence matrix and references")
    p.add_argument("study"); p.add_argument("--as-of"); p.add_argument("--limit", type=int, default=20)
    p.add_argument("--fulltext", action="store_true", help="Fetch linked PMC article XML; downloading does not mark it as read")
    p.add_argument("--query", action="append", required=True, help="Public PubMed query for this study (repeatable)")
    p.add_argument("--no-seed-pmids", action="store_true", help=argparse.SUPPRESS)  # Legacy explicit option, now always true.
    p = sub.add_parser("radar", add_help=False, help="Multi-source prior-art/active-work radar, quick thinking check, citation snowballing, and local overlap audit")
    p.add_argument("radar_args", nargs=argparse.REMAINDER, help="Subcommand and arguments (quick, scan, snowball, query-plan, datasets, check-overlap, export-evidence)")
    p = sub.add_parser("simulate", help="Run/resume simulation and generate report in one command")
    p.add_argument("study"); p.add_argument("--profile", choices=["smoke", "demo", "formal"], default="smoke"); p.add_argument("--resume")
    p.add_argument("--review", help="Reviewed protocol/reviews ID; required for formal simulation")
    p.add_argument("--check-resume", action="store_true",
                   help="Inspect a completed --profile smoke --resume ID without launching R or changing the run")
    p = sub.add_parser("analyze", help="Download/audit NHANES and run design-aware analysis"); p.add_argument("study")
    p = sub.add_parser("report", help="Regenerate an existing run's report"); p.add_argument("study"); p.add_argument("--run")
    for command, help_text in [("workflow", "Save a versioned status dashboard and research handoff"),
                               ("audit", "Audit artifacts and evidence pointers; exit nonzero on integrity failures"),
                               ("plan-review", "Prepare a pending formal-plan review tied to file fingerprints"),
                               ("index", "Build a local literature/evidence index without external services")]:
        p = sub.add_parser(command, help=help_text); p.add_argument("study")
        if command == "plan-review":
            p.add_argument("--empirical", action="store_true", help="Bind a general study to an empirical protocol")
            p.add_argument("--new-review", action="store_true", help="Explicitly request a separate empirical review")
        if command == "index": p.add_argument("--mode", choices=["lexical", "hybrid"], default="lexical")
    p = sub.add_parser("search", help="Retrieve local evidence with source locations; retrieval is not verification")
    p.add_argument("study"); p.add_argument("query"); p.add_argument("--limit", type=int, default=5)
    p.add_argument("--source", help="Restrict retrieval to one source_id")
    p.add_argument("--mode", choices=["lexical", "semantic", "hybrid"], default="lexical")
    p = sub.add_parser("context", help="Create a located evidence packet without changing reading or support states")
    p.add_argument("study"); p.add_argument("query"); p.add_argument("--limit", type=int, default=5)
    p.add_argument("--source"); p.add_argument("--mode", choices=["lexical", "semantic", "hybrid"], default="hybrid")
    p = sub.add_parser("domain-estimate", help="Estimate a survey domain mean or proportion using its full design")
    p.add_argument("--data", required=True, type=Path, help="Full design frame in CSV format")
    p.add_argument("--spec", required=True, type=Path, help="Analysis specification in JSON format")
    sub.add_parser("claim-check", help="Prepare a claim and a named source for review, or verify the returned quotations")
    sub.add_parser("benchmark", help="Run layered error-localizing benchmarks and native ARIS readiness probes")
    sub.add_parser("env", help="Inspect or freeze the four unified research environments")
    sub.add_parser("topic-check", help="Run low-cost data-grounded feasibility gate without P-value screening")
    sub.add_parser("inquiry", help="Locate fragile predictions, mechanism questions and limits on reusing prior findings")
    sub.add_parser("discovery", help="Rank distinguishing experiments and test a local method on held-out data")
    sub.add_parser("challenge", help="Freeze a reproduction question and competing predictions before a dry run")
    sub.add_parser("finish", help="Coordinate native dry-case repairs, independent review and local Gemini handoff")
    sub.add_parser("converge", help="Track native dry-experiment checks, repairs and independent review")
    sub.add_parser("research-eval", help="Prepare or score paired research-method evaluations")
    sub.add_parser("manuscript", help="Plan, diagnose or prepare an evidence-bound paper for independent review")
    sub.add_parser("writing-render", help="Render and audit evidence-bound Markdown, Table, Speech, DOCX, and PPTX")
    sub.add_parser("eval-suite", help="Freeze and run the sealed unseen 3-family epidemiological evaluation suite")
    sub.add_parser("train-prep", help="Audit ML training readiness, build family-disjoint SFT pool, and compare A/B/C")
    sub.add_parser("r-sandbox", help="Audit or run R code in restricted sandbox with statistical health diagnostics")
    sub.add_parser("memory", help="Inspect, retrieve, or distill zero-leakage cross-run guardbook lessons")
    sub.add_parser("autopilot", help="Run or resume the 7-stage autonomous epidemiology research pipeline")
    sub.add_parser("live-bench", help="Compare Bare single-shot vs 7-stage Autopilot across 4 epidemiological families")
    sub.add_parser("preflight", help="One-shot <1s CSV profiler, missing-sentinel trap detector, survey check & memory recall")
    sub.add_parser("branch-explore", help="Parallel anti-P-hacking primary + sensitivity R execution with 300-DPI forest plot")
    sub.add_parser("visual-qa", help="Programmatic pixel/resolution/edge-clipping visual audit for PNG figures and slides")
    sub.add_parser("blind-envelope", help="Build or mechanically audit zero-leakage blind-review envelopes for native subagents")
    p = sub.add_parser("import-document", help="Register an immutable PDF/DOCX and its source locations")
    p.add_argument("study"); p.add_argument("file"); p.add_argument("--source", required=True)
    p.add_argument("--visibility", choices=["public", "study"], default="study")
    p = sub.add_parser("export", help="Export reviewed content with numeric/citation provenance")
    p.add_argument("study"); p.add_argument("--format", choices=["docx", "ris", "pptx", "all"], default="all")
    p.add_argument("--input", required=True)
    p.add_argument("--preview", action="store_true", help="Preview review/binding status without exporting or forging approval")
    p.add_argument("--ppt-template", choices=["standard", "academic0", "nav1", "nav2", "nav3", "nav4", "nav5", "nav6"],
                   help="Optional PPTX engine template: standard (8-slide PptxGen) or ppt-effects academic templates")
    p.add_argument("--ppt-palette", help="Optional ppt-effects academic palette (e.g. academic-blue, academic-red, 学术绿)")
    p = sub.add_parser("task", help="Persistent Codex task loop; acceptance does not approve formal research")
    action = p.add_subparsers(dest="action", required=True)
    for name in ["plan", "status", "start", "submit", "review", "resume"]:
        t = action.add_parser(name); t.add_argument("study")
        if name != "plan": t.add_argument("task_id", nargs="?" if name == "status" else None)
        if name in {"plan", "submit", "review"}: t.add_argument("--input", required=name != "plan", help="JSON specifications/submission/review")
        if name in {"start", "resume"}: t.add_argument("--actor", required=True)
        if name == "resume": t.add_argument("--actor-state", choices=["interrupted", "running", "failed"], default="interrupted")
        if name != "status": t.add_argument("--expected-revision", type=int)
    sub.add_parser("bounds", help="Check binary missing-outcome sensitivity from JSON on stdin")
    p = sub.add_parser("selection", help="Check evidence for a cycle or compare data sources")
    p.add_argument("study")
    opts = p.add_mutually_exclusive_group(required=True)
    opts.add_argument("--cycle")
    opts.add_argument("--blind-pool", metavar="CYCLE", help="First-read packet covering every initial candidate")
    opts.add_argument("--explore", metavar="CYCLE", help="Print neutral, independent discovery requests for a prepared cycle")
    opts.add_argument("--blind-request", help="Print only neutral locators for early independent review")
    opts.add_argument("--scout", help="Pre-data question, predictions and resource dictionaries under protocol/")
    opts.add_argument("--sources", help="Study-relative JSON with one proposal and source mappings")
    p = sub.add_parser("empirical", help="Inspect, run, finish, export or verify an empirical analysis")
    p.add_argument("action", choices=["inspect", "run", "finish", "export", "verify"])
    p.add_argument("study")
    p.add_argument("--review")
    args = parser.parse_args()
    try:
        if args.command == "bounds":
            from .core import strict_json
            from .identification import probe
            raw = sys.stdin.read(65537)
            if len(raw) > 65536:
                raise ValueError("Expected one compact aggregate contrast")
            print(json.dumps(probe(strict_json(raw)), ensure_ascii=False, indent=2))
            return
        if args.command == "selection":
            from . import selection
            study, _ = _resolve_study(args.study)
            if args.scout is not None or args.blind_request is not None:
                from . import core as scout_core
                from .scouting import scout
                name = args.scout if args.scout is not None else args.blind_request
                if not name.startswith("protocol/") or not name.endswith(".json"):
                    raise ValueError("Use a study protocol JSON")
                source = selection.artifact(study, name)
                content = source.read_bytes()
                proposal = scout_core.strict_json(content, label="scout")
                if isinstance(proposal, dict) and "follow_up_of" in proposal:
                    from .discovery import drive
                    previous = drive(study)
                    if (proposal["follow_up_of"] != previous["plan_sha256"]
                            or previous.get("chronology") != "recorded"
                            or "reentry" not in previous["follow_up"] or not previous["original_order_intact"]):
                        raise ValueError("Follow-up needs the matching sealed outcome and intact history")
                    prior = previous["follow_up"]["reentry"]
                    result = scout(proposal, known_cohorts=prior.get("cohorts", []))
                    result["prior_binding"] = "matched_seal"
                    result["prior_review"] = previous["follow_up"]["pending_reviews"]
                else:
                    result = scout(proposal)
                if args.blind_request is not None:
                    result = result["blind_request"]
                import hashlib
                result["input_sha256"] = hashlib.sha256(content).hexdigest()
            elif args.blind_pool is not None:
                from .competition import blind_pool
                result = blind_pool(study, args.blind_pool)
            elif args.explore is not None:
                from .competition import requests
                result = requests(study, args.explore)
            elif args.cycle is not None:
                result = selection.assess(study, args.cycle)
            else:
                result = selection.compare_sources(study, json_read(selection.artifact(study, args.sources)))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        if args.command == "empirical":
            from .empirical import dispatch
            print(json.dumps(dispatch(study_path(args.study), args.action, args.review), ensure_ascii=False, indent=2))
            return
        if args.command == "domain-estimate":
            import subprocess
            from tempfile import TemporaryDirectory
            from .core import r_environment, rscript_path
            from .isolation import check_io
            check_io(ROOT, args.data, args.spec)
            engine = Path(__file__).with_name("r") / "domain_estimate.R"
            with TemporaryDirectory() as tmp:
                output = Path(tmp) / "result.json"
                proc = subprocess.run([rscript_path(), "--vanilla", str(engine), str(args.data.resolve()),
                                       str(args.spec.resolve()), str(output)], env=r_environment())
                if proc.returncode:
                    raise SystemExit(proc.returncode)
                print(output.read_text(encoding="utf-8-sig").strip())
            return
        if args.command == "doctor": raise SystemExit(doctor(args.all))
        if args.command == "status":
            from .status import collect_status, format_status
            result = collect_status(ROOT, args.study, research=args.research)
            print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else format_status(result))
            if result["status"] == "attention": raise SystemExit(1)
            return
        if args.command == "new-study":
            print(new_general_study(args.study) if args.kind == "general" else new_study(args.study)); return
        if args.command == "literature":
            from .literature import search_literature
            print(json.dumps(search_literature(study_path(args.study), args.as_of, args.limit, args.fulltext,
                                               queries=args.query),
                             ensure_ascii=False, indent=2)); return
        if args.command in {"workflow", "audit"}:
            from .workflow import write_snapshot
            study, config = _resolve_study(args.study)
            folder = write_snapshot(study, config)
            print(f"WORKFLOW={folder / 'status.json'}\nREPORT={folder / 'dashboard.html'}\nHANDOFF={folder / 'handoff.md'}")
            if args.command == "audit" and json_read(folder / "status.json")["machine_audit"] != "pass":
                raise SystemExit(1)
            return
        if args.command == "plan-review":
            if args.empirical:
                from .empirical import request_review
                print(f"REVIEW={request_review(study_path(args.study), new=args.new_review)}")
                return
            if args.new_review:
                raise ValueError("--new-review is specific to --empirical")
            from .review import create_plan_review
            study, config = load_config(args.study)
            print(f"REVIEW={create_plan_review(study, config)}"); return
        if args.command in {"index", "search", "context"}:
            from .evidence import build_index, search_index, context_packet
            study, _ = _resolve_study(args.study)
            if args.command == "index": result = build_index(study, mode=args.mode)
            elif args.command == "context": result = context_packet(study, args.query, args.limit, args.source, mode=args.mode)
            else: result = search_index(study, args.query, args.limit, args.source, mode=args.mode)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if args.command == "index" and result["status"] != "ready":
                raise SystemExit(1)
            return
        if args.command == "import-document":
            from .documents import import_document
            from .isolation import check_io
            study, _ = _resolve_study(args.study)
            check_io(ROOT, study, args.file)
            print(json.dumps(import_document(study, args.file, args.source, args.visibility), ensure_ascii=False, indent=2)); return
        if args.command == "export":
            from .exports import export_study, preview_manifest
            from .isolation import check_io
            study, _ = _resolve_study(args.study)
            check_io(ROOT, study, args.input)
            if args.preview:
                manifest = json_read(Path(args.input))
                print(json.dumps(preview_manifest(study, manifest, args.format,
                                                  ppt_template=args.ppt_template, ppt_palette=args.ppt_palette),
                                 ensure_ascii=False, indent=2))
                return
            print(json.dumps(export_study(study, args.input, args.format,
                                          ppt_template=args.ppt_template, ppt_palette=args.ppt_palette),
                             ensure_ascii=False, indent=2)); return
        if args.command == "task":
            from . import tasks
            if args.study == "project":
                if args.action != "status":
                    raise ValueError("The project ledger is read-only in research commands")
                result = tasks.task_status(ROOT, args.task_id)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return
            from .isolation import check_io
            study = _resolve_study(args.study)[0]
            check_io(ROOT, study, getattr(args, "input", None))
            if not study.is_dir():
                raise ValueError(f"Task scope directory does not exist: {study}")
            payload = json_read(args.input) if getattr(args, "input", None) else {}
            revision = getattr(args, "expected_revision", None)
            if args.action == "plan":
                options = {} if isinstance(payload, list) else {k:payload[k] for k in ["max_running", "max_revision_rounds", "dry_experiment"] if k in payload}
                specifications = payload if isinstance(payload, list) else payload.get("tasks")
                result = tasks.plan_tasks(study, specifications, expected_revision=revision, **options)
            elif args.action == "status": result = tasks.task_status(study, args.task_id)
            elif args.action == "start": result = tasks.task_start(study, args.task_id, args.actor, expected_revision=revision)
            elif args.action == "resume": result = tasks.task_resume(study, args.task_id, args.actor, actor_state=args.actor_state, expected_revision=revision)
            elif args.action == "submit": result = tasks.task_submit(study, args.task_id, expected_revision=revision, **payload)
            else: result = tasks.task_review(study, args.task_id, expected_revision=revision, **payload)
            print(json.dumps(result, ensure_ascii=False, indent=2)); return
        if args.command == "simulate" and args.check_resume:
            from .core import inspect_completed_smoke
            if args.profile != "smoke" or args.review or not args.resume or Path(args.resume).name != args.resume:
                raise ValueError("--check-resume requires a local completed smoke run ID")
            study = study_path(args.study)
            print(json.dumps(inspect_completed_smoke(study, study / "runs" / args.resume), ensure_ascii=True))
            return
        if args.command == "simulate": run = simulate(args)
        elif args.command == "analyze": run = analyze(args)
        else:
            from .reporting import report_run
            study = study_path(args.study)
            folder = study / "runs"
            if not folder.resolve().is_relative_to(study.resolve()):
                raise ValueError("Run directory escapes its study")
            if args.run:
                if Path(args.run).name != args.run or ".." in args.run: raise ValueError("Invalid run ID")
                run = folder / args.run
            else:
                runs = sorted(p for p in folder.iterdir() if (p/"manifest.json").exists())
                if not runs: raise ValueError("No runs found")
                run = runs[-1]
            if not run.resolve().is_relative_to(study.resolve()):
                raise ValueError("Run directory escapes its study")
            report_run(run)
        print(f"REPORT={run / 'report/report.html'}")
    except (Exception, KeyboardInterrupt) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)

if __name__ == "__main__": main()
