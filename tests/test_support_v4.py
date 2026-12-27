from pathlib import Path
import subprocess
import pytest
from epistat.core import ROOT, rscript_path, r_environment

@pytest.mark.integration
def test_imputation_support_and_pooled_diagnostics(tmp_path):
    result = subprocess.run([rscript_path(), '--vanilla', str(ROOT/'tests/support_v4.R'), str(ROOT/'src/epistat/r/engine.R'), str(tmp_path/'support.json')], cwd=ROOT, env=r_environment(), capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'ALL_SUPPORT_FIXTURES_PASSED' in result.stdout
