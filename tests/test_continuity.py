"""Injected failures only. No study data and no real reviews."""

import hashlib

import pytest

from epistat import convergence as loop, core, finish


@pytest.fixture
def native(tmp_path, monkeypatch):
    bindings = dict(data="data.csv", code="script.R", protocol="spec.md")
    for name, body in zip(bindings.values(), ["x\n1\n2\n", "primary", "mean"], strict=True):
        (tmp_path / name).write_text(body, encoding="utf-8")
    calls = []

    def runner(text, data, design_family):
        calls.append((text, design_family))
        passed = text != "fail"
        return dict(status="ok" if passed else "failed", data_sha256=core.digest(data),
                    code_sha256=hashlib.sha256(text.encode()).hexdigest(), output={"mean": 1.5} if passed else None,
                    raw_data_unmodified=True, health_audit=dict(passed=passed, warnings=[], errors=[]))

    monkeypatch.setattr(loop.r_sandbox, "run_r_in_sandbox", runner)
    monkeypatch.setattr(core, "code_fingerprint", lambda: "test")
    bindings["recalculation"] = "arithmetic.json"
    core.json_write(tmp_path / bindings["recalculation"], {"mean": {"op": "mean", "column": "x"}})
    return bindings, calls


def accept(state):
    return dict(context="independent", reviewer="fixture", snapshot=state["snapshot"], decision="accept",
                checks={k: dict(passed=True, evidence="synthetic input") for k in loop.CHECKS},
                verified={k: "fixture resolution" for k in state["open"]})


@pytest.mark.parametrize("crash", ["before_output", "after_output"])
def test_resume_costs_one_attempt_and_detects_later_changes(tmp_path, native, monkeypatch, crash):
    files, calls = native
    with monkeypatch.context() as patch:
        save = loop.tasks._atomic_json

        def fail(path, obj):
            if ((path.name == "current.json" and "pending" not in obj and crash == "after_output")
                    or (path.name == "sandbox.json" and crash == "before_output")):
                raise OSError("injected")
            save(path, obj)

        patch.setattr(loop.tasks, "_atomic_json", fail)
        with pytest.raises(OSError, match="injected"):
            loop.advance(tmp_path, "trial", files, run_r="general", limit=2)

    first = finish.inspect_study(tmp_path)
    assert first["actions"][0]["action"] == "recover" and "handoff" not in first
    state = loop.advance(tmp_path, "trial")
    assert state["action"] == "review" and state["limit"] == 2 and len(calls) == 2
    assert len(state["history"]) == 1 and "interruption" in state["open"]
    old = state["history"][0]["interrupted_runs"][0]
    assert (old["sha256"] is None) == (crash == "before_output")
    checked = loop.advance(tmp_path, "trial", review=accept(state))
    assert checked["action"] == "checked" and finish.inspect_study(tmp_path)["status"] == "ready_for_user"
    (tmp_path / old["path"]).write_text("changed")
    assert finish.inspect_study(tmp_path)["status"] == "blocked"
    with pytest.raises(ValueError, match="interrupted"):
        loop.advance(tmp_path, "trial")


@pytest.mark.parametrize("fault", ["data", "protocol", "family", "exhaust"])
def test_first_interruption_freezes_input_and_budget(tmp_path, native, monkeypatch, fault):
    files, calls = native
    with monkeypatch.context() as patch:
        def stop(*a, **kw):
            raise RuntimeError("cut")

        patch.setattr(loop.r_sandbox, "run_r_in_sandbox", stop)
        with pytest.raises(RuntimeError, match="cut"):
            loop.advance(tmp_path, "trial", files, run_r="general", limit=1 if fault == "exhaust" else 2)
    if fault == "exhaust":
        state = loop.advance(tmp_path, "trial", limit=12)
        assert state["action"] == "budget_exhausted" and state["limit"] == 1
        assert finish.inspect_study(tmp_path)["status"] == "blocked"
    else:
        if fault != "family":
            (tmp_path / files[fault]).write_text("shift")
        with pytest.raises(ValueError, match="interruption"):
            loop.advance(tmp_path, "trial", run_r="other" if fault == "family" else None)
        assert not calls
        if fault == "family":
            assert loop.advance(tmp_path, "trial")["action"] == "review"


@pytest.mark.parametrize("initial", ["primary", "fail"])
def test_native_replacement_retains_prior_receipt(tmp_path, native, initial):
    files, calls = native
    (tmp_path / files["code"]).write_text(initial)
    first = loop.advance(tmp_path, "trial", files, run_r="general", limit=2)
    assert loop.advance(tmp_path, "trial") == first
    (tmp_path / files["code"]).write_text("revision")
    replacement = loop.advance(tmp_path, "trial")
    assert replacement["action"] == "review" and len(calls) == 2
    assert replacement["history"][0]["snapshot"] == first["snapshot"]
    assert finish.inspect_study(tmp_path)["actions"][0]["action"] == "review"
    (tmp_path / files["code"]).write_text("extra")
    with pytest.raises(ValueError, match="Last attempt"):
        loop.advance(tmp_path, "trial")
    assert len(calls) == 2
    (tmp_path / first["files"]["result"]["path"]).write_text("changed")
    assert finish.inspect_study(tmp_path)["status"] == "blocked"
    with pytest.raises(ValueError, match="Changed"):
        loop.advance(tmp_path, "trial")


@pytest.mark.parametrize("body", ["{}", "[]", "null", '{"status":"ok"}', '{"status":"failed","value":1}',
                                  '{"passed":false,"result":1}'])
def test_empty_or_failed_manual_result_cannot_go_to_review(tmp_path, native, body):
    (tmp_path / "out.json").write_text(body)
    state = loop.advance(tmp_path, "manual", native[0] | dict(result="out.json"))
    assert state["action"] == "repair" and state["history"][0]["issues"]
    assert "handoff" not in finish.inspect_study(tmp_path)


@pytest.mark.parametrize("body", ['{"value":0,"value":1}', '{"rows":[{"value":NaN}]}', '{"value":1e999}'])
def test_ambiguous_or_non_finite_json_is_not_usable(tmp_path, native, body):
    (tmp_path / "out.json").write_text(body)
    with pytest.raises(ValueError):
        loop.advance(tmp_path, "manual", native[0] | dict(result="out.json"))


@pytest.mark.parametrize("body", [
    '{"status":"fail","n":0}', '{"status":"abandoned","n":1}', '{"status":"refused","value":1}',
    '{"status":"raw_data_tampered","n":1}', '{"status":"stale","n":3}',
    '{"methods":[{"status":"fail","n":0},{"status":"refused","n":2}],"n":2}',
    '{"output":{"results":[{"status":"abandoned","value":0}]},"id":"m"}',
    '{"rows":[{"status":"blocked","n":1},{"status":"stale","n":0}]}',
    '[null]', '[{}]', '["  "]', '[{"status":"runtime_error","estimate":1}]',
    '{"status":"ok","output":null,"n":1}', '{"status":"ok","rows":[]}',
    '{"status":"runtime_error","output":{"n":1}}', '{"results":[{"error":"no results"}]}',
    '{"status":"ok","output":{"rows":[{},null]},"metadata":{"version":1}}',
    '{"status":"blocked_static_guard","n":3}', '{"message":"completed","warnings":["x"]}',
])
def test_manual_envelope_without_usable_data_is_repair(tmp_path, native, body):
    (tmp_path / "record.json").write_text(body)
    state = loop.advance(tmp_path, "manual", native[0] | dict(result="record.json"))
    assert state["action"] == "repair" and len(state["history"]) == 1
    assert set(state["open"]) & {"empty_result", "failed_result"}
    assert "handoff" not in finish.inspect_study(tmp_path)


@pytest.mark.parametrize("body", [
    '{"methods":[{"status":"stale","n":3},{"status":"ok","estimate":0}]}',
    '{"status":"ok","output":0}', '{"rows":[{"status":"failed"},{"value":0}]}',
    '[{"status":"error","n":1},{"value":false}]', '{"estimate":0,"failures":4}',
])
def test_valid_zero_and_mixed_method_results_still_require_review(tmp_path, native, body):
    (tmp_path / "record.json").write_text(body)
    state = loop.advance(tmp_path, "manual", native[0] | dict(result="record.json"))
    assert state["action"] == "review" and not state["history"]
    assert (tmp_path / "record.json").read_text() == body
