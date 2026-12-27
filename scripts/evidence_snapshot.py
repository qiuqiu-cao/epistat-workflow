"""Freeze an explicit evidence selection for task spec v1, or verify a snapshot."""
from __future__ import annotations
import argparse
import json
from pathlib import Path

from epistat import core, isolation
from epistat.evidence_snapshot import create_snapshot, validate_snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create")
    create.add_argument("--study", required=True)
    create.add_argument("--selection", required=True)
    validate = actions.add_parser("validate")
    validate.add_argument("--study", required=True)
    validate.add_argument("--snapshot", required=True)
    args = parser.parse_args()
    with isolation.research_command(core.ROOT):
        return _execute(args, parser)


def _execute(args, parser):
    study = core.study_path(args.study)
    try:
        isolation.check_io(core.ROOT, study, getattr(args, "selection", None))
        if args.action == "create":
            value = json.loads(Path(args.selection).read_text(encoding="utf-8"))
            result = create_snapshot(study, value["selections"])
        else:
            result = validate_snapshot(study, args.snapshot)
    except (ValueError, KeyError, OSError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
