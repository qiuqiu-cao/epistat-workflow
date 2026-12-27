"""User-facing capabilities routed to the existing research stages.

Packets are plans; a routed capability never establishes executed research.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from epistat import isolation

from research_skills import (ROOT, route, sha256, write_json, bounded_path, filesystem_path,
                             method_reference, independent_file)


def capability_route(project, registry, catalog, name, study):
    capability = catalog["capabilities"][name]
    # Check every capability-specific input before the stage router creates a
    # visible packet.  A missing template or registry must not leave a plan
    # that looks usable but lacks the very capability the caller requested.
    if not isinstance(capability, dict):
        raise ValueError("Capability must be an object")
    for field in ("stage", "title", "purpose", "boundary"):
        if not isinstance(capability.get(field), str) or not capability[field].strip():
            raise ValueError("Capability needs a non-empty " + field)
    for field in ("conditions", "commands"):
        if not isinstance(capability.get(field), list) or any(not isinstance(x, str) or not x.strip() for x in capability[field]):
            raise ValueError("Capability needs a string array: " + field)
    if not isinstance(capability.get("templates", []), list) or any(
            not isinstance(x, str) or not x.strip() for x in capability.get("templates", [])):
        raise ValueError("Capability templates must be a string array")
    if capability.get("workflow_reference") is not None and (
            not isinstance(capability["workflow_reference"], str) or not capability["workflow_reference"].strip()):
        raise ValueError("Capability workflow_reference must be a non-empty path")
    catalog_path = project / "config/research_capabilities.json"
    tools_path = project / "config/research_tools.json"
    for label, path in (("capability catalog", catalog_path), ("tool registry", tools_path)):
        try:
            if not independent_file(path):
                raise ValueError("Missing or aliased " + label)
            parsed = json.loads(filesystem_path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as exc:
            raise ValueError("Cannot read valid " + label + ": " + str(exc)) from exc
        if not isinstance(parsed, dict):
            raise ValueError(label + " must be a JSON object")
        if "schema_version" in parsed and (type(parsed["schema_version"]) is not int or parsed["schema_version"] != 1):
            raise ValueError("Unsupported " + label + " schema_version")
        if path == catalog_path:
            installed_catalog = parsed
    if installed_catalog != catalog:
        raise ValueError("Capability does not match the installed catalog")
    catalog_hash = sha256(catalog_path)
    tools_hash = sha256(tools_path)
    resources = []
    for relative in [capability.get("workflow_reference"), *capability.get("templates", [])]:
        if relative:
            path = method_reference(project, relative)
            resources.append({"path": str(path), "sha256": sha256(path), "purpose": "planned local workflow/template"})
    document = route(project, registry, capability["stage"], study, capability["conditions"])
    packet_path = document.parent / "packet.json"
    packet = json.loads(filesystem_path(packet_path).read_text(encoding="utf-8"))
    packet["capability"] = {"id": name, **capability}
    packet["capability_catalog_sha256"] = catalog_hash
    packet["tool_registry_sha256"] = tools_hash
    packet["capability_resources"] = resources
    # Neither this route nor the optional structure checker grants approval.
    packet["scientific_review_status"] = "UNVERIFIED"
    packet["execution_status"] = "planned"
    write_json(packet_path, packet)
    with filesystem_path(document).open("a", encoding="utf-8") as stream:
        stream.write("\n## " + capability["title"] + "\n\n" + capability["purpose"] + "\n\n")
        stream.write("Tool commands below require the actual task inputs and a new output directory.\n\n")
        for command in capability["commands"]:
            stream.write("- `" + command + "`\n")
        stream.write("\n" + capability["boundary"] + "\n")
        for resource in resources:
            stream.write("- [Local workflow/template](" + Path(resource["path"]).as_posix() + ") SHA-256 `" + resource["sha256"] + "`\n")
    return document


def check_capability(project, name, artifact, *, source_path=None):
    """Check actual artifact structure and file bindings, never certify science."""
    issues, gaps, checked = [], [], []
    owner = source_path
    if not isinstance(artifact, dict):
        return {"structure_valid": False, "issues": ["Artifact must be an object"], "scientific_review_status": "UNVERIFIED"}
    fields = {
        "idea-development": ("contributions", ["public_health_significance", "estimand", "limitation", "suspected_cause", "design_principle", "method_definition", "closest_competitors", "decisive_experiment", "falsifier", "boundaries", "evidence_state"]),
        "innovation-audit": ("comparisons", ["query", "search_date", "source_id", "task", "assumptions", "original_algorithm_location", "difference", "alternative_explanations", "decision", "evidence_state"]),
        "paper-quality": ("evaluations", ["criterion", "verdict", "consequence", "evidence", "unresolved"]),
    }
    if name not in fields:
        raise ValueError("Structure checks are defined for idea-development, innovation-audit and paper-quality")
    key, required = fields[name]
    rows = artifact.get(key)
    if not isinstance(rows, list) or not rows:
        issues.append("Missing nonempty " + key + " array")
        rows = []
    for number, row in enumerate(rows):
        if not isinstance(row, dict):
            issues.append(f"{key}[{number}] must be an object")
            continue
        for field in required:
            if field not in row:
                issues.append(f"{key}[{number}] missing {field}")
            elif field != "unresolved" and (row[field] is None or row[field] == "" or row[field] == []):
                gaps.append(f"{key}[{number}].{field} is unresolved")
        state = row.get("evidence_state")
        valid_states = {"PROVIDED", "VERIFIED", "INFERRED", "PROVISIONAL", "UNKNOWN", "UNVERIFIED"}
        if name in {"idea-development", "innovation-audit"} and (not isinstance(state, str) or state not in valid_states):
            issues.append(f"{key}[{number}] has invalid evidence_state")
        if isinstance(state, str) and state in {"UNKNOWN", "UNVERIFIED", "PROVISIONAL", "INFERRED", "PROVIDED"}:
            gaps.append(f"{key}[{number}] science/evidence remains unresolved")
        if row.get("verdict") in ("unverified", "not_assessable"):
            gaps.append(f"{key}[{number}] science/evidence remains unresolved")
        if state == "VERIFIED" and not row.get("evidence"):
            issues.append(f"{key}[{number}] VERIFIED needs checkable evidence bindings")
        if name == "paper-quality" and row.get("verdict") == "supported" and not row.get("evidence"):
            issues.append(f"{key}[{number}] supported verdict needs checkable evidence")
        bindings = row.get("evidence", [])
        if not isinstance(bindings, list):
            issues.append(f"{key}[{number}] evidence must be an array")
            continue
        for binding in bindings:
            if (not isinstance(binding, dict) or not isinstance(binding.get("location"), str)
                    or not binding["location"].strip()):
                issues.append(f"{key}[{number}] evidence needs path/SHA-256/location")
                continue
            try:
                value = binding["path"]
                path = Path(value)
                candidate = path if path.is_absolute() else project / path
                owner = isolation.check_io(project, owner, candidate)
                path = path.resolve() if path.is_absolute() else bounded_path(project, value)
                compare_path = Path(str(path).removeprefix("\\\\?\\")).resolve()
                compare_root = Path(str(project.resolve()).removeprefix("\\\\?\\")).resolve()
                if not compare_path.is_relative_to(compare_root) or not filesystem_path(path).is_file() or sha256(path) != binding.get("sha256"):
                    raise ValueError("Missing, changed or outside-project evidence")
                checked.append({"path": str(path), "sha256": binding["sha256"], "location": binding["location"]})
            except (OSError, ValueError, KeyError, TypeError) as exc:
                issues.append(f"{key}[{number}] evidence rejected: {exc}")
    return {"capability": name, "structure_valid": not issues, "issues": issues, "gaps": gaps,
            "checked_file_bindings": checked, "scientific_review_status": "UNVERIFIED",
            "independent_review": "not_performed_by_structure_check", "completion_effect": "none"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    packet = actions.add_parser("route")
    packet.add_argument("--capability", required=True)
    packet.add_argument("--study", required=True)
    check = actions.add_parser("check", help="Validate a populated artifact, without scientific approval")
    check.add_argument("--capability", required=True)
    check.add_argument("--input", required=True)
    args = parser.parse_args()
    if not all(independent_file(ROOT / "config" / filename)
               for filename in ("research_capabilities.json", "research_skills.json")):
        parser.error("Missing or aliased method catalog")
    catalog = json.loads((ROOT / "config/research_capabilities.json").read_text(encoding="utf-8"))
    registry = json.loads((ROOT / "config/research_skills.json").read_text(encoding="utf-8"))
    if args.action == "list":
        print(json.dumps(catalog, ensure_ascii=True, indent=2))
    elif args.action == "check":
        if args.capability not in catalog["capabilities"]:
            parser.error("Unknown capability; use list")
        try:
            source = Path(args.input)
            isolation.check_io(ROOT, source)
            value = check_capability(ROOT, args.capability, json.loads(filesystem_path(source).read_text(encoding="utf-8")),
                                     source_path=source)
        except ValueError as exc:
            parser.error(str(exc))
        print(json.dumps(value, ensure_ascii=True, indent=2))
        raise SystemExit(0 if value["structure_valid"] else 2)
    else:
        if args.capability not in catalog["capabilities"]:
            parser.error("Unknown capability; use list")
        result = capability_route(ROOT, registry, catalog, args.capability, args.study)
        print(json.dumps({"packet": str(result), "execution_status": "planned"}, ensure_ascii=True))


if __name__ == "__main__":
    main()
