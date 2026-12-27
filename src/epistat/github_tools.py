"""Project adapters for selected, pinned GitHub tools.

All outputs are new derived artifacts. Profiling is unweighted description;
citation rendering is formatting, and notebooks inspect existing recorded results.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from . import core, isolation
from .exports import validate_manifest


def pinned_script(source_id, relative):
    manifest = core.json_read(core.ROOT / "config/research_skills.json")
    source = next(s for s in manifest["sources"] if s["id"] == source_id)
    receipt = core.json_read(core.ROOT / "third_party/research-skills" / (source_id + ".receipt.json"))
    directory = (core.ROOT / source["directory"]).resolve()
    path = (directory / relative).resolve()
    if not path.is_relative_to(directory) or receipt["commit"] != source["commit"]:
        raise ValueError("Source path or pin mismatch")
    if receipt.get("files", {}).get(relative) != core.digest(path):
        raise ValueError("Pinned script checksum mismatch")
    # Local imported helpers are part of the execution boundary as well.
    for name, expected in receipt["files"].items():
        if name.startswith(str(Path(relative).parent).replace("\\", "/") + "/") or "/assets/" in name:
            if core.digest(directory / name) != expected:
                raise ValueError("Pinned helper checksum mismatch: " + name)
    return path


def local_input(study, relative):
    if not isinstance(relative, str) or Path(relative).is_absolute():
        raise ValueError("Use a study-relative input")
    path = (study / relative).resolve()
    if (path != (study / relative).absolute() or not path.is_relative_to(study.resolve())
            or not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("Input is missing or outside this study")
    return path


def fresh_output(study, relative):
    if not isinstance(relative, str) or Path(relative).is_absolute():
        raise ValueError("Use a study-relative derived output directory")
    path = (study / relative).resolve()
    if not path.is_relative_to(study.resolve()) or path == study.resolve():
        raise ValueError("Output escapes the study")
    first = path.relative_to(study.resolve()).parts[0]
    if first not in {"reports", "workflow", "exports"} or path.is_relative_to(study / "workflow/tasks"):
        raise ValueError("Outputs must be new derived reports, workflow pilots or exports")
    if path != (study / relative).absolute():
        raise ValueError("Derived output must not redirect")
    isolation.require_result(path, core.ROOT, owner=study)
    path.mkdir(parents=True, exist_ok=False)
    return path


def run_local(arguments, output):
    result = subprocess.run([str(a) for a in arguments], cwd=core.ROOT, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=120,
                            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    (output / "stdout.txt").write_text(result.stdout, encoding="utf-8")
    (output / "stderr.txt").write_text(result.stderr, encoding="utf-8")
    if result.returncode:
        core.json_write(output / "failure.json", {"status": "failed", "returncode": result.returncode,
                        "command": [str(a) for a in arguments], "recorded_at": core.now()})
        raise RuntimeError(f"Local tool failed ({result.returncode}); logs retained in {output}")
    return result


def profile(study, relative, destination, max_rows=100000):
    source = local_input(study, relative)
    script = pinned_script("scientific-agent", "skills/exploratory-data-analysis/scripts/tabular_profile.py")
    output = fresh_output(study, destination)
    run_local([sys.executable, script, source, "--root", study, "--max-rows", max_rows,
               "--missing-token", "NA", "--reveal-identifiers", "--output", output / "profile.json"], output)
    core.json_write(output / "provenance.json", {"status": "completed_profile", "input": relative,
                    "input_sha256": core.digest(source), "script_sha256": core.digest(script),
                    "profile_sha256": core.digest(output / "profile.json"), "recorded_at": core.now(),
                    "scope": "Bounded unweighted aggregate description; no inference or missingness mechanism identification"})
    return output


def csl_record(record, source_id):
    if not re.fullmatch(r"[A-Za-z0-9_:-]+", source_id):
        raise ValueError("Unsupported citation ID")
    authors = []
    for author in record.get("authors", []):
        if "," in author:
            family, given = author.split(",", 1)
            authors.append({"family": family.strip(), "given": given.strip()})
        else:
            authors.append({"literal": author})
    result = {"id": source_id, "type": "article-journal", "title": record["title"], "author": authors}
    for original, mapped in [("journal", "container-title"), ("volume", "volume"), ("issue", "issue"),
                             ("pages", "page"), ("doi", "DOI"), ("url", "URL")]:
        if record.get(original):
            result[mapped] = record[original]
    if record.get("year"):
        result["issued"] = {"date-parts": [[int(record["year"])]]}
    return result


def bibliography(study, relative, destination, style):
    source = local_input(study, relative)
    manifest = core.json_read(source)
    resolved = validate_manifest(study, manifest, "ris")
    config = core.json_read(core.ROOT / "config/research_tools.json")
    exe = core.ROOT / config["pandoc"]["executable"]
    if core.digest(exe) != config["pandoc"]["files"]["pandoc.exe"]:
        raise ValueError("Pandoc executable checksum mismatch")
    name = config["csl"]["styles"][style]
    csl = core.ROOT / config["csl"]["directory"] / name
    if core.digest(csl) != config["csl"]["files"][name]["sha256"]:
        raise ValueError("CSL style checksum mismatch")
    output = fresh_output(study, destination)
    records = [csl_record(record, mapping["source_id"]) for record, mapping in
               zip(resolved["cited_records"], resolved["citation_mapping"], strict=True)]
    core.json_write(output / "references.csl.json", records)
    text = "# Citation formatting demonstration\n\nMetadata formatting; existing reading and claim support states remain unchanged.\n\n"
    text += "\n\n".join(f"[@{record['id']}]" for record in records) + "\n\n# References\n"
    (output / "input.md").write_text(text, encoding="utf-8")
    run_local([exe, output / "input.md", "--from=markdown", "--to=markdown", "--citeproc",
               "--bibliography=" + str(output / "references.csl.json"), "--csl=" + str(csl),
               "--output=" + str(output / "references.md")], output)
    core.json_write(output / "provenance.json", {"status": "completed_formatting", "recorded_at": core.now(),
                    "manifest": relative, "manifest_sha256": core.digest(source),
                    "reviewed_content_sha256": resolved["content_sha256"], "style": style,
                    "style_sha256": core.digest(csl), "pandoc_sha256": core.digest(exe),
                    "citation_mapping": resolved["citation_mapping"], "evidence_class": resolved["evidence_class"],
                    "output_sha256": core.digest(output / "references.md"),
                    "scope": "Formatting existing reviewed metadata; no new source or claim verification"})
    return output


def notebook(study, run_id, destination):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
        raise ValueError("Invalid run ID")
    run = study / "runs" / run_id
    manifest = core.json_read(run / "manifest.json")
    if manifest.get("status") != "complete":
        raise ValueError("Notebook requires a completed recorded run")
    if manifest.get("signature", {}).get("profile") not in {"smoke", "demo"}:
        raise ValueError("This diagnostic notebook currently supports simulation smoke/demo runs")
    source = run / "report/replicate_results.csv"
    source_digest = core.digest(source)
    script = pinned_script("openai-notebooks", "skills/.curated/jupyter-notebook/scripts/new_notebook.py")
    output = fresh_output(study, destination)
    path = output / "run_audit.ipynb"
    run_local([sys.executable, script, "--kind", "experiment", "--title", "Recorded simulation provenance audit",
               "--out", path], output)
    document = core.json_read(path)
    relative = source.relative_to(core.ROOT).as_posix()
    codes = [
        "from pathlib import Path\nimport csv, hashlib, json, math\nfrom collections import Counter\n"
        "root = next(p for p in [Path.cwd(), *Path.cwd().parents] if (p / 'pyproject.toml').is_file())\n"
        f"source = root / {relative!r}\nexpected_sha256 = {source_digest!r}\n"
        "assert hashlib.sha256(source.read_bytes()).hexdigest() == expected_sha256\n"
        "with source.open(encoding='utf-8-sig', newline='') as stream:\n    rows = list(csv.DictReader(stream))\n",
        "summary = {'records': len(rows), 'statuses': dict(Counter(r['status'] for r in rows)),\n"
        "           'scenario_repetitions': len({(r['scenario'], r['replicate']) for r in rows}),\n"
        "           'population_sample_seeds': len({r['sample_seed'] for r in rows})}\n"
        "print(json.dumps(summary, indent=2))\n",
        "keys = [(r['scenario'], r['replicate'], r['method']) for r in rows]\n"
        "assert len(keys) == len(set(keys)), 'Repeated scenario/replicate/method records'\n"
        "assert all(math.isfinite(float(r['df'])) and float(r['df']) > 0 for r in rows if r['status'] == 'ok'), 'Invalid inference df'\n"
        "print('Recorded-result key uniqueness and positive finite df checks passed')\n"
    ]
    markdown = ["# Recorded simulation provenance audit\n\nInspect a completed run; no new estimates or formal research claims.\n",
                "## Inputs and integrity\n", "## Recorded counts and dependence\n",
                "## Result consistency\n"]
    cells = [{"cell_type": "markdown", "metadata": {}, "source": markdown[0].splitlines(keepends=True)}]
    namespace = {"__name__": "__main__"}
    for number, (heading, code) in enumerate(zip(markdown[1:], codes, strict=True), 1):
        cells.append({"cell_type": "markdown", "metadata": {}, "source": heading.splitlines(keepends=True)})
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            exec(compile(code, "<generated-run-audit-cell>", "exec"), namespace)
        cells.append({"cell_type": "code", "metadata": {}, "source": code.splitlines(keepends=True),
                      "execution_count": number, "outputs": [{"output_type": "stream", "name": "stdout",
                      "text": stream.getvalue().splitlines(keepends=True)}] if stream.getvalue() else []})
    document["cells"] = cells
    document["metadata"].update(epistat={"run_id": run_id, "input_sha256": source_digest,
               "execution": "Generated trusted Python cells run top-to-bottom in the project interpreter; Jupyter kernel/UI not exercised",
               "evidence_class": "DEMONSTRATION", "python": sys.version.split()[0]})
    document["metadata"].setdefault("language_info", {})["version"] = sys.version.split()[0]
    core.json_write(path, document)
    core.json_write(output / "provenance.json", {"status": "executed_generated_cells", "recorded_at": core.now(),
                    "run_id": run_id, "run_manifest_sha256": core.digest(run / "manifest.json"),
                    "input_sha256": source_digest, "script_sha256": core.digest(script),
                    "output_sha256": core.digest(path), "summary": namespace["summary"],
                    "execution_scope": document["metadata"]["epistat"]["execution"]})
    return output


def main():
    for stream in [sys.stdout, sys.stderr]:
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    p = actions.add_parser("profile"); p.add_argument("study"); p.add_argument("--input", required=True)
    p.add_argument("--output", required=True); p.add_argument("--max-rows", type=int, default=100000)
    p = actions.add_parser("bibliography"); p.add_argument("study"); p.add_argument("--input", required=True)
    p.add_argument("--output", required=True); p.add_argument("--style", choices=["vancouver", "apa", "gbt7714"], required=True)
    p = actions.add_parser("notebook"); p.add_argument("study"); p.add_argument("--run", required=True)
    p.add_argument("--output", required=True)
    args = parser.parse_args(); study = core.study_path(args.study)
    if args.action == "profile":
        result = profile(study, args.input, args.output, args.max_rows)
    elif args.action == "bibliography":
        result = bibliography(study, args.input, args.output, args.style)
    else:
        result = notebook(study, args.run, args.output)
    print(json.dumps({"output": str(result)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
