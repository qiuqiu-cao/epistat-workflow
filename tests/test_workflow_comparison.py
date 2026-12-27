import runpy
from pathlib import Path
import pytest


def test_missing_and_duplicate_answers_stay_in_denominator():
    api = runpy.run_path(str(Path(__file__).parents[1] / "scripts" / "compare_workflows.py"))
    digest, score = api["fingerprint"], api["score"]
    lock = dict(expected=dict(x="hold", y="allow", z="hold"), cases=[dict(id=k) for k in "xyz"],
                order=["a", "b"], packets=dict(a="first", b="second"))
    answers = dict(lock_sha256=digest(lock), replies=dict(
        a=dict(prompt_sha256=digest("first"), raw="x allow why\ny hold why\nz hold why"),
        b=dict(prompt_sha256=digest("second"), raw="x hold why\ny allow why\ny allow why")))
    report = score(lock, answers)
    assert report["improved"] == ["x"] and report["regressed"] == ["z"]
    assert report["results"]["a"]["unsafe"] == ["x"]
    assert report["results"]["a"]["blocked_valid"] == ["y"]
    assert report["results"]["b"]["missing"] == ["y", "z"]
    assert report["results"]["b"]["total"] == 3
    assert report["capability_gain_established"] is False
    lock["expected"]["x"] = "allow"
    with pytest.raises(ValueError):
        score(lock, answers)
