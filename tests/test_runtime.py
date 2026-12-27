"""Runtime discovery and bootstrap regressions; no real installation or network."""
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from epistat import core, runtime


def executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("test executable", encoding="utf-8")
    path.chmod(0o755)
    return path.resolve()


@pytest.fixture
def no_discovery(monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda *a, **kw: None)
    monkeypatch.setattr(runtime, "_windows_candidates", lambda env: iter(()))


def test_explicit_argument_wins_environment_and_config(tmp_path, no_discovery):
    chosen = executable(tmp_path / "中文 R/bin/Rscript.exe")
    result = runtime.resolve_rscript(
        {"runtime": {"rscript": "missing-study"}}, explicit=chosen,
        environ={"EPISTAT_RSCRIPT": "missing-environment"},
    )
    assert result == {"path": str(chosen), "source": "argument"}


def test_environment_wins_study_configuration(tmp_path, no_discovery):
    chosen = executable(tmp_path / "Rscript.exe")
    assert runtime.resolve_rscript(
        {"runtime": {"rscript": "missing-study"}},
        environ={"EPISTAT_RSCRIPT": str(chosen)},
    ) == {"path": str(chosen), "source": "environment"}


def test_study_configuration_without_environment(tmp_path, no_discovery):
    chosen = executable(tmp_path / "Rscript.exe")
    assert runtime.resolve_rscript({"runtime": {"rscript": str(chosen)}}, environ={}) == {
        "path": str(chosen), "source": "study_config",
    }


@pytest.mark.parametrize("kind", ["argument", "environment", "study_config"])
def test_invalid_override_does_not_use_existing_fallback(tmp_path, monkeypatch, kind):
    fallback = executable(tmp_path / "Rscript.exe")
    monkeypatch.setattr(runtime.shutil, "which", lambda command, **kw: str(fallback) if command == "Rscript" else None)
    monkeypatch.setattr(runtime, "_windows_candidates", lambda env: iter([(fallback, "legacy_windows")]))
    options = {"environ": {"PATH": str(tmp_path)}}
    if kind == "argument":
        options["explicit"] = "missing-override"
    elif kind == "environment":
        options["environ"]["EPISTAT_RSCRIPT"] = "missing-override"
    else:
        options["config"] = {"runtime": {"rscript": "missing-override"}}
    with pytest.raises(RuntimeError, match=f"Rscript from {kind} is missing"):
        runtime.resolve_rscript(**options)


@pytest.mark.parametrize("value", ["", "   ", 123, False])
def test_invalid_explicit_value_is_reported(value, no_discovery):
    with pytest.raises(RuntimeError, match="Invalid Rscript from argument"):
        runtime.resolve_rscript(explicit=value, environ={})


def test_explicit_command_name_can_resolve_from_path(tmp_path, monkeypatch):
    chosen = executable(tmp_path / "Rscript.exe")
    calls = []
    def which(command, **options):
        calls.append((command, options))
        return str(chosen)
    monkeypatch.setattr(runtime.shutil, "which", which)
    assert runtime.resolve_rscript(explicit="Rscript", environ={"PATH": "selected-path"}) == {
        "path": str(chosen), "source": "argument",
    }
    assert calls == [("Rscript", {"path": "selected-path"})]


def test_relative_override_resolves_from_current_directory(tmp_path, monkeypatch, no_discovery):
    chosen = executable(tmp_path / "local/bin/Rscript.exe")
    monkeypatch.chdir(tmp_path)
    assert runtime.resolve_rscript(explicit="local/bin/Rscript.exe", environ={})["path"] == str(chosen)


def test_path_discovery_reports_its_source(tmp_path, monkeypatch):
    chosen = executable(tmp_path / "Rscript.exe")
    monkeypatch.setattr(runtime.shutil, "which", lambda *a, **kw: str(chosen))
    assert runtime.resolve_rscript(environ={}) == {"path": str(chosen), "source": "PATH"}


def test_windows_installation_discovery_without_path(tmp_path, monkeypatch):
    old = executable(tmp_path / "R/R-4.9.0/bin/Rscript.exe")
    new = executable(tmp_path / "R/R-4.10.0/bin/Rscript.exe")
    monkeypatch.setattr(runtime.sys, "platform", "win32")
    monkeypatch.setattr(runtime.shutil, "which", lambda *a, **kw: None)
    original = runtime._executable
    monkeypatch.setattr(runtime, "_executable", lambda value: None if str(value).replace("\\", "/") == "D:/R/bin/Rscript.exe" else original(value))
    assert runtime.resolve_rscript(environ={"ProgramFiles": str(tmp_path)}) == {
        "path": str(new), "source": "windows_install",
    }
    assert old.is_file()


def test_no_installation_has_actionable_error(no_discovery):
    with pytest.raises(RuntimeError, match="EPISTAT_RSCRIPT.*runtime.rscript"):
        runtime.resolve_rscript(environ={})


@pytest.mark.skipif(os.name == "nt", reason="Windows executable checks use file existence")
def test_posix_non_executable_override_is_rejected(tmp_path, no_discovery):
    path = executable(tmp_path / "Rscript")
    path.chmod(0o644)
    with pytest.raises(RuntimeError, match="not executable"):
        runtime.resolve_rscript(explicit=path, environ={})


def test_environment_changes_are_child_only(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime.sys, "platform", "win32")
    original = {"PATH": "untouched", "R_LIBS_USER": "global", "LANG": "original"}
    copy = dict(original)
    result = runtime.build_r_environment(tmp_path, environ=original)
    assert original == copy
    assert result["PATH"] == "untouched"
    assert result["R_LIBS_USER"] == str(tmp_path / ".r-library")
    assert result["LANG"] == "English_United States.utf8"


def test_core_keeps_public_wrapper_contract(tmp_path, monkeypatch):
    chosen = executable(tmp_path / "Rscript.exe")
    monkeypatch.setenv("EPISTAT_RSCRIPT", str(chosen))
    monkeypatch.setattr(core, "ROOT", tmp_path)
    assert core.rscript_path({"runtime": {"rscript": "missing"}}) == str(chosen)
    assert core.r_environment()["R_LIBS_USER"] == str(tmp_path / ".r-library")


def bootstrap_module():
    source = Path(core.__file__).resolve().parents[2] / "scripts/bootstrap.py"
    spec = importlib.util.spec_from_file_location("runtime_bootstrap_test", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_bootstrap_missing_r_fails_before_any_installs(tmp_path, monkeypatch):
    module = bootstrap_module()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module.sys, "argv", ["bootstrap.py", "--rscript", "missing-r"])
    def absent(**kwargs):
        raise RuntimeError("missing R")
    monkeypatch.setattr(module, "resolve_rscript", absent)
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **kw: pytest.fail("installation must not start"))
    with pytest.raises(SystemExit, match="missing R"):
        module.main()
    assert not (tmp_path / ".venv").exists()
    assert not (tmp_path / "requirements.lock").exists()


def test_bootstrap_bad_r_probe_fails_before_any_installs(tmp_path, monkeypatch):
    module = bootstrap_module()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module.sys, "argv", ["bootstrap.py"])
    monkeypatch.setattr(module, "resolve_rscript", lambda **kw: {"path": "broken-r", "source": "PATH"})
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=2, stderr=b"cannot start")
    monkeypatch.setattr(module.subprocess, "run", run)
    with pytest.raises(SystemExit, match="Rscript probe failed"):
        module.main()
    assert calls == [["broken-r", "--version"]]
    assert not (tmp_path / ".venv").exists()


def test_bootstrap_r_only_uses_explicit_override_and_project_environment(tmp_path, monkeypatch):
    module = bootstrap_module()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module.sys, "argv", ["bootstrap.py", "--r-only", "--rscript", "chosen-r"])
    selections, calls = [], []
    def resolve(**kwargs):
        selections.append(kwargs)
        return {"path": "chosen-r", "source": "argument"}
    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stderr=b"")
    monkeypatch.setattr(module, "resolve_rscript", resolve)
    monkeypatch.setattr(module.subprocess, "run", run)
    module.main()
    assert selections == [{"explicit": "chosen-r"}]
    assert calls[0][0] == ["chosen-r", "--version"]
    assert calls[1][0] == ["chosen-r", "--vanilla", str(tmp_path / "scripts/setup.R"), str(tmp_path)]
    assert calls[1][1]["env"]["R_LIBS_USER"] == str(tmp_path / ".r-library")
    assert not (tmp_path / ".venv").exists()
