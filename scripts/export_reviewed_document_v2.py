"""Export evidence-reviewed Word/RIS with an explicit independent document runtime."""
import argparse
import json
from pathlib import Path
from epistat import core, exports, isolation

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--study',required=True,help='Existing project study name')
    parser.add_argument('--input',required=True,type=Path,help='Exact independently reviewed export manifest')
    parser.add_argument('--runtime',required=True,type=Path,help='Fixed actual bundled document-runtime JSON; old global config remains unchanged')
    parser.add_argument('--format',choices=['docx','ris'],default='docx')
    args=parser.parse_args()
    with isolation.research_command(core.ROOT):
        return _execute(args)


def _execute(args):
    study = core.study_path(args.study)
    isolation.check_io(core.ROOT, study, args.input, args.runtime, output=study / "exports")
    runtime=core.json_read(args.runtime.resolve())
    result=exports.export_study(study,args.input.resolve(),args.format,runtime=runtime)
    folder=Path(result['path'])
    record=core.json_read(folder/'export_record.json')
    record['actual_runtime_override']=dict(path=str(args.runtime.resolve()),sha256=core.digest(args.runtime.resolve()),
        wrapper_path=str(Path(__file__).resolve()),wrapper_sha256=core.digest(Path(__file__).resolve()),
        role='Explicit document runtime only; global config fingerprint is historical and was not the selected runtime')
    core.json_write(folder/'export_record.json',record)
    print(json.dumps(dict(export_id=result['export_id'],path=result['path'],status=result['status'],
        format=result['format'],outputs=result['outputs'],issues=result['issues'],
        visual_review=result['checks']['visual_review'],
        qualification='Word remains unverified until actual all-page inspection; RIS verifies content/identity only'),ensure_ascii=False))

if __name__=='__main__':
    main()
