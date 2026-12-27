"""Record local source integrity, restore, tests, diagnostics and stage packets."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    python = sys.executable
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    commands = [
        [python, "scripts/research_skills.py", "list"],
        [python, "scripts/research_skills.py", "doctor", "--deep"],
        [python, "scripts/research_skills.py", "restore"],
        [python, "-m", "pytest", "-q"],
        [python, "-m", "epistat", "doctor"],
        [python, "-m", "epistat", "audit", "survey_missingness"],
    ]
    codex_root = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    validator = codex_root / "skills/.system/skill-creator/scripts/quick_validate.py"
    if validator.is_file():
        commands.append([python, str(validator), ".agents/skills/epistat-research"])
    manifest = json.loads((root / "config/research_skills.json").read_text(encoding="utf-8"))
    for stage in manifest["stages"]:
        commands.append([python, "scripts/research_skills.py", "route", "--stage", stage, "--study", "survey_missingness"])
        for condition in manifest["stages"][stage].get("optional_sources", {}):
            commands.append([python, "scripts/research_skills.py", "route", "--stage", stage,
                             "--study", "survey_missingness", "--with", condition])
    records, packets = [], []
    for command in commands:
        process = subprocess.run(command, cwd=root, env=env, text=True, encoding="utf-8", capture_output=True)
        records.append({"command": command, "returncode": process.returncode, "stdout": process.stdout, "stderr": process.stderr})
        print(json.dumps({"command": command[1:], "returncode": process.returncode}, ensure_ascii=True), flush=True)
        if process.returncode:
            break
        if "route" in command:
            path = Path(json.loads(process.stdout)["packet"])
            packet = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
            packets.append({"stage": packet["stage"], "conditions": packet.get("conditions", []),
                            "markdown": str(path), "json": str(path.with_suffix(".json")), "registry_sha256": packet["registry_sha256"]})
    receipts = []
    for source in manifest["sources"]:
        path = root / "third_party/research-skills" / (source["id"] + ".receipt.json")
        if path.is_file():
            receipts.append(json.loads(path.read_text(encoding="utf-8")))
    result = {
        "schema_version": 1, "verified_at": datetime.now(timezone.utc).isoformat(),
        "ok": len(records) == len(commands) and all(r["returncode"] == 0 for r in records),
        "sources": len(receipts), "file_count": sum(len(r["files"]) for r in receipts),
        "retained_sources": sum(s.get("retention") != "provenance_only" for s in manifest["sources"]),
        "profile": "codex_native_curated", "registry_sha256": hashlib.sha256((root / 'config/research_skills.json').read_bytes()).hexdigest(),
        "skill_file_count_including_distribution_copies": sum(r["skill_file_count"] for r in receipts),
        "stages": len({p["stage"] for p in packets}), "packet_count": len(packets), "packets": packets, "commands": records,
        "native_skill_validator_available": validator.is_file(),
        "interpretation": "Engineering validation only; Codex executes selected methods. No extra model/image APIs or formal research executed.",
    }
    directory = root / "tests/evidence"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "research_skills_validation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tested = [r for r in records if "pytest" in r["command"]]
    (directory / "research_skills_pytest_result.txt").write_text(tested[0]["stdout"] + tested[0]["stderr"] if tested else "Tests not reached.\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("ok", "sources", "file_count", "skill_file_count_including_distribution_copies", "stages")}), flush=True)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
