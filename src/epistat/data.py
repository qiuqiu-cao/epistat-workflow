from __future__ import annotations
import io
from pathlib import Path
import pandas as pd
import pyreadstat
import requests
from .contracts import RawDownloadReceipt
from .core import digest, json_read, json_write, now

NHANES_BASE = "https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2015/DataFiles/"

def decode_xpt(content):
    if not content.startswith(b"HEADER RECORD"):
        raise ValueError("Expected SAS XPORT data; server returned HTML or another format")
    try:
        # ReadStat preserves IBM-float zeros. Current pandas' XPORT conversion
        # can turn 0 into 2**-260, which incorrectly passes positive-weight tests.
        frame, metadata = pyreadstat.read_xport(io.BytesIO(content))
        return frame
    except Exception as exc:
        raise ValueError(f"Invalid SAS XPORT data: {exc}") from exc

def merge_tables(demo, bpx, bmx):
    for table in [demo, bpx, bmx]:
        if table.SEQN.isna().any() or table.SEQN.duplicated().any():
            raise ValueError("SEQN must be unique and non-missing in every NHANES file")
    data = demo[["SEQN", "RIDSTATR", "RIDAGEYR", "RIAGENDR", "WTMEC2YR", "SDMVPSU", "SDMVSTRA"]].merge(
        bpx[["SEQN", "BPXSY1", "BPXSY2", "BPXSY3"]], on="SEQN", how="left", validate="one_to_one").merge(
        bmx[["SEQN", "BMXBMI"]], on="SEQN", how="left", validate="one_to_one")
    readings = data[["BPXSY1", "BPXSY2", "BPXSY3"]].where(lambda x: x > 0)
    out = pd.DataFrame({"id": data.SEQN.astype(int), "x": data.BMXBMI, "y": readings.mean(axis=1),
                        "z": data.RIDAGEYR, "sex": data.RIAGENDR - 1, "weight": data.WTMEC2YR,
                        "stratum": data.SDMVSTRA, "psu": data.SDMVPSU})
    return out.loc[(data.RIDSTATR == 2) & (out.weight > 0)].copy()

def prepare_nhanes(study, config):
    if config["nhanes"]["cycle"] != "2015-2016":
        raise ValueError("v1 NHANES adapter supports 2015-2016 only")
    raw = study / "data/raw"
    manifest_file = raw / "download_manifest.json"
    manifest = json_read(manifest_file) if manifest_file.exists() else {"files": {}}
    tables = {}
    for name in ["DEMO_I", "BPX_I", "BMX_I"]:
        target = raw / f"{name}.xpt"
        previous = manifest["files"].get(name)
        if target.exists():
            if not previous or digest(target) != previous["sha256"]:
                raise ValueError(f"Raw file lacks matching provenance or changed: {target}; preserve it and resolve manually")
            content = target.read_bytes()
        else:
            url = NHANES_BASE + name + ".xpt"
            response = requests.get(url, timeout=60)
            response.raise_for_status()
            content = response.content
            table = decode_xpt(content)
            temporary = target.with_suffix(".part")
            temporary.write_bytes(content)
            temporary.replace(target)
            sha = digest(target)
            receipt = RawDownloadReceipt(
                source_url=url,
                downloaded_at=now(),
                sha256=sha,
                file_format="SAS XPORT",
                local_path=target.relative_to(study).as_posix(),
                bytes_size=len(content),
                data_dictionary_path=NHANES_BASE + name + ".htm",
            )
            manifest["files"][name] = {"url": receipt.source_url, "documentation": receipt.data_dictionary_path,
                                       "downloaded_at": receipt.downloaded_at, "sha256": receipt.sha256,
                                       "bytes": receipt.bytes_size, "rows": len(table), "format": receipt.file_format}
            json_write(manifest_file, manifest)
        tables[name] = decode_xpt(content)
    data = merge_tables(tables["DEMO_I"], tables["BPX_I"], tables["BMX_I"])
    data["eligible"] = (data.z >= config["nhanes"]["adult_min_age"]) & data.y.notna()
    processed = study / "data/processed/nhanes_2015_2016.csv"
    data.to_csv(processed, index=False, encoding="utf-8")
    adults = data[data.z >= config["nhanes"]["adult_min_age"]]
    audit = {"created_at": now(), "cycle": "2015-2016", "reader": "pyreadstat/ReadStat",
             "zero_mec_weights_raw": int((tables["DEMO_I"].WTMEC2YR == 0).sum()), "examined_positive_weight": len(data),
             "adult_examined": len(adults), "bmi_missing_adults": int(adults.x.isna().sum()),
             "sbp_missing_adults": int(adults.y.isna().sum()), "adult_observed_bmi_sbp": int(adults[["x", "y"]].notna().all(axis=1).sum()),
             "analysis_domain_n": int(data.eligible.sum()), "psu_count_full_design": len(data[["stratum", "psu"]].drop_duplicates()),
             "strata_count_full_design": int(data.stratum.nunique()), "processed_sha256": digest(processed),
             "target": "Adults aged >=20 with observed SBP; missing BMI handled by the compared workflows. Not a causal estimand.",
             "sbp_definition": "Mean of positive available BPXSY1/2/3 (mmHg); a transparent demonstration rule, not a clinical diagnosis.",
             "weight": "WTMEC2YR", "domain_variance": "Construct full RIDSTATR=2, positive-MEC-weight design, then subset adult observed-SBP domain."}
    json_write(study / "data/processed/nhanes_audit.json", audit)
    (study / "data/processed/data_dictionary.csv").write_text(
        "field,source,meaning,unit\nid,SEQN,Respondent identifier,ID\nx,BMXBMI,Body mass index,kg/m2\ny,BPXSY1 BPXSY2 BPXSY3,Mean available positive systolic BP,mmHg\nz,RIDAGEYR,Age topcoded at 80,years\nsex,RIAGENDR minus 1,0 male 1 female,category\nweight,WTMEC2YR,Two-year MEC examination weight,weight\nstratum,SDMVSTRA,Masked stratum,category\npsu,SDMVPSU,Masked PSU within stratum,category\neligible,derived,Adult with observed SBP,boolean\n", encoding="utf-8")
    return processed, audit
