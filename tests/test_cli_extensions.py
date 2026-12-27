from pathlib import Path
import sys
import pytest
from epistat import cli, tasks, evidence


def invoke(monkeypatch, tmp_path, arguments):
    monkeypatch.setattr(cli, "load_config", lambda name: (tmp_path, {"study_id": name}))
    monkeypatch.setattr(sys, "argv", ["epistat", *arguments])
    cli.main()


@pytest.mark.parametrize("state", ["running", "interrupted", "failed"])
def test_cli_resume_calls_observed_state_keyword(monkeypatch, tmp_path, state):
    called = []
    def resume(study, task_id, actor, *, actor_state, expected_revision):
        called.append((study, task_id, actor, actor_state, expected_revision))
        return {"status": state}
    monkeypatch.setattr(tasks, "task_resume", resume)
    invoke(monkeypatch, tmp_path, ["task", "resume", "example", "code", "--actor", "native", "--actor-state", state, "--expected-revision", "2"])
    assert called == [(tmp_path, "code", "native", state, 2)]


@pytest.mark.parametrize("arguments,expected", [(["search", "example", "survey"], "lexical"),
                                                (["search", "example", "survey", "--mode", "hybrid"], "hybrid")])
def test_search_cli_modes_preserve_legacy_default(monkeypatch, tmp_path, arguments, expected):
    calls = []
    def search(study, query, limit, source, *, mode):
        calls.append(mode)
        return {"mode":mode}
    monkeypatch.setattr(evidence, "search_index", search)
    invoke(monkeypatch, tmp_path, arguments)
    assert calls == [expected]
