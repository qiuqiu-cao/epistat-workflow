"""Reproduce the local order-sensitivity exercise without touching the original study."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess

from epistat import core, finish

TASK = core.ROOT / "workflow/tasks/research-inquiry"
PLAN = TASK / "plan.json"
STUDY = core.ROOT / "studies/time_resolution"
SCRIPT = core.ROOT / "src/epistat/r/order_width.R"
REFERENCE = STUDY / "analysis/verify.R"
PLAN_SHA = "b455e4df09d8e632087961c991b73e01eefc8c989c3301c071f5e32da72941bc"


def _inputs(plan):
    if core.digest(PLAN) != PLAN_SHA:
        raise ValueError("Exercise plan changed")
    for name, expected in plan["input_sha256"].items():
        file = (core.ROOT / name).resolve(strict=True)
        if not file.is_relative_to(STUDY) or core.digest(file) != expected:
            raise ValueError("Original evidence changed: " + name)
    return {p.relative_to(core.ROOT).as_posix(): core.digest(p)
            for p in (Path(__file__).resolve(), PLAN, SCRIPT, REFERENCE)}


def _run(script, *args):
    proc = subprocess.run([str(core.rscript_path()), "--vanilla", str(script), *map(str, args)],
                          cwd=core.ROOT, env=core.r_environment(), capture_output=True, timeout=150)
    if proc.returncode or proc.stderr.strip():
        raise RuntimeError(proc.stderr.decode("utf8", errors="replace")[:1500] or "R failed")
    return json.loads(proc.stdout)


def _archived_results(plan, checked):
    """Read this frozen regression fixture only. Never obtain a current handoff."""
    prefix = STUDY.relative_to(core.ROOT).as_posix() + "/workflow/dry/"
    frozen = {name[len(prefix):].removesuffix("/current.json"): sha
              for name, sha in plan["input_sha256"].items()
              if name.startswith(prefix) and name.endswith("/current.json")}
    actions = checked["actions"]
    if (checked["status"] != "continue" or checked["blockers"] or "handoff" in checked
            or checked["ledgers"] != frozen or len(actions) != len(frozen)
            or {a["case"] for a in actions} != frozen.keys()
            or any(a["action"] != "rerun" or a.get("reason") != "program_changed" for a in actions)):
        raise ValueError("Expected only the pinned historical runs awaiting recomputation")
    original = {}
    for case in frozen:
        state = core.json_read(STUDY / "workflow/dry" / case / "current.json")
        result = state["files"]["result"]
        key = (STUDY / result["path"]).relative_to(core.ROOT).as_posix()
        if state["action"] != "checked" or plan["input_sha256"][key] != result["sha256"]:
            raise ValueError("Expected a pinned, historically reviewed result")
        original[case] = (result["path"], core.json_read(core.ROOT / key)["output"])
    return original


def run():
    raw = PLAN.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PLAN_SHA:
        raise ValueError("Unexpected exercise plan")
    plan = json.loads(raw)
    identity = _inputs(plan)
    checked = finish.inspect_study(STUDY)
    original = _archived_results(plan, checked)
    # Independently check processed rows against installed survival data and the old endpoints.
    reference = _run(REFERENCE, STUDY)
    output = _run(SCRIPT, PLAN, *(STUDY / "data/processed" / (k+".csv") for k in plan["cases"]))
    for key in plan["cases"]:
        result = output[key]
        path, fields = original[key]
        expected_path = (STUDY / path).resolve()
        if ((STUDY / reference[key]["input"]).resolve() != expected_path
                or reference[key]["max_difference"] >= plan["epsilon"]
                or result["n"] != fields["n"] or result["later"] != fields["later"]):
            raise ValueError("Mismatch in original source or risk set")
        for mode in ("coarse", "fine"):
            for endpoint in ("lower", "upper"):
                target = fields[endpoint+str(plan[mode])]
                if abs(result[mode][endpoint]-target) >= plan["epsilon"]:
                    raise ValueError("Mismatch with the original " + mode + " limits")
    if identity != _inputs(plan) or checked != finish.inspect_study(STUDY):
        raise ValueError("Inputs changed during verification")
    return {"status": "exploratory_replay", "formal_review_effect": "none", "novelty": "UNVERIFIED",
            "historical_only": True, "current_handoff": False,
            "code_and_plan_sha256": identity, "reference": reference, "output": output}


if __name__ == "__main__":
    print(json.dumps(run(), allow_nan=False, ensure_ascii=False, indent=2))
