"""Read-only current-state check; never approves science or rewrites evidence."""
from __future__ import annotations
import hashlib
import importlib.metadata
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
STUDY = ROOT / 'studies/survey_mi_interval_v1'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def legacy_main():
    findings = []
    def add(category, name, detail):
        findings.append({'category': category, 'name': name, 'detail': detail})
    expected_python = ROOT / ('.venv/Scripts/python.exe' if sys.platform == 'win32' else '.venv/bin/python')
    if Path(sys.prefix).resolve() != (ROOT / '.venv').resolve():
        add('dependency_missing', 'statistical_python', f'Run with {expected_python}; running {sys.executable}')
    for line in (ROOT / 'requirements.lock').read_text(encoding='utf-8').splitlines():
        if not line or line.startswith('#') or '==' not in line:
            continue
        name, wanted = line.split('==', 1)
        try:
            actual = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            add('dependency_missing', name, f'locked {wanted}'); continue
        if actual != wanted:
            add('version_changed', name, f'locked {wanted}; installed {actual}')
    r = Path(os.environ.get('EPISTAT_RSCRIPT') or shutil.which('Rscript') or
             ('D:/R/bin/Rscript.exe' if sys.platform == 'win32' else '/usr/bin/Rscript'))
    if not r.is_file():
        add('dependency_missing', 'Rscript', str(r))
    else:
        locked = json.loads((ROOT / 'renv.lock').read_text(encoding='utf-8'))
        script = """args<-commandArgs(TRUE);lib<-args[1];cat('R=',as.character(getRversion()),'\\n',sep=''); for(n in c('survey','mice','mitools','jsonlite','renv')) cat(n,'=',if(dir.exists(lib)&&length(find.package(n,lib.loc=lib,quiet=TRUE))) as.character(packageVersion(n,lib.loc=lib)) else 'MISSING','\\n',sep='')"""
        try:
            env = os.environ.copy()
            if sys.platform == 'win32':
                env.update(LC_ALL='English_United States.utf8', LANG='English_United States.utf8')
            env['R_LIBS_USER'] = str(ROOT / '.r-library')
            result = subprocess.run([str(r), '--vanilla', '-e', script, str(ROOT / '.r-library')], capture_output=True, text=True, timeout=30, env=env)
            if result.returncode: raise RuntimeError(result.stderr.strip())
            installed = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
            expected = {'R': locked['R']['Version'], **{n: locked['Packages'][n]['Version'] for n in ('survey','mice','mitools','jsonlite','renv') if n in locked['Packages']}}
            for name, wanted in expected.items():
                actual = installed.get(name, 'MISSING')
                if actual == 'MISSING': add('dependency_missing', name, f'locked {wanted}')
                elif actual != wanted: add('version_changed', name, f'locked {wanted}; installed {actual}')
            if 'renv' not in locked['Packages']:
                if installed.get('renv') == 'MISSING': add('dependency_missing', 'renv', 'project library missing; no version in renv.lock')
                else: add('unverified', 'renv_version', 'renv is not pinned in renv.lock')
        except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError) as exc:
            add('unverified', 'R_probe', str(exc))
    skill = ROOT / '.agents/skills/epistat-research/SKILL.md'
    expected_sha = '136c66c6cc2b49a34b2a2fe8e163073bcbd06a333c1c2d6b045cef53c51909ef'
    if not skill.is_file(): add('dependency_missing', 'research_skill', str(skill))
    elif digest(skill) != expected_sha: add('evidence_corrupt', 'research_skill', 'SHA-256 mismatch')
    snapshot = ROOT / 'studies/survey_mi_interval_v1/baseline/runtime_sources_post_cap_v1/.agents/skills/epistat-research'
    for source in snapshot.rglob('*'):
        if source.is_file():
            restored = skill.parent / source.relative_to(snapshot)
            if not restored.is_file(): add('dependency_missing', 'skill_reference', str(restored))
            elif digest(restored) != digest(source): add('evidence_corrupt', 'skill_reference', str(restored))
    gate_path = STUDY / 'protocol/method_gate_round2.json'
    gate = json.loads(gate_path.read_text(encoding='utf-8'))
    if not gate.get('formal_allowed') or any(not x.get('met') for x in gate.get('release_conditions', [])):
        add('scientific_gate_failed', 'formal', 'Original candidate: formal_allowed=false or release conditions unmet')
    ledger_path = STUDY / 'workflow/tasks/ledger.json'
    ledger = json.loads(ledger_path.read_text(encoding='utf-8'))
    stale = [name for name, task in ledger['tasks'].items() if task.get('state') == 'stale']
    if stale: add('unverified', 'stale_historical_tasks', stale)
    missing_evidence = STUDY / 'workflow/tasks/innovation-theory-v1/attempt-003-b50b658c3ac1/outputs/archived_attempt002/recovered_attempt001/primary/HippelBartlett2021_ims_issue.html'
    if not missing_evidence.is_file():
        add('evidence_corrupt', 'historical_failed_download_response_missing',
            f'{missing_evidence}; this was a bot-challenge response, not the article PDF; expected SHA-256 b1ca3793b4deaed6bc0be9dde4486ccd80b3c716be5d87148ef8ff3e558d10f7')
    knowledge = ROOT / '.venv-knowledge/Scripts/python.exe'
    model = ROOT / '.models/multilingual-e5-small/model_manifest.json'
    if not knowledge.is_file() or not model.is_file():
        add('dependency_missing', 'offline_knowledge', 'Knowledge Python or fixed model manifest absent')
    else:
        add('unverified', 'offline_knowledge', 'Presence is not a query; run the documented offline search check')
    runtime_path = ROOT / 'config/tool_runtime_20261101.json'
    if not runtime_path.is_file():
        add('dependency_missing', 'document_runtime', str(runtime_path))
    else:
        try:
            runtime = json.loads(runtime_path.read_text(encoding='utf-8'))
            for key in ('python','node','node_modules','render_docx','soffice','poppler_bin'):
                if not runtime.get(key) or not Path(runtime[key]).exists():
                    add('dependency_missing', 'document_' + key, str(runtime.get(key)))
            if all(runtime.get(k) and Path(runtime[k]).exists() for k in ('python','render_docx','soffice')):
                add('unverified', 'document_visual', 'Runtime exists; each export requires its own page inspection and content review')
        except (ValueError, OSError) as exc:
            add('evidence_corrupt', 'document_runtime', str(exc))
    print(json.dumps({'scope':'historical 2026-11-01 recovery audit; frozen baselines; not current environment health or scientific approval', 'python':sys.version,
                      'findings':findings, 'historical_acceptance':'separate from current state'}, ensure_ascii=False, indent=2))
    return 1 if any(x['category'] in ('dependency_missing','version_changed','evidence_corrupt') for x in findings) else 0


# The legacy checks above intentionally bind the 2026-11-01 recovery audit.
# They remain available for historical investigation, not the daily health gate.

def current_health(root=ROOT, all_tools=False):
    sys.path.insert(0, str(root / "src"))
    from epistat.runtime import resolve_rscript, build_r_environment
    findings = []
    def add(category, name, detail):
        findings.append({"category": category, "name": name, "detail": str(detail)})
    if Path(sys.prefix).resolve() != (root / ".venv").resolve():
        add("dependency_missing", "statistical_python", f"Use project .venv; running {sys.executable}")
    try:
        pin_count = 0
        for line in (root / "requirements.lock").read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if "==" not in line:
                add("invalid_lock", "python_requirement", line)
                continue
            name, wanted = line.strip().split("==", 1)
            import re
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) or not wanted or any(c.isspace() for c in wanted) or "=" in wanted:
                add("invalid_lock", "python_requirement", line)
                continue
            pin_count += 1
            try:
                actual = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                add("dependency_missing", name, f"locked {wanted}")
                continue
            if actual != wanted:
                add("version_changed", name, f"locked {wanted}; installed {actual}")
        if not pin_count:
            add("invalid_lock", "requirements.lock", "No pinned Python requirements")
    except OSError as exc:
        add("dependency_missing", "requirements.lock", exc)
    r = {}
    try:
        r = resolve_rscript()
        locked = json.loads((root / "renv.lock").read_text(encoding="utf-8"))
        expected = {"R": locked["R"]["Version"]}
        packages = ("survey", "mice", "mitools", "jsonlite", "renv")
        for name in packages:
            if name in locked["Packages"]:
                expected[name] = locked["Packages"][name]["Version"]
            else:
                add("invalid_lock", name, "No pinned version in renv.lock")
        expression = "args<-commandArgs(TRUE);lib<-args[1];cat('R=',as.character(getRversion()),'\\n',sep='');for(n in c('survey','mice','mitools','jsonlite','renv')) cat(n,'=',if(dir.exists(lib)&&length(find.package(n,lib.loc=lib,quiet=TRUE))) as.character(packageVersion(n,lib.loc=lib)) else 'MISSING','\\n',sep='')"
        probe = subprocess.run([r["path"], "--vanilla", "-e", expression, str(root / ".r-library")],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=30, env=build_r_environment(root), cwd=root)
        if probe.returncode:
            raise RuntimeError(probe.stderr.strip() or f"R exited {probe.returncode}")
        actual = dict(line.split("=", 1) for line in probe.stdout.splitlines() if "=" in line)
        for name in ("R", *packages):
            if actual.get(name, "MISSING") == "MISSING":
                add("dependency_missing", name, "Required R package/version response missing from project library probe")
            elif name in expected and actual[name] != expected[name]:
                add("version_changed", name, f"locked {expected[name]}; installed {actual[name]}")
        r["versions"] = actual
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired) as exc:
        add("probe_failed", "R", exc)
    skill = root / ".agents/skills/epistat-research/SKILL.md"
    if not skill.is_file():
        add("dependency_missing", "research_skill", skill)
    else:
        add("unverified", "research_skills", "Current entry exists; pinned source integrity: scripts/research_skills.py doctor --deep")
    if all_tools:
        try:
            runtime = json.loads((root / "config/tool_runtime.json").read_text(encoding="utf-8"))
            if not isinstance(runtime, dict):
                raise ValueError("tool_runtime.json must be an object")
            for key in ("python", "node", "node_modules", "render_docx", "soffice", "poppler_bin"):
                value = runtime.get(key)
                is_dir = key in ("node_modules", "poppler_bin")
                if not isinstance(value, str) or not (Path(value).is_dir() if is_dir else Path(value).is_file()):
                    add("dependency_missing", "document_" + key, value)
            add("unverified", "document_execution", "Path check only; doctor --all probes tools; each export still needs content and page review")
        except (OSError, ValueError, TypeError) as exc:
            add("dependency_missing", "document_runtime", exc)
        knowledge = root / (".venv-knowledge/Scripts/python.exe" if os.name == "nt" else ".venv-knowledge/bin/python")
        model = root / ".models/multilingual-e5-small/model_manifest.json"
        if not knowledge.is_file() or not model.is_file():
            add("dependency_missing", "offline_knowledge", "Knowledge Python or model manifest absent")
        else:
            add("unverified", "offline_knowledge", "Path check only; no embedding query or model-integrity validation was run")
    failed = any(item["category"] != "unverified" for item in findings)
    return {"scope": "current statistical environment; five R packages; optional tool paths; no historical or scientific approval",
            "status": "failed" if failed else "checked_dependencies_match", "python": sys.executable,
            "r": r, "findings": findings, "scientific_approval": "not_evaluated",
            "next": "Use scripts/run.ps1 status for recorded research gates and task state; --legacy-audit for the frozen recovery audit"}


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="Also inspect current document and offline-knowledge paths")
    parser.add_argument("--legacy-audit", action="store_true", help="Run the frozen 2026-11-01 recovery audit, not daily health")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if args.legacy_audit:
        try:
            return legacy_main()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(json.dumps({"scope": "legacy recovery audit", "status": "failed", "error": str(exc)}, ensure_ascii=False, indent=2))
            return 1
    report = current_health(all_tools=args.all)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
