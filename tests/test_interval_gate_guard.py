"""Regression checks for the target-study fail-closed formal gate."""
from pathlib import Path
from unittest.mock import patch
import pytest
from epistat import core, review


def test_actual_closed_gate_stops_formal_before_process(tmp_path):
    study = tmp_path / "survey_mi_interval_v1"
    protocol = study / "protocol"
    protocol.mkdir(parents=True)
    source = core.ROOT / "studies/survey_mi_interval_v1/protocol/method_gate_round2.json"
    (protocol / "method_gate_round2.json").write_bytes(source.read_bytes())
    config = core.default_config("survey_mi_interval_v1")
    with patch("subprocess.Popen", side_effect=AssertionError("unexpected process")) as proc:
        with pytest.raises(ValueError, match="Scientific gate is closed"):
            core.create_run(study, config, "simulate", "formal", extra={"formal_review_id": "old_review"})
        assert proc.call_count == 0
    assert not (study / "runs").exists()


@pytest.mark.parametrize("content", [None, "{invalid", '{"scientific_gate":"x","scientific_gate":"y"}'])
def test_unreadable_gate_never_opens_formal(tmp_path, content):
    study = tmp_path / "survey_mi_interval_v1"
    protocol = study / "protocol"
    protocol.mkdir(parents=True)
    if content is not None:
        (protocol / "method_gate_round2.json").write_text(content, encoding="utf8")
    with pytest.raises(ValueError):
        review._require_interval_gate(study, core.default_config("survey_mi_interval_v1"))
