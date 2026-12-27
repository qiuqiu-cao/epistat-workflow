"""Install project-local Python/R dependencies; restore locks on subsequent runs."""
from pathlib import Path
import argparse
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
# The resolver uses only the standard library and works before installation.
sys.path.insert(0, str(ROOT / "src"))
from epistat.runtime import build_r_environment, resolve_rscript

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--r-only", action="store_true")
    p.add_argument("--restore", action="store_true")
    p.add_argument("--rscript", help="Rscript executable; overrides EPISTAT_RSCRIPT")
    a = p.parse_args()
    if a.restore:
        for lock in (ROOT / "requirements.lock", ROOT / "renv.lock"):
            if not lock.is_file():
                raise SystemExit(f"Cannot restore: lock file missing: {lock}; no replacement snapshot was written")
    # Fail before creating environments, installing packages or changing locks.
    try:
        selected = resolve_rscript(explicit=a.rscript)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc
    rscript = selected["path"]
    env = build_r_environment(ROOT)
    try:
        probe = subprocess.run([rscript, "--version"], env=env, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"Rscript probe failed ({selected['source']}): {rscript}: {exc}") from exc
    if probe.returncode:
        detail = probe.stderr.decode("utf-8", errors="replace").strip()
        raise SystemExit(f"Rscript probe failed ({selected['source']}): {rscript}: {detail}")
    python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not a.r_only:
        if not python.exists():
            subprocess.run([sys.executable, "-m", "venv", str(ROOT / ".venv")], check=True)
        lock = ROOT / "requirements.lock"
        if a.restore:
            subprocess.run([str(python), "-m", "pip", "install", "-r", str(lock)], check=True)
            subprocess.run([str(python), "-m", "pip", "install", "--no-deps", "-e", str(ROOT)], check=True)
        else:
            subprocess.run([str(python), "-m", "pip", "install", "-e", str(ROOT) + "[dev]"], check=True)
            frozen = subprocess.check_output([str(python), "-m", "pip", "freeze", "--exclude-editable"], text=True)
            lock.write_text("# Windows / Python 3.13 dependency snapshot\n" + frozen, encoding="utf-8")
    cmd = [rscript, "--vanilla", str(ROOT / "scripts/setup.R"), str(ROOT)]
    if a.restore:
        cmd.append("restore")
    subprocess.run(cmd, cwd=ROOT, env=env, check=True)

if __name__ == "__main__":
    main()
