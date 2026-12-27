"""Rebuild both public analysis frames from the project files and installed R dataset."""
import hashlib
import sys
import subprocess
from pathlib import Path
import pandas as pd
import pyreadstat
from epistat.core import ROOT, rscript_path, r_environment

base = Path(__file__).resolve().parent
raw = ROOT / "studies/survey_missingness/data/raw"
expected = {"DEMO_I": "c9297c6c37ae8f78f29be9568fa2a03cf3b112616a39afee04030fc775a66a0d",
            "BMX_I": "d31da84e14212b4e58e8340598a5b8e2144fac83333563e966eb1b332e4141d6"}

def frame(name, columns):
    source = raw / (name + ".xpt")
    if hashlib.sha256(source.read_bytes()).hexdigest() != expected[name]:
        raise ValueError(f"Raw source changed: {name}")
    return pyreadstat.read_xport(str(source), usecols=columns)[0]

def prepare(out):
    dev = out / "development"
    dev.mkdir(parents=True, exist_ok=True)
    d = frame("DEMO_I", ["SEQN","RIAGENDR","RIDAGEYR","SDMVSTRA","SDMVPSU","WTMEC2YR"])
    b = frame("BMX_I", ["SEQN","BMXBMI"])
    if not b.SEQN.isin(d.SEQN).all():
        raise ValueError("Unlinked examination records")
    d = d.merge(b, on="SEQN", how="left", validate="one_to_one")
    d = d.loc[d.WTMEC2YR > 0].copy()
    y = (d.BMXBMI >= 30).astype(float).where(d.BMXBMI.notna())
    pd.DataFrame(dict(stratum=d.SDMVSTRA.astype(int), psu=d.SDMVPSU.astype(int),
                      wt=d.WTMEC2YR, domain=((d.RIAGENDR == 2) & d.RIDAGEYR.between(75,79)).astype(int),
                      value=y)).to_csv(dev / "data.csv", index=False, lineterminator="\n")
    tf = out / "transfer"
    tf.mkdir(parents=True, exist_ok=True)
    subprocess.run([rscript_path(), "--vanilla", str(base / "prepare_transfer.R"), str(tf / "data.csv")],
                   cwd=ROOT, env=r_environment(), check=True)

if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
