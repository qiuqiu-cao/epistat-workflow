"""The monthly public replay must retain failures and never certify research."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from epistat import core


@pytest.fixture
def monitor(monkeypatch):
    monkeypatch.syspath_prepend(str(core.ROOT / "scripts"))
    import research_monitor
    return research_monitor


def test_real_inputs_and_no_silent_change(monitor, monkeypatch):
    assert "src/epistat/r/domain_estimate.R" in monitor.inputs()
    monkeypatch.setattr(monitor, "DESIGN_SHA", "0" * 64)
    result = monitor.run()
    assert result["status"] == "failed" and "design" in result["error"]
    assert not result["checks"]


def test_partial_failure_then_success_retains_both(monitor, monkeypatch, tmp_path):
    def replay(task):
        if task == "development":
            raise subprocess.TimeoutExpired("R", 150)
        return {"ok": True}
    monkeypatch.setattr(monitor, "RECORDS", tmp_path)
    monkeypatch.setattr(monitor, "replay", replay)
    monkeypatch.setattr(monitor, "controls", lambda: {"ok": True})
    monkeypatch.setattr(monitor, "writing", lambda: {"ok": True})
    monkeypatch.setattr(core, "now", lambda: "2026-11-30T23:59:59+08:00")
    assert monitor.main([]) == 1
    assert not list(tmp_path.iterdir())
    assert monitor.main(["--record"]) == 1
    monkeypatch.setattr(monitor, "replay", lambda task: {"ok": True})
    assert monitor.main(["--record"]) == 0
    failed, passed = core.json_read(tmp_path / "2026-11.json")
    assert failed["checks"]["development"]["error"] == "TimeoutExpired"
    assert failed["checks"]["transfer"]["ok"] and failed["checks"]["writing"]["ok"]
    assert passed["status"] == "passed" and not passed["superiority_claimed"]


def test_missing_metric_fails_even_if_report_claims_pass(monitor, monkeypatch):
    output = json.dumps({"total": 14, "passed": 14, "checks": {}})
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout=output))
    assert not monitor.replay("transfer")["ok"]


def test_replay_uses_per_task_frozen_values(monitor, monkeypatch):
    original = core.json_read(monitor.LAB / "reference/outputs/A.json")
    checks = {key: {"actual": v, "reference": v, "pass": True} for key, v in original.items()}
    def response(*args, **kwargs):
        payload = json.dumps({"total": 14, "passed": 14, "checks": checks})
        return SimpleNamespace(returncode=0, stdout=payload)
    monkeypatch.setattr(subprocess, "run", response)
    assert monitor.replay("development")["ok"]
    assert not monitor.replay("transfer")["ok"]
    checks["estimate"]["actual"] = 0.92
    assert monitor.replay("development")["discrepancies"] == ["estimate"]
    checks["estimate"]["reference"] = 0.92
    assert not monitor.replay("development")["ok"]
    checks["n_design"]["actual"] += 1e-7
    assert "n_design" in monitor.replay("development")["discrepancies"]


def test_changed_reference_rejected(monitor, monkeypatch):
    original = core.digest
    monkeypatch.setattr(core, "digest", lambda p: "wrong" if p.name == "B.json" else original(p))
    assert "B.json" in monitor.run()["error"]


def test_partial_or_skipped_writing_tests_fail(monitor, monkeypatch):
    from pathlib import Path

    for body in ("<testcase/>" * 15, "<testcase/>" * 15 + "<testcase><skipped/></testcase>"):
        def fake(args, data=body, **kwargs):
            Path(args[args.index("--junitxml") + 1]).write_text(f"<testsuite>{data}</testsuite>", encoding="utf8")
            return SimpleNamespace(returncode=0)
        monkeypatch.setattr(subprocess, "run", fake)
        assert not monitor.writing()["ok"]
