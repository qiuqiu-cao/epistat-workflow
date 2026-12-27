"""Scoped v2 candidate CLI; old v1 snapshots remain with original CLI."""
import argparse, importlib.util, json
from pathlib import Path
from epistat import core

p=Path(__file__).resolve().parent/"evidence_snapshot_v2_candidate.py"
spec=importlib.util.spec_from_file_location("epistat.evidence_snapshot_v2_candidate",p)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
a=argparse.ArgumentParser(description=__doc__);a.add_argument("--study-path",required=True,type=Path);sub=a.add_subparsers(dest="action",required=True)
c=sub.add_parser("create");c.add_argument("--selection",required=True,type=Path)
v=sub.add_parser("validate");v.add_argument("--snapshot",required=True)
args=a.parse_args();study=args.study_path.resolve(strict=True)
try:
 result=m.create_snapshot(study,json.loads(args.selection.read_text(encoding="utf-8"))["selections"]) if args.action=="create" else m.validate_snapshot(study,args.snapshot)
except (ValueError,KeyError,OSError,TypeError) as exc:a.error(str(exc))
print(json.dumps(result,ensure_ascii=True,indent=2))
