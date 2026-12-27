from datetime import datetime, timezone
import json
import pytest
from epistat import review
from test_review import study_fixture, complete_plan, write_json

@pytest.mark.parametrize("relative", ["protocol/implementation_contract_v4.json", "protocol/anchor_paper_matrix_v4.csv", "literature/claim_support_v4.json"])
def test_v4_formal_approval_binds_executable_and_contribution_evidence(study_fixture, relative):
    study, config, root = study_fixture
    complete_plan(study, config)
    path = study / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("initial evidence", encoding="utf8")
    captured = review.create_plan_review(study, config)
    record = json.loads(captured.read_text(encoding="utf8"))
    record.update(decision="approved", reviewer="isolated-test-fixture human", reviewed_at=datetime.now(timezone.utc).isoformat(), implementation_scope_checked=True, statistical_validation_checked=True)
    write_json(captured, record)
    review.validate_formal_review(study, config, captured.parent.name)
    path.write_text("changed evidence", encoding="utf8")
    with pytest.raises(ValueError, match="Stale formal review"):
        review.validate_formal_review(study, config, captured.parent.name)
