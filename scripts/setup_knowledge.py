"""Prepare the isolated CPU embedding runtime; search/index never download models."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]
MODEL = "intfloat/multilingual-e5-small"
REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"

def run(command):
    subprocess.run([str(x) for x in command], cwd=ROOT, check=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore", action="store_true", help="Restore recorded dependency lock instead of resolving")
    parser.add_argument("--model-only", action="store_true")
    args = parser.parse_args()
    python = ROOT / ".venv-knowledge/Scripts/python.exe"
    if not python.exists():
        venv.EnvBuilder(with_pip=True).create(ROOT / ".venv-knowledge")
    else:
        # A copied environment can contain an interpreter without pip.
        probe = subprocess.run([str(python), "-m", "pip", "--version"], cwd=ROOT,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if probe.returncode:
            run([python, "-m", "ensurepip"])
    lock = ROOT / "requirements-knowledge.lock"
    if not args.model_only:
        run([python, "-m", "pip", "install", "torch==2.8.0+cpu", "--index-url", "https://download.pytorch.org/whl/cpu"])
        if args.restore:
            if not lock.is_file():
                raise ValueError("Knowledge dependency lock does not exist")
            run([python, "-m", "pip", "install", "-r", lock, "--extra-index-url", "https://download.pytorch.org/whl/cpu"])
        else:
            run([python, "-m", "pip", "install", "sentence-transformers==6.1.0"])
            frozen = subprocess.check_output([str(python), "-m", "pip", "freeze"], text=True)
            lock.write_text(frozen, encoding="utf-8")
        # pip can report an installed distribution even when files in a copied
        # environment are missing. Exercise imports before reporting recovery.
        run([python, "-c", "import torch, transformers, sentence_transformers"])
    code = '''from huggingface_hub import snapshot_download
import hashlib,json,pathlib
p=pathlib.Path(snapshot_download(repo_id=MODEL,revision=REVISION,local_dir=str(TARGET),allow_patterns=["*.json","*.txt","*.model","*.safetensors","1_Pooling/*.json","README.md"]))
files={f.relative_to(p).as_posix():hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(p.rglob("*")) if f.is_file() and ".cache" not in f.parts and f.name!="model_manifest.json"}
if EXPECTED.is_file():
 expected=json.loads(EXPECTED.read_text(encoding="utf-8"))
 if expected!={"model_id":MODEL,"revision":REVISION,"files":files}:raise ValueError("Restored model differs from the recorded fixed model checksums")
(p/"model_manifest.json").write_text(json.dumps({"model_id":MODEL,"revision":REVISION,"files":files},indent=2),encoding="utf-8")
print(json.dumps({"model":str(p),"revision":REVISION,"files":len(files)}))
'''
    settings = f"MODEL={MODEL!r}\nREVISION={REVISION!r}\nTARGET={str(ROOT / '.models/multilingual-e5-small')!r}\n"
    settings += "import pathlib\nEXPECTED=pathlib.Path(" + repr(str(ROOT / "config/embedding_model_manifest.json")) + ")\n"
    run([python, "-c", settings + code])

if __name__ == "__main__":
    main()
